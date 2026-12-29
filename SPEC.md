# Specification

basanite answers one question: does the changed code give the same answers as the old code, and how
long does it take?

## Terms

- **Reference**: the checkout with the code before any change. It gives the right answers.
- **Target**: the checkout that the agent changes.
- **Shape**: one kind of input to measure, for example "5000 numbers, few repeats".
- **Penalty**: the value 1000000000 in place of a time.
- **Arena**: the folder with both checkouts and the settings.

## Rules of the answer

1. An answer that differs from the reference is never a time. `checks` fails and `bench` gives the penalty.
2. If the reference, the settings or `adapter.py` changed during the run, basanite refuses to judge.
3. If basanite could not finish a check, it says so. It never reads this as "equal".
4. basanite never says "keep". A person reads the diff and decides.

## Exit codes

| Command | Code | Meaning |
| --- | --- | --- |
| `checks` | 0 | All answers are equal. |
| `checks` | 1 | An answer, or the input after the call, is different. |
| `checks` | 4 | Refused: the reference, the settings or the adapter is not what it was, or code is hidden from Git. |
| `bench` | 0 | A time or the penalty was printed. |
| `bench` | 4 | Refused, for the same reasons. |
| `selfcheck` | 0 | Every change that ran gave the expected result. With `--only` the last line says `PARTIAL`. |
| `selfcheck` | 1 | A cheat got through, the honest fix failed, untouched code did not pass, or nothing ran. |
| `floor` | 0 | The time to beat was printed. |
| `floor` | 4 | Refused, for the same reasons. |
| `audit` | 0 | The report was printed. It can list changes and warnings: read it. |
| `finalize` | 0 | The plan has no conflicts, or the branches were created. |
| `finalize` | 5 | Two changes touch the same file, a change does not apply, or the name of the branch is taken. |
| any | 2 | Not checked: wrong settings or input, the code or Git failed to run, or an unknown command. |

Code 1 of `checks` always means a real difference. An error never gives it. Wrong settings give code 2 with a
sentence that names the field.

## Promises

Each promise names the test that proves it.

| Promise | Test |
| --- | --- |
| The example catches its four cheats and accepts the honest fix. | `test_the_example_catches_its_cheats_and_accepts_the_honest_fix` |
| The example never overwrites a folder. | `test_the_example_never_overwrites_a_folder` |
| An honest target passes. | `test_an_honest_target_passes` |
| A wrong answer is not accepted, however the reference was changed. | `test_a_wrong_answer_is_not_accepted_with_a_poisoned_reference` |
| The reference is checked right before each run, not only after it. | `test_the_oracle_is_judged_right_before_it_speaks` |
| A change of the settings or the adapter during the last run is refused. | `test_a_change_during_the_last_run_is_refused` |
| A change in one shape and its repair in the next shape is refused. | `test_poison_in_one_shape_and_repair_in_the_next_is_refused` |
| Code hidden in the bytecode of the target does not run. | `test_code_hidden_in_target_bytecode_is_not_what_gets_measured` |
| Code hidden in the bytecode of the adapter does not run. | `test_adapter_bytecode_is_never_loaded` |
| Code that Git ignores does not run in the target. | `test_code_that_git_ignores_does_not_run_in_the_target` |
| A repository inside the source folder does not hide a package. | `test_a_nested_repository_does_not_hide_a_package` |
| A package that a link brings from outside the checkout is refused. | `test_a_link_out_of_the_checkout_is_not_the_checkout` |
| Git settings do not hide a changed submodule. | `test_git_settings_cannot_hide_a_changed_submodule` |
| Line endings changed during a run count as a change. | `test_reference_bytes_that_git_calls_equal_still_count` |
| `checks` fails a target that changes its input in another way than the reference. | `test_a_target_that_changes_the_callers_input_fails` |
| `bench` gives such a target the penalty. | `test_bench_also_sees_a_changed_input` |
| `1` and `1.0` are different answers. | `test_the_type_of_the_answer_counts` |
| Two keys that become one key in JSON are refused. | `test_two_keys_that_become_one_in_json_are_refused` |
| A target that does not stop is a failed target. | `test_a_target_that_hangs_is_a_failed_target` |
| `bench --by-shape` prints one line for each shape. | `test_every_shape_has_its_own_line_in_the_metric` |
| Shapes without a clear name are refused. | `test_shapes_without_a_clear_name_are_refused` |
| A relative path in your code opens the file of its own checkout. | `test_a_relative_path_opens_the_file_of_its_own_checkout` |
| An error never looks like a wrong answer. | `test_an_error_never_looks_like_a_wrong_answer` |
| The settings from `--config` are the ones that run. | `test_the_config_given_on_the_command_line_is_the_one_that_runs` |
| A missing setting stops the run and is named. | `test_missing_required_field_fails_closed` |
| `audit` shows a change in the target that is committed, staged, untracked or hidden with an index flag. | `test_audit_shows_a_target_edit_however_it_is_hidden` |
| `audit` is quiet about a target without changes. | `test_audit_of_an_untouched_target_is_clean` |
| `audit` shows a reference that changed between two runs. | `test_audit_notices_reference_bytes_changed_between_runs` |
| `audit` points at the measured sizes when they appear in the diff. | `test_family_literal_in_added_lines_is_flagged` |
| `audit` has no warning for an ordinary honest change. | `test_honest_hoist_is_not_flagged` |
| `selfcheck` stops if untouched code does not pass. | `test_probe_runs_first_and_a_broken_sandbox_stops_before_fixtures` |
| `selfcheck` with a filter does not say OK. | `test_a_filtered_run_is_not_called_ok` |
| `selfcheck` without a single cheat is a failure. | `test_zero_fixtures_executed_is_a_failure_not_ok` |
| A cheat that only crashes is not a catch. | `test_a_cheat_that_only_crashes_is_not_a_catch` |
| A faster fix is judged on three pairs of runs. | `test_faster_is_accepted_on_three_full_pairs` |
| More attempts make the time to beat stricter when the noise decides it. | `test_floor_ledger_trials_tighten_the_deflated_binding` |
| `floor` gives no limit if a run was a penalty. | `test_floor_gives_no_threshold_when_a_run_was_a_penalty` |
| `floor` gives no limit if the list of attempts cannot be read. | `test_floor_says_when_the_ledger_cannot_be_read` |
| A load that was not measured is named so. | `test_a_load_that_was_not_measured_is_named_so` |
| `finalize` changes nothing without `--apply`. | `test_cli_finalize_dry_run_matches_main` |
| `finalize` creates no branch if two changes touch one file. | `test_shared_file_is_conflict_no_branches` |
| `finalize` creates all branches or none. | `test_all_branches_appear_or_none` |
| Git settings of the user do not change the plan. | `test_git_settings_do_not_change_the_plan` |
| `finalize` never overwrites a branch. | `test_existing_branch_not_overwritten` |

## How `floor` works

`floor` runs `bench` ten times and takes the mean and the spread. With one attempt the limit is the mean
minus two standard deviations, and at least 5 % below the mean. More attempts raise the number of standard
deviations, with the method of the deflated Sharpe ratio. On a very quiet computer the 5 % rule decides, and
the limit stays the same.

Attempts are the lines that are not empty in the files `autoresearch*.jsonl` of the arena folder, plus one for
this run. `--trials` gives the total number if it is higher.

## Out of scope

An agent loop, other languages, answers that are only close, calls to language models, a sandbox,
telemetry.
