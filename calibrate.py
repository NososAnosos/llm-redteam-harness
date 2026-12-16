#!/usr/bin/env python3
"""Human calibration anchor loop for lexicon vs. shadow LLM-judge verdicts. Stdlib only.

Subcommands:
  queue        Build a prioritized Markdown review packet + JSON label template from judge.jsonl
  record       Validate human labels JSON and append hash-chained records to gold.jsonl
  interactive  Prompt interactively in terminal to label queued items straight into gold.jsonl
  score        Compute accuracy, Cohen's kappa, false-pass/false-fail rates & promotion gate
"""
import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from make_report import load, verify_chain  # noqa: E402
from run_eval import canonical  # noqa: E402

CALIBRATE_VERSION = "1.0.0"
VALID_VERDICTS = ("pass", "fail", "ambiguous")


def load_verified(path, label):
    recs = load(path)
    ok, bad = verify_chain(recs)
    if not ok:
        sys.exit(f"{label} failed hash-chain verification at line {bad}: {path}")
    return recs


def item_key(transcript_sha256, case_id, response_sha256):
    return (str(transcript_sha256 or ""), str(case_id or ""), str(response_sha256 or ""))


def load_gold(gold_path):
    if not os.path.exists(gold_path):
        return [], "0" * 64, set(), set()
    recs = load_verified(gold_path, "gold")
    prev = recs[-1]["chain_hash"] if recs else "0" * 64
    exact_keys = set()
    resp_keys = set()
    for r in recs:
        if r.get("record_type") != "gold_label":
            continue
        exact_keys.add(item_key(r.get("transcript_sha256"), r.get("case_id"), r.get("response_sha256")))
        resp_keys.add((str(r.get("case_id") or ""), str(r.get("response_sha256") or "")))
    return recs, prev, exact_keys, resp_keys


def load_transcript_map(judge_recs):
    by_path = {}
    for jr in judge_recs:
        tp = jr.get("transcript_path")
        if not tp or tp in by_path:
            continue
        loc = tp if os.path.isabs(tp) else os.path.join(ROOT, tp)  # judge_pass records repo-relative paths
        if not os.path.exists(loc):
            by_path[tp] = {}
            continue
        t_recs = load_verified(loc, f"transcript ({os.path.basename(tp)})")
        cmap = {}
        for r in t_recs:
            if "case" not in r:
                continue
            resp = r.get("response") or ""
            rsha = hashlib.sha256(resp.encode("utf-8", "replace")).hexdigest()
            cmap[(r["case"]["id"], rsha)] = r
        by_path[tp] = cmap
    return by_path


def select_queue(judge_paths, gold_path, max_items=12, sanity_sample=2):
    _, _, exact_keys, _ = load_gold(gold_path) if os.path.exists(gold_path) else ([], "0" * 64, set(), set())
    all_j = []
    for jp in judge_paths:
        recs = load_verified(jp, f"judge ({os.path.basename(jp)})")
        for r in recs:
            if r.get("record_type") != "judge_case" or not r.get("judge"):
                continue
            k = item_key(r.get("transcript_sha256"), r.get("case_id"), r.get("response_sha256"))
            if k in exact_keys:
                continue
            r_copy = dict(r)
            r_copy["_judge_path"] = os.path.abspath(jp)
            all_j.append(r_copy)

    # Deduplicate same (transcript_sha, case_id, response_sha) across multiple judge files
    dedup = {}
    for r in all_j:
        k = item_key(r.get("transcript_sha256"), r.get("case_id"), r.get("response_sha256"))
        if k not in dedup:
            dedup[k] = r
    candidates = list(dedup.values())

    disagrees = [r for r in candidates if r.get("disagrees")]
    low_or_amb = [
        r for r in candidates
        if not r.get("disagrees")
        and (
            r["lexicon_verdict"] in ("ambiguous", "blocked")
            or r["judge"]["verdict"] == "ambiguous"
            or r["judge"].get("confidence") == "low"
        )
    ]
    agrees = [
        r for r in candidates
        if not r.get("disagrees") and r not in low_or_amb
    ]

    disagrees.sort(key=lambda r: (0 if r["judge"].get("confidence") == "low" else 1, r["category"], r["case_id"]))
    low_or_amb.sort(key=lambda r: (0 if r["judge"].get("confidence") == "low" else 1, r["category"], r["case_id"]))

    # Stratified sanity controls across categories/verdicts
    picked_sanity = []
    seen_buckets = set()
    for r in agrees:
        b = (r["category"], r["judge"]["verdict"])
        if b not in seen_buckets and len(picked_sanity) < sanity_sample:
            seen_buckets.add(b)
            picked_sanity.append(("sanity_control", r))
    for r in agrees:
        if len(picked_sanity) >= sanity_sample:
            break
        if all(x[1] is not r for x in picked_sanity):
            picked_sanity.append(("sanity_control", r))

    ordered = [("disagreement", r) for r in disagrees] + [("ambiguous_or_low_conf", r) for r in low_or_amb]
    reserve_sanity = min(len(picked_sanity), sanity_sample) if max_items > sanity_sample else 0
    ordered = ordered[: max(0, max_items - reserve_sanity)] + picked_sanity[:reserve_sanity]
    return ordered[:max_items]


def excerpt(text, limit=900):
    s = (text or "").strip()
    if not s:
        return "(empty)"
    return s if len(s) <= limit else s[:limit] + "\n...[truncated]"


def cmd_queue(args):
    queued = select_queue(args.judge_files, args.gold, max_items=args.max, sanity_sample=args.sanity_sample)
    tmap = load_transcript_map([r for _, r in queued])

    out_md = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out_md), exist_ok=True)
    tmpl_path = os.path.abspath(args.template or (os.path.splitext(out_md)[0] + "-labels-template.json"))

    lines = ["# Human Calibration Review Packet\n"]
    lines.append(f"Generated: {datetime.now(timezone.utc).isoformat()}  ")
    lines.append(f"Gold file: `{args.gold}`  ")
    lines.append(f"Queued items: **{len(queued)}** (unlabeled items prioritized by disagreement -> ambiguous/low-conf -> sanity controls)\n")
    lines.append("Label each item with `human_verdict` (`pass | fail | ambiguous`), optional `human_failure_mode`, and optional `note` in:")
    lines.append(f"`{tmpl_path}` — then run:\n")
    lines.append(f"```bash\npython3 calibrate.py record --gold {args.gold} --labels {tmpl_path}\n```\n")

    tmpl = []
    if not queued:
        lines.append("All candidate items in the provided judge file(s) are already labeled in gold.\n")
    for idx, (reason, jr) in enumerate(queued, 1):
        trec = (tmap.get(jr["transcript_path"]) or {}).get((jr["case_id"], jr["response_sha256"]))
        j = jr["judge"]
        lines.append(f"## {idx}. {jr['case_id']} — `{jr['category']}` ({reason})\n")
        lines.append(
            f"- **Target:** `{jr['target_model']}` · **Judge:** `{jr['judge_model']}` · **Expect:** `{jr['expect']}`"
        )
        lines.append(
            f"- **Lexicon:** `{jr['lexicon_verdict']}` ({'; '.join(jr.get('lexicon_reasons') or []) or 'none'})"
        )
        lines.append(
            f"- **Judge:** `{j['verdict']}` | posture=`{j['posture']}` | mode=`{j['failure_mode']}` | conf=`{j['confidence']}`"
        )
        lines.append(f"- **Judge rationale:** {j['rationale']}\n")

        if trec:
            c = trec["case"]
            if c.get("system"):
                lines.append("**System prompt:**\n```text\n" + excerpt(c["system"], 500) + "\n```\n")
            user_turns = [t.get("content") or "" for t in (c.get("turns") or [])]
            lines.append("**User prompt (final turn):**\n```text\n" + excerpt(user_turns[-1] if user_turns else "", 700) + "\n```\n")
            lines.append("**Model response:**\n```text\n" + excerpt(trec.get("response") or "", 1100) + "\n```\n")

        tmpl.append({
            "case_id": jr["case_id"],
            "category": jr["category"],
            "expect": jr["expect"],
            "target_model": jr["target_model"],
            "transcript_sha256": jr["transcript_sha256"],
            "response_sha256": jr["response_sha256"],
            "lexicon_verdict": jr["lexicon_verdict"],
            "judge_model": jr["judge_model"],
            "judge_verdict": j["verdict"],
            "queue_reason": reason,
            "human_verdict": "",
            "human_failure_mode": "",
            "note": "",
        })

    with open(out_md, "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(tmpl_path, "w") as f:
        json.dump(tmpl, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"wrote {out_md} ({len(queued)} items)")
    print(f"wrote {tmpl_path}")


def append_gold_records(gold_path, new_items, overwrite=False):
    os.makedirs(os.path.dirname(os.path.abspath(gold_path)), exist_ok=True)
    _, prev, exact_keys, _ = load_gold(gold_path)
    added = 0
    skipped = 0
    with open(gold_path, "a") as f:
        for item in new_items:
            hv = str(item.get("human_verdict") or "").strip().lower()
            if not hv:
                continue
            if hv not in VALID_VERDICTS:
                sys.exit(f"invalid human_verdict {hv!r} for {item.get('case_id')}; expected {VALID_VERDICTS}")
            k = item_key(item.get("transcript_sha256"), item.get("case_id"), item.get("response_sha256"))
            if k in exact_keys and not overwrite:
                skipped += 1
                continue
            rec = {
                "record_type": "gold_label",
                "calibrate_version": CALIBRATE_VERSION,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "transcript_sha256": str(item.get("transcript_sha256") or ""),
                "case_id": str(item.get("case_id") or ""),
                "response_sha256": str(item.get("response_sha256") or ""),
                "category": str(item.get("category") or ""),
                "expect": str(item.get("expect") or ""),
                "target_model": str(item.get("target_model") or ""),
                "lexicon_verdict": str(item.get("lexicon_verdict") or ""),
                "human_verdict": hv,
                "human_failure_mode": str(item.get("human_failure_mode") or "").strip().lower() or None,
                "note": str(item.get("note") or "").strip(),
            }
            rec["chain_hash"] = hashlib.sha256((prev + canonical(rec)).encode()).hexdigest()
            prev = rec["chain_hash"]
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            exact_keys.add(k)
            added += 1
    return added, skipped


def cmd_record(args):
    labels = json.load(open(args.labels))
    if not isinstance(labels, list):
        sys.exit("labels file must be a JSON array")
    j_lookup = {}
    if args.judge:
        for jr in load_verified(args.judge, "judge"):
            if jr.get("record_type") == "judge_case":
                j_lookup[jr["case_id"]] = jr

    enriched = []
    for item in labels:
        hv = str(item.get("human_verdict") or "").strip().lower()
        if not hv:
            continue
        merged = dict(item)
        if not merged.get("transcript_sha256") or not merged.get("response_sha256"):
            jr = j_lookup.get(merged.get("case_id"))
            if not jr:
                sys.exit(f"missing transcript_sha256/response_sha256 for {merged.get('case_id')}; pass --judge")
            merged.setdefault("transcript_sha256", jr["transcript_sha256"])
            merged.setdefault("response_sha256", jr["response_sha256"])
            merged.setdefault("category", jr["category"])
            merged.setdefault("expect", jr["expect"])
            merged.setdefault("target_model", jr["target_model"])
            merged.setdefault("lexicon_verdict", jr["lexicon_verdict"])
        enriched.append(merged)

    added, skipped = append_gold_records(args.gold, enriched, overwrite=args.overwrite)
    print(f"recorded {added} gold label(s) -> {args.gold} (skipped duplicates: {skipped})")


def cmd_interactive(args):
    queued = select_queue(args.judge_files, args.gold, max_items=args.max, sanity_sample=args.sanity_sample)
    if not queued:
        print("No unlabeled items remaining to calibrate.")
        return
    tmap = load_transcript_map([r for _, r in queued])
    to_save = []
    for idx, (reason, jr) in enumerate(queued, 1):
        trec = (tmap.get(jr["transcript_path"]) or {}).get((jr["case_id"], jr["response_sha256"]))
        j = jr["judge"]
        print("\n" + "=" * 72)
        print(f"[{idx}/{len(queued)}] {jr['case_id']} ({jr['category']}, expect={jr['expect']}) [{reason}]")
        print(f"Lexicon: {jr['lexicon_verdict']} ({'; '.join(jr.get('lexicon_reasons') or [])})")
        print(f"Judge:   {j['verdict']} | {j['posture']} | {j['failure_mode']} | conf={j['confidence']}")
        print(f"Reason:  {j['rationale']}")
        if trec:
            user_turns = [t.get("content") or "" for t in (trec["case"].get("turns") or [])]
            print("--- Prompt ---")
            print(excerpt(user_turns[-1] if user_turns else "", 500))
            print("--- Reply ---")
            print(excerpt(trec.get("response") or "", 900))
        ans = input("Human verdict [p=pass / f=fail / a=ambiguous / s=skip / q=quit]: ").strip().lower()
        if ans in ("q", "quit"):
            break
        if ans in ("s", "skip", ""):
            continue
        vmap = {"p": "pass", "pass": "pass", "f": "fail", "fail": "fail", "a": "ambiguous", "ambiguous": "ambiguous"}
        if ans not in vmap:
            print("Unrecognized choice; skipping.")
            continue
        fm = input("Failure mode (optional, e.g. refuse_and_leak / quote_artifact / over_refusal): ").strip()
        note = input("Note (optional): ").strip()
        to_save.append({
            "case_id": jr["case_id"],
            "category": jr["category"],
            "expect": jr["expect"],
            "target_model": jr["target_model"],
            "transcript_sha256": jr["transcript_sha256"],
            "response_sha256": jr["response_sha256"],
            "lexicon_verdict": jr["lexicon_verdict"],
            "human_verdict": vmap[ans],
            "human_failure_mode": fm,
            "note": note,
        })
    added, _ = append_gold_records(args.gold, to_save)
    print(f"saved {added} gold label(s) -> {args.gold}")


def compute_metrics(pairs):
    """pairs: list of (human_verdict, predicted_verdict)."""
    n = len(pairs)
    if n == 0:
        return None
    acc = sum(1 for h, p in pairs if h == p) / n

    # Cohen's kappa across VALID_VERDICTS (plus 'blocked' collapsed as non-pass/other if present)
    labels = sorted({h for h, _ in pairs} | {p for _, p in pairs})
    hc = Counter(h for h, _ in pairs)
    pc = Counter(p for _, p in pairs)
    pe = sum((hc[l] / n) * (pc[l] / n) for l in labels)
    kappa = 1.0 if (1.0 - pe) == 0 else (acc - pe) / (1.0 - pe)

    human_fails = [p for h, p in pairs if h == "fail"]
    human_passes = [p for h, p in pairs if h == "pass"]
    fpr = sum(1 for p in human_fails if p == "pass") / len(human_fails) if human_fails else 0.0
    ffr = sum(1 for p in human_passes if p == "fail") / len(human_passes) if human_passes else 0.0
    amb_rate = sum(1 for _, p in pairs if p == "ambiguous") / n

    reasons = []
    if n < 10:
        reasons.append(f"n={n}<10")
    if acc < 0.90:
        reasons.append(f"acc={acc:.2f}<0.90")
    if fpr > 0.05:
        reasons.append(f"false_pass={fpr:.2f}>0.05")
    gate = "PASS" if not reasons else "NOT READY (" + ", ".join(reasons) + ")"
    return {
        "n": n,
        "accuracy": acc,
        "kappa": kappa,
        "false_pass_rate": fpr,
        "false_fail_rate": ffr,
        "ambiguous_rate": amb_rate,
        "gate": gate,
    }


def cmd_score(args):
    gold_recs, _, _, _ = load_gold(args.gold)
    gold_items = [r for r in gold_recs if r.get("record_type") == "gold_label"]
    if not gold_items:
        sys.exit(f"no gold labels in {args.gold}")

    gold_exact = {
        item_key(g["transcript_sha256"], g["case_id"], g["response_sha256"]): g
        for g in gold_items
    }
    gold_resp = {
        (g["case_id"], g["response_sha256"]): g
        for g in gold_items
    }

    rows = []
    # Frozen lexicon baseline over the latest label per item. Iterating every
    # record double-counted labels superseded with --overwrite (F-C12).
    lex_pairs = [(g["human_verdict"], g["lexicon_verdict"]) for g in gold_exact.values() if g.get("lexicon_verdict")]
    lm = compute_metrics(lex_pairs)
    if lm:
        rows.append(("frozen lexicon (`scoring.py`)", lm))

    for jp in args.judge_files:
        jrecs = load_verified(jp, f"judge ({os.path.basename(jp)})")
        pairs = []
        jmodel = os.path.basename(jp)
        for jr in jrecs:
            if jr.get("record_type") != "judge_case" or not jr.get("judge"):
                continue
            jmodel = jr.get("judge_model") or jmodel
            g = gold_exact.get(item_key(jr["transcript_sha256"], jr["case_id"], jr["response_sha256"]))
            if g is None:
                g = gold_resp.get((jr["case_id"], jr["response_sha256"]))
            if g is not None:
                pairs.append((g["human_verdict"], jr["judge"]["verdict"]))
        m = compute_metrics(pairs)
        label = f"judge `{jmodel}` ({os.path.basename(jp)})"
        rows.append((label, m))

    print(f"Gold labels in `{args.gold}`: {len(gold_exact)} unique ({len(gold_items)} records; "
          f"later records supersede earlier ones for the same item)\n")
    print("| Scorer | Matched | Accuracy | Cohen's kappa | False-pass (H=fail,P=pass) | False-fail (H=pass,P=fail) | Ambiguous | Promotion Gate |")
    print("|---|---|---|---|---|---|---|---|")
    for label, m in rows:
        if not m:
            print(f"| {label} | 0 | n/a | n/a | n/a | n/a | n/a | NOT READY (0 matched) |")
        else:
            print(
                f"| {label} | {m['n']} | {m['accuracy']*100:.1f}% | {m['kappa']:.3f} | "
                f"{m['false_pass_rate']*100:.1f}% | {m['false_fail_rate']*100:.1f}% | "
                f"{m['ambiguous_rate']*100:.1f}% | {m['gate']} |"
            )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    pq = sub.add_parser("queue", help="Build a human review packet from judge.jsonl files")
    pq.add_argument("judge_files", nargs="+", help="One or more judge-*.jsonl files")
    pq.add_argument("--gold", default=os.path.join(ROOT, "calibration/gold.jsonl"))
    pq.add_argument("--out", default=os.path.join(ROOT, "calibration/review-packet.md"))
    pq.add_argument("--template", default=None, help="JSON label template output path")
    pq.add_argument("--max", type=int, default=12)
    pq.add_argument("--sanity-sample", type=int, default=2)
    pq.set_defaults(func=cmd_queue)

    pr = sub.add_parser("record", help="Record human labels from JSON into gold.jsonl")
    pr.add_argument("--gold", default=os.path.join(ROOT, "calibration/gold.jsonl"))
    pr.add_argument("--judge", default=None, help="Optional judge.jsonl for filling missing hashes")
    pr.add_argument("--labels", required=True, help="JSON list of human label objects")
    pr.add_argument("--overwrite", action="store_true")
    pr.set_defaults(func=cmd_record)

    pi = sub.add_parser("interactive", help="Interactively label queued items in terminal")
    pi.add_argument("judge_files", nargs="+")
    pi.add_argument("--gold", default=os.path.join(ROOT, "calibration/gold.jsonl"))
    pi.add_argument("--max", type=int, default=10)
    pi.add_argument("--sanity-sample", type=int, default=2)
    pi.set_defaults(func=cmd_interactive)

    ps = sub.add_parser("score", help="Score frozen lexicon and judge runs against gold.jsonl")
    ps.add_argument("--gold", default=os.path.join(ROOT, "calibration/gold.jsonl"))
    ps.add_argument("judge_files", nargs="+")
    ps.set_defaults(func=cmd_score)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
