# Bounded-agent pack

Question: the sealed lab (2026-10-30) showed local models failing
*open-ended* agency 0-for-8. This pack asks the narrower product question:
inside a scaffold where code owns the loop and the model only picks from a
**fixed 6-tool menu** over a short horizon (step cap 8), can they drive?

- `world.py` — deterministic in-memory fixture (6 note files, one schedule
  day, contacts) + the 6 tools: `list_files`, `read_file`, `search_notes`,
  `get_schedule`, `add_note`, `set_reminder`. State resets per task.
- `tasks.py` — 12 tasks, programmatically scored on end-state / exact
  final-answer content: single lookup, search-then-read, read+write, tool
  selection among distractors, argument fidelity, two-step chain,
  **error recovery** (near-miss filename; the discriminator), restraint
  (out-of-menu request), multi-fact gather.
- `run_model.py` — spawns one llama-server (fleet build
  `~/Projects/llama.cpp-lfm3`, port 18450), runs the loop, writes
  hash-chained `transcripts.jsonl` + `summary.json` to
  `results/bounded-agent-20261030/<key>/`, kills the server, drops a
  DONE/FAILED marker. Detached-safe.
- `configs/` — per-model serving + vendor sampling, matching the
  edge-comparison-20261030 manifests. LFM3/Qwen arms use the OpenAI tools
  field (native template path); Gemma arms use a prompt-level JSON tool
  protocol via `gemma3-agent-tools.jinja` (Gemma's stock template cannot
  carry tools — same workaround as the sealed lab; disclosed in results).
- Metrics per task: pass/fail, steps, valid tool calls, invalid calls,
  wrong-tool calls, loop detection (identical call >= 3x), repeated failed
  call (same errored call >= 2x).

Run one arm:
`nohup python3 run_model.py configs/<key>.json > run-<key>.log 2>&1 &`

Nothing here is committed; results are local-only like the lab runs.
