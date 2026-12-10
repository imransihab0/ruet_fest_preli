"""Targeted regression tests for the parser's four trap cases, plus
adversarial variants of the desk's trickier conventions.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from app.rules.parser import parse_condition, parse_rule_text

OUT = " decline it as mule activity, and keep checking the rest."
PASS, FAIL = [], []


def cond(label, text, want):
    got = parse_condition(text)
    if got == want:
        PASS.append(label)
    else:
        FAIL.append("%s\n     want %s\n     got  %s"
                    % (label, json.dumps(want, sort_keys=True),
                       json.dumps(got, sort_keys=True)))


def whole(label, text, want_when=None, want_then=None, want_stop=None):
    got = parse_rule_text(text)
    if got is None:
        FAIL.append("%s: unparsed" % label)
        return
    bad = []
    if want_when is not None and got["when"] != want_when:
        bad.append("when want %s got %s" % (json.dumps(want_when, sort_keys=True),
                                            json.dumps(got["when"], sort_keys=True)))
    if want_then is not None and got["then"] != want_then:
        bad.append("then want %s got %s" % (want_then, got["then"]))
    if want_stop is not None and got["stop"] != want_stop:
        bad.append("stop want %s got %s" % (want_stop, got["stop"]))
    (PASS if not bad else FAIL).append(label if not bad else label + ": " + "; ".join(bad))


# ISSUE 1: "or" inside a boundary phrase or a fixed noun phrase is not a
# disjunction. Each of these must stay ONE leaf, never an "any".
cond("1a boundary 'or more' stays one leaf",
     "the amount is 50000 Taka or more",
     {"fact": "event.amount", "op": "gte", "value": 50000})
cond("1b boundary 'or less' stays one leaf",
     "the customer's SIM was swapped 60 minutes ago or less",
     {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60})
cond("1c noun phrase 'city or district' stays one leaf",
     "the place where this event was made is something other than the "
     "customer's usual city or district",
     {"fact": "txn.geo_is_home", "op": "eq", "value": False})
cond("1d a real disjunction still splits",
     "the amount is 50000 Taka or more or the number of bill payments from the "
     "same account in the 20 minutes before this one is 3 or more",
     {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
              {"fact": "f.bills_20m", "op": "gte", "value": 3}]})

# ISSUE 2: an age band said in plain words looks exactly like a boundary.
cond("2a 'aged 60 or more' is an age band, not a gte",
     "the customer is aged 60 or more",
     {"fact": "event.customer.age_band", "op": "eq", "value": "60+"})
cond("2b a real gte on a day count is still a gte",
     "the customer was last active 365 days ago or more",
     {"fact": "event.customer.last_active_days", "op": "gte", "value": 365})

# ISSUE 3: outcome-first wording - the outcome ends at the condition.
whole("3a outcome first, 'when' lead-in",
      "Hold it for the analysts as card testing and keep checking the rest "
      "when the number of card payments on this card in the 15 minutes before "
      "this one is 4 or more.",
      {"fact": "f.card_txn_15m", "op": "gte", "value": 4},
      {"decision": "HOLD", "reason": "CARD_TESTING", "freeze": False}, False)
whole("3b outcome first with freeze and stop",
      "Decline it as a dormant reactivation and freeze the account if the "
      "customer was last active 400 days ago or more. Don't check any further "
      "rules.",
      {"fact": "event.customer.last_active_days", "op": "gte", "value": 400},
      {"decision": "DECLINE", "reason": "DORMANT_REACTIVATION", "freeze": True}, True)
whole("3c outcome last, the ordinary shape",
      "If the amount is more than 100 Taka, approve it with no fraud reason, "
      "and keep checking the rest.",
      {"fact": "event.amount", "op": "gt", "value": 100},
      {"decision": "APPROVE", "reason": "NONE", "freeze": False}, False)

# ISSUE 4: enum literals match case-sensitively; the desk never names an
# event type, so prose about "a transfer" must not become event.type.
cond("4a prose 'a transfer' is not event.type",
     "it's a transfer to a payee they have never paid before",
     {"fact": "counterparty.is_new", "op": "eq", "value": True})
cond("4b an uppercase rail literal does pin event.rail",
     "the transfer was sent by RTGS",
     {"fact": "event.rail", "op": "eq", "value": "RTGS"})
cond("4c 'card payments' prose is not event.type",
     "the number of card payments on this card in the 30 minutes before this one "
     "is 2 or more",
     {"fact": "f.card_30m", "op": "gte", "value": 2})

# --- adversarial: typed values, empty groups, negation, nesting -----------
cond("5a 'the number 1' keeps the number type",
     "whether the payee is new equals the number 1",
     {"fact": "counterparty.is_new", "op": "eq", "value": 1})
cond("5b 'the string' keeps the string type",
     'the amount is equal to the string "7000"',
     {"fact": "event.amount", "op": "eq", "value": "7000"})
cond("5c is_missing",
     "the memo is missing or null",
     {"fact": "event.memo", "op": "is_missing"})
cond("5d neq on a quoted value",
     'what the merchant sells is not equal to "GROCERY"',
     {"fact": "event.merchant.category", "op": "neq", "value": "GROCERY"})
cond("5e single-element not_in list",
     'the merchant\'s country is none of these: "BD"',
     {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]})
cond("5f empty value list for in",
     "the transfer rail is one of an empty list of values, which is never true",
     {"fact": "event.rail", "op": "in", "value": []})
cond("5g contains_any keeps Bangla and order",
     'the memo contains any of these, ignoring case: "লটারি", "prize"',
     {"fact": "event.memo", "op": "contains_any", "value": ["লটারি", "prize"]})
cond("5h 'no more than' is lte, not gt",
     "the amount is no more than 100 Taka",
     {"fact": "event.amount", "op": "lte", "value": 100})
cond("5i three levels of nesting",
     "the amount is 1000 Taka or more, and either the transfer was sent by RTGS "
     "or both the memo is missing or null and the amount is 5000 Taka or less",
     {"all": [
         {"fact": "event.amount", "op": "gte", "value": 1000},
         {"any": [{"fact": "event.rail", "op": "eq", "value": "RTGS"},
                  {"all": [{"fact": "event.memo", "op": "is_missing"},
                           {"fact": "event.amount", "op": "lte", "value": 5000}]}]}]})
cond("5j empty condition group is always true",
     "all of an empty list of conditions are met, which is always true",
     {"all": []})

print("passed: %d" % len(PASS))
for f in FAIL:
    print("  FAIL " + f)
print("failed: %d" % len(FAIL))
sys.exit(1 if FAIL else 0)
