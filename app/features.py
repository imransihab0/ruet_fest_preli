"""Feature and built-in fact computation (Rule Language sections 1.5-1.6).

History is every valid, non-duplicate event already processed in this night, in
seq order, whatever decision it got. A past event counts only if it matches the
current event at the feature's key; if the current event has no value at that
key the feature is **missing**, not zero.
"""
import math

from .rules.keywords import EVENT_FIELDS, FEATURES, MISSING, MONEY_IN, OUT4
from .rules.ops import absent, apply_op
from .session import DHAKA

# key name -> dotted path on the event
KEY_PATHS = {
    "account_id": ("account_id",),
    "customer_id": ("customer", "id"),
    "card_id": ("card_id",),
    "device_id": ("device_id",),
    "cp_account_id": ("counterparty", "account_id"),
}

FIELD_PATHS = {
    "amount": ("amount",),
    "agent_id": ("agent_id",),
    "account_id": ("account_id",),
    "device_id": ("device_id",),
    "customer_id": ("customer", "id"),
    "card_id": ("card_id",),
    "memo": ("memo",),
    "method": ("method",),
    "new_device_id": ("new_device_id",),
    "success": ("success",),
    "counterparty.first_seen": ("counterparty", "first_seen"),
}


def dig(obj, path):
    """Read a dotted path. Returns MISSING when absent or null."""
    cur = obj
    for part in path:
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def event_fact(event, keyword):
    """Resolve an ``event.<path>`` keyword against the current event."""
    return dig(event, tuple(keyword.split(".")[1:]))


def _distinct(v):
    """Values of different types differ, so tag each value with its type."""
    return (type(v).__name__, v)


def _passes_filter(ev, filt):
    if filt is None:
        return True
    field, op, value = filt
    return apply_op(op, dig(ev, FIELD_PATHS[field]), value)


def compute_feature(name, event, hist):
    """Compute one f.* feature for ``event`` given this night's history."""
    spec = FEATURES[name]
    key_path = KEY_PATHS[spec["key"]]

    cur_key = dig(event, key_path)
    if absent(cur_key):
        # "If the current event has no value there, the feature is missing."
        return MISSING

    t = event["_ts"]
    window = spec["window"]
    lo = t - window * 60 if window is not None else None

    pool = []
    for ev in hist:
        if ev["type"] not in spec["types"]:
            continue
        k = dig(ev, key_path)
        if absent(k) or _distinct(k) != _distinct(cur_key):
            continue
        if lo is not None and not (lo <= ev["_ts"] <= t):
            continue
        if not _passes_filter(ev, spec["filter"]):
            continue
        pool.append(ev)

    metric = spec["metric"]

    if metric in ("mins_since", "last"):
        if not pool:
            return spec["default"]
        latest = pool[-1]          # history is in seq order
        if metric == "mins_since":
            return int(math.floor((t - latest["_ts"]) / 60))
        return dig(latest, FIELD_PATHS[spec["field"]])

    if spec["inc"] and event["type"] in spec["types"] and _passes_filter(event, spec["filter"]):
        pool.append(event)

    if metric == "count":
        return len(pool)

    fpath = FIELD_PATHS[spec["field"]]
    vals = [dig(ev, fpath) for ev in pool]

    if metric == "nunique":
        return len({_distinct(v) for v in vals if not absent(v)})

    nums = [v for v in vals if not absent(v) and not isinstance(v, bool)
            and isinstance(v, (int, float))]
    if metric == "sum":
        return sum(nums)          # events without an amount are skipped
    if metric == "max":
        return max(nums) if nums else spec["default"]
    return MISSING


def compute_builtin(name, event, night):
    """Compute one built-in fact (account.* / txn.* / counterparty.*)."""
    etype = event["type"]
    money_out = etype in OUT4
    money_in = etype in MONEY_IN

    if name == "account.balance":
        if not money_out:
            return MISSING
        acct = night.accounts.get(event.get("account_id"))
        return acct.available if acct else MISSING

    if name == "txn.hour":
        if not money_out:
            return MISSING
        # "The hour a clock in Dhaka showed", so normalise rather than trust
        # the timestamp's own offset - and stay consistent with the Dhaka hour
        # that analyst hold capacity is counted in.
        return event["_dt"].astimezone(DHAKA).hour

    if name == "txn.geo_is_home":
        if not money_out:
            return MISSING
        geo = dig(event, ("geo",))
        if absent(geo):
            return MISSING
        return geo == dig(event, ("customer", "home_geo"))

    if name == "txn.amount_pct_of_monthly_avg":
        if not money_out:
            return MISSING
        amt = dig(event, ("amount",))
        avg = dig(event, ("customer", "avg_monthly_out"))
        if absent(amt):
            return MISSING
        avg = 0 if absent(avg) else avg
        return int(math.floor(amt * 100 / max(1, avg)))

    # counterparty.* facts are TRANSFER-only
    if etype != "TRANSFER":
        return MISSING

    if name == "counterparty.is_new":
        if "counterparty" not in event or not isinstance(event["counterparty"], dict):
            return MISSING
        return event["counterparty"].get("first_seen") is None

    if name == "counterparty.first_seen_days":
        fs = dig(event, ("counterparty", "first_seen"))
        if absent(fs):
            return MISSING
        try:
            y, m, d = (int(x) for x in str(fs).split("-"))
        except Exception:
            return MISSING
        import datetime
        # "counted on a calendar in Dhaka"
        today = event["_dt"].astimezone(DHAKA).date()
        return (today - datetime.date(y, m, d)).days

    if name == "counterparty.confirmed_fraud":
        cp = dig(event, ("counterparty", "account_id"))
        if absent(cp):
            return MISSING
        return cp in night.confirmed_fraud

    if name == "counterparty.mins_since_beneficiary_add":
        cp = dig(event, ("counterparty", "account_id"))
        if absent(cp):
            return MISSING
        cust = dig(event, ("customer", "id"))
        t = event["_ts"]
        latest = None
        for ev in night.history:
            if ev["type"] != "BENEFICIARY_ADD":
                continue
            if dig(ev, ("customer", "id")) != cust:
                continue
            if dig(ev, ("beneficiary", "account_id")) != cp:
                continue
            latest = ev
        if latest is None:
            return MISSING
        return int(math.floor((t - latest["_ts"]) / 60))

    return MISSING


def resolve(keyword, event, night):
    """Resolve any keyword to its value, or MISSING if undefined here."""
    if keyword in FEATURES:
        return compute_feature(keyword, event, night.history)
    if keyword.startswith("event."):
        # Anything the keyword table does not define counts as missing.
        if keyword not in EVENT_FIELDS:
            return MISSING
        return event_fact(event, keyword)
    return compute_builtin(keyword, event, night)
