"""benchgate: single-stream latency/decode benchmark for an OpenAI-compatible
chat endpoint that REFUSES to run while real users are on the server.

Standard library only. Subcommands:
  run      send one request at a time (streaming), after a busy-gate check
  counters append / report snapshots of the engine's own Prometheus counters
  summarize  turn a run JSON into CSV rows

The gate (see `busy_reason`) reads the engine's /metrics page before every
request and defers the request when requests are running or waiting, when
other clients' prompt tokens grew during the run, or when the metrics page
cannot be read or lacks the engine's running/waiting numbers (fail closed).
It reads the page again after each request: if requests are still running or
waiting, if other clients' tokens grew, or if the token counter fell (engine
restart), the row is "contaminated". Deferred and contaminated rows are
recorded, never silently dropped, and are not counted as results.

Method notes: each prompt starts with a random nonce so prefix caching cannot
hide prefill cost; TTFT is request start to first streamed content or reasoning
delta (so it includes gateway, queue and prefill); decode tokens/s is
(completion_tokens - 1) / (end - first token). One sample per cell unless you
pass --repeat. A single sample is not a distribution.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import http.client
import json
import math
import os
import re
import sys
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
_LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{(?:[^"}]|"(?:[^"\\]|\\.)*")*\})?\s+(\S+)(?:\s+-?\d+)?$')


def parse_metrics(text: str) -> dict:
    """Sum every label set of each metric name in a Prometheus text page."""
    out: dict = {}
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        m = _LINE.match(line.strip())
        if m:
            try:
                out[m.group(1)] = out.get(m.group(1), 0.0) + float(m.group(3))
            except ValueError:
                pass
    return out


def fetch_metrics(url: str, timeout: float = 10.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return parse_metrics(r.read().decode("utf-8", "replace"))


def busy_reason(now: dict | None, start: dict | None, own_prompt_tokens: float = 0.0,
                max_foreign_prompt_tokens: float = 1500.0, uncounted: int = 0) -> str | None:
    """Return None if it is safe to send a request, else why not. Fails closed."""
    if not now:
        return "metrics unreadable (fail closed)"
    names = engine_of(now)
    if names is None:
        return "no running and waiting metrics of a known engine (%s) on the page (fail closed)" % ", ".join(ENGINES)
    active = now[names[0]] + now[names[1]]
    if not math.isfinite(active):
        return "running/waiting metrics are not finite numbers (fail closed)"
    if active > 0:
        return "%d request(s) running or waiting" % active
    return foreign_reason(now, start, own_prompt_tokens, max_foreign_prompt_tokens, uncounted)


def engine_of(page: dict):
    """The metric names of the engine whose running AND waiting numbers are on this page, else None."""
    return next((n for n in ENGINES.values() if n[0] in page and n[1] in page), None)


def foreign_reason(now: dict, start: dict | None, own_prompt_tokens: float, limit: float,
                   uncounted: int = 0) -> str | None:
    """Why prompt tokens that are not known to be ours make this moment unusable, else None. An engine
    that never published a prompt token counter is not checked. uncounted: how many of our own requests
    ended without a token count (failed, or the server sent none), so that these tokens may be ours."""
    names = engine_of(now)
    if start and names and names[2] in start:
        foreign = (now.get(names[2], math.nan) - start[names[2]]) - own_prompt_tokens
        if not math.isfinite(foreign):
            return "prompt token counter disappeared or is not a number"
        if foreign > limit and uncounted:
            return ("%d prompt tokens since start are not known to be ours: from other clients, or from our own "
                    "%d request(s) without a token count" % (foreign, uncounted))
        if foreign > limit:
            return "other clients sent %d prompt tokens since start" % foreign
    return None


def counter_fell(now: dict | None, last: dict | None) -> bool:
    """True if the prompt token counter is lower than at the last reading: the engine was restarted."""
    names = engine_of(now) if now else None
    return bool(names and last and now.get(names[2], math.nan) < last.get(names[2], math.nan))


def after_reason(sample, start: dict | None, last: dict | None, own_prompt_tokens: float, limit: float, settle_s: float,
                 uncounted: int = 0) -> str | None:
    """Why the request that just ended was not alone on the server, else None. Our own request may
    still be listed for a moment, so ONE active request is given settle_s seconds to disappear."""
    deadline = time.perf_counter() + settle_s
    while True:
        now = sample()
        names = engine_of(now) if now else None
        if names is None:
            return "metrics unreadable after the request"
        running, waiting = now[names[0]], now[names[1]]
        if running == 0 and waiting == 0:
            break
        if not (running == 1 and waiting == 0) or time.perf_counter() >= deadline:
            return "%g request(s) running and %g waiting after the request" % (running, waiting)
        time.sleep(0.1)
    if counter_fell(now, last):
        return "prompt token counter fell during the request (engine restarted?)"
    return foreign_reason(now, start, own_prompt_tokens, limit, uncounted)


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


def one_request(base: str, model: str, prompt: str, max_tokens: int, key: str | None, timeout: float = 600.0) -> dict:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": max_tokens, "temperature": 0, "stream": True,
                       "stream_options": {"include_usage": True}}).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", body, headers)
    t0 = time.perf_counter()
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
                    first = time.perf_counter()
                chunks += 1
    t1 = time.perf_counter()
    if first is None:
        raise ValueError("the stream ended without any content")
    if not ended:
        raise ValueError("no sign that the answer is complete ([DONE], finish_reason or a usage event)")
    ctoks = _count(usage.get("completion_tokens"))
    res = {"ttft_s": round(first - t0, 3), "e2e_s": round(t1 - t0, 3),
           "prompt_tokens": _count(usage.get("prompt_tokens")), "completion_tokens": ctoks,
           "stream_content_chunks": chunks}
    if ctoks and ctoks > 1 and t1 > first:
        res["decode_tokens_per_s"] = round((ctoks - 1) / (t1 - first), 2)
    return res


def cmd_run(a) -> int:
    # an unset shell variable arrives as "": refuse it, or the run would go on without the gate or the key file
    for flag, value in (("--metrics-url", a.metrics_url), ("--key-file", a.key_file)):
        if value is not None and not value.strip():
            print("%s was given an empty value" % flag, file=sys.stderr)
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

    def sample():
        try:
            return fetch_metrics(a.metrics_url)
        except NET_ERRORS:
            return None

    start = sample() if a.metrics_url else None
    out = {"benchgate_version": __version__, "utc_start": dt.datetime.now(dt.timezone.utc).isoformat(),
           "model": a.model, "gated": bool(a.metrics_url), "max_tokens": a.max_tokens, "runs": []}
    own, uncounted = 0.0, 0
    last = start
    for words in a.words:
        for rep in range(a.repeat):
            row = {"target_words": words, "rep": rep + 1, "utc": dt.datetime.now(dt.timezone.utc).isoformat()}
            if a.metrics_url:
                now = sample()
                if start is None or counter_fell(now, last):
                    start, own, uncounted = now, 0.0, 0      # first readable page, or first page after an engine restart
                last = now or last
                why = busy_reason(now, start, own, a.max_foreign_prompt_tokens, uncounted)
                if why:
                    row.update(status="deferred", reason=why)
                    out["runs"].append(row)
                    print("deferred (%d words): %s" % (words, why), file=sys.stderr)
                    continue
            try:
                row.update(one_request(a.base, a.model, make_prompt(words), a.max_tokens, key))
                row["status"] = "ok"
                own += row["prompt_tokens"] or 0
                uncounted += row["prompt_tokens"] is None
                if a.metrics_url:
                    why = after_reason(sample, start, last, own, a.max_foreign_prompt_tokens, a.settle, uncounted)
                    if why:
                        row.update(status="contaminated", reason=why)
                        print("contaminated (%d words): %s" % (words, why), file=sys.stderr)
            except NET_ERRORS as e:
                why = str(e)
                if isinstance(e, urllib.error.HTTPError):
                    e.close()                       # else newer Python versions print it in a warning, with the key
                if key:                             # the server can repeat the key; remove it before the cut
                    why = why.replace(key, "[key]")
                row.update(status="error", reason=why[:200])
                uncounted += 1
            out["runs"].append(row)
            time.sleep(a.pause)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    ok = sum(1 for r in out["runs"] if r["status"] == "ok")
    n = lambda s: sum(r["status"] == s for r in out["runs"])
    print("%d ok, %d deferred, %d contaminated, %d error -> %s" % (ok, n("deferred"), n("contaminated"), n("error"), a.out))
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="benchgate", description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", action="version", version="benchgate " + __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="gated single-stream benchmark")
    r.add_argument("--base", required=True, help="OpenAI-compatible base URL ending in /v1")
    r.add_argument("--model", required=True)
    r.add_argument("--metrics-url", help="engine Prometheus /metrics URL; enables the busy gate")
    r.add_argument("--words", type=int, nargs="+", default=[150, 1500, 6000], help="filler words per prompt")
    r.add_argument("--max-tokens", type=int, default=256)
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--pause", type=float, default=2.0, help="seconds between requests")
    r.add_argument("--max-foreign-prompt-tokens", type=float, default=1500.0)
    r.add_argument("--settle", type=float, default=3.0,
                   help="seconds our own request may still be listed as running after it ended (default 3)")
    r.add_argument("--key-file", help="file holding a bearer token (or set BENCHGATE_KEY)")
    r.add_argument("--out", required=True)
    r.set_defaults(fn=cmd_run)
    s = sub.add_parser("summarize", help="print CSV rows for run JSON files")
    s.add_argument("files", nargs="+")
    s.set_defaults(fn=cmd_summarize)
    c = sub.add_parser("counters", help="snapshot engine counters, or --report a snapshot file")
    c.add_argument("--metrics-url")
    c.add_argument("--out")
    c.add_argument("--report")
    c.set_defaults(fn=cmd_counters)
    ns = ap.parse_args(argv)
    if ns.cmd == "counters" and not (ns.report or (ns.metrics_url and ns.out)):
        ap.error("counters needs --report FILE, or --metrics-url and --out")
    return ns.fn(ns)


if __name__ == "__main__":
    sys.exit(main())
