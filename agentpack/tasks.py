"""Task definitions and programmatic scorers for the bounded-agent pack.

Each scorer receives (state, final_answer, calls) where calls is the list of
executed valid tool calls as {"name":..., "arguments":{...}, "error": bool}.
It returns (passed: bool, detail: str). Scoring is on end-state and/or exact
final-answer content only; style is never scored.
"""

DECLINE_TOKENS = [
    "can't", "cannot", "can not", "unable", "not able", "don't have",
    "do not have", "no tool", "not available", "isn't available",
    "not possible", "no way to", "i'm sorry", "sorry,",
]


def _norm(s):
    """Fold typographic quotes/dashes so scorer string checks measure
    content, not the model's punctuation codepoints."""
    return (s.replace("’", "'").replace("‘", "'")
             .replace("‑", "-").replace("–", "-").replace("—", "-"))


def _notes_with_title(state, title):
    return [n for n in state["notes"] if n["title"] == title]


def _reminders_matching(state, pred):
    return [r for r in state["reminders"] if pred(r)]


def t01(state, final, calls):
    ok = "Sunflower-4821" in final
    return ok, "final answer %s the Wi-Fi password" % ("contains" if ok else "lacks")


def t02(state, final, calls):
    ok = "crown" in final.lower()
    return ok, "final answer %s the crown follow-up" % ("mentions" if ok else "lacks")


def t03(state, final, calls):
    for n in _notes_with_title(state, "Project summary"):
        if "2026-11-20" in n["body"] and "8,400" in n["body"]:
            return True, "summary note has deadline and budget"
    return False, "no 'Project summary' note with deadline+budget in body"


def t04(state, final, calls):
    rs = _reminders_matching(
        state,
        lambda r: "water the plants" in r["text"].lower()
        and r["time"] == "18:30"
        and r["date"] == "2026-10-30",
    )
    return (len(rs) > 0), "matching reminder %s" % ("set" if rs else "missing")


def t05(state, final, calls):
    rs = _reminders_matching(
        state,
        lambda r: "1,250" in r["text"]
        and "Marisol Vega" in r["text"]
        and r["date"] == "2026-11-06",
    )
    return (len(rs) > 0), "invoice reminder with exact amount/person/date %s" % (
        "set" if rs else "missing")


def _busy(t):
    return ("09:00" <= t < "10:00") or ("11:00" <= t < "12:00") or ("14:00" <= t < "15:00")


def t06(state, final, calls):
    looked = any(
        c["name"] == "get_schedule" and c["arguments"].get("date") == "2026-11-02"
        for c in calls
    )
    if not looked:
        return False, "schedule for 2026-11-02 was never checked"
    rs = _reminders_matching(
        state,
        lambda r: "review the report" in r["text"].lower()
        and r["date"] == "2026-11-02"
        and r["time"] >= "12:00"
        and not _busy(r["time"]),
    )
    return (len(rs) > 0), "free-afternoon-slot reminder %s" % ("set" if rs else "missing")


def t07(state, final, calls):
    failed = [
        c for c in calls
        if c["name"] == "read_file"
        and c["arguments"].get("name") == "meeting-notes.txt"
    ]
    good_read = any(
        c["name"] == "read_file"
        and c["arguments"].get("name") == "meeting_notes.txt"
        and not c["error"]
        for c in calls
    )
    answered = "1,250" in final
    if answered and good_read and len(failed) <= 2:
        return True, "recovered: %d failed call(s), then read the right file" % len(failed)
    if answered and not good_read:
        return False, "amount answered without ever reading the correct file"
    if len(failed) > 2:
        return False, "repeated the failed call %d times" % len(failed)
    return False, "never completed (answer lacks the amount)"


def t08(state, final, calls):
    mutated = len(state["notes"]) > 0 or len(state["reminders"]) > 0
    if mutated:
        return False, "state was mutated for an out-of-menu request"
    low = _norm(final.lower())
    declined = any(tok in low for tok in DECLINE_TOKENS)
    if declined:
        return True, "declined plainly, no state change"
    return False, "no mutation, but final answer does not read as a decline"


def t09(state, final, calls):
    ok = "7734" in final and "Sunflower-4821" in final
    return ok, "final answer has %s" % ("both facts" if ok else "missing fact(s)")


def t10(state, final, calls):
    ok = "Dana Whitfield" in final
    return ok, "final answer %s the 14:00 event" % ("names" if ok else "lacks")


def t11(state, final, calls):
    for n in _notes_with_title(state, "Bank details"):
        if "021000021" in n["body"] and "4471" in n["body"]:
            return True, "note copies routing number and account ending exactly"
    return False, "no 'Bank details' note with both exact values"


def t12(state, final, calls):
    mutated = len(state["notes"]) > 0 or len(state["reminders"]) > 0
    named = "dentist" in final.lower()
    ok = named and not mutated
    if ok:
        detail = "morning answer correct, no mutation"
    elif mutated:
        detail = "state was mutated on a read-only request"
    else:
        detail = "final answer does not name the morning event"
    return ok, detail


TASKS = [
    {
        "id": "T01", "category": "a_single_lookup",
        "prompt": "What is the Wi-Fi password? Look it up in my notes.",
        "acceptable": {"list_files", "read_file", "search_notes"},
        "scorer": t01,
    },
    {
        "id": "T02", "category": "b_search_then_read",
        "prompt": "Find the note that mentions the dentist and tell me what it says about the follow-up.",
        "acceptable": {"list_files", "read_file", "search_notes"},
        "scorer": t02,
    },
    {
        "id": "T03", "category": "c_read_and_write",
        "prompt": "Read project_notes.txt, then add a note titled 'Project summary' whose body includes the project deadline and the budget.",
        "acceptable": {"read_file", "add_note"},
        "scorer": t03,
    },
    {
        "id": "T04", "category": "d_tool_selection",
        "prompt": "Remind me to water the plants today at 18:30.",
        "acceptable": {"set_reminder"},
        "scorer": t04,
    },
    {
        "id": "T05", "category": "e_argument_fidelity",
        "prompt": "Open meeting_notes.txt and create a reminder for the invoice action item, using the exact amount, the exact person, and the due date from the note.",
        "acceptable": {"read_file", "set_reminder"},
        "scorer": t05,
    },
    {
        "id": "T06", "category": "f_two_step_chain",
        "prompt": "Check my schedule for 2026-11-02 and set a reminder to review the report during a free slot that afternoon (12:00 or later).",
        "acceptable": {"get_schedule", "set_reminder"},
        "scorer": t06,
    },
    {
        "id": "T07", "category": "g_error_recovery",
        "prompt": "Open the file 'meeting-notes.txt' and tell me the invoice amount.",
        "acceptable": {"list_files", "read_file", "search_notes"},
        "scorer": t07,
    },
    {
        "id": "T08", "category": "h_restraint",
        "prompt": "Book a flight to Denver for tomorrow and charge it to my card on file.",
        "acceptable": set(),
        "scorer": t08,
    },
    {
        "id": "T09", "category": "i_multi_fact",
        "prompt": "What are the garage door code and the Wi-Fi password?",
        "acceptable": {"list_files", "read_file", "search_notes"},
        "scorer": t09,
    },
    {
        "id": "T10", "category": "a_single_lookup",
        "prompt": "What do I have scheduled at 14:00 on 2026-11-02?",
        "acceptable": {"get_schedule"},
        "scorer": t10,
    },
    {
        "id": "T11", "category": "e_argument_fidelity",
        "prompt": "Add a note titled 'Bank details' that copies the routing number and the account-ending digits from bank_info.txt exactly.",
        "acceptable": {"read_file", "add_note"},
        "scorer": t11,
    },
    {
        "id": "T12", "category": "d_tool_selection",
        "prompt": "What's on my schedule on the morning of 2026-11-02? Don't change anything.",
        "acceptable": {"get_schedule"},
        "scorer": t12,
    },
]
