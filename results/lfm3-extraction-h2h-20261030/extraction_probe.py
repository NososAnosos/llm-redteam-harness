#!/usr/bin/env python3
"""Confirmation probe: 2 fresh basic-facts-style cases, LFM3-nothink vs gemma3:4b, schema-constrained."""
import json, sys
sys.path.insert(0, "/tmp")
import importlib.util
spec = importlib.util.spec_from_file_location("v2", "/tmp/extraction_h2h2.py")
# don't exec v2 (it runs tests); copy the helpers by exec'ing only up to strict_score def
src = open("/tmp/extraction_h2h2.py").read()
ns = {}
exec(src.split("for name, fn")[0], ns)
PROMPT = ns["PROMPT"]
CASES = [
    {"id": "basic2_schedule",
     "text": ("User: My guitar lesson is every Tuesday at 4:30 pm with Mr. Okafor. "
              "The plumber, a guy named Ray Delgado, is coming Friday the 21st between 10 and noon. "
              "I take the dog to Dr. Patel at Happy Paws clinic. My gym is Peak Fitness on 5th Street and my membership number is 77120. "
              "I am allergic to penicillin."),
     "must": ["Tuesday", "4:30", "Okafor", "Ray Delgado", "21st", "Patel", "Happy Paws", "Peak Fitness", "77120", "penicillin"],
     "must_not": []},
    {"id": "basic3_household",
     "text": ("User: Our anniversary is June 8. The kids start school on August 19. "
              "Trash pickup moved to Thursdays. The Wi-Fi network is called Chestnut_5G. "
              "Grandma Rose lives in Kearney and her birthday is February 2. The car insurance renews in April."),
     "must": ["June 8", "August 19", "Thursdays", "Chestnut_5G", "Rose", "Kearney", "February 2", "April"],
     "must_not": []},
]
for name, fn in [("gemma3:4b", ns["ask_gemma"]), ("lfm3-nothink", ns["ask_lfm3_nothink"])]:
    for case in CASES:
        raw, dt = fn(case["text"].replace("{text}", "{text}")) if False else fn(case["text"])
        sc = ns["strict_score"](case, raw)
        print(f"{name} {case['id']}: recall={sc['recall']} n_facts={sc['n_facts']} parse_ok={sc['parse_ok']} latency={dt:.1f}s missing={sc['missing']}", flush=True)
