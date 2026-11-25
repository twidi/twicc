"""Schema-2 rules of the Codex question state (design §5.6-§5.8): pure functions, no DB.

Numbers in comments are the test numbers of the design (``docs/plans/2026-11-24-codex-question-state-design.md`` §7).
"""

import random
from copy import deepcopy

import pytest

from tests.async_question_helpers import (
    AT,
    AT2,
    FIXED_AT,
    Q_AT,
    SEC,
    boundary,
    cid,
    question,
    ready,
    send,
    state_with,
    tombstone,
    user,
)
from twicc.core.ui_messages import UiMessageError
from twicc.providers.codex.async_questions import _compare
from twicc.providers.codex.client_ids import build_client_id
from twicc.providers.codex.question_rules import (
    SCHEMA,
    Submission,
    apply_dismissal,
    apply_group,
    apply_submission,
    eligible,
    new_state,
    ready_batches,
    ready_not_after,
    relevant_facts,
    send_by_client_id,
    snapshot_of,
    submission_of_line,
)

# -- State ---------------------------------------------------------------------------------------


def test_new_state_is_an_empty_schema_2_state():
    assert SCHEMA == 2
    assert new_state(1_790_000_000) == {
        "schema": 2,
        "revision": 1_790_000_000,
        "batches": {},
        "sends": {},
        "legacy_origins": {},
    }


def test_compare_ignores_rollout_ids():
    # No producer sets `rollout_id` (design §5.2): two lines always compare by line.
    left = {"line": 3, "at": AT.isoformat(), "data": {"rollout_id": "a"}}
    right = {"line": 5, "at": Q_AT.isoformat(), "data": {"rollout_id": "b"}}
    assert _compare(left, right) == -1


# -- R1 Question ---------------------------------------------------------------------------------


def test_question_opens_ready_batch_and_bumps_revision():
    result = apply_group(new_state(100), [question("q1", line=10)])
    assert result.state["batches"]["q1"] == ready("q1", line=10)
    assert result.state["revision"] == 101
    assert result.changed and result.snapshot_changed
    assert result.resolutions == {}


def test_known_item_never_reopens():  # 12
    state = state_with(tombstone("q1", "sent", "r1"))
    result = apply_group(state, [question("q1", line=10)])
    assert result.state is state and not result.changed and not result.snapshot_changed


def test_replayed_ready_question_at_the_same_position_changes_nothing():
    state = state_with(ready("q1", line=10))
    result = apply_group(state, [question("q1", line=10)])
    assert result.state is state and not result.changed


def test_new_question_scans_stored_lines_and_stops_at_first_reply():  # 9
    seen = []
    calls = []

    def scan(after_line, stop):
        calls.append(after_line)
        for row in [
            user("u1", line=12, origin="agent"),
            user("u2", line=13, origin="human"),
            user("u3", line=14, origin="human"),
        ]:
            if stop(row.line, None):
                return
            seen.append(row.line)
            yield row

    result = apply_group(new_state(1), [question("q1", line=10)], scan=scan)
    assert result.resolutions == {"q1": {"status": "sent", "request_id": None}}
    assert result.state["batches"]["q1"] == tombstone("q1", "sent", None)
    assert seen == [12, 13] and calls == [10]


def test_scan_stop_uses_the_timestamp_of_an_unlined_candidate():
    tw1 = user("u1", line=12, client_id=build_client_id("human", Q_AT + SEC, "r1"))
    answers = []

    def scan(after_line, stop):
        yield tw1
        answers.append(stop(13, None))  # no timestamp: never stops
        answers.append(stop(13, Q_AT + SEC))  # not after the admission
        answers.append(stop(13, Q_AT + 2 * SEC))

    result = apply_group(new_state(1), [question("q1", line=10, at=Q_AT)], scan=scan)
    assert result.resolutions["q1"]["request_id"] == "r1"
    assert answers == [False, False, True]


def test_question_without_line_runs_no_scan():
    def scan(after_line, stop):
        raise AssertionError("no scan for a question without line")
        yield

    result = apply_group(new_state(1), [question("q1")], scan=scan)
    assert result.state["batches"]["q1"]["status"] == "ready"


def test_scan_link_applies_the_send_to_every_selected_batch():  # R3 step 1, R5
    state = state_with(
        ready("q0", line=5, at=Q_AT),
        tombstone("qt", "sent", "r0"),
        send("r1", status="prepared", batch_ids=["q0", "qt"], at=Q_AT + 5 * SEC),
    )

    def scan(after_line, stop):
        yield user("u1", line=12, client_id=cid("r1"))

    result = apply_group(state, [question("q1", line=10, at=Q_AT + SEC)], scan=scan)
    assert result.state["sends"]["r1"]["status"] == "accepted"
    assert result.resolutions == {
        "q0": {"status": "sent", "request_id": "r1"},
        "q1": {"status": "sent", "request_id": "r1"},
        "qt": {"status": "sent", "request_id": "r0", "also_sent": ["r1"]},
    }
    again = apply_group(result.state, [user("u1", line=12, client_id=cid("r1"))])
    assert again.state is result.state and not again.changed


def test_scan_runs_after_the_group_and_stops_after_its_reply():  # R1 (b)
    seen = []

    def scan(after_line, stop):
        for row in [user("u1", line=12, origin="agent"), user("u2", line=25, origin="human")]:
            if stop(row.line, None):
                return
            seen.append(row.line)
            yield row

    group = [question("q1", line=10), user("u5", line=20, origin="human")]
    result = apply_group(new_state(1), group, scan=scan)
    assert result.resolutions == {"q1": {"status": "sent", "request_id": None}}
    assert seen == [12]


def test_scan_links_a_prepared_structured_send():
    state = state_with(send("r1", status="prepared", batch_ids=[], at=Q_AT + SEC))

    def scan(after_line, stop):
        yield user("u1", line=12, client_id=cid("r1"))

    result = apply_group(state, [question("q1", line=10, at=Q_AT)], scan=scan)
    assert result.state["sends"]["r1"]["status"] == "accepted"
    assert state["sends"]["r1"]["status"] == "prepared"
    assert result.resolutions["q1"]["request_id"] == "r1"


def test_accepted_structured_send_resolves_new_older_question():  # R1 (a); protocol :709
    state = state_with(send("r1", status="accepted", batch_ids=[], at=Q_AT + SEC))
    assert apply_group(state, [question("q1", at=Q_AT)]).resolutions["q1"]["request_id"] == "r1"
    assert apply_group(state, [question("q2", at=Q_AT + 2 * SEC)]).resolutions == {}


def test_accepted_structured_send_keeps_its_exclusions_for_a_new_question():
    state = state_with(send("r1", status="accepted", batch_ids=[], excluded=["q1"], at=Q_AT + SEC))
    assert apply_group(state, [question("q1", at=Q_AT)]).resolutions == {}


# -- R3 Source user line ---------------------------------------------------------------------------


def test_human_line_resolves_with_its_position():
    result = apply_group(state_with(ready("q1", line=10)), [user("u1", line=12, origin="human")])
    assert result.resolutions == {"q1": {"status": "sent", "request_id": None}}
    assert result.snapshot_changed and result.state["revision"] == 2


def test_human_line_before_the_question_resolves_nothing():
    state = state_with(ready("q1", line=10))
    result = apply_group(state, [user("u1", line=8, origin="human")])
    assert result.state is state and result.resolutions == {}


@pytest.mark.parametrize("origin", ["agent", "internal"])
def test_non_human_lines_resolve_nothing(origin):  # 6
    assert apply_group(state_with(ready("q1", line=10)), [user("u1", line=12, origin=origin)]).resolutions == {}


def test_tw1_line_uses_admission_time_steer_race():  # 4 (F7)
    state = state_with(ready("q1", line=10, at=AT + SEC))
    line = user("u1", line=12, origin="human", client_id=build_client_id("human", AT, "r1"))
    assert apply_group(state, [line]).resolutions == {}


def test_tw1_human_line_after_the_question_resolves_it_with_its_request_id():
    state = state_with(ready("q1", line=10, at=AT - SEC))
    line = user("u1", line=12, origin="agent", client_id=build_client_id("human", AT, "r1"))
    assert apply_group(state, [line]).resolutions == {"q1": {"status": "sent", "request_id": "r1"}}


@pytest.mark.parametrize("origin", ["agent", "internal"])
def test_tw1_non_human_line_without_header_resolves_nothing(origin):  # 5
    line = user("u1", line=12, origin="human", client_id=build_client_id(origin, AT, "r1"))
    assert apply_group(state_with(ready("q1", line=10, at=AT - SEC)), [line]).resolutions == {}


def test_foreign_client_id_reads_as_a_bare_line():
    line = user("u1", line=12, origin="human", client_id="tw1-x-zz-r1")
    result = apply_group(state_with(ready("q1", line=10)), [line])
    assert result.resolutions == {"q1": {"status": "sent", "request_id": None}}


def test_prepared_structured_send_links_at_its_line():  # 8
    state = state_with(ready("q1", line=10), send("r1", status="prepared", batch_ids=["q1"]))
    result = apply_group(state, [user("u1", line=12, origin="human", client_id=cid("r1"))])
    assert result.state["sends"]["r1"]["status"] == "accepted" and state["sends"]["r1"]["status"] == "prepared"
    assert result.resolutions["q1"]["request_id"] == "r1"


def test_uncertain_structured_send_links_at_its_line():
    state = state_with(ready("q1", line=10), send("r1", status="uncertain", batch_ids=["q1"]))
    result = apply_group(state, [user("u1", line=12, client_id=cid("r1"))])
    assert result.state["sends"]["r1"]["status"] == "accepted"
    assert result.resolutions == {"q1": {"status": "sent", "request_id": "r1"}}


def test_accepted_structured_send_line_changes_nothing():
    state = state_with(ready("q1", line=10), send("r1", status="accepted", batch_ids=[], excluded=["q1"]))
    result = apply_group(state, [user("u1", line=12, client_id=cid("r1"))])
    assert result.state is state and not result.changed


def test_link_alone_changes_the_state_but_not_the_snapshot():
    state = state_with(ready("q1", line=10), send("r1", status="prepared", batch_ids=[], excluded=["q1"]))
    result = apply_group(state, [user("u1", line=12, client_id=cid("r1"))])
    assert result.changed and not result.snapshot_changed
    assert result.state["revision"] == state["revision"]
    assert result.state["batches"]["q1"]["status"] == "ready"


def test_excluded_batch_is_not_resolved_by_its_send():  # 17
    state = state_with(ready("q1", line=10), send("r1", status="prepared", batch_ids=[], excluded=["q1"]))
    assert apply_group(state, [user("u1", line=12, client_id=cid("r1"))]).resolutions == {}


def test_submission_of_line_steps():
    state = state_with(send("r1", status="prepared", batch_ids=["q1"]), legacy={"cid-a": "agent"})
    linked, did_link = submission_of_line(state, user("u1", line=12, client_id=cid("r1")))
    assert did_link and linked == Submission("r1", state["sends"]["r1"]["boundary"], True)
    assert state["sends"]["r1"]["status"] == "accepted"  # the caller owns `state`
    assert submission_of_line(state, user("u1", line=12, client_id=cid("r1"))) == (None, False)
    assert submission_of_line(state, user("u2", line=13, client_id="cid-a")) == (None, False)
    tw1 = submission_of_line(state, user("u3", line=14, client_id=build_client_id("human", AT, "r3")))
    assert tw1 == (Submission("r3", boundary(AT)), False)
    plain = submission_of_line(state, user("u4", line=15, at=AT))
    assert plain == (Submission(None, boundary(AT, line=15)), False)
    assert submission_of_line(state, user("u5", line=16, origin="agent")) == (None, False)


def test_send_by_client_id():
    state = state_with(send("r1", status="prepared"), send("r2", status="accepted", client_message_id="bare-r2"))
    assert send_by_client_id(state, cid("r1"))["request_id"] == "r1"
    assert send_by_client_id(state, "bare-r2")["request_id"] == "r2"
    assert send_by_client_id(state, "r2") is None
    assert send_by_client_id(state, None) is None


# -- R5 / R7 -------------------------------------------------------------------------------------


def test_earliest_submission_wins_inside_a_group():  # R7
    late_line = user("u1", line=12, at=Q_AT + 5 * SEC, origin="human")
    early_tw1 = user(
        "u2", line=13, at=Q_AT + 6 * SEC, origin="human", client_id=build_client_id("human", Q_AT + SEC, "r2")
    )
    result = apply_group(state_with(ready("q1", line=10, at=Q_AT)), [late_line, early_tw1])
    assert result.resolutions["q1"]["request_id"] == "r2"  # no common line: `at` decides, Q_AT+1s < Q_AT+5s


def test_first_of_equal_submissions_wins():
    first = user("u1", line=12, client_id=build_client_id("human", AT, "r1"))
    second = user("u2", line=13, client_id=build_client_id("human", AT, "r2"))
    result = apply_group(state_with(ready("q1", line=10)), [first, second])
    assert result.resolutions == {"q1": {"status": "sent", "request_id": "r1"}}


def test_tombstone_is_final():  # D13
    state = state_with(tombstone("q1", "dismissed", "d1"))
    assert apply_group(state, [user("u1", line=12, origin="human")]).state is state


def test_displaced_structured_best_goes_to_also_sent():  # R5, R7
    state = state_with(
        ready("q1", line=10, at=Q_AT), send("r1", status="prepared", batch_ids=["q1"], at=Q_AT + 5 * SEC)
    )
    early = user("u2", line=13, origin="human", client_id=build_client_id("human", Q_AT + SEC, "r2"))
    result = apply_group(state, [user("u1", line=12, client_id=cid("r1")), early])
    assert result.resolutions["q1"] == {"status": "sent", "request_id": "r2", "also_sent": ["r1"]}
    assert result.state["batches"]["q1"] == tombstone("q1", "sent", "r2", also_sent=["r1"])


def test_losing_structured_send_goes_to_also_sent():  # R5
    state = state_with(
        ready("q1", line=10, at=Q_AT), send("r1", status="prepared", batch_ids=["q1"], at=Q_AT + 5 * SEC)
    )
    early = user("u0", line=11, origin="human", client_id=build_client_id("human", Q_AT + SEC, "r0"))
    result = apply_group(state, [early, user("u1", line=12, client_id=cid("r1"))])
    assert result.resolutions["q1"] == {"status": "sent", "request_id": "r0", "also_sent": ["r1"]}


def test_send_on_resolved_batch_is_listed_in_also_sent():  # 24, 31
    state = state_with(tombstone("q1", "sent", "r0"))
    result = apply_submission(state, Submission("r1", boundary(AT, batch_ids=["q1"]), True))
    assert result.state["batches"]["q1"]["also_sent"] == ["r1"] and result.snapshot_changed
    assert result.resolutions == {"q1": {"status": "sent", "request_id": "r0", "also_sent": ["r1"]}}
    assert result.state["revision"] == state["revision"] + 1
    assert "also_sent" not in state["batches"]["q1"]
    again = apply_submission(result.state, Submission("r1", boundary(AT, batch_ids=["q1"]), True))
    assert again.state is result.state and not again.changed


def test_resolving_send_is_not_listed_in_its_own_also_sent():
    state = state_with(tombstone("q1", "sent", "r1"))
    result = apply_submission(state, Submission("r1", boundary(AT, batch_ids=["q1"]), True))
    assert result.state is state and not result.changed


def test_plain_submission_on_resolved_batch_changes_nothing():
    state = state_with(tombstone("q1", "dismissed", "d1"))
    result = apply_submission(state, Submission("r1", boundary(AT, batch_ids=["q1"]), False))
    assert result.state is state


def test_apply_submission_resolves_every_eligible_ready_batch():
    state = state_with(ready("q1", line=10, at=Q_AT), ready("q2", line=20, at=AT + SEC))
    result = apply_submission(state, Submission("r1", boundary(AT), False))
    assert result.resolutions == {"q1": {"status": "sent", "request_id": "r1"}}
    assert result.state["batches"]["q2"]["status"] == "ready"


def test_eligible_reads_the_boundary():
    batch = ready("q1", line=10, at=AT)
    assert eligible(batch, Submission("r", boundary(AT + SEC)))
    assert eligible(batch, Submission("r", boundary(AT)))
    assert not eligible(batch, Submission("r", boundary(AT - SEC)))
    assert eligible(batch, Submission("r", boundary(AT - SEC, batch_ids=["q1"])))
    assert not eligible(batch, Submission("r", boundary(AT + SEC, excluded=["q1"])))
    assert not eligible(batch, Submission("r", boundary(AT + SEC, line=9)))


# -- Pre-pass ------------------------------------------------------------------------------------


def test_pre_pass_keeps_batch_ready_after_renumbering():  # 14
    state = state_with(ready("q1", line=40))
    result = apply_group(state, [question("q1", line=30), user("u0", line=20, origin="human")])
    assert result.state["batches"]["q1"] == {**state["batches"]["q1"], "line": 30}
    assert state["batches"]["q1"]["line"] == 40  # input not mutated
    assert result.snapshot_changed and result.state["revision"] == state["revision"] + 1


def test_pre_pass_keeps_the_first_questions():
    state = state_with(ready("q1", line=40))
    moved = question("q1", line=30)._replace(data={"source": "jsonl", "questions": [{"index": 0, "title": "Other"}]})
    result = apply_group(state, [moved])
    assert result.state["batches"]["q1"]["questions"] == state["batches"]["q1"]["questions"]


# -- Legacy origins ------------------------------------------------------------------------------


def test_legacy_origins_end_when_no_ready_batch_remains():  # 20
    state = state_with(ready("q1", line=10), legacy={"cid-a": "agent"})
    result = apply_group(state, [user("u1", line=12, origin="human")])
    assert result.state["legacy_origins"] == {}
    assert state["legacy_origins"] == {"cid-a": "agent"}
    assert apply_group(state, [user("u2", line=13, origin="human", client_id="cid-a")]).resolutions == {}
    assert apply_dismissal(state, "q1", "d1").state["legacy_origins"] == {}
    submitted = apply_submission(state, Submission(None, boundary(AT)))
    assert submitted.state["legacy_origins"] == {}


def test_legacy_origins_drop_alone_changes_the_state_but_not_the_snapshot():
    state = state_with(tombstone("q1", "sent", None), legacy={"cid-a": "agent"})
    result = apply_group(state, [user("u1", line=12, origin="agent")])
    assert result.changed and not result.snapshot_changed
    assert result.state["legacy_origins"] == {} and result.state["revision"] == state["revision"]


# -- R2 Dismissal --------------------------------------------------------------------------------


def test_dismissal_rules():  # R2
    state = state_with(ready("q1", line=10))
    result = apply_dismissal(state, "q1", "d1")
    assert result.resolutions == {"q1": {"status": "dismissed", "request_id": "d1"}}
    assert result.state["batches"]["q1"] == tombstone("q1", "dismissed", "d1")
    assert result.changed and result.snapshot_changed and result.state["revision"] == 2
    assert state["batches"]["q1"]["status"] == "ready"
    assert apply_dismissal(result.state, "q1", "d1").state is result.state
    assert apply_dismissal(result.state, "q1", "d2").state is result.state
    with pytest.raises(UiMessageError, match="async_questions_invalid"):
        apply_dismissal(state_with(ready("q2", line=11), tombstone("q1", "dismissed", "d1")), "q2", "d1")
    with pytest.raises(UiMessageError, match="async_questions_stale"):
        apply_dismissal(new_state(1), "q9", "d2")


def test_dismissal_id_of_a_sent_batch_is_not_a_dismissal():
    state = state_with(ready("q2", line=11), tombstone("q1", "sent", "d1"))
    assert apply_dismissal(state, "q2", "d1").resolutions == {"q2": {"status": "dismissed", "request_id": "d1"}}


# -- Copy on write -------------------------------------------------------------------------------


def test_apply_group_never_mutates_its_input():
    # q2 and q3 come after every submission: they stay ready, so `legacy_origins` stays too.
    state = state_with(
        ready("q1", line=10, at=Q_AT),
        ready("q2", line=40, at=AT),
        tombstone("q0", "sent", "r0"),
        send("r1", status="prepared", batch_ids=["q1", "q0"], excluded=["q2"], at=Q_AT + 5 * SEC),
        legacy={"cid-a": "agent"},
    )
    before = deepcopy(state)
    early = user("u2", line=13, client_id=build_client_id("human", Q_AT + SEC, "r2"))
    group = [
        question("q2", line=30, at=AT),
        user("u1", line=12, client_id=cid("r1")),
        early,
        question("q3", line=50, at=AT2),
    ]
    result = apply_group(state, group)
    assert state == before
    assert result.state["sends"]["r1"]["status"] == "accepted"
    assert result.state["batches"]["q0"] == tombstone("q0", "sent", "r0", also_sent=["r1"])
    assert result.state["batches"]["q1"] == tombstone("q1", "sent", "r2", also_sent=["r1"])
    assert result.state["batches"]["q2"] == ready("q2", line=30, at=AT)
    assert result.state["batches"]["q3"] == ready("q3", line=50, at=AT2)
    assert result.state["legacy_origins"] == {"cid-a": "agent"}
    assert result.resolutions == {
        "q0": {"status": "sent", "request_id": "r0", "also_sent": ["r1"]},
        "q1": {"status": "sent", "request_id": "r2", "also_sent": ["r1"]},
    }


# -- Relevance gate (§5.7) -----------------------------------------------------------------------


def test_relevant_facts_gate():  # 1, 2, 19
    assert relevant_facts(None, [user("u1", line=5, origin="human")]) == []
    ready_state = state_with(ready("q1", line=10))
    assert relevant_facts(ready_state, [user("u1", line=5, origin="human")]) == []
    assert relevant_facts(ready_state, [user("u1", line=12, origin="agent")]) == []
    assert len(relevant_facts(ready_state, [user("u1", line=12, origin="human")])) == 1
    assert relevant_facts(state_with(tombstone("q1", "sent", "r")), [question("q1", line=10)]) == []
    new_group = [user("u0", line=8, origin="human"), question("q2", line=9), user("u2", line=11, origin="human")]
    assert [f.key for f in relevant_facts(None, new_group)] == ["question:q2", "user:u2"]
    moved = [question("q1", line=4), user("u1", line=6, origin="human")]  # batch moved from 10 to 4
    assert [f.key for f in relevant_facts(ready_state, moved)] == ["question:q1", "user:u1"]
    ready_at_5 = state_with(ready("q1", line=5), send("r1", status="prepared", batch_ids=["q1"]))
    mixed = [user("u1", line=20, origin="human"), user("u2", line=21, client_id=cid("r1")), question("q2", line=22)]
    assert [f.key for f in relevant_facts(ready_at_5, mixed)] == ["user:u1", "user:u2", "question:q2"]  # point 3 OR 4


def test_relevant_facts_reads_the_group_in_source_order():
    # The pre-pass reads the questions in line order: the batch ends at line 12, after the user line.
    ready_state = state_with(ready("q1", line=10))
    group = [question("q1", line=12), question("q1", line=10), user("u1", line=11, origin="human")]
    assert [f.line for f in relevant_facts(ready_state, group)] == [12]


def _random_state(rng: random.Random) -> dict:
    items = []
    for index in range(rng.randint(0, 3)):
        line = rng.randint(1, 40)
        if rng.random() < 0.6:
            items.append(ready(f"q{index}", line=line, at=Q_AT + line * SEC))
        else:
            items.append(tombstone(f"q{index}", rng.choice(["sent", "dismissed"]), f"x{index}"))
    item_ids = [item["item_id"] for item in items]
    for index in range(rng.randint(0, 2)):
        selected = [item_id for item_id in item_ids if rng.random() < 0.5]
        excluded = [item_id for item_id in item_ids if item_id not in selected and rng.random() < 0.5]
        status = rng.choice(["prepared", "uncertain", "accepted"])
        at = Q_AT + rng.randint(0, 50) * SEC
        items.append(send(f"r{index}", status=status, batch_ids=selected, excluded=excluded, at=at))
    return state_with(*items, legacy={"cid-a": "agent"} if rng.random() < 0.3 else None)


def _random_group(rng: random.Random, state: dict) -> list:
    facts, lines, item_ids = [], set(), set()
    for index in range(rng.randint(1, 5)):
        line = rng.randint(1, 60)
        if line in lines:
            continue
        lines.add(line)
        at = Q_AT + line * SEC
        if rng.random() < 0.3:
            item_id = f"q{rng.randint(0, 5)}"
            if item_id not in item_ids:  # one question fact per item in a group
                item_ids.add(item_id)
                facts.append(question(item_id, line=line, at=at))
            continue
        kind = rng.random()
        if kind < 0.25 and state["sends"]:
            client_id = cid(rng.choice(sorted(state["sends"])))
        elif kind < 0.5:
            origin = rng.choice(["human", "agent", "internal"])
            client_id = build_client_id(origin, Q_AT + rng.randint(0, 60) * SEC, f"t{index}")
        elif kind < 0.6 and state["legacy_origins"]:
            client_id = "cid-a"
        else:
            client_id = None
        facts.append(user(f"u{index}", line=line, at=at, origin=rng.choice(["human", "agent"]), client_id=client_id))
    return facts


def test_relevance_gate_never_changes_the_group_result():  # §5.7
    for seed in range(3000):
        rng = random.Random(seed)
        state = _random_state(rng)
        facts = _random_group(rng, state)
        full = apply_group(state, facts)
        gated = apply_group(state, relevant_facts(state, facts))
        assert (gated.state, gated.resolutions, gated.changed) == (full.state, full.resolutions, full.changed), seed


def test_relevant_facts_skips_unmoved_ready_question():
    ready_state = state_with(ready("q1", line=10))
    assert relevant_facts(ready_state, [question("q1", line=10)]) == []


def test_relevant_facts_skips_known_send_and_legacy_lines():
    state = state_with(
        ready("q1", line=5),
        send("r1", status="accepted", batch_ids=["q1"]),
        legacy={"cid-a": "agent"},
    )
    lines = [user("u1", line=20, client_id=cid("r1")), user("u2", line=21, client_id="cid-a")]
    assert relevant_facts(state, lines) == []


def test_relevant_facts_reads_the_tw1_origin_and_admission():
    state = state_with(ready("q1", line=5, at=AT))
    after = user("u1", line=20, origin="agent", client_id=build_client_id("human", AT + SEC, "r1"))
    before = user("u2", line=21, client_id=build_client_id("human", AT - SEC, "r2"))
    agent = user("u3", line=22, client_id=build_client_id("agent", AT + SEC, "r3"))
    assert [f.key for f in relevant_facts(state, [after, before, agent])] == ["user:u1"]


def test_relevant_facts_keeps_structured_lines_after_a_new_question():
    state = state_with(send("r1", status="accepted", batch_ids=[], at=Q_AT + SEC))
    group = [question("q1", line=10), user("u1", line=12, client_id=cid("r1"))]
    assert [f.key for f in relevant_facts(state, group)] == ["question:q1", "user:u1"]


# -- Snapshot (§5.8) -----------------------------------------------------------------------------


def test_snapshot_of_selects_asked_resolutions():  # 10
    state = state_with(ready("q2", line=20), tombstone("q1", "sent", "r1"), tombstone("q0", "sent", "r0"))
    snap = snapshot_of(state, widget_enabled=True, item_ids=["q1", "zz", "q2"])
    assert snap["resolutions"] == {"q1": {"status": "sent", "request_id": "r1"}}
    assert [b["item_id"] for b in snap["batches"]] == ["q2"]
    assert snap["widget_enabled"] is True and snap["revision"] == 1
    assert snapshot_of(None, widget_enabled=False) == {
        "revision": 0,
        "batches": [],
        "resolutions": {},
        "widget_enabled": False,
    }


def test_snapshot_of_without_widget_flag_and_with_group_resolutions():
    state = state_with(ready("q2", line=20), tombstone("q1", "sent", "r1", also_sent=["r2"]))
    snap = snapshot_of(state, widget_enabled=None, resolutions={"q1": {"status": "sent", "request_id": "r1"}})
    assert snap == {
        "revision": 1,
        "batches": [ready("q2", line=20)],
        "resolutions": {"q1": {"status": "sent", "request_id": "r1"}},
    }
    assert snapshot_of(state, widget_enabled=None)["resolutions"] == {}
    asked = snapshot_of(state, widget_enabled=None, item_ids=["q1"])
    assert asked["resolutions"] == {"q1": {"status": "sent", "request_id": "r1", "also_sent": ["r2"]}}
    snap["batches"][0]["questions"].append("x")
    assert state["batches"]["q2"]["questions"] == ready("q2", line=20)["questions"]


def test_ready_batches_follow_the_source_order():
    state = state_with(ready("q3", line=30), tombstone("q0", "sent", None), ready("q1", line=10), ready("q2", line=20))
    assert [batch["item_id"] for batch in ready_batches(state)] == ["q1", "q2", "q3"]
    assert snapshot_of(state, widget_enabled=None)["batches"] == [
        ready("q1", line=10),
        ready("q2", line=20),
        ready("q3", line=30),
    ]


def test_group_result_snapshot_uses_the_group_resolutions():
    state = state_with(ready("q1", line=10), tombstone("q0", "sent", "r0"))
    result = apply_group(state, [user("u1", line=12, at=FIXED_AT)])
    snap = snapshot_of(result.state, widget_enabled=True, resolutions=result.resolutions)
    assert snap["batches"] == [] and snap["resolutions"] == {"q1": {"status": "sent", "request_id": None}}


def test_ready_not_after_compares_only_ready_batches_with_the_admission():
    state = state_with(ready("q1", line=1, at=Q_AT), tombstone("q0", "sent", "r0"))
    assert ready_not_after(state, Q_AT.isoformat()) and ready_not_after(state, AT.isoformat())
    assert not ready_not_after(state, (Q_AT - SEC).isoformat())
    assert not ready_not_after(state_with(tombstone("q0", "sent", "r0")), AT.isoformat())
