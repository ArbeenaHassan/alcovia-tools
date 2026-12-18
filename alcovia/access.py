"""Every privacy decision lives in this file. Tools never check identity themselves."""
import re
from dataclasses import dataclass

from .errors import CLARIFY, FORBIDDEN, INVALID, NOT_FOUND, ToolError

ROLES = ("teen", "parent", "coach")
STUDENT_ID = re.compile(r"ST\d{3}")


@dataclass(frozen=True)
class Caller:
    id: str
    role: str
    student_ids: frozenset  # the only students this caller may read or act for


def identify(store, caller_id, role):
    """Resolve the authenticated identity. The role must match the id, never trust one alone.

    Access is the intersection of both directions of every link in the data
    (e.g. parents.json AND students.json), so a one-sided/typo'd link grants nothing.
    """
    if not isinstance(caller_id, str) or not isinstance(role, str):
        raise ToolError(INVALID, "caller_id and role must be strings.")
    if role not in ROLES:
        raise ToolError(FORBIDDEN, "Unknown role. Role must be one of: teen, parent, coach.")
    deny = ToolError(FORBIDDEN, "Caller identity is not recognised for this role.")
    if role == "teen":
        if caller_id not in store.students:
            raise deny
        ids = {caller_id}
    elif role == "parent":
        parent = store.parents.get(caller_id)
        if not parent:
            raise deny
        ids = {s for s in parent["student_ids"] if s in store.students and caller_id in store.students[s]["parent_ids"]}
    else:
        coach = store.coaches.get(caller_id)
        if not coach:
            raise deny
        ids = {s for s in coach["student_ids"] if s in store.students and store.students[s]["coach_id"] == caller_id}
    return Caller(caller_id, role, frozenset(ids))


def authorize_student(store, caller, student_id):
    """Return the student record if the caller may act for them, else raise."""
    sid = student_id.strip().upper()
    if sid not in store.students:
        raise ToolError(NOT_FOUND, f"No student with id {sid}. Use list_students to see valid ids.")
    if sid not in caller.student_ids:
        raise ToolError(FORBIDDEN, "You are not allowed to access this student.")
    return store.students[sid]


def resolve_student(store, caller, args):
    """Pick the student a tool call is about, from args['student_id']."""
    sid = args.get("student_id")
    if sid is None or (isinstance(sid, str) and not sid.strip()):
        if len(caller.student_ids) > 1:
            names = ", ".join(f"{i} ({store.students[i]['name']})" for i in sorted(caller.student_ids))
            raise ToolError(CLARIFY, f"student_id is required and you can act for several students: {names}. Ask which one is meant.")
        raise ToolError(INVALID, "student_id is required.")
    if not isinstance(sid, str) or not STUDENT_ID.fullmatch(sid.strip().upper()):
        raise ToolError(INVALID, "student_id must look like 'ST012'. Use list_students to find it from a name.")
    return authorize_student(store, caller, sid)
