# Metric names, and what a metrics page must be like

**Not checked on a running server.** The names below were read in the source code of the releases named in the table. The pages in `tests/pages/` are written by hand after that source.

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
