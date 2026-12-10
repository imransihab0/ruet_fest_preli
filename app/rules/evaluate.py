"""Compiled-rule evaluation (Rule Language sections 1.3-1.4, Problem Statement 10.2 step 4).

Per the organisers' clarification:

* **The strictest decision among the matched rules wins**: DECLINE > HOLD >
  APPROVE. Evaluation order decides only ``matched_rules`` and where a ``stop``
  rule cuts evaluation short, never which decision applies.
* **``reason_codes`` carries reasons only from matched rules whose decision is
  that winning decision**, in evaluation order and de-duplicated - not from
  every matched rule.

Facts are collected without short-circuiting: Night 0 echoes
``f.out_count_10m`` from a rule whose ``any`` group evaluated false, so every
fact an enabled rule mentions is computed even when evaluation never needed it.
"""
from .. import features as feat
from .keywords import FEATURES, MISSING
from .ops import apply_op


# DECLINE is strictest, APPROVE weakest.
SEVERITY = {"APPROVE": 1, "HOLD": 2, "DECLINE": 3}


def rule_order(rules):
    """Lower priority first; ties by id in ascending code-point order."""
    return sorted(rules, key=lambda r: (r["priority"], r["id"]))


def referenced_keywords(cond, out):
    """Collect leaf facts of a condition, preserving first-seen order."""
    if not isinstance(cond, dict):
        return
    if "fact" in cond:
        kw = cond["fact"]
        if kw not in out:
            out.append(kw)
        return
    for key in ("all", "any"):
        if key in cond:
            for child in cond[key] or ():
                referenced_keywords(child, out)
            return
    if "not" in cond:
        referenced_keywords(cond["not"], out)


def echoed_facts(ruleset):
    """Facts to echo: every built-in fact and feature an *enabled* rule reads.

    event.* fields are never echoed, and names the keyword table does not
    define are not graded.
    """
    names = []
    for rule in rule_order([r for r in ruleset["rules"] if r.get("enabled", True)]):
        referenced_keywords(rule.get("when"), names)
    return [n for n in names
            if not n.startswith("event.") and (n in FEATURES or "." in n)]


class FactCache:
    def __init__(self, event, night):
        self.event = event
        self.night = night
        self.vals = {}

    def get(self, keyword):
        if keyword not in self.vals:
            self.vals[keyword] = feat.resolve(keyword, self.event, self.night)
        return self.vals[keyword]


def eval_cond(cond, cache):
    if not isinstance(cond, dict):
        return False
    if "fact" in cond:
        return apply_op(cond.get("op"), cache.get(cond["fact"]), cond.get("value"))
    if "all" in cond:
        return all(eval_cond(c, cache) for c in (cond["all"] or ()))
    if "any" in cond:
        return any(eval_cond(c, cache) for c in (cond["any"] or ()))
    if "not" in cond:
        return not eval_cond(cond["not"], cache)
    return False


def evaluate(ruleset, event, night):
    """Run the live ruleset. Returns (decision, reason_codes, matched, freeze, facts)."""
    cache = FactCache(event, night)

    enabled = [r for r in ruleset["rules"] if r.get("enabled", True)]
    ordered = rule_order(enabled)

    # Compute every echoed fact up front: the echo must not depend on
    # short-circuit evaluation or on a stop rule cutting evaluation short.
    echo_names = echoed_facts(ruleset)
    for name in echo_names:
        cache.get(name)

    matched = []          # every matched id, in evaluation order
    hits = []             # their outcomes, in the same order
    freeze_any = False

    for rule in ordered:
        if not eval_cond(rule.get("when"), cache):
            continue
        matched.append(rule["id"])
        then = rule["then"]
        hits.append(then)
        # Step 6 asks whether *any* matched DECLINE rule wants a freeze.
        if then["decision"] == "DECLINE" and then.get("freeze"):
            freeze_any = True
        if rule.get("stop"):
            break

    if hits:
        # The strictest decision wins, whatever order the rules matched in.
        decision = max((h["decision"] for h in hits), key=lambda d: SEVERITY[d])
        reasons = []
        for then in hits:
            if then["decision"] != decision:
                continue          # only the winning decision contributes
            reason = then.get("reason", "NONE")
            if reason not in reasons:
                reasons.append(reason)
    else:
        decision = ruleset["default"]["decision"]
        reasons = [ruleset["default"].get("reason", "NONE")]

    codes = [r for r in reasons if r != "NONE"] or ["NONE"]
    freeze = freeze_any and decision == "DECLINE"

    facts = {}
    for name in echo_names:
        v = cache.vals.get(name, MISSING)
        facts[name] = None if v is MISSING else v

    return decision, codes, matched, freeze, facts
