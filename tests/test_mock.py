"""控制台模拟器：人偶的框、贴近时照真车的样子、障碍物、演示动画用的逐帧轨迹。"""

import json

from search_car.mock import MockTrace, MockWorld


def _world(monkeypatch, target="0,-1", obstacles="", partial=""):
    monkeypatch.setenv("SEARCH_CAR_MOCK_TARGET", target)
    monkeypatch.setenv("SEARCH_CAR_MOCK_OBSTACLES", obstacles)
    monkeypatch.setenv("SEARCH_CAR_MOCK_PARTIAL", partial)
    return MockWorld()


def test_mannequin_box_is_half_the_frame_at_1_m_and_fills_it_up_close(monkeypatch):
    assert abs(_world(monkeypatch, "0,-1").person_box()[3] - 0.5) < 0.01
    assert _world(monkeypatch, "0,-0.4").person_box()[3] == 1.0


def test_up_close_detections_mostly_vanish_and_partial_boxes_appear(monkeypatch):
    """真车 11-30：框占满画面后几乎检不到；17:54 冒出一个框高 0.53、置信度 0.28 的小框。"""
    w = _world(monkeypatch, "0,-0.4", partial="0.5")
    dets = [d for _ in range(400) for d in w.detect() if d.conf >= 0.25]
    full = [d for d in dets if d.h == 1.0]
    part = [d for d in dets if d.conf < 0.45]  # 随机误检的置信度 ≥ 0.45，不算
    assert len(full) < 0.3 * 400  # 中间检测率 0.8，比画面还高时只剩约 0.16
    assert part and all(d.h <= 0.65 and d.conf <= 0.35 for d in part)
    w = _world(monkeypatch, "0,-1")  # 1 m 外照常检到，不冒小框
    dets = [d for _ in range(200) for d in w.detect() if d.conf >= 0.55]
    assert len(dets) > 0.6 * 200 and all(abs(d.h - 0.5) < 0.01 for d in dets)


def test_obstacle_hides_the_target_shows_on_sonar_and_stops_the_car(monkeypatch):
    w = _world(monkeypatch, "0,-1.5", obstacles="0,-0.6,0.15")
    assert w.person_box() is None  # 挡住了
    assert abs(w.ultrasonic_cm() - 35.5) < 0.1  # 0.6 - 0.15 - 车头 0.095
    with w.lock:
        for _ in range(100):  # 往前推 1 m：顶到障碍物就停
            w._move(0, -0.01)
    assert w.bumps == 1 and -0.36 < w.z < -0.33
    assert _world(monkeypatch, "0,-1.5").ultrasonic_cm() > 130  # 没有障碍物：看到的是人偶


def test_trace_writes_the_world_then_one_row_per_tenth_of_a_second(tmp_path, monkeypatch):
    w = _world(monkeypatch, "0,-1", obstacles="1,0,0.2")
    path = tmp_path / "trace.jsonl"
    tr = MockTrace(path, w)
    w.detect()
    status = {"phase": "SCAN", "message": "Scanning", "events": ["  0.0s Patrol started"]}
    tr.tick(status, "rec_x.avi")
    tr.tick(status)  # 0.1 s 之内：不记
    tr._last = 0.0
    tr.tick(status)  # 事件没变：不再记事件
    tr._last = 0.0
    tr.tick({**status, "events": status["events"] + ["  1.2s Target confirmed at -5 deg"]})
    tr.close()
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    assert rows[0]["world"]["target"] == [0.0, -1.0] and rows[0]["world"]["obstacles"] == [
        [1.0, 0.0, 0.2]
    ]
    assert len(rows) == 4 and rows[1]["phase"] == "SCAN" and rows[1]["rec"] == "rec_x.avi"
    assert "dets" in rows[1] and "dets" not in rows[2]  # 只记新的一帧
    assert rows[1]["events"] == ["  0.0s Patrol started"] and "events" not in rows[2]
    assert rows[3]["events"] == ["  1.2s Target confirmed at -5 deg"]
    tr.tick(status)  # 关了以后不再写，也不报错
