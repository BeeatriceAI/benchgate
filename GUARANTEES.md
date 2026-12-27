# What the code promises, and the test for each promise

All of this is tested against small fake servers. There is no result from a real server yet; the README says so too, and lists what the gate cannot see.

Check it yourself: `python -m unittest discover -s tests -p test_guarantees.py`. For every row it takes the guarantee out of the code in a temporary copy and requires the named test to fail, with the expected message; with the unchanged code the test has to pass. The passages it changes are in `tests/guarantees.json`.

| Id | Guarantee | Test |
|---|---|---|
| busy-server | Nothing is sent if the check just before finds requests running or waiting. | `test_regressions.T.test_a_busy_server_gets_no_request` |
| unreadable-metrics | Nothing is sent if the metrics page is an error page or empty. | `test_regressions.T.test_error_page_and_empty_page_are_refused` |
| unknown-metrics | Nothing is sent if the running or waiting number is missing or has an unknown name. | `test_regressions.T.test_unknown_or_partial_metric_names_are_refused` |
| not-a-number | Nothing is sent if the running number is `NaN`. | `test_regressions.T.test_nan_is_not_idle` |
| others-before | Nothing more is sent once other clients' prompt tokens have grown past the threshold. | `test_regressions.T.test_first_metrics_read_failing_does_not_switch_off_the_foreign_token_check` |
| others-during | A result is not counted if other clients' tokens grew past the threshold during the request. | `test_regressions.T.test_users_arriving_during_a_request_mark_it_contaminated` |
| others-after | A result is not counted if requests are running or waiting after it. | `test_regressions.T.test_users_still_running_after_a_request_mark_it_contaminated` |
| restart | A result is not counted if the token counter fell during the request (engine restart). | `test_regressions.T.test_engine_restart_does_not_switch_off_the_token_check` |
| metrics-lost | A result is not counted if the metrics page is gone after the request. | `test_regressions.T.test_metrics_lost_during_a_request_do_not_count_as_a_clean_result` |
| unfinished-answer | An answer without any sign that it is complete is an error, not a result. | `test_regressions.T.test_an_answer_without_any_sign_of_its_end_is_an_error` |
| only-results-in-the-table | `summarize` prints only rows with status `ok`. | `test_regressions.Cycle2.test_summarize_prints_only_results` |
| ungated-is-said | A run without a metrics URL is marked `gated: false`. | `test_regressions.T.test_without_a_metrics_url_the_output_says_ungated` |
| fresh-prompt | Every prompt has a random number of nine digits near its start, so a prefix cache cannot hold the rest of it. | `test_benchgate.T.test_prompts_defeat_cache` |
| no-text-kept | The output file holds neither the prompt nor the answer. | `test_regressions.T.test_prompt_answer_and_key_are_not_in_the_output` |
| no-key-kept | The key is not written or printed. In an error message it is replaced where it appears word for word, also with backslashes before its quotes, slashes or backslashes. | `test_regressions.T.test_the_key_is_in_no_saved_error` |
| not-measured | A counter that the server did not publish is shown as `not measured`, never as 0. | `test_regressions.Cycle2.test_a_missing_counter_is_not_measured_not_zero` |
| token-counter-needed | Nothing is sent if the prompt token counter is missing, unless the operator gives that check up. | `test_blind_spots.Blind.test_a_page_without_the_prompt_token_counter_is_refused` |
| other-states | Nothing is sent if a gauge that benchgate does not know, but that by its name counts requests, is not 0. | `test_blind_spots.Blind.test_requests_in_a_state_without_a_name_of_its_own_are_seen` |
| two-engines | Nothing is sent if the page has the metrics of two known engines and the operator named neither. | `test_blind_spots.Blind.test_two_engines_on_one_page_are_refused_until_one_is_named` |
| whole-sum | Nothing is sent if one label set of the running or waiting number cannot be read. | `test_blind_spots.Blind.test_a_label_set_that_cannot_be_read_does_not_count_as_zero` |
| second-look | Nothing is sent if a second look at the page, `--second-look` seconds after the first, finds requests. | `test_review.Review.test_a_user_who_shows_only_in_the_second_look_is_seen` |
| live-page | If the prompt token counter does not move after our own request, that result is not counted; the run ends once our tokens must have shown. | `test_review.Review.test_a_frozen_page_is_noticed_after_one_request_and_ends_the_run` |
| whole-page | Nothing is sent on a page that is cut short, or whose end cannot be known. | `test_review.Review.test_a_page_that_was_cut_short_is_refused` |
| failed-answer | If our request failed and the prompt token counter did not move, the run ends. | `test_review.Review.test_a_failed_answer_does_not_let_a_frozen_page_pass` |

Not in the table: that a gauge of the server is up to date, that the measured times are right (no reference to compare with), and behaviour with a live vLLM or llama.cpp server. An error message is kept (200 characters, with our own words); if a server repeats the prompt there, that part is kept too. An encoded, shortened or altered copy of the key also stays. Read the error rows before you share a file.
