"""Keyword retrieval: the RAG layer over the keyword table.

The table is a closed set, so translation is retrieval-and-mapping rather than
open-ended NLU. Built-in facts and event fields are few and short, so they go
into every prompt; the 49 features are the numerous, confusable ones, so only
the best candidates for this text are retrieved.

The strongest discriminator is the window number. The desk always states
numbers in digits, exactly, and families like f.card_30m / f.card_cnt_5m /
f.card_count_10m / f.card_txn_15m differ *only* by window, so matching the
integers in the text against each feature's window separates them cleanly.
"""
import math
import re

from .keywords import BUILTIN_FACTS, EVENT_FIELDS, FEATURES

STOP = frozenset("""
a an and as at be been before both by do does for from his her in into is it
its of on or that the their them then this to was were when which with within
you your not no if once come comes together three two one four all any either
each more less least most than that's it's on top also already same this one
minutes minute taka number count total largest different value values event
events account customer payments payment made make sent send
""".split())

WORD = re.compile(r"[a-z_]+|\d+")


def tokens(text):
    return [t for t in WORD.findall(text.lower()) if t not in STOP]


def numbers_in(text):
    return {int(n) for n in re.findall(r"\d+", text)}


_INDEX = {name: set(tokens(spec["says"])) for name, spec in FEATURES.items()}

# Inverse document frequency over the table itself: tokens unique to one row
# ("sim", "swapped", "beneficiary") identify a keyword, while tokens shared by
# half the table ("outgoing", "60") barely narrow anything down.
_DF = {}
for _toks in _INDEX.values():
    for _t in _toks:
        _DF[_t] = _DF.get(_t, 0) + 1
_N = len(_INDEX)
_IDF = {t: math.log(_N / (1.0 + df)) + 0.4 for t, df in _DF.items()}


def score_feature(name, text_tokens, text_numbers):
    spec = FEATURES[name]
    score = sum(_IDF.get(t, 0.4) for t in (_INDEX[name] & text_tokens))

    window = spec["window"]
    if window is not None:
        if window in text_numbers:
            score += 3.0
        else:
            # The desk states windows exactly, so a window the text never
            # mentions is strong evidence against this keyword.
            score -= 2.5

    # metric words
    if spec["metric"] == "nunique" and "different" in text_tokens:
        score += 2.0
    if spec["metric"] == "sum" and ("sum" in text_tokens or "amount" in text_tokens):
        score += 1.0
    if spec["metric"] == "mins_since" and "since" in text_tokens:
        score += 2.0
    return score


def candidates(text, limit=24):
    """Best-matching feature keywords for one rule text."""
    tt = set(tokens(text))
    nums = numbers_in(text)
    scored = sorted(
        ((score_feature(n, tt, nums), n) for n in FEATURES),
        key=lambda pair: (-pair[0], pair[1]),
    )
    return [n for score, n in scored[:limit] if score > 0]


def table_for(texts, limit=24):
    """Render the keyword rows to put in the compiler prompt."""
    picked = []
    for text in texts:
        for name in candidates(text, limit):
            if name not in picked:
                picked.append(name)

    lines = ["EVENT FIELDS (read from the current event):"]
    lines += ["  %s" % k for k in EVENT_FIELDS]
    lines.append("")
    lines.append("BUILT-IN FACTS:")
    lines += ["  %s" % k for k in BUILTIN_FACTS]
    lines.append("")
    lines.append("FEATURES (candidates for these texts):")
    for name in sorted(picked):
        lines.append("  %s - %s" % (name, FEATURES[name]["says"]))
    return "\n".join(lines)
