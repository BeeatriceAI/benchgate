# benchgate

**What it is:** a speed test for a chat server that other people may be using at the same time. It measures the time to the first token and the tokens per second after that. One Python file, standard library only.

**Who it is for:** people who share one model server between testing and everyday work, for example a home lab or a small team.

**What it will not do:** It sends no benchmark request while the server's metrics page shows other requests, or when that page cannot be read. It cannot see a person whom that page does not show.

**It has never been run against a real server.** Everything in the repository was tested on a small fake server that is part of the repository, or on metrics pages written by hand. No number here says anything about a real model or a real machine.

<!-- facts: written by tools/facts.py, do not edit by hand -->
**Facts**, counted by `tools/facts.py` and checked in CI: 160 tests; coverage floor 94%; CI on Linux (Python 3.9, 3.12, 3.14) and Windows (Python 3.12); last release 0.3.0, 2026-12-27; 53 defects listed, the fixes of 0 are not in that release; runs against a real server: 0
<!-- /facts -->

## Try it in one minute

After `git clone https://github.com/BeeatriceAI/benchgate` and `cd benchgate`:

```console
$ python examples/try_it.py
idle server: exit 0, ok, first token after ... s, ... tokens/s
busy server: exit 1, deferred, 3 request(s) running or waiting
a user arrives: ... deferral(s) and 0 benchmark request(s) while the user's request was open, next request ... s after it ended
all three ran against the fake server in examples/: synthetic, no result about any real server
```

Needs: git and Python 3.9 or newer. No GPU, nothing to install.

It starts a fake server from the examples folder three times: idle, busy with 3 requests, and idle with a second client that plays a user. That client sends one long request after the first result. The benchmark defers while the user's request is open and sends its next request after it has ended. The fake server returns synthetic tokens, so the timings mean nothing. The test suite runs this same command and compares the output. It took about 15 seconds on our Windows machine. If your system has no `python` command, use `python3`, or `py` on Windows.

## Limits

**Never tested:**

- **A real server.** `run`, `counters` and the trace tool have only ever talked to `examples/fake_server.py` and to small servers inside the tests. Nobody has checked the measured times against a reference.
- Metric names on a live page. They come from source code and documentation, for `run` and for `counters`, and are tested against pages written by hand (`tests/pages/`).
- The end of an answer from a live server. The tests use streams written after the vLLM and llama.cpp server source, as read on 2026-12-22.
- macOS. Its job in CI was removed on 2026-12-22 (commit `201afc1`).
- A comparison with any other benchmark tool.

**What the gate cannot see.** It believes the metrics page.

- A page that is silently old. Before our first request nothing gives it away, so that one request is sent. The check after it then ends the run.
- A gauge that lags longer than the second look.
- An engine behind a load balancer whose page is not the one read.
- Other programs on the same GPU.
- Requests under a name that does not sound like it. Which other gauges count as requests is decided by their name alone.
- A short request by someone else that starts after our first check and is over at the next one. It goes unnoticed while it stays under the token threshold (default 1,500 prompt tokens). If it is the only one, it may even end within the `--settle` seconds.
- With `--no-prompt-tokens-metric`, everything except running and waiting requests. A page that never changes is then not noticed.

**What the numbers do not say.**

- One request at a time only. There is no concurrent load, no throughput under load, no dataset and no percentiles.
- One sample per cell unless you pass `--repeat`. A single sample is not a distribution.
- Times are taken at the client, so gateway and network are inside the time to first token.
- An answer counts as complete if the stream has a `[DONE]` line, a `finish_reason` or a usage event without choices. A server that sends none of the three always gives `error`. An answer that breaks off after `finish_reason` is still `ok`, without token count and speed.
- llama.cpp adds generated tokens to its counter only when a request ends (read in its source, not measured). With short intervals `gen_tok/s` can show 0.00 during a long answer and a jump after it.

**What can go wrong in a run.**

- llama.cpp does not count prompt tokens it had in its cache, while the count in its answer may include them. The tokens we subtract as ours can then be slightly too many.
- The prompt tokens of a request that fails, or whose answer has no token count, look like those of other clients. If they pass the threshold, the rest of the run is deferred. Start again, or raise `--max-foreign-prompt-tokens`, which makes the check less strict.
- A disk that fills up during the run costs the results, because the file is written at the end.

## Why

Benchmark tools usually assume a server that nobody else is using. On a shared server a benchmark slows down other people's work. At the same time, other people's work changes the benchmark's numbers. benchgate checks the server's metrics page before each request and sends nothing while others are on it.

## How it works

**Before every request** benchgate reads the engine's Prometheus `/metrics` page. If it looks idle, it waits `--second-look` seconds (default 1) and reads it again. No request is sent if one of these is true at either look:

- requests are running or waiting;
- other clients' prompt tokens grew by more than a threshold since the start (our own are subtracted), or any were counted between the two looks;
- the page cannot be read, is cut short, says that it comes from a cache, or has samples with a timestamp more than a minute old;
- the page lacks a number the gate needs, or shows requests under a name the gate does not know.

The row is then recorded as `deferred`, with the reason, and never counted as a result. The next check follows after `--pause` seconds.

**After every request** it reads the page again. The row is marked `contaminated` and not counted in these cases:

- requests are still running or waiting. One running request gets `--settle` seconds (default 3) to disappear, because it can be our own;
- other clients' prompt tokens grew past the threshold;
- the token counter fell (engine restart) or disappeared, or the page is gone;
- the counter did not move at all after our own request. Then the page is old or belongs to another server, and the run ends with exit code 1.

After a request that failed, nobody can tell whether the counter should have moved. So one refused request on a live server ends the run too.

**The request.** One at a time, streaming. Every prompt has a random number near its start, so that a prefix cache cannot hold the rest of it. This was not checked on a real server. Time to first token runs from the start of the request to the first streamed content or reasoning text. Tokens per second are (completion tokens - 1) / (end - first token), with the token count that the server reports.

**What is stored.** No prompt and no answer text. The access key comes from a file or from `BENCHGATE_KEY`, and the tool does not write or print it. An error message is saved (200 characters, with our own words). The key is removed from it where it appears word for word, also with backslashes before its quotes, slashes or backslashes; an encoded, shortened or altered copy stays. Read the error rows before you share a file.

**`counters`** stores a snapshot of the engine's own counters. Its report gives tokens per second, requests per hour and the mean time to first token between snapshots, and skips counter resets after an engine restart.

## Install and use

The last release is 0.3.0 from 2026-12-27. **If you have 0.2.0, upgrade:** it can write the access key into the output file. Check the error rows of files it wrote before you share them. [DEFECTS.md](DEFECTS.md) gives the first release that has each fix.

```
pip install --upgrade git+https://github.com/BeeatriceAI/benchgate@v0.3.0
```

Or copy `benchgate.py`: one file, Python 3.9 or newer, no dependencies. Each command below is one line, so it works in any shell:

```
python benchgate.py run --base http://127.0.0.1:8000/v1 --model my-model --metrics-url http://127.0.0.1:8000/metrics --words 150 1500 6000 --out run.json
python benchgate.py summarize run.json
python benchgate.py counters --metrics-url http://127.0.0.1:8000/metrics --out counters.jsonl
python benchgate.py counters --report counters.jsonl
```

`run` writes one row per request to `run.json`, with a status and, for every row that is not a result, the reason. `summarize` prints the `ok` rows as CSV. `counters` appends one snapshot of the engine's own counters per call (run it from a scheduler) and reports the rates between snapshots.

| Exit code of `run` | Meaning |
|---|---|
| 0 | at least one row is `ok` |
| 1 | no row is `ok`, or the run was ended because the metrics page is not a live one |
| 2 | refused before anything was sent: an option, the key or the output file cannot work |
| 130 | Ctrl+C: the closed rows are saved, with `"interrupted": true`; the row in work is lost |

A run that comes to its end replaces the file named by `--out`. A run stopped with Ctrl+C does not: if that file holds an earlier run, the closed rows go to `run.interrupted-1.json`.

| Status of a row | Counted as a result? |
|---|---|
| `ok` | yes |
| `deferred` | no: nothing was sent |
| `contaminated` | no: sent, but the check after it found other work, a restart or a page that is not live |
| `unverified` | no: sent, but the page shows its counter in steps too large to tell |
| `error` | no: the request failed or the answer was not complete |

Two engines are built in: vLLM and llama.cpp `llama-server` (start it with `--metrics`). For any other engine, or after a rename, nothing is sent until you name the metrics yourself. [METRICS.md](METRICS.md) has the names for four engines, the rules a metrics page must meet, and what a lagging gauge means for you. [FAIL-CLOSED.md](FAIL-CLOSED.md) lists what the gate does with each kind of page, with the tool's own reason text and a test for each row.

## A trace of deferral and resume

**No trace of a real server has been recorded yet.** The tests run the tool against `examples/fake_server.py`; a trace of that server is reported as `SYNTHETIC` and never gives exit code 0. That goes by a mark on the page of the fake server, which somebody can take out. What a trace cannot show: that the server was real, or that the recorder was honest. The hashes tell only whether a file is still the one whose last hash was published. Both clients run in one process on one clock. The trace has no prompt, answer, address or key, but it has the `--server` text and the model name; the run file has `--model` as you typed it.

`tools/live_trace.py` records what the gate does while a second client uses the server. It runs the real `benchgate run`. After the first result, the second client, which plays the user, sends one long request over its own connection. The trace holds every read of the metrics page, every decision and the times of every request, one JSON line each. The tool is in the repository, not in the installed package.

```
python tools/live_trace.py capture --trace trace.jsonl --out run.json --server "engine, version, flags" --base http://127.0.0.1:8000/v1 --model my-model --metrics-url http://127.0.0.1:8000/metrics
python tools/live_trace.py check trace.jsonl --run run.json
```

`check` needs no server. It compares the hashes, gives the recorded numbers to the gate again and requires the same decisions, and compares each row with what was decided. Deferral and resume are shown only if there was a result before the second client's request, at least one deferral and no benchmark request while it was open, and a result after it. It also prints what the operator changed about the gate. Exit codes: 0 shown, 3 shown but synthetic, 1 not shown or a problem. If the server is in use from the start, neither client sends anything.

## Numbers

No numbers are claimed. There is no result from a real server, so the repository publishes no table of measurements and no chart. When a real run exists it will be added as `results/RUN-<date>.json` with `results/RECEIPT.md`, which gives the command line, the benchgate commit, the engine version and the time.

**Older files you may find.** On 2026-12-03 an earlier private script was run on a real server. That script was not benchgate, and benchgate itself was not run there. The script's raw files stood in the folder `data/` from 2026-12-04 to 2026-12-27. We removed them because nobody can recount them with the code in this repository. They are still in the git history and in the tag v0.2.0. They include one failed attempt: after its first two requests the script took its own traffic for that of somebody else, and deferred the other ten. [CORRECTIONS.md](CORRECTIONS.md#the-removed-files-of-2026-12-03) shows how to see that in the file.

If you run it against a real vLLM or llama.cpp server, please tell us what happened, also if it went wrong. Use the issue form named ["Report from a real server"](https://github.com/BeeatriceAI/benchgate/issues/new?template=real-server.yml) and leave out keys, prompts and host names. We will link the reports from this section.

## Check it yourself

[![tests](https://github.com/BeeatriceAI/benchgate/actions/workflows/tests.yml/badge.svg)](https://github.com/BeeatriceAI/benchgate/actions/workflows/tests.yml)
[![licence](https://img.shields.io/github/license/BeeatriceAI/benchgate)](LICENSE)

| Claim | Command |
|---|---|
| The tests pass | `python -m unittest discover -s tests` |
| Each listed defect is caught by its test | `python tools/revert_check.py` |
| Each guarantee is held by its test | `python -m unittest discover -s tests -p test_guarantees.py` |
| The facts line above is current | `python tools/facts.py --check` |
| The corrected statements were where CORRECTIONS.md says, and are gone | `python -m unittest discover -s tests -p test_docs.py` (needs the git history) |

The first command includes the others and prints nothing for about 5 minutes. CI runs it on every pull request, and measures line and branch coverage of `benchgate.py`. The coverage number says which lines ran, not that each is checked. [GUARANTEES.md](GUARANTEES.md) names the test for each promise of the tool.

## Mistakes and corrections

DEFECTS.md lists every defect found so far, with the day it was fixed, the fix commit and the test that fails without the fix. A script undoes each fix in a temporary copy and checks that its test then fails. CORRECTIONS.md lists statements on these pages that were wrong or that nobody could check, with what is true. So far all of them were found by the project's own reviews. None came from a user report.

[DEFECTS.md](DEFECTS.md) · [CORRECTIONS.md](CORRECTIONS.md) · [CHANGELOG.md](CHANGELOG.md)

## How this is made

- Written by AI coding agents, directed by the owner, who is one person.
- Checked by CI on every pull request. A second agent session reviewed some of the changes, not all.
- No person outside the project has reviewed the code.

The full statement is in [HOW-THIS-IS-MADE.md](HOW-THIS-IS-MADE.md).

## Related projects

[postgate](https://github.com/BeeatriceAI/postgate) · [benchgate](https://github.com/BeeatriceAI/benchgate) · [genesis-recipes](https://github.com/BeeatriceAI/genesis-recipes)<br>
[ledgerchain](https://github.com/BeeatriceAI/ledgerchain) · [agentic-lab-playbook](https://github.com/danielargudin/agentic-lab-playbook) · [Qwen4-35B-A3B GGUF](https://rafikiaos.com/models/qwen4-35b-a3b-gguf/) · [models on Hugging Face](https://huggingface.co/rafikiaos)

## Licence

Apache-2.0. If this saved you time, please consider giving the repository a star.
