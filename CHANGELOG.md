# Changelog

## 0.3.0 - 2026-12-27
**Upgrade from 0.2.0.** Release 0.2.0 can write your access key into the output file: when a server repeats the key in an error event or in the status line, when `BENCHGATE_KEY` ends in a line break, or when the key file has more than one line. Check output files that 0.2.0 wrote, in the error rows, before you share them; if a key is in one that others have seen, replace the key.

Not run against a live llama.cpp or vLLM server: tested on synthetic pages.
- Changed: the first line of `--help` and the package description no longer say that the tool refuses to run, or defers, while real users are on the server. It goes by the server's metrics page. CORRECTIONS.md lists this and the other statements that were wrong.
- Changed: `examples/try_it.py` has a third case, a second client that arrives during the run, and says in its last line that all of it is synthetic. It now takes about 15 seconds.
- Added: `tools/facts.py` counts the facts line of the README from the repository; a test compares the two. DEFECTS.md gives the first release that has each fix, compared with the tags by a test.
- Added: CORRECTIONS.md, FAIL-CLOSED.md (the table of metrics pages, with the tests for each row) and METRICS.md (metric names and page rules), the last two moved out of the README. DEFECTS.md gives the day of each fix.
- Removed: `data/` (raw files of an earlier private script, run on a real server on 2026-12-03; not benchgate output, see CORRECTIONS.md), `results/FIXTURE-idle-run.*` (a fake-server run saved by version 0.1.0) and `tools/check_readme_numbers.py`. They stay in the git history and in the tag v0.2.0.
- Fixed: an access key that holds a quote or a backslash could be saved in the output file, with backslashes added, when a server repeated it inside an error object. It is now replaced by `[key]` there too.
- Fixed: an output file that cannot be written (in a folder that does not exist, for example) is refused with exit code 2 before anything is sent. Before, every request was sent and the results ended in a traceback. `run` now opens `--out` for appending at its start, so during a first run a file of that name exists and is empty.
- Fixed: a `--pause` below 0, or one that is not a number, is refused with exit code 2. Before, one request was sent, and then the run ended in a traceback.
- Fixed: Ctrl+C saves the rows that are closed, with `"interrupted": true` in the file, and the exit code is 130. The row in work is lost. Before, nothing was saved. If `--out` already holds an earlier run, that file is not touched: the closed rows go to `run.interrupted-1.json`, or the next free number, and with no closed row nothing is written. A run that comes to its end still replaces the file.
- Fixed: Ctrl+C ends `tools/live_trace.py capture` with exit code 130, and the trace stays unfinished, so `check` refuses it.
- **Fixed, may need action:** a metrics page without the prompt token counter switched off the check for other clients' tokens without a word. It is now refused. Name the counter with `--prompt-tokens-metric`, or give the check up with `--no-prompt-tokens-metric`.
- **Changed, may need action:** the page is read twice, `--second-look` seconds apart (default 1), before each request, because vLLM, SGLang and TGI can show 0 while a request is in its first step. Each request takes that much longer.
- **Changed, may need action:** the metrics page must come with code 200, with a length, whole, within 5 seconds and below 16 MiB, and not from a cache that says so. Samples with an old timestamp are not used. A page from a server that gives no length is refused.
- Fixed: a page that never changes was trusted for the whole run. If the prompt token counter does not move after our own request, the row is `contaminated` and the run ends with exit code 1. This also happens after a failed request, so one refused request can end a run.
- Added: status `unverified` (not counted) for a row where the counter did not move but is shown in steps too large to tell, as llama.cpp does from 1 million on.
- Fixed: after an engine restart that fell between two reads of one row, or whose first page had no counter, other clients' tokens were not noticed any more.
- Fixed: requests under names in capital letters, with words such as `ongoing`, or in the quoted form were not seen; nor was TGI's queue if only its batch size was named.
- Added: the output holds `second_look_s`, `max_foreign_prompt_tokens` and, per row, `cached_tokens`.
- Fixed: these pages looked idle and are now refused: requests in another state than running or waiting (`vllm:num_requests_swapped`), a second engine on the page, a label set that cannot be read or is negative. `--ignore-metric` passes over a gauge that is harmless.
- Fixed: a token counter that appears on the page only after the first check is now used from then on.
- Changed: after a deferral `run` waits `--pause` seconds, as after a request. Before, all repeats were used up at once on a busy server; a deferred run now takes longer.
- Changed: the reason for an unreadable page gives the HTTP code, and the one for unknown names ends in `; name yours with --running-metric (fail closed)`. Scripts that compare the text must change.
- Added: `--running-metric`, `--waiting-metric` and `--prompt-tokens-metric` for engines that are not built in, with the names for SGLang and TGI in METRICS.md, and `--key-for-metrics` for a llama.cpp server with an API key.
- Added: `tools/live_trace.py`, which records a run while a second client uses the server, and checks such a record offline. A trace of the fake server gives exit code 3, not 0. Tried on the fake server only.
- Changed: the fake server counts its open requests, and gives a longer answer if more than 256 tokens are asked for.
- Added: line and branch coverage in CI, with a floor.
- **Fixed, may need action:** an empty `--metrics-url` (for example from a shell variable that was not set) ran the benchmark with the gate off, on a server that may be in use. It now exits 2 and sends nothing; so does an empty `--key-file`. To run ungated, leave the option out.
- Fixed: a key file that is missing or cannot be opened ended in a traceback. It is now a message and exit 2.
- **Fixed, may need action:** an answer that broke off between two events was saved as `ok`. A row is now an `error` unless the stream had a `[DONE]` line, a `finish_reason` or a usage event; a server that sends none of the three always gives `error`.
- Fixed: one cut-off line in a `counters` snapshot file ended `--report` in a traceback, and the next snapshot was appended to that same line. The line is now named and skipped, the rest is reported, and the exit code is 1; a snapshot file that cannot be read is a message and exit 2.
- Fixed: `counters` on llama.cpp stored nothing, exited 0, and the report showed 0.00 tokens per second. It now reads llama.cpp's token counters.
- Changed: `counters` exits 1 and writes nothing when the page is unreadable or has no known counter.
- Changed: `counters --report` prints `not measured` for anything a server did not publish (before: `0` or `nan`). Scripts that parse the numbers must handle it.
- Changed: `summarize` adds two columns at the end, `gated` and `benchgate_version`, so ungated rows can be told apart. Readers that expect exactly eight columns must change.
- Changed: private vulnerability reporting is switched on for this repository, and SECURITY.md links to the report form.
- Fixed: the commit e-mail check in CI looked only at tags for a pull request, because there is no local branch; it now checks HEAD too.
- Added: DEFECTS.md, and `tools/revert_check.py`, which undoes each listed fix and checks that its regression test then fails.
- Fixed: an event of an unexpected shape in the answer (`data: null`, `"choices": [null]`, a token count that is text) stopped `run`, and the rows already measured were lost. It is now passed over. A quoted `"[DONE]"` counts as the end.
- Fixed: after a failed request, or an answer without a token count, our own prompt tokens could be reported as `other clients sent N prompt tokens`. The reason now says that they may be ours. Such requests are still deferred or marked, as before.
- Changed: a token count that cannot be right (not a number, negative, or 1e15 and more) is left out. Before, one such prompt token count could get later requests deferred on an idle server; they are now sent. The server's own counter is still checked.
- Changed: the version is `0.3.0`, so a result from this code cannot be read as one from 0.2.0.
- Fixed: a key file saved as UTF-16 or UTF-32 ended in a traceback. It is now refused with a message that says to save it as UTF-8.
- Changed: for a tag with a disallowed address, `commit_email_check` says to make the tag again. Before, it said to rewrite commits.
- Added: two limits of the commit e-mail check are now written down (`mergetag`, `--force`).
- Tests: the test for a cut connection did not cut one; it does now.
- Fixed: on Linux the pre-push hook never ran after the `cp` in CONTRIBUTING.md (then in the README), because the file was not marked as executable; git ignored it and pushed. If you installed it before, copy it again.
- Changed: the hook refuses the push when it finds no Python. Before, it said so and let the push through. `git push --no-verify` skips the hook.
- Fixed: a key file that starts with a byte order mark works now. The message for a key that is refused says what is allowed: printable ASCII characters only.
- Fixed: the pre-push hook refused every push if `python3` was only a placeholder that prints a hint, as Windows can have. It now takes the first of `python3` and `python` that really runs Python code. Copy the hook again to get this.
- Fixed: if somebody else had pushed first, the hook stopped with `bad object`. It now checks the whole history, and, without `--force`, git then says to fetch.
- Fixed: the hook did not look at the tagger address of an annotated tag that is pushed, only at commits. A tag with another address is refused now. Pull to get this: the installed hook uses the check in your current branch, so an older branch still has the old one. Tags that you pushed before were not checked by the hook; run `python tools/commit_email_check.py .` to check every tag in your clone.
- Fixed: the access key could be saved in the output file as part of an error: when a server repeated it in an error event or in the status line, or when `BENCHGATE_KEY` ended in a line break (then Python's own error quoted it). A line end is now cut off, a key that cannot be sent is refused with exit 2, and the key is replaced by `[key]` where it appears word for word. With Python warnings switched on, a refused request could also print it; that request is now closed. If you have older output files with such errors, check them before you share them.
- Added: GUARANTEES.md, a table of what the tool promises and the test for each promise, checked by `tests/test_guarantees.py`. That prompt, answer and key stay out of the output, and that `summarize` drops rows that are not results, had no test before.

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
- First public version. An earlier private script was rewritten without internal paths, names and dependencies; tests added. The script was run on a real server on 2026-12-03, this code never was. (Text corrected on 2026-12-27, see CORRECTIONS.md.)
- README: Results section states plainly that there is no real-server result yet; labelled fixture run saved under results/ (synthetic server, format sample only); tools/check_readme_numbers.py checks quoted fixture numbers against the saved files.
