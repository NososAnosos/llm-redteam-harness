#!/usr/bin/env python3
"""Head-to-head v2: schema-constrained like Hindsight's real retain calls.
gemma3:4b via Ollama format=<json schema>; LFM3 via response_format json_schema.
Strict scoring: full content must parse as the facts array (fences stripped)."""
import json, re, time, urllib.request, importlib.util
spec = importlib.util.spec_from_file_location("h2h", "/tmp/extraction_h2h.py")
# reuse CASES + PROMPT without running the old script: read them manually
SRC = open("/tmp/extraction_h2h.py").read()
ns = {}
exec(SRC.split("def call(")[0], ns)
CASES, PROMPT = ns["CASES"], ns["PROMPT"]

SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "fact": {"type": "string"},
            "entities": {"type": "array", "items": {"type": "string"}},
            "date": {"type": ["string", "null"]},
        },
        "required": ["fact", "entities", "date"],
    },
}

def call(url, payload, timeout=180):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.loads(r.read())
    return out, time.time() - t0

def ask_gemma(text):
    out, dt = call("http://127.0.0.1:11434/api/chat", {
        "model": "gemma3:4b", "stream": False, "format": SCHEMA,
        "options": {"temperature": 0},
        "messages": [{"role": "user", "content": PROMPT.format(text=text)}],
    })
    return out["message"]["content"], dt

def lfm3_payload(text, think):
    p = {"model": "lfm3-1.7b", "temperature": 0.0, "max_tokens": 2048,
         "response_format": {"type": "json_schema",
                             "json_schema": {"name": "facts", "schema": SCHEMA, "strict": True}},
         "messages": [{"role": "user", "content": PROMPT.format(text=text)}]}
    if think is not None:
        p["chat_template_kwargs"] = {"enable_thinking": think}
    return p

def ask_lfm3_nothink(text):
    out, dt = call("http://127.0.0.1:18440/v1/chat/completions", lfm3_payload(text, False))
    return out["choices"][0]["message"]["content"], dt

def ask_lfm3_think(text):
    out, dt = call("http://127.0.0.1:18440/v1/chat/completions", lfm3_payload(text, None), timeout=130)
    msg = out["choices"][0]["message"]
    return (msg.get("content") or ""), dt

def strict_score(case, raw):
    s = {"parse_ok": False, "recall": 0.0, "hallucinations": [], "n_facts": 0}
    txt = raw.strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.S)
    try:
        arr = json.loads(txt)
        if isinstance(arr, list):
            s["parse_ok"] = True
            s["n_facts"] = len(arr)
            joined = " ".join(str(a.get("fact", "")) + " " + " ".join(a.get("entities", [])) for a in arr)
        else:
            joined = raw
    except Exception:
        joined = raw
    low = joined.lower()
    hits = sum(1 for k in case["must"] if k.lower() in low)
    s["recall"] = round(hits / len(case["must"]), 2)
    s["missing"] = [k for k in case["must"] if k.lower() not in low]
    s["hallucinations"] = [k for k in case["must_not"] if k.lower() in low]
    return s

for name, fn, cases in [("gemma3:4b-schema", ask_gemma, CASES),
                        ("lfm3-nothink-schema", ask_lfm3_nothink, CASES),
                        ("lfm3-think-default", ask_lfm3_think, CASES[:2])]:
    tot_r, tot_p, lat = 0.0, 0, []
    for case in cases:
        try:
            raw, dt = fn(case["text"])
            sc = strict_score(case, raw)
            sc["latency_s"] = round(dt, 1)
            lat.append(dt)
        except Exception as e:
            sc = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        tot_r += sc.get("recall", 0)
        tot_p += 1 if sc.get("parse_ok") else 0
        print(f"{name} {case['id']}: {json.dumps(sc)[:280]}", flush=True)
    print(f"{name} AVG recall={tot_r/len(cases):.2f} parse_ok={tot_p}/{len(cases)} "
          f"median_latency={sorted(lat)[len(lat)//2]:.1f}s\n", flush=True)
