# Contributing

```
git clone https://github.com/BeeatriceAI/benchgate && cd benchgate
python -m unittest discover -s tests
```

- Python 3.9 or newer. No runtime dependencies: standard library only.
- A bug fix comes with a test that fails without the fix, and a row in `tests/defects.json` and DEFECTS.md.
- The `console` blocks in the README are run by `tests/test_readme.py`. If you change an output, change the README too.
- Commit with a GitHub noreply address; CI checks it (`tools/commit_email_check.py`).
- No real tokens, names, hostnames or private paths in code, tests or issues.
- Contributions are licensed under Apache-2.0.
