"""benchgate: single-stream latency/decode speed benchmark for an OpenAI-compatible endpoint;
sends nothing if the server's metrics page shows other requests or cannot be read.

Standard library only. Subcommands:
  run      send one request at a time (streaming), after a busy-gate check
  counters append / report snapshots of the engine's own Prometheus counters
  summarize  turn a run JSON into CSV rows

The gate (see `busy_reason`) reads the engine's /metrics page before every
request and defers the request when requests are running or waiting, when
other clients' prompt tokens grew during the run, or when the metrics page
cannot be read, lacks a number the gate needs, or shows requests under a name
the gate does not know (fail closed; the operator can name the metrics). It
looks a second time after a moment, because a gauge can lag behind the work.
It reads the page again after each request: if requests are still running or
waiting, if other clients' tokens grew, or if the token counter fell (engine
restart), the row is "contaminated". If the counter did not grow at all after our
own request, the page is not a live one, and the run ends. Deferred and contaminated rows are
recorded, never silently dropped, and are not counted as results.

Method notes: each prompt starts with a random nonce, so that a prefix cache
should not hide prefill cost (not checked on a real server); TTFT is request start to first streamed content or reasoning
delta (so it includes gateway, queue and prefill); decode tokens/s is
(completion_tokens - 1) / (end - first token). One sample per cell unless you
pass --repeat. A single sample is not a distribution.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import http.client
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

__version__ = "0.3.0.dev0"
WORDS = ("alfa bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike "
         "november oscar papa quebec romeo sierra tango uniform victor whiskey xray "
         "yankee zulu").split()
RUNNING = "vllm:num_requests_running"
WAITING = "vllm:num_requests_waiting"
PROMPT_TOK = "vllm:prompt_tokens_total"
# engine: (running, waiting, prompt token counter)
ENGINES = {"vllm": (RUNNING, WAITING, PROMPT_TOK),
           "llama.cpp": ("llamacpp:requests_processing", "llamacpp:requests_deferred", "llamacpp:prompt_tokens_total")}
# What the operator named instead: running and waiting are tuples of names, prompt_tokens is a name, None for the
# built-in one or "" for no check, ignored are gauges to pass over.
Named = collections.namedtuple("Named", "running waiting prompt_tokens ignored", defaults=((), (), None, ()))
BUILT_IN = Named()
# A name like num_requests_swapped speaks of requests that are there now. Sums over time, averages, settings and labels do not.
_IN_FLIGHT = re.compile(r"(?=.*(?:req|sequence|slot))(?=.*(?:running|waiting|queue|swapped|paused|pending|processing|deferred|active|ongoing"
                        r"|executing|scheduled|preempted|busy|in_?flight|in_?progress))|.*queue_(?:size|len|length|depth)$|tgi_batch_current_size$", re.I)
_NOT_NOW = re.compile(r"(?:^|[:_])max_|_(?:total|count|sum|bucket|created|info|per_decode)$", re.I)
PAGE_SECONDS, PAGE_BYTES, SAMPLE_AGE = 5.0, 16 << 20, 60.0      # limits for one read of the metrics page
NOT_LIVE = "the prompt token counter did not grow after our own request"
UNVERIFIED = "not verifiable: the prompt token counter did not move, "
NET_ERRORS = (OSError, ValueError, http.client.HTTPException)
GEN_TOK = "vllm:generation_tokens_total"
# what `counters` reads: the vLLM name, then the llama.cpp name where that server has one
COUNTERS = {"gen": (GEN_TOK, "llamacpp:tokens_predicted_total"),
            "prompt": (PROMPT_TOK, "llamacpp:prompt_tokens_total"),
            "requests": ("vllm:request_success_total",),
            "ttft_sum": ("vllm:time_to_first_token_seconds_sum",),
            "ttft_count": ("vllm:time_to_first_token_seconds_count",)}
COUNTER_KEYS = [k for names in COUNTERS.values() for k in names]
# name, optional {labels} (a quoted value may hold any character), value, optional timestamp
_LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{(?:[^"}]|"(?:[^"\\]|\\.)*")*\})?\s+(\S+)(?:\s+(-?\d+))?$')
_NAME = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*")
_QUOTED = re.compile(r'\{\s*"([^"]*)"')      # the newer way to write a name; it is seen, but its value is not read


def parse_metrics(text: str, at: float | None = None) -> dict:
    """Sum every label set of each metric name in a Prometheus text page. A line that starts with a name but
    cannot be read, whose value is below 0, or whose own timestamp is not of the last minute before `at` (now),
    makes the sum NaN: left out, it could hide a busy label set."""
    out: dict = {}
    at = time.time() if at is None else at
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        quoted = _QUOTED.match(line.strip())
        name = quoted or _NAME.match(line.strip())
        if name:
            m = None if quoted else _LINE.match(line.strip())
            try:
                value = float(m.group(3)) if m else math.nan
            except ValueError:
                value = math.nan
            old = m and m.group(4) and abs(at - int(m.group(4)) / 1000) > SAMPLE_AGE
            key = quoted.group(1) if quoted else name.group()
            out[key] = out.get(key, 0.0) + (value if value >= 0 and not old else math.nan)
    return out


class NotWhole(ValueError):
    """The metrics page came, but not in a way that can be trusted."""


def fetch_page(url: str, key: str | None = None) -> bytes:
    """The whole page, read within PAGE_SECONDS. A server that sends a little all the time would never run into
    a socket timeout, so the reading is done in a thread that is left behind when the time is up."""
    got: list = []

    def work():
        try:
            got.append(_read_page(url, key, time.perf_counter() + PAGE_SECONDS))
        except Exception as e:          # handed to the caller below
            got.append(e)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(PAGE_SECONDS)
    result = got[0] if got else NotWhole("not complete after %g s" % PAGE_SECONDS)
    if isinstance(result, Exception):
        raise result
    return result


def _read_page(url: str, key: str | None, deadline: float) -> bytes:
    req = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    if key:
        req.add_unredirected_header("Authorization", "Bearer " + key)       # a redirect does not get the key
    with urllib.request.urlopen(req, timeout=PAGE_SECONDS) as r:
        if r.status != 200:
            raise NotWhole("HTTP %d" % r.status)
        if r.headers.get("Age", "0").strip() != "0":
            raise NotWhole("it comes from a cache")
        length, chunked = r.headers.get("Content-Length"), "chunked" in (r.headers.get("Transfer-Encoding") or "").lower()
        if length is None and not chunked:
            raise NotWhole("the answer does not say how long it is, so a cut one would not be noticed")
        data = b""
        while time.perf_counter() < deadline:
            part = r.read1(65536)
            data += part
            if len(data) > PAGE_BYTES:
                raise NotWhole("larger than %d bytes" % PAGE_BYTES)
            if not part:
                if not chunked and len(data) != int(length) or data and not data.endswith(b"\n"):
                    raise NotWhole("it was cut short")
                return data
    raise NotWhole("not complete after %g s" % PAGE_SECONDS)


def fetch_metrics(url: str) -> dict:
    return parse_metrics(fetch_page(url).decode("utf-8", "replace"))


def busy_reason(now: dict | None, start: dict | None, own_prompt_tokens: float = 0.0,
                max_foreign_prompt_tokens: float = 1500.0, uncounted: int = 0, named: Named = BUILT_IN) -> str | None:
    """Return None if it is safe to send a request, else why not. Fails closed."""
    if not now:
        return "metrics unreadable (fail closed)"
    names = engine_of(now, named)
    if names is None:
        return no_engine(now, named) + " (fail closed)"
    active = sum(now[n] for n in names[0] + names[1])
    if not math.isfinite(active):
        return "running/waiting metrics are not finite numbers (fail closed)"
    if active > 0:
        return "%d request(s) running or waiting" % active
    odd = unknown_requests(now, names, named)
    if odd:
        return odd + " (fail closed); --ignore-metric passes over it"
    if names[2] and names[2] not in now:
        return "no prompt token counter (%s) on the page (fail closed)" % names[2]
    return foreign_reason(now, start, own_prompt_tokens, max_foreign_prompt_tokens, uncounted, named)


def engine_of(page: dict, named: Named = BUILT_IN):
    """(running names, waiting names, prompt token counter or "") to read on this page: what the operator named,
    else those of the one engine benchgate knows. None if a running or waiting number is not there."""
    found = [((n[0],), (n[1],), n[2]) for n in ENGINES.values() if n[0] in page or n[1] in page]
    if named.running:
        found = [(named.running, named.waiting, "")]
    if len(found) != 1 or not all(n in page for n in found[0][0] + found[0][1]):
        return None
    return found[0] if named.prompt_tokens is None else found[0][:2] + (named.prompt_tokens,)


def no_engine(page: dict, named: Named) -> str:
    """Why engine_of found nothing to read."""
    if named.running:
        return "no %s on the page" % ", ".join(n for n in named.running + named.waiting if n not in page)
    found = [k for k, n in ENGINES.items() if n[0] in page or n[1] in page]
    if len(found) > 1:
        return "metrics of more than one engine (%s) on the page; name yours with --running-metric" % ", ".join(found)
    return "no running and waiting metrics of a known engine (%s) on the page; name yours with --running-metric" % ", ".join(ENGINES)


def unknown_requests(page: dict, names: tuple, named: Named) -> str:
    """The metrics that by their name count requests which are there now, are not 0, and are none of those we read."""
    def now(n):         # a histogram has a _sum beside its _count; without one, a _count can be a number of now
        return not _NOT_NOW.search(n) or n.endswith("_count") and n[:-6] + "_sum" not in page
    return ", ".join("%s is %g" % (n, page[n]) for n in sorted(page) if page[n] != 0 and _IN_FLIGHT.match(n) and now(n)
                     and n not in names[0] + names[1] + named.ignored)


def between_looks(now: dict | None, first: dict, start: dict | None, own: float, limit: float, uncounted: int,
                  named: Named = BUILT_IN) -> str | None:
    """busy_reason for the second look: nobody may have had prompt tokens counted since the first one either."""
    why = busy_reason(now, start, own, limit, uncounted, named)
    if why:
        return why
    token = engine_of(now, named)[2]
    if token and now[token] != first.get(token):
        return "the prompt token counter went from %g to %g between the two looks" % (first.get(token, math.nan), now[token])
    return None


def look_again(sample, seconds: float, *args) -> tuple:
    """(why not to send, the page) after a wait. Engines such as vLLM set their gauges after a step of work, so that
    a request in its first step does not show at once."""
    time.sleep(seconds)
    now = sample()
    return between_looks(now, *args), now


def foreign_reason(now: dict, start: dict | None, own_prompt_tokens: float, limit: float,
                   uncounted: int = 0, named: Named = BUILT_IN) -> str | None:
    """Why prompt tokens that are not known to be ours make this moment unusable, else None. Without a check
    only if the operator said so. uncounted: how many of our own requests ended without a token count
    (failed, or the server sent none), so that these tokens may be ours."""
    names = engine_of(now, named)
    if start and names and names[2] in start:
        foreign = (now.get(names[2], math.nan) - start[names[2]]) - own_prompt_tokens
        if not math.isfinite(foreign):
            return "prompt token counter disappeared or is not a number"
        step = display_step(now.get(names[2], math.nan))
        if foreign > limit and step > limit:
            return "%d prompt tokens since start are not known to be ours; the page shows the counter in steps of %g" % (foreign, step)
        if foreign > limit and uncounted:
            return ("%d prompt tokens since start are not known to be ours: from other clients, or from our own "
                    "%d request(s) without a token count" % (foreign, uncounted))
        if foreign > limit:
            return "other clients sent %d prompt tokens since start" % foreign
    return None


def display_step(value: float) -> float:
    """How far apart the numbers are that the page can show near this one, 0 if every digit seems to be there.
    llama.cpp writes six digits: from 100 million on, its counter moves in steps of 1,000."""
    if not 1e6 <= value < math.inf or float("%g" % value) != value:
        return 0.0
    return 10.0 ** (int(("%e" % value).split("e")[1]) - 5)


def counter_fell(now: dict | None, last: dict | None, named: Named = BUILT_IN) -> bool:
    """True if the prompt token counter is lower than at the last reading: the engine was restarted."""
    names = engine_of(now, named) if now else None
    return bool(names and last and now.get(names[2], math.nan) < last.get(names[2], math.nan))


def counter_moved(now: dict, seen: dict | None, named: Named = BUILT_IN) -> bool:
    """True if the prompt token counter is not where it was on the page `seen`."""
    names = engine_of(now, named)
    return not (seen and names) or now.get(names[2]) != seen.get(names[2])


def counter_is_new(now: dict | None, start: dict, named: Named = BUILT_IN) -> bool:
    """True if the prompt token counter was not on the start page and is now: some engines publish it only
    after the first request. Nothing was sent before that, so its first value is the start value."""
    names = engine_of(now, named) if now else None
    return bool(names and names[2] in now and names[2] not in start)


def after_reason(sample, start: dict | None, last: dict | None, own_prompt_tokens: float, limit: float, settle_s: float,
                 uncounted: int = 0, named: Named = BUILT_IN, unmoved: float = 0) -> str | None:
    """Why the request that just ended was not alone on the server, else None. Our own request may
    still be listed for a moment, so ONE active request is given settle_s seconds to disappear.
    unmoved: how many tokens of ours were sent since the counter last moved, this request included; if that is
    more than one step of the counter, a live page has to show it. math.inf: our request failed, so nobody knows."""
    deadline = time.perf_counter() + settle_s
    while True:
        now = sample()
        names = engine_of(now, named) if now else None
        if names is None:
            return "metrics unreadable after the request"
        running, waiting = (sum(now[n] for n in group) for group in names[:2])
        odd = unknown_requests(now, names, named)
        still = unmoved and names[2] and last and now.get(names[2]) == last.get(names[2])
        if running == 0 and waiting == 0 and not odd:
            if not still:
                break
            if time.perf_counter() >= deadline:
                step = display_step(now.get(names[2], math.nan))
                if unmoved == math.inf:
                    return NOT_LIVE + ", which failed: it cannot be told whether the page is live"
                if unmoved > step:
                    return NOT_LIVE + ": the page is old, or not the one of this server"
                return UNVERIFIED + "but it is shown in steps of %g and only %g of our tokens were sent since it last did" % (step, unmoved)
        elif not (running <= 1 and waiting == 0) or time.perf_counter() >= deadline:
            return "%g request(s) running and %g waiting after the request" % (running, waiting) + (odd and "; " + odd)
        time.sleep(0.1)
    if counter_fell(now, last, named):
        return "prompt token counter fell during the request (engine restarted?)"
    return foreign_reason(now, start, own_prompt_tokens, limit, uncounted, named)


def make_prompt(words: int) -> str:
    nonce = "%09d" % (uuid.uuid4().int % 10**9)
    filler = " ".join(WORDS[i % len(WORDS)] for i in range(words))
    return "Reference %s. Read the list below, then write a short plain summary of it.\n%s" % (nonce, filler)


def _obj(v) -> dict:
    """v if it is a JSON object, else an empty one: a server may send null, text or a list in its place."""
    return v if isinstance(v, dict) else {}


def _count(v):
    """v if it can be a token count, else None."""
    return v if type(v) in (int, float) and 0 <= v < 1e15 else None


def key_pattern(key: str) -> re.Pattern:
    """Finds the key also where Python or JSON put backslashes before its quotes, slashes and backslashes, once or more often."""
    out = ""
    for part in re.findall(r"\\+|[^\\]", key):
        if part[0] == "\\":
            out += r"(?<!\\)\\{%d,}" % len(part)      # a whole run at once, so that a long one costs no time
        else:
            out += (r"\\*" if out and part in "'\"/" and not out.endswith(",}") else "") + re.escape(part)
    return re.compile(out)


def one_request(base: str, model: str, prompt: str, max_tokens: int, key: str | None, timeout: float = 600.0,
                times: dict | None = None) -> dict:
    """times: receives the clock readings sent, first (token) and end, also of a request that fails."""
    times = {} if times is None else times
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": max_tokens, "temperature": 0, "stream": True,
                       "stream_options": {"include_usage": True}}).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", body, headers)
    t0 = times["sent"] = time.perf_counter()
    first = None
    chunks = 0
    usage: dict = {}
    ended = False
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            if line[5:].strip() == "[DONE]":
                ended = True
                continue
            try:
                d = json.loads(line[5:])
            except (ValueError, RecursionError):
                continue
            ended = ended or d == "[DONE]"      # the end line, sent with quotes
            d = _obj(d)
            if d.get("error"):
                raise ValueError("server sent an error event: %s" % d["error"])
            if _obj(d.get("usage")):
                usage = d["usage"]
                ended = ended or not d.get("choices")      # with choices it may be a running count
            choices = d.get("choices")
            choice = _obj(choices[0]) if isinstance(choices, list) and choices else {}
            ended = ended or bool(choice.get("finish_reason"))
            ch = _obj(choice.get("delta"))
            if ch.get("content") or ch.get("reasoning_content") or ch.get("reasoning"):
                if first is None:
                    first = times["first"] = time.perf_counter()
                chunks += 1
    t1 = times["end"] = time.perf_counter()
    if first is None:
        raise ValueError("the stream ended without any content")
    if not ended:
        raise ValueError("no sign that the answer is complete ([DONE], finish_reason or a usage event)")
    ctoks = _count(usage.get("completion_tokens"))
    res = {"ttft_s": round(first - t0, 3), "e2e_s": round(t1 - t0, 3),
           "prompt_tokens": _count(usage.get("prompt_tokens")), "completion_tokens": ctoks,
           "stream_content_chunks": chunks}
    res["cached_tokens"] = _count(_obj(usage.get("prompt_tokens_details")).get("cached_tokens")) or 0
    if ctoks and ctoks > 1 and t1 > first:
        res["decode_tokens_per_s"] = round((ctoks - 1) / (t1 - first), 2)
    return res


def named_metrics(a):
    """What the operator named, or text saying what is wrong with it."""
    lists = {"--running-metric": a.running_metric, "--waiting-metric": a.waiting_metric, "--ignore-metric": a.ignore_metric,
             "--prompt-tokens-metric": None if a.prompt_tokens_metric is None else [a.prompt_tokens_metric]}
    if a.no_prompt_tokens_metric and a.prompt_tokens_metric is not None:
        return "--prompt-tokens-metric and --no-prompt-tokens-metric contradict each other"
    if not a.metrics_url and (a.no_prompt_tokens_metric or a.key_for_metrics or any(v is not None for v in lists.values())):
        return "an option for the metrics page was given without --metrics-url, so the run would not be gated"
    for flag, names in lists.items():
        for name in names or ():
            if not _NAME.fullmatch(name):
                return "%s: %r is not a metric name" % (flag, name)
            if flag in ("--running-metric", "--waiting-metric") and _NOT_NOW.search(name):
                return "%s: %s is a sum over time or a setting by its name; it cannot show that the server is idle now" % (flag, name)
    running, waiting, ignored = (tuple(x or ()) for x in (a.running_metric, a.waiting_metric, a.ignore_metric))
    if not 0 <= a.second_look < math.inf:
        return "--second-look must be 0 or more seconds"
    if waiting and not running:
        return "--waiting-metric needs --running-metric"
    if running and a.prompt_tokens_metric is None and not a.no_prompt_tokens_metric:
        return "--running-metric needs --prompt-tokens-metric, or --no-prompt-tokens-metric to go without that check"
    if set(ignored) & set(running + waiting + tuple(n for e in ENGINES.values() for n in e[:2])):
        return "--ignore-metric: the gate reads that metric; it cannot be ignored"
    return Named(running, waiting, "" if a.no_prompt_tokens_metric else a.prompt_tokens_metric, ignored)


def cmd_run(a) -> int:
    """`run`. Ctrl+C costs neither the rows that are closed nor the file of an earlier run; the exit code is then 130."""
    a.partial, a.earlier = None, False
    try:
        return _run(a)
    except KeyboardInterrupt:
        if a.partial is None:           # the run had not begun
            raise
        a.partial["interrupted"] = True
        rows = len(a.partial["runs"])
        print("interrupted: the row in work is lost, %s" % ("%d closed row(s) saved" % rows if rows else "no row was closed"), file=sys.stderr)
        if a.earlier:                   # only a run that came to its end may replace what is there
            print("%s is unchanged" % a.out, file=sys.stderr)
        if rows or not a.earlier:
            save(a, a.partial, unused_name(a.out) if a.earlier else a.out)
        return 130


def unused_name(path: str) -> str:
    """run.json -> run.interrupted-1.json, or the next number that is free."""
    stem, ending = os.path.splitext(path)
    n = 1
    while os.path.exists("%s.interrupted-%d%s" % (stem, n, ending)):
        n += 1
    return "%s.interrupted-%d%s" % (stem, n, ending)


def _run(a) -> int:
    # an unset shell variable arrives as "": refuse it, or the run would go on without the gate or the key file
    for flag, value in (("--metrics-url", a.metrics_url), ("--key-file", a.key_file)):
        if value is not None and not value.strip():
            print("%s was given an empty value" % flag, file=sys.stderr)
            return 2
    if not 0 <= a.pause < math.inf:             # time.sleep refuses it, but only after the first request was sent
        print("--pause must be 0 or more seconds", file=sys.stderr)
        return 2
    named = named_metrics(a)
    if isinstance(named, str):
        print(named, file=sys.stderr)
        return 2
    key = os.environ.get("BENCHGATE_KEY")
    if a.key_file:
        try:
            with open(a.key_file, encoding="utf-8-sig") as f:   # some Windows editors add a byte order mark
                key = f.read()
        except OSError as e:
            print("cannot read the key file: %s" % e.strerror, file=sys.stderr)
            return 2
        except UnicodeDecodeError:                              # for example UTF-16; the traceback would quote a byte
            print("the key file is not UTF-8 text; save the key file as UTF-8 (or ASCII)", file=sys.stderr)
            return 2
    key = (key or "").strip()
    if key and not (key.isascii() and key.isprintable()):       # Python's own error would quote it
        print("the access key may hold only printable ASCII characters (no line break inside it)", file=sys.stderr)
        return 2

    try:                                        # found out only at the end, every request was sent for nothing
        open(a.out, "a", encoding="utf-8").close()
        a.earlier = os.path.getsize(a.out) > 0
    except OSError as e:
        print("cannot write the output file: %s" % e.strerror, file=sys.stderr)
        return 2
    a.key = key                                 # for the second client of tools/live_trace.py
    log = a.log or (lambda event, **fields: None)
    refusal = ""        # why the last read of the metrics page gave nothing, if the server said so

    def sample():
        nonlocal refusal
        refusal = ""
        try:
            page = fetch_page(a.metrics_url, key=key if a.key_for_metrics else None)
        except urllib.error.HTTPError as e:
            e.close()
            hint = {401: ", the page wants a key: --key-for-metrics", 403: ", the page wants a key: --key-for-metrics",
                    501: ", llama.cpp needs --metrics at its start"}.get(e.code, "")
            refusal = ": HTTP %d%s" % (e.code, hint)
            log("metrics", page=None, refusal=refusal)
            return None
        except NET_ERRORS as e:
            refusal = ": %s" % e if isinstance(e, NotWhole) else ""
            log("metrics", page=None, refusal=refusal)
            return None
        at = time.time()
        now = parse_metrics(page.decode("utf-8", "replace"), at)
        log("metrics", page=now, refusal=refusal, raw=page, at=at)
        return now

    def close_row(row):
        nonlocal stopped
        out["runs"].append(row)
        log("row", row=len(out["runs"]) - 1, status=row["status"])
        stopped = bool(a.on_row and a.on_row(row)) or "ended_early" in out
        if not stopped:
            time.sleep(a.pause)

    start = sample() if a.metrics_url else None
    out = {"benchgate_version": __version__, "utc_start": dt.datetime.now(dt.timezone.utc).isoformat(),
           "model": a.model, "gated": bool(a.metrics_url), "max_tokens": a.max_tokens,
           "max_foreign_prompt_tokens": a.max_foreign_prompt_tokens, "second_look_s": a.second_look, "runs": []}
    if named != BUILT_IN:
        out["named_metrics"] = {"running": list(named.running), "waiting": list(named.waiting), "ignored": list(named.ignored),
                                "prompt_tokens": {None: "built-in", "": "not checked"}.get(named.prompt_tokens, named.prompt_tokens)}
    a.partial = out
    own, uncounted = 0.0, 0
    last = start            # the last page with a token counter that did not show a restart
    unmoved, seen = 0.0, None        # our tokens since the counter last moved, and the page where it stood then
    stopped = False
    for words in a.words:
        for rep in range(a.repeat):
            if stopped:
                break
            row = {"target_words": words, "rep": rep + 1, "utc": dt.datetime.now(dt.timezone.utc).isoformat()}
            if a.metrics_url:
                now = sample()
                if start is None or counter_fell(now, last, named) or counter_fell(now, start, named) or counter_is_new(now, start, named):
                    start, own, uncounted = now, 0.0, 0      # first readable page, or first page after an engine restart
                if counter_is_new(now, {}, named):
                    last = now
                why = busy_reason(now, start, own, a.max_foreign_prompt_tokens, uncounted, named)
                why = why and why + refusal
                log("gate", row=len(out["runs"]), reason=why, start=start, own=own, uncounted=uncounted)
                if not why:
                    first = now
                    why, now = look_again(sample, a.second_look, first, start, own, a.max_foreign_prompt_tokens, uncounted, named)
                    why = why and why + refusal
                    log("second_look", row=len(out["runs"]), reason=why, first=first, start=start, own=own, uncounted=uncounted)
                    if not why:         # else it can be the first page after a restart, which the next row has to notice
                        last = now
                        if counter_moved(now, seen, named):
                            unmoved, seen = 0.0, now
                if why:
                    row.update(status="deferred", reason=why)
                    print("deferred (%d words): %s" % (words, why), file=sys.stderr)
                    close_row(row)
                    continue
            log("send", row=len(out["runs"]))
            times: dict = {}
            try:
                row.update(one_request(a.base, a.model, make_prompt(words), a.max_tokens, key, times=times))
                log("answer", row=len(out["runs"]), times=times)
                row["status"] = "ok"
                own += row["prompt_tokens"] or 0
                uncounted += row["prompt_tokens"] is None
                # without a count: a word is at least one token
                unmoved += words if row["prompt_tokens"] is None else max(0, row["prompt_tokens"] - row["cached_tokens"])
            except NET_ERRORS as e:
                why = str(e)
                if isinstance(e, urllib.error.HTTPError):
                    e.close()                       # else newer Python versions print it in a warning, with the key
                if key:                             # the server can repeat the key; remove it before the cut
                    why = key_pattern(key).sub("[key]", why)
                row.update(status="error", reason=why[:200])
                uncounted += 1
                log("answer", row=len(out["runs"]), times=times, error=type(e).__name__)
            if a.metrics_url:
                failed = row["status"] == "error"
                why = after_reason(sample, start, last, own, a.max_foreign_prompt_tokens, a.settle, uncounted, named, math.inf if failed else unmoved)
                log("after", row=len(out["runs"]), reason=why, start=start, last=last, own=own, uncounted=uncounted, unmoved=None if failed else unmoved)
                if why and why.startswith(NOT_LIVE):
                    out["ended_early"] = why
                if why and not failed:
                    row.update(status="unverified" if why.startswith(UNVERIFIED) else "contaminated", reason=why)
                    print("%s (%d words): %s" % (row["status"], words, why), file=sys.stderr)
            close_row(row)
    a.earlier = False       # the run is complete: from here on the file is its own
    return save(a, out, a.out)


def save(a, out: dict, path: str) -> int:
    """Write the output file, print the summary line, and return the exit code of the run."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=1)
    ok = sum(1 for r in out["runs"] if r["status"] == "ok")
    n = lambda s: sum(r["status"] == s for r in out["runs"])
    more = ", %d unverified" % n("unverified") if n("unverified") else ""
    print("%d ok, %d deferred, %d contaminated, %d error%s -> %s" % (ok, n("deferred"), n("contaminated"), n("error"), more, path))
    if "ended_early" in out:
        print("the run was ended: %s" % out["ended_early"], file=sys.stderr)
        return 1
    return 0 if ok else 1


def cmd_summarize(a) -> int:
    w = csv.writer(sys.stdout, lineterminator="\n")
    w.writerow(["model", "target_words", "prompt_tokens", "completion_tokens", "ttft_s", "decode_tokens_per_s", "e2e_s", "utc", "gated", "benchgate_version"])
    for p in a.files:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        gated = {True: "true", False: "false"}.get(d.get("gated"), "unknown")
        for r in d["runs"]:
            if r.get("status") == "ok":
                w.writerow([d["model"], r["target_words"], r.get("prompt_tokens"), r.get("completion_tokens"),
                            r.get("ttft_s"), r.get("decode_tokens_per_s"), r.get("e2e_s"), r["utc"],
                            gated, d.get("benchgate_version", "unknown")])
    return 0


def counter_delta(p: dict, q: dict, what: str) -> float | None:
    """The growth of one counter between two snapshots, or None if it was not measured in both."""
    for k in COUNTERS[what]:
        a, b = p.get(k), q.get(k)
        if a is not None and b is not None and math.isfinite(b - a):
            return b - a
    return None


def _shown(value: float | None, fmt: str) -> str:
    return "not measured" if value is None else fmt % value


def cmd_counters(a) -> int:
    if a.report:
        rows, bad = [], 0
        try:
            with open(a.report, encoding="utf-8", errors="replace") as f:
                lines = list(f)
        except OSError as err:
            print("cannot read the snapshot file: %s" % err.strerror, file=sys.stderr)
            return 2
        for n, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:                        # a cut-off line (full disk, power loss) costs that line, not the history
                row = json.loads(line)
                row["ts"], row["epoch"] + 0, row["v"].get
            except (ValueError, KeyError, TypeError, AttributeError):
                print("line %d: unreadable, skipped" % n, file=sys.stderr)
                bad += 1
                continue
            rows.append(row)
        for p, q in zip(rows, rows[1:]):
            d = {what: counter_delta(p["v"], q["v"], what) for what in COUNTERS}
            if any(x is not None and x < 0 for x in d.values()):
                print(q["ts"], "counter reset (engine restarted), skipped")
                continue
            sec = q["epoch"] - p["epoch"]
            if sec <= 0:
                print(q["ts"], "no time between snapshots, skipped")
                continue
            rate = lambda what, per=1: None if d[what] is None else d[what] / sec * per
            n, total = d["ttft_count"], d["ttft_sum"]
            ttft = total / n if n and total is not None else None
            print(q["ts"], "gen_tok/s=" + _shown(rate("gen"), "%.2f"), "prompt_tok/s=" + _shown(rate("prompt"), "%.1f"),
                  "req/h=" + _shown(rate("requests", 3600), "%.0f"), "mean_ttft_s=" + _shown(ttft, "%.2f"))
        return 1 if bad else 0
    try:
        m = fetch_metrics(a.metrics_url)
    except NET_ERRORS as e:
        print("nothing recorded: metrics unreadable: %s" % e, file=sys.stderr)
        return 1
    v = {k: m[k] for k in COUNTER_KEYS if k in m and math.isfinite(m[k])}
    if not v:
        print("nothing recorded: no counter of a known engine (%s) on the page" % ", ".join(ENGINES), file=sys.stderr)
        return 1
    rec = {"ts": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "epoch": time.time(), "v": v}
    with open(a.out, "ab+") as f:       # a cut-off last line must not swallow this snapshot too
        if f.seek(0, os.SEEK_END):
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                f.write(b"\n")
        f.write((json.dumps(rec) + "\n").encode("utf-8"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="benchgate", description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", action="version", version="benchgate " + __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="gated single-stream benchmark")
    r.add_argument("--base", required=True, help="OpenAI-compatible base URL ending in /v1")
    r.add_argument("--model", required=True)
    r.add_argument("--metrics-url", help="engine Prometheus /metrics URL; enables the busy gate")
    r.add_argument("--running-metric", action="append", metavar="NAME",
                   help="gauge of requests being worked on, for an engine that is not built in; may be repeated")
    r.add_argument("--waiting-metric", action="append", metavar="NAME", help="gauge of waiting requests; may be repeated")
    r.add_argument("--prompt-tokens-metric", metavar="NAME", help="counter of prompt tokens, if it is not the built-in one")
    r.add_argument("--no-prompt-tokens-metric", action="store_true",
                   help="go without the check for other clients' tokens: a request between two checks is then not noticed")
    r.add_argument("--ignore-metric", action="append", metavar="NAME", help="pass over this gauge although it seems to count requests")
    r.add_argument("--key-for-metrics", action="store_true", help="send the access key to the metrics page too")
    r.add_argument("--words", type=int, nargs="+", default=[150, 1500, 6000], help="filler words per prompt")
    r.add_argument("--max-tokens", type=int, default=256)
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--pause", type=float, default=2.0, help="seconds after each request or deferral")
    r.add_argument("--max-foreign-prompt-tokens", type=float, default=1500.0)
    r.add_argument("--second-look", type=float, default=1.0, metavar="SECONDS",
                   help="wait before the metrics page is read a second time, just before each request (default 1)")
    r.add_argument("--settle", type=float, default=3.0,
                   help="seconds our own request may still be listed as running after it ended (default 3)")
    r.add_argument("--key-file", help="file holding a bearer token (or set BENCHGATE_KEY)")
    r.add_argument("--out", required=True)
    r.set_defaults(fn=cmd_run, log=None, on_row=None)       # two hooks for tools/live_trace.py
    s = sub.add_parser("summarize", help="print CSV rows for run JSON files")
    s.add_argument("files", nargs="+")
    s.set_defaults(fn=cmd_summarize)
    c = sub.add_parser("counters", help="snapshot engine counters, or --report a snapshot file")
    c.add_argument("--metrics-url")
    c.add_argument("--out")
    c.add_argument("--report")
    c.set_defaults(fn=cmd_counters)
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    ns = ap.parse_args(argv)
    if ns.cmd == "counters" and not (ns.report or (ns.metrics_url and ns.out)):
        ap.error("counters needs --report FILE, or --metrics-url and --out")
    return ns.fn(ns)


if __name__ == "__main__":
    sys.exit(main())
