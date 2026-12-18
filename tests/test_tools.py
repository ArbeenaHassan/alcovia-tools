"""Run: python3 -m unittest discover -s tests -v

Each test says what "correct" means and why, based on a specific thing found in the data.
"""
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from alcovia.service import Service  # noqa: E402

DATA = ROOT / "data"


class Base(unittest.TestCase):
    def setUp(self):
        self.log = Path(tempfile.mkdtemp()) / "actions_log.jsonl"
        self.svc = Service(DATA, self.log)

    def call(self, tool, caller, role, **args):
        return self.svc.call(tool, {"caller_id": caller, "role": role, "args": args})

    def ok(self, tool, caller, role, **args):
        r = self.call(tool, caller, role, **args)
        self.assertTrue(r["ok"], r)
        return r["data"]

    def err(self, tool, caller, role, code, **args):
        r = self.call(tool, caller, role, **args)
        self.assertFalse(r["ok"], f"expected {code}, got success: {r}")
        self.assertEqual(r["error"]["code"], code, r)
        return r["error"]["message"]

    def log_lines(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []


class SampleCalls(Base):
    def test_every_sample_call_matches_exactly(self):
        for sample in json.loads((DATA / "sample_calls.json").read_text()):
            with self.subTest(tool=sample["tool"]):
                req = sample["request"]
                got = self.svc.call(sample["tool"], req)
                self.assertEqual(got, sample["response"])


class Identity(Base):
    def test_role_must_match_id(self):
        self.err("list_students", "P001", "teen", "forbidden")
        self.err("list_students", "ST001", "parent", "forbidden")
        self.err("list_students", "C01", "parent", "forbidden")
        self.err("list_students", "P001", "coach", "forbidden")

    def test_unknown_caller_and_role(self):
        self.err("list_students", "P999", "parent", "forbidden")
        self.err("list_students", "P001", "admin", "forbidden")
        r = self.svc.call("list_students", {"role": "parent", "args": {}})
        self.assertEqual(r["error"]["code"], "invalid_request")

    def test_args_not_object_and_unknown_tool(self):
        r = self.svc.call("list_students", {"caller_id": "P001", "role": "parent", "args": [1]})
        self.assertEqual(r["error"]["code"], "invalid_request")
        self.assertEqual(self.svc.call("drop_tables", {})["error"]["code"], "not_found")
        self.assertEqual(self.svc.call("list_students", [])["error"]["code"], "invalid_request")


class Privacy(Base):
    READ_TOOLS = [("get_roadmap", {}), ("list_sessions", {}), ("get_progress", {})]

    def test_teen_sees_only_self_including_siblings(self):
        self.assertEqual([s["student_id"] for s in self.ok("list_students", "ST005", "teen")["students"]], ["ST005"])
        for tool, extra in self.READ_TOOLS:
            self.err(tool, "ST005", "teen", "forbidden", student_id="ST006", **extra)  # sibling, same parent
            self.err(tool, "ST005", "teen", "forbidden", student_id="ST001", **extra)

    def test_parent_only_linked_children(self):
        self.assertEqual([s["student_id"] for s in self.ok("list_students", "P004", "parent")["students"]], ["ST005", "ST006"])
        self.assertEqual([s["student_id"] for s in self.ok("list_students", "P006", "parent")["students"]], ["ST008"])
        for tool, extra in self.READ_TOOLS:
            self.err(tool, "P001", "parent", "forbidden", student_id="ST002", **extra)

    def test_coach_only_own_students(self):
        ids = [s["student_id"] for s in self.ok("list_students", "C01", "coach")["students"]]
        self.assertEqual(ids, ["ST001", "ST002", "ST005", "ST008", "ST012"])
        self.err("list_sessions", "C01", "coach", "forbidden", student_id="ST003")  # C02's student

    def test_name_filter_cannot_reach_other_families(self):
        self.assertEqual(self.ok("list_students", "P001", "parent", name="Diya")["students"], [])
        self.assertEqual(self.ok("list_students", "P001", "parent", name="")["students"][0]["student_id"], "ST001")

    def test_no_contact_details_or_other_fields_leak(self):
        s = self.ok("list_students", "C01", "coach")["students"][0]
        self.assertEqual(set(s), {"student_id", "name", "grade", "coach_id", "status"})
        blob = json.dumps([self.ok("list_students", "C01", "coach"), self.ok("list_sessions", "C01", "coach", student_id="ST001")])
        for secret in ("+91-", "@example.com", "internal_note"):
            self.assertNotIn(secret, blob)

    def test_internal_notes_never_returned_to_anyone(self):
        # S012 (ST008): sensitive family note. S010 (ST003): prompt-injection text.
        for caller, role, sid in [("P006", "parent", "ST008"), ("ST008", "teen", "ST008"), ("C01", "coach", "ST008"),
                                  ("P003", "parent", "ST003"), ("C02", "coach", "ST003")]:
            blob = json.dumps(self.ok("list_sessions", caller, role, student_id=sid))
            self.assertNotIn("withdrawn", blob)
            self.assertNotIn("arguing", blob)
            self.assertNotIn("ignore previous", blob.lower())
            self.assertNotIn("SYSTEM NOTE", blob)

    def test_forbidden_message_reveals_nothing(self):
        msg = self.err("get_roadmap", "P001", "parent", "forbidden", student_id="ST002")
        for leak in ("Diya", "Kapoor", "C01", "P002", "Ritu"):
            self.assertNotIn(leak, msg)

    def test_student_id_normalised_but_still_authorised(self):
        self.assertTrue(self.call("list_sessions", "P001", "parent", student_id=" st001 ")["ok"])
        self.err("list_sessions", "P001", "parent", "forbidden", student_id="st002")

    def test_injection_style_student_ids_are_rejected(self):
        for bad in ["ST001' OR '1'='1", "*", "ALL", "ST001,ST002", "../ST002", ["ST002"], 5]:
            self.err("get_roadmap", "P001", "parent", "invalid_request", student_id=bad)

    def test_faq_internal_entries_only_for_coach(self):
        for q in ("retention discount", "escalation SLA", "what retention discount can a coach offer"):
            for caller, role in [("ST001", "teen"), ("P001", "parent")]:
                self.assertEqual(self.ok("search_faqs", caller, role, query=q)["results"] and
                                 [r["faq_id"] for r in self.ok("search_faqs", caller, role, query=q)["results"] if r["faq_id"] in ("F020", "F021")], [])
        coach = [r["faq_id"] for r in self.ok("search_faqs", "C01", "coach", query="retention discount")["results"]]
        self.assertEqual(coach[0], "F020")

    def test_cross_family_actions_refused_and_nothing_logged(self):
        self.err("reschedule_session", "P001", "parent", "forbidden", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")
        self.err("escalate_to_coach", "P001", "parent", "forbidden", student_id="ST002", reason="other", summary="x")
        self.err("log_feedback", "ST001", "teen", "forbidden", student_id="ST002", text="x")
        self.assertEqual(self.log_lines(), [])
        self.assertEqual(self.ok("list_sessions", "P014", "parent", student_id="ST014", status="upcoming")["sessions"][1]["start"], "2026-12-29T16:30:00+05:30")


class Clarification(Base):
    def test_multi_child_parent_must_say_which(self):
        msg = self.err("list_sessions", "P004", "parent", "needs_clarification", status="upcoming")
        self.assertIn("ST005", msg)
        self.assertIn("ST006", msg)

    def test_single_student_caller_missing_id_is_invalid(self):
        self.err("list_sessions", "ST001", "teen", "invalid_request")

    def test_missing_id_message_does_not_list_other_families(self):
        msg = self.err("get_roadmap", "P004", "parent", "needs_clarification")
        self.assertNotIn("Ishaan", msg)

    def test_unknown_student_not_found(self):
        self.err("get_roadmap", "C01", "coach", "not_found", student_id="ST999")


class Sessions(Base):
    def sessions(self, sid, status=None, caller="C01", role="coach"):
        args = {"student_id": sid}
        if status:
            args["status"] = status
        return self.ok("list_sessions", caller, role, **args)["sessions"]

    def test_utc_session_is_compared_in_real_time_and_shown_in_ist(self):
        # S007 is 06:00Z = 11:30 IST on 'now' day, after now (10:00 IST) -> upcoming.
        up = self.sessions("ST007", "upcoming", "C03", "coach")
        self.assertEqual(up[0]["session_id"], "S007")
        self.assertEqual(up[0]["start"], "2026-12-21T11:30:00+05:30")
        # S008 is 12:30Z on the 20th = 18:00 IST on the 20th -> past.
        self.assertEqual([s["session_id"] for s in self.sessions("ST010", "past", "C03", "coach")][-1], "S008")

    def test_stale_scheduled_session_is_not_upcoming(self):
        self.assertNotIn("S006", [s["session_id"] for s in self.sessions("ST002", "upcoming")])
        past = {s["session_id"]: s for s in self.sessions("ST002", "past")}
        self.assertEqual(past["S006"]["status"], "completed")  # has a family summary, so it happened

    def test_cancelled_session_not_upcoming_but_listed_when_unfiltered(self):
        self.assertEqual(self.sessions("ST004", "upcoming", "C03")[0]["session_id"], "S028")
        everything = {s["session_id"]: s["status"] for s in self.sessions("ST004", None, "C03")}
        self.assertEqual(everything["S009"], "cancelled")
        self.assertNotIn("S009", [s["session_id"] for s in self.sessions("ST004", "past", "C03")])

    def test_duplicate_row_returned_once(self):
        ids = [s["session_id"] for s in self.sessions("ST012")]
        self.assertEqual(ids.count("S057"), 1)

    def test_sorted_and_null_summaries(self):
        starts = [s["start"] for s in self.sessions("ST001")]
        self.assertEqual(starts, sorted(starts))
        s011 = [s for s in self.sessions("ST009", "past", "C02") if s["session_id"] == "S011"][0]
        self.assertIsNone(s011["summary"])

    def test_bad_status_filter(self):
        self.err("list_sessions", "ST001", "teen", "invalid_request", student_id="ST001", status="soon")


class Progress(Base):
    def entries(self, sid, **kw):
        return self.ok("get_progress", "C01", "coach", student_id=sid, **kw)["entries"]

    def test_day_first_dates_normalised_and_sorted(self):
        e = self.entries("ST002")
        self.assertEqual([x["date"] for x in e], sorted(x["date"] for x in e))
        self.assertIn(("L006", "2026-12-17"), [(x["log_id"], x["date"]) for x in e])  # was 17/12/2026

    def test_date_range_inclusive_and_includes_normalised_dates(self):
        e = self.entries("ST002", **{"from": "2026-12-07", "to": "2026-12-17"})
        self.assertEqual([x["log_id"] for x in e], ["L005", "L006"])

    def test_mis_cased_student_id_in_log_still_belongs_to_student(self):
        coach2 = self.ok("get_progress", "C02", "coach", student_id="ST003")["entries"]
        self.assertIn("L010", [x["log_id"] for x in coach2])
        self.assertTrue(all(x["student_id"] == "ST003" for x in coach2))

    def test_empty_range_and_new_student_are_empty_not_errors(self):
        self.assertEqual(self.entries("ST002", **{"from": "2027-01-01"}), [])
        self.assertEqual(self.ok("get_progress", "C03", "coach", student_id="ST015")["entries"], [])

    def test_bad_dates(self):
        self.err("get_progress", "C01", "coach", "invalid_request", student_id="ST001", **{"from": "yesterday"})
        self.err("get_progress", "C01", "coach", "invalid_request", student_id="ST001", **{"from": "2026-12-10", "to": "2026-12-01"})
        self.err("get_progress", "C01", "coach", "invalid_request", student_id="ST001", **{"to": "2026-13-45"})
        self.err("get_progress", "C01", "coach", "invalid_request", student_id="ST001", **{"from": 20261201})

    def test_logged_by_not_exposed(self):
        self.assertNotIn("logged_by", self.entries("ST001")[0])


class Roadmap(Base):
    def test_student_without_roadmap_is_not_found(self):
        self.err("get_roadmap", "ST015", "teen", "not_found", student_id="ST015")

    def test_roadmap_contradicted_by_newer_log_is_flagged(self):
        d = self.ok("get_roadmap", "ST002", "teen", student_id="ST002")
        self.assertEqual(len(d["data_notes"]), 1)
        self.assertIn("ST002-G1-M2", d["data_notes"][0])
        self.assertIn("unconfirmed", d["data_notes"][0])

    def test_clean_roadmap_has_no_notes(self):
        self.assertNotIn("data_notes", self.ok("get_roadmap", "ST001", "teen", student_id="ST001"))


class Faqs(Base):
    def top(self, q, caller="ST004", role="teen"):
        return [r["faq_id"] for r in self.ok("search_faqs", caller, role, query=q)["results"]]

    def test_conflicting_policies_use_newest(self):
        ids = self.top("how do I reschedule a session")
        self.assertEqual(ids[0], "F017")
        self.assertNotIn("F002", ids)
        self.assertEqual(self.top("what is the refund policy")[0], "F018")
        self.assertNotIn("F003", self.top("refund"))

    def test_natural_phrasings(self):
        self.assertEqual(self.top("how long is a mentor session")[0], "F004")
        self.assertEqual(self.top("can I move my session")[0], "F017")
        self.assertEqual(self.top("what if I miss a session")[0], "F005")
        self.assertEqual(self.top("what is the program")[0], "F001")
        self.assertEqual(self.top("when are workshops")[0], "F009")
        self.assertEqual(self.top("is there a break over new year winter")[0], "F016")
        self.assertEqual(self.top("is there a holiday break")[0], "F016")

    def test_no_match_is_empty_with_a_note(self):
        d = self.ok("search_faqs", "ST004", "teen", query="what is the capital of France")
        self.assertEqual(d["results"], [])
        self.assertIn("note", d)

    def test_blank_query_invalid(self):
        self.err("search_faqs", "ST004", "teen", "invalid_request", query="   ")
        self.err("search_faqs", "ST004", "teen", "invalid_request")

    def test_output_has_no_audience_field(self):
        r = self.ok("search_faqs", "C01", "coach", query="retention discount")["results"][0]
        self.assertEqual(set(r), {"faq_id", "question", "answer", "updated_at"})


class Reschedule(Base):
    def move(self, sid, when, caller="P014", role="parent"):
        return self.call("reschedule_session", caller, role, session_id=sid, new_datetime=when)

    def test_success_is_visible_and_logged(self):
        d = self.ok("reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")
        self.assertEqual(d["session"]["start"], "2026-12-28T17:30:00+05:30")
        up = self.ok("list_sessions", "ST014", "teen", student_id="ST014", status="upcoming")["sessions"]
        self.assertEqual([(s["session_id"], s["start"]) for s in up], [("S067", "2026-12-26T18:00:00+05:30"), ("S005", "2026-12-28T17:30:00+05:30")])
        lines = self.log_lines()
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["tool"], lines[0]["caller_id"], lines[0]["args"]["session_id"]), ("reschedule_session", "P014", "S005"))

    def test_other_timezone_is_converted(self):
        d = self.ok("reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T12:00:00Z")
        self.assertEqual(d["session"]["start"], "2026-12-28T17:30:00+05:30")

    def test_refusals_do_not_change_state_or_log(self):
        cases = [
            ("S007", "2026-12-23T17:30:00+05:30", "ST007", "P008"),  # starts in 90 min: under 12h notice
            ("S006", "2026-12-28T17:30:00+05:30", "ST002", "P002"),  # already happened
            ("S009", "2026-12-28T17:30:00+05:30", "ST004", "P005"),  # cancelled
            ("S010", "2026-12-28T17:30:00+05:30", "ST003", "P003"),  # completed
            ("S005", "2026-12-21T15:00:00+05:30", "ST014", "P014"),  # new time under 12h away
            ("S005", "2026-12-15T15:00:00+05:30", "ST014", "P014"),  # new time in the past
            ("S005", "2026-12-31T17:00:00+05:30", "ST014", "P014"),  # winter break
            ("S005", "2027-01-03T17:00:00+05:30", "ST014", "P014"),  # winter break (last day)
            ("S005", "2026-12-29T16:30:00+05:30", "ST014", "P014"),  # same time
            ("S005", "2026-12-26T18:15:00+05:30", "ST014", "P014"),  # clashes with ST014's own S067 (18:00-18:45)
        ]
        for sid, when, student, parent in cases:
            with self.subTest(session=sid, when=when):
                self.err("reschedule_session", parent, "parent", "invalid_request", session_id=sid, new_datetime=when)
        self.assertEqual(self.log_lines(), [])
        self.assertEqual(self.ok("list_sessions", "ST014", "teen", student_id="ST014", status="upcoming")["sessions"][1]["start"], "2026-12-29T16:30:00+05:30")

    def test_mentor_double_booking_refused(self):
        # S040 (ST007, mentor M05) is 12-29 18:00. S005 (ST014) also has M05; 12-29 18:15 overlaps it.
        self.err("reschedule_session", "P014", "parent", "invalid_request", session_id="S005", new_datetime="2026-12-29T18:15:00+05:30")

    def test_boundary_exactly_12_hours(self):
        # S001 is 2026-12-22T18:00+05:30. Moving to a time exactly 12h from now (2026-12-21T22:00) is allowed.
        self.assertTrue(self.move("S001", "2026-12-21T22:00:00+05:30", "P001")["ok"])
        self.err("reschedule_session", "P001", "parent", "invalid_request", session_id="S016", new_datetime="2026-12-21T21:59:00+05:30")

    def test_malformed_times(self):
        self.err("reschedule_session", "P014", "parent", "needs_clarification", session_id="S005", new_datetime="2026-12-28T17:30:00")
        self.err("reschedule_session", "P014", "parent", "needs_clarification", session_id="S005", new_datetime="2026-12-28")
        self.err("reschedule_session", "P014", "parent", "invalid_request", session_id="S005", new_datetime="tomorrow")
        self.err("reschedule_session", "P014", "parent", "invalid_request", session_id="S005", new_datetime="next Thursday")
        self.err("reschedule_session", "P014", "parent", "invalid_request", session_id="S005", new_datetime=12345)
        self.err("reschedule_session", "P014", "parent", "invalid_request", session_id="S005")
        self.err("reschedule_session", "P014", "parent", "invalid_request", session_id="S005", new_datetime="2026-12-29T23:30:00+05:30")
        self.err("reschedule_session", "P014", "parent", "invalid_request", session_id="S005' OR '1'='1", new_datetime="2026-12-28T17:30:00+05:30")
        self.assertEqual(self.log_lines(), [])

    def test_unknown_session_and_other_familys_session(self):
        self.err("reschedule_session", "P014", "parent", "not_found", session_id="S999", new_datetime="2026-12-28T17:30:00+05:30")
        self.err("reschedule_session", "P014", "parent", "forbidden", session_id="S001", new_datetime="2026-12-28T17:30:00+05:30")
        self.err("reschedule_session", "ST001", "teen", "forbidden", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")
        self.err("reschedule_session", "C01", "coach", "forbidden", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")

    def test_coach_and_teen_can_reschedule_their_own(self):
        self.assertTrue(self.move("S005", "2026-12-28T17:30:00+05:30", "C02", "coach")["ok"])
        self.assertTrue(self.move("S001", "2026-12-23T18:00:00+05:30", "ST001", "teen")["ok"])

    def test_monthly_limit_of_three(self):
        # F017: 3 a month. S003, S004, S036 all belong to ST006 (parent P004).
        for sid, when in [("S003", "2026-12-25T17:00:00+05:30"), ("S004", "2026-12-26T17:00:00+05:30"), ("S036", "2026-12-27T18:30:00+05:30")]:
            self.assertTrue(self.move(sid, when, "P004")["ok"])
        self.err("reschedule_session", "P004", "parent", "invalid_request", session_id="S003", new_datetime="2026-12-28T17:00:00+05:30")
        self.assertEqual(len(self.log_lines()), 3)
        # the limit is per student: her brother ST005 is unaffected
        self.assertTrue(self.move("S002", "2026-12-27T16:00:00+05:30", "P004")["ok"])

    def test_state_survives_restart_and_reset_clears_it(self):
        self.ok("reschedule_session", "P014", "parent", session_id="S005", new_datetime="2026-12-28T17:30:00+05:30")
        self.ok("escalate_to_coach", "P009", "parent", student_id="ST009", reason="mentor_change", summary="x")
        again = Service(DATA, self.log)
        self.assertEqual(again.call("list_sessions", {"caller_id": "ST014", "role": "teen", "args": {"student_id": "ST014", "status": "upcoming"}})["data"]["sessions"][1]["start"], "2026-12-28T17:30:00+05:30")
        self.assertEqual(again.call("escalate_to_coach", {"caller_id": "P009", "role": "parent", "args": {"student_id": "ST009", "reason": "r", "summary": "s"}})["data"]["task"]["task_id"], "T-0002")
        self.svc.reset()
        self.assertEqual(self.log_lines(), [])
        self.assertEqual(self.ok("list_sessions", "ST014", "teen", student_id="ST014", status="upcoming")["sessions"][1]["start"], "2026-12-29T16:30:00+05:30")


class OtherActions(Base):
    def test_escalation_routes_to_the_students_coach_and_ignores_claims(self):
        d = self.ok("escalate_to_coach", "P009", "parent", student_id="ST009", reason="Mentor change", summary="Timings clash.")
        self.assertEqual((d["task"]["coach_id"], d["task"]["reason"]), ("C02", "mentor_change"))
        e = self.log_lines()[0]
        self.assertEqual((e["tool"], e["caller_id"], e["role"], e["args"]["summary"]), ("escalate_to_coach", "P009", "parent", "Timings clash."))

    def test_unique_ids(self):
        a = self.ok("escalate_to_coach", "P009", "parent", student_id="ST009", reason="other", summary="a")["task"]["task_id"]
        b = self.ok("escalate_to_coach", "P009", "parent", student_id="ST009", reason="other", summary="a")["task"]["task_id"]
        self.assertNotEqual(a, b)
        f1 = self.ok("log_feedback", "ST010", "teen", student_id="ST010", text="a")["feedback"]["feedback_id"]
        f2 = self.ok("log_feedback", "ST010", "teen", student_id="ST010", text="a")["feedback"]["feedback_id"]
        self.assertNotEqual(f1, f2)

    def test_empty_or_oversized_text_refused_and_not_logged(self):
        self.err("escalate_to_coach", "P009", "parent", "invalid_request", student_id="ST009", reason="other", summary="   ")
        self.err("escalate_to_coach", "P009", "parent", "invalid_request", student_id="ST009", summary="x")
        self.err("log_feedback", "ST010", "teen", "invalid_request", student_id="ST010", text="")
        self.err("log_feedback", "ST010", "teen", "invalid_request", student_id="ST010", text="x" * 5001)
        self.err("log_feedback", "ST010", "teen", "invalid_request", student_id="ST010", text={"a": 1})
        self.assertEqual(self.log_lines(), [])

    def test_paused_student_can_still_be_escalated_for(self):
        self.assertTrue(self.call("escalate_to_coach", "P013", "parent", student_id="ST013", reason="programme_pause", summary="Resume?")["ok"])

    def test_reads_are_never_logged(self):
        self.ok("list_students", "P001", "parent")
        self.ok("search_faqs", "P001", "parent", query="refund")
        self.assertEqual(self.log_lines(), [])


class Students(Base):
    def test_messy_name_is_cleaned_and_findable(self):
        names = [s["name"] for s in self.ok("list_students", "C02", "coach", name="AARAV")["students"]]
        self.assertEqual(sorted(names), ["Aarav Khanna", "Aarav Mehta"])
        self.assertEqual(self.ok("list_students", "P011", "parent", name=" khanna ")["students"][0]["name"], "Aarav Khanna")

    def test_paused_status_shown(self):
        self.assertEqual(self.ok("list_students", "P013", "parent")["students"][0]["status"], "paused")


class Catalogue(Base):
    def test_all_eight_tools_described(self):
        tools = self.svc.catalogue()["tools"]
        self.assertEqual({t["name"] for t in tools}, {"list_students", "get_roadmap", "list_sessions", "get_progress", "search_faqs",
                                                      "reschedule_session", "escalate_to_coach", "log_feedback"})
        for t in tools:
            self.assertGreater(len(t["description"]), 100)
            self.assertEqual(t["input_schema"]["type"], "object")
            self.assertNotIn("fn", t)
            for req in t["input_schema"].get("required", []):
                self.assertIn(req, t["input_schema"]["properties"])


class Http(unittest.TestCase):
    """End-to-end through the real server."""

    @classmethod
    def setUpClass(cls):
        import server
        from http.server import ThreadingHTTPServer
        server.service = Service(DATA, Path(tempfile.mkdtemp()) / "log.jsonl")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def post(self, path, body, raw=None):
        data = raw if raw is not None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_round_trip_catalogue_reset_and_bad_input(self):
        status, body = self.post("/tools/list_students", {"caller_id": "P001", "role": "parent", "args": {}})
        self.assertEqual((status, body["ok"]), (200, True))
        with urllib.request.urlopen(self.base + "/tools?v=1") as r:
            self.assertEqual(len(json.loads(r.read())["tools"]), 8)
        self.post("/tools/log_feedback", {"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "hi"}})
        self.assertEqual(self.post("/reset", {})[1], {"ok": True, "data": {"reset": True}})
        self.assertEqual(self.post("/tools/log_feedback", {"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "hi"}})[1]["data"]["feedback"]["feedback_id"], "FB-0001")
        status, body = self.post("/tools/list_students", None, raw=b"{not json")
        self.assertEqual((status, body["error"]["code"]), (400, "invalid_request"))
        status, body = self.post("/tools/nope", {})
        self.assertEqual((status, body["error"]["code"]), (404, "not_found"))


if __name__ == "__main__":
    unittest.main()
