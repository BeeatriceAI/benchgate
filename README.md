# benchgate

[![tests](https://github.com/BeeatriceAI/benchgate/actions/workflows/tests.yml/badge.svg)](https://github.com/BeeatriceAI/benchgate/actions/workflows/tests.yml)
[![licence](https://img.shields.io/github/license/BeeatriceAI/benchgate)](LICENSE)

benchgate measures how long a chat server takes to start replying and how quickly it generates text. It tests one request at a time against an OpenAI-compatible chat endpoint.

It is designed for home labs and small teams that share a server between testing and everyday work. It understands the metrics from vLLM and llama.cpp and defers the benchmark when the server is already handling requests.

## In 30 seconds, no GPU needed
When people use the same machine you want to test, a benchmark can slow their work and give you misleading results. benchgate reads the server's own metrics before and after each request. If the server is busy or its metrics are unreadable or unfamiliar, it sends no benchmark request. The example below runs without a GPU.

```console
$ python examples/try_it.py
idle server: exit 0, ok, first token after ... s, ... tokens/s
busy server: exit 1, deferred, 3 request(s) running or waiting
```

This runs benchgate against a fake server (synthetic tokens, so the timings mean nothing): once idle, once with 3 requests running. The test suite runs the same command.

## Problem

Benchmark tools assume a dedicated server. On a shared one, a benchmark steals GPU time from real work, and real work pollutes the benchmark. We needed a measurement we could trust to say "this number was taken while the engine was idle" and that would back off by itself otherwise.

## Design

- **Busy gate** (before every request): read the engine's Prometheus `/metrics` (vLLM or llama.cpp metric names) and defer the request if requests are running or waiting, if other clients' prompt tokens grew by more than a threshold since the start (our own tokens are subtracted), or if the metrics page cannot be read or lacks the running and waiting numbers (fail closed). Deferred requests are recorded with a reason and never counted as results.
- **Check after every request:** the row is marked `contaminated` and not counted if requests are still running or waiting, if other clients' prompt tokens grew past the threshold, if the token counter fell (engine restart) or disappeared, or if the metrics page is gone. One running request gets `--settle` seconds (default 3) to disappear, because it can be our own.
- **Prefix-cache defeat:** every prompt starts with a random nonce, so prefill cost is real.
- **One request at a time**, streaming. TTFT = request start to first streamed content/reasoning delta (includes gateway, TLS, queue, prefill). Decode tokens/s = (completion_tokens - 1) / (end - first token), tokens as reported by the server.
- **No prompt or response text is stored.** Bearer token from a file or `BENCHGATE_KEY`, which the tool does not write or print. An error message is saved (200 characters, with our own words); the key is removed from it where it appears word for word, but an encoded, shortened or altered copy stays. Read the error rows before you share a file.
- `counters` subcommand: snapshot the engine's own cumulative counters, then report tokens/s, requests/hour and mean TTFT between snapshots, skipping counter resets after engine restarts.

## Install and use

```
pip install git+https://github.com/BeeatriceAI/benchgate
```

Or copy `benchgate.py`: one file, Python 3.9 or newer, no dependencies.

```
python benchgate.py run --base http://127.0.0.1:8000/v1 --model my-model \
    --metrics-url http://127.0.0.1:8000/metrics --words 150 1500 6000 --out run.json
python benchgate.py summarize run.json > run.csv
python benchgate.py counters --metrics-url http://127.0.0.1:8000/metrics --out counters.jsonl   # cron this
python benchgate.py counters --report counters.jsonl
```

| Engine | Start it with | Running / waiting / prompt tokens |
|---|---|---|
| vLLM | metrics are on by default | `vllm:num_requests_running` / `vllm:num_requests_waiting` / `vllm:prompt_tokens_total` |
| llama.cpp `llama-server` | `--metrics` | `llamacpp:requests_processing` / `llamacpp:requests_deferred` / `llamacpp:prompt_tokens_total` |

Another engine: add its three names to `ENGINES` in `benchgate.py`.

`counters` reads the token counters of both engines (`vllm:generation_tokens_total` / `llamacpp:tokens_predicted_total` and the prompt counters above) and, on vLLM only, request and first-token numbers. What a server did not publish is reported as `not measured`, so on llama.cpp `req/h` and `mean_ttft_s` always are. If the page is unreadable or has none of these counters, nothing is recorded and the exit code is 1.

## Smoke test with no GPU (two terminals)

The fake server returns synthetic tokens; its numbers mean nothing. The summary line below is from version 0.3.0.dev0; the CSV row is what `summarize` prints for the fixture run saved on 2026-12-18 by version 0.1.0 with Python 3.14.4 on Windows (the same commands work on POSIX with `python3`), from the repository root.

**Idle case.** Terminal 1:

```
python -I -B examples/fake_server.py 8765
```

Terminal 2:

```
python -I -B benchgate.py run --base http://127.0.0.1:8765/v1 --model fake-model --metrics-url http://127.0.0.1:8765/metrics --words 150 --pause 0 --out idle.json
```

Expected (exit code 0):

```
1 ok, 0 deferred, 0 contaminated, 0 error -> idle.json
```

`python -I -B benchgate.py summarize idle.json` then prints one CSV row. Timings vary from run to run and are synthetic; this is one saved run:

```
model,target_words,prompt_tokens,completion_tokens,ttft_s,decode_tokens_per_s,e2e_s,utc,gated,benchgate_version
fake-model,150,100,20,0.051,177.05,0.158,2026-12-18T16:33:05.433949+00:00,true,0.1.0
```

**Deferred case.** Stop the first server (Ctrl+C), then Terminal 1:

```
python -I -B examples/fake_server.py 8766 busy
```

Terminal 2:

```
python -I -B benchgate.py run --base http://127.0.0.1:8766/v1 --model fake-model --metrics-url http://127.0.0.1:8766/metrics --words 150 --pause 0 --out busy.json
```

Expected (exit code 1; the first line goes to stderr, the second to stdout):

```
deferred (150 words): 3 request(s) running or waiting
0 ok, 1 deferred, 0 contaminated, 0 error -> busy.json
```

`busy.json` then holds one run with `"status": "deferred"` and `"reason": "3 request(s) running or waiting"`, and no timings.

## Fail-closed matrix: what the gate does when the metrics page is wrong

Each reason is the tool's own text (version 0.3.0.dev0, 2026-12-22). Every row is a test in `tests/`.

| What `/metrics` serves | Result | Request sent? |
|---|---|---|
| vLLM or llama.cpp names, 0 running, 0 waiting | ok | yes |
| vLLM names, 3 running | deferred: `3 request(s) running or waiting` | no |
| Nothing listening, an error page, or an empty page | deferred: `metrics unreadable (fail closed)` | no |
| Another engine's names only | deferred: `no running and waiting metrics of a known engine (vllm, llama.cpp) on the page (fail closed)` | no |
| vLLM names, but running or waiting is missing | same reason as above | no |
| Running or waiting is `NaN` | deferred: `running/waiting metrics are not finite numbers (fail closed)` | no |
| Idle before, other clients' tokens grew during the request | contaminated: `other clients sent N prompt tokens since start` | yes, not counted |
| The same, but one of our own requests gave no token count (it failed, or the server sent none) | contaminated, or deferred before the next request: `N prompt tokens since start are not known to be ours: from other clients, or from our own 1 request(s) without a token count` | yes, not counted; the next one: no |
| Idle before, requests running or waiting after | contaminated: `8 request(s) running and 4 waiting after the request` | yes, not counted |
| Token counter lower than before (engine restart) | contaminated: `prompt token counter fell during the request (engine restarted?)`; the next request starts from the new value | yes, not counted |
| Idle before, page gone after | contaminated: `metrics unreadable after the request` | yes, not counted |
| No `--metrics-url` | runs; the output JSON says `"gated": false` | yes, gate off by design |

Tests: `python -m unittest discover -s tests` (81 tests, about two minutes without output). CI runs the tests on Linux (Python 3.9, 3.12, 3.14) and Windows (3.12). [DEFECTS.md](DEFECTS.md) lists past defects; `python tools/revert_check.py` undoes each fix in a temporary copy and checks that its test then fails. [GUARANTEES.md](GUARANTEES.md) names the test for each promise of the tool; a test takes each promise out of a copy of the code and requires the named test to fail.

Coverage: CI measures line and branch coverage of `benchgate.py` and fails under 94% (measured 96% on 2026-12-26, Windows, Python 3.14). The number says which lines ran, not that each is checked.

## Results

**No real-server result yet.** A benchmark of the published Qwen4 quant needs a llama.cpp or vLLM server that is idle and exposes metrics, and none was available for an unattended run on 2026-12-18. So this repository publishes no measured table and no chart: a chart of synthetic numbers would be misleading.

What is here instead is a labelled **fixture** run, kept as a sample of the output format only:

- `results/FIXTURE-idle-run.json` and `results/FIXTURE-idle-run.csv`: one request against `examples/fake_server.py` on 2026-12-18 (1 ok, 0 deferred, 0 error; 100 prompt tokens, 20 completion tokens, TTFT 0.051 s, 177.05 decode tokens/s, 0.158 s end to end). The server returns synthetic tokens, so these figures say nothing about any model or GPU.
- Reproduce the fixture: the idle-case commands in the smoke test above.
- Consistency check: `python -I -B tools/check_readme_numbers.py` asserts that the fixture numbers quoted here match the saved files.

Limits: one request, a fake server, no variance. Real results will be added as `results/RUN-<date>.json` plus `results/RECEIPT.md` (command line, benchgate commit, engine version, hardware class, timestamp).

## Earlier raw data

`data/` holds raw files from an earlier one-off script that used the same method (single stream, gated, 256 max tokens, temperature 0, taken 2026-12-03 on one home server). They are provided as raw evidence only: one sample per cell, no repeats, no variance, and they are not benchgate output. Do not quote them as benchgate results. `data/benchmarks-measured.csv` lists them with caveats, including an unexplained slow first request.

## Limits

- llama.cpp adds generated tokens to its counter only when a request ends (from reading its server source, not measured): with short intervals `gen_tok/s` can show 0.00 during a long answer and a jump after it.
- The llama.cpp names come from its server documentation (read 2026-12-22) and are tested against synthetic pages, not yet against a live llama.cpp server. That holds for `run` and for `counters`: there is no real-server result for either.
- A short request by someone else that starts after the check before our request and is finished at the check after it (or within the `--settle` seconds, if it is the only one) is not noticed when it stays under the token threshold (default 1,500 prompt tokens). If the engine publishes no prompt token counter, only running and waiting requests are checked.
- An answer counts as complete if the stream has a `[DONE]` line, a `finish_reason` or a usage event without choices; otherwise the row is an `error`. One that breaks off after `finish_reason` but before the usage event is still `ok`, without token count and speed. A server that sends none of the three always gives `error`. Tested with streams written after the vLLM and llama.cpp server source (read 2026-12-22), not with a live server.
- The prompt tokens of a request that fails, or whose answer has no token count, cannot be told apart from those of other clients. If they pass the token threshold, the rest of the run is deferred: raise `--max-foreign-prompt-tokens`, which makes the check less strict, or start again.
- Single stream only: it does not measure aggregate throughput under concurrency.
- Wall-clock, client-side numbers: gateway and network are inside TTFT.

## Honest comparison

Existing tools do things we do not: vLLM's `benchmark_serving`, GuideLLM (Red Hat; SLO-driven load sweeps), NVIDIA GenAI-Perf and LLMPerf all drive concurrent or rate-shaped load, support datasets and report percentile distributions. NVIDIA notes client tools differ in how they define metrics. benchgate does **not** replace them for capacity planning. Its only distinction is the shared-server etiquette: gate before every request, fail closed, record deferrals, keep raw files. We have not benchmarked benchgate against those tools.

## License

Apache-2.0. The data files are our own measurements. If you republish numbers from models whose licences require attribution, check each model's licence. See `HOW-THIS-IS-MADE.md`.

If this saved you time, please consider giving the repository a star.

### Related projects
[postgate](https://github.com/BeeatriceAI/postgate) · [benchgate](https://github.com/BeeatriceAI/benchgate) · [genesis-recipes](https://github.com/BeeatriceAI/genesis-recipes)<br>
[ledgerchain](https://github.com/BeeatriceAI/ledgerchain) · [agentic-lab-playbook](https://github.com/danielargudin/agentic-lab-playbook) · [Qwen4-35B-A3B GGUF](https://rafikiaos.com/models/qwen4-35b-a3b-gguf/)

## Commit-email guard

`tools/commit_email_check.py` (standard library only) fails CI if a commit author, committer or tagger email is not a GitHub noreply address; the few exceptions are listed in `.commit-email-allow`. Local guard, which refuses the push before anything is sent: `cp tools/hooks/pre-push .git/hooks/pre-push`. It needs Python; without it the push is refused too. It looks at e-mail addresses only, not at the content of files. A merge of a signed tag copies the tag, tagger address included, into the merge commit (`mergetag`); neither the hook nor the check in CI reads that copy. The hook does not look at what a push replaces: with `--force`, a push over commits that somebody else pushed first goes through. `tests/test_commit_email_check.py` makes real pushes through the hook to a temporary folder (run on Linux and Windows, not on macOS).
