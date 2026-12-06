"""短浸泡：固定种子乱点 + 故障注入 20 s，不变量全部成立（长跑用 tools/soak_console.py）。"""

from search_car import soak


def test_short_soak_keeps_invariants():
    report = soak.run(20, seed=11, log=None)
    assert report.ok, report.summary()
    assert sum(report.ops.values()) >= 15
    assert report.estops, "没覆盖到急停"
