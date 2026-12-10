"""Deterministic English -> AST parser for the desk's rule texts.

The desk's wording is free but its conventions are not (Rule Language 1.7):
every operator, outcome, grouping and list has a fixed phrase set, numbers are
always in digits, string literals are always double-quoted, and the keyword
table is closed. That makes the texts parseable without a model.

Strategy: strip the outcome off the end (or front), then recursively split the
condition on grouping markers, and resolve each leaf clause to
(keyword, operator, value) by scoring it against the keyword table.
"""
import re

from .keywords import FEATURES, MISSING
from .retrieve import candidates, numbers_in

# --- outcome -----------------------------------------------------------------
REASON_WORDS = [
    ("account takeover", "ACCOUNT_TAKEOVER"),
    ("mule activity", "MULE_ACTIVITY"),
    ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    ("card testing", "CARD_TESTING"),
    ("dormant reactivation", "DORMANT_REACTIVATION"),
    ("no fraud reason", "NONE"),
]

DECISION_WORDS = [
    ("decline it", "DECLINE"), ("declining it", "DECLINE"), ("decline", "DECLINE"),
    ("hold it", "HOLD"), ("holding it", "HOLD"), ("hold", "HOLD"),
    ("approve it", "APPROVE"), ("approving it", "APPROVE"), ("approve", "APPROVE"),
]

# Phrases that introduce the outcome clause, longest first.
OUTCOME_LEAD = re.compile(
    r"(?:,\s*)?(?:then\s+|once that matches,?\s*|when that happens,?\s*)?"
    r"(?P<verb>decline|hold|approve)\b", re.I)

FREEZE_RE = re.compile(r"freeze the account", re.I)
COND_LEAD = re.compile(r"\b(?:when|if|where|whenever)\b", re.I)
FILLER_RE = re.compile(
    r"once that matches,?\s*|when that happens,?\s*|and once that matches,?\s*", re.I)
STOP_RE = re.compile(r"don'?t check any further rules|do not check any further rules", re.I)
CONTINUE_RE = re.compile(r"keep checking the rest", re.I)


def _find_reason(text):
    low = text.lower()
    best = None
    for phrase, code in REASON_WORDS:
        i = low.find(phrase)
        if i != -1 and (best is None or i < best[0]):
            best = (i, code)
    return best[1] if best else "NONE"


def split_outcome(text):
    """Return (condition_text, then, stop) or None if no outcome was said."""
    stop = bool(STOP_RE.search(text))
    if not stop and not CONTINUE_RE.search(text):
        stop = None                      # the desk always says one of the two

    body = STOP_RE.sub("", text)
    body = CONTINUE_RE.sub("", body)
    body = FILLER_RE.sub("", body)

    # Find the decision verb that starts the outcome clause.
    spans = [(m.start(), m.group("verb").upper()) for m in OUTCOME_LEAD.finditer(body)]
    if not spans:
        return None

    low = body.lower()
    # Prefer a verb that is followed by a reason phrase or "the account".
    pick = None
    for start, verb in spans:
        tail = low[start:start + 160]
        if any(p in tail for p in (p for p, _ in REASON_WORDS)) or "freeze" in tail:
            pick = (start, verb)
            break
    if pick is None:
        pick = spans[-1]

    start, verb = pick
    # The outcome clause runs to the end of its sentence...
    end = len(body)
    for mark in (". ", "; "):
        i = body.find(mark, start)
        if i != -1:
            end = min(end, i + 1)
    # ...but when the desk puts the outcome first ("Decline it as X and freeze
    # the account when three things come together: ..."), it ends where the
    # condition begins, not at the full stop.
    lead = COND_LEAD.search(body, start)
    if lead and lead.start() < end:
        end = lead.start()
    outcome_text = body[start:end]
    condition = (body[:start] + " " + body[end:])

    decision = {"DECLINE": "DECLINE", "HOLD": "HOLD", "APPROVE": "APPROVE"}[verb]
    freeze = bool(FREEZE_RE.search(outcome_text)) and decision == "DECLINE"
    then = {"decision": decision,
            "reason": _find_reason(outcome_text),
            "freeze": freeze}
    return condition, then, (False if stop is None else stop)


# --- condition cleanup -------------------------------------------------------
LEAD_RE = re.compile(
    r"^\s*(?:and\s+|,|\.|;)*\s*(?:if|when|where|whenever)\b\s*", re.I)
TRAIL_RE = re.compile(r"[\s,.;]+$")
# The desk states an empty list or group "as one, with what it gives": the
# trailing "which is never/always true" explains the group, it is not a
# condition of its own.
EXPLAIN_RE = re.compile(
    r",?\s*which (?:is|are) (?:never|always) true\b", re.I)


def _clean(text):
    t = text.strip()
    t = EXPLAIN_RE.sub("", t)
    t = LEAD_RE.sub("", t)
    t = re.sub(r"^\s*(?:and|or|then|that)\b\s*", "", t, flags=re.I)
    t = TRAIL_RE.sub("", t)
    return t.strip()


# --- grouping ----------------------------------------------------------------
LIST_INTRO = re.compile(
    r"\b(?:all of these|all of the following|every one of these)\s*:", re.I)
ANY_INTRO = re.compile(
    r"(?<!contains )\b(?:any one of these|any of these|at least one of these|"
    r"any of the following)\s*:", re.I)
COUNT_INTRO = re.compile(
    r"\b(?:two|three|four|five)\s+things\s+(?:come together|are true|"
    r"happen together|align)?\s*:", re.I)
NOT_GROUP_RE = re.compile(r"\bit is not the case that\b\s*", re.I)
# "An empty list or group is said as one, with what it gives."
EMPTY_ALL = re.compile(r"all of an empty list of conditions", re.I)
EMPTY_ANY = re.compile(r"any (?:one )?of an empty list of conditions", re.I)
BOTH_RE = re.compile(r"\bboth\b", re.I)
AND_AFTER = re.compile(r",?\s+and\s+", re.I)

# Protect quoted strings and parenthesised keyword hints from splitting.
QUOTE_RE = re.compile(r'"[^"]*"')
PAREN_RE = re.compile(r"\([^()]*\)")
# The contains_any convention is "contains any of these, ignoring case: ..." -
# its comma is part of the fixed phrase, not a join between conditions.
CONTAINS_RE = re.compile(
    r"contains any of (?:these|the following)[^:]{0,40}:", re.I)

# "and" / "or" that really join two conditions. The negative lookahead keeps
# the boundary phrases "50000 Taka or more" and "1 or more" intact - splitting
# those would destroy the operator.
# Words that follow "or" inside a boundary phrase ("50000 Taka or more") or a
# fixed noun phrase ("city or district"), never at a join between conditions.
_NOT_A_JOIN = r"(?!more\b|less\b|fewer\b|over\b|under\b|district\b|null\b)"

AND_SPLIT = re.compile(
    r",?\s+and\s+(?:on top of (?:both of )?those\s+)?|,\s+(?!or\b|and\b|\x00)", re.I)
OR_SPLIT = re.compile(r",?\s+or\s+" + _NOT_A_JOIN, re.I)
ALL_ITEMS = re.compile(r",?\s+and\s+|,\s+(?!or\b|and\b|\x00)", re.I)
ANY_ITEMS = re.compile(r",?\s+or\s+" + _NOT_A_JOIN + r"|,\s+(?!or\b|and\b|\x00)", re.I)


def _mask(text):
    store = []

    def take(m):
        store.append(m.group(0))
        return "\x00%d\x00" % (len(store) - 1)

    masked = QUOTE_RE.sub(take, text)
    masked = PAREN_RE.sub(take, masked)
    masked = CONTAINS_RE.sub(take, masked)
    return masked, store


def _unmask(text, store):
    def give(m):
        return store[int(m.group(1))]
    return re.sub(r"\x00(\d+)\x00", give, text)


def _split(masked, pattern, skip=()):
    parts, last = [], 0
    for m in pattern.finditer(masked):
        if m.start() in skip:
            continue
        parts.append(masked[last:m.start()])
        last = m.end()
    parts.append(masked[last:])
    return [p for p in (p.strip() for p in parts) if p]


def _bound_ands(masked):
    """Offsets of each "and" that belongs to a "both ... and ..." group."""
    taken = set()
    for m in BOTH_RE.finditer(masked):
        nxt = AND_AFTER.search(masked, m.end())
        if nxt:
            taken.add(nxt.start())
    return taken


def _children(pieces, store, depth):
    kids = []
    for piece in pieces:
        child = parse_condition(_unmask(piece, store), depth + 1)
        if child is None:
            return None          # a group we cannot fully read is not usable
        kids.append(child)
    return kids


def parse_condition(text, depth=1):
    if depth > 5:
        return None
    text = _clean(text)
    if not text:
        return None

    masked, store = _mask(text)

    if EMPTY_ANY.search(masked):
        return {"any": []}
    if EMPTY_ALL.search(masked):
        return {"all": []}

    m = NOT_GROUP_RE.search(masked)
    if m:
        inner = _unmask(masked[m.end():], store)
        child = parse_condition(inner, depth + 1)
        return {"not": child} if child else None

    # An explicit spoken list: "all of these:", "any one of these:",
    # "three things come together:".
    for intro, key, items in ((ANY_INTRO, "any", ANY_ITEMS),
                              (LIST_INTRO, "all", ALL_ITEMS),
                              (COUNT_INTRO, "all", ALL_ITEMS)):
        m = intro.search(masked)
        if m:
            pieces = _split(masked[m.end():], items)
            if len(pieces) >= 2:
                kids = _children(pieces, store, depth)
                if kids:
                    return {key: kids} if len(kids) > 1 else kids[0]
            break

    # "and" binds looser than "or", so split it first: that makes
    # "A, and B, and either C or D" into all[A, B, any[C, D]].
    # "both ..." / "either ..." opens a group right here.
    opener = re.match(r"(both|either)\s+", masked, re.I)
    if opener:
        rest = masked[opener.end():]
        pattern = AND_SPLIT if opener.group(1).lower() == "both" else OR_SPLIT
        key = "all" if opener.group(1).lower() == "both" else "any"
        pieces = _split(rest, pattern, skip=_bound_ands(rest))
        if len(pieces) > 1:
            kids = _children(pieces, store, depth)
            if kids and len(kids) > 1:
                return {key: kids}
            if kids and len(kids) == 1:
                return kids[0]

    bound = _bound_ands(masked)
    for pattern, key in ((AND_SPLIT, "all"), (OR_SPLIT, "any")):
        pieces = _split(masked, pattern, skip=bound if pattern is AND_SPLIT else ())
        if len(pieces) > 1:
            kids = _children(pieces, store, depth)
            if kids and len(kids) > 1:
                return {key: kids}
            if kids and len(kids) == 1:
                return kids[0]

    return parse_leaf(_unmask(masked, store))


# =============================================================================
# leaves
# =============================================================================
from .keywords import BOOL_FACTS, ENUM_VALUES  # noqa: E402
from .retrieve import alien_tokens, rank_all  # noqa: E402

NUM = r"-?\d+"

# Idioms that name a boolean fact, or an enum the desk says in plain words.
# Checked before operator detection: "aged 60 or more" is an age band, not a gte.
IDIOMS = [
    (r"never paid (?:this payee )?before|has never paid|have never paid",
     "counterparty.is_new", "eq", True),
    (r"(?:has |been )?confirmed (?:as )?(?:a )?fraudster|confirmed this payee as a fraudster",
     "counterparty.confirmed_fraud", "eq", True),
    (r"is not (?:exactly )?the customer'?s? usual city|"
     r"is something other than the customer'?s? usual city|"
     r"not the customer'?s? usual city or district|"
     r"away from (?:their |the customer'?s? )?home",
     "txn.geo_is_home", "eq", False),
    (r"is exactly the customer'?s? usual city|"
     r"is the customer'?s? usual city or district",
     "txn.geo_is_home", "eq", True),
    (r"aged 60 or more|aged 60\+|\b60\+", "event.customer.age_band", "eq", "60+"),
    (r"aged 18 (?:to|-) ?25|\b18-25\b", "event.customer.age_band", "eq", "18-25"),
    (r"aged 26 (?:to|-) ?35|\b26-35\b", "event.customer.age_band", "eq", "26-35"),
    (r"aged 36 (?:to|-) ?45|\b36-45\b", "event.customer.age_band", "eq", "36-45"),
    (r"aged 46 (?:to|-) ?59|\b46-59\b", "event.customer.age_band", "eq", "46-59"),
    (r"\belderly\b", "event.customer.segment", "eq", "ELDERLY"),
    (r"\bstudent\b", "event.customer.segment", "eq", "STUDENT"),
    (r"\bsalaried\b", "event.customer.segment", "eq", "SALARIED"),
    (r"\bexpat family\b", "event.customer.segment", "eq", "EXPAT_FAMILY"),
    (r"at a point of sale|\bPOS\b", "event.entry_mode", "eq", "POS"),
]
IDIOMS = [(re.compile(p, re.I), f, o, v) for p, f, o, v in IDIOMS]

# Operator phrases, most specific first. "no more than" must beat "more than".
OPS = [
    ("is_missing", re.compile(r"is missing or null|is null or missing", re.I), None),
    ("contains_any", re.compile(
        r"contains any of (?:these|the following)[^:]*:?\s*(?P<v>.+)$", re.I), "list"),
    ("not_in", re.compile(
        r"is none of(?: these| the following)?\s*:?\s*(?P<v>.+)$", re.I), "list"),
    ("in", re.compile(
        r"is one of(?: these| the following)?\s*:?\s*(?P<v>.+)$", re.I), "list"),
    ("neq", re.compile(
        r"is (?:not equal to|something other than)\s+(?P<v>.+)$", re.I), "one"),
    ("lte", re.compile(r"(?:is )?(?:no more than|at most)\s+(?P<v>%s)" % NUM, re.I), "one"),
    ("gte", re.compile(r"(?:is )?(?:at least|no less than)\s+(?P<v>%s)" % NUM, re.I), "one"),
    ("gte", re.compile(r"(?P<v>%s)\s*(?:taka|minutes?|times|days?|%%)?\s*"
                       r"(?:ago )?or more" % NUM, re.I), "one"),
    ("lte", re.compile(r"(?P<v>%s)\s*(?:taka|minutes?|times|days?|%%)?\s*"
                       r"(?:ago )?or less" % NUM, re.I), "one"),
    ("gt", re.compile(r"(?:is )?more than\s+(?P<v>%s)" % NUM, re.I), "one"),
    ("lt", re.compile(r"(?:is )?(?:less than|under)\s+(?P<v>%s)" % NUM, re.I), "one"),
    ("eq", re.compile(r"(?:equals|is equal to)\s+(?P<v>.+)$", re.I), "one"),
    ("eq", re.compile(r"\bis\s+(?P<v>.+)$", re.I), "one"),
]

QUOTED = re.compile(r'"([^"]*)"')
THE_NUMBER = re.compile(r"the number\s+(-?\d+)", re.I)
THE_STRING = re.compile(r'the string\s+"([^"]*)"', re.I)
EMPTY_LIST = re.compile(r"empty list", re.I)
BARE_NUM = re.compile(NUM)


def parse_value(text):
    """One literal, with its JSON type. Returns (value, found)."""
    m = THE_STRING.search(text)
    if m:
        return m.group(1), True
    m = THE_NUMBER.search(text)
    if m:
        return int(m.group(1)), True
    m = QUOTED.search(text)
    if m:
        return m.group(1), True
    if re.search(r"\btrue\b", text, re.I):
        return True, True
    if re.search(r"\bfalse\b", text, re.I):
        return False, True
    if re.search(r"\bnull\b", text, re.I):
        return None, True
    m = BARE_NUM.search(text)
    if m:
        return int(m.group(0)), True
    return None, False


def parse_list(text):
    """Every element, in order. An empty list is said as one."""
    quoted = QUOTED.findall(text)
    if quoted:
        return quoted
    if EMPTY_LIST.search(text):
        return []
    nums = BARE_NUM.findall(text)
    if nums:
        return [int(n) for n in nums]
    return []


SLUG_RE = re.compile(r"[a-z0-9]+")


def undefined_slug(text):
    """A rule may name something the table does not define, on purpose.

    The spec says such a name "counts as missing" and must never be computed,
    so emit a name no keyword matches. Every normal operator then reads it as
    a false leaf, and is_missing reads it as true - exactly the required
    semantics - while the rest of the condition still evaluates.
    """
    words = [w for w in SLUG_RE.findall(text.lower()) if w not in ("the", "a", "an", "is")]
    return "undefined." + ("_".join(words[:5]) or "unknown")


# A clause that both carries a word from outside the table's vocabulary and
# matches nothing strongly is describing something the table does not define
# ("a risk score", "the usual threshold"). Either signal alone is unreliable:
# real desk prose uses ordinary words the table lacks ("latest", "times"), and
# junk can still score ~3.8 on an incidental token. Requiring both, and
# leaning towards accepting, keeps a real clause from being discarded - which
# would be far more costly than missing an undefined one.
MIN_SCORE_WITH_ALIEN = 6.0


def resolve_fact(text, want_bool=False):
    ranked = rank_all(text, 6)
    if not ranked:
        return None
    best_score, best = ranked[0]
    if best_score <= 0:
        return None
    if best_score < MIN_SCORE_WITH_ALIEN and alien_tokens(text):
        return None              # names something the table does not define
    if want_bool:
        for s, name in ranked:
            if name in BOOL_FACTS:
                return name
    return best


def _enum_value(fact, text):
    """An enum the desk said in plain words, e.g. 'sent by RTGS'."""
    for value in ENUM_VALUES.get(fact, ()):
        if re.search(r"\b%s\b" % re.escape(value), text, re.I):
            return value, True
    return None, False


def _scan_enum(text):
    """Find a published enum value stated literally, which pins its fact.

    Case-sensitive on purpose: "transfer" in prose must not be read as the
    event type TRANSFER. event.type is excluded entirely - the desk never
    uses a code name for an event type.
    """
    for fact, values in ENUM_VALUES.items():
        if fact == "event.type":
            continue
        for value in values:
            if not value.isupper():
                continue
            if re.search(r"\b%s\b" % re.escape(value), text):
                return fact, value
    return None, None


def parse_leaf(text):
    text = _clean(text)
    if not text:
        return None

    for rx, fact, op, value in IDIOMS:
        if rx.search(text):
            leaf = {"fact": fact, "op": op}
            if op != "is_missing":
                leaf["value"] = value
            return leaf

    best = None
    for rank, (op, rx, kind) in enumerate(OPS):
        m = rx.search(text)
        if m is None:
            continue
        if best is None:
            best = (m, op, kind, rank)
            continue
        bm, _, _, brank = best
        if m.start() >= bm.end():
            best = (m, op, kind, rank)      # strictly later: it governs
        elif bm.start() >= m.end():
            pass                            # the kept one is later
        elif rank < brank:
            # Overlapping phrases ("no more than 100" contains "more than
            # 100"), so the more specific pattern wins, not the later one.
            best = (m, op, kind, rank)

    if best is not None:
        m, op, kind, _ = best

        if op == "is_missing":
            residue = (text[:m.start()] + " " + text[m.end():]).strip() or text
            fact = resolve_fact(residue) or undefined_slug(residue)
            return {"fact": fact, "op": "is_missing"}

        tail = m.group("v")
        residue = (text[:m.start()] + " " + text[m.end():]).strip() or text

        if kind == "list":
            value = parse_list(tail)
            if not value and not EMPTY_LIST.search(tail):
                return None
            fact = resolve_fact(residue) or undefined_slug(residue)
            return {"fact": fact, "op": op, "value": value}

        value, found = parse_value(tail)
        fact = resolve_fact(residue)
        if not found and fact is not None:
            value, found = _enum_value(fact, tail)
        if not found:
            return None
        return {"fact": fact or undefined_slug(residue), "op": op, "value": value}

    # No operator phrase at all. In order: a published enum value stated
    # literally ("sent by RTGS"), a quoted literal ("the merchant sells
    # \"GROCERY\""), then a bare boolean fact ("a payee they have never paid").
    fact, value = _scan_enum(text)
    if fact is not None:
        return {"fact": fact, "op": "eq", "value": value}

    m = QUOTED.search(text)
    if m:
        residue = (text[:m.start()] + " " + text[m.end():]).strip()
        fact = resolve_fact(residue or text)
        if fact is not None:
            return {"fact": fact, "op": "eq", "value": m.group(1)}

    # A clause with no operator phrase at all can only be a bare boolean, and
    # only on strong evidence. Guessing here is the worst outcome available: a
    # confidently wrong leaf looks like success, so tier 2 never gets a chance
    # to read the text properly. Returning None hands it on instead.
    ranked = rank_all(text, 4)
    if ranked and ranked[0][0] >= MIN_SCORE_WITH_ALIEN and ranked[0][1] in BOOL_FACTS:
        return {"fact": ranked[0][1], "op": "eq", "value": True}

    fact = resolve_fact(text)
    if fact is not None:
        value, found = _enum_value(fact, text)
        if found:
            return {"fact": fact, "op": "eq", "value": value}
    return None


def parse_rule_text(text):
    """Compile one spoken rule. Returns {"when","then","stop"} or None."""
    split = split_outcome(text)
    if split is None:
        return None
    condition_text, then, stop = split
    when = parse_condition(condition_text)
    if when is None:
        return None
    return {"when": when, "then": then, "stop": stop}
