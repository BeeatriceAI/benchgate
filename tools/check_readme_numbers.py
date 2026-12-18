"""Assert that the fixture numbers quoted in README.md match results/FIXTURE-idle-run.json.
Run: python -I -B tools/check_readme_numbers.py   (exit 0 = match)"""
import json, os, sys
root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
readme = open(os.path.join(root, "README.md"), encoding="utf-8").read()
run = json.load(open(os.path.join(root, "results", "FIXTURE-idle-run.json")))["runs"][0]
csv = open(os.path.join(root, "results", "FIXTURE-idle-run.csv")).read()
want = ["%d prompt tokens" % run["prompt_tokens"], "%d completion tokens" % run["completion_tokens"],
        "TTFT %.3f s" % run["ttft_s"], "%.2f decode tokens/s" % run["decode_tokens_per_s"],
        "%.3f s end to end" % run["e2e_s"],
        "fake-model,150,%d,%d,%.3f,%.2f,%.3f,%s" % (run["prompt_tokens"], run["completion_tokens"], run["ttft_s"],
            run["decode_tokens_per_s"], run["e2e_s"], run["utc"])]
bad = [w for w in want if w not in readme]
if "fake-model,150,%d,%d" % (run["prompt_tokens"], run["completion_tokens"]) not in csv:
    bad.append("csv mismatch")
if "pending real run" in readme: bad.append("stale text")
print("MISMATCH: %s" % bad if bad else "README numbers match fixture (%d checks)" % len(want))
sys.exit(1 if bad else 0)
