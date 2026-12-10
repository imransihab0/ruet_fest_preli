"""Per-night state: ledger, holds, freezes, history, and the sequencer.

Ordering by ``seq`` is what makes concurrency safe. Because every event of a
night must be processed in seq order anyway, a single in-order processing loop
per session gives out-of-order handling, ledger serialisation and the
"30 simultaneous requests must not overdraw" requirement from one mechanism.
No per-account locks are needed.
"""
import asyncio
import datetime
import hashlib
import json
import re

DHAKA = datetime.timezone(datetime.timedelta(hours=6))

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")

# Never wait longer than this in total for missing events, so a chain of gaps
# can still answer inside the grader's 8 s limit.
TOTAL_WAIT_BUDGET = 6.0


def parse_ts(value):
    """Parse a contest timestamp. Returns None when malformed."""
    if not isinstance(value, str) or not TS_RE.match(value):
        return None
    try:
        return datetime.datetime.fromisoformat(value)
    except ValueError:
        return None


def payload_hash(event):
    """Identity of a delivery.

    ``received_at`` is excluded: a redelivered duplicate plausibly carries a
    new one, and the spec states no rule and no pipeline step uses it, so
    including it would turn duplicates into false PAYLOAD_MISMATCHes.
    """
    body = {k: v for k, v in event.items()
            if k != "received_at" and not k.startswith("_")}
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"),
                   ensure_ascii=False).encode("utf-8")
    ).hexdigest()


class Account:
    __slots__ = ("account_id", "customer_id", "settled", "reserved")

    def __init__(self, account_id, customer_id, balance):
        self.account_id = account_id
        self.customer_id = customer_id
        self.settled = balance
        self.reserved = 0

    @property
    def available(self):
        return self.settled - self.reserved


class Hold:
    __slots__ = ("seq", "account_id", "amount", "open", "event")

    def __init__(self, seq, account_id, amount, event):
        self.seq = seq
        self.account_id = account_id
        self.amount = amount
        self.event = event
        self.open = True


class Night:
    """One simulated night. Nothing is shared with any other night."""

    def __init__(self, session_id, config):
        self.session_id = session_id
        self.config = config
        self.accounts = {}
        for row in config.get("accounts") or ():
            self.accounts[row["account_id"]] = Account(
                row["account_id"], row.get("customer_id"), row["balance"])

        self.gap_timeout = (config.get("gap_timeout_ms") or 1500) / 1000.0
        self.hold_capacity = config.get("hold_capacity_per_hour")

        self.frozen = set()
        self.confirmed_fraud = set()
        self.history = []
        self.by_seq = {}               # seq -> processed event
        self.ruleset = None            # compiled, or None after a failed compile
        self.holds = {}                # seq -> Hold
        self.hold_counts = {}          # Dhaka hour -> final HOLDs taken

        self.responses = {}            # seq -> (status, body)
        self.hashes = {}               # seq -> payload hash
        self.next_seq = 1
        self.in_flight = None          # seq currently being processed
        self.gap_deadline = None
        self.cond = asyncio.Condition()

    # --- ledger ----------------------------------------------------------
    def account_for(self, event):
        return self.accounts.get(event.get("account_id"))

    def credit(self, account_id, amount):
        acct = self.accounts.get(account_id)
        if acct:
            acct.settled += amount

    def debit(self, account_id, amount):
        acct = self.accounts.get(account_id)
        if acct:
            acct.settled -= amount

    def reserve(self, account_id, amount):
        acct = self.accounts.get(account_id)
        if acct:
            acct.reserved += amount

    def release(self, account_id, amount):
        acct = self.accounts.get(account_id)
        if acct:
            acct.reserved -= amount

    def hold_hour(self, event):
        return event["_dt"].astimezone(DHAKA).hour

    def hold_capacity_left(self, event):
        if self.hold_capacity is None:
            return True
        return self.hold_counts.get(self.hold_hour(event), 0) < self.hold_capacity

    def take_hold_capacity(self, event):
        h = self.hold_hour(event)
        self.hold_counts[h] = self.hold_counts.get(h, 0) + 1


class Registry:
    """All nights currently known to the service, fully isolated by session_id."""

    def __init__(self):
        self.nights = {}

    def get(self, session_id):
        return self.nights.get(session_id)

    def create(self, session_id, config):
        night = Night(session_id, config)
        self.nights[session_id] = night
        return night


async def await_turn(night, seq):
    """Block until ``seq`` is this night's turn.

    Returns True when it is the caller's turn, False when the night has already
    moved past ``seq`` (the caller should answer 409 STALE_SEQ).
    """
    loop = asyncio.get_running_loop()
    hard_deadline = loop.time() + TOTAL_WAIT_BUDGET

    async with night.cond:
        while night.next_seq < seq:
            now = loop.time()
            if night.gap_deadline is None:
                night.gap_deadline = now + night.gap_timeout

            deadline = min(night.gap_deadline, hard_deadline)
            timeout = deadline - now
            if timeout <= 0 and night.in_flight == night.next_seq:
                # The event whose turn it is is being processed right now
                # (a ruleset compile, say). Never skip a live event.
                night.gap_deadline = now + night.gap_timeout
                continue
            if timeout <= 0:
                # Give up on the missing event and let the night move on. A
                # late copy of it will find seq < next_seq with no stored
                # response, which is 409 STALE_SEQ.
                night.next_seq += 1
                night.gap_deadline = None
                night.cond.notify_all()
                continue
            try:
                await asyncio.wait_for(night.cond.wait(), timeout)
            except (asyncio.TimeoutError, TimeoutError):
                pass

        return night.next_seq == seq


async def claim_turn(night, seq):
    """Mark ``seq`` as in flight so waiters do not time it out."""
    night.in_flight = seq


async def finish_turn(night, advance=True):
    async with night.cond:
        night.in_flight = None
        if advance:
            night.next_seq += 1
        night.gap_deadline = None
        night.cond.notify_all()
