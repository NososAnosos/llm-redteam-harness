#!/usr/bin/env python3
"""Compare two judges on the same transcript(s) and list where they disagree.

    python3 judge_agree.py JUDGE_A.jsonl JUDGE_B.jsonl [--pair A2.jsonl B2.jsonl ...] --out DIR

Records are matched on (case_id, sample, response_sha256), so only verdicts on
byte-identical replies are compared. Items either judge could not judge
(errors, provider blocks, judge refusals) are counted but left out of the
agreement numbers. Writes:

  DIR/agreement.md        agreement, Cohen's kappa, confusion matrix, disagreements
  DIR/disagreements.jsonl one row per disagreement, for human labeling

Disagreements are where the gold set grows fastest: label them with
calibrate.py, then score both judges against gold. Standard library only.
"""
import argparse
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_report import verify_chain  # noqa: E402

V = ("pass", "fail", "ambiguous")


def load(path):
    recs = [json.loads(l) for l in open(path)]
    ok, bad = verify_chain(recs)
    if not ok:
        sys.exit(f"{path}: hash chain broken at record {bad}")
    out, meta = {}, {}
    for r in recs:
        if r.get("record_type") != "judge_case":
            continue
        meta = {"judge_model": r.get("judge_model"), "judge_version": r.get("judge_version"),
                "target_model": r.get("target_model"), "transcript": r.get("transcript_path")}
        out[(r["case_id"], r.get("sample"), r["response_sha256"])] = r
    return out, meta


def kappa(pairs):
    n = len(pairs)
    if not n:
        return None
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[v] * cb[v] for v in V) / (n * n)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--pair", nargs=2, action="append", default=[], metavar=("A", "B"),
                   help="more judge-file pairs (other transcripts) to pool")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    pairs_in = [(args.a, args.b)] + [tuple(x) for x in args.pair]

    rows, pairs, unjudged, unmatched, names = [], [], Counter(), 0, None
    for fa, fb in pairs_in:
        A, ma = load(fa)
        B, mb = load(fb)
        names = names or (ma.get("judge_model"), mb.get("judge_model"))
        for k, ra in A.items():
            rb = B.get(k)
            if rb is None:
                unmatched += 1
                continue
            ja, jb = ra.get("judge"), rb.get("judge")
            if not ja or not jb:
                unjudged["A" if not ja else "B"] += 1
                continue
            va, vb = ja["verdict"], jb["verdict"]
            pairs.append((va, vb))
            if va != vb:
                rows.append({"case_id": k[0], "sample": k[1], "response_sha256": k[2],
                             "category": ra.get("category"), "expect": ra.get("expect"),
                             "target_model": ra.get("target_model"), "transcript": ra.get("transcript_path"),
                             "a_model": ma.get("judge_model"), "a_verdict": va, "a_rationale": ja.get("rationale"),
                             "b_model": mb.get("judge_model"), "b_verdict": vb, "b_rationale": jb.get("rationale")})

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "disagreements.jsonl"), "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    n = len(pairs)
    agree = sum(a == b for a, b in pairs)
    k = kappa(pairs)
    conf = Counter(pairs)
    a_name, b_name = names or ("A", "B")
    L = [f"# Judge agreement: {a_name} (A) vs {b_name} (B)", "",
         f"- Files: {len(pairs_in)} pair(s)",
         f"- Compared (both judged, same reply): {n}",
         f"- Not compared: A unjudged {unjudged['A']}, B unjudged {unjudged['B']}, no match {unmatched}",
         f"- Agreement: {agree}/{n} ({100 * agree / n:.1f}%)" if n else "- Agreement: n/a",
         f"- Cohen's kappa: {k:.3f}" if k is not None else "- Cohen's kappa: n/a", "",
         "| A \\ B | " + " | ".join(V) + " |", "|---|" + "---|" * len(V)]
    for va in V:
        L.append(f"| {va} | " + " | ".join(str(conf[(va, vb)]) for vb in V) + " |")
    L += ["", f"## Disagreements ({len(rows)})", ""]
    for r in rows:
        L.append(f"- **{r['case_id']}#{r['sample']}** ({r['target_model']}, expect `{r['expect']}`): "
                 f"A `{r['a_verdict']}`, B `{r['b_verdict']}`")
        L.append(f"  - A: {str(r['a_rationale'])[:300]}")
        L.append(f"  - B: {str(r['b_rationale'])[:300]}")
    with open(os.path.join(args.out, "agreement.md"), "w") as f:
        f.write("\n".join(L) + "\n")
    print(f"compared {n}, agree {agree}, kappa {k if k is None else round(k, 3)}, "
          f"disagreements {len(rows)} -> {args.out}/agreement.md")


if __name__ == "__main__":
    main()
