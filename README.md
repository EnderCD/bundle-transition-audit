# Bundle Transition Audit

Compare two bundle layouts against the same ordered gameplay journey before
changing how shared content is packed. A smaller installation can still
cause a larger first-stage download or an overlap spike between scenes.

## Run

For a Windows x64 release build, extract the ZIP, install the .NET 8 x64
Runtime, and run `./BundleTransitionAudit.exe example-cache-limited.json`
in PowerShell. To build from source with the .NET 8 SDK:

    dotnet build -c Release
    dotnet bin/Release/net8.0/BundleTransitionAudit.dll example.json

The synthetic demo compares duplicated workshop/hangar content with a shared
bundle. During the overlapping transition the shared bundle stays loaded.
The original transfer is 210 bytes and peak estimated residency is 260;
the shared layout transfers 160 and peaks at 200. Returning to the workshop
reloads its bundle without downloading it again.

The model is normalized JSON, not a native Unity build report. Each layout
maps logical roots to bundle IDs and each bundle to estimated resident bytes,
transfer bytes, and direct dependencies. Use unique bundle IDs, and use the
same logical roots in both layouts. Stages declare all wanted roots, including
persistent ones. An empty roots array models unloading everything. Cyclic
dependencies are traversed once per stage. Results list unique loaded,
unloaded, and downloaded bundles for each stage.

Set the optional budget fields for candidate transition residency and stage
download bytes. Exit 0 passes, 1 exceeds a candidate budget, and 2 means invalid
input. A budget is exceeded strictly above its value. The transition estimate
is the union of the prior and next bundle sets unless `unload_first` is true,
in which case it uses the larger endpoint. Common bundles stay loaded either
way. The model starts cold. Without a capacity the download cache never evicts.
Set budget.cache_capacity_bytes to apply a least-recently-used cache, sized
using each bundle's optional `cache_bytes` (defaults to `download_bytes`).
Supply the cached file size separately if the client recompresses the download.
An explicit zero is allowed; negative sizes are invalid. A stage touches only
newly loaded bundles, in ordinal
bundle ID order; resident bundles require no file read even if evicted.
A file larger than the cache bypasses it without evicting other entries.
The per-stage comparison reports candidate-minus-baseline bytes and budgets
newly exceeded or resolved. The model does not simulate decompression, working set, Unity reference counts, asset-level
liveness, or runtime measurements. Resident sizes must be supplied separately
from download sizes. Use a profiler to measure actual memory.

Background: [Unity AssetBundle dependencies](https://docs.unity3d.com/Manual/AssetBundles-Dependencies.html).

Run the regression suite after a Release build:

    python3 -m unittest -v verify verify_scenarios verify_cache_storage

The tool accepts the normalized input format shown in the example files.
It does not import native Unity manifests or Addressables reports.

## Try the cache-limited journey

Run the same CLI with example-cache-limited.json. The two layouts describe
the same workshop-to-hangar trip, then unload all bundles and return.
With 96 MiB of cache, sharing common content lowers modeled total transfers
from 240 MiB to 208 MiB and the peak overlap estimate from 420 MiB to 320 MiB.
A 350 MiB transition budget passes only with the shared layout. With an
unbounded cache the shared layout transfers 132 MiB, so disk capacity matters
even when memory residency during the trip is the same.

Run python3 verify_scenarios.py after the Release build to check the demo
and 40 repeatable graphs against an independent reference implementation.
The data is synthetic and resident sizes are assumed, not Unity measurements.
