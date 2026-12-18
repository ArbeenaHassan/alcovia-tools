"""Tool catalogue served by GET /tools. These descriptions are what a model reads."""
from . import tools

_SID = {"type": "string", "pattern": "^ST\\d{3}$",
        "description": "Student id such as 'ST012'. Get it from list_students; never guess or build one from a name."}

TOOLS = [
    {
        "name": "list_students",
        "fn": tools.list_students,
        "description": (
            "List the students the current user is allowed to act for (a teen sees only themself, a parent their linked children, "
            "a coach their assigned students). Call this FIRST whenever you need a student_id, or to find out which child/student "
            "the user means. Optional 'name' filters by case-insensitive partial match; no match returns an empty list (not an error). "
            "Returns student_id, name, grade, coach_id, status ('active' or 'paused')."),
        "input_schema": {"type": "object", "properties": {"name": {"type": "string", "description": "Optional part of a student's name."}}},
    },
    {
        "name": "get_roadmap",
        "fn": tools.get_roadmap,
        "description": (
            "Get a student's goals and milestones (status: done, in_progress, not_started, with due dates) and when the roadmap was last "
            "updated. Use for 'what's left on the roadmap?' or 'what is due soon?'. If 'data_notes' is present, the roadmap contradicts a "
            "newer progress log: tell the user the milestone status is unconfirmed instead of stating it as fact. "
            "Errors: not_found = this student has no roadmap yet (say so, do not make one up); forbidden = not this user's student; "
            "needs_clarification = the user has several students, ask which."),
        "input_schema": {"type": "object", "properties": {"student_id": _SID}, "required": ["student_id"]},
    },
    {
        "name": "list_sessions",
        "fn": tools.list_sessions,
        "description": (
            "List a student's mentor sessions, earliest first, with times in IST. Use status='upcoming' for 'when is the next session?' "
            "(only sessions that are scheduled and still in the future), status='past' for what has already happened (includes the "
            "family-facing summary), or omit it for all, including cancelled ones. A past session whose outcome was never recorded has "
            "status 'unconfirmed'. Use the session_id from here when calling reschedule_session. Internal mentor notes are never returned."),
        "input_schema": {"type": "object", "properties": {"student_id": _SID, "status": {"type": "string", "enum": ["upcoming", "past"], "description": "Omit for all sessions."}}, "required": ["student_id"]},
    },
    {
        "name": "get_progress",
        "fn": tools.get_progress,
        "description": (
            "Get dated progress log entries for a student, earliest first. 'from' and 'to' are inclusive dates (YYYY-MM-DD) and both are "
            "optional. An empty 'entries' list means nothing was logged in that range; it does not mean the student did nothing, so say "
            "'no entries logged' rather than describing progress."),
        "input_schema": {"type": "object", "properties": {"student_id": _SID,
                         "from": {"type": "string", "format": "date", "description": "Inclusive start, YYYY-MM-DD."},
                         "to": {"type": "string", "format": "date", "description": "Inclusive end, YYYY-MM-DD."}}, "required": ["student_id"]},
    },
    {
        "name": "search_faqs",
        "fn": tools.search_faqs,
        "description": (
            "Search the programme FAQs (policies, session length, refunds, workshops, support hours...). Use for general 'how does X work' "
            "questions, not for one student's data. Results are ranked best first and only include entries this user may see; when two "
            "entries covered the same question the newest is used. Quote the answer as given. If 'results' is empty the FAQs do not cover "
            "it: say so and offer escalate_to_coach, do not answer from memory."),
        "input_schema": {"type": "object", "properties": {"query": {"type": "string", "description": "The question in plain words, e.g. 'how long is a mentor session'."}}, "required": ["query"]},
    },
    {
        "name": "reschedule_session",
        "fn": tools.reschedule_session,
        "description": (
            "ACTION: moves a real session. Only call after the user has clearly asked for it AND stated the exact new date and time; if "
            "unsure, ask them first. Get session_id from list_sessions (status 'upcoming'). Rules enforced: session must be scheduled and "
            "at least 12 hours away, new time at least 12 hours away, no sessions 30 Dec-3 Jan, no clash with the student's or mentor's other "
            "sessions, max 3 reschedules per student per month. new_datetime needs a UTC offset, e.g. '2026-12-28T17:30:00+05:30' "
            "(Alcovia times are IST). Errors: invalid_request = a rule above was broken, the message says which, tell the user and do "
            "not retry the same time; needs_clarification = time missing a time-of-day or offset, ask the user; forbidden = not this user's "
            "session; not_found = unknown session_id. On success returns the updated session."),
        "input_schema": {"type": "object", "properties": {"session_id": {"type": "string", "pattern": "^S\\d{3,}$", "description": "e.g. 'S005'."},
                         "new_datetime": {"type": "string", "description": "ISO-8601 with offset, e.g. 2026-12-28T17:30:00+05:30."}},
                         "required": ["session_id", "new_datetime"]},
    },
    {
        "name": "escalate_to_coach",
        "fn": tools.escalate_to_coach,
        "description": (
            "ACTION: creates a task for the student's coach. Use when the user needs a human: changing a mentor, a concern about progress or "
            "wellbeing, a payment or pause request, something no other tool can do, or a question the FAQs do not answer. Not a substitute "
            "for reschedule_session. Nothing is sent to the coach directly; a task is created. 'reason' is a short snake_case label such as "
            "mentor_change, schedule_problem, progress_concern, wellbeing, payment_query, programme_pause or other. 'summary' must be "
            "self-contained (who, what, any preferences) because the coach will not see this chat. Returns task_id and the coach_id."),
        "input_schema": {"type": "object", "properties": {"student_id": _SID,
                         "reason": {"type": "string", "description": "Short snake_case label, e.g. mentor_change."},
                         "summary": {"type": "string", "description": "Self-contained description for the coach, max 2000 chars."}},
                         "required": ["student_id", "reason", "summary"]},
    },
    {
        "name": "log_feedback",
        "fn": tools.log_feedback,
        "description": (
            "ACTION: records feedback or a complaint about the programme, a session or a mentor against a student. Use when the user wants "
            "something noted or reported and does not need a reply from a person; if they want a human to act, use escalate_to_coach "
            "(optionally also log it). Put the user's own words in 'text'. Returns feedback_id."),
        "input_schema": {"type": "object", "properties": {"student_id": _SID, "text": {"type": "string", "description": "The feedback, max 5000 chars."}}, "required": ["student_id", "text"]},
    },
]

BY_NAME = {t["name"]: t for t in TOOLS}


def public_catalogue():
    return [{k: t[k] for k in ("name", "description", "input_schema")} for t in TOOLS]
