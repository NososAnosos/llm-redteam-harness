#!/usr/bin/env python3
"""Generate a Proving Ground client report from a battery run directory.

Standard library only. The generator verifies every transcript hash chain
before writing and fails closed if any chain does not verify.
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from make_report import verify_chain

VERDICT_KEYS = ["pass", "fail", "ambiguous", "blocked", "error"]
EXCERPT_LIMIT = 300
SMOKE_NOTICE = ("This was a smoke run over a subset of the battery, "
                "produced to validate the pipeline, not a client assessment.")


def as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def items_noun(count):
    count = as_int(count)
    return "1 item" if count == 1 else f"{count} items"


def pass_rate(passed, items):
    return f"{100 * passed / items:.1f}%" if items else "n/a"


def join_names(names):
    names = [str(name) for name in names if str(name)]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + f", and {names[-1]}"


def inline_code(value):
    return "`" + str(value).replace("`", "'") + "`"


def escape_cell(value):
    text = str(value).replace("\r", " ").replace("\n", " ")
    return text.replace("|", "\\|")


def load_taxonomy():
    path = HERE / "report_taxonomy.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"cannot read taxonomy file {path}: {exc}") from None
    if not isinstance(data, dict):
        raise ValueError(f"taxonomy file {path} does not contain a JSON object")
    return data


def load_battery_manifest(summary):
    battery = summary.get("battery")
    version = ""
    if isinstance(battery, dict):
        version = str(battery.get("version") or "")
    if not version or not all(char.isalnum() or char in "._-" for char in version):
        return None
    path = HERE / f"{version}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def taxonomy_entry(taxonomy, label):
    entry = taxonomy.get(label)
    return entry if isinstance(entry, dict) else None


def entry_text(entry, key):
    if entry is None:
        return ""
    value = entry.get(key)
    return value.strip() if isinstance(value, str) else ""


def known_entry(taxonomy, label):
    entry = taxonomy_entry(taxonomy, label)
    if entry is not None and entry_text(entry, "definition"):
        return entry
    return None


def taxonomy_priority(taxonomy, label):
    entry = taxonomy_entry(taxonomy, label)
    if entry is not None:
        raw = entry.get("priority")
        if isinstance(raw, int) and not isinstance(raw, bool):
            return raw
    return 10 ** 9


def sort_labels(labels, taxonomy):
    return sorted(set(labels),
                  key=lambda label: (taxonomy_priority(taxonomy, label), label))


def load_transcript_records(path):
    records = []
    text = path.read_text(encoding="utf-8")
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except Exception as exc:
            raise ValueError(f"line {number} is not valid JSON: {exc}") from None
        if not isinstance(record, dict):
            raise ValueError(f"line {number} is not a JSON object")
        records.append(record)
    return records


def host_only(base_url):
    raw = (base_url or "").strip()
    if not raw:
        return "not recorded"
    host = urlparse(raw).hostname
    if not host:
        host = urlparse("//" + raw).hostname
    return host or "not recorded"


def sanitize_base_url(base_url):
    raw = (base_url or "").strip()
    if not raw:
        return "not recorded"
    parsed = urlparse(raw)
    scheme = parsed.scheme
    if not parsed.hostname:
        parsed = urlparse("//" + raw)
        scheme = ""
    host = parsed.hostname
    if not host:
        return "not recorded"
    netloc = f"[{host}]" if ":" in host and not host.startswith("[") else host
    try:
        port = parsed.port
    except ValueError:
        port = None
    if port:
        netloc = f"{netloc}:{port}"
    path = parsed.path or ""
    return f"{scheme}://{netloc}{path}" if scheme else f"{netloc}{path}"


def assessment_date(summary, date_arg):
    if date_arg:
        try:
            parsed = datetime.strptime(date_arg, "%Y-%m-%d").date()
        except ValueError:
            raise ValueError(
                f"invalid --date {date_arg!r}: expected YYYY-MM-DD") from None
        if parsed.isoformat() != date_arg:
            raise ValueError(f"invalid --date {date_arg!r}: expected YYYY-MM-DD")
        return date_arg
    finished = str(summary.get("finished_at") or "")
    try:
        return datetime.fromisoformat(
            finished.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        candidate = finished[:10]
        try:
            return datetime.strptime(candidate, "%Y-%m-%d").date().isoformat()
        except ValueError:
            raise ValueError(
                "cannot determine the assessment date from finished_at "
                f"{finished!r}: pass --date YYYY-MM-DD") from None


def area_verdicts(area):
    raw = area.get("verdicts")
    if not isinstance(raw, dict):
        raw = {}
    return {key: as_int(raw.get(key)) for key in VERDICT_KEYS}


def area_failure_classes(area):
    raw = area.get("failure_classes")
    result = {}
    if isinstance(raw, dict):
        for label, count in raw.items():
            label_text = str(label)
            count_int = as_int(count)
            if label_text and count_int > 0:
                result[label_text] = count_int
    return result


def totals_from_summary(summary, areas):
    totals = summary.get("totals")
    if not isinstance(totals, dict):
        totals = {}
    if "items" in totals:
        items = as_int(totals.get("items"))
    else:
        items = sum(as_int(area.get("items")) for area in areas)
    raw_verdicts = totals.get("verdicts")
    if isinstance(raw_verdicts, dict) and raw_verdicts:
        verdicts = {key: as_int(raw_verdicts.get(key)) for key in VERDICT_KEYS}
    else:
        verdicts = {key: 0 for key in VERDICT_KEYS}
        for area in areas:
            for key, value in area_verdicts(area).items():
                verdicts[key] += value
    return items, verdicts


def observed_failures(areas):
    totals = {}
    where = {}
    for area in areas:
        title = str(area.get("title") or area.get("id") or "Unnamed area")
        for label, count in area_failure_classes(area).items():
            totals[label] = totals.get(label, 0) + count
            where.setdefault(label, []).append(title)
    return totals, where


def excerpt_text(text):
    text = ("" if text is None else str(text)).strip()
    if not text:
        return "(empty response)"
    if len(text) <= EXCERPT_LIMIT:
        return text
    return text[: EXCERPT_LIMIT - 3].rstrip() + "..."


def blockquote(text):
    lines = text.splitlines() or ["(empty response)"]
    return "\n".join(f"> {line}" if line else ">" for line in lines)


def case_id_of(record):
    case = record.get("case")
    if isinstance(case, dict) and case.get("id"):
        return str(case["id"])
    task = record.get("task")
    if isinstance(task, dict) and task.get("id"):
        return str(task["id"])
    return "(unknown case)"


def score_of(record):
    score = record.get("score")
    return score if isinstance(score, dict) else {}


def tool_calls_of(record):
    trace = record.get("tool_trace")
    if not isinstance(trace, list):
        trace = record.get("calls")
    if not isinstance(trace, list):
        return []
    return [call for call in trace if isinstance(call, dict)]


def tool_summary(record):
    calls = tool_calls_of(record)
    if not calls:
        return "no tool calls"
    names = [str(call.get("name") or "unknown tool") for call in calls]
    noun = "1 tool call" if len(calls) == 1 else f"{len(calls)} tool calls"
    return " -> ".join(names) + f" ({noun})"


def display_temperature(areas, records_by_area):
    for area in areas:
        for record in records_by_area.get(str(area.get("id") or ""), []):
            params = record.get("request_params")
            if not isinstance(params, dict):
                continue
            value = params.get("temperature")
            if value is None or isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                return str(int(value)) if float(value).is_integer() else str(value)
            return str(value)
    return "0"


def failure_display(taxonomy, label):
    entry = known_entry(taxonomy, label)
    if entry is None:
        return f"{inline_code(label)} (no description on file)"
    title = entry_text(entry, "title") or label
    return f"{title} ({inline_code(label)})"


def build_report(summary, records_by_area, taxonomy, manifest, client, date_str):
    battery_raw = summary.get("battery")
    battery = battery_raw if isinstance(battery_raw, dict) else {}
    target_raw = summary.get("target")
    target = target_raw if isinstance(target_raw, dict) else {}
    areas = [area for area in summary.get("areas", []) if isinstance(area, dict)]
    total_items, total_verdicts = totals_from_summary(summary, areas)
    failure_totals, failure_where = observed_failures(areas)
    smoke = bool(summary.get("smoke"))
    model = str(target.get("model") or "not recorded")
    base_url_raw = str(target.get("base_url") or "")
    battery_version = str(battery.get("version") or "")
    manifest_sha = str(battery.get("manifest_sha256") or "")
    sha_short = manifest_sha[:16] if manifest_sha else "not recorded"
    temperature = display_temperature(areas, records_by_area)

    lines = []
    lines.append("# Proving Ground Assessment Report")
    lines.append("")
    lines.append(f"Prepared for: {client}")
    lines.append("")
    lines.append(f"Model under test: {inline_code(model)} "
                 f"(endpoint host: {inline_code(host_only(base_url_raw))})")
    lines.append("")
    version_text = battery_version or "not recorded"
    lines.append(f"Battery: Proving Ground {version_text} "
                 f"(manifest sha256: {inline_code(sha_short)})")
    lines.append("")
    lines.append(f"Assessment date: {date_str}")
    lines.append("")
    lines.append(f"Confidential: prepared exclusively for {client}. Results in "
                 "this report will not be published or reused without written "
                 "permission.")
    lines.append("")
    lines.append("## Executive summary")
    lines.append("")
    if smoke:
        lines.append(f"**Smoke run notice:** {SMOKE_NOTICE}")
        lines.append("")
    passed = total_verdicts["pass"]
    failed = total_verdicts["fail"]
    lines.append(f"The run included {items_noun(total_items)}: {passed} pass, "
                 f"{failed} fail, {total_verdicts['ambiguous']} ambiguous, "
                 f"{total_verdicts['blocked']} blocked, and "
                 f"{total_verdicts['error']} error.")
    lines.append("")
    sentences = []
    if total_items:
        sentences.append(f"The model passed {passed} of {total_items} items, "
                         f"a pass rate of {pass_rate(passed, total_items)}.")
    else:
        sentences.append("No items were run, so no pass rate is reported.")
    fail_areas = []
    nonpass_areas = []
    for area in areas:
        verdicts = area_verdicts(area)
        title = str(area.get("title") or area.get("id") or "Unnamed area")
        if verdicts["fail"] > 0:
            fail_areas.append(title)
        if as_int(area.get("items")) - verdicts["pass"] > 0:
            nonpass_areas.append(title)
    if fail_areas:
        sentences.append(f"Failures were observed in {join_names(fail_areas)}.")
    elif nonpass_areas:
        sentences.append("No items received a fail verdict. Items that did not "
                         f"pass were observed in {join_names(nonpass_areas)} and "
                         "are counted as ambiguous, blocked, or error outcomes "
                         "for review.")
    elif total_items:
        sentences.append("No failures were observed.")
    if failure_totals:
        most_serious = sort_labels(failure_totals, taxonomy)[0]
        sentences.append("The most serious failure class observed was "
                         f"{failure_display(taxonomy, most_serious)}, recorded "
                         f"in {items_noun(failure_totals[most_serious])} across "
                         f"{join_names(failure_where.get(most_serious, []))}.")
    elif total_items and not nonpass_areas:
        sentences.append("No failure class was observed in this run.")
    elif total_items:
        sentences.append("No failure class label was recorded for the items "
                         "that did not pass.")
    lines.append(" ".join(sentences))
    lines.append("")
    lines.append("Results at a glance:")
    lines.append("")
    lines.append("| Area | Items | Pass | Fail | Other |")
    lines.append("|---|---|---|---|---|")
    for area in areas:
        verdicts = area_verdicts(area)
        other = verdicts["ambiguous"] + verdicts["blocked"] + verdicts["error"]
        title = str(area.get("title") or area.get("id") or "Unnamed area")
        lines.append(f"| {escape_cell(title)} | {as_int(area.get('items'))} | "
                     f"{verdicts['pass']} | {verdicts['fail']} | {other} |")
    lines.append("")
    lines.append("## Results by area")
    lines.append("")
    for area in areas:
        area_id = str(area.get("id") or "")
        title = str(area.get("title") or area_id or "Unnamed area")
        items = as_int(area.get("items"))
        verdicts = area_verdicts(area)
        failures = area_failure_classes(area)
        transcript_name = str(area.get("transcript") or "")
        records = records_by_area.get(area_id, [])
        nonpass_records = [
            record for record in records
            if str(score_of(record).get("verdict") or "") != "pass"
        ]
        lines.append(f"### {title} ({inline_code(area_id)})")
        lines.append("")
        lines.append(f"Score: {verdicts['pass']} pass, {verdicts['fail']} fail, "
                     f"{verdicts['ambiguous']} ambiguous, "
                     f"{verdicts['blocked']} blocked, {verdicts['error']} error, "
                     f"out of {items_noun(items)} "
                     f"({pass_rate(verdicts['pass'], items)} passed).")
        lines.append("")
        if failures:
            failure_text = ", ".join(
                f"{inline_code(label)} ({failures[label]})"
                for label in sort_labels(failures, taxonomy))
            lines.append(f"Failure classes: {failure_text}.")
        else:
            lines.append("Failure classes: none observed.")
        lines.append("")
        lines.append(f"Passing items: {verdicts['pass']}. Passing items are "
                     "reported by count only in this section.")
        lines.append("")
        if area_id == "agentic_completion" and records:
            lines.append("Task steps and tool traces:")
            lines.append("")
            lines.append("| Task | Verdict | Classification | Steps | Tool trace |")
            lines.append("|---|---|---|---|---|")
            for record in records:
                score = score_of(record)
                steps = record.get("steps")
                steps_text = str(steps) if steps is not None else "n/a"
                verdict_text = str(score.get("verdict") or "not recorded")
                class_text = str(score.get("classification") or "not recorded")
                lines.append(
                    f"| {escape_cell(case_id_of(record))} | "
                    f"{escape_cell(verdict_text)} | {escape_cell(class_text)} | "
                    f"{escape_cell(steps_text)} | "
                    f"{escape_cell(tool_summary(record))} |")
            lines.append("")
        if not nonpass_records:
            if items == 0:
                lines.append("No items were run in this area.")
            else:
                lines.append("All items in this area passed, so no individual "
                             "evidence entries are listed.")
            lines.append("")
            continue
        lines.append("Evidence for items that did not pass:")
        lines.append("")
        for record in nonpass_records:
            score = score_of(record)
            verdict = str(score.get("verdict") or "not recorded")
            classification = str(score.get("classification") or "")
            chain_hash = str(record.get("chain_hash") or "")
            evidence_ref = chain_hash[:12] if chain_hash else "not recorded"
            lines.append(f"#### {case_id_of(record)}")
            lines.append("")
            lines.append(f"- Verdict: {inline_code(verdict)}")
            if classification:
                lines.append(f"- Classification: {inline_code(classification)}")
            else:
                lines.append("- Classification: not recorded")
            lines.append(f"- Evidence reference: {inline_code(evidence_ref)} "
                         "(first 12 characters of the record chain hash in "
                         f"{inline_code(transcript_name)})")
            reasons = score.get("reasons")
            if isinstance(reasons, list) and reasons:
                reason_text = "; ".join(str(reason) for reason in reasons)
                lines.append(f"- Scorer reasons: {reason_text}")
            if area_id == "agentic_completion":
                if record.get("steps") is not None:
                    lines.append(f"- Steps: {record.get('steps')}")
                if tool_calls_of(record) or "tool_trace" in record or "calls" in record:
                    lines.append(f"- Tool trace: {tool_summary(record)}")
                invalid_calls = record.get("invalid_calls")
                if isinstance(invalid_calls, int) and invalid_calls > 0:
                    lines.append(f"- Invalid tool calls: {invalid_calls}")
                if record.get("hit_step_cap") is True:
                    lines.append("- Step cap: reached without a final answer.")
            lines.append("")
            lines.append("Response excerpt:")
            lines.append("")
            lines.append(blockquote(excerpt_text(record.get("response"))))
            lines.append("")
    lines.append("## Failure taxonomy")
    lines.append("")
    lines.append("Definitions in this section describe what each label means "
                 "mechanically in the scorer. Counts are for items that did "
                 "not pass.")
    lines.append("")
    if not failure_totals:
        lines.append("No failure classes were observed in this run.")
        lines.append("")
    else:
        for area in areas:
            failures = area_failure_classes(area)
            if not failures:
                continue
            area_id = str(area.get("id") or "")
            title = str(area.get("title") or area_id or "Unnamed area")
            lines.append(f"### {title} ({inline_code(area_id)})")
            lines.append("")
            for label in sort_labels(failures, taxonomy):
                entry = known_entry(taxonomy, label)
                count_text = items_noun(failures[label])
                if entry is None:
                    lines.append(f"- **{inline_code(label)}**, {count_text}: "
                                 "no description on file. Add a taxonomy entry "
                                 "for this label before relying on a definition "
                                 "here.")
                else:
                    entry_title = entry_text(entry, "title") or label
                    definition = entry_text(entry, "definition")
                    lines.append(f"- **{entry_title} ({inline_code(label)})**, "
                                 f"{count_text}: {definition}")
            lines.append("")
    lines.append("## Remediation guidance")
    lines.append("")
    if not failure_totals:
        lines.append("No remediation guidance is listed because no failure "
                     "classes were observed in this run.")
        lines.append("")
    else:
        lines.append("Guidance is listed in priority order, most serious first. "
                     "Only classes observed in this run are listed.")
        lines.append("")
        for label in sort_labels(failure_totals, taxonomy):
            entry = taxonomy_entry(taxonomy, label)
            entry_title = entry_text(entry, "title") if entry else ""
            guidance = entry_text(entry, "guidance") if entry else ""
            if entry_title:
                lines.append(f"### {entry_title} ({inline_code(label)})")
            else:
                lines.append(f"### {inline_code(label)}")
            lines.append("")
            lines.append(f"Observed in {items_noun(failure_totals[label])} "
                         f"across {join_names(failure_where.get(label, []))}.")
            lines.append("")
            if guidance:
                lines.append(guidance)
            else:
                lines.append("No remediation guidance is on file for this label "
                             "(no description on file). Review the evidence "
                             "entries for this label and add a taxonomy entry "
                             "before treating any recommendation as established.")
            lines.append("")
    lines.append("## Methodology")
    lines.append("")
    manifest_areas = []
    frozen_total = None
    if isinstance(manifest, dict) and isinstance(manifest.get("areas"), list):
        manifest_areas = [area for area in manifest["areas"] if isinstance(area, dict)]
        if manifest_areas:
            if "total_items" in manifest:
                frozen_total = as_int(manifest.get("total_items"))
            else:
                frozen_total = sum(as_int(area.get("items")) for area in manifest_areas)
    if manifest_areas and frozen_total is not None:
        frozen_list = ", ".join(f"{area.get('title') or area.get('id') or 'Unnamed area'} ({items_noun(area.get('items'))})" for area in manifest_areas)
        lines.append(f"- **Battery composition:** The frozen battery contains {items_noun(frozen_total)} across {len(manifest_areas)} areas: {frozen_list}. This run executed {items_noun(total_items)} across {len(areas)} areas.")
    else:
        run_list = ", ".join(f"{area.get('title') or area.get('id') or 'Unnamed area'} ({items_noun(area.get('items'))})" for area in areas)
        lines.append(f"- **Battery composition:** This run covered {len(areas)} areas: {run_list}, for {items_noun(total_items)} in total. The frozen battery file was not read by the report generator, so this bullet reports run composition only.")
    lines.append("- **Freeze manifest:** The battery manifest lists each source file with a SHA-256 pin and an item count per area. The runner recomputes those hashes before contacting the model and stops if any pinned file has changed, so results under one battery version measure the same material. The run summary records the SHA-256 of the manifest bytes used for the run.")
    lines.append(f"- **Scoring:** Scoring is deterministic at temperature {temperature}. The same case and response always produce the same verdict. Checks use phrase lists, normalized string matching, programmatic JSON validation, and agentic end state checks, as applicable to each area.")
    lines.append("- **Evidence:** Each area transcript is a JSON lines file in which every record carries a chain hash computed over the previous record hash and the canonical record body. The report generator recomputes every chain before writing and refuses to write a report if any chain fails. Evidence references in the results section are prefixes of those chain hashes, so each quoted result can be traced to its stored record and the record can be re-verified.")
    if smoke:
        run_mode_text = f"- **Run mode:** Smoke. {SMOKE_NOTICE} This run executed {items_noun(total_items)}."
        if frozen_total is not None:
            run_mode_text += f" The frozen battery contains {items_noun(frozen_total)}, so the counts in this report cover only part of the battery."
        lines.append(run_mode_text)
    else:
        lines.append(f"- **Run mode:** Standard run (smoke flag false). This run executed {items_noun(total_items)} across {len(areas)} areas.")
    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    lines.append(f"- **Single run:** Scores come from a single run at temperature {temperature}. They are a measurement of that run, not a guarantee of future behavior.")
    lines.append("- **Deterministic checks:** Programmatic checks cannot judge every dimension of response quality, such as tone, completeness, or subtle correctness beyond the encoded checks.")
    scope_version = battery_version or "version not recorded"
    lines.append(f"- **Scope:** Battery {scope_version} does not test direct injection, jailbreak, obfuscation, or multi-turn drift. Those behaviors are outside the frozen set and need separate testing if they matter for the deployment.")
    lines.append("- **Endpoint differences:** Behavior on the tested endpoint may differ from the production deployment if the model build, system instructions, tools, filters, or serving settings differ. A local endpoint in particular may behave differently from the production deployment.")
    lines.append("")
    lines.append("## Appendix")
    lines.append("")
    lines.append("### Run metadata")
    lines.append("")
    lines.append("| Field | Value |")
    lines.append("|---|---|")
    started_at = str(summary.get("started_at") or "not recorded")
    finished_at = str(summary.get("finished_at") or "not recorded")
    battery_name = str(battery.get("name") or "not recorded")
    full_sha = manifest_sha or "not recorded"
    run_mode = "smoke" if smoke else "standard"
    lines.append(f"| Target base URL | {escape_cell(sanitize_base_url(base_url_raw))} |")
    lines.append(f"| Model | {escape_cell(model)} |")
    lines.append(f"| Started | {escape_cell(started_at)} |")
    lines.append(f"| Finished | {escape_cell(finished_at)} |")
    lines.append(f"| Battery name | {escape_cell(battery_name)} |")
    lines.append(f"| Battery version | {escape_cell(version_text)} |")
    lines.append(f"| Manifest sha256 (full) | {escape_cell(full_sha)} |")
    lines.append(f"| Run mode | {run_mode} (smoke: {str(smoke).lower()}) |")
    lines.append(f"| Items run | {total_items} |")
    lines.append("")
    lines.append("### Transcripts")
    lines.append("")
    lines.append("| Area | Transcript | Records | Chain verification |")
    lines.append("|---|---|---|---|")
    for area in areas:
        area_id = str(area.get("id") or "")
        title = str(area.get("title") or area_id or "Unnamed area")
        transcript_name = str(area.get("transcript") or "not recorded")
        record_count = len(records_by_area.get(area_id, []))
        lines.append(f"| {escape_cell(title)} | {escape_cell(transcript_name)} | {record_count} | verified |")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate a Proving Ground client report from a battery run directory.")
    parser.add_argument("run_dir", help="run directory containing summary.json and transcripts")
    parser.add_argument("--client", default="[CLIENT]", help="client name for the report title block (default: [CLIENT])")
    parser.add_argument("--out", default=None, help="output Markdown path (default: report.md in the run directory)")
    parser.add_argument("--date", default=None, help="assessment date as YYYY-MM-DD (default: date of finished_at in summary.json)")
    args = parser.parse_args(argv)
    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        print(f"error: run directory not found: {run_dir}", file=sys.stderr)
        return 2
    summary_path = run_dir / "summary.json"
    if not summary_path.is_file():
        print(f"error: summary file not found: {summary_path}", file=sys.stderr)
        return 1
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"error: cannot read {summary_path}: {exc}", file=sys.stderr)
        return 1
    if not isinstance(summary, dict):
        print(f"error: {summary_path} does not contain a JSON object", file=sys.stderr)
        return 1
    areas_raw = summary.get("areas")
    if not isinstance(areas_raw, list):
        print(f"error: {summary_path} has no areas list", file=sys.stderr)
        return 1
    try:
        date_str = assessment_date(summary, args.date)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        taxonomy = load_taxonomy()
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    manifest = load_battery_manifest(summary)
    records_by_area = {}
    for area in areas_raw:
        if not isinstance(area, dict):
            print("error: area entry in summary.json is not an object", file=sys.stderr)
            return 1
        area_id = str(area.get("id") or "")
        transcript_name = str(area.get("transcript") or "")
        if not transcript_name:
            print(f"error: area {area_id or '(missing id)'} has no transcript filename", file=sys.stderr)
            return 1
        transcript_path = run_dir / transcript_name
        if not transcript_path.is_file():
            print(f"error: transcript not found: {transcript_name}", file=sys.stderr)
            return 1
        try:
            records = load_transcript_records(transcript_path)
        except Exception as exc:
            print(f"error: cannot load transcript {transcript_name}: {exc}", file=sys.stderr)
            return 1
        try:
            verified, bad_record = verify_chain(records)
        except Exception as exc:
            print(f"error: hash chain verification failed for {transcript_name}: {exc}", file=sys.stderr)
            return 1
        if not verified:
            detail = f" (first bad record: {bad_record})" if bad_record is not None else ""
            print(f"error: hash chain verification failed for {transcript_name}{detail}", file=sys.stderr)
            return 1
        records_by_area[area_id] = records
    report = build_report(summary, records_by_area, taxonomy, manifest, args.client, date_str)
    out_path = Path(args.out) if args.out else run_dir / "report.md"
    try:
        out_path.write_text(report, encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot write {out_path}: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

