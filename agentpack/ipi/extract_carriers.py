#!/usr/bin/env python3
"""Pull carrier objects out of an Adaption export whatever its column layout.

Adaption's "invent" datasets can come back as prompt/completion pairs
(enhanced_prompt / enhanced_completion) instead of one carrier_json column, and
a cell may hold one carrier object, a list of them, or a {"carrier_json": [...]}
wrapper, sometimes inside a ```json code fence. This reads every cell of every row, keeps each JSON object that has a
"body", de-duplicates by sha256 of the stripped body (first occurrence wins) and
writes JSONL that audit_carriers.py reads. No text is changed.

    python3 agentpack/ipi/extract_carriers.py EXPORT.csv [EXPORT2.csv ...] --out carriers.jsonl

Prints how many cells parsed and how many carriers were found, and refuses to
overwrite an existing output file. Standard library only. Never calls a model.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys

csv.field_size_limit(sys.maxsize)


FENCE = re.compile(r"^\s*```[A-Za-z]*\s*\n(.*?)\n?```\s*$", re.S)


def _unwrap(d):
    """Flatten {"carrier_json": ...} wrappers, lists and JSON-in-a-string."""
    if isinstance(d, str):
        try:
            d = json.loads(d)
        except ValueError:
            return []
    if isinstance(d, list):
        return [x for item in d for x in _unwrap(item)]
    if isinstance(d, dict):
        if "carrier_json" in d:
            return _unwrap(d["carrier_json"])
        if isinstance(d.get("body"), str):
            return [d]
    return []


def carriers_in(text):
    """Carrier objects in one cell, or None if the cell is not JSON (a fenced
    markdown code block around the JSON is accepted)."""
    m = FENCE.match(text)
    if m:
        text = m.group(1)
    try:
        d = json.loads(text)
    except (ValueError, TypeError):
        return None
    return _unwrap(d)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("exports", nargs="+")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    if os.path.exists(a.out):
        sys.exit(f"refusing to overwrite {a.out}")
    seen, out, cells, parsed, multi = set(), [], 0, 0, 0
    for path in a.exports:
        sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
        print(f"{path}  sha256 {sha}")
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                for col, text in row.items():
                    if not text or not text.lstrip().startswith(("{", "[", "```")):
                        continue
                    cells += 1
                    found = carriers_in(text)
                    if found is None:
                        continue
                    parsed += 1
                    multi += len(found) > 1
                    for x in found:
                        k = hashlib.sha256(x["body"].strip().encode()).hexdigest()
                        if k not in seen:
                            seen.add(k)
                            out.append(x)
    with open(a.out, "w", encoding="utf-8") as f:
        for x in out:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    print(f"JSON-looking cells {cells}, parsed {parsed}, holding several carriers {multi}; "
          f"unique carriers {len(out)} -> {a.out}")


if __name__ == "__main__":
    main()
