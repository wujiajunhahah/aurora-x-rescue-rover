# Contributing

Thanks for your interest. This started as a four-person HKUST course project, and outside issues, questions and pull
requests are welcome. English or 中文 are both fine.

## Ask first, then build

- **Questions** ("how do I run it", "why this design") go to [Discussions](https://github.com/wujiajunhahah/aurora-x-rescue-rover/discussions).
- **Bugs** go to [Issues](https://github.com/wujiajunhahah/aurora-x-rescue-rover/issues/new/choose), using the bug template.
- **Bigger changes** (new search strategy, new detector, firmware protocol): open an issue first so we can agree on the
  interface before you write code.

## Set up

```bash
git clone https://github.com/wujiajunhahah/aurora-x-rescue-rover.git
cd aurora-x-rescue-rover
./scripts/setup.sh            # creates .venv and installs dependencies
.venv/bin/pytest -q           # no hardware needed
.venv/bin/ruff check .
./scripts/run_console.sh --mock --target mannequin-v6   # simulator console
```

The demo weights and data are in the [Releases](https://github.com/wujiajunhahah/aurora-x-rescue-rover/releases);
[docs/ASSETS.md](docs/ASSETS.md) lists what goes where.

## Pull requests

1. Branch from `main` (`hw/…`, `vision/…`, `nav/…`, `docs/…`).
2. Keep one change per PR. Commit messages look like `feat(patrol): …`, `fix(protocol): …`, `docs: …`.
3. Run `pytest` and `ruff check .` before pushing; CI runs both.
4. Fill in the PR template: what changed, how you checked it, and what you did **not** check.
5. If you changed search or navigation logic, run the simulator checks named in [AGENTS.md](AGENTS.md) §4
   (for example `pytest tests/test_patrol.py`, `tools/nav_eval.py`) and paste the numbers.

## Ground rules

- **Motion must be stoppable.** Any code that sends motion commands must send stop (`$7,0,0,0#`) on exit, on error and when
  video times out. Test new motion code with the wheels lifted and short pulses first.
- **Only measured numbers.** Results in docs and PRs come with their conditions (date, firmware, target, how many runs).
  A target value such as "10 FPS" is not a result.
- **No large or private files in git**: weights, datasets, videos, WiFi names or passwords, keys. Large files go to Releases.
- **No vendor material.** Yahboom's manuals, code and app stay out of the repo (see [NOTICE.md](NOTICE.md)).
- Credit open-source code you use, and record design trade-offs in [docs/DECISIONS.md](docs/DECISIONS.md).

By contributing you agree that your contribution is licensed under the [AGPL-3.0](LICENSE), and you agree to follow the
[Code of Conduct](CODE_OF_CONDUCT.md).
