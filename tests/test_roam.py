"""避障搜索：掉头时把转动时长拆成脉冲（不能死循环、和不能变）。"""

from search_car.roam import chunks


def test_chunks_sum_and_limit():
    for total in (0, 1, 634, 900, 901, 1799, 2500):
        parts = chunks(total, 900)
        assert sum(parts) == total
        assert all(0 < p <= 900 for p in parts)


def test_chunks_fraction_regression():
    """634 ms（135° ÷ 213°/s）一段就发完，不会剩下 0 ms 的尾巴（原来的浮点余数死循环）。"""
    assert chunks(634, 900) == [634]


class _FakeConsole:
    """假控制台：第 1 个地方扫满一圈没有（NOT_FOUND），第 2 个地方到达。记下所有指令。"""

    def __init__(self, found_at_station: int = 2, dets=(), new_frames: bool = True):
        self.calls, self.station, self.polls = [], 0, 0
        self.found_at, self.cruise = found_at_station, False
        self.dets, self.new_frames, self.frame = list(dets), new_frames, 0

    def api(self, base, path, body=None, timeout=5):
        self.calls.append((path, body))
        if path == "/api/patrol" and body and body.get("action") == "start":
            self.station, self.polls = self.station + 1, 0
        if path == "/api/cruise" and body:
            self.cruise = body.get("action") == "start"
        if path == "/api/status":
            self.polls += 1
            self.frame += 1 if self.new_frames else 0
            done = self.polls >= 2
            phase = "SCAN"
            if done:
                phase = "ARRIVED" if self.station >= self.found_at else "NOT_FOUND"
            return {
                "control": {"estopped": False, "cruise": self.cruise},
                "stream": {"frame_age": 0.1},
                "detector": {"detections": self.dets, "processed": self.frame},
                "patrol": {"phase": phase, "message": phase.lower()},
            }
        if path == "/api/record":
            return {"ok": True, "file": "rec_test.avi"}
        return {"ok": True}

    def paths(self, name):
        return [b for p, b in self.calls if p == name]


def _run_stage(stage, monkeypatch, fake=None, **kw):
    import time as _time

    from search_car import roam as R

    fake = fake or _FakeConsole()
    monkeypatch.setattr(R, "api", fake.api)
    monkeypatch.setattr(R, "frame_jpeg", lambda base: b"")
    real_sleep = _time.sleep
    monkeypatch.setattr(R.time, "sleep", lambda s: real_sleep(min(s, 0.005)))
    cfg = R.RoamConfig(**{"stage": stage, "seconds": 30, "leg_m": 0.05, "record": False, **kw})
    return R.Roam("http://x", cfg).run(), fake


def test_stage2_scans_moves_straight_then_scans_again(monkeypatch):
    r, fake = _run_stage(2, monkeypatch)
    assert r.result == "ARRIVED" and r.stations == 2
    starts = [b for b in fake.paths("/api/patrol") if b.get("action") == "start"]
    assert [b["sweeps"] for b in starts] == [1, 1]  # 每个地方都扫满一整圈
    assert any(b and b.get("motion") == "forward" for b in fake.paths("/api/pulse"))  # 直走
    assert not [b for b in fake.paths("/api/cruise") if b.get("action") == "start"]  # 不开避障巡航
    assert r.turns == 0  # 第一段沿车头直走，不转


def test_stage3_cruises_and_searches_at_the_same_time(monkeypatch):
    """D-052：一开始就避障巡航、同时识别；认出就停下确认，
    第 1 次没确认住就接着巡航，第 2 次到达。"""
    dets = [{"conf": 0.8, "cx": 0.5, "cy": 0.5, "w": 0.2, "h": 0.5}]
    r, fake = _run_stage(3, monkeypatch, fake=_FakeConsole(dets=dets), ignore_after_miss_s=0.01)
    assert r.result == "ARRIVED" and r.stations == 2 and r.handoffs == 2
    first = next(p for p, b in fake.calls if p in ("/api/cruise", "/api/patrol"))
    assert first == "/api/cruise"  # 先走，不先原地扫
    assert len([b for b in fake.paths("/api/cruise") if b.get("action") == "start"]) == 2
    assert [b["sweeps"] for b in fake.paths("/api/patrol") if b.get("action") == "start"] == [1, 1]
    assert not [b for b in fake.paths("/api/pulse") if b and b.get("motion") == "forward"]


def test_stage1_scans_in_place_until_arrival(monkeypatch):
    r, fake = _run_stage(1, monkeypatch)
    starts = [b for b in fake.paths("/api/patrol") if b.get("action") == "start"]
    assert [b["sweeps"] for b in starts] == [0]  # 原地一直扫
    assert not fake.paths("/api/pulse") and not [
        b for b in fake.paths("/api/cruise") if b.get("action") == "start"
    ]


def test_square_spiral_expands_then_circles_the_start():
    from itertools import islice

    from search_car.roam import square_spiral

    assert list(islice(square_spiral(0.75, 1.5), 8)) == [0.75, 0.75, 1.5, 1.5, 1.5, 1.5, 1.5, 1.5]


def test_square_spiral_route_reaches_every_part_of_the_area():
    """起点朝前、每段后右转 90°：3×3 m 里任何一点离某个扫描点都 ≤ 1.1 m（扫描点不偏向一边）。"""
    import math
    from itertools import islice

    from search_car.roam import square_spiral

    x = y = h = 0.0
    spots = [(0.0, 0.0)]
    for leg in islice(square_spiral(0.75, 1.5), 6):
        x, y = x + leg * math.sin(math.radians(h)), y + leg * math.cos(math.radians(h))
        spots.append((x, y))
        h += 90
    grid = [(gx / 10, gy / 10) for gx in range(-15, 16) for gy in range(-15, 16)]
    assert max(min(math.dist(p, s) for s in spots) for p in grid) <= 1.1
    xs, ys = [s[0] for s in spots], [s[1] for s in spots]
    assert min(xs) < 0 < max(xs) and min(ys) < 0 < max(ys)  # 四个方向都去了


def test_mock_range_hides_a_far_target(monkeypatch):
    """模拟器可选「远了认不出」：演练走着找时目标一开始看不到。默认不变。"""
    from search_car.mock import MockWorld

    monkeypatch.setenv("SEARCH_CAR_MOCK_TARGET", "0,-2")  # 正前方 2 m
    monkeypatch.setenv("SEARCH_CAR_MOCK_RANGE_M", "1")
    assert MockWorld().person_box() is None
    monkeypatch.setenv("SEARCH_CAR_MOCK_RANGE_M", "3")
    assert MockWorld().person_box() is not None
    monkeypatch.delenv("SEARCH_CAR_MOCK_TARGET")
    monkeypatch.delenv("SEARCH_CAR_MOCK_RANGE_M")
    assert MockWorld().target == (-1.2, 0.9) and MockWorld().detect_range_m is None


def test_moving_stops_only_when_two_different_frames_see_it(monkeypatch):
    """走的途中：同一帧被读到好几次不算（单帧误检不该让车停下扫一整圈）；两个不同的帧都看到才停。"""
    det = [{"cx": 0.5, "cy": 0.5, "w": 0.2, "h": 0.4, "conf": 0.6}]
    r, _ = _run_stage(2, monkeypatch, fake=_FakeConsole(dets=det, new_frames=False))
    assert r.handoffs == 0
    r, _ = _run_stage(2, monkeypatch, fake=_FakeConsole(dets=det, new_frames=True))
    assert r.handoffs >= 1


class _TokenConsole(_FakeConsole):
    """带令牌的控制台：第 revoke_at 次查状态时令牌被作废（有人碰了摇杆）。"""

    def __init__(self, revoke_at=3, **kw):
        super().__init__(**kw)
        self.token, self.revoke_at = None, revoke_at

    def api(self, base, path, body=None, timeout=5):
        if path == "/api/auto":
            self.calls.append((path, body))
            if body.get("action") == "begin":
                self.token = 7
                return {"ok": True, "token": 7}
            return {"ok": True}
        if body and "token" in body and body["token"] != self.token:
            self.calls.append((path, body))
            if body.get("action") in ("stop", "end") or path == "/api/release":
                return {"ok": True, "ignored": "task already stopped"}
            return {"ok": False, "error": "taken over"}
        r = super().api(base, path, body, timeout)
        if path == "/api/status":
            if self.polls >= self.revoke_at:
                self.token = None
            r["auto"] = {"token": self.token}
        return r


def test_roam_stops_at_once_when_its_token_is_revoked(monkeypatch):
    """人工接管：令牌一作废，找人偶马上停，所有动作都带令牌，不再发任何动作，也不改灯。"""
    r, fake = _run_stage(3, monkeypatch, fake=_TokenConsole())
    assert r.result is None and r.stop_reason.startswith("taken over")
    moves = [(p, b) for p, b in fake.calls if p in ("/api/pulse", "/api/servo", "/api/cruise")]
    assert moves and all(b.get("token") == 7 for _, b in moves)
    polls = [i for i, (p, _) in enumerate(fake.calls) if p == "/api/status"]
    after = fake.calls[polls[fake.revoke_at - 1] + 1 :]  # 令牌作废那次查状态之后：只剩收尾
    assert {p for p, _ in after} <= {"/api/patrol", "/api/cruise", "/api/release", "/api/auto"}
    assert all(b.get("action") in (None, "stop", "end") for p, b in after if p != "/api/release")
    assert not [b for p, b in fake.calls if p == "/api/signal" and b.get("pattern") == "stopped"]
    assert fake.calls[-1] == ("/api/auto", {"action": "end", "token": 7})


def test_lost_camera_ends_the_round_with_a_reason(monkeypatch):
    """画面断了：看不见就别走，停车结束这一轮，灯琥珀色。"""

    class Blind(_FakeConsole):
        def api(self, base, path, body=None, timeout=5):
            r = super().api(base, path, body, timeout)
            if path == "/api/status":
                r["stream"] = {"connected": False, "frame_age": 9}
            return r

    r, fake = _run_stage(3, monkeypatch, fake=Blind(), video_lost_s=0.05)
    assert r.result is None and "camera lost" in r.stop_reason
    assert fake.paths("/api/signal")[-1] == {"pattern": "stopped"}
    assert fake.paths("/api/cruise")[-1] == {"action": "stop"}


def test_avoid_cruise_that_runs_its_time_turns_the_light_off(monkeypatch):
    r, fake = _run_stage(0, monkeypatch, seconds=0.2)
    assert r.result is None and fake.paths("/api/signal")[-1] == {"pattern": "off"}


def test_a_console_refusal_is_read_not_raised(monkeypatch):
    """控制台用 409 拒绝时（urllib 会抛 HTTPError）：读出原因；「被接管」= 整轮停，其余照常返回。"""
    import io
    import json
    import urllib.error

    import pytest

    from search_car import roam as R

    reply = {}

    def api(base, path, body=None, timeout=5):
        data = io.BytesIO(json.dumps(reply).encode())
        raise urllib.error.HTTPError(base + path, 409, "Conflict", {}, data)

    monkeypatch.setattr(R, "api", api)
    roam = R.Roam("http://x", R.RoamConfig())
    reply.update(ok=False, error="taken over")
    with pytest.raises(R.TakenOver):
        roam._req("/api/pulse", {"motion": "forward", "ms": 100})
    reply.update(error="another task is running")
    assert roam._req("/api/cruise", {"action": "start"}) == reply
