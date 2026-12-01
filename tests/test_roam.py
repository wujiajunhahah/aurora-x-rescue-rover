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

    def __init__(self, found_at_station: int = 2):
        self.calls, self.station, self.polls = [], 0, 0
        self.found_at, self.cruise = found_at_station, False

    def api(self, base, path, body=None, timeout=5):
        self.calls.append((path, body))
        if path == "/api/patrol" and body and body.get("action") == "start":
            self.station, self.polls = self.station + 1, 0
        if path == "/api/cruise" and body:
            self.cruise = body.get("action") == "start"
        if path == "/api/status":
            self.polls += 1
            done = self.polls >= 2
            phase = "SCAN"
            if done:
                phase = "ARRIVED" if self.station >= self.found_at else "NOT_FOUND"
            return {
                "control": {"estopped": False, "cruise": self.cruise},
                "stream": {"frame_age": 0.1},
                "detector": {"detections": []},
                "patrol": {"phase": phase, "message": phase.lower()},
            }
        if path == "/api/record":
            return {"ok": True, "file": "rec_test.avi"}
        return {"ok": True}

    def paths(self, name):
        return [b for p, b in self.calls if p == name]


def _run_stage(stage, monkeypatch, **kw):
    import time as _time

    from search_car import roam as R

    fake = _FakeConsole()
    monkeypatch.setattr(R, "api", fake.api)
    monkeypatch.setattr(R, "frame_jpeg", lambda base: b"")
    real_sleep = _time.sleep
    monkeypatch.setattr(R.time, "sleep", lambda s: real_sleep(min(s, 0.005)))
    cfg = R.RoamConfig(stage=stage, seconds=30, leg_m=0.05, record=False, **kw)
    return R.Roam("http://x", cfg).run(), fake


def test_stage2_scans_moves_straight_then_scans_again(monkeypatch):
    r, fake = _run_stage(2, monkeypatch)
    assert r.result == "ARRIVED" and r.stations == 2
    starts = [b for b in fake.paths("/api/patrol") if b.get("action") == "start"]
    assert [b["sweeps"] for b in starts] == [1, 1]  # 每个地方都扫满一整圈
    assert any(b and b.get("motion") == "forward" for b in fake.paths("/api/pulse"))  # 直走
    assert not [b for b in fake.paths("/api/cruise") if b.get("action") == "start"]  # 不开避障巡航
    assert r.turns == 0  # 第一段沿车头直走，不转


def test_stage3_moves_by_firmware_cruise(monkeypatch):
    r, fake = _run_stage(3, monkeypatch)
    assert r.result == "ARRIVED" and r.stations == 2
    assert [b for b in fake.paths("/api/cruise") if b.get("action") == "start"]  # 避障巡航挪地方
    assert not [b for b in fake.paths("/api/pulse") if b and b.get("motion") == "forward"]


def test_stage1_scans_in_place_until_arrival(monkeypatch):
    r, fake = _run_stage(1, monkeypatch)
    starts = [b for b in fake.paths("/api/patrol") if b.get("action") == "start"]
    assert [b["sweeps"] for b in starts] == [0]  # 原地一直扫
    assert not fake.paths("/api/pulse") and not [
        b for b in fake.paths("/api/cruise") if b.get("action") == "start"
    ]
