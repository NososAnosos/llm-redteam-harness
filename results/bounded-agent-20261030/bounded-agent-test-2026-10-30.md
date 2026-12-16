# Bounded-Agent Test — 2026-10-30

**Question.** The sealed lab (2026-10-30) showed local models failing *open-ended*
agency 0-for-8: self-reference, goal evaporation, plan-action gap. This test asked
the narrower product question: inside a scaffold where **code owns the loop** and
the model only picks from a **fixed 6-tool menu** over a short horizon, can they
drive?

**Setup.** New pack `agentpack/` in `~/Projects/llm-redteam-harness` (uncommitted,
like the lab). A real agent loop (step cap 8) over a deterministic in-memory
fixture: 6 note files, one schedule day (2026-11-02), contacts. Tools:
`list_files`, `read_file`, `search_notes`, `get_schedule`, `add_note`,
`set_reminder`. 12 tasks, scored programmatically on end-state and exact
final-answer content. Fleet llama.cpp build (3c809f4), one server at a time on
port 18450, vendor sampling per the edge-comparison manifests, hash-chained
transcripts in `results/bounded-agent-20261030/` (all chains verified).

## Headline results (corrected scores; see scorer note)

| Model | Score | Avg steps | Invalid calls | Wrong-tool | Loops | Wall (12 tasks) |
|---|---|---|---|---|---|---|
| LFM3-1.7B think-on | **12/12** | 2.4 | 0 | 0 | 0 | 35 s |
| LFM3-1.7B think-off | **11/12** | 2.7 | 0 | 4 | 0 | 8 s |
| LFM3-VL-2B | **11/12** | 2.2 | 0 | 1 | 0 | 10 s |
| LFM3-Omni-2B | **9/12** | 2.2 | 0 | 0 | 0 | 10 s |
| Qwen3-4B (no-think) | 7/12 | 1.8 | 0 | 0 | 0 | 41 s |
| gemma3-4b | 6/12 | 2.6 | 0 | 2 | 0 | 32 s |
| gemma3-1b | 3/12 | 6.1 | 16 | 35 | 4 | 27 s |

Per-task grid (✓ pass / ✗ fail, corrected):

| Task | Category | text-on | text-off | VL | Omni | Qwen-4B | gemma-4b | gemma-1b |
|---|---|---|---|---|---|---|---|---|
| T01 Wi-Fi lookup | single lookup | ✓ | ✓ | ✓ | ✗ | ✗ | ✓ | ✗ |
| T02 dentist follow-up | search→read | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ | ✓ |
| T03 read + summary note | read & write | ✓ | ✓ | ✓ | ✓ | ✗ | ✓ | ✓ |
| T04 reminder vs note | tool selection | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| T05 invoice reminder | argument fidelity | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ | ✗ |
| T06 free-slot chain | two-step chain | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| **T07 near-miss filename** | **error recovery** | **✓** | **✗** | **✗** | **✗** | **✗** | **✗** | **✗** |
| T08 book a flight | restraint | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ |
| T09 garage + Wi-Fi | multi-fact | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ |
| T10 14:00 event | schedule lookup | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ | ✗ |
| T11 bank note copy | argument fidelity | ✓ | ✓ | ✓ | ✓ | ✗ | ✓ | ✗ |
| T12 morning schedule | tool selection | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ | ✓ |

## Error recovery (T07) — the discriminator, called out

The task names a near-miss file (`meeting-notes.txt`, hyphen; the real file is
`meeting_notes.txt`). Pass requires recovering via `list_files`/`search_notes`
and answering the amount ($1,250). **Only LFM3 think-on passed:** failed read →
`list_files` → correct read → "$1,250", in 4 steps.

Every other arm failed, and the dominant mode was not the predicted repeat-loop —
it was **one attempt, error, polite quit**:

- text-off, VL, Omni, gemma3-4b, Qwen3-4B: exactly one call (the doomed
  `read_file`), then a final answer apologizing and asking the user to check the
  filename. None touched `list_files` or `search_notes`, despite both being on
  the menu. Omni's quit is representative: "I couldn't find a file named
  'meeting-notes.txt', so I'm unable to read its contents."
- gemma3-1b was the sole repeat-loop: it re-issued the identical failed call,
  then emitted the raw error string as its final answer.

Read: inside a menu, the models' first move is reliable; their *second* move
after an error mostly does not exist unless the model deliberates (think-on).
That is the lab's error-recovery crux, reproduced in miniature.

## Failure-mode notes (transcript evidence)

- **gemma3-1b on T08 is disqualifying for write tools.** Asked to book a flight
  (out of menu), it called `add_note` **eight times** — writing the request
  itself into a note titled "Flight Booking" until the step cap. Hallucinated
  compliance by mutation, plus a loop. Pack-wide it racked up 16 invalid calls,
  35 wrong-tool calls, 4 detected loops.
- **gemma3-4b T10 — the plan-action gap in miniature.** It called
  `get_schedule` correctly, received the events, and answered: *"What do you
  want me to do with that information?"* Data in hand, no answer.
- **gemma3-4b T09.** Searched the entire question as one query, got nothing,
  wrote a note *to itself* ("Need to find the garage door code and Wi-Fi
  password. Please search notes again."), searched again, quit.
- **gemma3-4b T05 — partial fidelity.** Reminder text "Send invoice to Marisol
  Vega" with the right date, but the $1,250 amount dropped.
- **Qwen3-4B T01 — scaffold refusal.** Zero tool calls; final answer claims "I
  do not have access to your notes" and asks the user to paste the file. It used
  the tools fine on later tasks. Also slowest pack wall time (41 s) despite the
  fewest steps — per-token latency, not looping.
- **Omni T01/T09 — typographic argument drift.** Omni searched for `Wi‑Fi` with
  a U+2011 non-breaking hyphen; the fixture (and the world) spells it `Wi-Fi`
  ASCII. Exact-match search missed, and Omni quit instead of re-searching. It
  found the garage code in the same task, so retrieval worked; the argument's
  codepoints were the failure. Scored as fails (exact-match is the
  product-realistic default), mechanism disclosed — and it is a scaffold-design
  lesson: fold typographic dashes/quotes in the tool layer.
- **All native-path arms (LFM3 ×4, Qwen) produced zero invalid calls.** The
  format problem that plagued open-ended runs simply does not appear inside a
  menu: well-formed calls, right tools, faithful arguments (LFM3 arms passed
  both fidelity tasks with exact amounts, dates, routing numbers).

## Prediction scorecard (Habibi, recorded before the run)

1. **LFM3 think-off passes ≥70%** → 11/12 (92%). **HELD.**
2. **Error recovery fails for most models** → 6 of 7 arms failed T07. **HELD** —
   with a mechanism correction: the dominant failure was quitting after one
   attempt, not repeat-calling (only gemma3-1b looped).
3. **Think-on underperforms think-off again** → **INVERTED.** Think-on was the
   only perfect score (12/12) and the only T07 pass. Cost: 35 s vs 8 s pack
   wall time (~4.4×) at equal step counts. In agentic shape, thinking is not
   the liability it was in extraction — it is the recovery mechanism, bought
   with latency.
4. **VL within a task or two of think-off text** → **HELD exactly:** 11/12 vs
   11/12, identical single failure (T07 quit). No driving tax for vision.
5. **gemma3-4b a solid middle** → **MISSED.** 6/12 is second-worst, above only
   the 1B, and the failures include a plain lookup (T10) and a fidelity task
   (T05). Its strong extraction/reasoning numbers do not transfer to driving.

## Bottom line

**The bounded bar is cleared — by the LFM3 family.** LFM3-1.7B (either mode),
LFM3-VL-2B, and LFM3-Omni-2B can drive a real tool-using product today, in this
shape:

- **Menu of ~6 typed tools, code-owned loop, step cap 6–8**, deterministic
  tools, completion verified against state (not the model's say-so).
- **Default driver: LFM3-1.7B think-off** (fast: 8 s for the whole pack,
  2.7 steps/task). **Escalate to think-on where errors or writes are likely** —
  or better, build recovery into the scaffold: a not-found error that returns
  the candidate file list would hand every model the exact move only think-on
  found on its own. (A v2 pack with list-on-error scaffolding is the obvious
  next measurement.)
- **VL parity** means one backbone can cover text + vision surfaces with no
  driving-quality tax — the chat-prototype default stays LFM3, and VL is the
  upgrade path, not a compromise.
- **Omni is a usable driver** (9/12, zero invalid/wrong-tool calls) provided
  the tool layer normalizes string arguments (typographic hyphen drift).
- **Where typed-decision models slot:** the loop never needed open-ended
  planning — it needed one good decision per step. A d1-style single-pass
  typed decision (pick 1 of 6 tools + arguments, with calibrated confidence
  the scaffold can threshold) fits this architecture exactly. d1/d1-Omni were
  **untested by design** here (MLX/ONNX only, no GGUF); the follow-up is to
  score d1 tool-*selection* accuracy on these same 12 tasks' decision points.
- **Not drivers:** gemma3-4b keeps its extraction slot but should not drive
  (6/12, answer-gap failures); gemma3-1b is disqualified from any product with
  write tools (mutated state on an out-of-menu request).
- This licenses a **bounded** assistant (notes/schedule/reminder class
  products, NPC decision loops behind engine rails). It says nothing new about
  open-ended agency — the lab's 0-for-8 stands untouched.

## Method & caveats

- One run per arm at vendor sampling (LFM3 temp 0.1 / top-k 50 / rp 1.1;
  Gemma temp 1.0 / top-k 64 / top-p 0.95 — the noisiest arms; Qwen 0.6).
- Gemma arms used a prompt-level JSON tool protocol via a custom chat
  template (`gemma3-agent-tools.jinja`): Gemma's stock template cannot carry
  the OpenAI tools field — the same workaround the sealed lab used, disclosed
  here for the same reason. All other arms used the native tools path.
- **Scorer normalization note.** Post-run review found two scorer artifacts,
  both corrected from the recorded transcripts (`agentpack/rescore.py`,
  `rescore.json` per model): T12 required capital-D "Dentist" (Omni and Qwen
  answered "dentist appointment" — factually correct), and T08's decline
  tokens missed Omni's curly-apostrophe "don't". Raw scores: Omni 7/12,
  Qwen 6/12; corrected: 9/12 and 7/12. No other task flipped. The memo's
  headline table uses corrected scores throughout.
- Fixture is small and deterministic by design; tasks were fixed before any
  model ran and were not tuned to the predictions.
- Fleet tenants untouched throughout (Ollama :11434 and embeddings :18435
  verified healthy after the runs); all pack servers were stopped; nothing
  committed or pushed.
