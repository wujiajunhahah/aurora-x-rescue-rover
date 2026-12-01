"""实验总表：现场答的「真到达」「停车 cm」「碰撞」要出现在人看的 LOG.md 里。"""

from search_car import explog


def _table(path):
    lines = path.read_text().splitlines()
    split = lambda ln: [c.strip() for c in ln.strip().strip("|").split("|")]  # noqa: E731
    head = split(lines[2])
    return [dict(zip(head, split(ln))) for ln in lines[4:]]


def test_log_shows_what_the_operator_answered(tmp_path, monkeypatch):
    monkeypatch.setattr(explog, "DIR", tmp_path)
    folder = "captures/sessions/find_s1_x"
    n1 = explog.record(
        "find.py", "mannequin-cv", "ARRIVED", 28.4, f"{folder}/01",
        found_s=9.4, stage=1, arrived=True, stop_cm=11, note="很稳",
    )  # fmt: skip
    n2 = explog.record(
        "find.py", "mannequin-cv", "NOT_FOUND", 300, f"{folder}/02",
        stage=3, arrived=False, bumps=2,
    )  # fmt: skip
    n3 = explog.record("web console", "mannequin-cv", "ARRIVED", 31.0, f"{folder}/03")
    assert (n1, n2, n3) == (1, 2, 3)
    rows = _table(tmp_path / "LOG.md")
    assert [r["真到达"] for r in rows] == ["是", "否", ""]  # 网页没人答：留空
    assert [r["停车 cm"] for r in rows] == ["11", "", ""]
    assert [r["碰撞"] for r in rows] == ["", "2", ""]
    assert rows[0]["备注"] == "很稳" and rows[1]["阶段"] == "3"
