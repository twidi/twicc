# Waits in Timeline Speech Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Both timeline speech readers (web and native/Android) announce that a session waits for the user (`awaiting_input.started`), with one fixed, translated sentence per kind of block, except waits armed for auto-deny, `hybrid_terminal` rows, waits already over, and rows of hidden (or excluded muted) sessions.

**Architecture:** The wait row records whether its opening request is armed for auto-deny (`auto_deny_armed`). One pure description ("is this wait row read, with which sentence key") exists twice: `src/twicc/tts/wait_speech.py` (native reader) and `frontend/src/utils/timeline/waitSpeech.js` (web reader), pinned by a parity test. Whether a wait is still open comes from one backend function, `open_waits`, that the native reader calls directly and the web reader calls through `GET /api/tts/wait-speech/`. Wait rows are fixed-text rows in both readers (never summarized, kept in final-only mode, restored after a non-fresh native recovery), and a wait reading never moves a watermark (native, web, Android checkpoint).

**Tech Stack:** Django 6 (SQLite), pytest + pytest-asyncio, Vue 3 + Pinia, vue-i18n flat-key catalogs, frontend tests with `node --test` (`node:test` + `node:assert/strict`), Kotlin (JUnit 4) for the Android policy module and the app unit tests.

**Spec:** `docs/plans/2026-11-21-timeline-speech-waits-spec.md` (binding). Context: `docs/plans/2026-11-20-timeline-speech-peer-events-spec.md` and its plan `docs/plans/2026-11-21-timeline-speech-peer-events-plan.md`, whose implementation this plan mirrors (`peer_speech.py`, `peer_speech_facts.py`, `peerSpeech.js`). Read the spec first.

## Global Constraints

- Read row: `awaiting_input.started` only, when **not** `data.auto_deny_armed is True`, `data.request_type != "hybrid_terminal"`, the wait still open at selection, and the session visible (spec §4, §6, §7, §8). `awaiting_input.ended` is never read.
- "Still open": no `awaiting_input.ended` row of the same `session_id` has a higher `id` than the `started` row (spec §7). Checked at **selection** (the queue head, just before speaking). A wait found over leaves the queue **without being consumed** and without a sentence. A started reading is never interrupted.
- Visibility: the rules of assistant messages, no exemption. Muted (`mute_on_user_turn`) only when the listener includes muted sessions; hidden never; the `hidden.ended` cutoff applies. Never align with `processStateNotifications.js` (spec §8).
- Wait rows are fixed-text rows: no summary, read in both modes, kept pending in final-only mode, restored by `pending_event_ids`.
- A wait reading moves **no** watermark: native `TimelineListener.started`, web `rememberStart`, Android `checkpoint` / `checkpointEvents` (spec §9).
- Sentence keys and texts (spec §5.2), catalog prefix `session.timelineSpeech.wait.`, in this order: `question`, `form`, `link`, `planReady`, `planApproval`, `autoReview`, `command`, `files`, `web`, `permissions`, `mcpTool`, `approval`, `request`. No slot in any sentence.
- Payload field: `auto_deny_armed: bool | None = None` on `AwaitingInputStartedData` **and** `AwaitingInputEndedData`, stored only when true (dropped when `None` on both types). `SCHEMA_VERSION` 8 → 9.
- Native protocol: new `listen` field `wait_texts`, validated like `peer_texts` (object of at most `MAX_PEER_TEXTS` = 64 entries, keys `[A-Za-z]{1,64}`, non-empty strings ≤ 1024). The native reader keeps only keys of `DEFAULT_WAIT_TEXTS`. English fallback per missing key. Candidate frame of a wait reading: `"wait": True`.
- The CLI/MCP documentation lists no payload field of `awaiting_input.*` (checked: `twicc-timeline/SKILL.md`, `SKILLS-AND-CLI.md`, `src/twicc/mcp/descriptions.py`). No doc change, so no plugin version bump.
- All UI text through i18n in the 5 catalogs `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`, following `docs/i18n-glossary.md` and the register: fr "vous", es "tú", de "du", pt-BR "você". Keep the new keys together, right after `session.timelineSpeech.peer.reconnectWithdrawn`, in the same order in every catalog.
- `orjson`, never stdlib `json`. `NamedTuple` for immutable data. Write `TimelineEvent` rows only through `record_event` / `record_event_sync`.
- Python: `cd /home/twidi/dev/twicc-poc && uv run pytest <files> -q`. Lint: `cd /home/twidi/dev/twicc-poc && uvx ruff check <files>`. Frontend: `cd /home/twidi/dev/twicc-poc/frontend && node --test <files>`, then `npm test`. Never Vitest.
- Never run `migrate` (no migration: payload keys only), `devctl.py`, `npm install`/`npm ci`, `uv add`. Never an APK release build.
- Do not write the CHANGELOG (explicit request only).
- Git: one commit per task. Stage each file by explicit path. Never `git add -A`, `git add .`, `git stash`, `git checkout -- <path>`, `git restore`, `git reset --hard`, `git clean`. The checkout holds unrelated uncommitted user changes (`README.md`, `src/twicc/cli/run.py`, untracked files under `docs/plans/`, `src/twicc/runtime_diagnostics.py`, `tests/test_runtime_diagnostics.py`): never stage them. The spec and this plan are committed only when the owner asks.
- Commit trailer, last line of every message: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A wait answered while another reading plays** (it is pending behind the head): it is dropped at its selection, not consumed, and the next row is offered. Task 4 test `test_a_wait_answered_before_its_selection_is_dropped_not_consumed`, Task 6 test `a wait answered before its selection is dropped without being consumed`.
2. **The open check compares ids per session**: an `ended` row of another session, or an older `ended` row of the same session, does not close a newer wait. Task 3 test `test_open_waits_compares_ids_per_session`.
3. **A malformed or older wait row** (`data` not an object, `tool_name` a number, `request_type` `None`, no `auto_deny_armed`): no exception, the generic sentence of its line. Task 2 parity cases `malformed-data`, `tool-not-string`, `no-request-type`, `older-row`.
4. **A session muted or hidden after its wait was admitted**: the wait is dropped at selection (existing visibility recheck). Task 4 test `test_a_wait_of_a_session_muted_or_hidden_after_admission_is_not_read`.
5. **An older Android app** (no `wait_texts`, ignores `wait`): English sentences, no protocol error. Task 4 test `test_an_activation_without_wait_texts_reads_english`, Task 5 test `listenWithoutWaitTextsSendsNoField`.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/twicc/core/timeline.py` | `auto_deny_armed` on both wait payloads, drop when `None`, `process_transition_events(..., auto_deny_armed=False)`, `SCHEMA_VERSION = 9` |
| `src/twicc/agent/timeline_hooks.py` | pass the opening request's arming to `process_transition_events` |
| `src/twicc/tts/wait_speech.py` (new) | pure description, Python side: read rule, sentence key, English texts |
| `frontend/src/utils/timeline/waitSpeech.js` (new) | pure description, JS side |
| `src/twicc/tts/wait_speech_facts.py` (new) | `open_waits(event_ids)` |
| `src/twicc/tts/views.py`, `src/twicc/urls.py` | `GET /api/tts/wait-speech/` |
| `src/twicc/tts/native_protocol.py` | listen field `wait_texts` |
| `src/twicc/tts/native_timeline.py` | native reader reads wait rows |
| `android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsProtocol.kt`, `TtsState.kt` | keep and replay `waitTexts`; skip the checkpoint for a wait reading |
| `android/app/src/main/java/com/twidi/twicc/tts/NativeTtsBridge.kt` | read `waitTexts` from the page |
| `frontend/src/stores/timelineSpeech.js` | web reader reads wait rows; native coordinator sends `waitTexts` |
| `frontend/src/i18n/locales/*.json` | 13 speech keys |
| `frontend/public/help/{,fr/,de/,es/,pt-BR/}timeline-speech.md` | help paragraph |
| Tests | `tests/test_timeline_transitions.py`, `tests/test_timeline_provider.py`, `tests/test_timeline_question_answers.py`, `tests/test_tts_wait_speech.py` (new), `tests/test_timeline_wait_speech_sync.py` (new), `frontend/src/utils/timeline/waitSpeech.test.js` (new), `tests/test_tts_wait_speech_facts.py` (new), `tests/test_native_tts_protocol.py`, `tests/test_native_tts_timeline.py`, `TtsRecoveryTest.kt`, `NativeTtsBridgeTest.kt`, `frontend/src/stores/timelineSpeech.test.js`, `frontend/src/stores/nativeTts.integration.test.js` |

### Decisions this plan locks

- **A separate facts function and endpoint**, not an extension of `peer_speech_facts`: the domains share nothing but the id parser, which is reused (`peer_speech_facts.parse_request`, same 100-id limit and error messages).
- **`open_waits` reads at most two queries per batch**: the cited `started` rows (`kind_in(...)` keeps the primary-key search, as `peer_speech_facts` does), then the newest `ended` id per cited session after the oldest cited row (`idx_timeline_session_kind`).
- **No early drop on the `ended` row.** The spec allows it as an optimization only; the check at selection is the rule and covers every case. YAGNI. A closed wait therefore stays pending until its selection, then leaves silently.
- **"Not consumed" on the web reader** has no observable effect for waits: `seen` already blocks the re-admission of an id. The tests check `seen` dedup, not `consumed`.
- **The candidate mark** is `"wait": True` on the native candidate frame, and `self.selected["wait"]` on the native reader; the web entry carries `wait: true`.
- **A failed open-state read** follows the peer-facts rule of each reader: native, the exception propagates like a failed `_peer_facts` (the selection ends, the row stays the head and is offered again); web, one error toast per entry (`next.factsFailed`), the row stays at the head and every drain trigger retries. This keeps the known follow-up (a permanent failure blocks the web queue) shared, as spec §11 says.
- **`process_transition_events` writes `auto_deny_armed` only when true**, so the exact `EventSpec` asserts of unarmed waits stay `{"request_type": …, "tool_name": …}`.

---

### Task 1: Record whether a wait is armed for auto-deny

**Files:**
- Modify: `src/twicc/core/timeline.py:14` (`SCHEMA_VERSION`), `:97-110` (`AwaitingInputStartedData`, `AwaitingInputEndedData`), `:281-314` (`validate_data`), `:324-363` (`process_transition_events`)
- Modify: `src/twicc/agent/timeline_hooks.py:200-204` (`record_process_changes`)
- Test: `tests/test_timeline_transitions.py`, `tests/test_timeline_provider.py`, `tests/test_timeline_question_answers.py:406`

**Interfaces:**
- Produces:
  - `AwaitingInputStartedData.auto_deny_armed: bool | None = None` and `AwaitingInputEndedData.auto_deny_armed: bool | None = None` (after `tool_name` on both).
  - `process_transition_events(*, …, request_type=None, tool_name=None, auto_deny_armed: bool = False) -> list[EventSpec]`: the `awaiting_input.started` spec data gains `"auto_deny_armed": True` only when `auto_deny_armed` is true.
  - `SCHEMA_VERSION = 9`.
- Reading of spec §12 "an `ended` row never carries `auto_deny_after` unless its reason is `auto_denied`": never a **non-null** value. Every `ended` row already stores `auto_deny_after: None` (pinned by `tests/test_timeline_service.py:146`); that stays.

- [ ] **Step 1: Write the failing tests**

In `tests/test_timeline_transitions.py`, next to `test_awaiting_input_follows_the_flag_and_carries_the_request`:

```python
def test_an_armed_opening_request_marks_the_wait():
    got = specs(prev_state="assistant_turn", new_state="assistant_turn", new_awaiting=True,
                request_type="tool_approval", tool_name="Bash", auto_deny_armed=True)
    assert got == [EventSpec("awaiting_input.started",
                             {"request_type": "tool_approval", "tool_name": "Bash", "auto_deny_armed": True})]


def test_a_request_added_to_an_open_wait_writes_nothing():
    # Pin test (passes before the change too): spec §4, one wait, one row; a second request while the
    # interval is open gives no started row.
    assert specs(prev_state="assistant_turn", prev_awaiting=True, new_state="assistant_turn", new_awaiting=True,
                 request_type="ask_user_question", tool_name="AskUserQuestion") == []
```

(`specs` is the file's helper over `process_transition_events`; pass the new keyword through it if the helper filters keywords.)

In `tests/test_timeline_provider.py`, next to `test_an_auto_denied_wait_ends_with_the_auto_denied_reason` (same `SimpleNamespace` agent shape):

```python
def test_an_armed_wait_records_the_arming_on_both_rows(project):
    armed = SimpleNamespace(request_type="tool_approval", tool_name="Bash", auto_deny_at=123.0)
    agent = SimpleNamespace(session_id="armed", project_id=None, provider=Provider.CLAUDE_CODE, ephemeral=False,
                            process_run=None, pending_requests=(armed,), kill_reason=None, error=None,
                            is_hybrid=False, auto_denied_request_ids=set())
    record_process_changes(agent, ProcessSnapshot("assistant_turn", False, None),
                           new_state="assistant_turn", new_awaiting=True, new_work=None)
    agent.pending_requests = ()
    record_process_changes(agent, ProcessSnapshot("assistant_turn", True, None),
                           new_state="assistant_turn", new_awaiting=False, new_work=None)
    started = TimelineEvent.objects.get(session_id="armed", kind=TimelineKind.AWAITING_INPUT_STARTED)
    ended = TimelineEvent.objects.get(session_id="armed", kind=TimelineKind.AWAITING_INPUT_ENDED)
    assert started.data == {"request_type": "tool_approval", "tool_name": "Bash", "auto_deny_armed": True}
    # A human answered: the ended row inherits the arming, never a delay.
    assert ended.data == {"request_type": "tool_approval", "tool_name": "Bash", "auto_deny_armed": True,
                          "auto_deny_after": None}
    assert ended.reason == ""


def test_an_unarmed_wait_stores_no_arming_field(project):
    question = SimpleNamespace(request_type="ask_user_question", tool_name="AskUserQuestion", auto_deny_at=None)
    agent = SimpleNamespace(session_id="plain", project_id=None, provider=Provider.CLAUDE_CODE, ephemeral=False,
                            process_run=None, pending_requests=(question,), kill_reason=None, error=None,
                            is_hybrid=False, auto_denied_request_ids=set())
    record_process_changes(agent, ProcessSnapshot("assistant_turn", False, None),
                           new_state="assistant_turn", new_awaiting=True, new_work=None)
    agent.pending_requests = ()
    record_process_changes(agent, ProcessSnapshot("assistant_turn", True, None),
                           new_state="assistant_turn", new_awaiting=False, new_work=None)
    started = TimelineEvent.objects.get(session_id="plain", kind=TimelineKind.AWAITING_INPUT_STARTED)
    ended = TimelineEvent.objects.get(session_id="plain", kind=TimelineKind.AWAITING_INPUT_ENDED)
    assert "auto_deny_armed" not in started.data and "auto_deny_armed" not in ended.data
```

If `ended.data` today carries other inherited keys, keep the assertion exact against what the row really stores, with `auto_deny_armed` as the only difference between the two tests.

In `tests/test_timeline_question_answers.py:406`: `assert SCHEMA_VERSION == 9`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_transitions.py tests/test_timeline_provider.py tests/test_timeline_question_answers.py -q`
Expected: FAIL (`TypeError: unexpected keyword argument 'auto_deny_armed'`, missing key, schema assertion).

- [ ] **Step 3: Implement**

- `timeline.py`: add the field to both NamedTuples with a comment ("True when the opening request is armed for auto-deny; stored only when true; inherited by the ended row"). In `validate_data`, pop `auto_deny_armed` when `None` for both `AwaitingInputStartedData` and `AwaitingInputEndedData`. `process_transition_events` gains `auto_deny_armed: bool = False` and builds the started data as `{"request_type": …, "tool_name": …, **({"auto_deny_armed": True} if auto_deny_armed else {})}`. `SCHEMA_VERSION = 9`.
- `timeline_hooks.record_process_changes`: pass `auto_deny_armed=getattr(pending, "auto_deny_at", None) is not None`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_transitions.py tests/test_timeline_provider.py tests/test_timeline_question_answers.py tests/test_timeline_process_hooks.py tests/test_timeline_service.py tests/test_timeline_origin_process.py tests/test_agent_ui_messages.py tests/test_timeline_model.py -q && uvx ruff check src/twicc/core/timeline.py src/twicc/agent/timeline_hooks.py tests/test_timeline_transitions.py tests/test_timeline_provider.py`
Expected: PASS, no lint error.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/core/timeline.py src/twicc/agent/timeline_hooks.py tests/test_timeline_transitions.py tests/test_timeline_provider.py tests/test_timeline_question_answers.py
git commit -m "feat(timeline): record whether a wait is armed for auto-deny" -m "<body: the started row stores auto_deny_armed when the opening request is armed; the ended row inherits it; SCHEMA_VERSION 9>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Pure description, catalogs, parity test and help

**Files:**
- Create: `src/twicc/tts/wait_speech.py`, `frontend/src/utils/timeline/waitSpeech.js`
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (after `session.timelineSpeech.peer.reconnectWithdrawn`, line 2802)
- Modify: `frontend/public/help/timeline-speech.md`, `frontend/public/help/{fr,de,es,pt-BR}/timeline-speech.md` (after the peer messaging paragraph)
- Test: `tests/test_tts_wait_speech.py` (new), `tests/test_timeline_wait_speech_sync.py` (new), `frontend/src/utils/timeline/waitSpeech.test.js` (new)

**Interfaces:**
- Produces (Python, `twicc.tts.wait_speech`, no Django import):
  - `WAIT_SPEECH_KIND = "awaiting_input.started"`
  - `DEFAULT_WAIT_TEXTS: dict[str, str]` — the 13 English texts, in key order (Global Constraints).
  - `WAIT_SPEECH_KEYS: tuple[str, ...] = tuple(DEFAULT_WAIT_TEXTS)`
  - `is_wait_speech_row(event: Mapping) -> bool` — kind is `WAIT_SPEECH_KIND`, `data.auto_deny_armed is not True`, `data.request_type != "hybrid_terminal"`. A `data` that is not a mapping counts as `{}`.
  - `wait_speech_key(event: Mapping) -> str | None` — `None` when `is_wait_speech_row` is false, else the key of spec §5.2 (first match wins; exact, case-sensitive `tool_name`, except the `mcp__` prefix).
  - **Type-safe lookups, on both sides:** a `request_type` or `tool_name` that is not a string matches no named line (`isinstance(x, str)` / `typeof x === 'string'` before any lookup; never a dict lookup on a non-string, which raises `TypeError` on a list). In JS, use a `Map` or `Object.hasOwn` (as `describeEvent.js` `lookup` does), so `"constructor"` or `"toString"` matches nothing, like in Python.
- Produces (JS, `waitSpeech.js`): `WAIT_SPEECH_KEYS` (array, same order), `isWaitSpeechRow(event)`, `waitSpeechKey(event)` — same rules.

Key table (spec §5.2, encode it as data in both files, not as nested ifs):

| `request_type` | `tool_name` | key |
|---|---|---|
| `ask_user_question` | `planImplementation` | `planReady` |
| `ask_user_question` | `elicitationForm` | `form` |
| `ask_user_question` | `elicitationUrl` | `link` |
| `ask_user_question` | other | `question` |
| `tool_approval` | `ExitPlanMode` | `planApproval` |
| `tool_approval` | `autoReviewDenial` | `autoReview` |
| `tool_approval` | `Bash`, `PowerShell`, `Monitor`, `commandExecution` | `command` |
| `tool_approval` | `Edit`, `Write`, `MultiEdit`, `NotebookEdit`, `fileChange` | `files` |
| `tool_approval` | `WebFetch`, `WebSearch` | `web` |
| `tool_approval` | `permissions` | `permissions` |
| `tool_approval` | `mcpToolCall`, or a string starting with `mcp__` | `mcpTool` |
| `tool_approval` | other | `approval` |
| `hybrid_terminal` | any | not read |
| other or none | any | `request` |

Catalog texts (exact):

| key | en | fr | de | es | pt-BR |
|---|---|---|---|---|---|
| `question` | A question is waiting for you. | Une question vous attend. | Eine Frage wartet auf dich. | Una pregunta te espera. | Uma pergunta aguarda você. |
| `form` | A form is waiting for you. | Un formulaire vous attend. | Ein Formular wartet auf dich. | Un formulario te espera. | Um formulário aguarda você. |
| `link` | A link is waiting for you to open it. | Un lien à ouvrir vous attend. | Ein Link wartet darauf, dass du ihn öffnest. | Un enlace espera a que lo abras. | Um link aguarda você para ser aberto. |
| `planReady` | The plan is ready and waits for your decision. | Le plan est prêt et attend votre décision. | Der Plan ist fertig und wartet auf deine Entscheidung. | El plan está listo y espera tu decisión. | O plano está pronto e aguarda sua decisão. |
| `planApproval` | A plan is waiting for your approval. | Un plan attend votre approbation. | Ein Plan wartet auf deine Genehmigung. | Un plan espera tu aprobación. | Um plano aguarda sua aprovação. |
| `autoReview` | Auto-review denied an action: your decision is needed. | La revue automatique a refusé une action : votre décision est attendue. | Die automatische Prüfung hat eine Aktion abgelehnt: deine Entscheidung ist gefragt. | La revisión automática denegó una acción: se necesita tu decisión. | A revisão automática negou uma ação: sua decisão é necessária. |
| `command` | A shell command is waiting for your approval. | Une commande shell attend votre approbation. | Ein Shell-Befehl wartet auf deine Genehmigung. | Un comando de shell espera tu aprobación. | Um comando de shell aguarda sua aprovação. |
| `files` | A file change is waiting for your approval. | Une modification de fichiers attend votre approbation. | Eine Dateiänderung wartet auf deine Genehmigung. | Un cambio de archivos espera tu aprobación. | Uma alteração de arquivos aguarda sua aprovação. |
| `web` | Web access is waiting for your approval. | Un accès au web attend votre approbation. | Ein Webzugriff wartet auf deine Genehmigung. | Un acceso a la web espera tu aprobación. | Um acesso à web aguarda sua aprovação. |
| `permissions` | A request for more permissions is waiting for you. | Une demande d'autorisations supplémentaires vous attend. | Eine Anfrage nach weiteren Berechtigungen wartet auf dich. | Una solicitud de más permisos te espera. | Uma solicitação de mais permissões aguarda você. |
| `mcpTool` | An MCP tool is waiting for your approval. | Un outil MCP attend votre approbation. | Ein MCP-Tool wartet auf deine Genehmigung. | Una herramienta MCP espera tu aprobación. | Uma ferramenta MCP aguarda sua aprovação. |
| `approval` | An approval request is waiting for you. | Une demande d'approbation vous attend. | Eine Genehmigungsanfrage wartet auf dich. | Una solicitud de aprobación te espera. | Uma solicitação de aprovação aguarda você. |
| `request` | A request is waiting for you. | Une demande vous attend. | Eine Anfrage wartet auf dich. | Una solicitud te espera. | Uma solicitação aguarda você. |

Help paragraph, after the peer messaging paragraph of each page (exact):

- en: "A session that **waits for you** is announced in both modes: a question, a form, a plan, or an approval (a shell command, a file change, web access, an MCP tool…). The wait is read only while it is still open, and never when TwiCC will deny the request by itself after its delay. Hidden sessions are never read; muted sessions only when you include them."
- fr: "Une session qui **vous attend** est annoncée dans les deux modes : une question, un formulaire, un plan ou une approbation (une commande shell, une modification de fichiers, un accès au web, un outil MCP…). L'attente n'est lue que tant qu'elle est ouverte, et jamais quand TwiCC refusera la demande de lui-même après son délai. Les sessions masquées ne sont jamais lues ; les sessions en sourdine seulement quand vous les incluez."
- de: "Eine Sitzung, die **auf dich wartet**, wird in beiden Modi angesagt: eine Frage, ein Formular, ein Plan oder eine Genehmigung (ein Shell-Befehl, eine Dateiänderung, ein Webzugriff, ein MCP-Tool…). Das Warten wird nur angesagt, solange es offen ist, und nie, wenn TwiCC die Anfrage nach ihrer Frist selbst ablehnt. Ausgeblendete Sitzungen werden nie vorgelesen, stummgeschaltete nur, wenn du sie einschließt."
- es: "Una sesión que **te espera** se anuncia en ambos modos: una pregunta, un formulario, un plan o una aprobación (un comando de shell, un cambio de archivos, un acceso a la web, una herramienta MCP…). La espera solo se lee mientras sigue abierta, y nunca cuando TwiCC denegará la solicitud por sí mismo tras su plazo. Las sesiones ocultas nunca se leen; las silenciadas, solo cuando las incluyes."
- pt-BR: "Uma sessão que **aguarda você** é anunciada nos dois modos: uma pergunta, um formulário, um plano ou uma aprovação (um comando de shell, uma alteração de arquivos, um acesso à web, uma ferramenta MCP…). A espera só é lida enquanto continua aberta, e nunca quando o TwiCC negar a solicitação sozinho após o prazo. Sessões ocultas nunca são lidas; sessões silenciadas, só quando você as inclui."

These texts are final (de "Sitzung", never "Session" in prose: `docs/i18n-glossary.md:32`). If the existing help page of a language uses another term for "hidden" or "muted", align the paragraph on that page's term.

- [ ] **Step 1: Write the failing tests**

`tests/test_tts_wait_speech.py` (pure, no DB):

```python
import pytest
from twicc.tts.wait_speech import DEFAULT_WAIT_TEXTS, WAIT_SPEECH_KEYS, is_wait_speech_row, wait_speech_key

def wait(request_type="ask_user_question", tool_name="AskUserQuestion", **data):
    return {"kind": "awaiting_input.started", "data": {"request_type": request_type, "tool_name": tool_name, **data}}

@pytest.mark.parametrize(("request_type", "tool_name", "key"), [
    ("ask_user_question", "AskUserQuestion", "question"), ("ask_user_question", "toolRequestUserInput", "question"),
    ("ask_user_question", "planImplementation", "planReady"), ("ask_user_question", "elicitationForm", "form"),
    ("ask_user_question", "elicitationUrl", "link"), ("ask_user_question", None, "question"),
    ("tool_approval", "ExitPlanMode", "planApproval"), ("tool_approval", "autoReviewDenial", "autoReview"),
    ("tool_approval", "Bash", "command"), ("tool_approval", "PowerShell", "command"),
    ("tool_approval", "Monitor", "command"), ("tool_approval", "commandExecution", "command"),
    ("tool_approval", "Edit", "files"), ("tool_approval", "Write", "files"), ("tool_approval", "MultiEdit", "files"),
    ("tool_approval", "NotebookEdit", "files"), ("tool_approval", "fileChange", "files"),
    ("tool_approval", "WebFetch", "web"), ("tool_approval", "WebSearch", "web"),
    ("tool_approval", "permissions", "permissions"), ("tool_approval", "mcpToolCall", "mcpTool"),
    ("tool_approval", "mcp__github__create_issue", "mcpTool"), ("tool_approval", "Read", "approval"),
    ("tool_approval", "bash", "approval"), ("tool_approval", None, "approval"),
    (None, None, "request"), ("future_type", "Bash", "request"),
])
def test_every_line_of_the_case_table(request_type, tool_name, key):
    assert wait_speech_key(wait(request_type, tool_name)) == key

def test_armed_hybrid_and_other_kinds_are_not_read():
    assert wait_speech_key(wait("tool_approval", "Bash", auto_deny_armed=True)) is None
    assert wait_speech_key(wait("hybrid_terminal", "Bash")) is None
    assert wait_speech_key({"kind": "awaiting_input.ended", "data": {"request_type": "tool_approval"}}) is None
    assert is_wait_speech_row(wait("tool_approval", "Bash", auto_deny_armed=False))

def test_keys_follow_the_catalog_order():
    assert WAIT_SPEECH_KEYS == ("question", "form", "link", "planReady", "planApproval", "autoReview", "command",
                                "files", "web", "permissions", "mcpTool", "approval", "request")
    assert all("{" not in text for text in DEFAULT_WAIT_TEXTS.values())
```

`tests/test_timeline_wait_speech_sync.py`, modeled on `tests/test_timeline_peer_speech_sync.py` (same `_run_node` helper, same `REPO`/`LOCALES`):
- `CASES`: one case per line of the parametrized table above, plus `armed`, `armed-false`, `hybrid`, `ended-kind`, `malformed-data` (`data: "oops"` → `request`), `tool-not-string` (`tool_name: 5` under `tool_approval` → `approval`), `tool-list` (`tool_name: ["Bash"]` → `approval`), `tool-proto` (`tool_name: "constructor"` under `ask_user_question` → `question`), `request-type-not-string` (`request_type: ["x"]` → `request`), `request-type-proto` (`request_type: "constructor"` → `request`), `no-request-type` (`data: {}` → `request`), `older-row` (no `auto_deny_armed` → read), `armed-not-true` (`auto_deny_armed: 1` → read, `is not True`).
- `test_both_readers_choose_the_same_key_for_every_case(js)`: for every case, `js["rows"][id] is is_wait_speech_row(event)` and `js["keys"][id] == wait_speech_key(event)`.
- `test_the_keys_match(js)`: `js["allKeys"] == list(WAIT_SPEECH_KEYS)`.
- `test_the_english_catalog_holds_the_backend_fallback_texts`: the `session.timelineSpeech.wait.` block of `en.json` equals `DEFAULT_WAIT_TEXTS`.
- `test_every_catalog_holds_every_key_in_order[locale]` for fr, de, es, pt-BR: same keys in the same order, no `{` in any text.

`frontend/src/utils/timeline/waitSpeech.test.js` (`node:test`): `waitSpeechKey` for one row of each key, `null` for an armed row, a `hybrid_terminal` row and an `awaiting_input.ended` row.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_wait_speech.py tests/test_timeline_wait_speech_sync.py -q; cd frontend && node --test src/utils/timeline/waitSpeech.test.js`
Expected: FAIL (`ModuleNotFoundError: twicc.tts.wait_speech`, missing JS module).

- [ ] **Step 3: Implement**

- `wait_speech.py`: module doc names the spec sections (§4, §5.2), the JS copy and the parity test, like `peer_speech.py`. Constants and the two functions above; the key table as data (a mapping per `request_type` of exact tool names, plus the `mcp__` prefix rule and the per-type default).
- `waitSpeech.js`: the same, with the header comment of `peerSpeech.js` adapted.
- Catalogs: the 13 keys of the text table, in key order, after `session.timelineSpeech.peer.reconnectWithdrawn` in each of the 5 catalogs.
- Help pages: the paragraph above, after the peer messaging paragraph, translated.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_wait_speech.py tests/test_timeline_wait_speech_sync.py tests/test_timeline_peer_speech_sync.py -q && uvx ruff check src/twicc/tts/wait_speech.py tests/test_tts_wait_speech.py tests/test_timeline_wait_speech_sync.py && cd frontend && node --test src/utils/timeline/waitSpeech.test.js && npm test`
Expected: PASS (the i18n catalog tests of `npm test` included).

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/tts/wait_speech.py frontend/src/utils/timeline/waitSpeech.js frontend/src/utils/timeline/waitSpeech.test.js tests/test_tts_wait_speech.py tests/test_timeline_wait_speech_sync.py frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json frontend/public/help/timeline-speech.md frontend/public/help/fr/timeline-speech.md frontend/public/help/de/timeline-speech.md frontend/public/help/es/timeline-speech.md frontend/public/help/pt-BR/timeline-speech.md
git commit -m "feat(tts): describe which waits timeline speech reads and how" -m "<body>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Open-wait facts and endpoint

**Files:**
- Create: `src/twicc/tts/wait_speech_facts.py`
- Modify: `src/twicc/tts/views.py` (next to `tts_peer_speech`, line 246), `src/twicc/urls.py:65`
- Test: `tests/test_tts_wait_speech_facts.py` (new)

**Interfaces:**
- Consumes: `twicc.tts.peer_speech_facts.parse_request(params) -> tuple[int, ...]` (raises `FeedError`, at most `MAX_EVENT_IDS` = 100 ids), `twicc.core.services.timeline_filters.kind_in`.
- Produces:
  - `open_waits(event_ids: Sequence[int]) -> dict[int, bool]` in `twicc.tts.wait_speech_facts`: one entry per cited `awaiting_input.started` row that has a session, `True` when no `awaiting_input.ended` row of the same session has a higher id. Ids of other kinds, unknown ids and rows without a session are absent. Callers treat an absent id as not open (`result.get(event_id) is True`). Sync, read-only, at most two queries.
  - `GET /api/tts/wait-speech/?event_ids=1,2` → `200 {"items": [{"event_id": 1, "open": true}, …]}`: one item per cited `awaiting_input.started` row, in request order; other ids absent. `400 {"error", "ui_message"}` on a bad id list (the parser's messages). `405` on another method.

- [ ] **Step 1: Write the failing tests**

`tests/test_tts_wait_speech_facts.py` (`pytest.mark.django_db`; rows through `record_event_sync`, with `occurred_at` increasing, `provider="codex"`):

```python
def test_a_wait_without_a_later_end_is_open(): ...
    # started(s) → open_waits([id]) == {id: True}

def test_a_later_end_closes_the_wait(): ...
    # started(s), ended(s) → open_waits([started.id]) == {started.id: False}

def test_open_waits_compares_ids_per_session(): ...
    # ended(s) (old), started(s), ended(other), started(other2) → {started_s: True, started_other2: True};
    # then ended(s) → {started_s: False, started_other2: True}

def test_other_kinds_and_unknown_ids_are_absent(): ...
    # an assistant_message.sent id and 999999 → not in the result, no error

def test_a_batch_costs_at_most_two_queries(django_assert_max_num_queries): ...
    # 3 sessions, 6 started rows → with django_assert_max_num_queries(2): open_waits(ids)

def test_the_endpoint_returns_one_item_per_wait_in_request_order(client): ...
    # GET /api/tts/wait-speech/?event_ids=<closed>,<other kind>,<open> → items == [{"event_id": closed, "open": False}, {"event_id": open, "open": True}]

def test_the_endpoint_refuses_a_bad_id_list(client): ...
    # event_ids=0 → 400, ui_message key backend.tts.eventIdsRange; 101 distinct ids → 400, backend.tts.eventIdsLimit; POST → 405
```

The `client` fixture is local to `tests/test_tts_peer_speech_facts.py:33` (`settings.TWICC_PASSWORD_HASH = ""`, `AsyncClient()`): copy it into the new file.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_wait_speech_facts.py -q`
Expected: FAIL (`ModuleNotFoundError`, 404).

- [ ] **Step 3: Implement**

- `wait_speech_facts.py`: query 1, `TimelineEvent.objects.filter(kind_in(TimelineKind.AWAITING_INPUT_STARTED), pk__in=event_ids, session_id__isnull=False).values_list("id", "session_id")`; query 2 (only when query 1 found rows), `TimelineEvent.objects.filter(kind=TimelineKind.AWAITING_INPUT_ENDED, session_id__in=sessions, id__gt=min(started ids)).values("session_id").annotate(last=Max("id"))`; each started row maps to `last.get(session, 0) < row.id`. Module doc: spec §7, the two callers, the two-query bound.
- `views.py`: `async def tts_wait_speech(request)`, the shape of `tts_peer_speech` (method check, `sync_to_async` read, `FeedError` → 400).
- `urls.py`: `path("api/tts/wait-speech/", tts_views.tts_wait_speech)` after the peer-speech route.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_wait_speech_facts.py tests/test_tts_peer_speech_facts.py -q && uvx ruff check src/twicc/tts/wait_speech_facts.py src/twicc/tts/views.py src/twicc/urls.py tests/test_tts_wait_speech_facts.py`
Expected: PASS, no lint error.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/tts/wait_speech_facts.py src/twicc/tts/views.py src/twicc/urls.py tests/test_tts_wait_speech_facts.py
git commit -m "feat(tts): tell whether a spoken wait is still open" -m "<body>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Native reader reads waits

**Files:**
- Modify: `src/twicc/tts/native_protocol.py:21` (`_FIELDS['listen']`), `:61-68` (`_peer_texts`), `:203-204`
- Modify: `src/twicc/tts/native_timeline.py`: imports, `_activate` (`:306-308`), `_is_fixed_text` (`:415-418`), `_spoken_text` (`:438-443`), the final-only filter (`:577`), `_offer` (`:793-798`), `_select` (`:860-878`, `:933-934`), `started` (`:948-949`)
- Test: `tests/test_native_tts_protocol.py`, `tests/test_native_tts_timeline.py`

**Interfaces:**
- Consumes: Task 2 `is_wait_speech_row`, `wait_speech_key`, `DEFAULT_WAIT_TEXTS`; Task 3 `open_waits`.
- Produces:
  - `listen` accepts `wait_texts` (validated by a shared `_speech_texts(value, label)` that replaces `_peer_texts`; same limits, the label in the messages: `peer_texts` / `wait_texts`).
  - Candidate frame of a wait row: `{'type': 'candidate', …, 'wait': True}` (only on wait rows).
  - `TimelineListener._wait_texts: dict[str, str]` (known keys only), `TimelineListener._wait_text(key) -> str` (page text, else `DEFAULT_WAIT_TEXTS[key]`).

- [ ] **Step 1: Write the failing tests**

`tests/test_native_tts_protocol.py`: `wait_texts` accepted like `peer_texts` (a valid map; 65 entries refused; a key `"a-b"` refused; an empty string refused), mirroring the existing `peer_texts` cases.

`tests/test_native_tts_timeline.py`, new helpers next to `compaction`:

```python
async def wait_row(second, request_type='ask_user_question', tool_name='AskUserQuestion', session='s', **data):
    return await sync_to_async(record_event_sync)('awaiting_input.started', project_id='p', session_id=session,
        occurred_at=CLICK + timedelta(seconds=second), provider='codex', actor='agent',
        data={'request_type': request_type, 'tool_name': tool_name, **data})

async def wait_end(second, session='s'):
    return await sync_to_async(record_event_sync)('awaiting_input.ended', project_id='p', session_id=session,
        occurred_at=CLICK + timedelta(seconds=second), provider='codex', actor='agent', data={})
```

Tests (use `read_all`, `read_next`, `select`, `finish`, `replace_native` of the file):

```python
@pytest.mark.parametrize('final_only', [False, True])
async def test_waits_are_read_with_their_sentence_in_both_modes(harness, final_only):
    # question, ExitPlanMode, Bash (unarmed), mcp__x__y, unknown type → the 5 English sentences, in order;
    # announcement of the first is 'Project. Session.', of the next ones ''.

async def test_an_armed_wait_and_a_hybrid_terminal_wait_stay_silent(harness):
    # Bash with auto_deny_armed=True, hybrid_terminal → pending == [] after enable.

@pytest.mark.parametrize('answered', [False, True])
async def test_a_wait_answered_before_its_selection_is_dropped_not_consumed(harness, answered):
    # Session 's2' exists (create it). msg = event(1) in 's'; w = wait_row(2, session='s2').
    # enable; await select(h, msg); if answered: await wait_end(3, session='s2'); await finish(h);
    # spoken = await read_next(h)
    # answered: spoken is None, len(h.opened) == 1, w.id not in h.listener.consumed,
    #           w.id not in h.session.listening['excluded_event_ids'], h.listener.pending == [];
    # not answered: spoken == ('A question is waiting for you.', 'Session 2.') (the session title you created).

async def test_an_open_wait_is_read_even_when_an_older_wait_of_the_session_ended(harness):
    # w1 = wait_row(1), wait_end(2), w3 = wait_row(3): both are pending (no early drop: plan Decisions);
    # read_all(h) == [None, ('A question is waiting for you.', 'Project. Session.')].

async def test_a_wait_already_open_when_listening_starts_is_not_read(harness):
    # wait_row(-5) (before the activation boundary CLICK) → pending == [] after enable.

async def test_a_wait_opened_during_a_long_outage_is_not_read(harness):
    # Mirror test_long_recovery_uses_server_boundary_and_announces_before_fresh_message: a wait dated during the
    # outage, then the fresh recovery → the wait is not pending, a wait after the new boundary is read.

async def test_a_failed_open_state_read_keeps_the_wait_at_the_head(harness, monkeypatch):
    # monkeypatch native_timeline.open_waits to raise; with pytest.raises(...): await h.listener.select(w.id, ...);
    # the wait stays pending[0], not consumed, no audio opened; restore open_waits, await h.listener.refresh()
    # (a failed select does not re-offer), then read_next(h) reads the wait.

async def test_a_wait_at_or_before_the_shown_cutoff_is_not_read(harness):
    # Tests the cutoff itself: enable; hide session 's' and write the wait; unhide 's' and write hidden.ended;
    # ONE refresh → the range carries the wait, the shown cutoff in _consume drops it: pending == [].

async def test_a_wait_of_a_session_muted_or_hidden_after_admission_is_not_read(harness):
    # parametrize change in ('muted', 'hidden'): admit the wait, update Session (mute_on_user_turn / hidden) → read_next is None.

async def test_a_wait_of_a_muted_session_is_read_only_when_muted_sessions_are_included(harness): ...
async def test_a_wait_of_a_hidden_session_is_never_read(harness): ...

async def test_wait_templates_fill_the_sentences(harness):
    # enable with wait_texts={'question': 'Une question vous attend.', 'future': 'Ignored.'} → 'Une question vous attend.'

async def test_an_activation_without_wait_texts_reads_english(harness): ...

async def test_the_candidate_of_a_wait_is_marked(harness):
    # wait pending → h.session._candidate['wait'] is True; an assistant message candidate has no 'wait' key.

async def test_a_wait_reading_does_not_move_the_watermark(harness):
    # wait(40) read and started → listener.watermark is None; a later assistant message dated 30 is still admitted and read.

async def test_a_started_wait_reading_is_not_interrupted_by_its_end(harness):
    # wait selected and started; wait_end; refresh → h.session.playback still holds the reading; finish completes it.

async def test_waits_never_get_summaries(harness, fake_summaries): ...

async def test_a_pending_wait_survives_a_non_fresh_recovery_and_is_checked_again(harness):
    # final_only: two waits pending, first selected; recovery['pending_event_ids'] == [second.id];
    # parametrize answered in (False, True): wait_end of the second session when answered;
    # after replace_native: answered → read_next is None; else the wait sentence is read.
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py -q -k "wait"`
Expected: FAIL (`wait_texts` refused as an unknown field, waits never pending).

- [ ] **Step 3: Implement**

- `native_protocol.py`: add `'wait_texts'` to `_FIELDS['listen']`; rename `_peer_texts(value)` to `_speech_texts(value, label)`; validate both fields.
- `native_timeline.py`:
  - Imports: `from twicc.tts.wait_speech import DEFAULT_WAIT_TEXTS, is_wait_speech_row, wait_speech_key` and `from twicc.tts.wait_speech_facts import open_waits`; call the module-level name `open_waits`, so tests can monkeypatch `native_timeline.open_waits`.
  - `__init__`: `self._wait_texts = {}`, next to `self._peer_texts`.
  - `_activate`: `self._wait_texts = {key: text for key, text in (activation.get('wait_texts') or {}).items() if key in DEFAULT_WAIT_TEXTS}`.
  - `_is_fixed_text`: also `is_wait_speech_row(event)`; update its docstring.
  - `_spoken_text`: a wait row returns `self._wait_text(wait_speech_key(event))`.
  - Final-only filter: `families=('turns', 'organization', 'compactions', 'peers', 'waits')`.
  - `_offer`: add `**({'wait': True} if is_wait_speech_row(event) else {})` to the candidate.
  - `_select`: after the peer branch, `elif is_wait_speech_row(event):` read `open_waits([event_id])` with `sync_to_async`; re-check the same fence as the peer branch (`self.active is not active or epoch != self._epoch or not self._caught_up or not self.pending or self.pending[0]['id'] != event_id` → return); not open (`result.get(event_id) is not True`) → `self.pending.pop(0)`, `await self._offer()`, return (not consumed); open → `text = self._spoken_text(event)`. A raised exception is not caught, like `_peer_facts` in the peer branch. Store `'wait': is_wait_speech_row(event)` in `self.selected`.
  - `started`: move the watermark only when `not self.selected.get('final') and not self.selected.get('wait')`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py tests/test_native_tts_sessions.py -q && uvx ruff check src/twicc/tts tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py`
Expected: PASS, no lint error. (If `tests/test_native_tts_sessions.py` does not exist, run every `tests/test_native_tts*.py`.)

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/tts/native_protocol.py src/twicc/tts/native_timeline.py tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py
git commit -m "feat(tts): read waits in native timeline speech" -m "<body>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Android keeps the wait texts and skips the checkpoint for a wait

**Files:**
- Modify: `android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsProtocol.kt:15-18` (`NativeListening`), `:46-47` (`TtsCommand.Listen`)
- Modify: `android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsState.kt`: `:43` (state), `:86-89` (`listenFields`), `:191` (reset), `:238-239` (`Listen`), `:360-363` (`"candidate"`), `:394` (checkpoint)
- Modify: `android/app/src/main/java/com/twidi/twicc/tts/NativeTtsBridge.kt:42-53`
- Test: `android/policy/src/test/kotlin/com/twidi/twicc/tts/TtsRecoveryTest.kt`, `android/app/src/test/java/com/twidi/twicc/tts/NativeTtsBridgeTest.kt`

**Interfaces:**
- Consumes: Task 4 `listen.wait_texts`, candidate `wait`.
- Produces: `NativeListening.waitTexts: Map<String, String>? = null`, `TtsCommand.Listen.waitTexts: Map<String, String>? = null` (after `peerTexts`), `listenFields` sends `"wait_texts"` only when non-null; `private var playbackWait = false` in `TtsState`.

- [ ] **Step 1: Write the failing tests**

`TtsRecoveryTest.kt`:
- `waitTextsFromThePageAreReplayedWithoutThePage()`: copy of `peerTextsFromThePageAreReplayedWithoutThePage` with `waitTexts = mapOf("question" to "Une question vous attend.")` and `"wait_texts"`.
- `listenWithoutWaitTextsSendsNoField()`: copy of `listenWithoutPeerTextsSendsNoField` with `"wait_texts"`.
- `aStartedWaitReadingLeavesTheCheckpoint()`: like `expiredSessionReopensAndCheckpointsStartedMessagesOnly`, with a candidate frame carrying `"wait" to true` for event 7 (extend `Harness.candidate` at `TtsRecoveryTest.kt:231` with `extra: TtsFrame = emptyMap()`, merged into the frame); after the session-lost recovery, the replacement `listen` frames carry `excluded_event_ids == listOf(7L)` and `boundary == "2026-11-05T12:00:00.000000Z"` (the activation boundary, unchanged).

`NativeTtsBridgeTest.kt`: `waitTexts` parsed like `peerTexts` (valid entries kept, an invalid key or a non-string dropped, a non-object gives `null`, at most 64 entries), mirroring the existing `peerTexts` test.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc/android && T=/home/twidi/.local/share/twicc-android && JAVA_HOME="$T/jdk/jdk-17.0.21+9" ANDROID_HOME="$T/sdk" GRADLE_USER_HOME="$T/gradle" PATH="$T/jdk/jdk-17.0.21+9/bin:$PATH" ANDROID_USER_HOME="$PWD/.signing" ./gradlew --no-daemon -PtargetProfile=64 :policy:test --tests 'com.twidi.twicc.tts.TtsRecoveryTest' :app:testGeckoReleaseUnitTest --tests 'com.twidi.twicc.tts.NativeTtsBridgeTest'`
Expected: FAIL (compilation: no `waitTexts` parameter).

- [ ] **Step 3: Implement**

- `TtsProtocol.kt`: the two fields.
- `TtsState.kt`: `listenFields` adds `(current.waitTexts?.let { mapOf("wait_texts" to it) } ?: emptyMap())`; `Listen` stores `waitTexts = command.waitTexts`; the reset line 191 also sets `playbackWait = false`; the `"candidate"` handler sets `playbackWait = f["wait"] == true` **after** `reserve(...)` (which calls `cancel()`, which resets it), next to `playbackFinalEndingId`; the checkpoint step runs only when `playbackFinalEndingId == null && !playbackWait`. `ResumeTimeline` and recovery keep `waitTexts` through `copy(...)` (no code: check it).
- `NativeTtsBridge.kt`: extract the `peerTexts` parsing into a private function `speechTexts(args: JSONObject, name: String): Map<String, String>?` and use it for `peerTexts` and `waitTexts`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc/android && T=/home/twidi/.local/share/twicc-android && JAVA_HOME="$T/jdk/jdk-17.0.21+9" ANDROID_HOME="$T/sdk" GRADLE_USER_HOME="$T/gradle" PATH="$T/jdk/jdk-17.0.21+9/bin:$PATH" ANDROID_USER_HOME="$PWD/.signing" ./gradlew --no-daemon -PtargetProfile=64 :policy:test :app:testGeckoReleaseUnitTest`
Expected: BUILD SUCCESSFUL.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsProtocol.kt android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsState.kt android/app/src/main/java/com/twidi/twicc/tts/NativeTtsBridge.kt android/policy/src/test/kotlin/com/twidi/twicc/tts/TtsRecoveryTest.kt android/app/src/test/java/com/twidi/twicc/tts/NativeTtsBridgeTest.kt
git commit -m "feat(android): keep the wait speech texts and leave the checkpoint on a wait reading" -m "<body>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Web reader reads waits

**Files:**
- Modify: `frontend/src/stores/timelineSpeech.js`: imports, `waitText` / `waitSpeechTexts` next to `peerText` (`:38-41`), native `client.listen` (`:131-133`), `prepare` (`:215`, `:222-224`), `rememberStart` (`:297`), `drain` (`:317`, after the peer branch `:357-397`, the play call `:427`), `consume` (`:569-578`), store action `_fetchWaitSpeech` next to `_fetchPeerSpeech` (`:824-835`)
- Test: `frontend/src/stores/timelineSpeech.test.js`, `frontend/src/stores/nativeTts.integration.test.js`

**Interfaces:**
- Consumes: Task 2 `isWaitSpeechRow`, `waitSpeechKey`, `WAIT_SPEECH_KEYS`; Task 3 `GET /api/tts/wait-speech/`.
- Produces: queue entry `{ message, speechTime, wait: true }`; store action `_fetchWaitSpeech({ eventIds }) -> { items }` (batches of 100, throws on a non-OK response); native listen argument `waitTexts` (the 13 catalog texts by key).

- [ ] **Step 1: Write the failing tests**

`timelineSpeech.test.js`: in `setup`, add `waitFacts = new Map(), waitRequests = []` and a stub `store._fetchWaitSpeech = async ({ eventIds }) => { waitRequests.push(eventIds); return { items: eventIds.map(id => ({ event_id: id, open: true, ...waitFacts.get(id) })) } }`; return both from `setup`. Helper:

```js
const wait = (id, { second = id, session = 's', project = 'p', ...data } = {}) => ({
    id, kind: 'awaiting_input.started', occurred_at: at(second), project_id: project, session_id: session,
    actor: 'agent', data: { request_type: 'ask_user_question', tool_name: 'AskUserQuestion', ...data },
})
```

Tests:
- `waits are read with their sentences in the ordinary mode`: `wait(1)`, `wait(2, { request_type: 'tool_approval', tool_name: 'Bash' })`, `wait(3, { request_type: 'tool_approval', tool_name: 'mcp__x__y' })` → texts `['A question is waiting for you.', 'A shell command is waiting for your approval.', 'An MCP tool is waiting for your approval.']`, first announcement `'Project. Session.'`; `waitRequests` `[[1], [2], [3]]`.
- `waits are read in the final-message mode, in time order with final messages` (pattern of the peer test of the same name).
- `an armed wait and a hybrid terminal wait are not read`: `pendingCount` 0, no open.
- `a wait answered before its selection is dropped without being consumed`: `message(1)`, `wait(2)`, `waitFacts.set(2, { open: false })` → only `'Message 1'` is read, `pendingCount` 0, `waitRequests` `[[2]]`; a re-delivered `live([wait(2)])` is **not** admitted again (`seen` dedup: `waitRequests` unchanged, no open); a new `live([wait(3)])` is admitted and read.
- `a wait of a muted session is read only when muted sessions are included; a hidden one never`.
- `a wait at or before the shown cutoff is not read` (pattern of `a received message of a session hidden then shown is read`, with the opposite outcome).
- `a wait already open when listening starts is not read`: a wait with `occurred_at: '2026-11-04T10:29:55.000000Z'` (explicit: `at()` cannot go before `CLICK`) → no open.
- `a wait opened during a 120-second outage is not read` (pattern of `120-second network outage drops old pending and catch-up backlog at successful recovery`).
- `a started wait reading is not interrupted when its wait ends`: start the wait reading, `live([{ ...wait(5), id: 6, kind: 'awaiting_input.ended' }])`, `end()` → `opens.length` 1, no error.
- `waits never request a summary`.
- `a wait reading does not move the watermark`: read `wait(40)`, then `live([message(30, 30)])` → `'Message 30'` is read.
- `a failed wait state read reports the error once and keeps the row` (pattern of the two peer failure tests).

`nativeTts.integration.test.js`: the `listen` call carries `waitTexts`; extend the exact `deepEqual` with `waitTexts`, and assert `waitTexts.question === 'A question is waiting for you.'` and `Object.keys(waitTexts)` equals `WAIT_SPEECH_KEYS`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/stores/timelineSpeech.test.js src/stores/nativeTts.integration.test.js`
Expected: FAIL (waits never read, `waitTexts` missing).

- [ ] **Step 3: Implement**

- `waitText = key => i18n.global.t(\`session.timelineSpeech.wait.${key}\`)`, `waitSpeechTexts = () => Object.fromEntries(WAIT_SPEECH_KEYS.map(key => [key, waitText(key)]))`; native `client.listen({ …, waitTexts: waitSpeechTexts(), … })`.
- `consume`: in the fixed-text branch, also admit `isWaitSpeechRow(event)` as `{ message: event, speechTime: event.occurred_at, wait: true }` (same consumed / pending / watermark conditions as compactions and peer rows).
- `prepare`: keep `entry.wait` in final-only mode; skip summaries for `wait`.
- `drain`: `summarized` is false for `next.wait`; after the peer branch, a `next.wait` branch modeled on it: `_fetchWaitSpeech({ eventIds: [event.id] })`, the same epoch / connection / caught-up fences, the same once-per-entry failure report (`next.factsFailed`); `open !== true` (absent item included) → remove the entry without consuming it, `purge`, return; else `next.text = waitText(waitSpeechKey(event))`, then `purge(activation)` and the same head re-check as the peer branch (`activation.pending[0] !== next || pageHidden() || tts.status !== 'idle' || !tts.available` → return). The play call reads `entry.text` for `entry.peer || entry.wait`. The context stays the default (`project`, `session_id`).
- `rememberStart`: move the watermark only when `!activation.readingEntry.endingId && !activation.readingEntry.wait`.
- `_fetchWaitSpeech`: copy of `_fetchPeerSpeech` on `/api/tts/wait-speech/`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/stores/timelineSpeech.test.js src/stores/nativeTts.integration.test.js && npm test`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add frontend/src/stores/timelineSpeech.js frontend/src/stores/timelineSpeech.test.js frontend/src/stores/nativeTts.integration.test.js
git commit -m "feat(tts): read waits in web timeline speech" -m "<body>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Full suites and whole-branch review

- [ ] Run: `cd /home/twidi/dev/twicc-poc && uv run pytest -q` — Expected: no failure.
- [ ] Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test` — Expected: all pass.
- [ ] Run: `cd /home/twidi/dev/twicc-poc && uvx ruff check .` — Expected: no new error in the changed files.
- [ ] Run the Gradle command of Task 5, Step 4 — Expected: BUILD SUCCESSFUL.
- [ ] Whole-branch review against the spec (every §12 acceptance line maps to a test of Tasks 1–6).
- [ ] Remind the owner: restart the backend (`cd /home/twidi/dev/twicc-poc && uv run ./devctl.py restart back`); build a new APK for the Android part (version bump not done); nothing is pushed.
