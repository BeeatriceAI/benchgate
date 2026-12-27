# How this is made

The code, the tests and these pages are written by AI coding agents (Anthropic's Claude). One person, the owner of the repository, directs them. No person outside the project has reviewed the code.

**Changes.** Since 2026-12-22 every change to the main branch has come as a pull request. Six earlier commits, from 2026-12-04 to 2026-12-18, were made directly on the main branch. `git log --first-parent --format="%h %cs %s" main` lists both kinds. CI runs the tests on every pull request, on Linux and Windows.

**Reviews.** A second agent session, which did not write the change, reviews some of the changes and tries to break them. Not all of them.

- A review is on record for the pull requests 2, 4, 6, 9, 10, 15, 16 and 17. The record is in the description of that pull request, in the description of a later one (5 for 4, and 8 for 6), or in the rows marked "review" in DEFECTS.md.
- For 1, 3, 5, 7, 8, 11, 12, 13, 14 and 18 there is no review on record.
- GitHub's own review function was not used for any of them.
- The attacks of one review are kept as tests in `tests/test_review.py`.

**Words.** Since 2026-12-27, new sentences that tell the story on these pages are worded by a different model, not one from Anthropic, that runs on the owner's own machine. They are then checked against the facts.

This is said because it is true, not as a claim about quality: read the code and run the tests.

No part of this was copied from other projects.
