"""tools/find.py 每轮跑完问现场的人：问答逻辑不连车也能测。"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _find():
    spec = importlib.util.spec_from_file_location("find_tool", ROOT / "tools" / "find.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _answers(*replies):
    """假装现场的人按顺序回答。"""
    it = iter(replies)
    return lambda prompt: next(it)


def test_round_asks_stop_distance_only_when_it_arrived():
    find = _find()
    q = find.ask_round(1, ask=_answers("y", "12", "左腿先碰到"))
    assert q == {"arrived": True, "stop_cm": 12, "bumps": None, "note": "左腿先碰到"}
    q = find.ask_round(1, ask=_answers("n", ""))
    assert q == {"arrived": False, "stop_cm": None, "bumps": None, "note": ""}


def test_round_asks_bumps_only_in_stage_3():
    find = _find()
    q = find.ask_round(3, ask=_answers("y", "", "", ""))
    assert q["stop_cm"] is None and q["bumps"] == 0  # 回车跳过距离、碰撞默认 0
    q = find.ask_round(3, ask=_answers("n", "2", "撞纸箱"))
    assert q == {"arrived": False, "stop_cm": None, "bumps": 2, "note": "撞纸箱"}


def test_number_question_asks_again_until_it_gets_a_number():
    find = _find()
    assert find.ask_number("?", ask=_answers("十二", "12.5")) == 12.5
    assert find.ask_number("?", 0, ask=_answers("")) == 0


def test_failed_calibration_says_why_and_which_values_it_keeps(tmp_path):
    """真车 12-02：装膜后标定失败只打了一行英文错误，没说这次用的是什么值。"""
    find = _find()
    cal = tmp_path / "patrol.json"
    cal.write_text('{"rotate_deg_per_s": 240.0, "servo_center": 72}')
    err = "camera servo: image shift not measurable (low texture, or servo not moving)"
    hint = find.calibration_hint(err, cal)
    assert "纹理太少" in hint and "240.0°/s" in hint and "72°" in hint


def test_ctrl_c_still_records_the_round_when_the_console_already_quit(tmp_path, monkeypatch):
    """真车 12-02：Ctrl+C 同时停掉了控制台，补发急停连不上就报错退出，三轮都没进实验总表。"""
    from types import SimpleNamespace
    from urllib.error import URLError

    find = _find()
    calls = []

    def api(base, path, body=None):
        calls.append(path)
        if path == "/api/estop":
            raise URLError("Connection refused")  # 控制台已经收尾退出
        return {}

    res = SimpleNamespace(
        result="",
        stop_reason="",
        events=["  0.0s stage 1"],
        found_s=None,
        seconds=116.4,
        stations=1,
        turns=22,
        video="rec_x.avi",
    )

    class Roam:
        def __init__(self, *a, **k):
            self.res = res

        def run(self):
            raise KeyboardInterrupt

    logged = {}
    monkeypatch.setattr(find, "api", api)
    monkeypatch.setattr(find, "Roam", Roam)
    monkeypatch.setattr(find, "load_roam_config", lambda *a, **k: None)
    monkeypatch.setattr(
        find,
        "ask_round",
        lambda stage: {"arrived": False, "stop_cm": None, "bumps": None, "note": ""},
    )
    monkeypatch.setattr(
        find.explog, "record", lambda *a, **k: logged.update(result=a[2], video=k["video"]) or 7
    )
    a = SimpleNamespace(
        target="mannequin-cv", stage=1, leg=0.75, area=3.0, seconds=300, wall=0, mock=False
    )
    assert find.one_round(a, "http://x", tmp_path / "01") == "INTERRUPTED"
    assert calls == ["/api/reset", "/api/estop"]
    assert logged == {"result": "INTERRUPTED", "video": "rec_x.avi"}
    assert (tmp_path / "01" / "events.txt").read_text() == "  0.0s stage 1"
