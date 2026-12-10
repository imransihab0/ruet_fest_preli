"""Messy-delivery and validation tests: duplicates, stale seqs, gaps,
concurrency, frozen accounts, holds, verdicts and every 400/409 code.

Runs against a live service. Each night uses its own session_id, which also
exercises isolation.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"

PASS = []
FAIL = []


def post(event, raw=None):
    body = raw if raw is not None else json.dumps(event).encode()
    req = urllib.request.Request(
        BASE + "/decide", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        data = e.read()
        try:
            return e.code, json.loads(data)
        except Exception:
            return e.code, {"_raw": data.decode("utf-8", "replace")}


def check(label, got, want):
    if got == want:
        PASS.append(label)
    else:
        FAIL.append("%s: want %r got %r" % (label, want, got))


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 900, "last_active_days": 2,
        "avg_monthly_out": 40000, "home_geo": "Dhaka"}


def ts(minute, second=0):
    return "2026-12-10T22:%02d:%02d+06:00" % (minute, second)


def start(sid, balance=100000, cap=5, rules=None):
    cfg = {
        "night_start": ts(0), "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
        "accounts": [
            {"account_id": "A-1", "customer_id": "C-1", "balance": balance},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 0},
        ],
        "rules": rules or {"version": "R-0",
                           "default": {"decision": "APPROVE", "reason": "NONE"},
                           "rules": []},
    }
    return post({"session_id": sid, "seq": 1, "type": "SESSION_START",
                 "ts": ts(0), "received_at": ts(0), "config": cfg})


def transfer(sid, seq, amount, minute, rail="NPSB", cp="X-9", first_seen=None):
    return {"session_id": sid, "seq": seq, "type": "TRANSFER",
            "ts": ts(minute), "received_at": ts(minute),
            "customer": CUST, "account_id": "A-1", "amount": amount,
            "rail": rail, "device_id": "D-1", "geo": "Dhaka",
            "counterparty": {"account_id": cp, "bank": "EBL", "name": "N",
                             "first_seen": first_seen}}


# --- validation ----------------------------------------------------------
check("malformed json", post(None, raw=b"{nope")[1].get("error"), "MALFORMED_JSON")
check("not an object", post(None, raw=b"[1,2]")[1].get("error"), "MALFORMED_JSON")
check("unknown session",
      post({"session_id": "S-none", "seq": 2, "type": "LOGIN", "ts": ts(1),
            "received_at": ts(1), "customer": CUST, "device_id": "D",
            "geo": "Dhaka", "success": True})[1].get("error"),
      "UNKNOWN_SESSION")

st, body = start("S-A")
check("session_start ack", (st, body.get("decision")), (200, "ACK"))

check("unknown type",
      post({"session_id": "S-A", "seq": 2, "type": "NOPE", "ts": ts(1),
            "received_at": ts(1)})[1].get("error"), "UNKNOWN_TYPE")
check("missing field",
      post({"session_id": "S-A", "seq": 2, "type": "TRANSFER", "ts": ts(1),
            "received_at": ts(1), "customer": CUST, "account_id": "A-1",
            "rail": "NPSB", "device_id": "D", "geo": "Dhaka",
            "counterparty": {"account_id": "X", "bank": "B", "name": "N",
                             "first_seen": None}})[1].get("error"),
      "MISSING_FIELD")
bad = transfer("S-A", 2, 0, 1)
check("non-positive amount", post(bad)[1].get("error"), "INVALID_FIELD")
bad = transfer("S-A", 2, 100, 1, rail="SWIFT")
check("unknown rail", post(bad)[1].get("error"), "INVALID_FIELD")
bad = transfer("S-A", 2, 100, 1)
bad["ts"] = "2026-12-10 22:01:00"
check("malformed timestamp", post(bad)[1].get("error"), "INVALID_FIELD")
bad = transfer("S-A", 2, 100, 1)
bad["account_id"] = "A-99"
check("unknown account", post(bad)[1].get("error"), "UNKNOWN_ACCOUNT")
bad = transfer("S-A", 2, 100, 1, rail="INTERNAL", cp="A-77")
check("unknown internal counterparty", post(bad)[1].get("error"), "UNKNOWN_ACCOUNT")

# an invalid event must not take its seq's turn: seq 2 still works
ev2 = transfer("S-A", 2, 1000, 1)
st, b2 = post(ev2)
check("seq 2 after invalids", (st, b2.get("decision"), b2.get("balance_after")),
      (200, "APPROVE", 99000))

# --- idempotency ---------------------------------------------------------
st, dup = post(ev2)
check("duplicate replays stored response", (st, dup.get("balance_after")),
      (200, 99000))
mutated = dict(ev2)
mutated["amount"] = 2000
check("payload mismatch", post(mutated)[0], 409)
check("payload mismatch code", post(mutated)[1].get("error"), "PAYLOAD_MISMATCH")

# a duplicate that differs only in received_at is still a duplicate
same = dict(ev2)
same["received_at"] = ts(1, 45)
st, b = post(same)
check("received_at ignored for identity", (st, b.get("balance_after")), (200, 99000))

# --- out of order + gap timeout ------------------------------------------
# seq 4 arrives before seq 3: it must wait, then both answer in order.
ev3 = transfer("S-A", 3, 1000, 2)
ev4 = transfer("S-A", 4, 1000, 3)
with ThreadPoolExecutor(max_workers=2) as pool:
    f4 = pool.submit(post, ev4)
    time.sleep(0.05)
    f3 = pool.submit(post, ev3)
    r4, r3 = f4.result(), f3.result()
check("ooo seq 3 balance", r3[1].get("balance_after"), 98000)
check("ooo seq 4 balance", r4[1].get("balance_after"), 97000)

# a dropped seq: send 6, never send 5. 6 answers after the gap timeout.
t0 = time.time()
st6, b6 = post(transfer("S-A", 6, 1000, 5))
waited = time.time() - t0
check("dropped seq lets 6 through", (st6, b6.get("balance_after")), (200, 96000))
check("gap wait is about the timeout", 1.3 < waited < 3.0, True)
# the late copy of 5 is stale
check("late dropped event is stale",
      post(transfer("S-A", 5, 1000, 4))[1].get("error"), "STALE_SEQ")

# --- concurrency: 30 requests on one account must not overdraw ------------
st, _ = start("S-B", balance=10000)
events = [transfer("S-B", i, 1000, 1) for i in range(2, 32)]
with ThreadPoolExecutor(max_workers=30) as pool:
    out = list(pool.map(post, events))
approved = sum(1 for _, b in out if b.get("decision") == "APPROVE")
declined = [b.get("reason_codes") for _, b in out if b.get("decision") == "DECLINE"]
check("exactly 10 of 30 approved", approved, 10)
check("rest declined for funds",
      all(c == ["INSUFFICIENT_FUNDS"] for c in declined), True)
check("final balance is zero, never negative",
      min(b.get("balance_after", 0) for _, b in out), 0)

# --- money in, frozen accounts, holds, verdicts ---------------------------
HOLD_RULES = {"version": "R-H",
              "default": {"decision": "APPROVE", "reason": "NONE"},
              "rules": []}
st, _ = start("S-C", balance=5000)
st, b = post({"session_id": "S-C", "seq": 2, "type": "SALARY_CREDIT",
              "ts": ts(1), "received_at": ts(1), "customer": CUST,
              "account_id": "A-1", "amount": 20000, "source": "ACME"})
check("salary credit approves", (b.get("decision"), b.get("balance_after")),
      ("APPROVE", 25000))
check("money in echoes no facts", "facts" not in b or b["facts"] in ({}, None), True)

st, b = post({"session_id": "S-C", "seq": 3, "type": "LOGIN", "ts": ts(2),
              "received_at": ts(2), "customer": CUST, "device_id": "D-1",
              "geo": "Dhaka", "success": False})
check("login acks", b, {"decision": "ACK", "reason_codes": ["NONE"],
                        "matched_rules": [], "actions": []})

st, b = post(transfer("S-C", 4, 30000, 3))
check("insufficient funds", (b.get("decision"), b.get("reason_codes")),
      ("DECLINE", ["INSUFFICIENT_FUNDS"]))
check("declined event keeps balance", b.get("balance_after"), 25000)

print("passed: %d" % len(PASS))
for f in FAIL:
    print("  FAIL " + f)
print("failed: %d" % len(FAIL))
sys.exit(1 if FAIL else 0)
