# Alcovia tool layer

HTTP service exposing the eight assistant tools. Python 3.10+, **standard library only** (no install step).

```
python3 server.py                          # http://127.0.0.1:8000  (PORT / HOST env vars override)
python3 -m unittest discover -s tests -v   # 58 tests
```
`GET /tools` lists tools, `POST /reset` restores data and clears `actions_log.jsonl`. "Now" is `meta.json` (2026-12-21 10:00 IST), never the system clock.

## Layout
`access.py` all privacy decisions (the only place identity is checked) · `tools.py` the eight tools and scheduling rules · `store.py` data loading, cleaning, action log · `faq.py` search · `registry.py` the model-facing descriptions · `server.py` HTTP only.

## What I found in the data, and what I did
| Finding | Decision |
|---|---|
| `internal_note` on sessions holds sensitive family info (S012: parents arguing about fees) and a prompt injection (S010) | Never returned to anyone, coaches included. The response shape has no field for it, and notes are data, not instructions. |
| S057 is in the file twice | De-duplicated. |
| Session times mix `+05:30` and `Z` (S007, S008) | Compared as real instants, output in IST. S007 (06:00Z = 11:30 IST) is *upcoming*, S008 is past. |
| S006 is "scheduled" but dated 15 Dec (its note says it happened) | Not upcoming. Shown as `completed` when it has a family summary, else `unconfirmed`. Cannot be rescheduled. |
| S009 is cancelled but future-dated | Not "upcoming" (upcoming = scheduled and in the future). Visible only when `status` is omitted. |
| Two FAQs each for rescheduling (F002/F017) and refunds (F003/F018), contradicting each other | Newest `updated_at` wins; the old one is never searchable. So: **12h notice, 3 reschedules/month**. |
| 2 FAQs are `audience: internal` | Coaches only, filtered *before* ranking so no query can surface them. |
| Progress dates in `DD/MM/YYYY` (read as day-first, since `17/12/2026` can only be that), unsorted; one id is `st003` | Normalised to ISO, sorted, ids upper-cased. `from`/`to` inclusive and also accept day-first. |
| ST002 roadmap says "Build the first prototype" is done; a newer log (L057, 18 Dec) says it is still pending | `get_roadmap` returns the roadmap plus a `data_notes` warning rather than picking a side. |
| ST015 (joined 14 Dec) has no roadmap | `not_found`, not an empty roadmap. No logs gives an empty list. |
| ST011 name is `" aarav khanna"`; two students match "aarav" | Name cleaned to "Aarav Khanna"; filter is case/space-insensitive and returns both for a coach who has both. |
| S068 (ST015) is on 3 Jan, inside the winter break F016 | Reported here only; the break rule is enforced for *new* times. |
| P004 has two children with different coaches; ST008 has two parents | Parents see exactly their linked children; missing `student_id` with several choices gives `needs_clarification`. |

## Decisions and assumptions
- **Access** needs both directions of a link to agree (e.g. `students.json` and `parents.json`) and the role to match the id. Teens see only themselves (not siblings). Unknown id is `not_found`; a real student the caller may not see is `forbidden`, with a message that names nothing.
- **Reschedule** is refused (`invalid_request`, message says why) if: session not scheduled/already past; under 12h to start; new time under 12h away; same time; 30 Dec to 3 Jan; clash with the student's or the mentor's other session; or 3 reschedules already used this month. I count each move, not distinct sessions, since no student has 4 sessions to move. Naive times or date-only input gives `needs_clarification`. Teens, parents and coaches may all reschedule their own students' sessions (assumption).
- **Escalate / feedback** go to the coach in `students.json`; `reason` is a free snake_case label (not a closed enum). Paused students (ST013) can still be escalated for. Exact duplicates are not de-duplicated.
- **Log** lines are appended only on success and replayed on start, so a restart keeps actions. Refusals never write.
- HTTP: tool-level errors are `200` with `ok:false`; unknown tool `404`; invalid JSON `400`.
- Not done: no real auth (identity is trusted as the brief says), no rate limiting, FAQ matching is keyword-based so odd phrasings may return nothing (the tool then says so).
