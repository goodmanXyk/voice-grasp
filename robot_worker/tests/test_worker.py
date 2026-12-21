import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import worker as worker_module
from worker import (
    _placement_gripper_position,
    build_runtime,
    first_pending_subtask,
    first_running_subtask,
    load_config,
    run_task,
    simulated_tray,
)


def simulated_config():
    config = load_config(ROOT / "config.example.json")
    config["simulate"] = True
    config["allow_motion"] = False
    return config


def test_single_arm_loops_until_no_objects():
    config = simulated_config()
    config["workflow"]["mode"] = "full_sort"
    config["simulated_object_count"] = 2
    state, arm = build_runtime(config)
    task = {"id": "t1", "device_id": "d1", "subtasks": [{"seq": 0, "status": "pending", "device_id": "d1"}]}
    result = run_task(config, task, state, arm)
    assert result["reason"] == "NO_OBJECTS"
    assert result["placed_count"] == 2


def test_tray_full_has_no_selection():
    tray = simulated_tray({1, 2, 3, 4, 5, 6})
    assert tray["selected_empty_pocket_id"] is None


def test_tms_subtask_assignment():
    task = {"device_id": "d1", "subtasks": [{"seq": 0, "status": "pending", "device_id": "d1"}]}
    assert first_pending_subtask(task, "d1") is not None
    assert first_pending_subtask(task, "d2") is None


def test_running_subtask_can_be_resumed_after_worker_restart():
    task = {
        "device_id": "d1",
        "subtasks": [{"seq": 0, "status": "running", "device_id": "d1"}],
    }
    assert first_running_subtask(task, "d1") is not None
    assert first_running_subtask(task, "d2") is None


def test_place_gripper_opening_uses_measured_span():
    config = simulated_config()
    position, span, source = _placement_gripper_position(
        config, {"depth_filter": {"object_max_span_m": 0.08}}
    )
    assert position == 90  # 8 cm object + 1 cm margin on a 10 cm gripper
    assert span == 0.08
    assert source == "depth_filter.object_max_span_m"


def test_place_gripper_unknown_size_fails_safe_to_full_open():
    config = simulated_config()
    position, span, source = _placement_gripper_position(config, {})
    assert position == 100
    assert span == 0.0
    assert source == "missing"


def test_grasp_requires_stable_amplitude_above_five():
    config = simulated_config()
    assert config["motion"]["minimum_grasp_amplitude"] == 5.0
    target = {"x": 0.10, "y": -0.30, "z": 0.02, "rz": 0.0}
    originals = (
        worker_module.move_to_pose,
        worker_module.set_gripper,
        worker_module.gripper_amplitude,
        worker_module.time.sleep,
    )
    try:
        worker_module.move_to_pose = lambda *_args, **_kwargs: None
        worker_module.set_gripper = lambda *_args, **_kwargs: None
        worker_module.time.sleep = lambda *_args, **_kwargs: None
        for amplitude, expected in ((0.0, False), (4.99, False), (5.0, True), (6.0, True), (11.0, True)):
            worker_module.gripper_amplitude = lambda _arm, value=amplitude: value
            assert worker_module._execute_grasp_motion(config, {}, target) is expected
    finally:
        (
            worker_module.move_to_pose,
            worker_module.set_gripper,
            worker_module.gripper_amplitude,
            worker_module.time.sleep,
        ) = originals


def test_grasp_feedback_is_sampled_after_return_to_photo_pose():
    config = simulated_config()
    target = {"x": 0.10, "y": -0.30, "z": 0.05, "rz": 0.0}
    moves = []
    originals = (
        worker_module.move_to_pose,
        worker_module.set_gripper,
        worker_module.gripper_amplitude,
        worker_module.time.sleep,
    )
    try:
        worker_module.move_to_pose = lambda _arm, pose: moves.append(dict(pose))
        worker_module.set_gripper = lambda *_args, **_kwargs: None
        worker_module.gripper_amplitude = lambda _arm: (
            8.0 if moves and moves[-1] == config["poses"]["pick_photo"] else 0.0
        )
        worker_module.time.sleep = lambda *_args, **_kwargs: None
        assert worker_module._execute_grasp_motion(config, {}, target) is True
        assert moves[-1] == config["poses"]["pick_photo"]
    finally:
        (
            worker_module.move_to_pose,
            worker_module.set_gripper,
            worker_module.gripper_amplitude,
            worker_module.time.sleep,
        ) = originals


def test_transport_monitor_publishes_global_amplitude_and_detects_below_five():
    config = simulated_config()
    config["simulate"] = False
    config["motion"]["gripper_monitor_start_delay_s"] = 0.0
    config["motion"]["gripper_monitor_interval_s"] = 0.03
    config["motion"]["gripper_loss_samples"] = 3

    class FakeRobot:
        def __init__(self):
            self.stop_count = 0

        def stop_move(self):
            self.stop_count += 1

    arm = {"robot": FakeRobot(), "connected": True}
    originals = (worker_module.gripper_amplitude, worker_module.time.sleep)
    try:
        worker_module.gripper_amplitude = lambda _arm: 4.0
        monitor = worker_module._GripperMonitor(config, arm)
        monitor.start()
        deadline = worker_module.time.monotonic() + 1.0
        while not monitor.lost_event.is_set() and worker_module.time.monotonic() < deadline:
            originals[1](0.01)
        monitor.stop()
        assert monitor.lost_event.is_set()
        assert arm["robot"].stop_count == 1
        assert arm["gripper_monitor_active"] is False
        assert arm["gripper_monitor_amplitude"] == 4.0
        amplitude, timestamp = worker_module.latest_gripper_amplitude()
        assert amplitude == 4.0
        assert timestamp is not None
    finally:
        worker_module.gripper_amplitude, worker_module.time.sleep = originals


def test_transport_monitor_keeps_amplitude_five_as_valid_boundary():
    config = simulated_config()
    config["simulate"] = False
    config["motion"]["gripper_monitor_start_delay_s"] = 0.0
    config["motion"]["gripper_monitor_interval_s"] = 0.03
    config["motion"]["gripper_loss_samples"] = 3
    arm = {"robot": type("Robot", (), {"stop_move": lambda self: None})(), "connected": True}
    originals = (worker_module.gripper_amplitude, worker_module.time.sleep)
    try:
        worker_module.gripper_amplitude = lambda _arm: 5.0
        monitor = worker_module._GripperMonitor(config, arm)
        monitor.start()
        originals[1](0.15)
        monitor.stop()
        assert not monitor.lost_event.is_set()
    finally:
        worker_module.gripper_amplitude, worker_module.time.sleep = originals


def test_nonflat_grasp_gets_two_mm_extra_sink_but_flat_does_not():
    config = simulated_config()
    originals = (
        worker_module.move_to_pose,
        worker_module.set_gripper,
        worker_module.gripper_amplitude,
        worker_module.time.sleep,
    )
    all_moves = []
    try:
        worker_module.move_to_pose = lambda _arm, pose: all_moves.append(dict(pose))
        worker_module.set_gripper = lambda *_args, **_kwargs: None
        worker_module.gripper_amplitude = lambda _arm: 8.0
        worker_module.time.sleep = lambda *_args, **_kwargs: None
        worker_module._execute_grasp_motion(
            config, {}, {"x": 0.1, "y": -0.3, "z": 0.01, "rz": 0.0}
        )
        flat_grasp_z = all_moves[1]["z"]
        all_moves.clear()
        worker_module._execute_grasp_motion(
            config, {}, {"x": 0.1, "y": -0.3, "z": 0.05, "rz": 0.0}
        )
        nonflat_grasp_z = all_moves[1]["z"]
        assert flat_grasp_z == 0.01 - 0.012
        assert nonflat_grasp_z == 0.05 - 0.014
    finally:
        (
            worker_module.move_to_pose,
            worker_module.set_gripper,
            worker_module.gripper_amplitude,
            worker_module.time.sleep,
        ) = originals
