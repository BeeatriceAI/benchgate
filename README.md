# benchgate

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

Try it with no GPU: `python examples/fake_server.py 8765` in one terminal (add `busy` to see the gate defer), then run the command above against `http://127.0.0.1:8765`. The fake server returns synthetic tokens; its numbers mean nothing.

Tests: `python -I -B -m unittest discover -s tests` (6 tests: metrics parsing, gate logic, nonce uniqueness, idle run, busy server defers everything, unreadable metrics fail closed).

## Measured results

To be filled by running benchgate. This repository does not publish a results table: no number here has been produced by `benchgate.py` against a real server yet.

`data/` holds raw files from an earlier one-off script that used the same method (single stream, gated, 256 max tokens, temperature 0, taken 2026-12-03 on one home server). They are provided as raw evidence only: one sample per cell, no repeats, no variance, and they are not benchgate output. Do not quote them as benchgate results. `data/benchmarks-measured.csv` lists them with caveats, including an unexplained slow first request.

## Limits

- Gate knows vLLM's metric names; other engines need the names changed (constants at top of the file).
- Single stream only: it does not measure aggregate throughput under concurrency.
- Wall-clock, client-side numbers: gateway and network are inside TTFT.

## Honest comparison

Existing tools do things we do not: vLLM's `benchmark_serving`, GuideLLM (Red Hat; SLO-driven load sweeps), NVIDIA GenAI-Perf and LLMPerf all drive concurrent or rate-shaped load, support datasets and report percentile distributions. NVIDIA notes client tools differ in how they define metrics. benchgate does **not** replace them for capacity planning. Its only distinction is the shared-server etiquette: gate before every request, fail closed, record deferrals, keep raw files. We have not benchmarked benchgate against those tools.

## License

Apache-2.0. The data files are our own measurements. If you republish numbers from models whose licences require attribution, check each model's licence. See `HOW-THIS-IS-MADE.md`.
