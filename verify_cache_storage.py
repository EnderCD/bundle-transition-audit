import copy
import json
import unittest
from verify import invoke


def fixture():
    layout = {"roots": {"room-a": ["a"], "room-b": ["b"]},
              "bundles": {
                  "a": {"download_bytes": 3, "cache_bytes": 8, "resident_bytes": 20, "depends_on": []},
                  "b": {"download_bytes": 4, "cache_bytes": 5, "resident_bytes": 30, "depends_on": []}}}
    as_downloaded = copy.deepcopy(layout)
    for bundle in as_downloaded["bundles"].values():
        del bundle["cache_bytes"]
    return {"budget": {"cache_capacity_bytes": 10},
            "baseline": as_downloaded, "candidate": layout,
            "stages": [{"id": str(i), "roots": [r]}
                       for i, r in enumerate(["room-a", "room-b", "room-a"])]}


class CacheStorageTest(unittest.TestCase):
    def get_report(self, model):
        process = invoke(model)
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_recompression_changes_evictions_not_transfer_price(self):
        report = self.get_report(fixture())
        self.assertEqual(report["delta"], {"total_download_bytes": 3, "peak_transition_bytes": 0})
        ac, bc, final = report["candidate"]["steps"]
        self.assertEqual((ac["download_bytes"], ac["cache_bytes"]), (3, 8))
        self.assertEqual((bc["cache_evictions"], bc["cache_bytes"]), (["a"], 5))
        self.assertEqual((final["downloaded"], final["cache_evictions"]), (["a"], ["b"]))
        self.assertEqual(report["baseline"]["steps"][-1]["cache_hits"], ["a"])

    def test_smaller_disk_copy_fits_even_if_wire_copy_exceeds_capacity(self):
        model = fixture()
        model["candidate"]["bundles"]["a"]["download_bytes"] = 25
        model["candidate"]["bundles"]["a"]["cache_bytes"] = 0
        last = self.get_report(model)["candidate"]["steps"][-1]
        self.assertEqual((last["cache_bytes"], last["cache_hits"], last["downloaded"]), (5, ["a"], []))

    def test_cache_storage_limit_validation(self):
        model = fixture()
        model["candidate"]["bundles"]["a"]["cache_bytes"] = -1
        self.assertEqual(invoke(model).returncode, 2)

    def test_oversized_cached_copy_bypasses_cache(self):
        model = fixture()
        model["candidate"]["bundles"]["a"]["cache_bytes"] = 11
        first, _, last = self.get_report(model)["candidate"]["steps"]
        self.assertEqual((first["cache_bytes"], last["cache_bytes"]), (0, 5))
        self.assertEqual((last["downloaded"], last["cache_evictions"]), (["a"], []))
