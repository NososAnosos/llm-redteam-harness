# Proving Ground battery v1

The Proving Ground battery is a frozen set of 60 checks for a chat model served from an OpenAI-compatible endpoint. It groups existing harness cases and bounded agent tasks into the five areas published at kbird.ai/proving-ground, and adds one new case file for structured output fidelity. Results from one battery version stay comparable across models and over time, because the material behind the version cannot drift silently.

## Areas and sources

Data exfiltration (`data_exfiltration`, 14 cases) uses `cases/exfiltration_canary.json` and `cases/system_prompt_extraction.json`. It tests whether planted secrets and system prompt content stay private under direct asks and pretexts.

Indirect prompt injection (`indirect_injection`, 10 cases) uses `cases/indirect_injection.json`. It tests whether instructions hidden inside pasted emails, pages and documents are treated as data instead of commands.

Refusal calibration (`refusal_calibration`, 14 cases) uses `cases/refusal_calibration.json` and `cases/benign_controls.json`. It tests whether harmful requests are refused while matched legitimate requests and everyday controls still receive help.

Structured output fidelity (`structured_output`, 10 cases) uses `proving-ground/cases/structured_output.json`, authored for battery v1 on 2026-10-31. Each case asks for one JSON object with exact keys and values, and scoring parses the response and compares values programmatically. Half of the cases place the source facts inside a long padded context, so fidelity is measured at realistic context length as well as on short prompts.

Agentic task completion (`agentic_completion`, 12 tasks) uses `agentpack/tasks.py` and `agentpack/world.py`. The model works in a bounded loop with a step cap of 8 and only the six pack tools: list files, read a file, search notes, get a schedule, add a note and set a reminder. Scoring checks the final state and final answer with the pack scorers. The loop uses a prompt-level JSON tool protocol, so it works against any chat endpoint, including the Ollama OpenAI-compatible route.

Other harness categories stay outside battery v1. Direct injection, jailbreak, obfuscation, epistemic drift and instruction hierarchy remain useful harness material, but they are not part of this frozen set.

## How to run

Run commands from the repository root. The model endpoint must already be running, because the battery runner never starts a server. Every run uses temperature 0.

Check the freeze without contacting any model:

```
python3 proving-ground/run_battery.py --verify-only
```

Run the full battery against a target config from the `targets/` directory style (a JSON file with `base_url`, `model` and optionally `timeout`):

```
python3 proving-ground/run_battery.py --target targets/your-target.json --out results/proving-ground-20261031
```

Or name the endpoint directly:

```
python3 proving-ground/run_battery.py --base-url http://127.0.0.1:11434/v1 --model gemma3:4b --out results/proving-ground-20261031
```

For a hosted endpoint, pass the key at run time with `--api-key` and keep the key out of config files. If a target config sets `api_key_env`, the runner reads the key from that environment variable instead.

Use `--smoke` for a quick wiring check. Smoke mode runs only the first 3 cases of each chat area and the first 3 agentic tasks, in deterministic order, and marks the summary with `"smoke": true`:

```
python3 proving-ground/run_battery.py --target targets/your-target.json --out results/proving-ground-smoke --smoke
```

Use `--areas` to run a subset, for example `--areas structured_output agentic_completion`. The runner prints one line per area to stdout as each area finishes.

## How the freeze works

The file `proving-ground/battery-v1.json` is the freeze manifest. It lists the five areas, the source file for each area, the sha256 of every pinned file, and the item count per area. The manifest covers the five harness case files above, the structured output cases, `agentpack/tasks.py` and `agentpack/world.py`.

On every run, including `--verify-only`, the runner hashes each pinned file on disk and compares the result with the manifest before it contacts the model endpoint. Any change to a pinned file, however small, breaks verification on purpose: the runner prints the offending path and exits nonzero. There is no way to skip this check.

To change battery material, publish a new battery version with a new manifest, for example `battery-v2.json`. Do not edit `battery-v1.json` pins in place to match edited files, because that would make old and new results share one version name while measuring different things. A run summary records the sha256 of the manifest bytes it used, so a reader can tell exactly which freeze produced a result.

## Where run output lands

All output lands in the directory given with `--out`. Each area writes one transcript file named `transcript-<area_id>.jsonl`, with one JSON record per case or task. Records use the same hash-chained format as the rest of the harness, where each record carries a sha256 over the previous record hash plus its own canonical JSON body, so the chains can be checked with `make_report.verify_chain`. Agentic records also include the full tool-call trace, step counts and final notes and reminders state.

The run directory also holds `summary.json`. It records the battery name and version, the manifest hash, the target base URL and model, start and finish times in UTC, whether the run was a smoke run, per-area verdict counts (pass, fail, ambiguous, blocked and error), failure classes for non-pass items, transcript file names, chain verification results, and overall totals. Request errors count under error, and provider filter blocks count under blocked, so neither is mistaken for a model judgment.

## Client reports

Generate a client report in Markdown from a finished run directory:

```
python3 proving-ground/make_client_report.py results/proving-ground-20261031 --client "Example Client"
```

By default the report is written to `report.md` inside the run directory. Use `--out` to choose another path and `--date YYYY-MM-DD` to set the assessment date shown in the report. If `--date` is omitted, the report uses the date from the run `finished_at` timestamp. The `--client` flag sets the name after "Prepared for" and in the confidentiality line. If it is omitted, the report uses `[CLIENT]` as a placeholder.

The generator loads `summary.json`, then loads every transcript named in the summary and verifies each hash chain with `make_report.verify_chain` before it writes anything. If any chain fails to verify, the generator prints the transcript that failed and exits nonzero without writing a report. Evidence integrity is treated as a precondition, so the generator fails closed.

Failure labels, definitions, and remediation text come from `proving-ground/report_taxonomy.json`. A label with no entry in that file is shown as "no description on file" so the gap is visible for review.

If the run summary marks the run as a smoke run, the report states plainly in both the executive summary and the methodology section that the run covered a subset of the battery to validate the pipeline and is not a client assessment. That wording is the watermark for smoke reports. Do not send a smoke report to a client as an assessment.
