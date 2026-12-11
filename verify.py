import copy
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
DEMO = json.loads((ROOT / "example.json").read_text())
DLL = ROOT / "bin/Release/net8.0/BundleTransitionAudit.dll"

def invoke(value):
    with tempfile.TemporaryDirectory() as directory:
        p = pathlib.Path(directory) / "input.json"
        p.write_text(value if isinstance(value,str) else json.dumps(value), encoding="utf-8")
        return subprocess.run([os.environ.get("DOTNET","dotnet"), str(DLL), str(p)],
                              text=True,capture_output=True,timeout=10)

class AuditTest(unittest.TestCase):
    def parsed(self, d):
        p = invoke(d)
        self.assertIn(p.returncode, (0,1), p.stderr)
        return p.returncode, json.loads(p.stdout)

    def test_demo(self):
        code,r = self.parsed(DEMO)
        self.assertEqual(code,0)
        self.assertEqual(r["delta"], {"total_download_bytes":-50,"peak_transition_bytes":-60})
        ret = r["candidate"]["steps"][2]
        self.assertEqual((ret["loaded"],ret["downloaded"],ret["transition_bytes"]),(["workshop"],[],140))

    def test_budget_overflow_fails_candidate_only(self):
        d = copy.deepcopy(DEMO)
        d["budget"]["max_transition_bytes"] = 199
        code,r = self.parsed(d)
        self.assertEqual(code,1)
        self.assertEqual(r["candidate"]["steps"][1]["exceeds"],["transition_residency"])

    def test_early_unload_peak_includes_prior(self):
        d = copy.deepcopy(DEMO)
        d["stages"][1]["unload_first"] = True
        _,r = self.parsed(d)
        self.assertEqual(r["candidate"]["steps"][1]["transition_bytes"],140)

    def test_cycles_and_duplicate_edges(self):
        d = copy.deepcopy(DEMO)
        d["candidate"]["bundles"]["shared"]["depends_on"] = ["workshop","workshop"]
        _,r = self.parsed(d)
        s = r["candidate"]["steps"][1]
        self.assertEqual((s["loaded"],s["downloaded"],s["resident_bytes"]),(["hangar"],["hangar"],200))

    def test_unload_everything_and_warm_return(self):
        d = copy.deepcopy(DEMO)
        d["stages"].insert(1, {"id":"empty","roots":[]})
        _,r = self.parsed(d)
        empty,hangar = r["candidate"]["steps"][1:3]
        self.assertEqual(empty["resident_bytes"],0)
        self.assertEqual(hangar["loaded"],["hangar","shared"])
        self.assertEqual(hangar["downloaded"],["hangar"])

    def test_dangling_dependency(self):
        d = copy.deepcopy(DEMO)
        d["candidate"]["bundles"]["shared"]["depends_on"] = ["missing"]
        self.assertEqual(invoke(d).returncode,2)

    def test_duplicate_json_keys(self):
        self.assertEqual(invoke('{"candidate":1,"candidate":2}').returncode,2)

    def test_overflow_fails_cleanly(self):
        d = copy.deepcopy(DEMO)
        d["candidate"]["bundles"]["shared"]["resident_bytes"] = 2**63-1
        self.assertEqual(invoke(d).returncode,2)

    def test_cache_eviction_preserves_resident_bundle(self):
        d = copy.deepcopy(DEMO)
        d["budget"]["cache_capacity_bytes"] = 110
        _,r = self.parsed(d)
        _, go, ret = r["candidate"]["steps"]
        self.assertEqual(go["cache_evictions"], ["shared"])
        self.assertEqual(go["downloaded"], ["hangar"])
        self.assertEqual(ret["cache_hits"], ["workshop"])
        self.assertEqual(ret["downloaded"], [])

    def test_evicted_bundle_downloads_after_unload(self):
        d = copy.deepcopy(DEMO)
        d["budget"]["cache_capacity_bytes"] = 60
        d["stages"].insert(2, {"id":"empty", "roots":[]})
        _,r = self.parsed(d)
        ret = r["candidate"]["steps"][-1]
        self.assertEqual(ret["downloaded"], ["shared", "workshop"])
        self.assertEqual(ret["cache_evictions"], ["hangar", "shared"])

    def test_oversized_bundle_bypasses_cache(self):
        d = copy.deepcopy(DEMO)
        d["budget"]["cache_capacity_bytes"] = 100
        d["candidate"]["bundles"]["hangar"]["download_bytes"] = 101
        _,r = self.parsed(d)
        go = r["candidate"]["steps"][1]
        self.assertEqual((go["cache_bytes"],go["cache_evictions"]), (100,[]))

    def test_delta_identifies_resolved_transition(self):
        _,r = self.parsed(DEMO)
        step=r["stage_deltas"][1]
        self.assertEqual(step["resolved"], ["transition_residency"])
        self.assertEqual(step["download_bytes"], -50)
        self.assertEqual(step["transition_bytes"], -60)

    def test_negative_cache_budget_rejected(self):
        d = copy.deepcopy(DEMO)
        d["budget"]["cache_capacity_bytes"] = -1
        self.assertEqual(invoke(d).returncode,2)

if __name__ == "__main__":
    unittest.main()
