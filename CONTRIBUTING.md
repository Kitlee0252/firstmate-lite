# Contributing to firstmate-lite

Work on a branch in an isolated checkout and keep private home files out of Git.
Use temporary homes for tests.
Run `tests/run.sh` with Git, Python 3.10+ and Node.js 22 for shell syntax, Python and plugin tests.
[CI](.github/workflows/ci.yml) runs the suite on pull requests and pushes to main.

Keep changes focused and include a behavioral regression test.
Keep always-loaded safety rules intact and move conditional detail into the relevant skill.
Run `python3 tests/measure.py --write` after changing measured files.
Submit changes to main through [no-mistakes](https://github.com/kunchenguid/no-mistakes) with the intent, verification evidence and any untested limits.
Leave merging to the maintainer.

For installed updates follow [update-lite](skills/update-lite/SKILL.md).
For Firstmate ports run `python3 skills/update-lite/scripts/upstream.py --remote --strict` and follow the [porting checklist](docs/MAINTENANCE.md#porting-firstmate-upstream).
