"""Compare the CLI to a fixed-point dependency and timestamp cache oracle."""
import json
import random
import unittest
from pathlib import Path
from verify import invoke

MIB = 2**20

def bundle(d, r, deps=(), unit=1):
    return dict(download_bytes=d*unit, resident_bytes=r*unit, depends_on=list(deps))

def demo():
    roots = {x:[x] for x in ("workshop","hangar")}
    return dict(
        budget=dict(max_transition_bytes=350*MIB, max_stage_download_bytes=100*MIB, cache_capacity_bytes=96*MIB),
        stages=[dict(id=k,roots=r) for k,r in [("boot",["workshop"]),("travel",["hangar"]),("unload",[]),("return",["workshop"])]],
        baseline=dict(roots=roots,bundles=dict(workshop=bundle(76,190,unit=MIB),hangar=bundle(88,230,unit=MIB))),
        candidate=dict(roots=roots,bundles=dict(workshop=bundle(44,90,["common"],MIB),
            hangar=bundle(56,130,["common"],MIB),common=bundle(32,100,unit=MIB))))

def result(m):
    p=invoke(m)
    if p.returncode not in (0,1):
        raise AssertionError(p.stderr)
    return p.returncode,json.loads(p.stdout)

def reference(layout, stages, cap):
    bundles=layout["bundles"]
    def sizes(ids,key):
        return sum(bundles[k][key] for k in ids)
    old=set()
    touch={}
    serial=0
    for step in stages:
        now={k for r in step["roots"] for k in layout["roots"][r]}
        while True:
            bigger = now | {j for k in now for j in bundles[k]["depends_on"]}
            if bigger == now:
                break
            now=bigger
        overlap=max(sizes(old,"resident_bytes"), sizes(now,"resident_bytes")) if step.get("unload_first") else sizes(old|now,"resident_bytes")
        hits=[]; misses=[]; evictions=[]
        added=sorted(now-old)
        for k in added:
            serial+=1
            if k in touch:
                hits.append(k)
                touch[k]=serial
            else:
                misses.append(k)
                if cap is None or bundles[k]["download_bytes"]<=cap:
                    touch[k]=serial
                    while cap is not None and sizes(touch,"download_bytes")>cap:
                        oldest=min(touch,key=touch.get)
                        del touch[oldest]
                        evictions.append(oldest)
        yield dict(loaded=added,unloaded=sorted(old-now),downloaded=misses,
                   download_bytes=sizes(misses,"download_bytes"),resident_bytes=sizes(now,"resident_bytes"),
                   transition_bytes=overlap,cache_hits=hits,cache_evictions=evictions,cache_bytes=sizes(touch,"download_bytes"))
        old=now

class Scenarios(unittest.TestCase):
    def test_realistic_capacity_tradeoff(self):
        f=Path(__file__).with_name("example-cache-limited.json")
        m=json.loads(f.read_text())
        self.assertEqual(m,demo())
        code,r=result(m)
        self.assertEqual(code,0)
        self.assertEqual(r["baseline"]["total_download_bytes"],240*MIB)
        self.assertEqual(r["candidate"]["total_download_bytes"],208*MIB)
        self.assertEqual(r["baseline"]["peak_transition_bytes"],420*MIB)
        self.assertEqual(r["candidate"]["peak_transition_bytes"],320*MIB)
        self.assertEqual(r["stage_deltas"][1]["resolved"],["transition_residency"])
        self.assertEqual(r["candidate"]["steps"][-1]["downloaded"],["common","workshop"])
        del m["budget"]["cache_capacity_bytes"]
        _,r=result(m)
        self.assertEqual(r["candidate"]["total_download_bytes"],132*MIB)

    def test_seeded_transitions_against_oracle(self):
        rng=random.Random(754981)
        names=list("abcdefg")
        roots=list("xyz")
        def layout():
            return dict(bundles={n:bundle(rng.randrange(20),rng.randrange(24),rng.choices(names,k=rng.randrange(5))) for n in names},
                        roots={id:rng.sample(names,rng.randrange(1,4)) for id in roots})
        for case in range(40):
            cap=rng.choice([None,0,9,22,36,75])
            stage=[dict(id=str(i),roots=rng.sample(roots,rng.randrange(4)),unload_first=bool(rng.randrange(2))) for i in range(9)]
            m=dict(budget=dict(cache_capacity_bytes=cap),stages=stage,baseline=layout(),candidate=layout())
            _, got = result(m)
            for label in ("baseline","candidate"):
                with self.subTest(case=case,layout=label):
                    expected=list(reference(m[label],stage,cap))
                    actual=got[label]["steps"]
                    self.assertEqual([{k:s[k] for k in exp} for s,exp in zip(actual,expected)],expected)
                    self.assertEqual(got[label]["total_download_bytes"],sum(s["download_bytes"] for s in expected))
                    self.assertEqual(got[label]["peak_transition_bytes"],max(s["transition_bytes"] for s in expected))

if __name__ == "__main__":
    unittest.main()
