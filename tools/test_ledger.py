"""Ledger tests: holds, reservations, capacity, freeze, verdicts, INTERNAL credit.

Drives the pipeline directly with hand-written compiled rulesets, so these
cover the money mechanics without needing the compiler.
"""
import sys

sys.path.insert(0, ".")

from app import pipeline
from app.session import Night, parse_ts

PASS, FAIL = [], []


def check(label, got, want):
    (PASS if got == want else FAIL).append(
        label if got == want else "%s: want %r got %r" % (label, want, got))


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 900, "last_active_days": 2,
        "avg_monthly_out": 40000, "home_geo": "Dhaka"}


def ts(minute):
    return "2026-12-10T22:%02d:00+06:00" % minute


def ann(e):
    dt = parse_ts(e["ts"])
    e["_dt"] = dt
    e["_ts"] = dt.timestamp()
    return e


def rules(decision, reason, freeze=False, gate=10000):
    return {"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-1", "priority": 10, "enabled": True,
                       "when": {"fact": "event.amount", "op": "gte", "value": gate},
                       "then": {"decision": decision, "reason": reason,
                                "freeze": freeze},
                       "stop": False}]}


def night_with(ruleset, balance=100000, cap=5):
    cfg = {"night_start": ts(0), "night_end": "2026-12-11T04:00:00+06:00",
           "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
           "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                         "balance": balance},
                        {"account_id": "A-2", "customer_id": "C-2",
                         "balance": 500}]}
    n = Night("S", cfg)
    n.ruleset = ruleset
    return n


def transfer(seq, amount, minute, rail="NPSB", cp="X-9"):
    return ann({"session_id": "S", "seq": seq, "type": "TRANSFER",
                "ts": ts(minute), "received_at": ts(minute), "customer": CUST,
                "account_id": "A-1", "amount": amount, "rail": rail,
                "device_id": "D-1", "geo": "Dhaka",
                "counterparty": {"account_id": cp, "bank": "EBL", "name": "N",
                                 "first_seen": None}})


def run(night, event):
    status, body = pipeline.process(night, event, event["seq"])
    night.responses[event["seq"]] = (status, body)
    return body


def verdict(seq, ref, v, minute):
    return ann({"session_id": "S", "seq": seq, "type": "ANALYST_VERDICT",
                "ts": ts(minute), "received_at": ts(minute),
                "ref_seq": ref, "verdict": v})


# --- HOLD reserves, and a FRAUD verdict releases --------------------------
n = night_with(rules("HOLD", "ACCOUNT_TAKEOVER"))
b = run(n, transfer(2, 15000, 1))
check("hold decision", (b["decision"], b["reason_codes"], b["matched_rules"]),
      ("HOLD", ["ACCOUNT_TAKEOVER"], ["R-1"]))
check("hold lowers available", b["balance_after"], 85000)
check("hold does not settle", n.accounts["A-1"].settled, 100000)
run(n, verdict(3, 2, "FRAUD", 2))
check("fraud returns the money", n.accounts["A-1"].available, 100000)
check("fraud confirms the payee", "X-9" in n.confirmed_fraud, True)
run(n, verdict(4, 2, "FRAUD", 3))
check("repeated verdict changes nothing", n.accounts["A-1"].available, 100000)

# --- a LEGIT verdict captures --------------------------------------------
n = night_with(rules("HOLD", "MULE_ACTIVITY"))
run(n, transfer(2, 15000, 1))
run(n, verdict(3, 2, "LEGIT", 2))
check("legit debits for good", n.accounts["A-1"].settled, 85000)
check("legit leaves nothing reserved", n.accounts["A-1"].reserved, 0)

# --- INTERNAL transfers credit the receiver ------------------------------
n = night_with(rules("APPROVE", "NONE", gate=10**9))
run(n, transfer(2, 20000, 1, rail="INTERNAL", cp="A-2"))
check("approved internal credits receiver", n.accounts["A-2"].settled, 20500)

n = night_with(rules("HOLD", "MULE_ACTIVITY"))
run(n, transfer(2, 20000, 1, rail="INTERNAL", cp="A-2"))
check("held internal does not credit yet", n.accounts["A-2"].settled, 500)
run(n, verdict(3, 2, "LEGIT", 2))
check("legit internal credits receiver", n.accounts["A-2"].settled, 20500)

# --- DECLINE with freeze -------------------------------------------------
n = night_with(rules("DECLINE", "ACCOUNT_TAKEOVER", freeze=True))
b = run(n, transfer(2, 15000, 1))
check("decline actions carry the freeze", b["actions"],
      [{"type": "FREEZE", "account_id": "A-1"}])
check("decline moves no money", n.accounts["A-1"].settled, 100000)
b = run(n, transfer(3, 500, 2))
check("later money-out is declined at step 2",
      (b["decision"], b["reason_codes"], b["matched_rules"]),
      ("DECLINE", ["ACCOUNT_FROZEN"], []))
b = run(n, ann({"session_id": "S", "seq": 4, "type": "REMITTANCE_IN",
                "ts": ts(3), "received_at": ts(3), "customer": CUST,
                "account_id": "A-1", "amount": 7000,
                "source_country": "AE"}))
check("money in still credits a frozen account",
      (b["decision"], b["balance_after"]), ("APPROVE", 107000))

# --- hold capacity -------------------------------------------------------
n = night_with(rules("HOLD", "CARD_TESTING"), balance=1000000, cap=2)
got = [run(n, transfer(2 + i, 15000, 1 + i))["decision"] for i in range(3)]
check("capacity allows 2 holds then approves", got, ["HOLD", "HOLD", "APPROVE"])
last = n.responses[4][1]
check("capacity exceeded reason", last["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])
check("capacity exceeded keeps matched_rules", last["matched_rules"], ["R-1"])
check("capacity counts only final holds", n.hold_counts.get(22), 2)

# the hour is the Dhaka hour of the held event's ts, so 23:00 is a fresh hour
b = run(n, ann({"session_id": "S", "seq": 9, "type": "TRANSFER",
                "ts": "2026-12-10T23:05:00+06:00",
                "received_at": "2026-12-10T23:05:00+06:00",
                "customer": CUST, "account_id": "A-1", "amount": 15000,
                "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
                "counterparty": {"account_id": "X-9", "bank": "E", "name": "N",
                                 "first_seen": None}}))
check("new hour has fresh capacity", b["decision"], "HOLD")

# --- a verdict on something that was never a HOLD does nothing -----------
n = night_with(rules("APPROVE", "NONE", gate=10**9))
run(n, transfer(2, 20000, 1))
run(n, verdict(3, 2, "FRAUD", 2))
check("verdict on an approved event moves no money",
      n.accounts["A-1"].settled, 80000)
check("but it still confirms the payee", "X-9" in n.confirmed_fraud, True)
run(n, verdict(4, 99, "FRAUD", 3))
check("verdict on an unknown seq is harmless", n.accounts["A-1"].settled, 80000)

print("passed: %d" % len(PASS))
for f in FAIL:
    print("  FAIL " + f)
print("failed: %d" % len(FAIL))
sys.exit(1 if FAIL else 0)
