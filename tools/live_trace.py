"""Record what `benchgate run` does on a server while a second client uses it, and check such a record offline.

    python tools/live_trace.py capture --trace trace.jsonl --server "engine, version, flags" \\
        --base http://127.0.0.1:8000/v1 --model my-model --metrics-url http://127.0.0.1:8000/metrics --out run.json
    python tools/live_trace.py check trace.jsonl --run run.json

capture runs the real `benchgate run` with short requests. After its first result a second client, which plays the
user, sends one long request over a connection of its own; the benchmark should defer while that is open and go on
when it has ended. Every option that is not listed by `capture --help` goes to `benchgate run`. The server gets chat
requests and reads of the metrics page, nothing else. If it is in use by others, neither client sends anything.

Exit codes: 0 deferral and resume are shown, 3 the same but the trace is synthetic, 1 not shown or a problem, 2 refused.

The trace is one JSON object per line, times in seconds on one clock. `prev` is the SHA-256 of the line before, so a
line that was changed, added or taken out later is noticed. Somebody who writes the whole file again can make the
hashes fit: they show no more than that the file is still the one whose last hash was published.
No prompt, answer, address or key is written, but --server and the model name are: look at them before you publish.
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, ROOT)
import benchgate as bg

FAKE = "benchgate_fake_server"          # on the page of examples/fake_server.py
CODE = ("benchgate.py", "tools/live_trace.py")
BUSY = "request(s) running or waiting"


def code_hashes() -> dict:
    out = {}
    for name in CODE:
        with open(os.path.join(ROOT, name), "rb") as f:
            out[name] = hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()
    return out


class Trace:
    """Writes the lines. The file is made with the first event, so that a refused run leaves none."""
    def __init__(self, path: str, named: bg.Named, pages: str | None, **start):
        self.pages = pages
        self.path, self.named, self.start = path, named, dict(start, named=named._asdict())
        self.t0, self.prev, self.file, self.lock = time.perf_counter(), "0" * 64, None, threading.Lock()

    def add(self, event: str, **fields) -> None:
        with self.lock:
            if self.file is None:
                self.file = open(self.path, "x", encoding="utf-8", newline="\n")
                self.write("capture_start", self.start)
            self.write(event, fields)

    def write(self, event: str, fields: dict) -> None:
        for name in ("start", "last", "first"):
            if fields.get(name) is not None:            # of these pages the gate uses the token counter only
                names = bg.engine_of(fields[name], self.named)
                fields[name] = {k: v for k, v in gate_values(fields[name], self.named).items() if names and k == names[2]}
        if event == "metrics":
            page, raw = fields.pop("page"), fields.pop("raw", None)
            if raw is not None:
                fields["page_sha256"] = hashlib.sha256(raw).hexdigest()
                if self.pages:
                    with open(os.path.join(self.pages, fields["page_sha256"] + ".txt"), "wb") as f:
                        f.write(raw)
            fields.update(readable=page is not None, names=len(page or {}), values=gate_values(page or {}, self.named))
        if "times" in fields:
            fields["times"] = {k: round(v - self.t0, 4) for k, v in fields["times"].items()}
        line = json.dumps(dict(fields, event=event, t=round(time.perf_counter() - self.t0, 4), prev=self.prev), sort_keys=True)
        self.prev = hashlib.sha256(line.encode()).hexdigest()
        self.file.write(line + "\n")
        self.file.flush()


def gate_values(page: dict, named: bg.Named) -> dict:
    """The numbers on the page that the gate can use, without labels; null is a number that cannot be read."""
    read = {n for e in bg.ENGINES.values() for n in e} | set(named.running + named.waiting) | {named.prompt_tokens, FAKE}
    return {n: v if math.isfinite(v) else None for n, v in page.items() if n in read or bg.unknown_requests({n: v}, ((), ()), bg.BUILT_IN)}


class User:
    """The second client. on_row gets every row of the benchmark and says when to stop."""
    def __init__(self, ns, trace: Trace, max_tokens: int):
        self.ns, self.trace, self.max_tokens = ns, trace, max_tokens
        self.thread, self.ended = None, False

    def on_row(self, row: dict) -> bool:
        if self.thread is None:
            if row["status"] == "ok":           # the check after this request has just found the server idle
                self.thread = threading.Thread(target=self.ask, daemon=True)
                self.thread.start()
            return False
        if self.ended and row["status"] == "ok":    # it had ended before this row began
            return True
        self.ended = not self.thread.is_alive()
        return False

    def ask(self) -> None:
        prompt = "%s\nThen write the numbers from 1 to 500 in words, one on each line." % bg.make_prompt(50)
        times, result = {}, {"status": "ok"}
        self.trace.add("user_send", max_tokens=self.max_tokens)
        try:
            answer = bg.one_request(self.ns.base, self.ns.model, prompt, self.max_tokens, self.ns.key, times=times)
            result.update({k: answer[k] for k in ("prompt_tokens", "completion_tokens")})
        except bg.NET_ERRORS as e:
            if isinstance(e, urllib.error.HTTPError):
                e.close()
            times.setdefault("end", time.perf_counter())
            result = {"status": "error", "error": type(e).__name__}
        self.trace.add("user_answer", times=times, **result)


def capture(argv: list) -> int:
    ap = argparse.ArgumentParser(prog="live_trace.py capture", allow_abbrev=False, epilog="All other options go to `benchgate run`.")
    ap.add_argument("--trace", required=True, help="file to write; must not exist")
    ap.add_argument("--server", required=True, help="engine, version and flags, as text for the reader; it is published with the trace")
    ap.add_argument("--pages", help="existing folder for the metrics pages as read, named by their SHA-256; labels can hold private text")
    ap.add_argument("--checks", type=int, default=120, help="give up after this many rows (default 120)")
    ap.add_argument("--user-max-tokens", type=int, default=1024, help="length of the second client's answer (default 1024)")
    a, rest = ap.parse_known_args(argv)
    ns = bg.build_parser().parse_args(["run", "--words", "150", "--max-tokens", "64", "--pause", "1", "--repeat", str(a.checks)] + rest)
    named = bg.named_metrics(ns)
    if not (ns.metrics_url or "").strip():
        named = "a trace of the gate needs --metrics-url"
    if isinstance(named, str) or os.path.exists(a.trace):
        print(named if isinstance(named, str) else "the trace file exists; it is not written over", file=sys.stderr)
        return 2
    if a.pages is not None and not os.path.isdir(a.pages):
        print("--pages: there is no such folder", file=sys.stderr)
        return 2
    if os.path.normcase(os.path.realpath(a.trace)) == os.path.normcase(os.path.realpath(ns.out)):
        print("--trace and --out are the same file", file=sys.stderr)
        return 2
    model = re.split(r"[\\/]", ns.model)[-1] if re.match(r"[\\/~.]|[A-Za-z]:", ns.model) else ns.model      # a path is private
    trace = Trace(a.trace, named, a.pages, server=a.server, model=model, benchgate_version=bg.__version__, code_sha256=code_hashes(),
                  utc=bg.dt.datetime.now(bg.dt.timezone.utc).isoformat(), limit=ns.max_foreign_prompt_tokens,
                  settle=ns.settle, second_look=ns.second_look, pause=ns.pause, max_tokens=ns.max_tokens, words=ns.words)
    user = User(ns, trace, a.user_max_tokens)
    ns.log, ns.on_row = trace.add, user.on_row
    code = ns.fn(ns)
    if code == 2:
        return 2
    if code == 130:         # Ctrl+C: the run file may be under another name, or be the one of an earlier run
        trace.file.close()
        print("interrupted: the trace is not finished, so it shows nothing", file=sys.stderr)
        return 130
    if user.thread:
        user.thread.join(660)
    with open(ns.out, "rb") as f:
        trace.add("capture_end", run_sha256=hashlib.sha256(f.read()).hexdigest())
    trace.file.close()
    return check(a.trace, ns.out, a.pages)


def read(path: str) -> tuple:
    """(events, the hash of the last line, problems with the chain of hashes)"""
    events, problems, prev = [], [], "0" * 64
    with open(path, "rb") as f:
        lines = f.read().splitlines()
    for n, line in enumerate(lines, 1):
        events.append(json.loads(line))
        if events[-1]["prev"] != prev:
            problems.append("line %d does not match the hash of the line before it" % n)
        prev = hashlib.sha256(line).hexdigest()
    if not events or events[0]["event"] != "capture_start":
        raise ValueError("no capture_start")
    if events[-1]["event"] != "capture_end":
        problems.append("the trace is cut off: there is no capture_end")
    if any(q["t"] < p["t"] for p, q in zip(events, events[1:])):
        problems.append("the times go backwards")
    return events, prev, problems


def recorded_names(events: list) -> bg.Named:
    return bg.Named(*(tuple(v) if isinstance(v, list) else v for v in (events[0]["named"][k] for k in bg.Named._fields)))


def compare_pages(events: list, folder: str) -> list:
    """Every page in the trace must be in the folder, with its hash and with the recorded numbers."""
    problems = []
    for n, e in enumerate(events, 1):
        if e["event"] == "metrics" and e["readable"]:
            with open(os.path.join(folder, re.sub("[^0-9a-f]", "", e["page_sha256"]) + ".txt"), "rb") as f:
                raw = f.read()
            page = bg.parse_metrics(raw.decode("utf-8", "replace"), e["at"])
            if hashlib.sha256(raw).hexdigest() != e["page_sha256"] or gate_values(page, recorded_names(events)) != e["values"]:
                problems.append("line %d: the saved page does not say what the trace says" % n)
    return problems


def decide_again(events: list) -> list:
    """Give the recorded numbers to this copy of the gate: every decision must come out as recorded, every
    request of the benchmark must follow two looks that let it through, and every row must say what was decided."""
    named = recorded_names(events)
    limit, problems, page, first, refusal, free, status = events[0]["limit"], [], None, None, "", None, None
    for n, e in enumerate(events, 1):
        if e["event"] == "metrics":
            page = {k: math.nan if v is None else v for k, v in e["values"].items()} if e["readable"] else None
            if page == {} and e["names"]:
                page = {"other": 0.0}
            refusal = e["refusal"]
        elif e["event"] == "gate":
            why = bg.busy_reason(page, e["start"], e["own"], limit, e["uncounted"], named)
            why = why and why + refusal
            first, free, status = page, None, "deferred" if why else None
        elif e["event"] == "second_look":
            why = bg.between_looks(page, first or {}, e["start"], e["own"], limit, e["uncounted"], named)
            why = why and why + refusal
            free, status = (None, "deferred") if why or status else (e["row"], None)
        elif e["event"] == "after":
            why = bg.after_reason(lambda: page, e["start"], e["last"], e["own"], limit, 0, e["uncounted"], named,
                                  math.inf if e["unmoved"] is None else e["unmoved"])
            if why and status != "error":
                status = "unverified" if why.startswith(bg.UNVERIFIED) else "contaminated"
        elif e["event"] == "send":
            if e["row"] != free:
                problems.append("line %d: a request without a gate that let it through" % n)
            free, status = None, "ok"
        elif e["event"] == "answer":
            status = "error" if "error" in e else status
        elif e["event"] == "row" and e["status"] != status:
            problems.append("line %d: the row says %s, the decisions say %s" % (n, e["status"], status))
        if e["event"] in ("gate", "second_look", "after") and why != e["reason"]:
            problems.append("line %d: from the recorded numbers the gate decides otherwise: %s" % (n, why))
    return problems


def demonstration(events: list) -> tuple:
    """(what the trace shows about the second client, what is missing for the claim)"""
    answers = [e for e in events if e["event"] == "user_answer"]
    if not answers:
        return [], ["the second client sent nothing, or its answer did not end"]
    user = answers[0]
    sent, end = user["times"].get("sent", user["t"]), user["times"]["end"]
    sends = {e["row"]: e["t"] for e in events if e["event"] == "send"}
    ok = [e["row"] for e in events if e["event"] == "row" and e["status"] == "ok" and e["row"] in sends]
    before = [r for r in ok if sends[r] < sent]
    after = [sends[r] for r in ok if sends[r] > end]
    deferred = [e["t"] for e in events if e["event"] in ("gate", "second_look") and BUSY in (e["reason"] or "") and sent <= e["t"] <= end]
    during = [t for t in sends.values() if sent <= t <= end]
    lines = ["second client: sent at %.2f s, ended at %.2f s (%s)" % (sent, end, user["status"]),
             "while it was open: %d deferral(s), %d benchmark request(s) sent" % (len(deferred), len(during))]
    if deferred:
        lines.append("first deferral %.2f s after it was sent" % (deferred[0] - sent))
    if after:
        lines.append("next result: request sent %.2f s after it ended" % (after[0] - end))
    missing = [text for bad, text in (
        (user["status"] != "ok", "the request of the second client failed"),
        (not before, "no result before it"), (not deferred, "no deferral while it was open"),
        (during, "%d benchmark request(s) were sent while it was open" % len(during)), (not after, "no result after it")) if bad]
    return lines, missing


def settings(start: dict) -> str:
    """What the operator changed about the gate, as text."""
    named, usual, changed = start["named"], bg.build_parser().parse_args(["run", "--base", "", "--model", "", "--out", ""]), []
    if named["running"]:
        changed.append("running and waiting metrics named by the operator (%s)" % ", ".join(named["running"] + named["waiting"]))
    if named["prompt_tokens"] is not None:
        changed.append("prompt token counter named by the operator (%s)" % named["prompt_tokens"] if named["prompt_tokens"] else "no check of the prompt token counter")
    if named["ignored"]:
        changed.append("passed over: %s" % ", ".join(named["ignored"]))
    if start["limit"] > usual.max_foreign_prompt_tokens:
        changed.append("other clients may send %g prompt tokens unnoticed, not %g" % (start["limit"], usual.max_foreign_prompt_tokens))
    if start["second_look"] < usual.second_look:
        changed.append("second look %g s after the first, not %g" % (start["second_look"], usual.second_look))
    if start["settle"] > usual.settle:
        changed.append("settle %g s, not %g" % (start["settle"], usual.settle))
    return "gate settings: " + ("WEAKENED or changed: " + "; ".join(changed) if changed else "as built in")


def check(path: str, run: str | None = None, pages: str | None = None) -> int:
    try:
        events, last, problems = read(path)
        problems += decide_again(events)
        if pages:
            problems += compare_pages(events, pages)
        lines, missing = demonstration(events)
        start, rows = events[0], [e["status"] for e in events if e["event"] == "row"]
        if run:
            with open(run, "rb") as f:
                data = f.read()
            if hashlib.sha256(data).hexdigest() != events[-1].get("run_sha256") or [r["status"] for r in json.loads(data)["runs"]] != rows:
                problems.append("%s is not the run file of this trace" % os.path.basename(run))
        print("server, as the operator described it: %s; model %s; %s" % (start["server"], start["model"], start["utc"]))
        same = start["code_sha256"] == code_hashes()
        print("benchgate %s, %s" % (start["benchgate_version"], "same code as this copy" if same else "OTHER CODE than this copy"))
        print(settings(start))
        synthetic = any(FAKE in e["values"] for e in events if e["event"] == "metrics")
    except OSError as e:
        print("cannot read the file: %s" % e.strerror)
        return 1
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
        print("not a trace of this tool: %s" % type(e).__name__)
        return 1
    print("%d lines, %d rows (%s); SHA-256 of the last line: %s" % (
        len(events), len(rows), ", ".join("%d %s" % (rows.count(s), s) for s in sorted(set(rows))), last))
    for text in lines + ["PROBLEM: " + p for p in problems]:
        print(text)
    if synthetic:
        print("SYNTHETIC: recorded from examples/fake_server.py; no result about any real server")
    else:
        print("The mark of examples/fake_server.py is not in it. This check cannot prove that the server was real.")
    shown = not (problems or missing)
    print("DEFERRAL AND RESUME: %s" % ("shown" if shown else "NOT SHOWN" + (": " + "; ".join(missing) if missing else "")))
    return (3 if synthetic else 0) if shown else 1


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["capture"]:
        return capture(argv[1:])
    ap = argparse.ArgumentParser(prog="live_trace.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("capture", help="record a run; see `capture --help`")
    c = sub.add_parser("check", help="check a trace offline")
    c.add_argument("trace")
    c.add_argument("--run", help="the output file of the same run")
    c.add_argument("--pages", help="the folder with the metrics pages of the same run")
    ns = ap.parse_args(argv)
    return check(ns.trace, ns.run, ns.pages)


if __name__ == "__main__":
    sys.exit(main())
