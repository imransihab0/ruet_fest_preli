"""The keyword table (Rule Language section 2), as data.

Every feature is declared once here. The same declaration drives both feature
computation (app/features.py) and keyword retrieval for the compiler
(app/rules/retrieve.py), so the two can never drift apart.
"""

MISSING = object()

OUT4 = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
MONEY_IN = ("SALARY_CREDIT", "REMITTANCE_IN")

EVENT_TYPES = (
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN",
    "DEVICE_CHANGE", "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET",
    "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT", "SESSION_END",
    "SESSION_START", "SIM_SWAP", "TRANSFER",
)

# --- event.* keywords the table defines -------------------------------------
EVENT_FIELDS = (
    "event.type", "event.amount", "event.account_id",
    "event.customer.id", "event.customer.segment", "event.customer.age_band",
    "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo",
    "event.geo", "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank",
    "event.counterparty.name", "event.counterparty.first_seen",
    "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country",
    "event.entry_mode", "event.biller_category",
    "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method",
    "event.beneficiary.account_id", "event.beneficiary.bank",
    "event.beneficiary.name", "event.ref_seq", "event.verdict",
)

BUILTIN_FACTS = (
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
)

# --- feature declarations ----------------------------------------------------
# metric: count | sum | max | nunique | mins_since | last
# key:    which field of the current event a past event must match on
# filter: (field, op, value) a past event must satisfy
# inc:    whether the current event itself can count
# field:  the field read by sum / max / nunique / last


def _f(metric, types, key, window=None, inc=False, field=None, filt=None,
       default=0, says=""):
    return {
        "metric": metric, "types": tuple(types), "key": key, "window": window,
        "inc": inc, "field": field, "filter": filt, "default": default,
        "says": says,
    }


FEATURES = {
    "f.agents_90m": _f("nunique", ("MFS_CASHOUT",), "account_id", 90, True,
                       field="agent_id", says="number of different MFS agents who paid out cash-outs from the same account in the 90 minutes before this one, counting this one"),
    "f.bills_20m": _f("count", ("BILL_PAY",), "account_id", 20, False,
                      says="number of bill payments from the same account in the 20 minutes before this one"),
    "f.card_30m": _f("count", ("CARD_TXN",), "card_id", 30, False,
                     says="number of card payments on the same card in the 30 minutes before this one"),
    "f.card_cnt_5m": _f("count", ("CARD_TXN",), "card_id", 5, False,
                        says="number of card payments on the same card in the 5 minutes before this one"),
    "f.card_count_10m": _f("count", ("CARD_TXN",), "card_id", 10, False,
                           says="number of card payments on the same card in the 10 minutes before this one"),
    "f.card_max_120m": _f("max", ("CARD_TXN",), "card_id", 120, True,
                          field="amount", default=MISSING,
                          says="largest amount among card payments on the same card in the 120 minutes before this one, counting this one"),
    "f.card_max_30m": _f("max", ("CARD_TXN",), "card_id", 30, False,
                         field="amount", default=MISSING,
                         says="largest amount among card payments on the same card in the 30 minutes before this one"),
    "f.card_txn_15m": _f("count", ("CARD_TXN",), "card_id", 15, False,
                         says="number of card payments on the same card in the 15 minutes before this one"),
    "f.cash_count_60m": _f("count", ("MFS_CASHOUT",), "customer_id", 60, False,
                           says="number of MFS cash-outs by the same customer in the 60 minutes before this one"),
    "f.cash_max_45m": _f("max", ("MFS_CASHOUT",), "account_id", 45, False,
                         field="amount", default=MISSING,
                         says="largest amount among MFS cash-outs from the same account in the 45 minutes before this one"),
    "f.cashouts_10m": _f("count", ("MFS_CASHOUT",), "account_id", 10, False,
                         says="number of MFS cash-outs from the same account in the 10 minutes before this one"),
    "f.cp_senders_30m": _f("nunique", ("TRANSFER",), "cp_account_id", 30, True,
                           field="account_id",
                           says="number of different accounts that sent transfers to the same payee account in the 30 minutes before this one, counting this one"),
    "f.cust_amt_60m": _f("sum", ("TRANSFER", "LOGIN"), "customer_id", 60, False,
                         field="amount",
                         says="total amount of transfers or logins by the same customer in the 60 minutes before this one"),
    "f.dev_big_60m": _f("count", ("TRANSFER", "MFS_CASHOUT"), "device_id", 60, False,
                        filt=("amount", "gte", 10000),
                        says="number of transfers or MFS cash-outs of at least 10000 from the same device in the 60 minutes before this one"),
    "f.dev_fail_30m": _f("count", ("LOGIN",), "device_id", 30, False,
                         filt=("success", "eq", False),
                         says="number of failed logins from the same device in the 30 minutes before this one"),
    "f.dev_people_60m": _f("nunique", ("LOGIN", "TRANSFER"), "device_id", 60, False,
                           field="customer_id",
                           says="number of different customers who logged in or transferred from the same device in the 60 minutes before this one"),
    "f.devices_60m": _f("nunique", ("LOGIN",), "customer_id", 60, False,
                        field="device_id",
                        says="number of different devices the same customer logged in from in the 60 minutes before this one"),
    "f.failed_25m": _f("count", ("LOGIN",), "customer_id", 25, False,
                       filt=("success", "eq", False),
                       says="number of failed logins by the same customer in the 25 minutes before this one"),
    "f.last_memo": _f("last", ("TRANSFER",), "account_id", None, False,
                      field="memo", default=MISSING,
                      says="the memo written on the latest earlier transfer from the same account"),
    "f.last_out_memo": _f("last", ("TRANSFER", "MFS_CASHOUT"), "account_id", None, False,
                          field="memo", default=MISSING,
                          says="the memo written on the latest earlier transfer or MFS cash-out from the same account"),
    "f.last_reset_method": _f("last", ("PASSWORD_RESET",), "customer_id", None, False,
                              field="method", default=MISSING,
                              says="the method of the latest earlier password reset by the same customer"),
    "f.mins_since_device_change": _f("mins_since", ("DEVICE_CHANGE",), "customer_id",
                                     default=MISSING,
                                     says="minutes since the same customer last changed device"),
    "f.mins_since_fail": _f("mins_since", ("LOGIN",), "customer_id",
                            filt=("success", "eq", False), default=MISSING,
                            says="minutes since the same customer last failed to log in"),
    "f.mins_since_login": _f("mins_since", ("LOGIN",), "customer_id",
                             filt=("success", "eq", True), default=MISSING,
                             says="minutes since the same customer last logged in successfully"),
    "f.mins_since_out": _f("mins_since", OUT4, "account_id", default=MISSING,
                           says="minutes since the last outgoing payment (transfer, MFS cash-out, card payment or bill payment) from the same account"),
    "f.mins_since_reset": _f("mins_since", ("PASSWORD_RESET",), "customer_id",
                             default=MISSING,
                             says="minutes since the same customer's password was last reset"),
    "f.mins_since_sim_swap": _f("mins_since", ("SIM_SWAP",), "customer_id",
                                default=MISSING,
                                says="minutes since the same customer's SIM was last swapped"),
    "f.new_device": _f("last", ("DEVICE_CHANGE",), "customer_id", None, False,
                       field="new_device_id", default=MISSING,
                       says="the device the same customer moved to on their latest earlier device change"),
    "f.out_cnt_60m": _f("count", OUT4, "account_id", 60, False,
                        says="number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 60 minutes before this one"),
    "f.out_new_sum_90m": _f("sum", ("TRANSFER",), "account_id", 90, False,
                            field="amount", filt=("counterparty.first_seen", "is_missing", None),
                            says="total amount of transfers from the same account to payees never paid before, in the 90 minutes before this one"),
    "f.out_sum_30m_inc": _f("sum", OUT4, "account_id", 30, True, field="amount",
                            says="total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this one, counting this one"),
    "f.payers_60m": _f("nunique", ("TRANSFER",), "cp_account_id", 60, False,
                       field="account_id",
                       says="number of different accounts that sent transfers to the same payee account in the 60 minutes before this one"),
    "f.senders_15m": _f("nunique", ("TRANSFER",), "cp_account_id", 15, True,
                        field="account_id",
                        says="number of different accounts that sent transfers to the same payee account in the 15 minutes before this one, counting this one"),
    "f.senders_to_cp_60m": _f("nunique", ("TRANSFER",), "cp_account_id", 60, True,
                              field="account_id",
                              says="number of different accounts that sent transfers to the same payee account in the 60 minutes before this one, counting this one"),
    "f.small_card_10m": _f("count", ("CARD_TXN",), "card_id", 10, False,
                           filt=("amount", "lte", 100),
                           says="number of card payments of at most 100 on the same card in the 10 minutes before this one"),
    "f.tr_max_60m": _f("max", ("TRANSFER",), "account_id", 60, False,
                       field="amount", default=MISSING,
                       says="largest amount among transfers from the same account in the 60 minutes before this one"),
}

# windowed families: one keyword per listed window
for _n in (20, 30, 45, 60):
    FEATURES["f.failed_logins_%dm" % _n] = _f(
        "count", ("LOGIN",), "customer_id", _n, False,
        filt=("success", "eq", False),
        says="number of failed logins by the same customer in the %d minutes before this one" % _n)

for _n in (10, 15, 20, 25, 30):
    FEATURES["f.out_count_%dm" % _n] = _f(
        "count", OUT4, "account_id", _n, False,
        says="number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the %d minutes before this one" % _n)

for _n in (15, 30, 60, 90):
    FEATURES["f.out_sum_%dm" % _n] = _f(
        "sum", OUT4, "account_id", _n, False, field="amount",
        says="total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the %d minutes before this one" % _n)

ALL_FACTS = frozenset(EVENT_FIELDS) | frozenset(BUILTIN_FACTS) | frozenset(FEATURES)

DECISIONS = frozenset(("APPROVE", "HOLD", "DECLINE"))
REASONS = frozenset((
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
))
OPERATORS = frozenset((
    "eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in",
    "contains_any", "is_missing",
))


# --- prose for the non-feature keywords -------------------------------------
# Features carry their own "says" text. Built-in facts and event fields need
# the same so one scorer can rank every keyword in the table.

BUILTIN_SAYS = {
    "account.balance": "what the customer could still spend from the account just before this event, the available balance",
    "txn.hour": "the hour a clock in Dhaka showed when the event happened",
    "txn.geo_is_home": "whether the place where this event was made is exactly the customer's usual city or district",
    "txn.amount_pct_of_monthly_avg": "the amount as a percentage of the customer's average monthly outgoing amount",
    "counterparty.is_new": "whether this is a transfer to a new payee this customer has never paid before",
    "counterparty.first_seen_days": "how many days ago the customer first paid this payee",
    "counterparty.confirmed_fraud": "whether the bank's analysts have confirmed this payee as a fraudster",
    "counterparty.mins_since_beneficiary_add": "full minutes since this customer added this payee as a beneficiary",
}

EVENT_SAYS = {
    "event.type": "the event type",
    "event.amount": "the amount in whole Taka",
    "event.account_id": "the customer's own account at the bank",
    "event.customer.id": "the customer identifier",
    "event.customer.segment": "the customer's segment, a student salaried business elderly expat family or general customer",
    "event.customer.age_band": "the customer's age band, how old the customer is, aged",
    "event.customer.account_age_days": "days since the customer's account was opened",
    "event.customer.last_active_days": "days since the customer was last active before tonight",
    "event.customer.avg_monthly_out": "the customer's average monthly outgoing amount in Taka",
    "event.customer.home_geo": "the customer's usual city or district, their home",
    "event.geo": "the place where this event was made, the city or district",
    "event.device_id": "the device used",
    "event.rail": "the rail the transfer was sent by, NPSB BEFTN RTGS or INTERNAL",
    "event.memo": "the memo, the free text the customer wrote",
    "event.counterparty.account_id": "the payee's account",
    "event.counterparty.bank": "the payee's bank",
    "event.counterparty.name": "the payee's name",
    "event.counterparty.first_seen": "the date this customer first paid this payee",
    "event.agent_id": "the MFS agent who paid the cash out",
    "event.card_id": "the card used",
    "event.merchant.id": "the merchant",
    "event.merchant.category": "what the merchant sells",
    "event.merchant.country": "the merchant's country",
    "event.entry_mode": "how the card was used, online or at a point of sale",
    "event.biller_category": "what kind of bill",
    "event.source": "who paid the salary",
    "event.source_country": "where the remittance came from",
    "event.success": "whether the login worked or failed",
    "event.old_device_id": "the device before the change",
    "event.new_device_id": "the device after the change",
    "event.method": "how the password was reset",
    "event.beneficiary.account_id": "the account saved as a payee",
    "event.beneficiary.bank": "the saved payee's bank",
    "event.beneficiary.name": "the saved payee's name",
    "event.ref_seq": "the seq of the earlier event the verdict is about",
    "event.verdict": "the analysts' verdict, fraud or legit",
}

SAYS = {}
SAYS.update(EVENT_SAYS)
SAYS.update(BUILTIN_SAYS)
for _k, _spec in FEATURES.items():
    SAYS[_k] = _spec["says"]

BOOL_FACTS = frozenset((
    "txn.geo_is_home", "counterparty.is_new", "counterparty.confirmed_fraud",
    "event.success",
))

# published enum values the desk may say in plain words
ENUM_VALUES = {
    "event.rail": ("NPSB", "BEFTN", "RTGS", "INTERNAL"),
    "event.entry_mode": ("ONLINE", "POS"),
    "event.verdict": ("FRAUD", "LEGIT"),
    "event.customer.segment": ("STUDENT", "SALARIED", "BUSINESS", "ELDERLY",
                               "EXPAT_FAMILY", "GENERAL"),
    "event.customer.age_band": ("18-25", "26-35", "36-45", "46-59", "60+"),
    "event.type": EVENT_TYPES,
}
