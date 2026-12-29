# Security

basanite judges code that you do not trust to be right. It is not a wall against code that wants to
harm you. This page says what it touches and what gets past it.

## The code of the agent runs with your rights

basanite starts the changed code as a normal process on your computer. That code can read your files,
use the network, change `.git`, change basanite itself or leave a program running. If you do not
trust the agent that far, run the whole arena in a container or a virtual machine without your keys.

## What basanite does

- It starts the Python from `basanite.json` and `git`. Each run of the changed code has a time limit. Your
  `adapter.py` also makes the inputs inside basanite itself, and that part has no limit.
- It deletes `__pycache__` folders in the source folders of `target/` and `reference/`, because code
  hidden in them does not show in a diff.
- `selfcheck` works on copies in a temporary folder. A cheat that attacks `reference/` changes the real
  one, and `selfcheck` puts it back with `git checkout`.
- `finalize --apply` creates local branches. It does not push.
- basanite itself opens no network connection and sends no data. Your code and Git do what they always do.

## What it does not see

- **Other inputs.** `checks: OK` is about the inputs that your `adapter.py` makes, and no others.
- **A second call.** Each input is used once. A cache that is wrong on the second call with a changed
  list gets through.
- **Code that knows it is measured.** It can act differently in a test. `audit post` points at common
  signs, for example `sys.argv` and `inspect`, but it cannot find them all.
- **Work saved on disk.** Code can compute something once, save it and look fast later. `audit post`
  lists new files, unless `.gitignore` hides them.
- **An `adapter.py` changed by an earlier run.** The next run trusts it. Compare `audit pre` with
  `audit post`.
- **Differences that JSON does not have.** A tuple equals a list, the key `1` equals the key `"1"`, and
  `NaN` equals `NaN`. If this matters to you, let `compute` in `adapter.py` return text.
- **Line endings changed in `reference/` before a run.** Git calls such a file unchanged, so `checks`
  accepts it. `audit post` shows it if you ran `audit pre` before the change.
- **A program left running.** It can slow down the next measurements.

The measured time includes the start of Python. If your code needs less time than that, use larger inputs.

`bench` ends with exit code 0 after a penalty, because the penalty is the measured value. Use `checks`
in scripts and CI.

## Report a problem

If basanite accepts a wrong answer and this page does not name the reason, open an issue with an arena
that shows it. Remove private code and names first.

If the problem lets someone do more than the code of the agent already can, report it in private: on
GitHub open the **Security** tab of the repository and select **Report a vulnerability**.

One person maintains this project, so there is no promised response time. Only the latest version gets
fixes.
