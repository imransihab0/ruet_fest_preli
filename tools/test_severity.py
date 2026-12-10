"""Multiple matched rules (organisers' clarification).

The strictest decision wins (DECLINE > HOLD > APPROVE) regardless of
evaluation order, and reason_codes carries reasons only from matched rules
whose decision is that winning decision.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from app.rules.evaluate import evaluate
from app.session import Night, parse_ts

PASS, FAIL = [], []


def check(label, got, want):
    (PASS if got == want else FAIL).append(
        label if got == want else "%s: want %r got %r" % (label, want, got))


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 900, "last_active_days": 2,
        "avg_monthly_out": 40000, "home_geo": "Dhaka"}


def rule(rid, priority, decision, reason, gate, freeze=False, stop=False):
    return {"id": rid, "priority": priority, "enabled": True,
            "when": {"fact": "event.amount", "op": "gte", "value": gate},
            "then": {"decision": decision, "reason": reason, "freeze": freeze},
            "stop": stop}


def run(rules, amount=50000, default=("APPROVE", "NONE")):
    rs = {"version": "T",
          "default": {"decision": default[0], "reason": default[1]},
          "rules": rules}
    cfg = {"night_start": "2026-12-10T22:00:00+06:00",
           "night_end": "2026-12-11T04:00:00+06:00",
           "hold_capacity_per_hour": 99, "gap_timeout_ms": 1500,
           "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                         "balance": 10 ** 9}]}
    night = Night("S", cfg)
    ev = {"session_id": "S", "seq": 2, "type": "TRANSFER",
          "ts": "2026-12-10T22:10:00+06:00",
          "received_at": "2026-12-10T22:10:00+06:00",
          "customer": CUST, "account_id": "A-1", "amount": amount,
          "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
          "counterparty": {"account_id": "X-9", "bank": "E", "name": "N",
                           "first_seen": None}}
    dt = parse_ts(ev["ts"])
    ev["_dt"], ev["_ts"] = dt, dt.timestamp()
    decision, codes, matched, freeze, facts = evaluate(rs, ev, night)
    return decision, codes, matched, freeze


# A weaker rule matching LATER must not override a stricter earlier one.
d, c, m, f = run([rule("R-A", 10, "DECLINE", "ACCOUNT_TAKEOVER", 1000),
                  rule("R-B", 20, "APPROVE", "NONE", 1000)])
check("decline beats a later approve", d, "DECLINE")
check("  codes come only from the winning decision", c, ["ACCOUNT_TAKEOVER"])
check("  matched_rules still lists both in order", m, ["R-A", "R-B"])

# ...and a stricter rule matching later must win over an earlier weaker one.
d, c, m, f = run([rule("R-A", 10, "APPROVE", "NONE", 1000),
                  rule("R-B", 20, "DECLINE", "MULE_ACTIVITY", 1000)])
check("a later decline wins over an earlier approve", d, "DECLINE")
check("  codes exclude the approve rule's reason", c, ["MULE_ACTIVITY"])

# HOLD sits between the two.
d, c, m, f = run([rule("R-A", 10, "APPROVE", "NONE", 1000),
                  rule("R-B", 20, "HOLD", "CARD_TESTING", 1000)])
check("hold beats approve", (d, c), ("HOLD", ["CARD_TESTING"]))

d, c, m, f = run([rule("R-A", 10, "HOLD", "CARD_TESTING", 1000),
                  rule("R-B", 20, "DECLINE", "ACCOUNT_TAKEOVER", 1000)])
check("decline beats hold", (d, c), ("DECLINE", ["ACCOUNT_TAKEOVER"]))

# Several rules share the winning decision: every one of their reasons, in
# evaluation order, de-duplicated.
d, c, m, f = run([rule("R-A", 10, "DECLINE", "ACCOUNT_TAKEOVER", 1000),
                  rule("R-B", 20, "HOLD", "CARD_TESTING", 1000),
                  rule("R-C", 30, "DECLINE", "MULE_ACTIVITY", 1000),
                  rule("R-D", 40, "DECLINE", "ACCOUNT_TAKEOVER", 1000)])
check("reasons from all winning rules, in order, deduped",
      (d, c), ("DECLINE", ["ACCOUNT_TAKEOVER", "MULE_ACTIVITY"]))
check("  matched_rules keeps every match", m, ["R-A", "R-B", "R-C", "R-D"])

# A stop rule still cuts evaluation, so a later stricter rule never matches.
d, c, m, f = run([rule("R-A", 10, "HOLD", "CARD_TESTING", 1000, stop=True),
                  rule("R-B", 20, "DECLINE", "ACCOUNT_TAKEOVER", 1000)])
check("stop prevents the later decline from being seen",
      (d, c, m), ("HOLD", ["CARD_TESTING"], ["R-A"]))

# freeze applies when the winning decision is DECLINE and any matched
# DECLINE rule asked for it.
d, c, m, f = run([rule("R-A", 10, "DECLINE", "ACCOUNT_TAKEOVER", 1000, freeze=True),
                  rule("R-B", 20, "APPROVE", "NONE", 1000)])
check("freeze survives a weaker later match", f, True)

d, c, m, f = run([rule("R-A", 10, "DECLINE", "ACCOUNT_TAKEOVER", 1000, freeze=True)],
                 amount=10)
check("no match means no freeze and the default decision",
      (d, c, m, f), ("APPROVE", ["NONE"], [], False))

# A DECLINE rule that wanted a freeze but lost is irrelevant - it cannot lose,
# since DECLINE is strictest, so check the inverse: a freeze on a rule whose
# decision is not the winner never applies.
d, c, m, f = run([rule("R-A", 10, "HOLD", "CARD_TESTING", 1000)])
check("a hold never freezes", f, False)

# Default reason is used only when nothing matched.
d, c, m, f = run([rule("R-A", 10, "APPROVE", "NONE", 10 ** 9)],
                 default=("APPROVE", "NONE"))
check("default applies with no match", (d, c), ("APPROVE", ["NONE"]))

print("passed: %d" % len(PASS))
for x in FAIL:
    print("  FAIL " + x)
print("failed: %d" % len(FAIL))
sys.exit(1 if FAIL else 0)
