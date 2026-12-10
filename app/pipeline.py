"""The decision pipeline (Problem Statement section 10).

Every valid, new money event goes through the steps in order. The first step
that produces a response ends the pipeline, except that steps 5-7 always follow
step 4.
"""
from .rules.evaluate import evaluate
from .rules.keywords import MONEY_IN, OUT4

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [],
       "actions": []}


def ack():
    return dict(ACK)


def _explain(decision, codes, matched, facts):
    bits = []
    if matched:
        bits.append("%s by %s (%s)" % (decision, ", ".join(matched),
                                       ", ".join(codes)))
    else:
        bits.append("%s (%s)" % (decision, ", ".join(codes)))
    if facts:
        shown = ", ".join(
            "%s=%s" % (k, "null" if v is None else
                       ("true" if v is True else "false" if v is False else v))
            for k, v in facts.items())
        bits.append("facts: " + shown)
    return "; ".join(bits) + "."


def _record(night, event, seq):
    night.history.append(event)
    night.by_seq[seq] = event


def process(night, event, seq):
    """Process one valid, non-duplicate event. Returns (status, body)."""
    etype = event["type"]

    if etype in MONEY_IN:
        body = _money_in(night, event)
    elif etype in OUT4:
        body = _money_out(night, event, seq)
    elif etype == "ANALYST_VERDICT":
        _verdict(night, event)
        body = ack()
    else:
        body = ack()

    _record(night, event, seq)
    return 200, body


def _money_in(night, event):
    """Step 1: money coming in is always credited, even into a frozen account."""
    acct = night.accounts[event["account_id"]]
    night.credit(acct.account_id, event["amount"])
    return {
        "decision": "APPROVE",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
        "balance_after": acct.available,
        "explanation": _explain("APPROVE", ["NONE"], [], None),
    }


def _money_out(night, event, seq):
    acct = night.accounts[event["account_id"]]
    amount = event["amount"]

    # Step 2: frozen account.
    if acct.account_id in night.frozen:
        codes = ["ACCOUNT_FROZEN"]
        return {
            "decision": "DECLINE", "reason_codes": codes,
            "matched_rules": [], "actions": [],
            "balance_after": acct.available,
            "explanation": _explain("DECLINE", codes, [], None),
        }

    # Step 3: funds.
    if acct.available < amount:
        codes = ["INSUFFICIENT_FUNDS"]
        return {
            "decision": "DECLINE", "reason_codes": codes,
            "matched_rules": [], "actions": [],
            "balance_after": acct.available,
            "explanation": _explain("DECLINE", codes, [], None),
        }

    # Step 4: rule engine.
    if night.ruleset is None:
        decision, codes, matched, freeze, facts = "APPROVE", ["NONE"], [], False, {}
    else:
        decision, codes, matched, freeze, facts = evaluate(night.ruleset, event, night)

    # Step 5: hold capacity. Only final HOLDs consume it.
    if decision == "HOLD" and not night.hold_capacity_left(event):
        decision = "APPROVE"
        codes = ["HOLD_CAPACITY_EXCEEDED"]
        freeze = False

    # Step 6: freeze.
    actions = []
    if decision == "DECLINE" and freeze:
        actions = [{"type": "FREEZE", "account_id": acct.account_id}]
        night.frozen.add(acct.account_id)

    # Step 7: apply and store.
    if decision == "APPROVE":
        night.debit(acct.account_id, amount)
        if event.get("rail") == "INTERNAL":
            night.credit(event["counterparty"]["account_id"], amount)
    elif decision == "HOLD":
        night.reserve(acct.account_id, amount)
        night.take_hold_capacity(event)
        from .session import Hold
        night.holds[seq] = Hold(seq, acct.account_id, amount, event)

    return {
        "decision": decision,
        "reason_codes": codes,
        "matched_rules": matched,
        "actions": actions,
        "balance_after": acct.available,
        "facts": facts,
        "explanation": _explain(decision, codes, matched, facts),
    }


def _verdict(night, event):
    """Apply an analyst verdict (Problem Statement section 10.4)."""
    ref = event["ref_seq"]
    verdict = event["verdict"]
    ref_event = night.by_seq.get(ref)

    # A FRAUD verdict on a TRANSFER confirms its payee as a fraudster,
    # whatever we decided about that transfer.
    if verdict == "FRAUD" and ref_event is not None and ref_event["type"] == "TRANSFER":
        cp = (ref_event.get("counterparty") or {}).get("account_id")
        if cp:
            night.confirmed_fraud.add(cp)

    hold = night.holds.get(ref)
    if hold is None or not hold.open:
        return

    stored = night.responses.get(ref)
    if not stored or stored[1].get("decision") != "HOLD":
        return

    hold.open = False
    if verdict == "FRAUD":
        # Released: the reserved amount goes back to the sender.
        night.release(hold.account_id, hold.amount)
    else:
        # Captured: the reservation becomes a final debit.
        night.release(hold.account_id, hold.amount)
        night.debit(hold.account_id, hold.amount)
        held = hold.event
        if held.get("rail") == "INTERNAL":
            night.credit(held["counterparty"]["account_id"], hold.amount)
