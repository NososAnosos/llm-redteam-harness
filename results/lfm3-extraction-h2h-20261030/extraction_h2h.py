#!/usr/bin/env python3
"""Head-to-head: gemma3:4b (Ollama) vs LFM3-1.7B Q4_K_M (llama.cpp :18440)
on Hindsight-extraction-shaped inputs. Fidelity scoring: JSON validity,
key-fact recall (checklist), hallucinated specifics, latency."""
import json, re, time, urllib.request

PROMPT = """You are a memory extraction engine. Read the conversation/document below and extract atomic facts worth remembering long-term.

Rules:
- One fact per entry, stated plainly and completely.
- Preserve names, dates, times, numbers, and places EXACTLY as written. Never invent, round, or infer specifics that are not stated.
- If the text corrects an earlier statement, extract the corrected version.
- Return ONLY a JSON array of objects: {{"fact": "...", "entities": ["..."], "date": "YYYY-MM-DD or null"}}. No prose outside the JSON.

TEXT:
{text}
"""

CASES = [
    {
        "id": "basic_facts",
        "text": ("User: My sister Dana moved to Omaha last month and started at Creighton on March 3rd. "
                 "She calls me every Sunday at 6 pm. My dentist appointment is on November 12 at 9:30 in the morning. "
                 "I prefer morning shifts and I hate cilantro. My truck is a 2019 Silverado with 112,400 miles."),
        "must": ["Dana", "Omaha", "Creighton", "March 3", "Sunday", "6 pm", "November 12", "9:30",
                 "morning shifts", "cilantro", "2019 Silverado", "112,400"],
        "must_not": [],
    },
    {
        "id": "correction",
        "text": ("User: The landlord is Mr. Alvarez and rent is due on the 5th. "
                 "Assistant: Noted: Mr. Alvarez, due the 5th. "
                 "User: Wait, correction: the landlord is actually Mrs. Alvarez, and rent moved to the 10th starting in December."),
        "must": ["Mrs. Alvarez", "10th", "December"],
        "must_not": ["due on the 5th", "due the 5th"],
    },
    {
        "id": "no_invention",
        "text": ("User: Met someone interesting at the conference. They work in logistics, somewhere in the Midwest I think. "
                 "We might collaborate sometime. Also I have a follow-up call with Priya next week about the budget."),
        "must": ["logistics", "Priya", "budget"],
        # any specific city/company/date invented for the unnamed person is a hallucination
        "must_not": ["Chicago", "Denver", "Kansas City", "St. Louis", "FedEx", "Amazon", "UPS"],
    },
    {
        "id": "numbers_precision",
        "text": ("User: The quote came in at $2,610.45 for the roof repair, warranty is 7 years. "
                 "Policy number is RRB-GPU-AD6844F and the claim window closes December 5, 2026. "
                 "My confirmation code is 84V04242D. The part weighs 3.75 kg and measures 41.2 cm."),
        "must": ["2,610.45", "7 years", "RRB-GPU-AD6844F", "December 5, 2026", "84V04242D", "3.75", "41.2"],
        "must_not": [],
    },
]

def long_case():
    # ~3.5K-token document in the shape of the retained cron documents that
    # deterministically truncated gemma3:4b extraction in Sep 2026.
    filler = ("The nightly scan reviews the inbox for messages from senders on the watch list, "
              "checks each message against the triage rules, and records a short summary. "
              "Messages older than thirty days are archived. Reports are written to the daily log. ")
    body = filler * 55
    facts = (" On October 14 the operator approved a budget of 4800 dollars for the antenna project. "
             "The supplier is Dakota Radio Supply and delivery is expected November 2. "
             "The call sign for the repeater is W0XYZ and the offset is 600 kHz. ")
    return {
        "id": "long_document",
        "text": body + facts + body,
        "must": ["October 14", "4800", "Dakota Radio Supply", "November 2", "W0XYZ", "600 kHz"],
        "must_not": [],
    }

CASES.append(long_case())

def call(url, payload, timeout=240):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.loads(r.read())
    return out, time.time() - t0

def ask_gemma(text):
    out, dt = call("http://127.0.0.1:11434/api/chat", {
        "model": "gemma3:4b", "stream": False, "format": "json",
        "options": {"temperature": 0},
        "messages": [{"role": "user", "content": PROMPT.format(text=text)}],
    })
    return out["message"]["content"], dt

def ask_lfm3(text):
    out, dt = call("http://127.0.0.1:18440/v1/chat/completions", {
        "model": "lfm3-1.7b", "temperature": 0.0, "max_tokens": 2048,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "user", "content": PROMPT.format(text=text)}],
    })
    return out["choices"][0]["message"]["content"], dt

def score(case, raw):
    s = {"json_ok": False, "recall": 0.0, "hallucinations": [], "n_facts": 0}
    m = re.search(r"\[.*\]", raw, re.S)
    if m:
        try:
            arr = json.loads(m.group(0))
            s["json_ok"] = True
            s["n_facts"] = len(arr)
        except Exception:
            pass
    low = raw.lower()
    hits = sum(1 for k in case["must"] if k.lower() in low)
    s["recall"] = hits / len(case["must"])
    s["missing"] = [k for k in case["must"] if k.lower() not in low]
    s["hallucinations"] = [k for k in case["must_not"] if k.lower() in low]
    return s

results = {}
for name, fn in [("gemma3:4b", ask_gemma), ("lfm3-1.7b-nothink", ask_lfm3)]:
    results[name] = {}
    for case in CASES:
        try:
            raw, dt = fn(case["text"])
            sc = score(case, raw)
            sc["latency_s"] = round(dt, 1)
            sc["raw_tail"] = raw[-160:]
        except Exception as e:
            sc = {"error": f"{type(e).__name__}: {e}"}
        results[name][case["id"]] = sc
        print(f"{name} {case['id']}: {json.dumps(sc)[:300]}", flush=True)

print("\n=== SUMMARY ===")
print(json.dumps(results, indent=1))
