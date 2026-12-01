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
