"""Replay Night 0 against a running service and diff every graded field.

Night 0 lists each delivery in the grader's send order, except inside an
out-of-order wave: there the wave's ``order`` gives the real send order, and
those deliveries go out concurrently with a small stagger, the way the grader
sends them.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_NIGHT = os.path.join(os.path.dirname(HERE), "fixtures",
                             "Night_Watch_Night_0.json")

BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8099"
NIGHT = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_NIGHT

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


def post(event):
    body = json.dumps(event).encode()
    req = urllib.request.Request(
        BASE + "/decide", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"_raw": raw.decode("utf-8", "replace")}


def groups(night):
    """Split deliveries into send groups, preserving the grader's order."""
    order_for = {}
    blocks = [w for w in night.get("waves") or () if w.get("kind") == "ooo"]
    for i, wave in enumerate(blocks):
        order_for[i] = wave.get("order") or []

    out = []
    pending = {}
    for d in night["deliveries"]:
        if d.get("wave") == "ooo":
            pending.setdefault(d.get("block", 0), []).append(d)
        else:
            for blk in sorted(pending):
                out.append(("ooo", blk, pending[blk]))
            pending = {}
            out.append(("seq", None, [d]))
    for blk in sorted(pending):
        out.append(("ooo", blk, pending[blk]))
    return out, order_for


def diff(expected_status, expected, got_status, got):
    problems = []
    if got_status != expected_status:
        problems.append("status: expected %s, got %s (%s)"
                        % (expected_status, got_status, got))
        return problems

    if "error" in expected:
        if got.get("error") != expected["error"]:
            problems.append("error: expected %s, got %s"
                            % (expected["error"], got.get("error")))
        return problems

    for field in GRADED:
        if field in expected:
            if got.get(field) != expected[field]:
                problems.append("%s: expected %r, got %r"
                                % (field, expected[field], got.get(field)))
        elif field in got and got[field] is not None and field == "balance_after":
            problems.append("balance_after: expected absent, got %r" % got[field])

    exp_facts = expected.get("facts")
    if exp_facts is not None:
        got_facts = got.get("facts") or {}
        for key, want in exp_facts.items():
            if got_facts.get(key, "__absent__") != want:
                problems.append("facts.%s: expected %r, got %r"
                                % (key, want, got_facts.get(key, "<absent>")))
        for key in got_facts:
            if key not in exp_facts:
                problems.append("facts.%s: unexpected (%r)" % (key, got_facts[key]))
    return problems


def main():
    night = json.load(open(NIGHT))
    sendable, order_for = groups(night)

    results = {}
    for kind, blk, items in sendable:
        if kind == "seq":
            d = items[0]
            seq = d["event"]["seq"]
            results[seq] = post(d["event"])
        else:
            wanted = order_for.get(blk, [])
            rank = {s: i for i, s in enumerate(wanted)}
            items = sorted(items, key=lambda d: rank.get(d["event"]["seq"], 99))

            def fire(idx_d):
                idx, d = idx_d
                time.sleep(idx * 0.05)        # the grader staggers by <=100 ms
                return d["event"]["seq"], post(d["event"])

            with ThreadPoolExecutor(max_workers=len(items)) as pool:
                for seq, res in pool.map(fire, enumerate(items)):
                    results[seq] = res

    failures = 0
    checks = 0
    for d in night["deliveries"]:
        seq = d["event"]["seq"]
        got_status, got = results[seq]
        problems = diff(d["status"], d["body"], got_status, got)
        checks += 1
        if problems:
            failures += 1
            print("seq %-3s %-16s FAIL" % (seq, d["event"]["type"]))
            for p in problems:
                print("        " + p)
        else:
            print("seq %-3s %-16s ok" % (seq, d["event"]["type"]))

    print("\n%d/%d deliveries match" % (checks - failures, checks))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
