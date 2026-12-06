"""短浸泡：固定种子乱点 + 故障注入，每样操作至少一遍，不变量全部成立（长跑用 soak_console.py）。"""

from search_car import soak


def test_short_soak_covers_every_operation_and_keeps_invariants():
    report = soak.run(15, seed=11, log=None)
    assert report.ok, report.summary()
    assert set(report.ops) == set(soak.OPS), report.summary()  # 每样操作都做过（含急停、遥控器）
