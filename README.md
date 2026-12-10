# Night Watch

Real-time bank fraud decision engine for the BYTE CITY AI Hackathon
(Mission 01, RUET CSE Fest 2K27).

`GET /health` -> `{"status":"ok"}`
`POST /decide` -> one decision per event, synchronously.

## Tech stack

Python 3.11, FastAPI, uvicorn (single worker). All night state is in memory -
no database, since nights are isolated and nothing persists across them.
Deployed on Render (free plan, Singapore region, one instance).

## AI tools and models used

Disclosed per the rulebook's AI policy.

**Coding assistant.** The service was built in this session with
**Claude Code (Anthropic, Opus 5)** used as a pair programmer: design,
implementation, the test suites, and deployment. Every design decision,
spec interpretation and fix in this repository came out of that collaboration.

**At runtime.** The rule compiler's optional tier 2 calls
**`openai/gpt-oss-120b` via Groq** (OpenAI-compatible endpoint). It is a
fallback only - it runs solely when the deterministic parser cannot read a
rule text, and never on a money event. The service is fully functional with
no API key at all, and in testing the parser handled every rule, so tier 2
stayed dormant.

**Evaluated and not used.** Ollama Cloud (`deepseek-v4.1-flash`) - no account
credits; OpenRouter free pool (`gemma-4`, `nemotron-3`, and others) - returned
HTTP 429 on nearly every call, too unreliable for a fallback. Groq
`openai/gpt-oss-20b` scored 15/18 on our rule-translation eval against
`gpt-oss-120b`'s 18/18, so the 120b was chosen.

## How it works

The design turns on one observation: **rule compilation happens only on
`SESSION_START` and `RULES_UPDATE`, never on a money event.** So the model sits
entirely on the cold path (twice a night), and every money event just walks an
already-compiled AST in memory.

| Path | Work | Latency |
|---|---|---|
| Money / non-money events | AST eval + feature scan | ~1-5 ms |
| `SESSION_START` / `RULES_UPDATE` | retrieve + compile + validate | 1-3 s (8 s limit) |
| Held out-of-order event | above + up to `gap_timeout_ms` | <= 1.5 s |

### Ordering is what makes concurrency safe

Every event of a night must be processed in `seq` order anyway, so one in-order
processing loop per session delivers out-of-order handling, ledger
serialisation and the "30 simultaneous requests must not overdraw" requirement
from a single mechanism. There are no per-account locks.

* `seq == next_seq` -> process, then drain the buffer.
* `seq > next_seq` -> park on a condition variable, arm a `gap_timeout_ms`
  timer, and answer when the turn arrives.
* The timer expires -> give up on the missing event and move on. Its late copy
  finds `seq < next_seq` with no stored response, which is `409 STALE_SEQ`.
* An event actively being processed is never timed out past (`in_flight`).

A total wait budget keeps a chain of gaps inside the grader's 8 s limit.

### Translating the desk's English

The keyword table is a closed set of ~90 keywords, so this is
retrieval-and-mapping, not open-ended NLU.

1. **Retrieve** (`app/rules/retrieve.py`) - IDF-weighted lexical match of the
   rule text against the table's own prose definitions. The window number in
   digits is the strongest discriminator: families like `f.card_30m` /
   `f.card_cnt_5m` / `f.card_count_10m` / `f.card_txn_15m` differ *only* by
   window. Built-in facts and event fields are few, so they go in whole; only
   candidate features are retrieved.
2. **Compile** (`app/rules/parser.py`) - the deterministic parser. Strip the
   outcome, split the condition on grouping markers, then resolve each leaf
   clause to (keyword, operator, value). No network, no key, exactly
   reproducible - which the spec requires, since "a correct service always
   produces the same responses". A model is tier 2 only, over an
   OpenAI-compatible endpoint, for a text the parser cannot resolve.
3. **Validate** - every compiled rule is checked structurally (operator/value
   type agreement, nesting depth, outcome enums, `freeze` only on `DECLINE`)
   before it is accepted. One retry feeds the error back. Unknown fact names
   are *allowed*: a rule may deliberately name something the table does not
   define, and that leaf must read as missing.
4. **Cache** by rule text.

If a ruleset cannot be translated, its rules compile to an unsatisfiable
condition (`{"any": []}`) rather than answering 422: the event keeps its ACK
and decisions fall back to the ruleset default, which scores better.

## Several matched rules

Per the organisers' clarification, when more than one rule matches:

* The **strictest decision wins**: `DECLINE` > `HOLD` > `APPROVE`. Evaluation
  order decides only `matched_rules` and where a `stop` rule cuts evaluation
  short - never which decision applies.
* `reason_codes` carries reasons only from matched rules whose decision **is**
  that winning decision, in evaluation order, de-duplicated.
* `matched_rules` still lists every matched rule, in evaluation order.
* A `freeze` applies when the winning decision is `DECLINE` and any matched
  `DECLINE` rule asked for one.

## Spec details that are easy to get wrong

1. **Facts are computed without short-circuiting.** Night 0 echoes
   `f.out_count_10m: 0` from a rule whose `any` group evaluated false, so every
   fact an enabled rule mentions is computed even when evaluation skipped it.
2. **`facts` is filtered three ways** - enabled rules of the live ruleset only,
   built-in facts and `f.*` features only, and never `event.*` fields.
3. **A 400 does not take its seq's turn; a 422 does.** All validation runs
   before the sequencer.
4. **Missing or type-mismatched facts make a leaf false**, including `neq` and
   `not_in`; a wrapping `not` flips that to true, as intended.
5. **Booleans are not numbers** - `is_new eq 1` never matches.
6. **Hold capacity** keys on the Dhaka-clock hour of the held event's `ts`,
   counts only final HOLDs, and never replenishes.
7. **`ANALYST_VERDICT` returns a plain ACK but moves money**, and a FRAUD
   verdict on a TRANSFER confirms its payee for the rest of the night whatever
   was decided about that transfer.
8. **Window is `[t-W, t]` inclusive, on `ts`** - never `received_at`.
   `txn.hour`, `counterparty.first_seen_days` and the hold-capacity hour are
   all normalised to Dhaka rather than trusting a timestamp's own offset, so
   they can never disagree with each other.
9. **`received_at` is excluded from the idempotency hash.** The organisers
   confirmed a duplicate is the same `session_id`, `seq` and payload *except*
   that `received_at` may differ.
10. **No fraud heuristics of our own.** The spec says they make answers wrong,
    and the Taka score is a ratio against the official rules.

## Layout

```
app/
  main.py              endpoints, validation -> idempotency -> sequencer -> pipeline
  session.py           night state, ledger, sequencer, payload identity
  validation.py        400/409 codes
  pipeline.py          the decision pipeline and analyst verdicts
  features.py          every f.* feature and built-in fact
  rules/
    keywords.py        the keyword table as data (drives retrieval AND computation)
    retrieve.py        IDF keyword retrieval and scoring
    parser.py          deterministic English -> AST parser (tier 1)
    compile.py         tier orchestration, AST validation, cache
    evaluate.py        AST evaluation and the facts echo
    ops.py             leaf operator semantics
tools/
  replay_night0.py     replays Night 0, diffs every graded field
  test_engine.py       engine vs the AST published in Rule Language 1.7
  test_parser.py       conventions + all three Night 0 wordings (21 cases)
  test_edges.py        parser trap cases and adversarial conventions (22 cases)
  test_severity.py     several matched rules: strictest wins, reason filtering
  test_scenario.py     two concurrent nights of realistic fraud, end to end
  test_facts.py        built-in facts: applicability, Dhaka clock, arithmetic
  test_messy.py        duplicates, stale seqs, gaps, 30-way concurrency, validation
  test_ledger.py       holds, capacity, freeze, verdicts, INTERNAL credit
  keepalive.sh         pings /health so a free instance never sleeps
```

## Running

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

No API key is required. To enable the optional tier-2 fallback, set
`GROQ_API_KEY`. `NW_MODEL` and `NW_LLM_BASE_URL` default to
`openai/gpt-oss-120b` on `https://api.groq.com/openai/v1`; any
OpenAI-compatible provider works by changing those two.

One worker is required: night state is in memory, and a second worker would
split it.

```bash
python tools/test_engine.py
python tools/replay_night0.py
python tools/test_messy.py
```
