# Changelog

## 0.2.0 - 2026-12-22 (first tagged release)
- Fixed: a metrics page without the running or waiting numbers (another engine, a renamed metric) looked idle, so the benchmark ran on a busy server. It is now refused.
- Fixed: `NaN`, lines with a timestamp, and labels with `}` in a value also looked idle.
- Fixed: if the first metrics read failed, the check for other clients' tokens was off for the whole run.
- Fixed: an error event in the stream, or a stream without content, was saved as `ok`.
- Fixed: a connection cut in the middle of a response stopped the program and lost all rows.
- Added: a second metrics check after each request. If requests are running or waiting, other clients' prompt tokens grew past the threshold, or the token counter fell (engine restart), the row is `contaminated` and not counted. `--settle` sets how long our own request may still be listed. The summary line has a new count for it.
- Added: llama.cpp metric names.
- Added: `benchgate` command (pyproject.toml), `examples/try_it.py`, CI on Linux and Windows, tests that run the README command, SECURITY.md, CONTRIBUTING.md, issue templates.
- Timings now use a monotonic clock.

## 0.1.0 - 2026-12-18 (never tagged)
- First public packaging of code that ran in a private home lab. Rewritten to remove internal paths, names and dependencies; tests added.
- README: Results section states plainly that there is no real-server result yet; labelled fixture run saved under results/ (synthetic server, format sample only); tools/check_readme_numbers.py checks quoted fixture numbers against the saved files.
