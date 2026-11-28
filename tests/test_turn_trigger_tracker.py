"""Pure tests of the turn trigger tracker (spec 2026-11-27-timeline-turn-triggers §4, §6)."""

from twicc.agent.turn_triggers import (
    CLASS_A_SOURCES,
    RootActivityOutcome,
    TriggerCause,
    TriggerSource,
    TurnTriggerTracker,
    classify_delivery,
    delivered_trigger_text,
)


def test_delivered_trigger_text_drops_the_internal_prompt_wrapper():
    # The cron renewal: opening and closing tags around the content.
    assert delivered_trigger_text("<twicc-cron-renewal>\nRecreate the cron.\n</twicc-cron-renewal>") == "Recreate the cron."
    # The cron restore: an opening tag only, after the injected context block.
    restore = "<twicc:context>\nk: v\n</twicc:context>\n\n<twicc-cron-restart>\nThis session was just resumed.\n\nDetails."
    assert delivered_trigger_text(restore) == "This session was just resumed.\n\nDetails."
    # The error resume: both tags on the same line as the content.
    assert delivered_trigger_text("<twicc-resume>Continue from where you left off.</twicc-resume>") == (
        "Continue from where you left off.")
    # A text without a wrapper keeps its content (the shell notice); an inner tag is not a wrapper.
    notice = ":: notice from TwiCC: background shell(s) still running\n\n- shell `b1`: \"x\""
    assert delivered_trigger_text(notice) == notice
    assert delivered_trigger_text("Use <twicc-resume> as a marker.") == "Use <twicc-resume> as a marker."


def _ordinary(key: str) -> TriggerCause:
    return TriggerCause(source=None, text="hello", key=key)


def _shell_notice(key: str) -> TriggerCause:
    return TriggerCause(source=TriggerSource.SHELL_NOTICE, text="notice", key=key)


def _summary(outcome: RootActivityOutcome) -> tuple:
    trigger = outcome.trigger
    trigger_view = None if trigger is None else (trigger.source, trigger.text, trigger.line_uuid)
    return trigger_view, tuple(cause.key for cause in outcome.dropped)


def test_sources_and_class_a():
    assert [source.value for source in TriggerSource] == [
        "cron",
        "wakeup",
        "background_task",
        "shell_notice",
        "cron_restore",
        "cron_renewal",
        "error_resume",
        "attachments_only",
        "unknown",
    ]
    assert CLASS_A_SOURCES == frozenset(
        {
            TriggerSource.SHELL_NOTICE,
            TriggerSource.CRON_RESTORE,
            TriggerSource.CRON_RENEWAL,
            TriggerSource.ERROR_RESUME,
            TriggerSource.ATTACHMENTS_ONLY,
        }
    )


def test_classify_delivery():
    assert classify_delivery("x", shell_notice=True, attachment_count=0) is TriggerSource.SHELL_NOTICE
    assert classify_delivery("/review", shell_notice=True, attachment_count=0) is TriggerSource.SHELL_NOTICE
    assert (
        classify_delivery("<twicc-cron-restart>\n…", shell_notice=False, attachment_count=0)
        is TriggerSource.CRON_RESTORE
    )
    assert (
        classify_delivery(
            "<twicc:context>\nk: v\n</twicc:context>\n\n<twicc-cron-renewal>\n…",
            shell_notice=False,
            attachment_count=0,
        )
        is TriggerSource.CRON_RENEWAL
    )
    assert (
        classify_delivery("<twicc-resume>You were…</twicc-resume>", shell_notice=False, attachment_count=0)
        is TriggerSource.ERROR_RESUME
    )
    assert classify_delivery("   ", shell_notice=False, attachment_count=2) is TriggerSource.ATTACHMENTS_ONLY
    assert (
        classify_delivery("<twicc:context>\nk: v\n</twicc:context>\n\n", shell_notice=False, attachment_count=1)
        is TriggerSource.ATTACHMENTS_ONLY
    )
    assert classify_delivery("   ", shell_notice=False, attachment_count=0) is None
    assert classify_delivery("hello", shell_notice=False, attachment_count=2) is None
    assert classify_delivery("/review", shell_notice=False, attachment_count=0) is None
    # A prefix not at the start of the text is an ordinary message.
    assert classify_delivery("see <twicc-resume>", shell_notice=False, attachment_count=0) is None


def test_continue_drops_all_pending():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("d1", _ordinary("d1"))
    tracker.note_delivery("d2", _shell_notice("d2"))
    tracker.note_lifecycle("c1", "started", "schedule_wakeup")
    outcome = tracker.on_root_activity(opened=False)
    assert _summary(outcome) == (None, ("d1", "d2", "c1"))


def test_ordinary_delivery_wins_over_announcement():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_lifecycle("c1", "started", "schedule_wakeup")
    tracker.note_delivery("d1", _ordinary("d1"))
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == (None, ("c1", "d1"))


def test_ordinary_delivery_wins_over_class_a():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("d1", _shell_notice("d1"))
    tracker.note_delivery("d2", _ordinary("d2"))
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == (None, ("d1", "d2"))


def test_class_a_wins_over_announcement():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_lifecycle("c1", "started", "schedule_wakeup")
    tracker.note_delivery("d1", _shell_notice("d1"))
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.SHELL_NOTICE, "notice", None), ("c1",))


def test_first_announcement_wins():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_lifecycle("c1", "started", "schedule_wakeup")
    tracker.note_lifecycle("c2", "started", "schedule_wakeup")
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.CRON, None, "c1"), ("c2",))


def test_first_class_a_wins():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("d1", _shell_notice("d1"))
    tracker.note_delivery("d2", TriggerCause(source=TriggerSource.ERROR_RESUME, text="resume", key="d2"))
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.SHELL_NOTICE, "notice", None), ("d2",))


def test_cause_during_completion_delay_triggers_next_opening():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_task_started("t1", main_owned=True)
    tracker.note_task_notification("t1", status="completed", summary="Background command done")
    # No root activity yet: the previous turn is in its completion delay, then closes.
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.BACKGROUND_TASK, "Background command done", None), ())
    assert outcome.trigger.status == "completed"
    assert outcome.trigger.key == "task:t1"


def test_no_cause_no_trigger():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == (None, ())


def test_lifecycle_started_of_twicc_uuid_rearms_delivery_never_unknown():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("u1", _ordinary("u1"))
    assert _summary(tracker.on_root_activity(opened=False)) == (None, ("u1",))
    assert tracker.note_lifecycle("u1", "started", None) is None
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == (None, ("u1",))


def test_lifecycle_started_rearms_class_a_delivery_as_trigger():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("u1", _shell_notice("u1"))
    tracker.on_root_activity(opened=False)
    assert tracker.note_lifecycle("u1", "started", None) is None
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.SHELL_NOTICE, "notice", None), ())


def test_lifecycle_rearm_keeps_first_position():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("u1", _shell_notice("u1"))
    tracker.note_delivery("u2", TriggerCause(source=TriggerSource.ERROR_RESUME, text="resume", key="u2"))
    # u1 is still pending: its re-arm keeps it first.
    assert tracker.note_lifecycle("u1", "started", None) is None
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.SHELL_NOTICE, "notice", None), ("u2",))


def test_lifecycle_completed_forgets_uuid():
    for state in ("completed", "cancelled"):
        tracker = TurnTriggerTracker(track_lifecycle=True)
        tracker.note_delivery("u1", _ordinary("u1"))
        tracker.on_root_activity(opened=True)
        assert tracker.note_lifecycle("u1", state, None) is None
        announcement = tracker.note_lifecycle("u1", "started", None)
        assert announcement is not None
        assert announcement.source is TriggerSource.UNKNOWN
        assert announcement.line_uuid is None
        outcome = tracker.on_root_activity(opened=True)
        assert _summary(outcome) == ((TriggerSource.UNKNOWN, None, None), ())


def test_lifecycle_other_states_return_none():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    assert tracker.note_lifecycle("c1", "queued", "schedule_wakeup") is None
    assert tracker.note_lifecycle("c1", "whatever", None) is None
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ())


def test_lifecycle_wakeup_sources():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    expected_ref = {"kind": "claude_uuid", "native_id": "c1", "turn_id": None}

    cron = tracker.note_lifecycle("c1", "started", "schedule_wakeup")
    assert cron.source is TriggerSource.CRON
    assert cron.line_uuid == "c1"
    assert cron.source_ref == expected_ref
    assert cron.key == "c1"

    wakeup = tracker.note_lifecycle("c2", "started", "loop_wakeup")
    assert wakeup.source is TriggerSource.WAKEUP
    assert wakeup.line_uuid == "c2"
    assert wakeup.source_ref == {"kind": "claude_uuid", "native_id": "c2", "turn_id": None}

    no_source = tracker.note_lifecycle("c3", "started", None)
    assert no_source.source is TriggerSource.UNKNOWN
    assert no_source.line_uuid is None

    other_source = tracker.note_lifecycle("c4", "started", "something_new")
    assert other_source.source is TriggerSource.UNKNOWN
    assert other_source.line_uuid is None

    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.CRON, None, "c1"), ("c2", "c3", "c4"))


def test_repeated_task_started_keeps_the_first_owner_record():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_task_started("t", main_owned=True)
    tracker.note_task_started("t", main_owned=False)
    tracker.note_task_notification("t", status="completed", summary="done")
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.BACKGROUND_TASK, "done", None), ())


def test_task_notification_needs_owner_record():
    tracker = TurnTriggerTracker(track_lifecycle=True)

    # Not started: ignored.
    tracker.note_task_notification("t0", status="stopped", summary="orphan")
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ())

    # Started, not owned by the main agent: ignored.
    tracker.note_task_started("t1", main_owned=False)
    tracker.note_task_notification("t1", status="completed", summary="subagent shell")
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ())

    # Owned by the main agent: a background_task cause.
    tracker.note_task_started("t2", main_owned=True)
    tracker.note_task_notification("t2", status="failed", summary="Background command failed")
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.BACKGROUND_TASK, "Background command failed", None), ())
    assert outcome.trigger.status == "failed"

    # The record is removed after its notification.
    tracker.note_task_notification("t2", status="completed", summary="again")
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ())

    # Stopped by TwiCC (forgotten) before its notification: ignored.
    tracker.note_task_started("t3", main_owned=True)
    tracker.forget_task("t3")
    tracker.note_task_notification("t3", status="stopped", summary="stopped")
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ())
    assert tracker.is_empty


def test_pending_cleared_after_each_root_activity():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("d1", _shell_notice("d1"))
    assert _summary(tracker.on_root_activity(opened=True)) == ((TriggerSource.SHELL_NOTICE, "notice", None), ())
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ())

    tracker.note_lifecycle("c1", "started", "loop_wakeup")
    assert _summary(tracker.on_root_activity(opened=False)) == (None, ("c1",))
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ())


def test_slash_command_turn_then_merged_notification_has_no_trigger():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    text = "/review"
    source = classify_delivery(text, shell_notice=False, attachment_count=0)
    tracker.note_delivery("d1", TriggerCause(source=source, text=text, key="d1"))
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ("d1",))

    tracker.note_task_started("t1", main_owned=True)
    tracker.note_task_notification("t1", status="completed", summary="done")
    assert _summary(tracker.on_root_activity(opened=False)) == (None, ("task:t1",))


def test_untracked_lifecycle_keeps_no_inflight_uuid():
    tracker = TurnTriggerTracker(track_lifecycle=False)
    tracker.note_delivery("u1", _ordinary("u1"))
    tracker.on_root_activity(opened=True)
    assert tracker.note_lifecycle("u1", "started", None) is None
    assert tracker.note_lifecycle("c1", "started", "schedule_wakeup") is None
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ())
    assert tracker.is_empty


def test_untracked_lifecycle_still_detects_class_a():
    tracker = TurnTriggerTracker(track_lifecycle=False)
    tracker.note_delivery("u1", _shell_notice("u1"))
    assert _summary(tracker.on_root_activity(opened=True)) == ((TriggerSource.SHELL_NOTICE, "notice", None), ())
    assert tracker.is_empty


def test_delivery_without_key_takes_its_uuid():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("u1", TriggerCause(source=TriggerSource.SHELL_NOTICE, text="notice"))
    outcome = tracker.on_root_activity(opened=True)
    assert outcome.trigger.key == "u1"


def test_tracked_inflight_uuid_survives_root_activity_until_completed():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("u1", _ordinary("u1"))
    tracker.on_root_activity(opened=True)
    assert not tracker.is_empty
    tracker.note_lifecycle("u1", "completed", None)
    assert tracker.is_empty


def test_lifecycle_started_before_note_delivery_gives_no_unknown():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    announcement = tracker.note_lifecycle("u1", "started", None)
    assert announcement.source is TriggerSource.UNKNOWN
    tracker.note_lifecycle("c1", "started", "schedule_wakeup")
    # The delivery of u1 is noted after its ``started``: it replaces the unknown cause in place.
    tracker.note_delivery("u1", _ordinary("u1"))
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == (None, ("u1", "c1"))
    assert [cause.source for cause in outcome.dropped] == [None, TriggerSource.CRON]
    assert outcome.dropped[0] == _ordinary("u1")
    # Nothing stays pending; the in-flight uuid stays until its lifecycle ends.
    assert _summary(tracker.on_root_activity(opened=True)) == (None, ())
    tracker.note_lifecycle("u1", "completed", None)
    assert tracker.is_empty


def test_lifecycle_started_before_class_a_delivery_gives_class_a():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_lifecycle("c1", "started", "schedule_wakeup")
    tracker.note_lifecycle("u1", "started", None)
    tracker.note_delivery("u1", _shell_notice("u1"))
    outcome = tracker.on_root_activity(opened=True)
    assert _summary(outcome) == ((TriggerSource.SHELL_NOTICE, "notice", None), ("c1",))


def test_unknown_keeps_source_ref_without_line_uuid():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    unknown = tracker.note_lifecycle("c9", "started", None)
    assert unknown.source is TriggerSource.UNKNOWN
    assert unknown.line_uuid is None
    assert unknown.source_ref == {"kind": "claude_uuid", "native_id": "c9", "turn_id": None}


def test_forget_delivery_drops_pending_and_in_flight():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("u1", TriggerCause(source=TriggerSource.ERROR_RESUME, text="<twicc-resume>go"))
    tracker.note_delivery("u2", _shell_notice("u2"))
    tracker.forget_delivery("u1")
    # A later ``started`` of the rejected uuid is no TwiCC delivery any more.
    assert _summary(tracker.on_root_activity(opened=True)) == ((TriggerSource.SHELL_NOTICE, "notice", None), ())
    tracker.note_lifecycle("u2", "completed", None)
    assert tracker.is_empty
    # Unknown uuid: no-op.
    tracker.forget_delivery("missing")
    assert tracker.is_empty


def test_forget_delivery_after_root_activity_drops_in_flight_only():
    tracker = TurnTriggerTracker(track_lifecycle=True)
    tracker.note_delivery("u1", _ordinary("u1"))
    tracker.on_root_activity(opened=True)
    tracker.forget_delivery("u1")
    assert tracker.is_empty
