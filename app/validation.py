"""Request validation (Problem Statement section 8.4).

A 400 changes no state, is not stored, and does not take its seq's turn, so all
of this runs before the sequencer. Each invalid test event has exactly one
problem, so the order below only has to be internally consistent.
"""
from .rules.keywords import MONEY_IN, OUT4
from .session import parse_ts

MONEY = frozenset(OUT4) | frozenset(MONEY_IN)

EVENT_TYPES = frozenset((
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN",
    "DEVICE_CHANGE", "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET",
    "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT", "SESSION_END",
    "SESSION_START", "SIM_SWAP", "TRANSFER",
))

RAILS = frozenset(("NPSB", "BEFTN", "RTGS", "INTERNAL"))
ENTRY_MODES = frozenset(("ONLINE", "POS"))
VERDICTS = frozenset(("FRAUD", "LEGIT"))
SEGMENTS = frozenset(("STUDENT", "SALARIED", "BUSINESS", "ELDERLY",
                      "EXPAT_FAMILY", "GENERAL"))
AGE_BANDS = frozenset(("18-25", "26-35", "36-45", "46-59", "60+"))

STR = "str"
INT = "int"
BOOL = "bool"
OBJ = "obj"

# type -> required fields beyond the envelope, as (name, kind)
SPEC = {
    "ANALYST_VERDICT": [("ref_seq", INT), ("verdict", STR)],
    "BENEFICIARY_ADD": [("customer", OBJ), ("beneficiary", OBJ)],
    "BILL_PAY": [("customer", OBJ), ("account_id", STR), ("amount", INT),
                 ("biller_category", STR)],
    "CARD_TXN": [("customer", OBJ), ("account_id", STR), ("amount", INT),
                 ("card_id", STR), ("merchant", OBJ), ("entry_mode", STR)],
    "DEVICE_CHANGE": [("customer", OBJ), ("old_device_id", STR),
                      ("new_device_id", STR)],
    "LOGIN": [("customer", OBJ), ("device_id", STR), ("geo", STR),
              ("success", BOOL)],
    "MFS_CASHOUT": [("customer", OBJ), ("account_id", STR), ("amount", INT),
                    ("agent_id", STR), ("geo", STR)],
    "PASSWORD_RESET": [("customer", OBJ), ("device_id", STR), ("method", STR)],
    "REMITTANCE_IN": [("customer", OBJ), ("account_id", STR), ("amount", INT),
                      ("source_country", STR)],
    "RULES_UPDATE": [("rules", OBJ)],
    "SALARY_CREDIT": [("customer", OBJ), ("account_id", STR), ("amount", INT),
                      ("source", STR)],
    "SESSION_END": [],
    "SESSION_START": [("config", OBJ)],
    "SIM_SWAP": [("customer", OBJ)],
    "TRANSFER": [("customer", OBJ), ("account_id", STR), ("amount", INT),
                 ("rail", STR), ("device_id", STR), ("geo", STR),
                 ("counterparty", OBJ)],
}

CUSTOMER_FIELDS = [
    ("id", STR), ("segment", STR), ("age_band", STR),
    ("account_age_days", INT), ("last_active_days", INT),
    ("avg_monthly_out", INT), ("home_geo", STR),
]

MISSING_FIELD = ("MISSING_FIELD", 400)
INVALID_FIELD = ("INVALID_FIELD", 400)


class Invalid(Exception):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _check(block, name, kind, where=None):
    label = name if where is None else "%s.%s" % (where, name)
    if name not in block:
        raise Invalid("MISSING_FIELD")
    v = block[name]
    if v is None:
        raise Invalid("MISSING_FIELD")
    if kind is STR and not isinstance(v, str):
        raise Invalid("INVALID_FIELD")
    if kind is INT and not _is_int(v):
        raise Invalid("INVALID_FIELD")
    if kind is BOOL and not isinstance(v, bool):
        raise Invalid("INVALID_FIELD")
    if kind is OBJ and not isinstance(v, dict):
        raise Invalid("INVALID_FIELD")
    return v


def validate_envelope(event):
    """Envelope checks. Returns (session_id, seq, type)."""
    sid = _check(event, "session_id", STR)
    seq = _check(event, "seq", INT)
    if seq < 1:
        raise Invalid("INVALID_FIELD")
    etype = _check(event, "type", STR)
    if etype not in EVENT_TYPES:
        raise Invalid("UNKNOWN_TYPE")

    for field in ("ts", "received_at"):
        if field not in event or event[field] is None:
            raise Invalid("MISSING_FIELD")
        if parse_ts(event[field]) is None:
            raise Invalid("INVALID_FIELD")

    return sid, seq, etype


def validate_body(event, etype):
    """Type-specific field checks."""
    for name, kind in SPEC[etype]:
        _check(event, name, kind)

    if "customer" in event and isinstance(event["customer"], dict):
        cust = event["customer"]
        for name, kind in CUSTOMER_FIELDS:
            _check(cust, name, kind, "customer")
        if cust["segment"] not in SEGMENTS:
            raise Invalid("INVALID_FIELD")
        if cust["age_band"] not in AGE_BANDS:
            raise Invalid("INVALID_FIELD")

    if etype in MONEY and event["amount"] <= 0:
        raise Invalid("INVALID_FIELD")

    if etype == "TRANSFER":
        if event["rail"] not in RAILS:
            raise Invalid("INVALID_FIELD")
        cp = event["counterparty"]
        for name in ("account_id", "bank", "name"):
            _check(cp, name, STR, "counterparty")
        # The key is required but null is a legal value ("never paid before").
        if "first_seen" not in cp:
            raise Invalid("MISSING_FIELD")
        if cp["first_seen"] is not None and not isinstance(cp["first_seen"], str):
            raise Invalid("INVALID_FIELD")

    if etype == "CARD_TXN":
        if event["entry_mode"] not in ENTRY_MODES:
            raise Invalid("INVALID_FIELD")
        for name in ("id", "category", "country"):
            _check(event["merchant"], name, STR, "merchant")

    if etype == "BENEFICIARY_ADD":
        for name in ("account_id", "bank", "name"):
            _check(event["beneficiary"], name, STR, "beneficiary")

    if etype == "ANALYST_VERDICT":
        if event["verdict"] not in VERDICTS:
            raise Invalid("INVALID_FIELD")
        if event["ref_seq"] < 1:
            raise Invalid("INVALID_FIELD")

    if etype == "SESSION_START":
        cfg = event["config"]
        for name in ("night_start", "night_end"):
            v = _check(cfg, name, STR, "config")
            if parse_ts(v) is None:
                raise Invalid("INVALID_FIELD")
        _check(cfg, "hold_capacity_per_hour", INT, "config")
        _check(cfg, "gap_timeout_ms", INT, "config")
        accounts = cfg.get("accounts")
        if accounts is None:
            raise Invalid("MISSING_FIELD")
        if not isinstance(accounts, list):
            raise Invalid("INVALID_FIELD")
        for row in accounts:
            if not isinstance(row, dict):
                raise Invalid("INVALID_FIELD")
            _check(row, "account_id", STR)
            _check(row, "balance", INT)
        _check(cfg, "rules", OBJ, "config")


def validate_accounts(event, etype, night):
    """UNKNOWN_ACCOUNT checks, which need the night's config."""
    if etype not in MONEY:
        return
    if event["account_id"] not in night.accounts:
        raise Invalid("UNKNOWN_ACCOUNT")
    if etype == "TRANSFER" and event["rail"] == "INTERNAL":
        if event["counterparty"]["account_id"] not in night.accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
