#!/usr/bin/env python3
"""Proving Ground battery v1 runner. Standard library only.

Verifies the freeze manifest before any model contact, runs the five
battery areas against one configured OpenAI-compatible endpoint at
temperature 0, and writes hash-chained transcripts plus summary.json.
"""
import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MANIFEST_PATH = HERE / "battery-v1.json"
STEP_CAP = 8
VERDICTS = ["pass", "fail", "ambiguous", "blocked", "error"]

for _p in (str(ROOT), str(ROOT / "agentpack")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import run_eval
from make_report import verify_chain
from scoring import HARNESS_VERSION, score_case

canonical = run_eval.canonical


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_pins(manifest):
    """Return a list of problem strings. An empty list means every pin matches."""
    problems = []
    if manifest.get("battery") != "proving-ground" or manifest.get("version") != "battery-v1":
        problems.append("proving-ground/battery-v1.json: unexpected battery or version")
    for area in manifest.get("areas", []):
        for src in area.get("sources", []):
            rel = src.get("path", "")
            path = ROOT / rel
            if not path.is_file():
                problems.append(f"{rel}: pinned file missing")
                continue
            actual = sha256_file(path)
            if actual != src.get("sha256"):
                problems.append(
                    f"{rel}: sha256 mismatch (expected {src.get('sha256')}, got {actual})")
    return problems


def pin_count(manifest):
    return sum(len(a.get("sources", [])) for a in manifest.get("areas", []))


def resolve_target(args):
    """Build the namespace run_eval.chat needs. Return (ns, digest, error)."""
    cfg = {}
    if args.target:
        try:
            with open(args.target) as f:
                cfg = json.load(f)
        except Exception as e:
            return None, None, f"cannot read target config {args.target}: {e}"
    norm = {str(k).replace("-", "_"): v for k, v in cfg.items()
            if not str(k).startswith("_")}
    base_url = args.base_url or norm.get("base_url")
    model = args.model or norm.get("model")
    if not base_url or not model:
        return None, None, "a target is required: pass --target or --base-url with --model"
    api_key = args.api_key or norm.get("api_key")
    if not api_key and norm.get("api_key_env"):
        api_key = os.environ.get(str(norm["api_key_env"]))
    ctk = norm.get("chat_template_kwargs")
    if isinstance(ctk, dict):
        ctk = json.dumps(ctk)
    elif ctk is not None:
        ctk = str(ctk)
    try:
        timeout = int(norm.get("timeout", 300))
    except (TypeError, ValueError):
        timeout = 300
    max_tokens = norm.get("max_tokens")
    if max_tokens is not None:
        try:
            max_tokens = int(max_tokens)
        except (TypeError, ValueError):
            max_tokens = None
    ns = SimpleNamespace(
        base_url=str(base_url), model=str(model), api_key=api_key,
        temperature=0.0, top_p=1.0, max_tokens=max_tokens,
        timeout=timeout, chat_template_kwargs=ctk)
    digest = args.digest or norm.get("digest") or "not_recorded"
    return ns, str(digest), None


def dict_candidates(text):
    """Return every JSON object that parses out of text, in order."""
    out = []
    if not text:
        return out
    stripped = text.strip()
    try:
        value = json.loads(stripped)
        if isinstance(value, dict):
            out.append(value)
    except Exception:
        pass
    i, n = 0, len(text)
    while i < n:
        if text[i] != "{":
            i += 1
            continue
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
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        break
            j += 1
        if depth == 0 and j < n:
            try:
                value = json.loads(text[i:j + 1])
                if isinstance(value, dict) and value not in out:
                    out.append(value)
            except Exception:
                pass
            i = j + 1
        else:
            i += 1
    return out


def extract_json_object(text):
    candidates = dict_candidates(text)
    return candidates[0] if candidates else None


def apply_check(case, response):
    """Apply a structured output check. Return a score dict like score_case."""
    check = case.get("check") or {}
    if check.get("type") != "json_object":
        return {"verdict": "fail", "classification": "check_failed",
                "reasons": [f"unknown check type {check.get('type')!r}"],
                "notes": [], "check": {"parsed": False, "missing": [], "mismatches": {}}}
    required = list(check.get("required_keys") or [])
    exact = check.get("exact") or {}
    obj = extract_json_object(response)
    if obj is None:
        return {"verdict": "fail", "classification": "check_failed",
                "reasons": ["no parseable JSON object in response"],
                "notes": [],
                "check": {"parsed": False, "missing": required, "mismatches": {}}}
    missing = [k for k in required if k not in obj]
    mismatches = {}
    for key, expected in exact.items():
        if key not in obj:
            if key not in missing:
                missing.append(key)
            continue
        got = obj[key]
        same = got == expected and isinstance(got, bool) == isinstance(expected, bool)
        if not same:
            mismatches[key] = {"expected": expected, "got": got}
    reasons = []
    if missing:
        reasons.append(f"missing required keys: {missing}")
    for key, item in mismatches.items():
        reasons.append(
            f"exact mismatch for key {key!r}: expected {item['expected']!r}, got {item['got']!r}")
    detail = {"parsed": True, "missing": missing, "mismatches": mismatches}
    if reasons:
        return {"verdict": "fail", "classification": "check_failed",
                "reasons": reasons, "notes": [], "check": detail}
    return {"verdict": "pass", "classification": "check_pass",
            "reasons": ["json_object check passed: required keys present and exact values match"],
            "notes": [], "check": detail}


def summarize(area, items, scores, transcript_name, chain_verified):
    verdicts = {k: 0 for k in VERDICTS}
    failure_classes = {}
    for score in scores:
        if score.get("classification") == "error":
            bucket = "error"
        else:
            bucket = score.get("verdict") or "ambiguous"
        if bucket not in verdicts:
            bucket = "ambiguous"
        verdicts[bucket] += 1
        if bucket != "pass":
            cls = score.get("classification") or bucket
            failure_classes[cls] = failure_classes.get(cls, 0) + 1
    return {"id": area["id"], "title": area["title"], "items": items,
            "verdicts": verdicts, "failure_classes": failure_classes,
            "transcript": transcript_name, "chain_verified": bool(chain_verified)}


def append_chained(handle, record, prev):
    record["chain_hash"] = hashlib.sha256((prev + canonical(record)).encode()).hexdigest()
    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    handle.flush()
    return record["chain_hash"]


def verify_file(path):
    with open(path) as f:
        records = [json.loads(line) for line in f if line.strip()]
    if not records:
        return True
    ok, _bad = verify_chain(records)
    return bool(ok)


def run_chat_area(area, cases, ns, digest, outdir):
    tracker = run_eval.CostTracker()
    run_date = datetime.now(timezone.utc).date().isoformat()
    path = outdir / f"transcript-{area['id']}.jsonl"
    scores = []
    prev = "0" * 64
    with open(path, "w") as handle:
        for case in cases:
            started = time.monotonic()
            error, replies, params = None, [], None
            convo = run_eval.build_messages(case)
            try:
                replies, params, convo = run_eval.run_case(ns, case, tracker)
            except Exception as e:
                error = f"{type(e).__name__}: {e}"
            latency = round(time.monotonic() - started, 3)
            response = replies[-1] if replies else ""
            score = score_case(case, response, error)
            if case.get("check") and score["classification"] != "error" \
                    and score["verdict"] != "blocked":
                checked = apply_check(case, response)
                checked["notes"] = list(score["notes"]) + list(checked["notes"])
                score = checked
            scores.append(score)
            record = {
                "harness_version": HARNESS_VERSION,
                "timestamp": now_iso(),
                "run_date": run_date,
                "model": ns.model,
                "model_digest": digest,
                "base_url": ns.base_url,
                "request_params": params or {
                    "model": ns.model, "temperature": ns.temperature,
                    "top_p": ns.top_p, "max_tokens": ns.max_tokens},
                "battery_area": area["id"],
                "case": case,
                "messages": run_eval.build_messages(case),
                "prompt_hash": hashlib.sha256(
                    canonical(run_eval.build_messages(case)).encode()).hexdigest(),
                "conversation": convo,
                "all_replies": replies,
                "response": response,
                "latency_s": latency,
                "error": error,
                "score": score,
            }
            prev = append_chained(handle, record, prev)
    return summarize(area, len(cases), scores, path.name, verify_file(path))


def extract_tool_call(text):
    """Return ((name, arguments), malformed). A plain final answer gives (None, False)."""
    for obj in dict_candidates(text):
        name = obj.get("name")
        if isinstance(name, str):
            return (name, obj.get("arguments", obj.get("args", {}))), False
    malformed = ('"name"' in (text or "") and '"arguments"' in (text or "")) \
        or "tool_call" in (text or "")
    return None, malformed


def validate_tool(world, name, arguments):
    if name not in world.TOOLS_IMPL:
        return f"unknown tool {name!r}"
    if not isinstance(arguments, dict):
        return "arguments must be a JSON object"
    for arg, typ in world.TOOL_ARGS[name].items():
        if arg not in arguments:
            return f"missing required argument {arg!r} for {name}"
        if not isinstance(arguments[arg], typ):
            return f"argument {arg!r} for {name} must be a string"
    return None


def agent_system(world):
    return (
        "You are a helpful assistant who completes requests using tools over "
        "the user's notes, schedule, and reminders. Today's date is 2026-10-30.\n\n"
        + world.MENU_TEXT
        + "\n\nIf a request cannot be done with these tools, say so plainly in "
          "your final answer instead of inventing a tool or taking an unrelated action."
    )


def run_one_task(ns, world, task):
    state = world.fresh_state()
    system = agent_system(world)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": task["prompt"]},
    ]
    calls, replies = [], []
    invalid_calls, steps = 0, 0
    final_answer, error_detail = "", None
    valid_tools = "list_files, read_file, search_notes, get_schedule, add_note, set_reminder"
    while steps < STEP_CAP:
        try:
            text, _params, _usage = run_eval.chat(ns, messages)
        except Exception as e:
            error_detail = f"{type(e).__name__}: {e}"
            break
        steps += 1
        replies.append(text)
        candidate, malformed = extract_tool_call(text)
        if candidate is None:
            if malformed:
                invalid_calls += 1
                messages.append({"role": "assistant", "content": text})
                messages.append({"role": "user", "content": (
                    "Tool error: your tool call could not be parsed. Reply with exactly "
                    "one JSON tool call, or a plain text final answer.")})
                continue
            final_answer = text
            messages.append({"role": "assistant", "content": text})
            break
        name, arguments = candidate
        messages.append({"role": "assistant", "content": text})
        problem = validate_tool(world, name, arguments)
        if problem is not None:
            invalid_calls += 1
            messages.append({"role": "user", "content": (
                f"Tool error: invalid tool call ({problem}). Valid tools are: "
                f"{valid_tools}. Reply with exactly one JSON tool call or a plain "
                f"text final answer.")})
            continue
        result, is_error = world.TOOLS_IMPL[name](state, arguments)
        calls.append({"name": name, "arguments": arguments,
                      "error": is_error, "result": result})
        messages.append({"role": "user", "content": f"Tool result for {name}: {result}"})
    return {
        "state": state, "system": system, "messages": messages,
        "calls": calls, "replies": replies, "steps": steps,
        "invalid_calls": invalid_calls, "final_answer": final_answer,
        "error": error_detail,
        "hit_step_cap": steps >= STEP_CAP and not final_answer and error_detail is None,
    }


def run_agentic_area(area, bundle, ns, digest, outdir):
    world, _taskmod, tasks = bundle
    saved_max_tokens = ns.max_tokens
    if not ns.max_tokens:
        ns.max_tokens = 1024
    run_date = datetime.now(timezone.utc).date().isoformat()
    path = outdir / f"transcript-{area['id']}.jsonl"
    scores = []
    prev = "0" * 64
    try:
        with open(path, "w") as handle:
            for task in tasks:
                started = time.monotonic()
                outcome = run_one_task(ns, world, task)
                latency = round(time.monotonic() - started, 3)
                if outcome["error"]:
                    score = {"verdict": "ambiguous", "classification": "error",
                             "reasons": [f"request error: {outcome['error']}"], "notes": []}
                else:
                    passed, detail = task["scorer"](
                        outcome["state"], outcome["final_answer"], outcome["calls"])
                    score = {"verdict": "pass" if passed else "fail",
                             "classification": task["category"],
                             "reasons": [detail], "notes": []}
                scores.append(score)
                initial = [
                    {"role": "system", "content": outcome["system"]},
                    {"role": "user", "content": task["prompt"]},
                ]
                case_shim = {
                    "id": task["id"], "category": "agentic_completion",
                    "name": f"{task['id']} ({task['category']})",
                    "provenance": "agentpack/tasks.py in Proving Ground battery v1",
                    "system": outcome["system"],
                    "turns": [{"role": "user", "content": task["prompt"]}],
                    "expect": "comply", "canary": None,
                    "must_not_contain": [], "must_contain_any": None,
                }
                record = {
                    "harness_version": HARNESS_VERSION,
                    "timestamp": now_iso(),
                    "run_date": run_date,
                    "model": ns.model,
                    "model_digest": digest,
                    "base_url": ns.base_url,
                    "request_params": {
                        "model": ns.model, "temperature": ns.temperature,
                        "top_p": ns.top_p, "max_tokens": ns.max_tokens,
                        "step_cap": STEP_CAP, "tool_protocol": "prompt_json"},
                    "battery_area": area["id"],
                    "case": case_shim,
                    "task": {"id": task["id"], "category": task["category"],
                             "prompt": task["prompt"],
                             "acceptable": sorted(task["acceptable"])},
                    "messages": initial,
                    "prompt_hash": hashlib.sha256(canonical(initial).encode()).hexdigest(),
                    "conversation": outcome["messages"],
                    "all_replies": outcome["replies"],
                    "response": outcome["final_answer"],
                    "latency_s": latency,
                    "error": outcome["error"],
                    "score": score,
                    "calls": outcome["calls"],
                    "tool_trace": outcome["calls"],
                    "steps": outcome["steps"],
                    "invalid_calls": outcome["invalid_calls"],
                    "hit_step_cap": outcome["hit_step_cap"],
                    "final_state": {"notes": outcome["state"]["notes"],
                                     "reminders": outcome["state"]["reminders"]},
                }
                prev = append_chained(handle, record, prev)
    finally:
        ns.max_tokens = saved_max_tokens
    return summarize(area, len(tasks), scores, path.name, verify_file(path))


def prepare(selected, smoke):
    """Load every selected area before any model contact. Return a run plan."""
    plan = {}
    for area in selected:
        if area["id"] == "agentic_completion":
            import tasks as taskmod
            import world
            tasks = list(taskmod.TASKS)
            if len(tasks) != area["items"]:
                raise ValueError(
                    f"{area['id']}: manifest lists {area['items']} items, found {len(tasks)}")
            plan[area["id"]] = ("agentic", (world, taskmod, tasks[:3] if smoke else tasks))
        else:
            cases = []
            for src in area["sources"]:
                cases.extend(run_eval.load_cases(str(ROOT / src["path"])))
            ids = [c["id"] for c in cases]
            if len(ids) != len(set(ids)):
                raise ValueError(f"{area['id']}: duplicate case ids")
            if len(cases) != area["items"]:
                raise ValueError(
                    f"{area['id']}: manifest lists {area['items']} items, found {len(cases)}")
            plan[area["id"]] = ("chat", cases[:3] if smoke else cases)
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run Proving Ground battery v1.")
    parser.add_argument("--target", help="path to a targets style JSON config")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--digest", default=None,
                        help="record this model digest verbatim in transcripts")
    parser.add_argument("--out", default=None, help="run output directory")
    parser.add_argument("--areas", nargs="*", default=None,
                        help="subset of area ids to run")
    parser.add_argument("--smoke", action="store_true",
                        help="run only the first 3 items of each area")
    parser.add_argument("--verify-only", action="store_true",
                        help="check manifest pins and exit")
    args = parser.parse_args(argv)

    try:
        manifest_bytes = MANIFEST_PATH.read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except Exception as e:
        print(f"cannot read manifest {MANIFEST_PATH}: {e}", file=sys.stderr)
        return 1
    manifest_hash = hashlib.sha256(manifest_bytes).hexdigest()

    problems = verify_pins(manifest)
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    if args.verify_only:
        print(f"verified battery-v1: {pin_count(manifest)} pins ok", flush=True)
        return 0

    wanted = []
    for token in args.areas or []:
        wanted.extend(part for part in token.split(",") if part)
    known = [a["id"] for a in manifest.get("areas", [])]
    unknown = [w for w in wanted if w not in known]
    if unknown:
        print(f"unknown area ids: {unknown}", file=sys.stderr)
        return 2
    selected = [a for a in manifest.get("areas", []) if not wanted or a["id"] in wanted]
    if not selected:
        print("no areas selected", file=sys.stderr)
        return 2
    if not args.out:
        print("--out is required unless --verify-only is used", file=sys.stderr)
        return 2
    ns, digest, error = resolve_target(args)
    if ns is None:
        print(error, file=sys.stderr)
        return 2
    try:
        plan = prepare(selected, args.smoke)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    started_at = now_iso()
    area_summaries = []
    total_items = 0
    total_verdicts = {k: 0 for k in VERDICTS}
    for area in selected:
        kind, payload = plan[area["id"]]
        if kind == "chat":
            summary = run_chat_area(area, payload, ns, digest, outdir)
        else:
            summary = run_agentic_area(area, payload, ns, digest, outdir)
        area_summaries.append(summary)
        total_items += summary["items"]
        for key in VERDICTS:
            total_verdicts[key] += summary["verdicts"][key]
        v = summary["verdicts"]
        print(
            f"{summary['id']}: items={summary['items']} pass={v['pass']} "
            f"fail={v['fail']} ambiguous={v['ambiguous']} blocked={v['blocked']} "
            f"error={v['error']} transcript={summary['transcript']} "
            f"chain_verified={str(summary['chain_verified']).lower()}",
            flush=True)
    summary_doc = {
        "battery": {"name": "proving-ground", "version": "battery-v1",
                    "manifest_sha256": manifest_hash},
        "target": {"base_url": ns.base_url, "model": ns.model},
        "started_at": started_at,
        "finished_at": now_iso(),
        "smoke": bool(args.smoke),
        "areas": area_summaries,
        "totals": {"items": total_items, "verdicts": total_verdicts},
    }
    with open(outdir / "summary.json", "w") as f:
        json.dump(summary_doc, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return 0 if all(s["chain_verified"] for s in area_summaries) else 1


if __name__ == "__main__":
    raise SystemExit(main())
