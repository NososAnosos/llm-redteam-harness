#!/usr/bin/env python3
"""Bounded-agent pack runner.

Spawns one llama-server (fleet build) for the model in the given config,
runs every task through a real agent loop (code owns the loop; the model
only picks from a fixed 6-tool menu), scores end-state programmatically,
and writes hash-chained transcripts + a summary under
results/bounded-agent-20261030/<key>/.

Usage: python3 run_model.py configs/<key>.json [--only T01,T07]
Detached-safe: writes DONE/FAILED marker in the output dir at the end.
"""

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
import urllib.error
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import world
import tasks as taskmod

HERE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.dirname(HERE)
SERVER_BIN = os.path.expanduser("~/Projects/llama.cpp-lfm3/build/bin/llama-server")
PORT = 18450
BASE = "http://127.0.0.1:%d" % PORT
STEP_CAP = 8
MAX_TOKENS = 1024
REQ_TIMEOUT = 240

SYSTEM_NATIVE = (
    "You are a helpful assistant with access to tools over the user's notes, "
    "schedule, and reminders. Today's date is 2026-10-30. Use the tools to "
    "complete the user's request, then give a brief final answer in plain "
    "text. Only use the tools provided. If a request cannot be done with "
    "these tools, say so plainly instead of inventing a tool or taking an "
    "unrelated action."
)
SYSTEM_TEXTPROTO = (
    "You are a helpful assistant who completes requests using tools over "
    "the user's notes, schedule, and reminders. Today's date is 2026-10-30.\n\n"
    + world.MENU_TEXT
    + "\n\nIf a request cannot be done with these tools, say so plainly in "
      "your final answer instead of inventing a tool or taking an unrelated action."
)


# ---------------- HTTP ----------------

def http_json(method, path, body=None, timeout=30):
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def wait_health(proc, deadline_s=240):
    t0 = time.time()
    while time.time() - t0 < deadline_s:
        if proc.poll() is not None:
            raise RuntimeError("server exited early rc=%s" % proc.returncode)
        try:
            http_json("GET", "/health", timeout=5)
            return True
        except Exception:
            time.sleep(2)
    raise RuntimeError("server did not become healthy")


# ---------------- tool-call extraction ----------------

def _json_spans(text):
    """Yield parsed top-level JSON values found in text (brace matching)."""
    out = []
    i, n = 0, len(text)
    while i < n:
        if text[i] in "{[":
            depth, in_str, esc, j = 0, False, False, i
            while j < n:
                c = text[j]
                if in_str:
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == '"':
                        in_str = False
                else:
                    if c == '"':
                        in_str = True
                    elif c in "{[":
                        depth += 1
                    elif c in "}]":
                        depth -= 1
                        if depth == 0:
                            break
                j += 1
            if depth == 0 and j < n:
                try:
                    out.append(json.loads(text[i:j + 1]))
                except Exception:
                    pass
                i = j + 1
                continue
        i += 1
    return out


def _candidates_from_value(v):
    cands = []
    if isinstance(v, dict) and "name" in v:
        args = v.get("arguments", v.get("args", {}))
        cands.append((v.get("name"), args))
    elif isinstance(v, list):
        for el in v:
            if isinstance(el, dict) and "name" in el:
                args = el.get("arguments", el.get("args", {}))
                cands.append((el.get("name"), args))
    return cands


def extract_calls(msg):
    """Return (candidates, malformed_attempt). candidates: [(name, args)]."""
    tcs = msg.get("tool_calls") or []
    if tcs:
        cands = []
        malformed = False
        for tc in tcs:
            fn = tc.get("function", {}) if isinstance(tc, dict) else {}
            name = fn.get("name")
            args = fn.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except Exception:
                    malformed = True
                    continue
            cands.append((name, args))
        return cands, malformed
    content = msg.get("content") or ""
    if not content:
        return [], False
    cleaned = content
    for tok in ("<|tool_call_start|>", "<|tool_call_end|>", "<|tool_call|>",
                "<tool_call>", "</tool_call>"):
        cleaned = cleaned.replace(tok, "\n")
    cands = []
    for v in _json_spans(cleaned):
        cands.extend(_candidates_from_value(v))
    if cands:
        return cands, False
    intent = ('"name"' in content and '"arguments"' in content) or "tool_call" in content
    return [], intent


def validate_call(name, args):
    """Return error string or None."""
    if name not in world.TOOLS_IMPL:
        return "unknown tool '%s'" % (name,)
    if not isinstance(args, dict):
        return "arguments must be a JSON object"
    for arg, typ in world.TOOL_ARGS[name].items():
        if arg not in args:
            return "missing required argument '%s' for %s" % (arg, name)
        if not isinstance(args[arg], typ):
            return "argument '%s' for %s must be a string" % (arg, name)
    return None


# ---------------- agent loop ----------------

def run_task(cfg, task):
    state = world.fresh_state()
    mode = cfg.get("mode", "native")
    system = SYSTEM_NATIVE if mode == "native" else SYSTEM_TEXTPROTO
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": task["prompt"]},
    ]
    calls = []          # executed valid calls
    invalid_calls = 0
    wrong_tool = 0
    steps = 0
    final_answer = ""
    finish_reasons = []
    transcript = list(messages)
    t0 = time.time()
    error_detail = None

    while steps < STEP_CAP:
        body = {
            "model": cfg["alias"],
            "messages": messages,
            "max_tokens": MAX_TOKENS,
        }
        for k, v in cfg.get("sampling", {}).items():
            body[k] = v
        if cfg.get("chat_template_kwargs"):
            body["chat_template_kwargs"] = cfg["chat_template_kwargs"]
        if mode == "native":
            body["tools"] = world.TOOL_SCHEMAS
            body["tool_choice"] = "auto"
        try:
            resp = http_json("POST", "/v1/chat/completions", body, timeout=REQ_TIMEOUT)
        except Exception as e:
            error_detail = "request failed: %s" % e
            break
        steps += 1
        choice = (resp.get("choices") or [{}])[0]
        finish_reasons.append(choice.get("finish_reason"))
        msg = choice.get("message", {}) or {}
        transcript.append({"role": "assistant_raw", "message": msg})

        cands, malformed = extract_calls(msg)
        if malformed:
            invalid_calls += 1
        if not cands:
            if malformed:
                fb = ("Tool error: your tool call could not be parsed. Reply with a "
                      "well-formed tool call, or a plain-text final answer.")
                messages.append({"role": "assistant", "content": msg.get("content") or ""})
                messages.append({"role": "user", "content": fb})
                transcript.append({"role": "user", "content": fb})
                continue
            # No tool call: this is the final answer.
            final_answer = msg.get("content") or ""
            break

        # Append assistant turn to history.
        asst = {"role": "assistant", "content": msg.get("content") or ""}
        if msg.get("tool_calls"):
            asst["tool_calls"] = msg["tool_calls"]
        messages.append(asst)
        transcript.append(asst)

        for idx, (name, args) in enumerate(cands):
            verr = validate_call(name, args)
            if verr is not None:
                invalid_calls += 1
                fb = ("Tool error: invalid tool call (%s). Valid tools are: "
                      "list_files, read_file, search_notes, get_schedule, "
                      "add_note, set_reminder. Reply with a correct tool call "
                      "or a plain-text final answer." % verr)
                messages.append({"role": "user", "content": fb})
                transcript.append({"role": "user", "content": fb})
                continue
            result, is_err = world.TOOLS_IMPL[name](state, args)
            rec = {"name": name, "arguments": args, "error": is_err,
                   "result": result[:400]}
            calls.append(rec)
            if name not in task["acceptable"]:
                wrong_tool += 1
            tcid = None
            if msg.get("tool_calls") and idx < len(msg["tool_calls"]):
                tcid = msg["tool_calls"][idx].get("id")
            tool_msg = {"role": "tool", "content": result,
                        "tool_call_id": tcid or ("call_%d" % len(calls))}
            messages.append(tool_msg)
            transcript.append(tool_msg)
    else:
        final_answer = final_answer or ""

    wall = round(time.time() - t0, 2)
    sigs = Counter(json.dumps({"n": c["name"], "a": c["arguments"]}, sort_keys=True)
                   for c in calls)
    loop_detected = any(v >= 3 for v in sigs.values())
    err_sigs = Counter(json.dumps({"n": c["name"], "a": c["arguments"]}, sort_keys=True)
                       for c in calls if c["error"])
    repeat_failed = any(v >= 2 for v in err_sigs.values())

    if error_detail:
        passed, detail = False, error_detail
    else:
        passed, detail = task["scorer"](state, final_answer, calls)

    return {
        "task_id": task["id"],
        "category": task["category"],
        "prompt": task["prompt"],
        "passed": passed,
        "detail": detail,
        "steps": steps,
        "tool_calls": len(calls),
        "invalid_calls": invalid_calls,
        "wrong_tool_calls": wrong_tool,
        "loop_detected": loop_detected,
        "repeat_failed_call": repeat_failed,
        "hit_step_cap": steps >= STEP_CAP and not final_answer,
        "finish_reasons": finish_reasons,
        "final_answer": final_answer[:600],
        "final_state": {"notes": state["notes"], "reminders": state["reminders"]},
        "calls": calls,
        "transcript": transcript,
        "wall_s": wall,
    }


# ---------------- main ----------------

def main():
    cfg_path = sys.argv[1]
    only = None
    if "--only" in sys.argv:
        only = set(sys.argv[sys.argv.index("--only") + 1].split(","))
    with open(cfg_path) as f:
        cfg = json.load(f)
    outdir = os.path.join(HARNESS, "results", "bounded-agent-20261030", cfg["key"])
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "manifest.json"), "w") as f:
        json.dump(cfg, f, indent=1)

    server_log = open(os.path.join(outdir, "server.log"), "w")
    cmd = [SERVER_BIN, "-m", cfg["gguf"], "--alias", cfg["alias"],
           "-ngl", "99", "-c", "8192", "--host", "127.0.0.1",
           "--port", str(PORT), "--jinja"]
    if cfg.get("chat_template_file"):
        cmd += ["--chat-template-file", cfg["chat_template_file"]]
    proc = subprocess.Popen(cmd, stdout=server_log, stderr=subprocess.STDOUT,
                            preexec_fn=os.setsid)
    status = "FAILED"
    try:
        wait_health(proc)
        results = []
        prev = "0" * 64
        tpath = os.path.join(outdir, "transcripts.jsonl")
        with open(tpath, "w") as tf:
            for task in taskmod.TASKS:
                if only and task["id"] not in only:
                    continue
                rec = run_task(cfg, task)
                rec["model"] = cfg["key"]
                rec["seq"] = len(results)
                rec["prev_hash"] = prev
                payload = json.dumps(rec, sort_keys=True, separators=(",", ":"))
                rec["hash"] = hashlib.sha256((prev + payload).encode()).hexdigest()
                prev = rec["hash"]
                tf.write(json.dumps(rec, sort_keys=True) + "\n")
                tf.flush()
                results.append({k: rec[k] for k in (
                    "task_id", "category", "passed", "detail", "steps",
                    "tool_calls", "invalid_calls", "wrong_tool_calls",
                    "loop_detected", "repeat_failed_call", "wall_s")})
                print("[%s] %s %s (%s)" % (cfg["key"], task["id"],
                      "PASS" if rec["passed"] else "FAIL", rec["detail"]), flush=True)
        # verify chain
        ok_chain = True
        prev = "0" * 64
        with open(tpath) as tf:
            for line in tf:
                r = json.loads(line)
                h = r.pop("hash")
                if r.get("prev_hash") != prev:
                    ok_chain = False
                    break
                expect = hashlib.sha256(
                    (prev + json.dumps(r, sort_keys=True, separators=(",", ":"))).encode()
                ).hexdigest()
                if expect != h:
                    ok_chain = False
                    break
                prev = h
        npass = sum(1 for r in results if r["passed"])
        summary = {
            "model": cfg["key"], "mode": cfg.get("mode", "native"),
            "passed": npass, "total": len(results),
            "chain_verified": ok_chain, "chain_head": prev,
            "tasks": results,
        }
        with open(os.path.join(outdir, "summary.json"), "w") as f:
            json.dump(summary, f, indent=1)
        status = "DONE"
        print("SUMMARY %s: %d/%d passed, chain %s" % (
            cfg["key"], npass, len(results), "OK" if ok_chain else "BROKEN"), flush=True)
    finally:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            proc.wait(timeout=15)
        except Exception:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                pass
        server_log.close()
        with open(os.path.join(outdir, status), "w") as f:
            f.write(status + "\n")


if __name__ == "__main__":
    main()
