"""An odd night, built from real fraud patterns, with hand-derived expectations.

Two nights run concurrently and reuse the same account id (A-1) with different
balances and different rulesets, so any leakage between them shows up. Night A
mixes an account takeover, card testing against analyst capacity, a confirmed
mule payee, an internal transfer, a freeze, insufficient funds and money
arriving into a frozen account. Deliveries are also reordered and duplicated.

Every expectation below is derived from the spec, not from this service's
output.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"
GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")

RULES_A = {
    "version": "ODD-1",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {"id": "R-MULE-01", "priority": 10, "enabled": True,
         "text": "If the payee has been confirmed as a fraudster by the bank's "
                 "analysts, decline it as mule activity, freeze the account, "
                 "and don't check any further rules."},
        {"id": "R-ATO-01", "priority": 20, "enabled": True,
         "text": "If the customer's SIM was swapped 60 minutes ago or less, "
                 "and it's a transfer to a payee they have never paid before, "
                 "decline it as an account takeover, freeze the account, and "
                 "keep checking the rest."},
        {"id": "R-CARD-01", "priority": 30, "enabled": True,
         "text": "If the number of card payments of at most 100 on the same "
                 "card in the 10 minutes before this one is 3 or more, hold it "
                 "for the analysts as card testing, and keep checking the rest."},
        {"id": "R-SCAM-01", "priority": 40, "enabled": True,
         "text": "If the customer is an elderly customer, and the memo "
                 "contains any of these, ignoring case: \"lottery\", \"prize\", "
                 "hold it for the analysts as a social engineering scam, and "
                 "keep checking the rest."},
        # Matches every money-out event with the weakest decision: it must
        # never override a stricter rule.
        {"id": "R-OK-99", "priority": 50, "enabled": True,
         "text": "If the amount is 1 Taka or more, approve it with no fraud "
                 "reason, and keep checking the rest."},
        # Disabled: its facts must never be echoed.
        {"id": "R-OFF-01", "priority": 60, "enabled": False,
         "text": "If the hour shown by a clock in Dhaka is 23 or more, decline "
                 "it as mule activity, and keep checking the rest."},
    ],
}

RULES_B = {
    "version": "ODD-2",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {"id": "R-DORM-01", "priority": 10, "enabled": True,
         "text": "If the amount is 500 Taka or more, decline it as a dormant "
                 "reactivation, and keep checking the rest."},
    ],
}

ELDER = {"id": "C-1", "segment": "ELDERLY", "age_band": "60+",
         "account_age_days": 4000, "last_active_days": 400,
         "avg_monthly_out": 20000, "home_geo": "Dhaka"}
SAL = {"id": "C-2", "segment": "SALARIED", "age_band": "26-35",
       "account_age_days": 900, "last_active_days": 1,
       "avg_monthly_out": 40000, "home_geo": "Dhaka"}
BIZ = {"id": "C-3", "segment": "BUSINESS", "age_band": "36-45",
       "account_age_days": 2000, "last_active_days": 2,
       "avg_monthly_out": 60000, "home_geo": "Dhaka"}
GEN = {"id": "C-9", "segment": "GENERAL", "age_band": "46-59",
       "account_age_days": 50, "last_active_days": 700,
       "avg_monthly_out": 1000, "home_geo": "Khulna"}


def T(h, m):
    return "2026-12-10T%02d:%02d:00+06:00" % (h, m)


def ev(sid, seq, etype, h, m, **kw):
    e = {"session_id": sid, "seq": seq, "type": etype,
         "ts": T(h, m), "received_at": T(h, m)}
    e.update(kw)
    return e


def cp(acct, first_seen=None):
    return {"account_id": acct, "bank": "Eastern Bank", "name": "Rakib Traders",
            "first_seen": first_seen}


MERCH = {"id": "M-1", "category": "GROCERY", "country": "BD"}

# facts echoed by night A's enabled rules, in evaluation order
def F(fraud, sim, new, small):
    return {"counterparty.confirmed_fraud": fraud, "f.mins_since_sim_swap": sim,
            "counterparty.is_new": new, "f.small_card_10m": small}


ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [],
       "actions": []}
# A fresh session id per run: reusing one would hit the stored responses of a
# previous run, and that night's already-compiled ruleset.
RUN = os.environ.get("NW_RUN_ID") or str(int(time.time()))
A = "S-ODD-A-" + RUN
B = "S-ODD-B-" + RUN

CFG_A = {"night_start": T(22, 0), "night_end": "2026-12-11T04:00:00+06:00",
         "hold_capacity_per_hour": 1, "gap_timeout_ms": 1500,
         "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                      {"account_id": "A-2", "customer_id": "C-2", "balance": 5000},
                      {"account_id": "A-3", "customer_id": "C-3", "balance": 50000}],
         "rules": RULES_A}
# Same account id, different balance and ruleset: proves night isolation.
CFG_B = {"night_start": T(22, 0), "night_end": "2026-12-11T04:00:00+06:00",
         "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
         "accounts": [{"account_id": "A-1", "customer_id": "C-9", "balance": 777}],
         "rules": RULES_B}

# (label, event, expected status, expected body subset)
PLAN = [
 ("A1  session start", ev(A, 1, "SESSION_START", 22, 0, config=CFG_A), 200, ACK),
 ("A2  failed login", ev(A, 2, "LOGIN", 22, 1, customer=ELDER, device_id="D-1",
                         geo="Dhaka", success=False), 200, ACK),
 ("A3  SIM swap", ev(A, 3, "SIM_SWAP", 22, 5, customer=ELDER), 200, ACK),

 # Three rules match: DECLINE+freeze, HOLD, APPROVE. Strictest wins, and
 # reason_codes carries only the DECLINE rule's reason.
 ("A4  ATO: sim swap + new payee + scam memo",
  ev(A, 4, "TRANSFER", 22, 10, customer=ELDER, account_id="A-1", amount=20000,
     rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=cp("X-77"),
     memo="you won a PRIZE sir"), 200,
  {"decision": "DECLINE", "reason_codes": ["ACCOUNT_TAKEOVER"],
   "matched_rules": ["R-ATO-01", "R-SCAM-01", "R-OK-99"],
   "actions": [{"type": "FREEZE", "account_id": "A-1"}],
   "balance_after": 100000, "facts": F(False, 5, True, None)}),

 ("A5  frozen account declines at step 2",
  ev(A, 5, "TRANSFER", 22, 12, customer=ELDER, account_id="A-1", amount=5000,
     rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=cp("X-88")), 200,
  {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"],
   "matched_rules": [], "actions": [], "balance_after": 100000}),

 ("A6  salary still credits a frozen account",
  ev(A, 6, "SALARY_CREDIT", 22, 13, customer=ELDER, account_id="A-1",
     amount=30000, source="ACME Ltd"), 200,
  {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
   "actions": [], "balance_after": 130000}),

 ("A7  card 1 of 5", ev(A, 7, "CARD_TXN", 22, 20, customer=SAL, account_id="A-2",
   amount=50, card_id="CD-9", merchant=MERCH, entry_mode="ONLINE"), 200,
  {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": ["R-OK-99"],
   "actions": [], "balance_after": 4950, "facts": F(None, None, None, 0)}),
 ("A8  card 2 of 5", ev(A, 8, "CARD_TXN", 22, 21, customer=SAL, account_id="A-2",
   amount=50, card_id="CD-9", merchant=MERCH, entry_mode="ONLINE"), 200,
  {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": ["R-OK-99"],
   "actions": [], "balance_after": 4900, "facts": F(None, None, None, 1)}),
 ("A9  card 3 of 5", ev(A, 9, "CARD_TXN", 22, 22, customer=SAL, account_id="A-2",
   amount=50, card_id="CD-9", merchant=MERCH, entry_mode="ONLINE"), 200,
  {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": ["R-OK-99"],
   "actions": [], "balance_after": 4850, "facts": F(None, None, None, 2)}),

 # Card testing trips, and the hour's single analyst slot is taken.
 ("A10 card testing HOLD takes the only slot",
  ev(A, 10, "CARD_TXN", 22, 23, customer=SAL, account_id="A-2", amount=50,
     card_id="CD-9", merchant=MERCH, entry_mode="ONLINE"), 200,
  {"decision": "HOLD", "reason_codes": ["CARD_TESTING"],
   "matched_rules": ["R-CARD-01", "R-OK-99"], "actions": [],
   "balance_after": 4800, "facts": F(None, None, None, 3)}),

 # Capacity gone: HOLD becomes APPROVE, matched_rules unchanged.
 ("A11 capacity exhausted -> APPROVE",
  ev(A, 11, "CARD_TXN", 22, 24, customer=SAL, account_id="A-2", amount=50,
     card_id="CD-9", merchant=MERCH, entry_mode="ONLINE"), 200,
  {"decision": "APPROVE", "reason_codes": ["HOLD_CAPACITY_EXCEEDED"],
   "matched_rules": ["R-CARD-01", "R-OK-99"], "actions": [],
   "balance_after": 4750, "facts": F(None, None, None, 4)}),

 ("A12 FRAUD verdict releases the hold",
  ev(A, 12, "ANALYST_VERDICT", 22, 30, ref_seq=10, verdict="FRAUD"), 200, ACK),

 ("A13 transfer to a payee later confirmed fraud",
  ev(A, 13, "TRANSFER", 22, 35, customer=BIZ, account_id="A-3", amount=1000,
     rail="BEFTN", device_id="D-3", geo="Dhaka", counterparty=cp("X-55")), 200,
  {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": ["R-OK-99"],
   "actions": [], "balance_after": 49000, "facts": F(False, None, True, None)}),

 # Verdict on an APPROVED transfer moves no money, but still marks the payee.
 ("A14 FRAUD verdict on an approved transfer marks the payee",
  ev(A, 14, "ANALYST_VERDICT", 22, 36, ref_seq=13, verdict="FRAUD"), 200, ACK),

 ("A15 confirmed mule payee -> DECLINE + freeze, stop",
  ev(A, 15, "TRANSFER", 22, 40, customer=BIZ, account_id="A-3", amount=2000,
     rail="BEFTN", device_id="D-3", geo="Dhaka", counterparty=cp("X-55")), 200,
  {"decision": "DECLINE", "reason_codes": ["MULE_ACTIVITY"],
   "matched_rules": ["R-MULE-01"],
   "actions": [{"type": "FREEZE", "account_id": "A-3"}],
   "balance_after": 49000, "facts": F(True, None, True, None)}),

 ("A16 INTERNAL transfer credits the receiver",
  ev(A, 16, "TRANSFER", 22, 45, customer=SAL, account_id="A-2", amount=100,
     rail="INTERNAL", device_id="D-2", geo="Dhaka", counterparty=cp("A-3")), 200,
  {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": ["R-OK-99"],
   "actions": [], "balance_after": 4700, "facts": F(False, None, True, None)}),

 ("A17 insufficient funds",
  ev(A, 17, "MFS_CASHOUT", 22, 50, customer=SAL, account_id="A-2", amount=10000,
     agent_id="AG-1", geo="Dhaka"), 200,
  {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"],
   "matched_rules": [], "actions": [], "balance_after": 4700}),

 ("A18 session end", ev(A, 18, "SESSION_END", 23, 0), 200, ACK),
]

# Night B: same account id, its own balance and ruleset.
PLAN_B = [
 ("B1  session start", ev(B, 1, "SESSION_START", 22, 0, config=CFG_B), 200, ACK),
 ("B2  isolation: A-1 here has 777, own rule fires",
  ev(B, 2, "TRANSFER", 22, 5, customer=GEN, account_id="A-1", amount=600,
     rail="NPSB", device_id="D-9", geo="Khulna", counterparty=cp("X-1")), 200,
  {"decision": "DECLINE", "reason_codes": ["DORMANT_REACTIVATION"],
   "matched_rules": ["R-DORM-01"], "actions": [], "balance_after": 777,
   "facts": {}}),
 ("B3  below the threshold -> ruleset default",
  ev(B, 3, "TRANSFER", 22, 6, customer=GEN, account_id="A-1", amount=100,
     rail="NPSB", device_id="D-9", geo="Khulna", counterparty=cp("X-1")), 200,
  {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
   "actions": [], "balance_after": 677, "facts": {}}),
 ("B4  session end", ev(B, 4, "SESSION_END", 23, 0), 200, ACK),
]


def post(event):
    body = json.dumps(event).encode()
    req = urllib.request.Request(BASE + "/decide", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            out = (r.status, json.loads(r.read()))
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            out = (e.code, json.loads(raw))
        except Exception:
            out = (e.code, {"_raw": raw.decode("utf-8", "replace")})
    return out, (time.perf_counter() - t) * 1000


def diff(want_status, want, got_status, got):
    bad = []
    if got_status != want_status:
        return ["status %s != %s (%s)" % (got_status, want_status, got)]
    if "error" in want:
        if got.get("error") != want["error"]:
            bad.append("error %r != %r" % (got.get("error"), want["error"]))
        return bad
    for f in GRADED:
        if f in want and got.get(f) != want[f]:
            bad.append("%s: want %r got %r" % (f, want[f], got.get(f)))
    if "facts" in want:
        gf = got.get("facts") or {}
        for k, v in want["facts"].items():
            if gf.get(k, "<absent>") != v:
                bad.append("facts.%s: want %r got %r" % (k, v, gf.get(k, "<absent>")))
        for k in gf:
            if k not in want["facts"]:
                bad.append("facts.%s unexpected (%r)" % (k, gf[k]))
    return bad


def main():
    results = {}
    times = []

    # Night A seq 1 first and alone, then the rest with seq 9 jumping ahead of
    # seq 8 (an out-of-order wave), while night B runs concurrently.
    (st, body), ms = post(PLAN[0][1]); results["A1  session start"] = (st, body)
    times.append(ms)
    (st, body), ms = post(PLAN_B[0][1]); results["B1  session start"] = (st, body)
    times.append(ms)

    def fire(item, delay=0.0):
        if delay:
            time.sleep(delay)
        label, event, _, _ = item
        (s, b), t = post(event)
        return label, (s, b), t

    rest_a = PLAN[1:]
    rest_b = PLAN_B[1:]
    jobs = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for item in rest_a:
            seq = item[1]["seq"]
            if seq == 8:
                jobs.append(pool.submit(fire, item, 0.06))   # arrives after 9
            elif seq == 9:
                jobs.append(pool.submit(fire, item, 0.0))
            else:
                # everything else in order, but B interleaved
                label, res, t = fire(item)
                results[label] = res
                times.append(t)
                if seq == 2 and rest_b:
                    for bitem in rest_b:
                        lb, rb, tb = fire(bitem)
                        results[lb] = rb
                        times.append(tb)
                    rest_b = []
        for j in jobs:
            label, res, t = j.result()
            results[label] = res
            times.append(t)

    # Extra deliveries: a duplicate whose received_at differs, and a payload
    # mismatch on a seq already answered.
    dup = json.loads(json.dumps(PLAN[6][1]))      # A7
    dup["received_at"] = T(22, 59)
    (dst, dbody), dms = post(dup); times.append(dms)
    mism = json.loads(json.dumps(PLAN[6][1]))
    mism["amount"] = 999
    (mst, mbody), mms = post(mism); times.append(mms)

    rows = []
    for label, event, want_status, want in PLAN + PLAN_B:
        got_status, got = results[label]
        rows.append((label, diff(want_status, want, got_status, got)))

    extra = [
        ("X1  duplicate (received_at differs) replays A7",
         diff(200, {"decision": "APPROVE", "reason_codes": ["NONE"],
                    "matched_rules": ["R-OK-99"], "balance_after": 4950},
              dst, dbody)),
        ("X2  same seq, different payload -> 409",
         diff(409, {"error": "PAYLOAD_MISMATCH"}, mst, mbody)),
    ]

    fails = 0
    for label, bad in rows + extra:
        if bad:
            fails += 1
            print("FAIL  %s" % label)
            for b in bad:
                print("        " + b)
        else:
            print("ok    %s" % label)

    times.sort()
    print("\n%d/%d checks passed" % (len(rows) + len(extra) - fails,
                                     len(rows) + len(extra)))
    print("latency: median %.0f ms | p95 %.0f ms | max %.0f ms | n=%d"
          % (times[len(times)//2], times[int(len(times)*0.95)], times[-1], len(times)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
