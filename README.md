# benchgate

> **Work in progress.** Version 0.1.0. The gate and tests work as described below, but this repository has no real-server results of its own yet (see Results), and the gate has a known blind spot for other engines' metric names (see the matrix below). Treat it as a careful draft.

A single-stream latency and decode-speed benchmark for any OpenAI-compatible chat endpoint that **refuses to run while real users are on the server**. Built for home labs and small teams where the benchmark box is also the production box.

## Problem

Benchmark tools assume a dedicated server. On a shared one, a benchmark steals GPU time from real work, and real work pollutes the benchmark. We needed a measurement we could trust to say "this number was taken while the engine was idle" and that would back off by itself otherwise.

## Design

- **Busy gate** (before every request): read the engine's Prometheus `/metrics` (vLLM metric names) and defer the request if requests are running or waiting, if other clients' prompt tokens grew by more than a threshold since the start (our own tokens are subtracted), or if the metrics page cannot be read (fail closed). Deferred requests are recorded with a reason and never counted as results.
- **Prefix-cache defeat:** every prompt starts with a random nonce, so prefill cost is real.
- **One request at a time**, streaming. TTFT = request start to first streamed content/reasoning delta (includes gateway, TLS, queue, prefill). Decode tokens/s = (completion_tokens - 1) / (end - first token), tokens as reported by the server.
- **No prompt or response text is stored.** Bearer token from a file or `BENCHGATE_KEY`, never printed.
- `counters` subcommand: snapshot the engine's own cumulative counters, then report tokens/s, requests/hour and mean TTFT between snapshots, skipping counter resets after engine restarts.

## Install and use

Python 3.9+, no dependencies.

```
python benchgate.py run --base http://127.0.0.1:8000/v1 --model my-model \
    --metrics-url http://127.0.0.1:8000/metrics --words 150 1500 6000 --out run.json
python benchgate.py summarize run.json > run.csv
python benchgate.py counters --metrics-url http://127.0.0.1:8000/metrics --out counters.jsonl   # cron this
python benchgate.py counters --report counters.jsonl
```

## Smoke test with no GPU (two terminals)

The fake server returns synthetic tokens; its numbers mean nothing. The idle-case output below was produced on 2026-12-18 with Python 3.14.4 on Windows (the same commands work on POSIX with `python3`), from the repository root.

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
1 ok, 0 deferred, 0 error -> idle.json
```

`python -I -B benchgate.py summarize idle.json` then prints one CSV row. Timings vary from run to run and are synthetic; this is what one run printed:

```
model,target_words,prompt_tokens,completion_tokens,ttft_s,decode_tokens_per_s,e2e_s,utc
fake-model,150,100,20,0.051,177.05,0.158,2026-12-18T16:33:05.433949+00:00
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
0 ok, 1 deferred, 0 error -> busy.json
```

`busy.json` then holds one run with `"status": "deferred"` and `"reason": "3 request(s) running or waiting"`, and no timings.

## Fail-closed matrix: what the gate does when the metrics page is wrong

The gate reads fixed vLLM metric names (`vllm:num_requests_running`, `vllm:num_requests_waiting`, `vllm:prompt_tokens_total`). Each row below was run on 2026-12-16 with the same command as above (`--words 150`), changing only what `/metrics` served. Only the first two rows come from `fake_server.py`; the rest used a throwaway local server that serves a fixed page.

| What `/metrics` serves | Result | Fails closed? |
|---|---|---|
| vLLM names, 0 running, 0 waiting | `1 ok, 0 deferred, 0 error` | n/a (idle, correct) |
| vLLM names, 3 running | deferred: `3 request(s) running or waiting` | yes |
| Nothing listening at the metrics URL | deferred: `metrics unreadable (fail closed)` | yes |
| Page reachable but not Prometheus text (an HTML error page) | deferred: `metrics unreadable (fail closed)` | yes |
| Page reachable but empty | deferred: `metrics unreadable (fail closed)` | yes |
| Another engine's names only (for example `sglang:num_running_reqs 5`) | `1 ok, 0 deferred, 0 error` | **no** |
| vLLM names, but the running metric renamed (waiting and token counters still present) | `1 ok, 0 deferred, 0 error` | **no** |
| No `--metrics-url` at all | runs; the output JSON says `"gated": false` | **no** (gate is off by design) |

The two bold rows are the blind spot: the gate treats a metric it cannot find as zero, so a readable page with the wrong names looks idle even when real users are on the server. "Metrics unreadable" only covers a missing, unreachable or non-Prometheus page. `"gated": true` in the output JSON means a metrics URL was given, not that the names matched.

Until the gate is changed to refuse when the running and waiting metrics are absent, do this before trusting a run on a real server:

```
curl -s http://HOST:PORT/metrics | grep -E "^vllm:num_requests_(running|waiting)"
```

Both lines must print. If they do not, adapt the constants at the top of `benchgate.py` first, or do not use the gate's result as proof of an idle server.

Tests: `python -I -B -m unittest discover -s tests` (6 tests: metrics parsing, gate logic, nonce uniqueness, idle run, busy server defers everything, unreadable metrics fail closed).

## Results

**No real-server result yet.** A benchmark of the published Qwen4 quant needs a llama.cpp or vLLM server that is idle and exposes metrics, and none was available for an unattended run on 2026-12-18. So this repository publishes no measured table and no chart: a chart of synthetic numbers would be misleading.

What is here instead is a labelled **fixture** run, kept as a sample of the output format only:

- `results/FIXTURE-idle-run.json` and `results/FIXTURE-idle-run.csv`: one request against `examples/fake_server.py` on 2026-12-18 (1 ok, 0 deferred, 0 error; 100 prompt tokens, 20 completion tokens, TTFT 0.051 s, 177.05 decode tokens/s, 0.158 s end to end). The server returns synthetic tokens, so these figures say nothing about any model or GPU.
- Reproduce the fixture: the idle-case commands in the smoke test below.
- Consistency check: `python -I -B tools/check_readme_numbers.py` asserts that the fixture numbers quoted here match the saved files.

Limits: one request, a fake server, no variance. Real results will be added as `results/RUN-<date>.json` plus `results/RECEIPT.md` (command line, benchgate commit, engine version, hardware class, timestamp).

## Earlier raw data

`data/` holds raw files from an earlier one-off script that used the same method (single stream, gated, 256 max tokens, temperature 0, taken 2026-12-03 on one home server). They are provided as raw evidence only: one sample per cell, no repeats, no variance, and they are not benchgate output. Do not quote them as benchgate results. `data/benchmarks-measured.csv` lists them with caveats, including an unexplained slow first request.

## Limits

- Gate knows vLLM's metric names; other engines need the names changed (constants at top of the file). A readable page with different names is not detected and looks idle: see the fail-closed matrix.
- Single stream only: it does not measure aggregate throughput under concurrency.
- Wall-clock, client-side numbers: gateway and network are inside TTFT.

## Honest comparison

Existing tools do things we do not: vLLM's `benchmark_serving`, GuideLLM (Red Hat; SLO-driven load sweeps), NVIDIA GenAI-Perf and LLMPerf all drive concurrent or rate-shaped load, support datasets and report percentile distributions. NVIDIA notes client tools differ in how they define metrics. benchgate does **not** replace them for capacity planning. Its only distinction is the shared-server etiquette: gate before every request, fail closed, record deferrals, keep raw files. We have not benchmarked benchgate against those tools.

## License

Apache-2.0. The data files are our own measurements. If you republish numbers from models whose licences require attribution, check each model's licence. See `HOW-THIS-IS-MADE.md`.

## Commit-email guard

`tools/commit_email_check.py` (standard library only) fails CI if a commit author, committer or tagger email is not a GitHub noreply address; the few exceptions are listed in `.commit-email-allow`. Local guard: `cp tools/hooks/pre-push .git/hooks/pre-push`.
