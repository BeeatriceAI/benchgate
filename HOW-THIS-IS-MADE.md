# How this is made

The code, the tests and these pages are written by AI coding agents (Anthropic's Claude), directed by the owner of the repository, who is one person. Every change comes as a pull request. CI runs the tests on Linux and Windows. A second agent session that did not write a change reviews it and tries to break it. Its attacks are kept as tests, for example `tests/test_review.py`. Each pull request says whether it had such a review. Since 2026-12-27, new sentences that tell the story on these pages are worded by a different model, not one from Anthropic, that runs on the owner's own machine. They are then checked against the facts. No person outside the project has reviewed the code. This is said because it is true, not as a claim about quality: read the code and run the tests.

No part of this was copied from other projects.
