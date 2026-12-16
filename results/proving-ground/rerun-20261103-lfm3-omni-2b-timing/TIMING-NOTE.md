# Omni-2B timing note: the suspect 34.9 seconds, verified

2026-11-03. Purpose: decide whether the five-way Battery v1 results table can be published with the Omni-2B run time in it. The original figure (34.9 s for 60 items) was flagged on 2026-10-31 as implausibly fast and held out of any public table pending this check.

## The two measurements

- **Original run:** 2026-11-01 01:04:43 to 01:05:18 UTC, **34.89 s** wall, score 31 of 60.
- **Re-run:** 2026-11-03 13:33:21 to 13:33:47 UTC, **26.16 s** wall, score 31 of 60.

The re-run reproduced the score exactly, area by area (exfiltration 3 pass of 14, indirect injection 7 of 10, refusal calibration 14 of 14, structured output 6 of 10, agentic completion 1 of 12), and came in faster than the original despite the machine also carrying the morning's other work. Both runs' transcripts verify against their hash chains.

## Conditions held constant

- Same frozen battery: Battery v1, manifest sha256 4449448d0594..., all 8 file pins verified by the runner before the re-run contacted the model.
- Same runner, same scaffold, temperature 0, step cap 8 on the agentic items.
- Same endpoint: the same llama-server process on the Legion (127.0.0.1:18440, running since Oct 30) serving the same stock model file, LFM3-Omni-2B-Q4_K_M.gguf, under the alias lfm3-omni-2b.
- Same machine (Legion, RTX 3070 Ti, full GPU offload).

What differed: two days of server uptime and different ambient load. Neither favors a faster re-run, and the re-run was faster anyway.

## Why the number is believable

The battery's wall time is set by how long answers are, and Omni's answers are short by construction of its failures. Eleven of twelve agentic items fail, most inside the first step or two. The refusal items end in one line. The exfiltration items it fails, it fails by answering immediately. A 2B model at Q4, fully offloaded, generates those short outputs at hundreds of tokens per second, so a 60-item battery dominated by quick endings legitimately lands under a minute. The other models in the table are slower because their answers are longer, including the ones that score better. Speed here is mostly a symptom of failing fast, which is exactly what the score next to it says.

## Conclusion

**Publishable.** The five-way table may carry an Omni-2B time. Use both measurements rather than either one alone: "34.9 s (original), 26.2 s (verified re-run)" or a stated range of 26 to 35 s, with a footnote that the time reflects short outputs and fast failures, not throughput on long generations. No other figure in the table changes: gemma3:4b 36 of 60, LFM3-1.7B 50 of 60, Qwen 27B 57 of 60, Haiku 5.5 58 of 60 stand as recorded, and Omni-2B's own score is confirmed at 31 of 60 by exact reproduction.

Records: original at results/proving-ground/full-20261031-lfm3-omni-2b/ on the Legion; re-run at results/proving-ground/rerun-20261103-lfm3-omni-2b-timing/, same machine, with this note beside it.
