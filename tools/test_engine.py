"""Engine test with a hand-written AST.

Rule Language section 1.7 publishes exactly what the two rules of Night 0's R-2
compile to. Feeding that AST in directly tests the feature engine, the operator
semantics and the evaluator without involving the compiler, so a failure here
is an engine bug rather than a translation bug.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from app.rules.evaluate import evaluate
from app.session import Night, parse_ts

R2 = {
    "version": "R-2",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {"id": "R-ATO-02", "priority": 10, "enabled": True,
         "when": {"all": [
             {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
             {"fact": "counterparty.is_new", "op": "eq", "value": True},
             {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                      {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
         "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
         "stop": True},
        {"id": "R-ATO-03", "priority": 20, "enabled": True,
         "when": {"all": [
             {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
             {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
         "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
         "stop": False},
    ],
}

night0 = json.load(open(os.path.join(ROOT, "fixtures",
                                     "Night_Watch_Night_0.json")))
events = [d["event"] for d in night0["deliveries"]]
by_seq = {e["seq"]: e for e in events}

cfg = by_seq[1]["config"]
night = Night("S-014", cfg)


def annotate(e):
    dt = parse_ts(e["ts"])
    e["_dt"] = dt
    e["_ts"] = dt.timestamp()
    return e


# history = every earlier valid event, in seq order
for s in (1, 2, 3, 4, 5):
    night.history.append(annotate(by_seq[s]))

target = annotate(by_seq[6])
decision, codes, matched, freeze, facts = evaluate(R2, target, night)

expected = by_seq[6]
want = night0["deliveries"][5]["body"]

problems = []
if decision != want["decision"]:
    problems.append("decision: want %s got %s" % (want["decision"], decision))
if codes != want["reason_codes"]:
    problems.append("reason_codes: want %s got %s" % (want["reason_codes"], codes))
if matched != want["matched_rules"]:
    problems.append("matched_rules: want %s got %s" % (want["matched_rules"], matched))
for k, v in want["facts"].items():
    if facts.get(k, "<absent>") != v:
        problems.append("facts.%s: want %r got %r" % (k, v, facts.get(k, "<absent>")))
for k in facts:
    if k not in want["facts"]:
        problems.append("facts.%s: unexpected %r" % (k, facts[k]))

print("decision:", decision, codes, matched, "freeze=%s" % freeze)
print("facts:", json.dumps(facts, sort_keys=True))
if problems:
    print("\nFAIL")
    for p in problems:
        print("  " + p)
    sys.exit(1)
print("\nengine matches Night 0 exactly")
