# Corrections

This page lists statements that this repository published and that were wrong, or that a reader cannot check and that we therefore withdrew. Each row gives what was said, where, from when to when, and what is true. Defects in the code are in DEFECTS.md, not here.

| Id | What was said | Where | From | Until | What is true |
|---|---|---|---|---|---|
| refuses-while-users-are-on | "refuses to run while real users are on the server" | `README.md` | 2026-12-04 (`36ffa5a`) | 2026-12-22 (`201afc1`) | The tool cannot see users. It goes by the server's metrics page, and sends nothing while that page shows other requests or cannot be read. Until 2026-12-22 a page without vLLM's metric names was read as idle; the README said so from 2026-12-16. More pages that only looked idle were found and fixed until 2026-12-27 (DEFECTS.md). A user whom the page does not show is still not seen; the README lists these cases. |
| refuses-in-the-help-text | "REFUSES to run while real users are on the server" | `benchgate.py` | 2026-12-04 (`36ffa5a`) | 2026-12-27 (`da9be6c`) | As in the row above. This was the first line of `--help`. Release 0.2.0 still prints it. |
| defers-in-the-package-description | "defers while real users are active" | `pyproject.toml` | 2026-12-22 (`9d33fe7`) | 2026-12-27 (`da9be6c`) | As in the first row. The description now says that nothing is sent if the server's metrics page shows other requests or is unreadable. |
| key-never-printed | "never printed" | `README.md` | 2026-12-04 (`36ffa5a`) | 2026-12-23 (`d2abd8e`) | Until 2026-12-23 the access key could be written into the output file as part of an error text, when a server repeated it or when `BENCHGATE_KEY` ended in a line break, and Python could print it in a warning (DEFECTS.md: key-in-error-text, key-in-other-errors, key-in-a-warning). Release 0.2.0 still does this. An encoded, shortened or altered copy of the key in an error text is still not removed. |
| wrong-reason-in-the-table | "same reason as above" | `README.md` | 2026-12-27 (`9ad1ad4`) | 2026-12-27 (`cb9a149`) | In the table of metrics pages this stood for a page with vLLM names on which running or waiting is missing, and the row above it was the one for requests in another state, so it pointed to `vllm:num_requests_swapped is 2 (fail closed)`. The tool's reason for that page is `no running and waiting metrics of a known engine (vllm, llama.cpp) on the page; name yours with --running-metric (fail closed)`. The table is now FAIL-CLOSED.md. |
| a-human-reviews-the-release | "A human reviews the release before it is published." | `HOW-THIS-IS-MADE.md` | 2026-12-04 (`36ffa5a`) | 2026-12-27 (`cb9a149`) | Withdrawn, because a reader cannot check it: the repository holds no record of such a review, for release 0.2.0 or for any change. What is on record is in HOW-THIS-IS-MADE.md: tests in CI, and for some pull requests a review by a second agent session. |
| prefill-cost-is-real | "so prefill cost is real" | `README.md` | 2026-12-04 (`36ffa5a`) | 2026-12-27 (`585e713`) | The prompt has a random number near its start, and a test holds that. That the measured time then holds the full prefill cost was never checked on a real server. |
| ran-in-a-private-home-lab | "First public packaging of code that ran in a private home lab." | `CHANGELOG.md` | 2026-12-04 (`36ffa5a`) | 2026-12-27 (`585e713`) | What ran there was an earlier private script. The code in this repository was rewritten from it and has never been run against a real server. See "The removed files of 2026-12-03" below. |
| its-only-distinction | "Its only distinction is the shared-server etiquette" | `README.md` | 2026-12-04 (`36ffa5a`) | 2026-12-27 (`cb9a149`) | Withdrawn, with the comparison it stood in. We never ran the four tools named there, and we did not look at every other tool, so we cannot say what only benchgate does. |

Check it yourself: `python -m unittest discover -s tests -p test_docs.py`. For every row it takes the file from git at the two commits named, and requires the words to be in the file at the first commit and just before the second, to be gone at the second, and to be absent today. The dates must be those of the commits. Without the git history (a downloaded archive) that part is skipped, and the test says so.

What this does not show: that the list is complete. It holds what we found.

## The removed files of 2026-12-03

The folder `data/` stood in the repository from 2026-12-04 to 2026-12-27 and is in the tag v0.2.0. Its files come from an earlier private script that was run on a real server on 2026-12-03. They are not benchgate output. We removed them because nobody can recount them with the code in this repository.

One of the files, `bench-raw-attempt1-selfgate-false-positive.json`, is a failed attempt, and until 2026-12-27 no page here said so. It has 12 rows: 2 are `ok`, and 10 are `deferred: consumer active`. The prompt token count that the script read rose from 627 to 3251 between them. That is 2624, the sum of the prompt tokens of its own two requests (274 and 2350). So the script had deferred because of its own traffic.

To see it, in a clone with tags: `git show v0.2.0:data/bench-raw-attempt1-selfgate-false-positive.json`

benchgate subtracts its own prompt tokens before it compares. Tests hold that on the fake server only.
