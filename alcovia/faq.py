"""FAQ matching. Deterministic keyword scoring; no model, no guessing.

Two data problems are handled here:
  * Some questions appear twice with different answers (reschedule policy F002/F017, refund
    F003/F018). Only the entry with the newest updated_at is searchable.
  * `audience: internal` entries are for coaches only. They are removed BEFORE scoring, so
    they can never leak through a clever query.
"""
import math
import re

STOP = set("""a an the is are was were be do does did i we you my our your me can could should would will
how what when where which who why to of for on in at by with and or if it its this that there any about
please tell show give get have has""".split())
SYNONYMS = {
    "move": "reschedule",
    "postpone": "reschedule",
    "rebook": "reschedule",
    "pay": "payment",
    "paid": "payment",
    "cost": "fee",
    "price": "fee",
    "teacher": "mentor",
    "program": "programme",
    "programs": "programme",
    "holiday": "break",
    "holidays": "break",
    "vacation": "break",
    "christmas": "winter",
    "money": "refund",
    "college": "university",
}


def stem(word):
    word = SYNONYMS.get(word, word)
    for suffix in ("ing", "ed", "es", "s"):
        if suffix == "s" and word.endswith("ss"):
            continue  # keep double-s words intact (miss, progress, class)
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    return word[:-1] if word.endswith("e") else word


def tokens(text):
    return {stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP}


def current_entries(faqs):
    """Newest entry wins when the same question is answered more than once."""
    latest = {}
    for f in faqs:
        key = " ".join(f["question"].lower().split())
        if key not in latest or f["updated_at"] > latest[key]["updated_at"]:
            latest[key] = f
    return list(latest.values())


def search(faqs, query, role, limit=3):
    visible = [f for f in current_entries(faqs) if f.get("audience") == "all" or (role == "coach" and f.get("audience") == "internal")]
    q = tokens(query)
    if not q or not visible:
        return []
    docs = [(f, tokens(f["question"]), tokens(f["answer"]) | tokens(f.get("category", ""))) for f in visible]
    n = len(docs)
    scored = []
    for f, qt, at in docs:
        score = 0.0
        for t in q:
            df = sum(1 for _, a, b in docs if t in a or t in b)
            idf = math.log(1 + n / df) if df else 0
            score += idf * (3 if t in qt else 1 if t in at else 0)
        if score > 0:
            coverage = len([t for t in q if t in qt | at]) / len(q)
            scored.append((score * (0.5 + coverage), f))
    scored.sort(key=lambda x: (-x[0], x[1]["faq_id"]))
    if not scored:
        return []
    top = scored[0][0]
    return [f for s, f in scored if s >= 0.4 * top][:limit]
