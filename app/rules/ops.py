"""Leaf operator semantics (Rule Language section 1.4).

Two rules dominate this file:

* For every operator except ``is_missing``, the leaf is **false** when the fact
  is missing, null, or of a type the operator or value does not accept. That
  includes ``neq`` and ``not_in``. A surrounding ``not`` turns the false into
  true, and the spec says that is intended.
* Types are strict. Booleans are not numbers, so
  ``{"fact": "counterparty.is_new", "op": "eq", "value": 1}`` never matches.
"""
import unicodedata

from .keywords import MISSING


def json_type(v):
    if v is None or v is MISSING:
        return "null"
    if isinstance(v, bool):      # before int: bool is an int subclass
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, (list, tuple)):
        return "array"
    if isinstance(v, dict):
        return "object"
    return "unknown"


def absent(fact):
    return fact is MISSING or fact is None


def _is_number(v):
    return not isinstance(v, bool) and isinstance(v, (int, float))


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def _same_value(fact, el):
    """Equality that also requires the same JSON type."""
    if json_type(fact) != json_type(el):
        return False
    return fact == el


def apply_op(op, fact, value):
    if op == "is_missing":
        return absent(fact)

    if absent(fact):
        return False

    if op == "eq":
        return _same_value(fact, value)
    if op == "neq":
        # Type mismatch is a false leaf, not a true "not equal".
        if json_type(fact) != json_type(value):
            return False
        return fact != value

    if op in ("gt", "gte", "lt", "lte"):
        if not _is_number(fact) or not _is_number(value):
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value

    if op in ("in", "not_in"):
        if not isinstance(value, (list, tuple)):
            return False
        hit = any(_same_value(fact, el) for el in value)
        return hit if op == "in" else not hit

    if op == "contains_any":
        if not isinstance(value, (list, tuple)) or not isinstance(fact, str):
            return False
        hay = _norm(fact)
        for el in value:
            if not isinstance(el, str):
                continue
            if _norm(el) in hay:   # an empty element matches any present string
                return True
        return False

    return False
