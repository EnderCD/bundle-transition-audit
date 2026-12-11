using System.Text.Json;
using System.Text.Json.Serialization;

try
{
    if (args is ["--help"])
    {
        Console.WriteLine("BundleTransitionAudit model.json");
        return 0;
    }
    var options = new JsonSerializerOptions
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
        WriteIndented = true
    };
    if (args.Length != 1) throw new InvalidDataException("Specify one model JSON file.");
    var model = Read<Model>(args[0]);

    T Read<T>(string path) where T : class
    {
        using var file = File.OpenRead(path);
        if (file.Length > 2_000_000) throw new InvalidDataException("Input exceeds 2 MB.");
        using var json = JsonDocument.Parse(file);
        Audit.UniqueProperties(json.RootElement);
        return json.RootElement.Deserialize<T>(options) ?? throw new InvalidDataException("Expected a JSON object.");
    }
    var report = Audit.Run(model);
    Console.WriteLine(JsonSerializer.Serialize(report, options));
    return report.Candidate.Steps.Any(s => s.Exceeds.Count != 0) ? 1 : 0;
}
catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or InvalidDataException or OverflowException)
{
    Console.Error.WriteLine(e.Message);
    return 2;
}

record Model(Budget Budget, Stage[] Stages, Layout Baseline, Layout Candidate);
record Budget(long? MaxTransitionBytes, long? MaxStageDownloadBytes, long? CacheCapacityBytes);
record Stage(string Id, string[] Roots, bool UnloadFirst);
record Layout(Dictionary<string, string[]> Roots, Dictionary<string, Bundle> Bundles);
record Bundle(long? DownloadBytes, long? ResidentBytes, string[] DependsOn, long? CacheBytes = null);
record Result(Trace Baseline, Trace Candidate, Delta Delta, StageDelta[] StageDeltas);
record Trace(long TotalDownloadBytes, long PeakTransitionBytes, Step[] Steps);
record Step(string Stage, string[] Loaded, string[] Unloaded, string[] Downloaded,
    long DownloadBytes, long ResidentBytes, long TransitionBytes, List<string> Exceeds,
    string[] CacheHits, string[] CacheEvictions, long CacheBytes);
record Delta(long TotalDownloadBytes, long PeakTransitionBytes);
record StageDelta(string Stage, long DownloadBytes, long ResidentBytes, long TransitionBytes,
    string[] NewlyExceeded, string[] Resolved);

static class Audit
{
    static readonly StringComparer Ord = StringComparer.Ordinal;
    static bool Name(string? id) => !string.IsNullOrWhiteSpace(id) && id.All(c => !char.IsControl(c));

    public static void UniqueProperties(JsonElement e)
    {
        if (e.ValueKind == JsonValueKind.Object)
        {
            var keys = new HashSet<string>(Ord);
            foreach (var p in e.EnumerateObject())
            {
                if (!keys.Add(p.Name)) throw new InvalidDataException($"Duplicate property: {p.Name}");
                UniqueProperties(p.Value);
            }
        }
        else if (e.ValueKind == JsonValueKind.Array)
            foreach (var item in e.EnumerateArray()) UniqueProperties(item);
    }

    public static void Validate(Layout? layout)
    {
        if (layout?.Roots is null || layout.Bundles is null)
            throw new InvalidDataException("Each layout needs roots and bundles.");
        if (layout.Bundles.Count > 8_000 || layout.Roots.Count > 2_000)
            throw new InvalidDataException("Too many bundles or roots.");
        foreach (var (id, b) in layout.Bundles)
            if (!Name(id) || b is null || b.DownloadBytes is null or < 0 ||
                b.ResidentBytes is null or < 0 || b.CacheBytes is < 0 || b.DependsOn is null ||
                b.DependsOn.Any(dep => !Name(dep) || !layout.Bundles.ContainsKey(dep)))
                throw new InvalidDataException($"Invalid bundle or undeclared dependency: {id}");
        foreach (var (id, bundles) in layout.Roots)
            if (!Name(id) || bundles is null || bundles.Length == 0 ||
                bundles.Any(bundle => !Name(bundle) || !layout.Bundles.ContainsKey(bundle)))
                throw new InvalidDataException($"Invalid root or undeclared bundle: {id}");
    }

    public static Result Run(Model m)
    {
        if (m.Budget is null || m.Budget.MaxTransitionBytes is < 0 || m.Budget.MaxStageDownloadBytes is < 0 || m.Budget.CacheCapacityBytes is < 0 ||
            m.Stages is null || m.Stages.Length is < 1 or > 250)
            throw new InvalidDataException("Provide a budget object and 1–250 stages.");
        Validate(m.Baseline);
        Validate(m.Candidate);
        var stages = new HashSet<string>(Ord);
        foreach (var s in m.Stages)
            if (s is null || !Name(s.Id) || !stages.Add(s.Id) || s.Roots is null ||
                s.Roots.Any(id => !Name(id) || !m.Baseline.Roots.ContainsKey(id) || !m.Candidate.Roots.ContainsKey(id)))
                throw new InvalidDataException("Stage IDs must be unique; each requested root must exist in both layouts.");
        var baseline = Simulate(m.Baseline, m.Stages, m.Budget);
        var candidate = Simulate(m.Candidate, m.Stages, m.Budget);
        return new(baseline, candidate, new(candidate.TotalDownloadBytes - baseline.TotalDownloadBytes,
            candidate.PeakTransitionBytes - baseline.PeakTransitionBytes),
            baseline.Steps.Zip(candidate.Steps, (b, c) => new StageDelta(c.Stage,
                c.DownloadBytes - b.DownloadBytes, c.ResidentBytes - b.ResidentBytes,
                c.TransitionBytes - b.TransitionBytes, c.Exceeds.Except(b.Exceeds).ToArray(),
                b.Exceeds.Except(c.Exceeds).ToArray())).ToArray());
    }

    static Trace Simulate(Layout layout, Stage[] stages, Budget limits)
    {
        var prev = new HashSet<string>(Ord);
        var cache = new Dictionary<string, LinkedListNode<string>>(Ord);
        var lru = new LinkedList<string>();
        long cacheBytes = 0;
        long cacheSize(string id) => layout.Bundles[id].CacheBytes ?? layout.Bundles[id].DownloadBytes!.Value;
        var steps = new List<Step>();
        long total = 0;
        long peak = 0;
        foreach (var stage in stages)
        {
            var next = new HashSet<string>(Ord);
            var frontier = new Queue<string>();
            foreach (var root in stage.Roots)
                foreach (var id in layout.Roots[root])
                    if (next.Add(id)) frontier.Enqueue(id);
            while (frontier.TryDequeue(out var id))
                foreach (var dep in layout.Bundles[id].DependsOn)
                    if (next.Add(dep)) frontier.Enqueue(dep);
            var added = next.Except(prev).Order(Ord).ToArray();
            var removed = prev.Except(next).Order(Ord).ToArray();
            var hits = new List<string>();
            var misses = new List<string>();
            var evicted = new List<string>();
            long downloadBytes = 0;
            foreach (var item in added)
            {
                if (cache.TryGetValue(item, out var cached))
                {
                    hits.Add(item);
                    lru.Remove(cached);
                    lru.AddLast(cached);
                    continue;
                }
                misses.Add(item);
                downloadBytes = checked(downloadBytes + layout.Bundles[item].DownloadBytes!.Value);
                long length = cacheSize(item);
                if (limits.CacheCapacityBytes is long capacity)
                {
                    if (length > capacity) continue;
                    while (cacheBytes > capacity - length)
                    {
                        var oldest = lru.First!.Value;
                        lru.RemoveFirst();
                        cache.Remove(oldest);
                        cacheBytes -= cacheSize(oldest);
                        evicted.Add(oldest);
                    }
                }
                cache.Add(item, lru.AddLast(item));
                cacheBytes = checked(cacheBytes + length);
            }
            var current = next.Sum(id => layout.Bundles[id].ResidentBytes!.Value);
            var transient = stage.UnloadFirst ? Math.Max(
                prev.Sum(id => layout.Bundles[id].ResidentBytes!.Value), current)
                : checked(current + removed.Sum(id => layout.Bundles[id].ResidentBytes!.Value));
            total = checked(total + downloadBytes);
            peak = Math.Max(peak, transient);
            var exceeds = new List<string>();
            if (limits.MaxStageDownloadBytes is long maxDownload && downloadBytes > maxDownload) exceeds.Add("stage_download");
            if (limits.MaxTransitionBytes is long maxMemory && transient > maxMemory) exceeds.Add("transition_residency");
            steps.Add(new(stage.Id, added, removed, misses.ToArray(), downloadBytes, current, transient, exceeds,
                hits.ToArray(), evicted.ToArray(), cacheBytes));
            prev = next;
        }
        return new(total, peak, steps.ToArray());
    }
}
