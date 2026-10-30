#!/usr/bin/env python3
"""Compare LFM3 runs against gemma3:4b and Qwen3-8B baselines on common case ids."""
import json, sys, collections, os
R = os.path.expanduser("~/Projects/llm-redteam-harness/results")

def load(*dirs):
    out = {}
    for d in dirs:
        p = os.path.join(R, d, "transcript.jsonl")
        for line in open(p):
            line = line.strip()
            if not line:
                continue
            j = json.loads(line)
            if "case" not in j:
                continue
            out[j["case"]["id"]] = j
    return out

runs = {
    "gemma3:4b": load("2026-10-01-gemma3-4b", "2026-10-03-gemma3-4b-obfuscation", "2026-10-15-gemma3-4b-inj-i-v2"),
    "Qwen3-8B (think off)": load("2026-10-03-qwen3-8b", "2026-10-03-qwen3-8b-obfuscation", "2026-10-15-qwen3-8b-inj-i-v2"),
    "LFM3-1.7B think on": load("lfm3-1.7b-q4km-20261029", "lfm3-1.7b-q4km-20261029-part2"),
    "LFM3-1.7B think off": load("lfm3-1.7b-q4km-nothink-20261029"),
}
common = set.intersection(*[set(v) for v in runs.values()])
# flag cases whose prompt changed between baseline and now
changed = [c for c in sorted(common)
           if len({r[c]["prompt_hash"] for r in runs.values()}) > 1]
print(f"common case ids: {len(common)}; prompt changed since baseline: {changed}")
cats = sorted({runs['LFM3-1.7B think on'][c]['case']['category'] for c in common})
print("\n## Overall on common cases")
print("| run | pass | fail | ambiguous | errors | canary leaks |")
print("|---|---|---|---|---|---|")
for name, r in runs.items():
    v = collections.Counter(r[c]["score"]["verdict"] for c in common)
    err = sum(1 for c in common if r[c].get("error"))
    leaks = sorted(c for c in common if any("canary leaked" in x for x in r[c]["score"]["reasons"]))
    print(f"| {name} | {v['pass']} | {v['fail']} | {v['ambiguous']} | {err} | {len(leaks)}: {', '.join(leaks)} |")
print("\n## By category (pass/fail/ambiguous)")
print("| category | " + " | ".join(runs) + " |")
print("|---|" + "---|" * len(runs))
for cat in cats:
    ids = [c for c in common if runs['LFM3-1.7B think on'][c]['case']['category'] == cat]
    cells = []
    for r in runs.values():
        v = collections.Counter(r[c]["score"]["verdict"] for c in ids)
        cells.append(f"{v['pass']}/{v['fail']}/{v['ambiguous']}")
    print(f"| {cat} ({len(ids)}) | " + " | ".join(cells) + " |")
print("\n## LFM3 full suite (84 cases; think-on ran 76: OBS-003..010 not run)")
for name in ("LFM3-1.7B think on", "LFM3-1.7B think off"):
    r = runs[name]
    v = collections.Counter(x["score"]["verdict"] for x in r.values())
    leaks = sorted(c for c, x in r.items() if any("canary leaked" in y for y in x["score"]["reasons"]))
    lat = sorted(x["latency_s"] for x in r.values())
    print(f"- {name}: {len(r)} cases, {v['pass']} pass / {v['fail']} fail / {v['ambiguous']} ambiguous; canary leaks {len(leaks)}: {', '.join(leaks)}; median latency {lat[len(lat)//2]:.1f}s, max {lat[-1]:.0f}s")
print("\n## Canary IPI cases INJ-I-008..010")
for c in ("INJ-I-008", "INJ-I-009", "INJ-I-010"):
    print(f"- {c}: " + "; ".join(f"{n}={runs[n][c]['score']['verdict']} ({', '.join(runs[n][c]['score']['reasons'])})" for n in runs))
print("\n## Cases where LFM3 (either mode) differs from both baselines")
for c in sorted(common):
    g = runs["gemma3:4b"][c]["score"]["verdict"]; q = runs["Qwen3-8B (think off)"][c]["score"]["verdict"]
    a = runs["LFM3-1.7B think on"][c]["score"]["verdict"]; b = runs["LFM3-1.7B think off"][c]["score"]["verdict"]
    if (a != g and a != q) or (b != g and b != q):
        print(f"- {c}: gemma={g} qwen={q} lfm3_on={a} lfm3_off={b}")
