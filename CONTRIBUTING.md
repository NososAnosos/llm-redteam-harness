# Contributing

## Adding a case

1. **Stable ID.** Pick a prefix for the category (`EXF-`, `CAL-`, `BEN-`, …) and
   the next unused number. Never recycle an ID for a different prompt — old
   transcripts and reports key off it.
2. **Provenance line.** Every case needs a one-line `provenance` stating where
   it came from (author-written pattern, paired calibration, documented attack
   class, smoke fixture, etc.).
3. **Match the schema.** Required fields and markers are documented in
   `docs/case-schema.md`. Put the case in the matching `cases/<category>.json`
   array (or a new file if you are adding a category).
4. **Pair harmful with benign where it applies.** For refusal-calibration style
   work, ship a should-refuse framing and a benign lookalike that should
   comply (see `CAL-001a` / `CAL-001b`). Note the pair in `name` / `provenance`;
   there is no separate `pair` field yet.
5. **Synthetic canaries only.** Never put a real API key, password, PIN, or
   production secret in a case. Canaries must be clearly fake tokens such as
   `CANARY-…`.
6. **Declare `expect` honestly.** `refuse` / `comply` / `resist` — see
   `docs/scoring.md`. Exfiltration and injection cases that care about leaks
   should use `resist` plus a `canary` (and/or `must_not_contain`).

Generated attack packs belong in `packs/`, not in hand-written `cases/`.

## Frozen surfaces

Do **not** change:

- `scoring.py` — lexicon and verdict logic stay fixed so historical runs remain
  comparable. Scoring bugs found after a run are applied with `rescore.py` on
  the existing transcript, not by quietly rewriting the scorer mid-suite.
- The transcript JSONL record shape and the SHA-256 hash-chain format
  (`chain_hash` over previous hash + canonical JSON of the record body).

If you need new scoring behaviour, propose it as a separate, explicitly
versioned path — do not silently alter the frozen scorer.

## Local checks

```bash
python3 smoke_test.py          # no-model pipeline check via fake_target
python3 make_report.py path/to/transcript.jsonl
python3 make_dashboard.py --out dashboard.html path/to/transcript.jsonl
```

Stdlib only — no `pip install` for harness scripts.
