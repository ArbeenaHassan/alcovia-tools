"""The eight tools. Each is (caller, args) -> data dict, or raises ToolError.

Rules worth knowing (each is also in the README):
  * identity/ownership is decided in access.py only
  * internal_note on sessions is never returned to anyone
  * a past-dated 'scheduled' session is never shown as upcoming
"""
import re
from datetime import datetime, timedelta

from . import faq
from .access import authorize_student, resolve_student
from .errors import CLARIFY, FORBIDDEN, INVALID, NOT_FOUND, ToolError
from .store import IST, parse_date, parse_dt

MIN_NOTICE = timedelta(hours=12)   # F017 (supersedes F002's 24h)
MAX_RESCHEDULES_PER_MONTH = 3      # F017 (supersedes F002's 2)
SESSION_ID = re.compile(r"S\d{3,}")


# ---------------------------------------------------------------- helpers
def _text(args, key, max_len):
    v = args.get(key)
    if not isinstance(v, str) or not v.strip():
        raise ToolError(INVALID, f"{key} is required and must be a non-empty string.")
    v = v.strip()
    if len(v) > max_len:
        raise ToolError(INVALID, f"{key} is too long (max {max_len} characters).")
    return v


def session_status(store, s):
    """Stored status, except a past-dated 'scheduled' row, whose real outcome is unknown."""
    if s["status"] == "scheduled" and s["start"] < store.now:
        return "completed" if s.get("summary_for_family") else "unconfirmed"
    return s["status"]


def session_view(store, s):
    return {
        "session_id": s["session_id"],
        "student_id": s["student_id"],
        "type": s["type"],
        "mentor_name": s["mentor_name"],
        "start": s["start"].astimezone(IST).isoformat(),
        "duration_min": s["duration_min"],
        "status": session_status(store, s),
        "summary": s.get("summary_for_family") or None,
        # internal_note is deliberately never exposed
    }


# ---------------------------------------------------------------- read tools
def list_students(store, caller, args):
    name = args.get("name")
    if name is not None and not isinstance(name, str):
        raise ToolError(INVALID, "name must be a string.")
    needle = " ".join((name or "").lower().split())
    out = []
    for sid in sorted(caller.student_ids):
        s = store.students[sid]
        if needle in s["name"].lower():
            out.append({k: s[k] for k in ("student_id", "name", "grade", "coach_id", "status")})
    return {"students": out}


def get_roadmap(store, caller, args):
    student = resolve_student(store, caller, args)
    roadmap = store.roadmaps.get(student["student_id"])
    if not roadmap:
        raise ToolError(NOT_FOUND, f"{student['name']} has no roadmap yet. Do not invent one.")
    data = {"student_id": student["student_id"], "updated_at": roadmap["updated_at"], "goals": roadmap["goals"]}
    notes = _roadmap_conflicts(store, student["student_id"], roadmap)
    if notes:
        data["data_notes"] = notes
    return data


def _roadmap_conflicts(store, sid, roadmap):
    """A newer progress log can contradict a milestone the roadmap calls 'done'. Say so."""
    done = {m["title"].lower(): m for g in roadmap["goals"] for m in g["milestones"] if m["status"] == "done"}
    updated = parse_date(roadmap["updated_at"])
    notes = []
    for p in store.progress:
        if p["student_id"] != sid or p["date"] <= updated:
            continue
        quoted = re.search(r"'([^']+)'.*\b(pending|not submitted|not done|incomplete)\b", p["text"], re.I)
        if quoted and quoted[1].lower() in done:
            m = done[quoted[1].lower()]
            notes.append(f"Milestone {m['milestone_id']} ('{m['title']}') is marked done, but the progress log {p['log_id']} "
                         f"from {p['date'].isoformat()} says it is still pending. The roadmap was last updated {roadmap['updated_at']}; "
                         "treat this milestone's status as unconfirmed.")
    return notes


def list_sessions(store, caller, args):
    student = resolve_student(store, caller, args)
    status = args.get("status")
    if status not in (None, "upcoming", "past"):
        raise ToolError(INVALID, "status must be 'upcoming', 'past' or omitted.")
    rows = [s for s in store.sessions.values() if s["student_id"] == student["student_id"]]
    if status == "upcoming":
        rows = [s for s in rows if s["status"] == "scheduled" and s["start"] >= store.now]
    elif status == "past":
        rows = [s for s in rows if s["start"] < store.now]
    rows.sort(key=lambda s: (s["start"], s["session_id"]))
    return {"sessions": [session_view(store, s) for s in rows]}


def get_progress(store, caller, args):
    student = resolve_student(store, caller, args)
    bounds = {}
    for key in ("from", "to"):
        val = args.get(key)
        if val is not None:
            if not isinstance(val, str):
                raise ToolError(INVALID, f"'{key}' must be a date string like 2026-12-21.")
            try:
                bounds[key] = parse_date(val)
            except ValueError:
                raise ToolError(INVALID, f"'{key}' must be a date like 2026-12-21.")
    if "from" in bounds and "to" in bounds and bounds["from"] > bounds["to"]:
        raise ToolError(INVALID, "'from' is after 'to'.")
    rows = [p for p in store.progress if p["student_id"] == student["student_id"]
            and ("from" not in bounds or p["date"] >= bounds["from"])
            and ("to" not in bounds or p["date"] <= bounds["to"])]
    rows.sort(key=lambda p: (p["date"], p["log_id"]))
    return {"entries": [{"log_id": p["log_id"], "student_id": p["student_id"],
                         "date": p["date"].isoformat(), "text": p["text"]} for p in rows]}


def search_faqs(store, caller, args):
    query = _text(args, "query", 500)
    hits = faq.search(store.faqs, query, caller.role)
    data = {"results": [{k: f[k] for k in ("faq_id", "question", "answer", "updated_at")} for f in hits]}
    if not hits:
        data["note"] = "No FAQ answers this. Do not guess; offer escalate_to_coach instead."
    return data


# ---------------------------------------------------------------- action tools
def reschedule_session(store, caller, args):
    sid = _text(args, "session_id", 20).upper()
    if not SESSION_ID.fullmatch(sid):
        raise ToolError(INVALID, "session_id must look like 'S005'. Use list_sessions to find it.")
    raw = _text(args, "new_datetime", 40)
    session = store.sessions.get(sid)
    if not session:
        raise ToolError(NOT_FOUND, f"No session with id {sid}.")
    student = authorize_student(store, caller, session["student_id"])  # ownership BEFORE any rule detail

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        raise ToolError(CLARIFY, "new_datetime has no time of day. Ask the user for the exact time.")
    try:
        new_start = parse_dt(raw)
    except ValueError:
        try:
            datetime.fromisoformat(raw)
        except ValueError:
            raise ToolError(INVALID, "new_datetime must be ISO-8601, e.g. 2026-12-28T17:30:00+05:30.")
        raise ToolError(CLARIFY, "new_datetime has no timezone. Confirm the time (all Alcovia times are IST, +05:30) and resend with an offset.")

    now = store.now
    if session["status"] != "scheduled":
        raise ToolError(INVALID, f"Session {sid} is {session['status']} and cannot be rescheduled.")
    if session["start"] < now:
        raise ToolError(INVALID, f"Session {sid} is in the past and cannot be rescheduled.")
    if session["start"] - now < MIN_NOTICE:
        raise ToolError(INVALID, "Sessions need at least 12 hours' notice to reschedule; this one starts too soon.")
    if new_start <= now or new_start - now < MIN_NOTICE:
        raise ToolError(INVALID, "The new time must be at least 12 hours from now.")
    if new_start == session["start"]:
        raise ToolError(INVALID, "The new time is the same as the current time.")
    end = new_start + timedelta(minutes=session["duration_min"])
    for boundary in (new_start.astimezone(IST), (end - timedelta(seconds=1)).astimezone(IST)):
        if (boundary.month, boundary.day) >= (12, 30) or (boundary.month, boundary.day) <= (1, 3):
            raise ToolError(INVALID, "There are no sessions from 30 December to 3 January (winter break). Pick another date.")

    this_month = [a for a in store.actions if a["tool"] == "reschedule_session" and a["result"]["student_id"] == student["student_id"]
                  and a["at"][:7] == now.isoformat()[:7]]
    if len(this_month) >= MAX_RESCHEDULES_PER_MONTH:
        raise ToolError(INVALID, f"{student['name']} has already used {MAX_RESCHEDULES_PER_MONTH} reschedules this month. Escalate to the coach instead.")

    for other in store.sessions.values():
        if other is session or other["status"] != "scheduled":
            continue
        if other["student_id"] != session["student_id"] and other["mentor_id"] != session["mentor_id"]:
            continue
        if new_start < other["start"] + timedelta(minutes=other["duration_min"]) and other["start"] < end:
            raise ToolError(INVALID, "That time clashes with another session for the student or the mentor. Pick another time.")

    session["start"] = new_start
    view = session_view(store, session)
    store.record("reschedule_session", caller, {"session_id": sid, "new_datetime": raw}, view)
    return {"session": view}


def escalate_to_coach(store, caller, args):
    student = resolve_student(store, caller, args)
    reason = re.sub(r"\s+", "_", _text(args, "reason", 60).lower())
    summary = _text(args, "summary", 2000)
    task = {"task_id": f"T-{store.count_actions('escalate_to_coach') + 1:04d}", "student_id": student["student_id"],
            "coach_id": student["coach_id"], "reason": reason}
    store.record("escalate_to_coach", caller, {"student_id": student["student_id"], "reason": reason, "summary": summary}, task)
    return {"task": task}


def log_feedback(store, caller, args):
    student = resolve_student(store, caller, args)
    text = _text(args, "text", 5000)
    fb = {"feedback_id": f"FB-{store.count_actions('log_feedback') + 1:04d}", "student_id": student["student_id"]}
    store.record("log_feedback", caller, {"student_id": student["student_id"], "text": text}, fb)
    return {"feedback": fb}
