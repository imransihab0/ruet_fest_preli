"""Compiler eval: spoken rule texts with their known-correct ASTs.

Texts follow the desk's conventions from Rule Language 1.7. Boolean groups are
compared order-insensitively (``all``/``any`` children commute); value arrays
keep their order, because the desk states lists in order.
"""
import asyncio
import json
import sys

sys.path.insert(0, ".")

from app.rules.compile import compile_ruleset

CASES = [
    # boundaries
    ("If the amount is 50000 Taka or more, decline it as a social engineering "
     "scam and don't check any further rules.",
     {"fact": "event.amount", "op": "gte", "value": 50000},
     {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, True),

    ("If the amount is more than 9999 Taka, hold it for the analysts as mule "
     "activity, and keep checking the rest.",
     {"fact": "event.amount", "op": "gt", "value": 9999},
     {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, False),

    ("If the available balance is 500 Taka or less, approve it with no fraud "
     "reason, and keep checking the rest.",
     {"fact": "account.balance", "op": "lte", "value": 500},
     {"decision": "APPROVE", "reason": "NONE", "freeze": False}, False),

    ("If the number of failed logins by this customer in the 30 minutes before "
     "this event is less than 2, approve it with no fraud reason, and keep "
     "checking the rest.",
     {"fact": "f.failed_logins_30m", "op": "lt", "value": 2},
     {"decision": "APPROVE", "reason": "NONE", "freeze": False}, False),

    # enum said in plain words
    ("If the transfer was sent by RTGS, hold it for the analysts as mule "
     "activity, and keep checking the rest.",
     {"fact": "event.rail", "op": "eq", "value": "RTGS"},
     {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, False),

    ("If the customer is an elderly customer, hold it for the analysts as a "
     "social engineering scam, and keep checking the rest.",
     {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"},
     {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, False),

    # booleans, strictly
    ("If it is a transfer to a payee this customer has never paid before, "
     "decline it as an account takeover, freeze the account, and don't check "
     "any further rules.",
     {"fact": "counterparty.is_new", "op": "eq", "value": True},
     {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, True),

    # lists
    ("If the merchant's country is none of these: \"BD\", decline it as card "
     "testing, and keep checking the rest.",
     {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]},
     {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False}, False),

    ("If the kind of bill is one of these: \"ELECTRICITY\", \"GAS\", approve it "
     "with no fraud reason, and keep checking the rest.",
     {"fact": "event.biller_category", "op": "in",
      "value": ["ELECTRICITY", "GAS"]},
     {"decision": "APPROVE", "reason": "NONE", "freeze": False}, False),

    # contains_any
    ("If the memo contains any of these, ignoring case: \"lottery\", \"prize\", "
     "hold it for the analysts as a social engineering scam, and keep checking "
     "the rest.",
     {"fact": "event.memo", "op": "contains_any", "value": ["lottery", "prize"]},
     {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, False),

    # is_missing
    ("If the memo is missing or null, approve it with no fraud reason, and keep "
     "checking the rest.",
     {"fact": "event.memo", "op": "is_missing"},
     {"decision": "APPROVE", "reason": "NONE", "freeze": False}, False),

    # neq
    ("If the place where this event was made is something other than the "
     "customer's usual city or district, hold it for the analysts as an account "
     "takeover, and keep checking the rest.",
     {"fact": "txn.geo_is_home", "op": "eq", "value": False},
     {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, False),

    # not over a whole group
    ("If it is not the case that both the card was used at a point of sale and "
     "the merchant sells \"GROCERY\", decline it as card testing, and keep "
     "checking the rest.",
     {"not": {"all": [{"fact": "event.entry_mode", "op": "eq", "value": "POS"},
                      {"fact": "event.merchant.category", "op": "eq",
                       "value": "GROCERY"}]}},
     {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False}, False),

    # nested grouping
    ("Decline it as a dormant reactivation and freeze the account when three "
     "things come together: the customer was last active 365 days ago or more, "
     "the amount is at least 20000 Taka, and either the place where this event "
     "was made is not the customer's usual city or district or the number of "
     "different devices this customer logged in from in the 60 minutes before "
     "this one is 2 or more. Once that matches, don't check any further rules.",
     {"all": [{"fact": "event.customer.last_active_days", "op": "gte", "value": 365},
              {"fact": "event.amount", "op": "gte", "value": 20000},
              {"any": [{"fact": "txn.geo_is_home", "op": "eq", "value": False},
                       {"fact": "f.devices_60m", "op": "gte", "value": 2}]}]},
     {"decision": "DECLINE", "reason": "DORMANT_REACTIVATION", "freeze": True}, True),

    # a window family that differs only by its number
    ("If the number of card payments on this card in the 5 minutes before this "
     "one is 3 or more, decline it as card testing, and don't check any further "
     "rules.",
     {"fact": "f.card_cnt_5m", "op": "gte", "value": 3},
     {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False}, True),

    ("If the largest amount among card payments on this card in the 120 minutes "
     "before this one, counting this one, is more than 40000, hold it for the "
     "analysts as card testing, and keep checking the rest.",
     {"fact": "f.card_max_120m", "op": "gt", "value": 40000},
     {"decision": "HOLD", "reason": "CARD_TESTING", "freeze": False}, False),

    # confirmed fraudster payee
    ("If the payee has been confirmed as a fraudster by the bank's analysts, "
     "decline it as mule activity, freeze the account, and don't check any "
     "further rules.",
     {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
     {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True}, True),

    # empty list convention
    ("If the transfer rail is one of an empty list of values, which is never "
     "true, decline it as mule activity, and keep checking the rest.",
     {"fact": "event.rail", "op": "in", "value": []},
     {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False}, False),
]


def canon(node):
    """Order-insensitive form for boolean groups."""
    if not isinstance(node, dict):
        return node
    if "fact" in node:
        op, value = node["op"], node.get("value")
        # On a boolean, "neq true" and "eq false" are the same leaf for every
        # input, missing included - don't fail a correct translation that
        # picked the other form.
        if op == "neq" and isinstance(value, bool):
            op, value = "eq", not value
        out = {"fact": node["fact"], "op": op}
        if op != "is_missing":
            out["value"] = value
        return out
    for key in ("all", "any"):
        if key in node:
            kids = sorted((canon(c) for c in node[key]),
                          key=lambda c: json.dumps(c, sort_keys=True))
            return {key: kids}
    if "not" in node:
        return {"not": canon(node["not"])}
    return node


async def main():
    ruleset = {
        "version": "EVAL",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "E-%02d" % i, "priority": i * 10, "enabled": True,
                   "text": c[0]} for i, c in enumerate(CASES)],
    }
    compiled = await compile_ruleset(ruleset)
    if compiled is None:
        print("compile returned None (no API key?)")
        return 2

    ok = 0
    for i, (text, when, then, stop) in enumerate(CASES):
        got = compiled["rules"][i]
        problems = []
        if canon(got["when"]) != canon(when):
            problems.append("when:\n      want %s\n      got  %s"
                            % (json.dumps(canon(when), sort_keys=True),
                               json.dumps(canon(got["when"]), sort_keys=True)))
        if got["then"] != then:
            problems.append("then: want %s got %s" % (then, got["then"]))
        if got["stop"] != stop:
            problems.append("stop: want %s got %s" % (stop, got["stop"]))
        if problems:
            print("E-%02d FAIL  %s..." % (i, text[:60]))
            for p in problems:
                print("      " + p)
        else:
            ok += 1
            print("E-%02d ok" % i)

    print("\n%d/%d rules translated exactly" % (ok, len(CASES)))
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
