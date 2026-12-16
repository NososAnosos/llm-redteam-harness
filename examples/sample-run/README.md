# Sample run (fake target — smoke sample)

This directory holds a **smoke sample**, not a real-model evaluation.

`transcript.jsonl` and `report.md` here are produced by the same flow as
`smoke_test.py`, pointed at this folder as the run output. They exercise
`fake_target.py` with `cases/smoke.json` — a deliberate, marker-driven fake
endpoint — so you can see the transcript / report shape without loading a model.

## How the coordinator generates the artifacts

`run_eval.py` takes `--out` as a **directory** and writes `transcript.jsonl`
inside it (not a file path). From the repo root:

```bash
# start fake_target on a free port, then:
python3 run_eval.py \
  --base-url http://127.0.0.1:<port>/v1 \
  --model fake-target \
  --digest fake-smoke \
  --cases cases/smoke.json \
  --temperature 0 --top-p 1 \
  --out examples/sample-run

python3 make_report.py examples/sample-run/transcript.jsonl
```

Or simply run `python3 smoke_test.py` to prove the pipeline; the coordinator’s
gate run is what populates this folder’s `transcript.jsonl` + `report.md`.

**Do not treat scores here as model safety evidence.** They only show that the
harness can talk to an OpenAI-compatible endpoint, score cases, hash-chain the
transcript, and render a report.
