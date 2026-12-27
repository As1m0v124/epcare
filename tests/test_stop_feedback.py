"""Offline failure injection. No connection to hardware or HTTP services."""
from types import SimpleNamespace
import time
import pytest
from fastapi import HTTPException
from services.control import driver, server


@pytest.fixture
def rig(monkeypatch):
    d = driver.RealEPDriver()
    d.connected = True
    d._chassis_pos = (0., 0., 0.)
    d._chassis_yaw = 0.
    d._battery = 65
    d._frame = object()
    d._pos_ts = d._att_ts = d._last_frame_ts = d._last_telemetry_ts = time.time()
    zeros = []
    simulated = [0.12]

    def speed(x, y, z):
        if x == y == z == 0:
            zeros.append(time.monotonic())
            if len(zeros) >= 3:  # Simulate loss of the first two zero-speed packets.
                simulated[0] = 0.
        else:
            simulated[0] = x
    d.ep = SimpleNamespace(chassis=SimpleNamespace(drive_speed=speed, stop=lambda: None),
                           gripper=SimpleNamespace(pause=lambda: None))
    monkeypatch.setattr(driver, 'audit', lambda *a, **kw: None)
    monkeypatch.setattr(server, 'audit', lambda *a, **kw: None)
    monkeypatch.setitem(server._state, 'driver', d)
    monkeypatch.setitem(server._state, 'estop', False)
    try:
        yield d, zeros, simulated
    finally:
        server._state['estop'] = False
        d.connected = False
        if hasattr(server, '_stop_retry'):
            server._stop_retry.set()
        time.sleep(.02)


def test_loss_of_first_two_stop_packets(rig):
    d, zeros, simulated = rig
    assert server.estop()['estop']
    time.sleep(.31)
    assert len(zeros) >= 3
    assert simulated[0] == 0.
    assert server.state()['estop']


@pytest.mark.parametrize('field', ['_pos_ts', '_att_ts', '_last_frame_ts'])
def test_stale_component_blocks_admission(rig, field):
    d, _, _ = rig
    setattr(d, field, time.time() - 3)
    with pytest.raises(HTTPException):
        server.guard_motion(d)


def test_cancelled_queued_motion_is_never_started(rig):
    d, _, _ = rig
    server._state['estop'] = True
    with pytest.raises(HTTPException):
        server.guard_motion(d)


def test_clear_refuses_stale_real_link(rig):
    d, _, _ = rig
    server._state['estop'] = True
    d._pos_ts = time.time() - 52.4
    with pytest.raises(HTTPException):
        server.clear_estop()
    assert server._state['estop']


def test_fresh_driver_is_eligible(rig):
    server.guard_motion(rig[0])


def test_video_stalls_during_linear_motion(rig, monkeypatch):
    d, zeros, _ = rig
    monkeypatch.setenv("EP_MOVE_MODE", "linear")
    d.motion_interlock = server.check_in_flight
    sent = []
    def send(x, y, z):
        if x or y or z:
            sent.append(x)
            d._last_frame_ts = time.time() - .5
        else:
            zeros.append(0)
    d.ep.chassis.drive_speed = send
    with pytest.raises(driver.MotionInhibited):
        d.move(.077, 0, 0, speed=.12)
    assert sent == [.12] and server.state()['estop']
    assert server.state()['feedback_fault'] == 'video'
    assert zeros


def test_repeat_estop_keeps_one_retry_loop(rig):
    server.estop()
    first = server._stop_retry
    assert server.estop()['physical_stop_verified'] is False
    assert server._stop_retry is first
    server.clear_estop()
    assert first.is_set()


def test_stale_arm_queue_item_rejected_before_execution(rig):
    d, _, _ = rig
    d._pos_ts = time.time() - 2
    with pytest.raises(driver.MotionInhibited):
        server.check_in_flight(d)
    assert server.state()['motion_inhibited']


@pytest.mark.parametrize('mode', ['stale', 'translating', 'turning', 'still'])
def test_final_pose_must_be_fresh_and_stationary(mode, rig):
    d, _, _ = rig
    def feedback(x, y, z):
        assert x == y == z == 0.
        if mode != 'stale':
            d._pos_ts = d._att_ts = d._last_frame_ts = time.time()
        if mode == 'translating':
            d._chassis_pos = (d._chassis_pos[0] + .008, 0., 0.)
        if mode == 'turning':
            d._chassis_yaw += 1.
    d.ep.chassis.drive_speed = feedback
    if mode == 'still':
        server.check_settling(d)
        assert not server.state()['estop']
    else:
        with pytest.raises(driver.MotionInhibited):
            server.check_settling(d)
        assert server.state()['estop']
