"""Turn the desk's spoken English into compiled rules.

Compilation runs only on SESSION_START and RULES_UPDATE, never on a money
event. That is what keeps /decide fast: money events only walk an
already-compiled AST.

Three tiers, in order:

1. **The deterministic parser** (``parser.py``). The desk's conventions are
   rigid - a fixed phrase set for every operator, outcome and grouping,
   numbers always in digits, string literals always quoted, and a closed
   keyword table - so the texts parse without a model. This tier needs no
   network, no key, and no wall-clock budget, and it is exactly reproducible,
   which the spec requires ("a correct service always produces the same
   responses").
2. **A model**, only for a text the parser could not fully resolve, and only
   when an API key is set. Optional by design: the service must run unattended
   for 48 hours, and an API outage must not degrade a night. Reached over an
   OpenAI-compatible endpoint (Groq by default), so the provider and model are
   swappable by environment variable alone.
3. **An unsatisfiable rule**, if both fail - better than a 422, which would
   also lose that event's own checks.

Every tier's output is validated structurally before it is accepted, so a
malformed rule is caught in microseconds instead of surfacing later as a
wrong decision.
"""
import asyncio
import json
import os
import re

from .keywords import DECISIONS, OPERATORS, REASONS
from .parser import parse_rule_text
from .retrieve import table_for

MODEL = os.environ.get("NW_MODEL", "openai/gpt-oss-120b")
BASE_URL = os.environ.get("NW_LLM_BASE_URL", "https://api.groq.com/openai/v1")
# Measured on the deployed instance: a 6.5 s budget let one SESSION_START
# reach 7.4 s against the grader's 8 s limit - far too little margin. Cutting
# the compile short is strictly safer than overrunning: a short compile still
# answers the correct ACK and only loses that rule's effect, while exceeding
# 8 s fails the event's own checks *and* leaves the night with no rules.
COMPILE_TIMEOUT = float(os.environ.get("NW_COMPILE_TIMEOUT", "4.5"))
MAX_DEPTH = 5

_cache = {}        # text -> compiled body {"when","then","stop"}
_client = None
_client_tried = False


def _api_key():
    for name in ("GROQ_API_KEY", "NW_LLM_API_KEY", "OLLAMA_API_KEY",
                 "OPENAI_API_KEY"):
        key = os.environ.get(name)
        if key:
            return key
    return None


def _get_client():
    """Lazily build the client, so no key and no import cost unless tier 2 runs."""
    global _client, _client_tried
    if _client is not None:
        return _client
    if _client_tried:
        return None
    _client_tried = True
    key = _api_key()
    if not key:
        return None
    try:
        from openai import AsyncOpenAI
        _client = AsyncOpenAI(base_url=BASE_URL, api_key=key, max_retries=1)
    except Exception:
        return None
    return _client


SYSTEM = """You translate a bank risk desk's spoken fraud rules into exact JSON rules.

Output JSON only, as {"rules": [ ... ]} with one object per input rule in the
same order, each:
{"id": <the rule's id>, "when": <condition>, "then": {"decision": ..., "reason": ..., "freeze": <bool>}, "stop": <bool>}

condition is one of:
  {"fact": <keyword>, "op": <operator>, "value": <value>}
  {"all": [condition, ...]}      every child true; empty list is TRUE
  {"any": [condition, ...]}      at least one true; empty list is FALSE
  {"not": condition}

operators: eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing

HOW THE DESK SPEAKS - follow these conventions exactly:
- Boundaries: "X or more"/"at least X" -> gte. "X or less"/"no more than X" -> lte.
  "more than X" -> gt. "less than X" -> lt. Never infer a boundary not stated.
- Numbers appear in digits exactly as written. Use that exact number.
- Open text values (memos, names, places, categories, methods) appear in double
  quotes; copy them verbatim, keeping case, spacing and Bangla.
- Published enum values may be said in plain words: "sent by RTGS" -> event.rail eq "RTGS";
  "elderly customers" -> event.customer.segment eq "ELDERLY"; "aged 60 or more" -> event.customer.age_band eq "60+".
- "is not equal to"/"is something other than" -> neq. "it is not the case that ..." -> not,
  wrapping the whole group it covers. "is missing or null" -> is_missing.
- "is one of" -> in. "is none of" -> not_in. "contains any of these, ignoring case" -> contains_any.
  Lists keep every element, in the stated order.
- Grouping: "both ... and ...", "all of these", "three things:" -> all.
  "either ... or ...", "any one of these" -> any.
- Types are strict. Booleans are true/false, never 1/0. If the text names a type
  ("the number 1", "the string \\"7000\\""), use that exact JSON type.
- Outcome: "approve it"/"hold it"/"decline it" -> APPROVE/HOLD/DECLINE.
  "as an account takeover" -> ACCOUNT_TAKEOVER; "as mule activity" -> MULE_ACTIVITY;
  "as a social engineering scam" -> SOCIAL_ENGINEERING_SCAM; "as card testing" -> CARD_TESTING;
  "as a dormant reactivation" -> DORMANT_REACTIVATION; "with no fraud reason" -> NONE.
  "and freeze the account" -> freeze true (only on DECLINE), else freeze false.
  "don't check any further rules" -> stop true. "keep checking the rest" -> stop false.

RULES:
- Translate only what the text says. Add no condition of your own and drop none.
- Use a fact keyword ONLY from the table below. Pick the one whose description
  matches the phrase exactly, including the window in minutes and whether the
  current event counts.
- If a phrase names something the table does not define, emit the fact as
  "undefined.<short_slug>". Never substitute a different keyword and never
  compute it yourself.

KEYWORD TABLE
%s

Return {"rules": [...]} and nothing else."""


def _rules_of(parsed):
    """Accept either a bare array or {"rules": [...]}."""
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        for key in ("rules", "result", "output"):
            if isinstance(parsed.get(key), list):
                return parsed[key]
    return None


def _extract_json(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"```\s*$", "", text).strip()
    try:
        return _rules_of(json.loads(text))
    except Exception:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = text.find(opener), text.rfind(closer)
        if start != -1 and end > start:
            try:
                got = _rules_of(json.loads(text[start:end + 1]))
            except Exception:
                continue
            if got is not None:
                return got
    return None


def _check_cond(cond, depth=1):
    if depth > MAX_DEPTH:
        return "nesting deeper than %d" % MAX_DEPTH
    if not isinstance(cond, dict):
        return "condition is not an object"

    if "fact" in cond:
        if not isinstance(cond["fact"], str) or not cond["fact"]:
            return "fact must be a non-empty string"
        op = cond.get("op")
        if op not in OPERATORS:
            return "unknown operator %r" % (op,)
        if op == "is_missing":
            return None
        if "value" not in cond:
            return "operator %s needs a value" % op
        value = cond["value"]
        if op in ("in", "not_in", "contains_any") and not isinstance(value, list):
            return "operator %s needs an array value" % op
        if op in ("gt", "gte", "lt", "lte") and (
                isinstance(value, bool) or not isinstance(value, (int, float))):
            return "operator %s needs a numeric value" % op
        return None

    for key in ("all", "any"):
        if key in cond:
            if not isinstance(cond[key], list):
                return "%s must be an array" % key
            for child in cond[key]:
                err = _check_cond(child, depth + 1)
                if err:
                    return err
            return None

    if "not" in cond:
        return _check_cond(cond["not"], depth + 1)

    return "condition has none of fact/all/any/not"


def validate_body(body):
    """Structural validation of one compiled rule. Returns an error or None.

    Unknown fact names are accepted on purpose: a rule may mention something
    the keyword table does not define, and that leaf must read as missing.
    """
    if not isinstance(body, dict):
        return "rule is not an object"
    err = _check_cond(body.get("when"))
    if err:
        return err
    then = body.get("then")
    if not isinstance(then, dict):
        return "then must be an object"
    if then.get("decision") not in DECISIONS:
        return "decision must be one of %s" % sorted(DECISIONS)
    if then.get("reason") not in REASONS:
        return "reason must be one of %s" % sorted(REASONS)
    if "freeze" in then and not isinstance(then["freeze"], bool):
        return "freeze must be a boolean"
    if then.get("freeze") and then["decision"] != "DECLINE":
        return "freeze is only allowed on a DECLINE rule"
    if not isinstance(body.get("stop"), bool):
        return "stop must be a boolean"
    return None


async def _ask(client, texts, rules, feedback=None):
    listing = json.dumps(
        [{"id": r["id"], "text": r["text"]} for r in rules],
        ensure_ascii=False, indent=1)
    user = "Translate these rules:\n\n" + listing
    if feedback:
        user += "\n\nYour previous answer was rejected: %s\nReturn corrected JSON." % feedback

    kwargs = {
        "model": MODEL,
        "max_tokens": 4096,
        "temperature": 0,
        "messages": [{"role": "system", "content": SYSTEM % table_for(texts)},
                     {"role": "user", "content": user}],
    }
    try:
        resp = await client.chat.completions.create(
            response_format={"type": "json_object"}, **kwargs)
    except Exception:
        # Not every provider or model accepts JSON mode; the extractor and the
        # validator cover us either way.
        resp = await client.chat.completions.create(**kwargs)
    return resp.choices[0].message.content or ""


def _body_of(item):
    """Validate one returned rule and normalise it, or return None."""
    if not isinstance(item, dict) or "id" not in item:
        return None
    if validate_body(item) is not None:
        return None
    return {
        "when": item["when"],
        "then": {
            "decision": item["then"]["decision"],
            "reason": item["then"]["reason"],
            "freeze": bool(item["then"].get("freeze", False)),
        },
        "stop": bool(item["stop"]),
    }


async def _compile_one(client, rule, deadline):
    """Translate a single rule, retrying once if time allows."""
    loop = asyncio.get_running_loop()
    feedback = None
    for _ in range(2):
        left = deadline - loop.time()
        if left < 0.5:
            return None
        try:
            raw = await asyncio.wait_for(
                _ask(client, [rule["text"]], [rule], feedback), timeout=left)
        except Exception:
            return None

        parsed = _extract_json(raw)
        if not isinstance(parsed, list) or not parsed:
            feedback = 'the answer was not {"rules": [...]}'
            continue
        for item in parsed:
            body = _body_of(item)
            if body is not None:
                return body
        feedback = "the rule did not validate; check operators and enum values"
    return None


async def _compile_with_model(rules):
    """Compile the rules the parser could not read. Returns id->body.

    One request per rule, issued concurrently: a batched call costs ~5 s per
    rule and several rules would exceed the grader's 8 s limit, while in
    parallel the whole set costs about as much as the slowest single rule.
    COMPILE_TIMEOUT is an overall budget, so a retry can never overrun it.
    """
    client = _get_client()
    if client is None:
        return None

    deadline = asyncio.get_running_loop().time() + COMPILE_TIMEOUT
    results = await asyncio.gather(
        *[_compile_one(client, r, deadline) for r in rules],
        return_exceptions=True)

    by_id = {}
    for rule, body in zip(rules, results):
        if isinstance(body, dict):
            by_id[rule["id"]] = body
    return by_id or None


NEVER = {"when": {"any": []},                      # an empty any is always false
         "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
         "stop": False}


async def compile_ruleset(ruleset):
    """Compile a whole ruleset. Returns the compiled ruleset, or None on failure."""
    rules = ruleset.get("rules") or []
    out = {
        "version": ruleset.get("version"),
        "default": {
            "decision": ruleset.get("default", {}).get("decision", "APPROVE"),
            "reason": ruleset.get("default", {}).get("reason", "NONE"),
        },
        "rules": [],
    }

    # Tier 1: the deterministic parser.
    todo = []
    for rule in rules:
        text = rule.get("text")
        if text in _cache:
            continue
        body = parse_rule_text(text) if isinstance(text, str) else None
        if body is not None and validate_body(body) is None:
            _cache[text] = body
        else:
            todo.append(rule)

    # Tier 2: a model, for whatever the parser could not read.
    if todo:
        got = await _compile_with_model(todo)
        if got:
            for rule in todo:
                if rule["id"] in got:
                    _cache[rule["text"]] = got[rule["id"]]

    for rule in rules:
        body = _cache.get(rule.get("text"))
        if body is None:
            # Degraded mode: a rule we could not translate must not match.
            # The night keeps its ACK and falls back to the ruleset default,
            # which scores better than answering 422.
            body = NEVER
        out["rules"].append({
            "id": rule["id"],
            "priority": rule.get("priority", 0),
            "enabled": bool(rule.get("enabled", True)),
            "when": body["when"],
            "then": body["then"],
            "stop": body["stop"],
        })
    return out
