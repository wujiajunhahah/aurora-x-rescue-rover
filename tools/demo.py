"""旧入口：等于 tools/find.py --stage 3（避障找人偶）。新用法看 find.py。"""

import runpy
import sys
from pathlib import Path

args = sys.argv[1:]
if "--stage" not in args:
    args = ["--stage", "3", *args]
sys.argv = ["find.py", *args]
runpy.run_path(str(Path(__file__).resolve().parent / "find.py"), run_name="__main__")
