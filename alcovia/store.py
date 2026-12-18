"""Loads the JSON dataset, cleans the known mess once, and owns all mutable state.

Cleaning done here (so no tool has to think about it):
  * student names: whitespace trimmed, all-lowercase names title-cased
  * session S057 appears twice (identical rows): de-duplicated by session_id
  * session times arrive in mixed zones (+05:30 and Z): parsed to aware datetimes
  * progress dates arrive as YYYY-MM-DD and DD/MM/YYYY: parsed to dates
  * progress student ids with wrong case ("st003"): upper-cased
State changes (reschedules, escalations, feedback) are appended to actions_log.jsonl and
replayed on start-up, so a restart never forgets an action.
"""
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))


def parse_dt(text):
    """ISO-8601 with an explicit offset -> aware datetime. Raises ValueError otherwise."""
    dt = datetime.fromisoformat(str(text).strip())
    if dt.tzinfo is None:
        raise ValueError("no timezone")
    return dt


def parse_date(text):
    """YYYY-MM-DD or DD/MM/YYYY (the data's own day-first format) -> date."""
    t = str(text).strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
    if m:
        return date(int(m[3]), int(m[2]), int(m[1]))
    return date.fromisoformat(t)


def clean_name(name):
    name = " ".join(str(name).split())
    return name.title() if name.islower() else name


class Store:
    def __init__(self, data_dir, log_path):
        self.data_dir = Path(data_dir)
        self.log_path = Path(log_path)
        self.load()

    def _read(self, name):
        with open(self.data_dir / name, encoding="utf-8") as f:
            return json.load(f)

    def load(self):
        meta = self._read("meta.json")
        self.now = datetime.fromisoformat(meta["now"])
        self.students = {}
        for s in self._read("students.json"):
            s = dict(s, student_id=s["student_id"].strip().upper(), name=clean_name(s["name"]))
            self.students[s["student_id"]] = s
        self.parents = {p["parent_id"]: p for p in self._read("parents.json")}
        self.coaches = {c["coach_id"]: c for c in self._read("coaches.json")}
        self.roadmaps = {r["student_id"].strip().upper(): r for r in self._read("roadmaps.json")}
        self.faqs = self._read("faqs.json")

        self.sessions = {}
        for s in self._read("sessions.json"):
            if s["session_id"] in self.sessions:
                continue  # exact duplicate row (S057)
            s = dict(s, student_id=s["student_id"].strip().upper(), start=parse_dt(s["start"]))
            self.sessions[s["session_id"]] = s

        self.progress = []
        for p in self._read("progress_logs.json"):
            self.progress.append(dict(p, student_id=p["student_id"].strip().upper(), date=parse_date(p["date"])))

        self.actions = []
        self._replay_log()

    # ---- action log -------------------------------------------------------------
    def _replay_log(self):
        if not self.log_path.exists():
            return
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            self.actions.append(entry)
            if entry["tool"] == "reschedule_session":
                sess = self.sessions.get(entry["result"]["session_id"])
                if sess:
                    sess["start"] = parse_dt(entry["result"]["start"])

    def record(self, tool, caller, args, result):
        entry = {
            "action_id": f"A-{len(self.actions) + 1:04d}",
            "at": self.now.isoformat(),
            "tool": tool,
            "caller_id": caller.id,
            "role": caller.role,
            "args": args,
            "result": result,
        }
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        self.actions.append(entry)

    def count_actions(self, tool):
        return sum(1 for a in self.actions if a["tool"] == tool)

    def reset(self):
        if self.log_path.exists():
            self.log_path.unlink()
        self.load()
