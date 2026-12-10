"""Built-in facts: applicability, Dhaka normalisation and arithmetic."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from app.features import compute_builtin, compute_feature
from app.rules.keywords import MISSING
from app.session import Night, parse_ts

PASS, FAIL = [], []


def check(label, got, want):
    (PASS if got == want else FAIL).append(
        label if got == want else "%s: want %r got %r" % (label, want, got))


CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 900, "last_active_days": 3,
        "avg_monthly_out": 30000, "home_geo": "Dhaka"}

CFG = {"night_start": "2026-12-10T22:00:00+06:00",
       "night_end": "2026-12-11T04:00:00+06:00",
       "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000}]}


def ann(e):
    d = parse_ts(e["ts"])
    e["_dt"], e["_ts"] = d, d.timestamp()
    return e


def transfer(ts="2026-12-10T22:30:00+06:00", amount=15000, geo="Dhaka",
             first_seen=None, cp="X-1", memo=None):
    e = {"session_id": "S", "seq": 9, "type": "TRANSFER", "ts": ts,
         "received_at": ts, "customer": CUST, "account_id": "A-1",
         "amount": amount, "rail": "NPSB", "device_id": "D-1", "geo": geo,
         "counterparty": {"account_id": cp, "bank": "B", "name": "N",
                          "first_seen": first_seen}}
    if memo is not None:
        e["memo"] = memo
    return ann(e)


def card(ts="2026-12-10T22:30:00+06:00", amount=500):
    return ann({"session_id": "S", "seq": 9, "type": "CARD_TXN", "ts": ts,
                "received_at": ts, "customer": CUST, "account_id": "A-1",
                "amount": amount, "card_id": "CD-1", "entry_mode": "POS",
                "merchant": {"id": "M", "category": "GROCERY", "country": "BD"}})


def login(ts="2026-12-10T22:30:00+06:00"):
    return ann({"session_id": "S", "seq": 9, "type": "LOGIN", "ts": ts,
                "received_at": ts, "customer": CUST, "device_id": "D-1",
                "geo": "Sylhet", "success": True})


def salary(ts="2026-12-10T22:30:00+06:00"):
    return ann({"session_id": "S", "seq": 9, "type": "SALARY_CREDIT", "ts": ts,
                "received_at": ts, "customer": CUST, "account_id": "A-1",
                "amount": 1000, "source": "ACME"})


night = Night("S", CFG)

# --- applicability: money-out only -------------------------------------------
check("account.balance on a transfer", compute_builtin("account.balance", transfer(), night), 80000)
check("account.balance missing on a login",
      compute_builtin("account.balance", login(), night), MISSING)
check("account.balance missing on money in",
      compute_builtin("account.balance", salary(), night), MISSING)
check("txn.hour missing on a login",
      compute_builtin("txn.hour", login(), night), MISSING)
check("txn.amount_pct missing on money in",
      compute_builtin("txn.amount_pct_of_monthly_avg", salary(), night), MISSING)

# --- Dhaka clock and calendar ------------------------------------------------
check("txn.hour reads the Dhaka clock",
      compute_builtin("txn.hour", transfer(ts="2026-12-10T23:30:00+06:00"), night), 23)
check("txn.hour normalises a non-Dhaka offset to Dhaka",
      compute_builtin("txn.hour", transfer(ts="2026-12-10T18:30:00+00:00"), night), 0)
check("txn.hour agrees with the hold-capacity hour",
      night.hold_hour(transfer(ts="2026-12-10T18:30:00+00:00")), 0)
check("first_seen_days counted on a Dhaka calendar",
      compute_builtin("counterparty.first_seen_days",
                      transfer(ts="2026-12-11T00:30:00+06:00",
                               first_seen="2026-12-01"), night), 10)
check("first_seen_days is offset-independent",
      compute_builtin("counterparty.first_seen_days",
                      transfer(ts="2026-12-10T18:30:00+00:00",
                               first_seen="2026-12-01"), night), 10)

# --- geo and percentage arithmetic ------------------------------------------
check("geo_is_home true at home",
      compute_builtin("txn.geo_is_home", transfer(geo="Dhaka"), night), True)
check("geo_is_home false away, case-sensitively",
      compute_builtin("txn.geo_is_home", transfer(geo="dhaka"), night), False)
check("geo_is_home missing where there is no geo",
      compute_builtin("txn.geo_is_home", card(), night), MISSING)
check("amount_pct floors",
      compute_builtin("txn.amount_pct_of_monthly_avg",
                      transfer(amount=15000), night), 50)
check("amount_pct floors a fraction",
      compute_builtin("txn.amount_pct_of_monthly_avg",
                      transfer(amount=15100), night), 50)

zero = dict(CUST, avg_monthly_out=0)
e = transfer(amount=7)
e["customer"] = zero
check("amount_pct divides by max(1, avg) when the average is 0",
      compute_builtin("txn.amount_pct_of_monthly_avg", e, night), 700)

# --- counterparty facts are transfer-only -----------------------------------
check("is_new true when never paid",
      compute_builtin("counterparty.is_new", transfer(first_seen=None), night), True)
check("is_new false once paid before",
      compute_builtin("counterparty.is_new",
                      transfer(first_seen="2026-11-01"), night), False)
check("is_new missing on a card payment",
      compute_builtin("counterparty.is_new", card(), night), MISSING)
check("first_seen_days missing when never paid",
      compute_builtin("counterparty.first_seen_days",
                      transfer(first_seen=None), night), MISSING)
check("confirmed_fraud false before any verdict",
      compute_builtin("counterparty.confirmed_fraud", transfer(cp="X-9"), night), False)
night.confirmed_fraud.add("X-9")
check("confirmed_fraud true after a FRAUD verdict",
      compute_builtin("counterparty.confirmed_fraud", transfer(cp="X-9"), night), True)
check("confirmed_fraud missing on a card payment",
      compute_builtin("counterparty.confirmed_fraud", card(), night), MISSING)

# --- minutes since this payee was added as a beneficiary --------------------
check("mins_since_beneficiary_add missing with no add",
      compute_builtin("counterparty.mins_since_beneficiary_add",
                      transfer(cp="X-5"), night), MISSING)
night.history.append(ann({"session_id": "S", "seq": 3, "type": "BENEFICIARY_ADD",
                          "ts": "2026-12-10T22:00:00+06:00",
                          "received_at": "2026-12-10T22:00:00+06:00",
                          "customer": CUST,
                          "beneficiary": {"account_id": "X-5", "bank": "B",
                                          "name": "N"}}))
check("mins_since_beneficiary_add floors whole minutes",
      compute_builtin("counterparty.mins_since_beneficiary_add",
                      transfer(ts="2026-12-10T22:30:00+06:00", cp="X-5"), night), 30)
check("mins_since_beneficiary_add ignores a different payee",
      compute_builtin("counterparty.mins_since_beneficiary_add",
                      transfer(cp="X-6"), night), MISSING)

# --- a feature whose key the current event lacks is missing, not zero -------
check("card feature is missing on an event with no card",
      compute_feature("f.card_count_10m", transfer(), night.history), MISSING)
check("card feature is 0 when the card has no earlier payments",
      compute_feature("f.card_count_10m", card(), night.history), 0)

print("passed: %d" % len(PASS))
for f in FAIL:
    print("  FAIL " + f)
print("failed: %d" % len(FAIL))
sys.exit(1 if FAIL else 0)
