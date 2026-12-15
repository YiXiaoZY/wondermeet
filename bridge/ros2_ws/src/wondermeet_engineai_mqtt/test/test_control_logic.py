from datetime import datetime, timezone

from wondermeet_engineai_mqtt.control_logic import ControlLogic
from wondermeet_engineai_mqtt.protocol import ControlCommand

NOW = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)


def command(
    action='state',
    *,
    state='stand',
    session='session-1',
    seq=1,
    issued_at=NOW,
):
    return ControlCommand(
        session_id=session,
        sequence=seq,
        action=action,
        state=state if action == 'state' else None,
        issued_at=issued_at,
        expires_at=issued_at,
    )


def make_logic():
    now = [0.0]
    logic = ControlLogic(state_timeout=2.0, clock=lambda: now[0])
    return logic, now


def test_state_requires_fresh_motion_state():
    logic, now = make_logic()
    decision = logic.handle(command(state='lock', seq=1))
    assert not decision.accepted
    assert decision.target is None

    logic.update_motion_state('idle', ['passive'])
    now[0] = 3.0
    decision = logic.handle(command(state='lock', seq=2))
    assert not decision.accepted

    logic.update_motion_state('idle', ['passive'])
    decision = logic.handle(command(state='lock', seq=3))
    assert decision.accepted
    assert decision.target == 'passive'


def test_state_mapping_and_noop():
    logic, _ = make_logic()
    logic.update_motion_state('idle', ['passive'])
    decision = logic.handle(command(state='lock'))
    assert decision.accepted and decision.target == 'passive' and not decision.is_stop

    logic.update_motion_state('idle', ['passive'])
    decision = logic.handle(command(state='idle', seq=2))
    assert decision.accepted
    assert decision.target is None  # already idle


def test_rejects_transition_not_in_robot_whitelist():
    logic, _ = make_logic()
    logic.update_motion_state('idle', ['passive'])
    decision = logic.handle(command(state='stand'))
    assert not decision.accepted
    assert 'passive' in decision.reason
    assert decision.target is None


def test_sequence_is_consumed_even_when_transition_is_rejected():
    logic, _ = make_logic()
    logic.update_motion_state('idle', ['passive'])
    rejected = logic.handle(command(state='stand', seq=1))
    assert not rejected.accepted

    logic.update_motion_state('idle', ['passive'])
    duplicate = logic.handle(command(state='lock', seq=1))
    assert not duplicate.accepted
    assert 'sequence' in duplicate.reason

    accepted = logic.handle(command(state='lock', seq=2))
    assert accepted.accepted and accepted.target == 'passive'

    newer = logic.handle(command(state='lock', seq=1))
    assert not newer.accepted


def test_new_session_replaces_active_session_but_stale_issued_at_is_rejected():
    logic, _ = make_logic()
    logic.update_motion_state('idle', ['passive'])
    first = logic.handle(command(session='session-1', seq=5, state='lock'))
    assert first.accepted

    logic.update_motion_state('passive', ['idle'])
    stale = logic.handle(
        command(
            session='session-2', seq=0, state='idle',
            issued_at=datetime(2026, 12, 15, 11, 59, 59, tzinfo=timezone.utc),
        )
    )
    assert not stale.accepted
    assert '旧会话' in stale.reason

    fresh = logic.handle(
        command(
            session='session-2', seq=0, state='idle',
            issued_at=datetime(2026, 12, 15, 12, 0, 1, tzinfo=timezone.utc),
        )
    )
    assert fresh.accepted and fresh.target == 'idle'


def test_stop_is_always_accepted_and_is_highest_priority():
    logic, _ = make_logic()
    decision = logic.handle(command('stop'))
    assert decision.accepted and decision.is_stop
    assert decision.target == 'passive'

    logic.update_motion_state('idle', ['passive'])
    logic.handle(command(state='lock', seq=5))
    logic.update_motion_state('passive', ['idle'])
    stop = logic.handle(command('stop', session='session-1', seq=6))
    assert stop.target == 'passive'

    # stop advanced the active session sequence
    logic.update_motion_state('passive', ['idle'])
    assert not logic.handle(command(state='idle', session='session-1', seq=5)).accepted


def test_unknown_state_is_rejected():
    logic, _ = make_logic()
    logic.update_motion_state('idle', ['passive'])
    decision = logic.handle(command(state='dance'))
    assert not decision.accepted


def test_gait_states_map_to_engineai_motions():
    # LB+X / LB+Y / LB+↓ 对应原厂 rl_amp / rl_terrain / lower_body_balance。
    expected = {'amp': 'rl_amp', 'terrain': 'rl_terrain', 'balance': 'lower_body_balance'}
    logic, _ = make_logic()
    for seq, (state, motion) in enumerate(expected.items(), start=1):
        logic.update_motion_state('pd_stand', ['passive', *expected.values()])
        decision = logic.handle(command(state=state, seq=seq))
        assert decision.accepted, decision.reason
        assert decision.target == motion


def test_gait_rejected_when_robot_does_not_offer_it():
    logic, _ = make_logic()
    logic.update_motion_state('passive', ['idle', 'pd_stand'])
    decision = logic.handle(command(state='terrain'))
    assert not decision.accepted
    assert decision.target is None
