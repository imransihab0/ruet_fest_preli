"""Parser eval: the 18 convention cases plus the Night 0 texts.

Runs the deterministic parser with no API key. Boolean groups are compared
order-insensitively; value arrays keep their order.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from app.rules.parser import parse_rule_text
from test_compile import CASES, canon

# Night 0: both wordings of R-ATO-02 and R-ATO-03, with the ASTs published in
# Rule Language section 1.7.
ATO2_WHEN = {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}
ATO2_THEN = {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}
ATO3_WHEN = {"all": [
    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}
ATO3_THEN = {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}

NIGHT0 = [
    ("If the customer's SIM was swapped 60 minutes ago or less, and it's a "
     "transfer to a payee they have never paid before, and on top of both of "
     "those either the amount is 50000 Taka or more or the account has already "
     "sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments "
     "or bill payments) in the 10 minutes before this one, then decline it as "
     "an account takeover, freeze the account, and don't check any further "
     "rules.", ATO2_WHEN, ATO2_THEN, True),
    ("Decline it as an account takeover and freeze the account when three "
     "things come together: the customer's latest SIM swap was 60 minutes ago "
     "or less, it's a transfer to a payee this customer has never paid before, "
     "and either the amount is at least 50000 Taka or this account already made "
     "at least 1 outgoing payment (a transfer, MFS cash-out, card payment or "
     "bill payment) in the 10 minutes before this one. Once that matches, don't "
     "check any further rules.", ATO2_WHEN, ATO2_THEN, True),
    ("If the customer has failed to log in 2 or more times in the 45 minutes "
     "before this event, and their SIM was swapped 60 minutes ago or less, hold "
     "it for the analysts as an account takeover, and keep checking the rest.",
     ATO3_WHEN, ATO3_THEN, False),
]

ALL = [("N0-%d" % i, c) for i, c in enumerate(NIGHT0)] + \
      [("E-%02d" % i, c) for i, c in enumerate(CASES)]

ok = 0
unparsed = 0
for label, (text, when, then, stop) in ALL:
    got = parse_rule_text(text)
    if got is None:
        unparsed += 1
        print("%-6s UNPARSED  %s..." % (label, text[:58]))
        continue
    problems = []
    if canon(got["when"]) != canon(when):
        problems.append("when:\n         want %s\n         got  %s"
                        % (json.dumps(canon(when), sort_keys=True),
                           json.dumps(canon(got["when"]), sort_keys=True)))
    if got["then"] != then:
        problems.append("then: want %s got %s" % (then, got["then"]))
    if got["stop"] != stop:
        problems.append("stop: want %s got %s" % (stop, got["stop"]))
    if problems:
        print("%-6s FAIL      %s..." % (label, text[:58]))
        for p in problems:
            print("         " + p)
    else:
        ok += 1
        print("%-6s ok" % label)

print("\n%d/%d exact, %d unparsed" % (ok, len(ALL), unparsed))
sys.exit(0 if ok == len(ALL) else 1)
