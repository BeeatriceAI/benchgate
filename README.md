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

- **Busy gate** (before every request): read the engine's Prometheus `/metrics` (vLLM or llama.cpp metric names) and defer the request if requests are running or waiting, if other clients' prompt tokens grew by more than a threshold since the start (our own tokens are subtracted), or if the page cannot be read, lacks a number the gate needs, or shows requests under a name the gate does not know (fail closed). `--pause` seconds pass before the next check. If the page looks idle, benchgate waits `--second-look` seconds (default 1) and reads it again: both looks must pass, and no prompt tokens may have been counted in between. Deferred requests are recorded with a reason and never counted as results.
- **Check after every request:** the row is marked `contaminated` and not counted if requests are still running or waiting, if other clients' prompt tokens grew past the threshold, if the token counter fell (engine restart) or disappeared, or if the metrics page is gone. If the counter does not move at all after our own request, the page is old or belongs to another server: the row is `contaminated` and the run ends with exit code 1. The same holds if our request failed, because then nobody can tell; one refused request on a live server therefore ends the run too. One running request gets `--settle` seconds (default 3) to disappear, because it can be our own.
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

### Metric names

Two engines are built in. For any other, or after a rename, nothing is sent until you name the metrics yourself. The names were read in the source of these releases on 2026-12-27, not on a running server:

| Engine | Start it with | Running / waiting / prompt tokens | Read in |
|---|---|---|---|
| vLLM (built in) | metrics are on by default | `vllm:num_requests_running` / `vllm:num_requests_waiting` / `vllm:prompt_tokens_total` | [v0.36.0](https://github.com/vllm-project/vllm/blob/v0.36.0/vllm/v1/metrics/loggers.py) |
| llama.cpp `llama-server` (built in) | `--metrics`, else the page answers 501 | `llamacpp:requests_processing` / `llamacpp:requests_deferred` / `llamacpp:prompt_tokens_total` | [v1.2.0](https://github.com/ggml-org/llama.cpp/blob/v1.2.0/tools/server/server-task.cpp) |
| SGLang (name them) | `--enable-metrics` | `sglang:num_running_reqs` / `sglang:num_queue_reqs` / `sglang:prompt_tokens_total` | [v1.0.1](https://github.com/sgl-project/sglang/blob/v1.0.1/python/sglang/srt/observability/metrics_collector.py) |
| TGI (name them; its repository is archived) | nothing in its documentation | `tgi_batch_current_size` / `tgi_queue_size` / `tgi_request_input_length_sum` | [v3.3.7](https://github.com/huggingface/text-generation-inference/blob/v3.3.7/docs/source/reference/metrics.md) |

```
python benchgate.py run ... --running-metric sglang:num_running_reqs --waiting-metric sglang:num_queue_reqs \
    --prompt-tokens-metric sglang:prompt_tokens_total
```

**Gauges lag, for vLLM too.** vLLM sets its gauges from the output of an engine step ([`scheduler.py`, v0.36.0](https://github.com/vllm-project/vllm/blob/v0.36.0/vllm/v1/core/sched/scheduler.py)), so a request in its first prefill can read 0 running and 0 waiting. SGLang sets the running number from the batch before a new request joins it, then every 40 decode steps by default. TGI sets the batch size only after the first prefill. The second look narrows this gap and does not close it: a user whose first step takes longer than `--second-look` is still not seen, and one benchmark request goes out beside theirs. The check after it then marks the row, if their work shows by then. Raise `--second-look` where long prompts are usual. SGLang and TGI are not built in, so you have to name them and accept this. Both also seem to publish some of these numbers only after a first request; until then the page is refused.

- `--running-metric` and `--waiting-metric` take a gauge (a number that goes up and down, such as requests running or busy slots) and can be repeated. A counter of finished requests is 0 while the first request runs, so names ending in `_total`, `_count`, `_sum` and the like are refused. The type that the page declares is not read. An average such as `llamacpp:n_busy_slots_per_decode` is no use either.
- With `--running-metric` you must also give `--prompt-tokens-metric`, or `--no-prompt-tokens-metric` to go without that check. What you named is saved in the output.
- All label sets of a name are added up, so several engine processes on one page count together. If one of them cannot be read, or is negative, the page is refused.
- Another gauge on the page that by its name counts requests (say, `vllm:num_requests_swapped` up to vLLM 0.9.0) and is not 0 also defers. If it is harmless, pass over it with `--ignore-metric NAME`.
- The page must come with code 200, whole (it says its length and ends with a line end), within 5 seconds, not larger than 16 MiB and not from a cache that says so (`Age`). A sample with a timestamp of its own that is more than a minute off is not used.
- With `--api-key`, llama.cpp wants the key for `/metrics` too (401). `--key-for-metrics` sends it there. The other three leave the page open, by their source.
- llama.cpp in router mode needs `/metrics?model=NAME` and then shows that model only.

`counters` reads the token counters of both engines (`vllm:generation_tokens_total` / `llamacpp:tokens_predicted_total` and the prompt counters above) and, on vLLM only, request and first-token numbers. What a server did not publish is reported as `not measured`, so on llama.cpp `req/h` and `mean_ttft_s` always are. If the page is unreadable or has none of these counters, nothing is recorded and the exit code is 1.

**llama.cpp shows its token counter with six digits.** From 1 million on it moves in steps of 10, from 100 million in steps of 1,000, from 1,000 million in steps of 10,000. If it has not moved, but we have sent no more than one step of tokens since it last did, the row is `unverified`: not counted, and the run goes on. So on a server that has run for long, use longer prompts or expect such rows. From 1,000 million on, a step is larger than the threshold for other clients' tokens, and an idle server can be deferred. Growth smaller than a step is not seen.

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

Each reason is the tool's own text (version 0.3.0.dev0, 2026-12-27). Every row is a test in `tests/`.

| What `/metrics` serves | Result | Request sent? |
|---|---|---|
| vLLM or llama.cpp names, 0 running, 0 waiting, a prompt token counter | ok | yes |
| vLLM names, 3 running | deferred: `3 request(s) running or waiting` | no |
| A second look finds requests, or prompt tokens counted since the first | deferred, with that reason | no |
| Code 206, no length, cut short, too large, too slow, from a cache | deferred: `metrics unreadable (fail closed): ` and what is wrong | no |
| Never changes, and fewer of our tokens were sent than one step of the counter | unverified: `not verifiable: the prompt token counter did not move, ...` | yes, not counted |
| Never changes, although our own request was answered, or our request failed | contaminated (or error): `the prompt token counter did not grow after our own request: the page is old, or not the one of this server`; the run ends | one, not counted |
| Nothing listening, or an empty page | deferred: `metrics unreadable (fail closed)` | no |
| An error code, such as 401 (key wanted), 404 or 501 (llama.cpp without `--metrics`) | the same with the code: `metrics unreadable (fail closed): HTTP 404` | no |
| Another engine's names only, or a login page with code 200 | deferred: `no running and waiting metrics of a known engine (vllm, llama.cpp) on the page; name yours with --running-metric (fail closed)` | no |
| Names of both known engines | deferred: `metrics of more than one engine (vllm, llama.cpp) on the page; name yours with --running-metric (fail closed)` | no |
| A metric that you named is missing | deferred: `no NAME on the page (fail closed)` | no |
| No prompt token counter | deferred: `no prompt token counter (vllm:prompt_tokens_total) on the page (fail closed)` | no |
| 0 running, 0 waiting, 2 in another state | deferred: `vllm:num_requests_swapped is 2 (fail closed); --ignore-metric passes over it` | no |
| vLLM names, but running or waiting is missing | same reason as above | no |
| Running or waiting is `NaN`, negative or unreadable, or has an old timestamp, for one label set or all | deferred: `running/waiting metrics are not finite numbers (fail closed)` | no |
| Idle before, other clients' tokens grew during the request | contaminated: `other clients sent N prompt tokens since start` | yes, not counted |
| The same, but one of our own requests gave no token count (it failed, or the server sent none) | contaminated, or deferred before the next request: `N prompt tokens since start are not known to be ours: from other clients, or from our own 1 request(s) without a token count` | yes, not counted; the next one: no |
| Idle before, requests running or waiting after | contaminated: `8 request(s) running and 4 waiting after the request` | yes, not counted |
| Token counter lower than before (engine restart) | contaminated: `prompt token counter fell during the request (engine restarted?)`; the next request starts from the new value | yes, not counted |
| Idle before, page gone after | contaminated: `metrics unreadable after the request` | yes, not counted |
| No `--metrics-url` | runs; the output JSON says `"gated": false` | yes, gate off by design |

Tests: `python -m unittest discover -s tests` (144 tests; several minutes without output). CI runs the tests on Linux (Python 3.9, 3.12, 3.14) and Windows (3.12). [DEFECTS.md](DEFECTS.md) lists past defects; `python tools/revert_check.py` undoes each fix in a temporary copy and checks that its test then fails. [GUARANTEES.md](GUARANTEES.md) names the test for each promise of the tool; a test takes each promise out of a copy of the code and requires the named test to fail.

Coverage: CI measures line and branch coverage of `benchgate.py` and fails under 94% (measured 96% on 2026-12-26, Windows, Python 3.14). The number says which lines ran, not that each is checked.

## A trace of deferral and resume

`tools/live_trace.py` (in the repository, not in the installed package) records what the gate does while somebody else uses the server. It runs the real `benchgate run`; after the first result a second client, playing the user, sends one long request over its own connection. The trace has every read of the metrics page, every decision and the times of every request, one JSON line each.

```
python tools/live_trace.py capture --trace trace.jsonl --out run.json --server "engine, version, flags" \
    --base http://127.0.0.1:8000/v1 --model my-model --metrics-url http://127.0.0.1:8000/metrics
python tools/live_trace.py check trace.jsonl --run run.json
```

`check` needs no server. It compares the hashes, gives the recorded numbers to the gate again and requires the same decisions, and compares each row with what was decided. Deferral and resume are shown only if there was a result before the second client's request, at least one deferral and no benchmark request while it was open, and a result after it. It also prints what the operator changed about the gate. Exit codes: 0 shown, 3 shown but synthetic, 1 not shown or a problem. If the server is in use from the start, neither client sends anything.

**No trace of a real server has been recorded yet.** The tests run the tool against `examples/fake_server.py`; a trace of that server is reported as `SYNTHETIC` and never gives exit code 0. That goes by a mark on the page of the fake server, which somebody can take out. What a trace cannot show: that the server was real, or that the recorder was honest. The hashes tell only whether a file is still the one whose last hash was published. Both clients run in one process on one clock. The trace has no prompt, answer, address or key, but it has the `--server` text and the model name; the run file has `--model` as you typed it.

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
- All metric names come from source code and documentation and are tested against pages written by hand (`tests/pages/`), not yet against a live server of any engine. That holds for `run` and for `counters`.
- The gate believes the page. It cannot see a gauge that lags longer than the second look, a page that is old before our first request (that one request is sent), an engine behind a load balancer whose page is not the one read, other programs on the same GPU, or requests under a name that does not sound like it. Which other gauges count as requests is decided by their name alone.
- llama.cpp does not count prompt tokens it had in its cache, while the count in its answer may include them. The tokens we subtract as ours can then be slightly too many.
- A short request by someone else that starts after the check before our request and is finished at the check after it (or within the `--settle` seconds, if it is the only one) is not noticed when it stays under the token threshold (default 1,500 prompt tokens). With `--no-prompt-tokens-metric` only running and waiting requests are checked, and a page that never changes is not noticed.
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
