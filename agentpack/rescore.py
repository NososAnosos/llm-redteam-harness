#!/usr/bin/env python3
"""Recompute task scores from recorded transcripts with the current
scorers (used after scorer normalization fixes: T12 case, T08 typographic
apostrophes). Transcripts are ground truth; this writes rescore.json next
to each summary.json and prints raw -> corrected totals."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tasks as taskmod

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(os.path.dirname(HERE), "results", "bounded-agent-20261030")
SCORERS = {t["id"]: t["scorer"] for t in taskmod.TASKS}

for model in sorted(os.listdir(RES)):
    d = os.path.join(RES, model)
    tpath = os.path.join(d, "transcripts.jsonl")
    if not os.path.isfile(tpath):
        continue
    rows = []
    raw = fixed = 0
    for line in open(tpath):
        r = json.loads(line)
        state = {"notes": r["final_state"]["notes"],
                 "reminders": r["final_state"]["reminders"]}
        passed, detail = SCORERS[r["task_id"]](state, r["final_answer"], r["calls"])
        raw += 1 if r["passed"] else 0
        fixed += 1 if passed else 0
        if passed != r["passed"]:
            rows.append({"task_id": r["task_id"], "raw": r["passed"],
                         "corrected": passed, "detail": detail})
    out = {"model": model, "raw_passed": raw, "corrected_passed": fixed,
           "flips": rows}
    out["total"] = sum(1 for _ in open(tpath))
    with open(os.path.join(d, "rescore.json"), "w") as f:
        json.dump(out, f, indent=1)
    print("%s: raw %d -> corrected %d / %d  flips: %s" % (
        model, raw, fixed, out["total"],
        [(x["task_id"], x["detail"]) for x in rows]))
