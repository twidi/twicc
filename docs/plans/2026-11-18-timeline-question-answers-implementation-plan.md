# Question Answers in the Timeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record each question and its answer (options, free text, skipped, secret) on the existing `awaiting_input.ended` and `user_message.sent` timeline rows, and show them in the timeline panel and the chat notices.

**Architecture:** A pure module builds provider-neutral answer records. The WebSocket handlers and the CLI service build a record when they resolve a question and hand it to the agent with the response. The agent keeps the records (and the questions that end without a decision) until the timeline hook closes the `awaiting_input` interval; the hook then stores them in the `ended` row. Codex async answers are built when the send is prepared, stored in the submission fact, and attached to the `user_message.sent` row through the exact `codex_client` reference.

**Tech Stack:** Python 3.13, Django 6, pytest; Vue 3 `<script setup>`, vue-i18n, `node --test`.

**Spec:** `docs/plans/2026-11-18-timeline-question-answers-spec.md`

## Global Constraints

- Write timeline rows only through `record_event` / `record_event_sync`. No new `TimelineKind`. No model change, no migration.
- The response the agent receives stays byte-identical. The existing tests in `tests/test_claude_ws_question_responses.py`, `tests/test_codex_ws_responses.py`, `tests/test_pending_question_services.py` and `tests/test_async_question_state.py` pass unchanged.
- Never store the value of a secret question (Codex `isSecret`), in any field.
- Never guess: without exact data (missing `selections`, no exact async link), write no record.
- `SCHEMA_VERSION` in `src/twicc/core/timeline.py` goes from `5` to `6`.
- Python: `orjson`, never stdlib `json`. `NamedTuple` for immutable data. No import alias without a real collision.
- Every new UI string goes through i18n, in all five catalogs (`en`, `fr`, `de`, `es`, `pt-BR`), at the same position as in `en.json` (`docs/internationalization.md`, glossary `docs/i18n-glossary.md`). Render every data string as text, never HTML.
- Commands: `cd /home/twidi/dev/twicc-poc && uv run pytest <path>`, `cd /home/twidi/dev/twicc-poc/frontend && npm test`, `cd /home/twidi/dev/twicc-poc && uvx ruff check .`, `cd /home/twidi/dev/twicc-poc/frontend && npm run lint:i18n`.
- Git: commit only when the user says "commit". Stage files one by one (never `git add -A`, `.` or a directory) and check `git diff --cached --name-only` first. No working-tree-wide git command (no stash, restore, reset --hard, clean, or checkout of a ref).
- At the end, remind the user to restart the backend (`uv run ./devctl.py restart back`). Do not restart it yourself.

## Review Focus

1. **A question answered while a tool approval is still pending.** The record waits and lands on the one `ended` row of the shared interval. Test: Task 3, `test_a_record_waits_for_the_end_of_a_shared_interval`.
2. **The process stops while a question is pending.** The `ended` row written with `process.ended` carries an `interrupted` record. Test: Task 3, `test_death_with_an_open_question_records_interrupted`.
3. **A stale frontend bundle sends no `selections`.** The agent still gets its answer, no record is written, and the question is not reported as `interrupted`. Tests: Task 3 `test_a_resolution_without_record_is_not_interrupted`, Task 4 `test_missing_selections_pass_no_record`.
4. **A secret Codex answer.** Its value never reaches the record. Tests: Task 1 `test_a_secret_answer_keeps_no_value`, Task 4 `test_codex_secret_answer_is_not_recorded`.
5. **A malformed or future `answers` payload on a row.** The row renders with its current wording and never throws. Tests: Task 7 `malformed answers never break a row` (`questionAnswers.test.js`) and `an unknown or malformed outcome keeps the current wording` (`describeEvent.test.js`).

---

## Data shapes (shared by every task)

An **answer record** is a JSON-compatible dict:

| Key | Type | Value |
|---|---|---|
| `request_id` | `str` | the pending request id, or the async batch `item_id` |
| `tool_name` | `str` | `AskUserQuestion`, `toolRequestUserInput`, `elicitationForm`, or `request_user_input_async` |
| `outcome` | `str` | `answered`, `partial`, `skipped`, `declined`, `interrupted` |
| `answered_at` | `str` | ISO 8601 time of the decision (of the drain, for `interrupted`) |
| `answerer` | `dict \| None` | `{"source": "widget" \| "cli", "session_id": str \| None}`; `None` for `interrupted` |
| `message` | `str \| None` | the elicitation form `message`; `None` otherwise |
| `questions` | `list[dict]` | one entry per question, in the order the agent asked them |

A **question entry**:

| Key | Type | Value |
|---|---|---|
| `id` | `str` | Claude 1-based index, Codex native id, elicitation field name, or async question index |
| `header` | `str` | `""` when none |
| `question` | `str` | the question text (elicitation: field `title`, else its name) |
| `description` | `str \| None` | elicitation field `description`; `None` otherwise |
| `status` | `str` | `answered`, `skipped`, `secret` |
| `options` | `list[str]` | selected option labels; `[]` unless `answered` |
| `text` | `str \| None` | free text; `None` unless `answered` |
| `value` | `bool \| int \| float \| None` | elicitation boolean or number; `None` otherwise |

Outcome rules:
- A cancel or a decline: `declined`, and every entry is `skipped`.
- Otherwise count the entries with status `answered` or `secret`: all → `answered`; some → `partial`; none → `declined` (blocking widgets) or `skipped` (async batch).
- An accepted elicitation: `answered` when no entry is `skipped`, else `partial` (never `declined`).

Payload fields (added in Task 3):
- `awaiting_input.ended`: `answers: list[record] | None`.
- `user_message.sent`: `answers: list[record] | None` and `answers_typed_text: str | None` (the text the user typed in the composer).
- A field whose value is `None` is **not stored** (same rule as `error_ui_message`). Rows without answers keep their exact current shape. Readers use `.get("answers")`.

---

### Task 1: Pure answer-record builders

**Files:**
- Create: `src/twicc/providers/question_answers.py`
- Test: `tests/test_question_answers.py`

**Interfaces:**
- Consumes: `twicc.providers.pending_question.is_answerable`; `twicc.providers.claude_code.pending_question.normalize_pending_request`; `twicc.providers.codex.pending_question.normalize_pending_request`. Import both normalizers inside the function that uses them, to avoid import cycles with `twicc.agent`.
- Produces:
  - `ASYNC_TOOL_NAME = "request_user_input_async"`
  - `class Answerer(NamedTuple): source: str; session_id: str | None = None`, and `WIDGET = Answerer("widget")`
  - `class AnswerValue(NamedTuple): options: tuple[str, ...] = (); text: str | None = None; value: bool | int | float | None = None`
  - `is_recorded_question(pending) -> bool`
  - `recorded_questions(pending) -> list[dict]`: normalized questions, each `{"id", "header", "question", "description", "options": [{"label", "value"}], "multi_select", "secret", "kind"}`
  - `split_values(question: dict, values: list[str]) -> AnswerValue`
  - `entry_payload(question: dict, value: AnswerValue | None) -> dict`: one question entry (also used by Task 2)
  - `answer_record(pending, *, action: str, answers: Mapping[str, AnswerValue], answerer: Answerer, at: str) -> dict`
  - `selections_from_ui(raw) -> dict[str, AnswerValue] | None`
  - `elicitation_record(pending, response: dict, *, at: str) -> dict`
  - `interrupted_record(pending, *, at: str) -> dict`

Rules the implementer cannot infer:
- `is_recorded_question`: `pending.request_type == "ask_user_question"` and (`is_answerable(pending)` or `pending.tool_name == "elicitationForm"`).
- `recorded_questions` returns `[]` for a pending that is not a recorded question (the provider normalizers return an `out_of_scope_entry` without `questions` for it).
- `recorded_questions`:
  - `AskUserQuestion` → the Claude normalizer's `["questions"]`; `toolRequestUserInput` → the Codex normalizer's `["questions"]`. Option `value` = label, `description` = `None`, `kind` = `"choice"`.
  - `elicitationForm` → one entry per `tool_input["requestedSchema"]["properties"]` item, in dict order. Classify and build options exactly like `classify` and `optionsFor` in `frontend/src/components/session/detail/items/shared/ElicitationFormBody.vue`: `items.enum` → label = value; `enum` + `enumNames` → label = name, else value; `oneOf` / `items.anyOf` / `items.oneOf` with a string `const` → label = `title`, else `const`. Skip `unsupported` fields and choice fields with no option (the widget never submits them). `kind` is `boolean`, `number`, `select`, `multiselect` or `text`; `multi_select` is true for `multiselect`; `secret` is false; `id` is the property name.
- `split_values`: a value equal to an option label goes to `options`, in input order; any other non-empty value becomes `text` (the CLI validation and the widgets never mix the two). Empty or whitespace values are dropped.
- `entry_payload`: `None` or an empty `AnswerValue` → `skipped`. A `secret` question with a value → status `secret`, `options=[]`, `text=None`, `value=None`.
- `answer_record`: `action` is `submit`, `partial` or `cancel`. `cancel` → every entry `skipped`, outcome `declined`. `message=None`.
- `selections_from_ui(raw)`: `raw` must be a dict of `str` keys to dicts with `options` (a list of `str`) and `text` (a `str` or `None`). Any other shape returns `None`. Returns `{id: AnswerValue(tuple(options), text or None)}`.
- `elicitation_record`: `response["action"] == "accept"` → read `response.get("content") or {}`: a `select` value → its option label (an unknown value → `str(value)`); a `multiselect` list → labels; `text` → `text`; `boolean` / `number` → `value`. A missing field → `skipped`. `decline`, `cancel` or anything else → `declined`. `answerer` = `WIDGET`. `message` = `tool_input["message"]` when it is a non-empty `str`, else `None`.
- `interrupted_record`: outcome `interrupted`, `answerer=None`, every entry `skipped`, `message` as above for an elicitation.
- Take a text from `tool_input` only when it is a `str`; else use `""` (header, question) or `None` (description). Never raise on a malformed `tool_input`.

- [ ] **Step 1: Write the failing tests** in `tests/test_question_answers.py` (pure, no DB). Build `PendingRequest` objects from `twicc.agent.states`. Use `AT = "2026-11-18T12:00:00+00:00"`.

```python
def test_claude_submit_records_options_and_free_text():
    # claude_pending questions: "Which database?" (PostgreSQL, SQLite), "Which cache?" (Redis, Memcached)
    record = answer_record(claude_pending, action="submit", answerer=WIDGET, at=AT,
                           answers={"1": AnswerValue(("PostgreSQL",)), "2": AnswerValue(text="none for now")})
    assert record["outcome"] == "answered" and record["tool_name"] == "AskUserQuestion"
    assert record["answerer"] == {"source": "widget", "session_id": None}
    assert [(q["id"], q["status"], q["options"], q["text"]) for q in record["questions"]] == [
        ("1", "answered", ["PostgreSQL"], None), ("2", "answered", [], "none for now")]

def test_claude_partial_marks_the_rest_skipped():
    record = answer_record(claude_pending, action="partial", answers={"1": AnswerValue(("SQLite",))}, answerer=WIDGET, at=AT)
    assert record["outcome"] == "partial"
    assert [q["status"] for q in record["questions"]] == ["answered", "skipped"]

def test_cancel_declines_every_question():
    record = answer_record(claude_pending, action="cancel", answers={}, answerer=WIDGET, at=AT)
    assert record["outcome"] == "declined" and {q["status"] for q in record["questions"]} == {"skipped"}

def test_multi_select_keeps_a_label_that_contains_a_comma():
    # multi_pending: one multiSelect question with options "A, B" and "C"
    record = answer_record(multi_pending, action="submit", answers={"1": AnswerValue(("A, B", "C"))}, answerer=WIDGET, at=AT)
    assert record["questions"][0]["options"] == ["A, B", "C"]

def test_a_secret_answer_keeps_no_value():
    # secret_pending: Codex toolRequestUserInput, question id "pin", isSecret True
    record = answer_record(secret_pending, action="submit", answers={"pin": AnswerValue(text="hunter2")}, answerer=WIDGET, at=AT)
    assert record["questions"][0]["status"] == "secret"
    assert b"hunter2" not in orjson.dumps(record)

def test_split_values_separates_labels_from_free_text():
    question = {"options": [{"label": "Yes", "value": "Yes"}]}
    assert split_values(question, ["Yes"]) == AnswerValue(("Yes",))
    assert split_values(question, ["maybe"]) == AnswerValue(text="maybe")
    assert split_values(question, [" "]) == AnswerValue()

def test_selections_from_ui_rejects_any_other_shape():
    assert selections_from_ui({"1": {"options": ["A"], "text": None}}) == {"1": AnswerValue(("A",))}
    for raw in (None, [], {"1": "A"}, {"1": {"options": "A", "text": None}}, {1: {"options": [], "text": None}}):
        assert selections_from_ui(raw) is None

def test_elicitation_accept_maps_labels_and_values():
    # form_pending message "Pick a target"; properties in order: env (enum ["p", "s"] + enumNames ["Prod", "Staging"]),
    # tags (array, items.enum ["x", "y"]), mode (oneOf [{"const": "a", "title": "Auto"}]), confirm (boolean),
    # count (integer), note (string)
    record = elicitation_record(form_pending, {"action": "accept", "content": {
        "env": "s", "tags": ["x", "y"], "mode": "a", "confirm": False, "count": 3}}, at=AT)
    assert record["outcome"] == "partial" and record["message"] == "Pick a target"
    assert [(q["id"], q["status"], q["options"], q["text"], q["value"]) for q in record["questions"]] == [
        ("env", "answered", ["Staging"], None, None), ("tags", "answered", ["x", "y"], None, None),
        ("mode", "answered", ["Auto"], None, None), ("confirm", "answered", [], None, False),
        ("count", "answered", [], None, 3), ("note", "skipped", [], None, None)]

@pytest.mark.parametrize("action", ["decline", "cancel"])
def test_elicitation_decline_and_cancel_are_declined(action):
    assert elicitation_record(form_pending, {"action": action}, at=AT)["outcome"] == "declined"

def test_interrupted_record_has_no_answerer():
    record = interrupted_record(claude_pending, at=AT)
    assert record["outcome"] == "interrupted" and record["answerer"] is None
    assert record["answered_at"] == AT and {q["status"] for q in record["questions"]} == {"skipped"}

@pytest.mark.parametrize("tool_name,request_type,question_id,expected", [
    ("AskUserQuestion", "ask_user_question", None, True),
    ("toolRequestUserInput", "ask_user_question", "q1", True),
    ("toolRequestUserInput", "ask_user_question", "mcp_tool_call_approval_c1", False),
    ("elicitationForm", "ask_user_question", None, True),
    ("elicitationUrl", "ask_user_question", None, False),
    ("planImplementation", "ask_user_question", None, False),
    ("AskUserQuestion", "hybrid_terminal", None, False),
    ("Bash", "tool_approval", None, False),
])
def test_is_recorded_question(tool_name, request_type, question_id, expected): ...

def test_a_malformed_tool_input_never_raises():
    for tool_input in ({}, {"questions": "x"}, {"questions": [None, 3]}, {"requestedSchema": {"properties": []}}):
        ...  # answer_record, elicitation_record and interrupted_record each return a dict
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_question_answers.py -q`
Expected: FAIL (`ModuleNotFoundError: twicc.providers.question_answers`).

- [ ] **Step 3: Implement `src/twicc/providers/question_answers.py`** with the interfaces and rules above. The module docstring points to the spec.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_question_answers.py -q && uvx ruff check src/twicc/providers/question_answers.py tests/test_question_answers.py`
Expected: PASS, no lint error.

- [ ] **Step 5: Commit (on the user's request only)**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/providers/question_answers.py tests/test_question_answers.py
git commit -m "feat(timeline): build provider-neutral question answer records"
```

---

### Task 2: Codex async answer records at send preparation

**Files:**
- Modify: `src/twicc/providers/codex/async_questions.py` (next to `format_question_answers`)
- Modify: `src/twicc/core/services/async_questions.py` (`prepare_question_send`; one new reader)
- Test: `tests/test_async_question_state.py`

**Interfaces:**
- Consumes: Task 1 `entry_payload`, `AnswerValue`, `WIDGET`, `ASYNC_TOOL_NAME`.
- Produces:
  - `async_answer_records(batches: list[dict], answers: list[dict], *, at: str) -> list[dict]` in `twicc.providers.codex.async_questions`
  - `submission_answers(session_id: str, client_id: str) -> tuple[list[dict], str] | None` in `twicc.core.services.async_questions`
  - The submission data keys `answer_records` (list) and `typed_text` (str), present only when the send carried a structured payload.

Rules:
- `async_answer_records`: order the batches like `format_question_answers` does (`_ordered` when every batch has `at`), and the questions by `index`. One record per batch: `request_id` = `item_id`, `tool_name` = `ASYNC_TOOL_NAME`, `answerer` = widget, `message` = `None`, `answered_at` = `at`. Entry: `id` = `str(index)`, `question` = `title`, `header` = `""`, options as labels. An answer of kind `option` → `options=[value]`; `other` → `text=value`; no answer → `skipped`. Outcome: all → `answered`, some → `partial`, none → `skipped`.
- `prepare_question_send`: only when `response is not None`, add `answer_records = async_answer_records(<snapshot batches whose item_id is in response["batch_ids"]>, answers, at=at)` and `typed_text = text` to the `submission` dict, before `_merge`. The retry path (stored fact) returns the stored data unchanged.
- `submission_answers`: read the raw stored `AsyncQuestionState.state` (no reduce, no write). Return `None` unless `facts[f"send:{client_id}"]` exists, its `data["client_message_id"] == client_id`, and `data["answer_records"]` is a non-empty list. Return deep copies, and `data.get("typed_text") or ""`.

- [ ] **Step 1: Write the failing tests** in `tests/test_async_question_state.py`, with its `question`, `end`, `response`, `prepare`, `state` and `at` helpers.

```python
def test_prepare_stores_answer_records_and_typed_text(session):
    service.merge_question_facts(session.id, [question(), end()])
    prepared = prepare(session, payload=response(answers=[{"item_id": "q1", "index": 0, "kind": "option", "value": "Yes"}]))
    assert prepared.submission["typed_text"] == "Hello"
    assert state(session)["facts"]["send:send-1"]["data"]["answer_records"] == [{
        "request_id": "q1", "tool_name": "request_user_input_async", "outcome": "answered", "answered_at": at(4),
        "answerer": {"source": "widget", "session_id": None}, "message": None,
        "questions": [{"id": "0", "header": "", "question": "Keep the menu?", "description": None,
                       "status": "answered", "options": ["Yes"], "text": None, "value": None}]}]

def test_an_unanswered_batch_in_the_send_is_skipped(session):
    service.merge_question_facts(session.id, [question(), end()])
    prepare(session, payload=response(answers=[]))
    assert state(session)["facts"]["send:send-1"]["data"]["answer_records"][0]["outcome"] == "skipped"

def test_a_plain_send_stores_no_answer_record(session):
    service.merge_question_facts(session.id, [question(), end()])
    prepare(session, payload=None)
    assert "answer_records" not in state(session)["facts"]["send:send-1"]["data"]

def test_submission_answers_reads_the_exact_send(session):
    service.merge_question_facts(session.id, [question(), end()])
    prepare(session, payload=response(answers=[{"item_id": "q1", "index": 0, "kind": "other", "value": "Later"}]))
    records, typed = service.submission_answers(session.id, "send-1")
    assert records[0]["questions"][0]["text"] == "Later" and typed == "Hello"
    assert service.submission_answers(session.id, "other-id") is None

def test_accepting_the_send_keeps_its_answer_records(session):
    service.merge_question_facts(session.id, [question(), end()])
    prepared = prepare(session, payload=response(answers=[{"item_id": "q1", "index": 0, "kind": "option", "value": "No"}]))
    service.accept_question_send(session.id, prepared.submission)
    assert service.submission_answers(session.id, "send-1")[0][0]["questions"][0]["options"] == ["No"]
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_async_question_state.py -q`
Expected: the five new tests FAIL (`KeyError: 'answer_records'` / `AttributeError: submission_answers`); the old tests PASS.

- [ ] **Step 3: Implement** `async_answer_records`, the two `prepare_question_send` keys, and `submission_answers`.

- [ ] **Step 4: Run to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_async_question_state.py tests/test_codex_async_question_send.py tests/test_async_question_api.py -q`
Expected: PASS.

- [ ] **Step 5: Commit (on the user's request only)**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/providers/codex/async_questions.py src/twicc/core/services/async_questions.py tests/test_async_question_state.py
git commit -m "feat(timeline): keep codex async answer records with the send"
```

---

### Task 3: Payload fields, agent capture and the `ended` row

**Files:**
- Modify: `src/twicc/core/timeline.py` (`AwaitingInputEndedData`, `MessageSentData`, `SCHEMA_VERSION`)
- Modify: `src/twicc/agent/base_agent.py` (`__init__`, `_await_pending_request`, `resolve_pending_request`, two new methods)
- Modify: `src/twicc/agent/base_manager.py` (`resolve_pending_request`, near line 310)
- Modify: `src/twicc/providers/claude_code/agent/hybrid/agent.py` (`resolve_pending_request`, near line 971)
- Modify: `src/twicc/agent/timeline_hooks.py` (`record_process_changes`, `record_process_ended`)
- Test: `tests/test_timeline_question_answers.py` (new)

**Interfaces:**
- Consumes: Task 1 `is_recorded_question`, `interrupted_record`.
- Produces:
  - `AwaitingInputEndedData.answers: list | None = None`; `MessageSentData.answers: list | None = None`; `MessageSentData.answers_typed_text: str | None = None`; `SCHEMA_VERSION = 6`.
  - `BaseAgent.resolve_pending_request(self, request_id: str, response: Any, *, answer_record: dict | None = None) -> bool`
  - `BaseAgentManager.resolve_pending_request(self, session_id: str, request_id: str, response: Any, *, answer_record: dict | None = None) -> bool`, which forwards `answer_record=`
  - `HybridClaudeAgent.resolve_pending_request(self, request_id: str, response: Any, *, answer_record: dict | None = None) -> bool`
  - `BaseAgent._capture_question_answer(self, request_id: str, answer_record: dict | None) -> None`
  - `BaseAgent.drain_question_answer_records(self, *, at: str, final: bool = False) -> list[dict] | None`

Rules:
- `validate_data`: pop `answers` (both kinds) and `answers_typed_text` when they are `None`, next to the existing `error_ui_message` rule, so that rows without answers keep their stored shape (`tests/test_timeline_process_hooks.py:98`, `tests/test_timeline_service.py:145`, `tests/test_timeline_enums_sync.py:53` compare whole payloads and must pass unchanged).
- `BaseAgent.__init__`: `self._open_questions: dict[str, PendingRequest] = {}` and `self._question_answer_records: list[dict] = []`, next to `auto_denied_request_ids`.
- `_await_pending_request`: after it stores the request, `if is_recorded_question(request): self._open_questions[request.request_id] = request` (lazy import inside the method). Its `finally` does not touch the two new fields.
- `resolve_pending_request` (base and hybrid): on a successful resolution only, call `self._capture_question_answer(request_id, answer_record)`. A failed resolution changes nothing.
- Capture order: the record must be captured **before** the request leaves `_pending_requests`, so that a worker-thread drain never sees the request gone without its record. The base agent already does this (its `finally` pops later). The hybrid agent pops first today (`hybrid/agent.py` around line 980): check `request_id in self._pending_requests`, capture, then pop.
- `_capture_question_answer`: pop `request_id` from `_open_questions`; append the record when it is not `None`.
- `drain_question_answer_records(at=..., final=...)`. The hooks run on a worker thread (`asyncio.to_thread`, `base_manager.py` around line 1967) while the event loop can open or resolve questions, so the drain never iterates a live container:
  - Swap the records list (`records, self._question_answer_records = self._question_answer_records, []`).
  - Iterate over `list(self._open_questions)`. Pop and turn into `interrupted_record(pending, at=at)` only the ids absent from `self._pending_requests`, or every id when `final=True`. A question still pending stays open.
  - Return `records + interrupted`, or `None` when empty. The hybrid agent never fills `_open_questions`, so it never produces `interrupted`.
- `record_process_changes`: compute `now = timezone.now()` once and pass it to `_write`. On **every** call with `new_awaiting` false, call the agent's drain (`getattr(agent, "drain_question_answer_records", None)`, only when callable) with `at=now.isoformat()`, **before** the `prev is None or not _enabled(agent)` early return. Attach the list as `answers` to the `AWAITING_INPUT_ENDED` spec when one is written; otherwise discard it. A question resolved before its wait was ever persisted (no `started` / `ended` row) therefore never lands on a later, unrelated row. The auto-deny handling stays as it is.
- `record_process_ended`: when `prev.awaiting` is true, drain with `at=now.isoformat()` and `final=True` (on DEAD the future's `finally` may not have cleared `_pending_requests` yet), and attach the list to the `AWAITING_INPUT_ENDED` spec the same way.
- Tests that use a real `_Agent`: drive the futures inside `asyncio.run(...)`, then call the hooks **after** the loop returns. A hook called inside the loop raises `SynchronousOnlyOperation`, which `_never_raises` swallows, so a "no row" assertion would pass for the wrong reason.

- [ ] **Step 1: Write the failing tests** in `tests/test_timeline_question_answers.py`.
  - Agent-level tests copy the minimal `_Agent(BaseAgent)` of `tests/test_auto_deny.py`.
  - Hook tests copy the `SimpleNamespace` agent and the `ProcessSnapshot` use of `tests/test_timeline_provider.py::test_an_auto_denied_wait_ends_with_the_auto_denied_reason` (`pytest.mark.django_db`, a `Project` fixture).

```python
def test_an_answered_question_is_drained_once():
    agent, record = _make_agent(), {"request_id": "q-1", "outcome": "answered"}
    async def run():
        task = asyncio.create_task(agent._await_pending_request(_question("q-1")))
        await asyncio.sleep(0)
        assert agent.resolve_pending_request("q-1", "RESPONSE", answer_record=record)
        assert await task == "RESPONSE"
    asyncio.run(run())
    assert agent.drain_question_answer_records(at=AT) == [record]
    assert agent.drain_question_answer_records(at=AT) is None

def test_a_cancelled_question_drains_as_interrupted():
    # cancel the awaiting task -> drain returns one record, outcome "interrupted", answered_at == AT

def test_a_resolution_without_record_is_not_interrupted():
    # resolve with answer_record=None -> drain returns None

def test_a_tool_approval_is_never_recorded():
    # a Bash tool_approval request, cancelled -> drain returns None

def test_a_failed_resolution_keeps_the_question_open():
    # resolve_pending_request("unknown", ...) returns False; cancelling q-1 afterwards still drains "interrupted"

def test_a_still_pending_question_is_not_drained():
    # q-1 awaiting (inside the loop, still in agent._pending_requests): drain(at=AT) returns None and q-1 stays open;
    # drain(at=AT, final=True) returns one "interrupted" record

def test_a_hybrid_gui_answer_is_recorded_and_a_terminal_reap_is_not():
    # HybridClaudeAgent built like tests/test_hybrid_pending_tool_input.py::make_agent, with `_finalize_gui_answer`
    # and `_janitor_files` patched (AsyncMock), inside asyncio.run:
    # pending "n-1" (AskUserQuestion) in agent._pending_requests -> resolve_pending_request("n-1", allow, answer_record=rec)
    # -> drain == [rec]; pending "n-2" -> agent._clear_all_pendings("reap") -> drain is None

@pytest.mark.django_db
def test_the_ended_row_carries_the_drained_records(project):
    agent = SimpleNamespace(..., drain_question_answer_records=lambda at: [{"request_id": "q-1", "outcome": "answered"}])
    record_process_changes(agent, ProcessSnapshot("assistant_turn", True, None),
                           new_state="assistant_turn", new_awaiting=False, new_work=None)
    ended = TimelineEvent.objects.get(session_id=agent.session_id, kind=TimelineKind.AWAITING_INPUT_ENDED)
    assert ended.data["answers"] == [{"request_id": "q-1", "outcome": "answered"}]

@pytest.mark.django_db
def test_an_ended_row_without_records_has_no_answers(project):
    # drain returns None -> "answers" not in ended.data

@pytest.mark.django_db
def test_a_record_resolved_before_its_wait_is_discarded(project):
    # drain returns [record] on record_process_changes(prev awaiting False -> new_awaiting False): no row written;
    # a later prev awaiting True -> False with drain returning None -> "answers" not in that ended row's data

@pytest.mark.django_db
def test_a_record_waits_for_the_end_of_a_shared_interval(project):
    # a real _Agent(session_id="shared", project_id=project.id, ...): a question and a Bash approval pending;
    # the question resolved with a record -> record_process_changes(prev awaiting True, new_awaiting True) writes no row;
    # the approval resolved -> record_process_changes(prev awaiting True, new_awaiting False)
    # -> exactly one awaiting_input.ended row, with data["answers"] == [record]

@pytest.mark.django_db
def test_death_with_an_open_question_records_interrupted(project):
    # a real _Agent with an open question (await task started inside asyncio.run, not resolved; the loop then
    # returns), the request put back in agent._pending_requests to mimic a finally that has not run yet;
    # record_process_ended(agent, ProcessSnapshot("assistant_turn", True, None))
    # -> the awaiting_input.ended row has data["answers"][0]["outcome"] == "interrupted"

def test_an_ephemeral_agent_still_drains_when_its_wait_ends():
    # SimpleNamespace(ephemeral=True, drain_question_answer_records=MagicMock(return_value=None), ...)
    # record_process_changes(prev awaiting True -> False) calls the drain once and writes no row

def test_the_payload_fields_validate():
    assert validate_data(TimelineKind.AWAITING_INPUT_ENDED, {"answers": [{"x": 1}]})["answers"] == [{"x": 1}]
    assert "answers" not in validate_data(TimelineKind.AWAITING_INPUT_ENDED, {})
    message = {"text": "t", "source_refs": [], "source_line": 1}
    assert validate_data(TimelineKind.USER_MESSAGE_SENT, {**message, "answers": [], "answers_typed_text": "t"})["answers_typed_text"] == "t"
    assert {"answers", "answers_typed_text"}.isdisjoint(validate_data(TimelineKind.USER_MESSAGE_SENT, message))
    assert SCHEMA_VERSION == 6
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_question_answers.py -q`
Expected: FAIL (`TypeError: unexpected keyword argument 'answer_record'`, `AttributeError: drain_question_answer_records`, unknown payload key `answers`).

- [ ] **Step 3: Implement** the payload fields, the agent state and methods, the manager and hybrid signatures, and the two hook changes.

- [ ] **Step 4: Run to verify they pass, with the neighbouring suites**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_question_answers.py tests/test_timeline_process_hooks.py tests/test_timeline_provider.py tests/test_timeline_transitions.py tests/test_auto_deny.py tests/test_hybrid_pending_tool_input.py tests/test_timeline_model.py tests/test_timeline_service.py tests/test_timeline_enums_sync.py tests/test_timeline_messages.py -q`
Expected: PASS.

- [ ] **Step 5: Commit (on the user's request only)**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/core/timeline.py src/twicc/agent/base_agent.py src/twicc/agent/base_manager.py src/twicc/providers/claude_code/agent/hybrid/agent.py src/twicc/agent/timeline_hooks.py tests/test_timeline_question_answers.py
git commit -m "feat(timeline): store question answers on the awaiting_input.ended row"
```

---

### Task 4: Build the records at the answer entry points

**Files:**
- Modify: `src/twicc/providers/claude_code/ws.py` (the elicitation branch near line 317, the `ask_user_question` branch near line 370, the final resolve near line 424)
- Modify: `src/twicc/providers/codex/ws.py` (`_handle_pending_request_response`, near line 166)
- Modify: `src/twicc/core/services/pending_question.py` (`answer_pending_question_from_payload`, near line 312)
- Modify: `src/twicc/core/services/timeline_feed.py` (`cited_session_ids`, near line 394)
- Test: `tests/test_claude_ws_question_responses.py`, `tests/test_codex_ws_responses.py`, `tests/test_pending_question_services.py`, `tests/test_timeline_api.py`

**Interfaces:**
- Consumes: Task 1 (`is_recorded_question`, `recorded_questions`, `split_values`, `answer_record`, `selections_from_ui`, `elicitation_record`, `Answerer`, `WIDGET`); Task 3 `resolve_pending_request(..., answer_record=...)`.
- Produces: every call to `manager.resolve_pending_request` in `claude_code/ws.py`, `codex/ws.py` and `core/services/pending_question.py` passes `answer_record=` (a dict or `None`). `cited_session_ids` cites CLI answerers. This task reads the widget payload field `selections` (sent from Task 6).

Rules:
- Time: `datetime.now(UTC).isoformat()` at the call site.
- **The record never blocks the answer.** At every entry point, build the record inside `try` / `except Exception`: a failure is logged (`logger.exception`) and gives `answer_record=None`. The resolve call always runs. These handlers run inside the WebSocket consumer, where an exception drops the connection and strands the request.
- Every entry point builds a record only when `is_recorded_question(pending)` is true. A Claude pending degraded to `hybrid_terminal` by the GUI expiry, or any other non-recorded pending, gives `answer_record=None`.
- `cited_session_ids`: also cite every non-empty `str` `answers[*].answerer.session_id` of `awaiting_input.ended` rows (guard every level with `isinstance`), so that the side table gives the CLI answerer its title and link.
- Claude `ask_user_question`: `cancel` → `answer_record(matching, action="cancel", answers={}, answerer=WIDGET, at=...)`. `submit` / `partial` → `selections_from_ui(content.get("selections"))`; `None` → no record; else `answer_record(matching, action=action, answers=selections, answerer=WIDGET, at=...)`. The `PermissionResult` is built exactly as today.
- Claude elicitation: look the pending request up the same way as the `ask_user_question` branch. Record = `elicitation_record(pending, response, at=...)` when the pending exists and `is_recorded_question(pending)`, else `None`. A safe-default response gives a `declined` record (spec §7.1 limit).
- Codex: once the response is final (built, or the safe default), look the pending request up through `manager.get_agent_info(session_id)`. No pending, `not is_recorded_question(pending)`, or `pending.tool_name != tool_name` → `None`. `elicitationForm` → `elicitation_record`. `toolRequestUserInput` → an empty `response["answers"]` gives `action="cancel"`; otherwise `action="submit"` with `{qid: split_values(question, entry["answers"])}` over `recorded_questions(pending)`.
- CLI service: build the record once `translator_action` is known, before the resolve call: `answers = {qid: split_values(question, values)}` over `recorded_questions(pending)`, `answerer = Answerer("cli", payload.get("caller_session_id"))`. `cancel` → `answers={}`.

- [ ] **Step 1: Write the failing tests.**

`tests/test_claude_ws_question_responses.py`: reuse `_answer`, and read `manager.resolve_pending_request.await_args.kwargs["answer_record"]`. Let `_answer` also return the manager if needed, without changing the existing assertions.

```python
def test_submit_passes_a_record_with_structured_selections(pending):
    # action submit, answers {"Which database?": "PostgreSQL", "Which cache?": "Redis"},
    # selections {"1": {"options": ["PostgreSQL"], "text": None}, "2": {"options": ["Redis"], "text": None}}
    # -> record["outcome"] == "answered", record["questions"][0]["options"] == ["PostgreSQL"]
    # -> the response equals the one of test_submit_allows_with_the_stored_questions

def test_missing_selections_pass_no_record(pending):
    # action submit, answers only -> kwargs["answer_record"] is None, response unchanged

def test_cancel_passes_a_declined_record(pending):
    # action cancel -> record["outcome"] == "declined"

def test_an_elicitation_answer_passes_its_record():
    # elicitationForm pending in get_agent_info; content {"tool_name": "elicitationForm", "action": "accept", "content": {...}}
    # -> record["tool_name"] == "elicitationForm"

def test_a_degraded_hybrid_question_still_resolves_without_record():
    # the pending has request_type "hybrid_terminal", tool_name AskUserQuestion; action submit with selections
    # -> resolve_pending_request awaited once, kwargs["answer_record"] is None

def test_a_failing_record_builder_never_blocks_the_answer(monkeypatch):
    # monkeypatch the builder used by the handler to raise RuntimeError -> resolve still awaited, answer_record None
```

`tests/test_codex_ws_responses.py`: give `_dispatch` an optional `pendings` argument that sets `manager.get_agent_info.return_value = MagicMock(pending_requests=pendings)`.

```python
def test_codex_answer_passes_a_record(self, handler):
    # toolRequestUserInput pending, questions [{"id": "db", "question": "Which?", "options": [{"label": "PG"}], "isOther": True}]
    # content answers {"db": {"answers": ["PG"]}} -> record["questions"][0]["options"] == ["PG"], outcome "answered"

def test_codex_dismiss_passes_a_declined_record(self, handler):
    # answers {} -> outcome "declined"

def test_codex_secret_answer_is_not_recorded(self, handler):
    # question isSecret, answer "hunter2" -> status "secret", b"hunter2" not in orjson.dumps(record)

def test_codex_approval_passes_no_record(self, handler):
    # commandExecution pending -> kwargs["answer_record"] is None
```

`tests/test_pending_question_services.py`: reuse `run` and `claude_pending`.

```python
def test_a_cli_answer_records_the_calling_session():
    # answers {"1": ["Redis", "Memcached"]} on the multiSelect pending, caller_session_id "other-session"
    # -> record["answerer"] == {"source": "cli", "session_id": "other-session"}, options == ["Redis", "Memcached"]

def test_a_cli_cancel_records_declined():
    # action cancel -> record["outcome"] == "declined", answerer source "cli"
```

`tests/test_timeline_api.py` (next to `test_the_side_table_holds_every_cited_session_by_event_by_actor_ref_and_by_spawned_by`):

```python
def test_the_side_table_holds_the_cli_answerer_of_a_question(projects):
    # an awaiting_input.ended row with data {"answers": [{"answerer": {"source": "cli", "session_id": "<other>"}}]}
    # -> "<other>" is in cited_session_ids([row]); malformed answers ("x", [None], [{"answerer": 3}]) cite nothing more
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_claude_ws_question_responses.py tests/test_codex_ws_responses.py tests/test_pending_question_services.py tests/test_timeline_api.py -q`
Expected: the new tests FAIL (`KeyError: 'answer_record'`); the old tests PASS.

- [ ] **Step 3: Implement** the three entry points and the `cited_session_ids` extension.

- [ ] **Step 4: Run to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_claude_ws_question_responses.py tests/test_codex_ws_responses.py tests/test_pending_question_services.py tests/test_pending_question_cli.py tests/test_claude_elicitation.py tests/test_claude_ws_approval_permissions.py tests/test_timeline_api.py -q`
Expected: PASS.

- [ ] **Step 5: Commit (on the user's request only)**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/providers/claude_code/ws.py src/twicc/providers/codex/ws.py src/twicc/core/services/pending_question.py src/twicc/core/services/timeline_feed.py tests/test_claude_ws_question_responses.py tests/test_codex_ws_responses.py tests/test_pending_question_services.py tests/test_timeline_api.py
git commit -m "feat(timeline): record question answers from the widgets and the CLI"
```

---

### Task 5: Attach async answers to the `user_message.sent` row

**Files:**
- Modify: `src/twicc/core/services/timeline_messages.py` (`_capture`, before the `record_event_sync` call of the `else` branch)
- Test: `tests/test_timeline_messages.py`

**Interfaces:**
- Consumes: Task 2 `submission_answers`; Task 3 `MessageSentData.answers` and `answers_typed_text`.
- Produces: the `user_message.sent` row of a Codex message sent with structured async answers carries `data["answers"]` and `data["answers_typed_text"]`. `data["text"]` is unchanged.

Rules:
- Only when `user` is true and `session.provider == "codex"`: take the first `NativeMessageRef` of kind `codex_client` in `aliases`. When one exists, call `submission_answers(session.id, ref.native_id)` (lazy import). When it returns a pair, set both data keys.
- No lookup for Claude, for assistant messages, or for a message without a `codex_client` ref.

- [ ] **Step 1: Write the failing tests** in `tests/test_timeline_messages.py`, with the `live_session` fixture (Codex only; skip Claude like `test_codex_async_question_and_client_alias`).

```python
def test_codex_async_answers_attach_to_their_message(live_session):
    f = live_session
    if f.provider != 'codex':
        pytest.skip('Codex protocol')
    AsyncQuestionState.objects.create(session=f.session, state={"schema": 1, "revision": 1, "batches": {}, "facts": {
        "send:client": {"key": "send:client", "kind": "user_submission", "at": "2026-11-18T12:00:00Z", "turn_id": None,
                        "item_id": None, "line": None, "data": {"request_id": "client", "client_message_id": "client",
                        "answer_records": [RECORD], "typed_text": "and also this"}}}})
    f.append(f.message('u', 'formatted answers\n\nand also this', user=True, clientId='client'))
    data = f.events()[0].data
    assert data['answers'] == [RECORD] and data['answers_typed_text'] == 'and also this'
    assert data['text'] == 'formatted answers\n\nand also this'

def test_a_message_without_an_exact_send_has_no_answers(live_session):
    # same state, message clientId 'someone-else' -> 'answers' not in data and 'answers_typed_text' not in data

def test_a_plain_send_has_no_answers(live_session):
    # send fact without answer_records -> 'answers' not in data
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_messages.py -q -k answers`
Expected: `test_codex_async_answers_attach_to_their_message` FAILS (`KeyError: 'answers'`); the two "no answers" tests already pass (they pin the absence).

- [ ] **Step 3: Implement** the lookup in `_capture`.

- [ ] **Step 4: Run to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_messages.py tests/test_timeline_message_origins.py tests/test_timeline_message_associations.py -q`
Expected: PASS.

- [ ] **Step 5: Commit (on the user's request only)**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/core/services/timeline_messages.py tests/test_timeline_messages.py
git commit -m "feat(timeline): attach codex async answers to their user message"
```

---

### Task 6: The Claude widget sends structured selections

**Files:**
- Create: `frontend/src/utils/questionSelections.js`
- Create: `frontend/src/utils/questionSelections.test.js`
- Modify: `frontend/src/components/session/detail/items/claude_code/PendingRequestBody.vue` (`handleSubmitQuestions` and `handleSubmitPartial`, near lines 890-912)

**Interfaces:**
- Consumes: the component state `questions`, `otherActive`, `otherTexts`, `questionSelections`, with the same rules as `getQuestionAnswer`.
- Produces: `buildQuestionSelections(questions, { otherActive, otherTexts, questionSelections }) -> Object<string, {options: string[], text: string|null}>`, keyed by the 1-based index as a string (the ids of `normalize_pending_request`). The `submit` and `partial` payloads gain `selections: buildQuestionSelections(...)`. `answers` stays exactly as today. `respondToPendingRequest` (`frontend/src/providers/claude_code/ws.js`) spreads the payload, so the field reaches the backend unchanged.

Rules: "Other" active with a trimmed non-empty text → `{options: [], text}`; "Other" active and empty → omitted; multi-select → `{options: [...set], text: null}` when the set is not empty; single-select → `{options: [value], text: null}` when set; unanswered → omitted.

- [ ] **Step 1: Write the failing test** `frontend/src/utils/questionSelections.test.js`:

```js
test('selections keep each label apart and key questions by 1-based id', () => {
    const questions = [{ question: 'A?', multiSelect: true }, { question: 'B?' }, { question: 'C?' }, { question: 'D?' }]
    const selections = buildQuestionSelections(questions, {
        otherActive: { 2: true, 3: true }, otherTexts: { 2: '  mine  ', 3: '   ' },
        questionSelections: { 0: new Set(['X, Y', 'Z']), 1: 'Only' },
    })
    assert.deepEqual(selections, {
        1: { options: ['X, Y', 'Z'], text: null }, 2: { options: ['Only'], text: null }, 3: { options: [], text: 'mine' },
    })
})
```

In the same test file, pin the wiring by reading the component source (same technique as `frontend/src/styles/question-options-motion.test.js`):

```js
test('the submit and partial payloads carry the selections', () => {
    const source = readFileSync(new URL('../components/session/detail/items/claude_code/PendingRequestBody.vue', import.meta.url), 'utf8')
    for (const action of ['submit', 'partial']) {
        const block = source.slice(source.indexOf(`action: '${action}'`), source.indexOf('})', source.indexOf(`action: '${action}'`)))
        assert.match(block, /selections: buildQuestionSelections\(/)
    }
})
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/questionSelections.test.js`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement** the helper and add `selections` to the two payloads.

- [ ] **Step 4: Run to verify it passes**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/questionSelections.test.js`
Expected: PASS.

- [ ] **Step 5: Commit (on the user's request only)**

```bash
cd /home/twidi/dev/twicc-poc && git add frontend/src/utils/questionSelections.js frontend/src/utils/questionSelections.test.js frontend/src/components/session/detail/items/claude_code/PendingRequestBody.vue
git commit -m "feat(questions): send structured selections with claude answers"
```

---

### Task 7: Show the answers in the timeline and the chat

**Files:**
- Create: `frontend/src/utils/timeline/answerRecords.js` (validity helper, no i18n import)
- Create: `frontend/src/utils/timeline/questionAnswers.js`, `frontend/src/utils/timeline/questionAnswers.test.js`
- Create: `frontend/src/components/timeline/TimelineQuestionAnswers.vue`
- Modify (test harnesses): `frontend/src/components/session/detail/SessionEventNotice.test.js`, `frontend/src/components/timeline/timelineSummary.test.js`
- Modify: `frontend/src/utils/timeline/describeEvent.js` (`AWAITING`, `describeAwaiting`, the `user_message.sent` case, the `describeEvent` return value, the `EventViewModel` typedef)
- Modify: `frontend/src/utils/timeline/messageSnapshot.js` (`describeMessageSnapshot`)
- Modify: `frontend/src/components/timeline/TimelineEventLine.vue` (render the block)
- Modify: `frontend/src/components/timeline/TimelineEventRow.vue` (`hasMessageText`, near line 63)
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`
- Test: `frontend/src/utils/timeline/describeEvent.test.js`, `frontend/src/utils/timeline/messageSnapshot.test.js`, `frontend/src/components/timeline/TimelineEventRow.test.js`

**Interfaces:**
- Consumes: the payloads of Task 3 and Task 5; `sessionMention` (`frontend/src/utils/timeline/sessions.js`); `messageParts` and `textPart` (`frontend/src/utils/timeline/parts.js`); an own-key lookup (`Object.hasOwn`, like the local `lookup` of `describeEvent.js`, which is not exported); `TimelineWordingPart.vue`.
- Produces:
  - `validAnswerRecords(raw) -> Array<Object> | null` in `answerRecords.js`: the plain-object records whose `questions` is an array; `null` when there is none.
  - `describeQuestionAnswers(records, { showOutcome, sessions }) -> Array<RecordView> | null`, where `RecordView = { key, outcome, outcomeLabel: string|null, answerer: { parts: Array } | null, message: string|null, items: Array<{ key, header: string|null, question: string, description: string|null, status, statusLabel: string|null, options: string[], text: string|null, quotedParts: Array|null, freeTextLabel: string|null, valueText: string|null }> }`
  - `EventViewModel.answers: Array<RecordView> | null`
  - `TimelineQuestionAnswers.vue`, props `records: Array` (required)

Rules:
- `validAnswerRecords` is the one validity rule. `describeQuestionAnswers`, `describeAwaiting` and `describeMessageSnapshot` all use it, so a row never hides its text without showing a block.
- `describeQuestionAnswers`:
  - Input through `validAnswerRecords`; drop entries that are not plain objects.
  - Coerce every field: a non-string `question` / `header` / `message` / `text` / `description` gives `''` (question) or `null`; a non-array `options` gives `[]`; non-string option items are dropped.
  - Outcome and status through an own-key lookup (never a plain `obj[key]`, so `"constructor"` reads nothing). An unknown outcome → no outcome label; an unknown status → shown as `skipped`.
  - `outcomeLabel` only when `showOutcome`.
  - `answerer.source === 'cli'` → `{ parts }` built with `messageParts`: `session.timeline.answers.viaCliFrom` with the `{session}` slot = `{ type: 'session', mention: sessionMention(session_id, sessions) }` when `session_id` is a non-empty string, else `session.timeline.answers.viaCli`. Anything else → `null`.
  - `quotedParts` = `messageParts('session.timeline.answers.quoted', { text: textPart(text) })` when `text` is set, else `null`. The quote marks belong to the locale, and the user's text never goes through message syntax. `freeTextLabel` when `text` is set.
  - `valueText`: a boolean → the yes/no label; a finite number → `String(value)`.
  - `statusLabel`: `skipped` → the skipped label; `secret` → the secret label.
- `describeAwaiting`, phase `ended`: when `data.request_type === 'ask_user_question'`, `validAnswerRecords(data.answers)` has exactly one record, and its outcome is one of the outcomes of the table below (own-key check), the wording and the icon follow the table and `showOutcome` is false. In every other case (no record, several records, an unknown outcome, an approval row) the current wording and icon stay and `showOutcome` is true.
- Auto-deny precedence: when `event.reason === 'auto_denied'`, the auto-deny icon (`clock`), severity (`warning`) and tag win over the table; the wording still follows the table (spec §7.1: "the question wording applies, with the auto-deny tag").
- `user_message.sent`: `answers` from `data.answers` with `showOutcome: true`; the wording is unchanged.
- `describeMessageSnapshot`: when `validAnswerRecords(data.answers)` is not `null`, `text` is `data.answers_typed_text` when it is a string, else `''`.
- `TimelineEventRow.vue`: `hasMessageText` uses `describeMessageSnapshot(kind, data).expandable` instead of reading `data.text`.
- `TimelineEventLine.vue`: render `<TimelineQuestionAnswers v-if="vm.answers" :records="vm.answers" />` inside `.timeline-row-main`, **after the wording and the badge and before the author label**: the author-run elbow (`--by::after`) assumes the author line is the last line. This file serves both the timeline and the chat (`SessionEventNotice.vue`).
- `TimelineQuestionAnswers.vue`:
  - Root: class `timeline-question-answers`, `role="group"`, `aria-label` = the answers label.
  - Per record, an optional head line: the outcome label, the answerer parts (rendered with `TimelineWordingPart`), the elicitation `message`.
  - Then one row per item: the header (small, when set), the question, its description (muted, small, under the question, when set), the answer.
  - Each option is its own element, with a real space text node between two options (a copied row must read `PostgreSQL SQLite`, never `PostgreSQLSQLite`, see `TimelineEventLine.vue` around line 180). Never join options with a comma.
  - Free text shows `quotedParts` (rendered with `TimelineWordingPart`) with the free-text tag. `skipped` and `secret` are muted, with their label.
  - Text interpolation only. Scoped styles with Web Awesome tokens; no new `wa-*` component.
- Test harnesses (`frontend/tests/helpers/scrollerComponentHarness.js` throws on an unmapped import):
  - Map `./TimelineQuestionAnswers.vue` in the `TimelineEventLine.vue` compiles of `TimelineEventRow.test.js` (around lines 51-57) and `SessionEventNotice.test.js` (around lines 21-24). The new component needs its own map for `./TimelineWordingPart.vue` and what that imports.
  - Pass the **real** `describeMessageSnapshot` (imported from the module) in the `../../utils/timeline/messageSnapshot` stub of `timelineSummary.test.js` (around line 62). A fake that does not return `expandable: true` for the summary text would make `hasMessageText` false and break the existing summary test.

Wording of a single-record `ended` row (severity `neutral`, unless auto-denied):

| Outcome | Key | Icon |
|---|---|---|
| `answered`, `skipped` | `session.timeline.answered` (existing) | `circle-check` |
| `partial` | `session.timeline.questionPartial` | `circle-check` |
| `declined` | `session.timeline.questionDeclined` | `circle-xmark` |
| `interrupted` | `session.timeline.questionInterrupted` | `circle-stop` |

New keys, added right after `session.timeline.answered` in every catalog, in this order:

| Key | en | fr | de | es | pt-BR |
|---|---|---|---|---|---|
| `session.timeline.questionPartial` | Question partly answered | Question partiellement répondue | Frage teilweise beantwortet | Pregunta respondida parcialmente | Pergunta respondida parcialmente |
| `session.timeline.questionDeclined` | Question declined | Question refusée | Frage abgelehnt | Pregunta rechazada | Pergunta recusada |
| `session.timeline.questionInterrupted` | Question left unanswered | Question restée sans réponse | Frage blieb unbeantwortet | Pregunta sin respuesta | Pergunta ficou sem resposta |
| `session.timeline.answers.label` | Answers | Réponses | Antworten | Respuestas | Respostas |
| `session.timeline.answers.outcome.answered` | Answered | Répondue | Beantwortet | Respondida | Respondida |
| `session.timeline.answers.outcome.partial` | Partly answered | Partiellement répondue | Teilweise beantwortet | Respondida parcialmente | Respondida parcialmente |
| `session.timeline.answers.outcome.skipped` | Not answered | Sans réponse | Nicht beantwortet | Sin responder | Sem resposta |
| `session.timeline.answers.outcome.declined` | Declined | Refusée | Abgelehnt | Rechazada | Recusada |
| `session.timeline.answers.outcome.interrupted` | Left unanswered | Restée sans réponse | Blieb unbeantwortet | Quedó sin respuesta | Ficou sem resposta |
| `session.timeline.answers.skipped` | skipped | ignorée | übersprungen | omitida | ignorada |
| `session.timeline.answers.secret` | answered (hidden) | répondue (masquée) | beantwortet (verborgen) | respondida (oculta) | respondida (oculta) |
| `session.timeline.answers.freeText` | free text | texte libre | Freitext | texto libre | texto livre |
| `session.timeline.answers.yes` | Yes | Oui | Ja | Sí | Sim |
| `session.timeline.answers.no` | No | Non | Nein | No | Não |
| `session.timeline.answers.viaCli` | via the CLI | via la CLI | über die CLI | vía la CLI | via CLI |
| `session.timeline.answers.viaCliFrom` | via the CLI, from {session} | via la CLI, depuis {session} | über die CLI, von {session} | vía la CLI, desde {session} | via CLI, de {session} |
| `session.timeline.answers.quoted` | “{text}” | « {text} » (U+00A0 no-break spaces, like the `«` of `fr.json`) | „{text}“ | «{text}» | “{text}” |

- [ ] **Step 1: Write the failing tests.**

`frontend/src/utils/timeline/questionAnswers.test.js`:

```js
test('a record becomes items with options apart, free text and skipped marks', () => {
    const [view] = describeQuestionAnswers([RECORD], { showOutcome: true, sessions: {} })
    assert.equal(view.outcomeLabel, 'Partly answered')
    assert.deepEqual(view.items.map(i => [i.question, i.options, i.text, i.statusLabel]), [
        ['Database?', ['PostgreSQL'], null, null], ['Strategy?', [], 'keep both', null], ['Deadline?', [], null, 'skipped']])
})
test('showOutcome false hides the outcome label', () => { /* outcomeLabel === null */ })
test('a cli answer names the calling session', () => {
    // answerer { source: 'cli', session_id: 'caller' }, sessions { caller: { title: 'Boss', ... } }
    // -> answerer.parts has a 'session' part whose mention.title === 'Boss', and text parts 'via the CLI, from '
    // answerer { source: 'cli', session_id: null } -> parts text 'via the CLI'; source 'widget' -> answerer === null
})
test('free text is quoted by the locale', () => { /* quotedParts text joined === '“keep both”', freeTextLabel 'free text' */ })
test('elicitation values read as text', () => { /* value true -> 'Yes', 3 -> '3' */ })
test('a secret entry shows no value', () => { /* statusLabel 'answered (hidden)', options [], text null, quotedParts null */ })
test('malformed answers never break a row', () => {
    for (const raw of [null, 'x', {}, [], [null], [{ questions: 'x' }]]) {
        assert.equal(describeQuestionAnswers(raw, { showOutcome: true, sessions: {} }), null)
    }
    const [view] = describeQuestionAnswers([{ outcome: 'constructor', questions: [null, 3,
        { question: 5, options: 3, status: 'toString', text: 7 }] }], { showOutcome: true, sessions: {} })
    assert.equal(view.outcomeLabel, null)
    assert.deepEqual(view.items.map(i => [i.question, i.options, i.text, i.status]), [['', [], null, 'skipped']])
})
```

`frontend/src/utils/timeline/describeEvent.test.js`:

```js
test('a single-record question row says its outcome', () => {
    // awaiting_input.ended, data { request_type: 'ask_user_question', answers: [record(outcome)] }
    // answered -> 'Question answered' / 'circle-check'; partial -> 'Question partly answered';
    // declined -> 'Question declined' / 'circle-xmark'; interrupted -> 'Question left unanswered' / 'circle-stop'
    // vm.answers[0].outcomeLabel === null
})
test('a multi-record or approval row keeps its wording and shows each outcome', () => {
    // two records -> 'Question answered', both outcomeLabels set;
    // request_type 'tool_approval' + one record -> 'Approval handled', outcomeLabel set
})
test('an auto-denied approval row with a record keeps its auto-deny wording', () => {
    // request_type 'tool_approval', reason 'auto_denied', one record -> 'Approval denied automatically', icon 'clock'
})
test('an auto-denied question row follows its outcome with the auto-deny icon', () => {
    // request_type 'ask_user_question', reason 'auto_denied', one declined record
    // -> 'Question declined', icon 'clock', severity 'warning', the "no answer in" tag kept
})
test('an unknown or malformed outcome keeps the current wording', () => {
    // answers 'x', [null], [{ outcome: 'future', questions: [] }], [{ outcome: 'constructor', questions: [] }]
    // -> 'Question answered', icon 'circle-check'; vm.answers === null for the first two
})
test('a row without answers is unchanged', () => { /* vm.answers === null, wording 'Question answered' */ })
test('a user message with async answers carries them', () => { /* vm.answers length 1, outcomeLabel set */ })
```

`frontend/src/utils/timeline/messageSnapshot.test.js`:

```js
test('a message with answers shows only the typed text', () => {
    const answers = [{ outcome: 'answered', questions: [] }]
    const vm = describeMessageSnapshot('user_message.sent', { text: '::: Answers…\n\nmine', answers, answers_typed_text: 'mine' })
    assert.equal(vm.text, 'mine')
    assert.equal(describeMessageSnapshot('user_message.sent', { text: '::: Answers…', answers, answers_typed_text: '' }).expandable, false)
})
test('invalid answers never hide the message text', () => {
    assert.equal(describeMessageSnapshot('user_message.sent', { text: 'full', answers: [{}], answers_typed_text: '' }).text, 'full')
})
```

`frontend/src/components/session/detail/SessionEventNotice.test.js` (mount like the existing notice tests of this file):

```js
test('a chat notice of an ended question shows its answers block', async () => {
    // awaiting_input.ended event with one record -> '.timeline-question-answers' exists and contains the question
})
```

`frontend/src/components/timeline/TimelineEventRow.test.js` (mount like the existing row tests of this file):

```js
test('an ended question row renders its answers block', async () => {
    // awaiting_input.ended row with one record -> '.timeline-question-answers' exists,
    // contains 'Database?' and 'PostgreSQL', and a muted 'skipped' mark
})
test('an async user message row shows the block and only the typed text', async () => {
    // user_message.sent with answers and answers_typed_text 'mine' -> block present, message text 'mine',
    // the formatted '::: Answers' text absent
})
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/timeline/questionAnswers.test.js src/utils/timeline/describeEvent.test.js src/utils/timeline/messageSnapshot.test.js src/components/timeline/TimelineEventRow.test.js src/components/session/detail/SessionEventNotice.test.js src/components/timeline/timelineSummary.test.js`
Expected: the new tests FAIL; the old tests PASS.

- [ ] **Step 3: Implement** the util, the view-model changes, the component, the two component edits and the catalog keys.

- [ ] **Step 4: Run to verify they pass, then the frontend checks**

Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test && npm run lint:i18n && node --test src/i18n/index.test.js`
Expected: PASS, no i18n error.

- [ ] **Step 5: Commit (on the user's request only)**

```bash
cd /home/twidi/dev/twicc-poc && git add frontend/src/utils/timeline/answerRecords.js frontend/src/utils/timeline/questionAnswers.js frontend/src/utils/timeline/questionAnswers.test.js frontend/src/components/timeline/TimelineQuestionAnswers.vue frontend/src/components/session/detail/SessionEventNotice.test.js frontend/src/components/timeline/timelineSummary.test.js frontend/src/utils/timeline/describeEvent.js frontend/src/utils/timeline/describeEvent.test.js frontend/src/utils/timeline/messageSnapshot.js frontend/src/utils/timeline/messageSnapshot.test.js frontend/src/components/timeline/TimelineEventLine.vue frontend/src/components/timeline/TimelineEventRow.vue frontend/src/components/timeline/TimelineEventRow.test.js frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json
git commit -m "feat(timeline): show question answers in the timeline and the chat"
```

---

### Task 8: Final verification

- [ ] **Step 1: Run the full backend suite and the lint**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest -q && uvx ruff check .`
Expected: PASS, no new lint error.

- [ ] **Step 2: Run the full frontend suite**

Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test && npm run lint:i18n`
Expected: PASS.

- [ ] **Step 3: Tell the user** that the backend needs a restart (`uv run ./devctl.py restart back`), and that only questions answered after the restart get a record (no backfill).
