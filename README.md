# benchgate

[![tests](https://github.com/BeeatriceAI/benchgate/actions/workflows/tests.yml/badge.svg)](https://github.com/BeeatriceAI/benchgate/actions/workflows/tests.yml)
[![licence](https://img.shields.io/github/license/BeeatriceAI/benchgate)](LICENSE)

benchgate is a command-line tool in one Python file. It uses only the Python standard library. It measures the time until the first token of the answer arrives, and how many tokens per second the server generates after that, on a chat server with an OpenAI-compatible endpoint. It sends one streaming request at a time.

It is for people who share one model server between testing and everyday work, for example a home lab or a small team. Before and after every request it reads the server's metrics page. If that page shows other requests, it sends nothing, waits, and writes down why.

**It has never been run against a real server.** Every test, example and trace in the repository uses a small fake server that is part of the repository, or metrics pages written by hand after reading the source code of vLLM and llama.cpp. No number in the repository says anything about a real model or a real machine.

It sends no benchmark request when:

- the metrics page shows requests running or waiting, at either of two looks one second apart;
- other clients' prompt tokens grew past a threshold since the run began;
- the metrics page cannot be read, is cut short, comes from a cache, or carries samples more than a minute old;
- the page lacks a number the gate needs, or shows requests under a metric name it does not know.

<!-- facts: written by tools/facts.py, do not edit by hand -->
**Facts**, written by `python tools/facts.py` and checked by the tests: 156 tests; CI fails under 94% line and branch coverage of `benchgate.py`; CI runs the tests on Linux (Python 3.9, 3.12, 3.14) and Windows (Python 3.12); last release 0.2.0 on 2026-12-22; `main` is 0.3.0.dev0, not released; 52 defects listed, 35 of them fixed after the day of the last release, and 24 guarantees, each held by a test; runs against a real server: 0
<!-- /facts -->

## Try it: one command, no GPU, nothing to install

```console
$ python examples/try_it.py
idle server: exit 0, ok, first token after ... s, ... tokens/s
busy server: exit 1, deferred, 3 request(s) running or waiting
a user arrives: ... deferral(s) and 0 benchmark request(s) while the user's request was open, next request ... s after it ended
all three ran against the fake server in examples/: synthetic, no result about any real server
```

The command needs Python 3.9 or newer and a clone of the repository. Nothing has to be installed. It starts a fake server from the examples folder three times: idle, busy with 3 requests, and idle with a second client that plays a user and sends one long request after the first result. In the third case the benchmark defers while the user's request is open and sends its next request after it has ended. The fake server returns synthetic tokens, so the timings mean nothing. The test suite runs this same command and compares the output. It took 14 seconds on our Windows machine.

## What it does not do, and what was never tested

This section comes before the description of how the tool works on purpose. The reader should read it before trusting any number that the tool produces.

- **No real server.** `run`, `counters` and the trace tool have only ever talked to `examples/fake_server.py` and to small servers inside the tests. Nobody has checked the measured times against a reference.
- All metric names come from source code and documentation and are tested against pages written by hand (`tests/pages/`), not yet against a live server of any engine. That holds for `run` and for `counters`.
- An answer counts as complete if the stream has a `[DONE]` line, a `finish_reason` or a usage event without choices; otherwise the row is an `error`. One that breaks off after `finish_reason` but before the usage event is still `ok`, without token count and speed. A server that sends none of the three always gives `error`. Tested with streams written after the vLLM and llama.cpp server source (read 2026-12-22), not with a live server.
- llama.cpp adds generated tokens to its counter only when a request ends (from reading its server source, not measured): with short intervals `gen_tok/s` can show 0.00 during a long answer and a jump after it.
- The gate believes the page. It cannot see a gauge that lags longer than the second look, a page that is old before our first request (that one request is sent), an engine behind a load balancer whose page is not the one read, other programs on the same GPU, or requests under a name that does not sound like it. Which other gauges count as requests is decided by their name alone.
- A short request by someone else that starts after the check before our request and is finished at the check after it (or within the `--settle` seconds, if it is the only one) is not noticed when it stays under the token threshold (default 1,500 prompt tokens). With `--no-prompt-tokens-metric` only running and waiting requests are checked, and a page that never changes is not noticed.
- llama.cpp does not count prompt tokens it had in its cache, while the count in its answer may include them. The tokens we subtract as ours can then be slightly too many.
- The prompt tokens of a request that fails, or whose answer has no token count, cannot be told apart from those of other clients. If they pass the token threshold, the rest of the run is deferred: raise `--max-foreign-prompt-tokens`, which makes the check less strict, or start again.
- Single stream only: it does not measure aggregate throughput under concurrency. It is not a load tester: it drives no concurrent or rate-shaped load, takes no dataset and reports no percentiles. We have not compared it with any other benchmark tool.
- Wall-clock, client-side numbers: gateway and network are inside TTFT.
- One sample per cell unless you pass `--repeat`. A single sample is not a distribution.
- Ctrl+C keeps the rows that are closed; the row in work is lost. A disk that fills up during the run still costs the results, because the file is written at the end.

## Why

Benchmark tools usually assume a server that nobody else is using. On a shared server a benchmark slows down other people's work. At the same time, other people's work changes the benchmark's numbers. benchgate checks the server's metrics page before each request and sends nothing while others are on it.

## How it works

- **Busy gate** (before every request): read the engine's Prometheus `/metrics` (vLLM or llama.cpp metric names) and defer the request if requests are running or waiting, if other clients' prompt tokens grew by more than a threshold since the start (our own tokens are subtracted), or if the page cannot be read, lacks a number the gate needs, or shows requests under a name the gate does not know (fail closed). `--pause` seconds pass before the next check. If the page looks idle, benchgate waits `--second-look` seconds (default 1) and reads it again: both looks must pass, and no prompt tokens may have been counted in between. Deferred requests are recorded with a reason and never counted as results.
- **Check after every request:** the row is marked `contaminated` and not counted if requests are still running or waiting, if other clients' prompt tokens grew past the threshold, if the token counter fell (engine restart) or disappeared, or if the metrics page is gone. If the counter does not move at all after our own request, the page is old or belongs to another server: the row is `contaminated` and the run ends with exit code 1. The same holds if our request failed, because then nobody can tell; one refused request on a live server therefore ends the run too. One running request gets `--settle` seconds (default 3) to disappear, because it can be our own.
- **Prefix-cache defeat:** every prompt starts with a random nonce, so prefill cost is real.
- **One request at a time**, streaming. TTFT = request start to first streamed content/reasoning delta (includes gateway, TLS, queue, prefill). Decode tokens/s = (completion_tokens - 1) / (end - first token), tokens as reported by the server.
- **No prompt or response text is stored.** Bearer token from a file or `BENCHGATE_KEY`, which the tool does not write or print. An error message is saved (200 characters, with our own words); the key is removed from it where it appears word for word, but an encoded, shortened or altered copy stays. Read the error rows before you share a file.
- `counters` subcommand: snapshot the engine's own cumulative counters, then report tokens/s, requests/hour and mean TTFT between snapshots, skipping counter resets after engine restarts.

## Install and use

The last release is 0.2.0 from 2026-12-22. Most of the defects listed in DEFECTS.md were fixed after that day, so release 0.2.0 still has them. One of them can write the access key into the output file. Install from the main branch until the next release.

```
pip install git+https://github.com/BeeatriceAI/benchgate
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
| 130 | Ctrl+C: the rows that were closed are saved, with `"interrupted": true` |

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

## Results

There is no result from a real server. So the repository publishes no table of measurements and no chart. When a real run exists it will be added as `results/RUN-<date>.json` with `results/RECEIPT.md`, which gives the command line, the benchgate commit, the engine version and the time.

If you run it against a real vLLM or llama.cpp server, please tell us what happened, also if it went wrong, not only if it worked. Use the issue form named ["Report from a real server"](https://github.com/BeeatriceAI/benchgate/issues/new?template=real-server.yml) and leave out keys, prompts and host names. We will link the reports from this section.

## Check it yourself

| Claim | Command |
|---|---|
| The tests pass | `python -m unittest discover -s tests` |
| Each listed defect is caught by its test | `python tools/revert_check.py` |
| Each guarantee is held by its test | `python -m unittest discover -s tests -p test_guarantees.py` |
| The facts line above is current | `python tools/facts.py --check` |
| The corrected statements were where CORRECTIONS.md says, and are gone | `python -m unittest discover -s tests -p test_docs.py` (needs the git history) |

The first command includes the others and prints nothing for several minutes: 4 minutes 38 seconds on our Windows machine on 2026-12-27. CI runs it on every pull request, and measures line and branch coverage of `benchgate.py`. The coverage number says which lines ran, not that each is checked. [GUARANTEES.md](GUARANTEES.md) names the test for each promise of the tool.

## Mistakes and corrections

DEFECTS.md lists every defect found so far, with the day it was fixed, the fix commit and the test that fails without the fix. A script undoes each fix in a temporary copy and checks that its test then fails. CORRECTIONS.md lists statements on these pages that were wrong, with what is true. So far all of them were found by the project's own reviews. None came from a user report.

[DEFECTS.md](DEFECTS.md) · [CORRECTIONS.md](CORRECTIONS.md) · [CHANGELOG.md](CHANGELOG.md)

## How this is made

- Written by AI coding agents, directed by the owner, who is one person.
- Checked by CI on every pull request, and by a second agent session where the pull request says so.
- No person outside the project has reviewed the code.

The full statement is in [HOW-THIS-IS-MADE.md](HOW-THIS-IS-MADE.md).

## Related projects

[postgate](https://github.com/BeeatriceAI/postgate) · [benchgate](https://github.com/BeeatriceAI/benchgate) · [genesis-recipes](https://github.com/BeeatriceAI/genesis-recipes)<br>
[ledgerchain](https://github.com/BeeatriceAI/ledgerchain) · [agentic-lab-playbook](https://github.com/danielargudin/agentic-lab-playbook) · [Qwen4-35B-A3B GGUF](https://rafikiaos.com/models/qwen4-35b-a3b-gguf/)

## Licence

Apache-2.0. If this saved you time, please consider giving the repository a star.
