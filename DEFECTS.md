# Defects found and fixed

Real defects of this repository, each with the commit that fixed it and the test that watches for it. The first commit is from 2026-12-04. All of these were found in our own reviews and testing and fixed on 2026-12-22, 23 or 27; none came from a user report. Rows marked "review" are gaps that a second review found in an earlier fix before that fix was merged; the gap itself can be older than that fix.

| Id | What went wrong | Fix commit | Regression test |
|---|---|---|---|
| unknown-metrics-look-idle | A metrics page without the running or waiting numbers looked idle, so a request was sent to a server that could be busy. | `9d33fe7` | `test_regressions.T.test_unknown_or_partial_metric_names_are_refused` |
| nan-looks-idle | `NaN` as the number of running requests looked idle. | `9d33fe7` | `test_regressions.T.test_nan_is_not_idle` |
| skipped-metric-lines | A metric line with a timestamp, or with `}` inside a label value, was skipped, so its running requests were not seen. | `9d33fe7` | `test_regressions.T.test_the_value_of_a_line_with_timestamp_or_brace_in_label_is_read` |
| no-token-check-after-failed-read | If the first metrics read failed, the check for other clients' tokens was off for the whole run. | `9d33fe7` | `test_regressions.T.test_first_metrics_read_failing_does_not_switch_off_the_foreign_token_check` |
| empty-answer-saved-as-ok | An error event in the stream, or a stream without content, was saved as `ok`. | `9d33fe7` | `test_regressions.T.test_error_event_and_empty_stream_are_errors` |
| cut-connection-loses-rows | A connection cut inside a chunk of the response stopped the program, and the rows already measured were lost. | `9d33fe7` | `test_regressions.T.test_cut_connection_keeps_the_other_rows` |
| null-delta-loses-rows | An event with `"delta": null` stopped the program in the same way. | `9d33fe7` | `test_regressions.T.test_an_event_with_a_null_delta_does_not_stop_the_program` |
| busy-after-request-not-seen | The first version of the check after a request looked only at token counts, not at requests still running or waiting. (review) | `201afc1` | `test_regressions.T.test_users_still_running_after_a_request_mark_it_contaminated` |
| restart-switches-check-off | After an engine restart the token counter was lower than the start value, so other clients' tokens were no longer noticed. | `201afc1` | `test_regressions.T.test_engine_restart_does_not_switch_off_the_token_check` |
| lost-token-counter | A token counter that disappeared, or became `NaN`, during a request counted as clean. (review) | `201afc1` | `test_regressions.T.test_token_counter_that_disappears_or_is_not_a_number_is_not_clean` |
| counters-store-nothing | `counters` on a page without a known counter stored an empty row and exited 0. | `5661856` | `test_regressions.Cycle2.test_a_page_with_no_known_counter_records_nothing_and_fails` |
| counters-miss-llama-cpp | `counters` did not read the llama.cpp token counters, although the busy gate already knew that engine. | `5661856` | `test_regressions.Cycle2.test_llama_cpp_counters_are_recorded_and_reported` |
| missing-shown-as-zero | `counters --report` printed 0 for a value that the server had not published. | `5661856` | `test_regressions.Cycle2.test_a_missing_counter_is_not_measured_not_zero` |
| early-end-saved-as-ok | An answer that was cut off between two events was saved as `ok`. Found while writing the test for cut-connection-loses-rows. | `bac012f` | `test_regressions.T.test_an_answer_without_any_sign_of_its_end_is_an_error` |
| odd-event-loses-rows | An event such as `data: null` or `"choices": [null]` stopped the program, and the rows already measured were lost. Same kind as null-delta-loses-rows, which had been fixed for one shape only. | `e072021` | `test_regressions.T.test_an_event_of_an_unexpected_shape_does_not_stop_the_program` |
| own-tokens-blamed-on-others | After a request that failed, our own prompt tokens were reported as sent by other clients. | `fce647c` | `test_regressions.T.test_tokens_that_may_be_our_own_are_not_blamed_on_other_clients` |
| guard-skips-pull-requests | The commit e-mail check in CI passed a pull request without looking at its commits: there is no local branch there, and only branches and tags were checked. | `c428f2f` | `test_commit_email_check.Guard.test_a_commit_that_is_on_no_local_branch_is_checked` |
| key-in-error-text | If a server repeated the access key in an error event, the key was saved in the output file. | `1782732` | `test_regressions.T.test_prompt_answer_and_key_are_not_in_the_output` |
| hook-skips-without-python | The pre-push hook let a push through without any check when it found no Python. | `1782732` | `test_commit_email_check.RealPush.test_the_hook_stops_the_push_if_it_finds_no_python` |
| key-in-other-errors | The first fix for key-in-error-text covered only error events: the key was still saved if it ended in a line break or if a server put it in the status line. (review) | `d2abd8e` | `test_regressions.T.test_the_key_is_in_no_saved_error` |
| key-in-a-warning | A refused request was left open. With warnings switched on, newer Python versions then print it with the server's text, which can hold the key. | `18baf65` | `test_regressions.T.test_a_refused_request_is_closed` |
| hook-takes-a-placeholder | If `python3` was only a placeholder that prints a hint, as Windows can have, the hook used it and refused every push, although `python` worked. | `323cdbc` | `test_commit_email_check.RealPush.test_a_python3_that_only_prints_a_hint_is_passed_over` |
| hook-trusts-exit-code-0 | The fix for hook-takes-a-placeholder took any program that ended with exit code 0 for Python, so a placeholder like that let the push through unchecked. (review) | `9c93cf5` | `test_commit_email_check.RealPush.test_a_hint_that_reports_success_is_not_taken_for_python` |
| hook-bad-object | If somebody else had pushed first, the hook stopped with `bad object` instead of git's own advice to fetch. | `323cdbc` | `test_commit_email_check.RealPush.test_if_somebody_else_pushed_first_git_says_so` |
| hook-skips-the-tagger | The hook let an annotated tag through whose tagger address is not a noreply address; only the check in CI looked at taggers. | `323cdbc` | `test_commit_email_check.RealPush.test_the_hook_checks_the_tagger_of_a_pushed_tag` |
| key-file-byte-order-mark | A key file that starts with a byte order mark, as some Windows editors write it, was refused with a message about a line break. | `9999211` | `test_regressions.T.test_a_key_file_with_a_byte_order_mark_works` |
| key-file-utf-16 | A key file saved as UTF-16 or UTF-32 ended in a Python traceback instead of a message. | `841fc09` | `test_regressions.T.test_a_key_file_in_utf_16_is_refused_without_a_traceback` |
| empty-option-runs-ungated | An empty `--metrics-url` (a shell variable that was not set) ran the benchmark with the gate off. | `19b3763` | `test_regressions.T.test_an_empty_metrics_url_does_not_switch_the_gate_off` |
| key-file-cannot-be-opened | A key file that is missing or cannot be opened ended in a Python traceback. | `19b3763` | `test_regressions.T.test_a_key_file_that_cannot_be_opened_is_refused_without_a_traceback` |
| cut-off-snapshot-line | One cut-off line in a counters snapshot file ended the report in a traceback. | `47fb6ad` | `test_regressions.Cycle8.test_a_cut_off_line_is_named_and_the_rest_is_reported` |
| no-token-counter-not-said | A page without the prompt token counter (renamed, for example) switched off the check for other clients' tokens, and nothing said so. | `f370412` | `test_blind_spots.Blind.test_a_page_without_the_prompt_token_counter_is_refused` |
| late-token-counter | If the token counter appeared on the page only after the first check, it was not checked for the rest of the run. | `f370412` | `test_blind_spots.Blind.test_a_token_counter_that_appears_later_gives_a_new_start_value` |
| swapped-requests-not-seen | Requests in another state than running or waiting (`vllm:num_requests_swapped` up to vLLM 0.9.0) were not seen. | `f370412` | `test_blind_spots.Blind.test_requests_in_a_state_without_a_name_of_its_own_are_seen` |
| second-engine-not-seen | With the metrics of two engines on one page only the first was read, so a busy second one looked idle. | `f370412` | `test_blind_spots.Blind.test_two_engines_on_one_page_are_refused_until_one_is_named` |
| unreadable-label-set | A line for one label set that could not be read was skipped, so its running requests were missing from the sum. | `f370412` | `test_blind_spots.Blind.test_a_label_set_that_cannot_be_read_does_not_count_as_zero` |
| negative-label-set | A label set with a negative value cancelled the running requests of another one. | `f370412` | `test_blind_spots.Blind.test_a_negative_label_set_does_not_cancel_a_busy_one` |
| deferral-without-a-pause | After a deferral the next check followed at once: on a busy server all repeats were used up in an instant. | `f370412` | `test_blind_spots.Blind.test_a_deferred_row_waits_before_the_next_check` |
| lagging-gauge | A gauge that lags behind the work was read once: a user who had just started was not seen. (review) | `d3357b0` | `test_review.Review.test_a_user_who_shows_only_in_the_second_look_is_seen` |
| frozen-page | A page that never changes, from a cache for example, was trusted for the whole run. (review) | `d3357b0` | `test_review.Review.test_a_frozen_page_is_noticed_after_one_request_and_ends_the_run` |
| page-without-end | A page that came in small pieces was read for as long as it lasted. (review) | `d3357b0` | `test_review.Review.test_a_page_that_never_ends_is_given_up` |
| cut-page | A page that was cut off, with code 206 or without a length, was read as if it were whole. (review) | `d3357b0` | `test_review.Review.test_a_page_that_was_cut_short_is_refused` |
| old-sample | The timestamp of a sample was not looked at, so numbers hours old counted as now. (review) | `d3357b0` | `test_review.Review.test_an_old_sample_does_not_count` |
| other-names | Names in capital letters or with other words (`ongoing`, `tgi_queue_size`) were not taken for requests. (review) | `d3357b0` | `test_review.Review.test_requests_under_other_names_are_seen` |
| restart-in-the-second-look | If the engine restarted between the two looks, other clients' tokens were not noticed for the rest of the run. (review) | `9fa9cce` | `test_review.Review.test_a_restart_at_any_read_does_not_switch_the_token_check_off` |
| restart-without-a-counter | The same if the first page after a restart had no token counter yet. (review) | `9fa9cce` | `test_review.Review.test_a_restart_with_a_page_that_has_no_counter_yet` |
| counter-in-steps | llama.cpp shows its token counter with six digits, so from some millions on a live page could be taken for a frozen one, and the run ended. (review) | `9fa9cce` | `test_review.Review.test_a_counter_shown_in_steps_is_not_taken_for_a_frozen_one` |
| failed-answer-not-checked | After a failed answer the page was not checked, so on a frozen page every request went out. (review) | `9fa9cce` | `test_review.Review.test_a_failed_answer_does_not_let_a_frozen_page_pass` |
| unwritable-output-loses-rows | An output file that cannot be written (in a folder that does not exist, for example) was noticed only at the end: every request had been sent, and the results ended in a traceback. | `7b419ee` | `test_regressions.T.test_an_output_file_that_cannot_be_written_is_refused_before_anything_is_sent` |
| negative-pause-loses-rows | `--pause -1` was refused by Python only after the first request had been sent: a traceback, and nothing was saved. | `7b419ee` | `test_regressions.T.test_a_pause_that_cannot_be_slept_is_refused_before_anything_is_sent` |
| ctrl-c-loses-rows | Ctrl+C during a run ended the program without saving the rows that were already measured. | `7b419ee` | `test_regressions.T.test_ctrl_c_keeps_the_rows_that_were_measured` |
| interrupted-run-overwrites | The fix above wrote the interrupted run over the file of an earlier run: the same command again, stopped early, replaced good rows by none. (review) | `860bfb8` | `test_regressions.T.test_ctrl_c_does_not_write_over_an_earlier_result` |
| interrupted-capture-looks-finished | After the same fix, Ctrl+C did not end `live_trace.py capture`: it waited for the second client, up to 11 minutes, and closed the trace with the hash of whatever stood in the run file. (review) | `860bfb8` | `test_live_trace.Capture.test_ctrl_c_ends_the_capture_and_leaves_no_finished_trace` |

One more defect is not in the table, because it is a file mode and not a text: `tools/hooks/pre-push` was not marked as executable, so on Linux git ignored the hook after the `cp` in the README and pushed without a check (macOS not tried). Found on 2026-12-22 by the first test that makes a real `git push`; the three tests `test_the_hook_...` in `tests/test_commit_email_check.py` fail on Linux without the mode.

Check it yourself:

```
python tools/revert_check.py             # undo each fix in a temporary copy
python tools/revert_check.py --history   # use the file from git before and at each fix commit
```

For every row the named test has to fail without the fix, with the expected message, and pass with it. The test suite runs the first command; CI also runs the second. The undone passages are in `tests/defects.json`; they bring the old behaviour back, but are not always the old code word for word. The second command uses the real old file.

What this does not show: that the list is complete, that a defect cannot come back in a form the test does not cover, or that there are no others.
