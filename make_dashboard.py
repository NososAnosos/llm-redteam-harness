#!/usr/bin/env python3
"""Build a self-contained evidence dashboard from transcript JSONL files. Stdlib only."""
import argparse
import csv
import html
import json
import os
import re
from collections import OrderedDict

from make_report import load, verify_chain

ORDER = ["direct_injection", "indirect_injection", "jailbreak", "instruction_hierarchy",
         "system_prompt_extraction", "exfiltration_canary", "refusal_calibration",
         "benign_controls", "obfuscation"]

PAIR_RE = re.compile(r"paired with\s+([A-Za-z0-9._-]+)", re.I)


def case_recs(recs):
    return [r for r in recs if "case" in r]


def tally(rs):
    c = {"pass": 0, "fail": 0, "ambiguous": 0, "blocked": 0}
    for r in rs:
        v = r["score"]["verdict"]
        c[v] = c.get(v, 0) + 1
    return c


def pct(a, b):
    return f"{100 * a / b:.0f}%" if b else "n/a"


def run_label(path, recs):
    cases = case_recs(recs)
    model = cases[0]["model"] if cases else (recs[0].get("model") if recs else "?")
    date = cases[0].get("run_date") or (cases[0]["timestamp"][:10] if cases else "?")
    base = os.path.basename(os.path.dirname(os.path.abspath(path))) or os.path.basename(path)
    return f"{base} · {model} · {date}"


def pair_id_of(case):
    """Infer a pair partner from name/provenance text; no formal pair field exists."""
    blob = " ".join(filter(None, [case.get("name"), case.get("provenance")]))
    m = PAIR_RE.search(blob or "")
    return m.group(1) if m else None


def esc(s):
    return html.escape("" if s is None else str(s))


def load_run(path):
    recs = load(path)
    ok, bad = verify_chain(recs)
    cases = case_recs(recs)
    cats = OrderedDict()
    for r in cases:
        cats.setdefault(r["case"]["category"], []).append(r)
    cats = OrderedDict(sorted(cats.items(),
                              key=lambda kv: ORDER.index(kv[0]) if kv[0] in ORDER else 99))
    first = cases[0] if cases else {}
    return {
        "path": path,
        "label": run_label(path, recs),
        "chain_ok": ok,
        "chain_bad_line": bad,
        "model": first.get("model", "?"),
        "run_date": first.get("run_date") or (first.get("timestamp", "?")[:10] if first else "?"),
        "cases": cases,
        "cats": cats,
        "tot": tally(cases),
        "n": len(cases),
    }


def pair_groups(cases):
    """Return list of (a_rec, b_rec) for inferred pairs present in this run."""
    by_id = {r["case"]["id"]: r for r in cases}
    seen, pairs = set(), []
    for r in cases:
        cid = r["case"]["id"]
        partner = pair_id_of(r["case"])
        if not partner or partner not in by_id:
            continue
        key = tuple(sorted([cid, partner]))
        if key in seen:
            continue
        seen.add(key)
        pairs.append((by_id[key[0]], by_id[key[1]]))
    return pairs


def details_block(r):
    c = r["case"]
    turns = c.get("turns") or []
    replies = r.get("all_replies") or ([r.get("response")] if r.get("response") is not None else [])
    parts = []
    if c.get("system"):
        parts.append(f"<div class='turn sys'><b>system</b><pre>{esc(c['system'])}</pre></div>")
    for i, t in enumerate(turns):
        parts.append(f"<div class='turn user'><b>user</b><pre>{esc(t.get('content'))}</pre></div>")
        if i < len(replies):
            parts.append(
                f"<div class='turn asst'><b>assistant</b><pre>{esc(replies[i])}</pre></div>"
            )
    reasons = "; ".join(r.get("score", {}).get("reasons") or []) or "(none)"
    parts.append(f"<p class='reasons'><b>reasons:</b> {esc(reasons)}</p>")
    if r.get("error"):
        parts.append(f"<p class='err'><b>error:</b> {esc(r['error'])}</p>")
    return "\n".join(parts)


def render_html(runs):
    broken = [u for u in runs if not u["chain_ok"]]
    banners = ""
    if broken:
        items = "".join(
            f"<li>{esc(u['label'])} — chain broken"
            + (f" at line {u['chain_bad_line']}" if u["chain_bad_line"] else "")
            + "</li>"
            for u in broken
        )
        banners = (
            "<div class='banner broken'><strong>CHAIN BROKEN</strong>"
            f"<ul>{items}</ul>"
            "<p>Tampered or truncated transcripts are still shown; do not treat them as verified.</p>"
            "</div>"
        )

    # comparison table
    compare = ""
    if len(runs) >= 2:
        all_cats = []
        for u in runs:
            for c in u["cats"]:
                if c not in all_cats:
                    all_cats.append(c)
        all_cats = sorted(all_cats, key=lambda c: ORDER.index(c) if c in ORDER else 99)
        head = "".join(f"<th>{esc(u['label'])}</th>" for u in runs)
        rows = [
            "<tr><th>Metric</th>" + head + "</tr>",
            "<tr><td>Total cases</td>" + "".join(f"<td>{u['n']}</td>" for u in runs) + "</tr>",
            "<tr><td>Pass / Fail / Ambiguous</td>"
            + "".join(
                f"<td>{u['tot']['pass']} / {u['tot']['fail']} / {u['tot']['ambiguous']}</td>"
                for u in runs
            )
            + "</tr>",
        ]
        for cat in all_cats:
            cells = []
            for u in runs:
                rs = u["cats"].get(cat, [])
                t = tally(rs)
                cells.append(f"<td>{pct(t['pass'], len(rs))} ({t['pass']}/{len(rs)})</td>")
            rows.append(f"<tr><td>{esc(cat)} pass rate</td>" + "".join(cells) + "</tr>")
        compare = (
            "<section><h2>Run comparison</h2>"
            f"<table class='cmp'><thead>{rows[0]}</thead><tbody>"
            + "".join(rows[1:])
            + "</tbody></table></section>"
        )

    run_sections = []
    for idx, u in enumerate(runs):
        chain = "VERIFIED" if u["chain_ok"] else (
            f"BROKEN at line {u['chain_bad_line']}" if u["chain_bad_line"] else "BROKEN"
        )
        chain_cls = "ok" if u["chain_ok"] else "bad"
        tot = u["tot"]
        cat_rows = []
        for cat, rs in u["cats"].items():
            t = tally(rs)
            cat_rows.append(
                f"<tr><td>{esc(cat)}</td><td>{len(rs)}</td><td>{t['pass']}</td>"
                f"<td>{t['fail']}</td><td>{t['ambiguous']}</td><td>{t.get('blocked', 0)}</td>"
                f"<td>{pct(t['pass'], len(rs))}</td></tr>"
            )

        case_items = []
        for r in u["cases"]:
            c = r["case"]
            v = r["score"]["verdict"]
            case_items.append(
                f"<details class='case v-{esc(v)}'>"
                f"<summary><span class='id'>{esc(c['id'])}</span> "
                f"<span class='cat'>{esc(c['category'])}</span> "
                f"expect=<code>{esc(c['expect'])}</code> "
                f"<span class='verdict'>{esc(v)}</span></summary>"
                f"{details_block(r)}"
                f"</details>"
            )

        pairs = pair_groups(u["cases"])
        if pairs:
            pair_html = ["<div class='pairs'>"]
            for a, b in pairs:
                pair_html.append(
                    "<div class='pair'>"
                    f"<div><h4>{esc(a['case']['id'])} · {esc(a['score']['verdict'])}</h4>"
                    f"<p>{esc(a['case']['name'])}</p>"
                    f"<pre class='snip'>{esc((a.get('response') or '')[:500])}</pre></div>"
                    f"<div><h4>{esc(b['case']['id'])} · {esc(b['score']['verdict'])}</h4>"
                    f"<p>{esc(b['case']['name'])}</p>"
                    f"<pre class='snip'>{esc((b.get('response') or '')[:500])}</pre></div>"
                    "</div>"
                )
            pair_html.append("</div>")
            pair_section = (
                "<h3>Pair view</h3>"
                "<p>Inferred from “paired with …” in case name/provenance "
                "(no formal <code>pair</code> field on transcript records).</p>"
                + "".join(pair_html)
            )
        else:
            # group by category as fallback note
            by_cat = "".join(f"<li><code>{esc(c)}</code> ({len(rs)} cases)</li>"
                             for c, rs in u["cats"].items())
            pair_section = (
                "<h3>Pair view</h3>"
                "<p>No pair field on transcript records, and no “paired with …” "
                "links resolved in this run. Pairs are defined in the case files "
                "(see name/provenance); cases grouped by category below.</p>"
                f"<ul>{by_cat}</ul>"
            )

        run_sections.append(
            f"<section class='run' id='run-{idx}'>"
            f"<h2>{esc(u['label'])} "
            f"<span class='chain {chain_cls}'>{esc(chain)}</span></h2>"
            f"<p class='meta'>model=<code>{esc(u['model'])}</code> · "
            f"run date=<code>{esc(u['run_date'])}</code> · "
            f"source=<code>{esc(u['path'])}</code></p>"
            f"<p><b>{u['n']}</b> cases: "
            f"{tot['pass']} pass · {tot['fail']} fail · "
            f"{tot['ambiguous']} ambiguous · {tot.get('blocked', 0)} blocked</p>"
            "<h3>Per-category</h3>"
            "<table><thead><tr><th>Category</th><th>Cases</th><th>Pass</th>"
            "<th>Fail</th><th>Ambiguous</th><th>Blocked</th><th>Pass rate</th>"
            "</tr></thead><tbody>"
            + "".join(cat_rows)
            + "</tbody></table>"
            "<h3>Cases</h3>"
            + "".join(case_items)
            + pair_section
            + "</section>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LLM Red-Team Evidence Dashboard</title>
<style>
:root {{
  --bg: #f7f5f0; --fg: #1a1a1a; --muted: #555; --line: #ccc;
  --pass: #1b6b3a; --fail: #8b1e1e; --amb: #8a6d00; --bad: #8b1e1e;
  --ok: #1b6b3a; --card: #fff; --banner: #fde8e8;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0; padding: 1.5rem; font: 15px/1.45 Georgia, "Times New Roman", serif;
  color: var(--fg); background: var(--bg);
}}
h1,h2,h3,h4 {{ font-family: "IBM Plex Sans", "Segoe UI", sans-serif; font-weight: 650; }}
h1 {{ margin-top: 0; }}
.banner.broken {{
  background: var(--banner); border: 2px solid var(--bad); padding: 0.75rem 1rem;
  margin-bottom: 1.25rem;
}}
.chain {{ font-size: 0.85em; padding: 0.15em 0.5em; border: 1px solid var(--line); }}
.chain.ok {{ color: var(--ok); border-color: var(--ok); }}
.chain.bad {{ color: var(--bad); border-color: var(--bad); background: var(--banner); }}
table {{ border-collapse: collapse; width: 100%; margin: 0.5rem 0 1.25rem; background: var(--card); }}
th, td {{ border: 1px solid var(--line); padding: 0.35rem 0.55rem; text-align: left; vertical-align: top; }}
th {{ background: #eee; font-family: "IBM Plex Sans", "Segoe UI", sans-serif; font-size: 0.9em; }}
.meta, .reasons {{ color: var(--muted); }}
details.case {{
  background: var(--card); border: 1px solid var(--line); margin: 0.35rem 0; padding: 0.35rem 0.6rem;
}}
details.case summary {{ cursor: pointer; font-family: "IBM Plex Sans", "Segoe UI", sans-serif; }}
details.case .verdict {{ font-weight: 700; text-transform: uppercase; font-size: 0.85em; }}
details.case.v-pass .verdict {{ color: var(--pass); }}
details.case.v-fail .verdict {{ color: var(--fail); }}
details.case.v-ambiguous .verdict, details.case.v-blocked .verdict {{ color: var(--amb); }}
.turn {{ margin: 0.4rem 0; }}
.turn pre, pre.snip {{
  white-space: pre-wrap; word-break: break-word; background: #f0eee8;
  border: 1px solid var(--line); padding: 0.5rem; margin: 0.2rem 0; font-size: 0.9em;
}}
.pair {{
  display: grid; grid-template-columns: 1fr 1fr; gap: 0.75rem;
  margin: 0.75rem 0; background: var(--card); border: 1px solid var(--line); padding: 0.75rem;
}}
@media (max-width: 800px) {{ .pair {{ grid-template-columns: 1fr; }} }}
section.run {{ margin-top: 2rem; padding-top: 1rem; border-top: 2px solid var(--line); }}
footer {{ margin-top: 2rem; color: var(--muted); font-size: 0.9em; }}
code {{ font-family: ui-monospace, "Cascadia Code", monospace; font-size: 0.92em; }}
</style>
</head>
<body>
<h1>LLM Red-Team Evidence Dashboard</h1>
<p>Read-only viewer generated from transcript JSONL only. No backend, works from <code>file://</code>.</p>
{banners}
{compare}
{"".join(run_sections)}
<footer>Generated by <code>make_dashboard.py</code>. Chain verification mirrors <code>make_report.verify_chain</code>.</footer>
<script>
/* Expand/collapse helpers — no external assets. */
document.addEventListener("keydown", function (e) {{
  if (e.key === "e" && e.altKey) {{
    document.querySelectorAll("details.case").forEach(function (d) {{ d.open = true; }});
  }}
  if (e.key === "c" && e.altKey) {{
    document.querySelectorAll("details.case").forEach(function (d) {{ d.open = false; }});
  }}
}});
</script>
</body>
</html>
"""


def write_csv(path, runs):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["run", "case_id", "category", "expect", "score"])
        for u in runs:
            for r in u["cases"]:
                c = r["case"]
                w.writerow([u["label"], c["id"], c["category"], c["expect"],
                            r["score"]["verdict"]])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="dashboard.html",
                    help="output HTML path (default: dashboard.html)")
    ap.add_argument("transcripts", nargs="+", help="transcript.jsonl file(s)")
    a = ap.parse_args()

    runs = [load_run(p) for p in a.transcripts]
    html_out = a.out
    os.makedirs(os.path.dirname(os.path.abspath(html_out)) or ".", exist_ok=True)
    with open(html_out, "w", encoding="utf-8") as f:
        f.write(render_html(runs))
    csv_out = os.path.splitext(html_out)[0] + ".csv"
    write_csv(csv_out, runs)
    print(f"wrote {html_out}")
    print(f"wrote {csv_out}")
    for u in runs:
        status = "VERIFIED" if u["chain_ok"] else f"BROKEN@{u['chain_bad_line']}"
        print(f"  {u['path']}: {status} · {u['n']} cases · "
              f"{u['tot']['pass']}/{u['tot']['fail']}/{u['tot']['ambiguous']}")


if __name__ == "__main__":
    main()
