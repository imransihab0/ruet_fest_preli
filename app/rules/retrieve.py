"""Keyword retrieval: the RAG layer over the keyword table.

The table is a closed set, so translation is retrieval-and-mapping rather than
open-ended NLU. Scoring is IDF-weighted over the table's own prose: tokens
unique to one row ("sim", "swapped", "beneficiary") identify a keyword, while
tokens shared by half the table ("outgoing", "account") barely narrow anything.

The strongest discriminator for features is the window number. The desk always
states numbers in digits, exactly, and families like f.card_30m / f.card_cnt_5m
/ f.card_count_10m / f.card_txn_15m differ *only* by window.
"""
import math
import re

from .keywords import BUILTIN_FACTS, EVENT_FIELDS, FEATURES, SAYS

STOP = frozenset("""
a an and as at be been before both by do does for from his her in into is it
its of on or that the their them then this to was were when which with within
you your not no if once come comes together three two one four all any either
each more less least most than that's it's on top also already same
minutes minute taka value values event
events made make sent send still could what how
""".split())

WORD = re.compile(r"[a-z_]+|\d+")


def _stem(t):
    """Fold plurals and past tenses.

    The desk says "1 outgoing payment" where the table says "outgoing
    payments", and "the SIM was swapped" where the table says "last swapped" -
    neither difference should decide which keyword wins. Doubled consonants
    are collapsed so swapped->swap, logged->log, failed->fail.
    """
    if len(t) > 4 and t.endswith("ed"):
        t = t[:-2]
        if len(t) > 3 and t[-1] == t[-2]:
            t = t[:-1]
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        t = t[:-1]
    return t


def tokens(text):
    return [_stem(t) for t in WORD.findall(text.lower()) if t not in STOP]


def numbers_in(text):
    return {int(n) for n in re.findall(r"\d+", text)}


_INDEX = {name: set(tokens(says)) for name, says in SAYS.items()}

_DF = {}
for _toks in _INDEX.values():
    for _t in _toks:
        _DF[_t] = _DF.get(_t, 0) + 1
_N = len(_INDEX)
_IDF = {t: math.log(_N / (1.0 + df)) + 0.4 for t, df in _DF.items()}


# For a "number of different X" feature, X is what disambiguates two keywords
# that count the same population from opposite ends - different devices per
# customer (f.devices_60m) vs different customers per device (f.dev_people_60m).
FIELD_NOUN = {
    "device_id": "device", "customer_id": "customer", "account_id": "account",
    "agent_id": "agent", "card_id": "card",
}
COUNTED_RE = re.compile(r"different\s+(\w+)", re.I)


def counted_noun(text):
    m = COUNTED_RE.search(text)
    return _stem(m.group(1).lower()) if m else None


def score(name, text_tokens, text_numbers, counted=None):
    overlap = _INDEX.get(name) or set()
    s = sum(_IDF.get(t, 0.4) for t in (overlap & text_tokens))

    spec = FEATURES.get(name)
    if spec is not None:
        window = spec["window"]
        if window is not None:
            if window in text_numbers:
                s += 3.0
            else:
                # The desk states windows exactly, so a window the text never
                # mentions is strong evidence against this keyword.
                s -= 2.5
        if spec["metric"] == "nunique":
            if "different" in text_tokens:
                s += 2.0
            noun = FIELD_NOUN.get(spec["field"])
            if counted is not None and noun is not None:
                s += 3.0 if counted == noun else -3.0
        if spec["metric"] == "sum" and "sum" in text_tokens:
            s += 1.5
        if spec["metric"] == "max" and "largest" in text_tokens:
            s += 1.5
        if spec["metric"] == "mins_since":
            # The desk always says "minutes since" or "... ago" for these.
            if "since" in text_tokens or "ago" in text_tokens:
                s += 2.0
            else:
                s -= 1.0
        if spec["inc"] and "counting" in text_tokens:
            s += 1.5
        elif not spec["inc"] and "counting" in text_tokens:
            s -= 1.5
    return s


# Every content word the keyword table uses. A clause containing a word from
# outside it is describing something the table does not define - "risk score",
# "threshold", "over the past week" - which the spec says counts as missing.
# This separates undefined concepts from real ones far more sharply than a
# score threshold does: the best score for a real clause can be as low as 2.2
# while junk can reach 3.8, but junk almost always carries an alien word.
_VOCAB = set()
for _toks in _INDEX.values():
    _VOCAB |= _toks


def alien_tokens(text):
    return [t for t in tokens(text) if t not in _VOCAB]


def _ranked(text, pool):
    tt = set(tokens(text))
    nums = numbers_in(text)
    counted = counted_noun(text)
    return sorted(((score(n, tt, nums, counted), n) for n in pool),
                  key=lambda pair: (-pair[0], pair[1]))


def rank_all(text, limit=8):
    """Best-matching keywords of the whole table, for the parser."""
    return [(s, n) for s, n in _ranked(text, SAYS)[:limit]]


def candidates(text, limit=24):
    """Best-matching feature keywords, for the compiler prompt."""
    return [n for s, n in _ranked(text, FEATURES)[:limit] if s > 0]


def table_for(texts, limit=24):
    """Render the keyword rows to put in the compiler prompt."""
    picked = []
    for text in texts:
        for name in candidates(text, limit):
            if name not in picked:
                picked.append(name)

    lines = ["EVENT FIELDS (read from the current event):"]
    lines += ["  %s - %s" % (k, SAYS[k]) for k in EVENT_FIELDS]
    lines.append("")
    lines.append("BUILT-IN FACTS:")
    lines += ["  %s - %s" % (k, SAYS[k]) for k in BUILTIN_FACTS]
    lines.append("")
    lines.append("FEATURES (candidates for these texts):")
    for name in sorted(picked):
        lines.append("  %s - %s" % (name, FEATURES[name]["says"]))
    return "\n".join(lines)
