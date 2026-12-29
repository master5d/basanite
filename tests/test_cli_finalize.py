"""Exercise finalize through the public module entry point.

Compare exit codes and output with a direct call, and verify that a
misspelled subcommand never creates a branch.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
from basanite.finalize import main                                      # noqa: E402


def _git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _commit(repo, files: dict, msg: str) -> str:
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    """Start with a.py and b.py, then commit one change to a.py on exp-a."""
    r = tmp_path / "polygon"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.invalid")
    _git(r, "config", "user.name", "basanite-test")
    _git(r, "config", "commit.gpgsign", "false")
    _commit(r, {"a.py": "A = 1\n", "b.py": "B = 1\n"}, "base")
    _git(r, "checkout", "-q", "-b", "exp-a")
    _commit(r, {"a.py": "A = 2\n"}, "exp: speed up a")
    _git(r, "checkout", "-q", "main")
    return r


def _branches(repo):
    return set(_git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/").split())


def _cli(*args):
    # Run from the package's parent directory so Python can import it.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, "-m", "basanite.cli", *args], cwd=SRC,
                          capture_output=True, text=True, encoding="utf-8", env=env,
                          timeout=120)


def test_cli_finalize_bad_input_is_exit_2(repo, capsys):
    args = ["--repo", str(repo), "no-such-\u00e9"]
    assert main(args) == 2
    ref = capsys.readouterr().out
    r = _cli("finalize", *args)
    assert r.returncode == 2, r.stderr
    assert r.stdout.strip() == "FINALIZE: ERROR"
    assert r.stdout.splitlines() == ref.splitlines()
    assert "Not a commit" in r.stderr


def test_cli_finalize_dry_run_matches_main(repo, capsys):
    args = ["--repo", str(repo), "one=exp-a"]
    before = _branches(repo)
    assert main(args) == 0
    ref = capsys.readouterr().out
    r = _cli("finalize", *args)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ref.splitlines()
    assert "Branch finalize/one" in r.stdout
    assert r.stdout.strip().endswith("FINALIZE: PLAN OK 1")
    assert _branches(repo) == before                         # Dry run creates no branches.


def test_cli_finalize_git_conflict_is_exit_5(repo):
    # The next commit edits a line from exp-a that is missing from the merge base.
    _git(repo, "checkout", "-q", "exp-a")
    commit = _commit(repo, {"a.py": "A = 3\n"}, "exp: depends on exp-a")
    _git(repo, "checkout", "-q", "main")
    (repo / "a.py").write_text("A = 7\n", encoding="utf-8")
    (repo / "b.py").write_text("B = 8\n", encoding="utf-8")
    _git(repo, "add", "b.py")

    before_branches = _branches(repo)
    before_head = _git(repo, "rev-parse", "HEAD")
    before_status = _git(repo, "status", "--porcelain=v1", "--branch")
    before_diff = _git(repo, "diff")
    before_staged = _git(repo, "diff", "--cached")

    r = _cli("finalize", "--repo", str(repo), "--apply", f"two={commit}")

    assert r.returncode == 5, r.stderr
    assert "REJECTED: two: patch does not apply" in r.stdout
    assert r.stdout.strip().endswith("FINALIZE: CONFLICT 1")
    assert _branches(repo) == before_branches
    assert _git(repo, "rev-parse", "HEAD") == before_head
    assert _git(repo, "status", "--porcelain=v1", "--branch") == before_status
    assert _git(repo, "diff") == before_diff
    assert _git(repo, "diff", "--cached") == before_staged


def test_cli_unknown_subcommand_does_not_reach_finalize(repo):
    """A misspelled subcommand fails before finalize runs, even with --apply."""
    before = _branches(repo)
    r = _cli("finalise", "--repo", str(repo), "--apply", "one=exp-a")
    assert r.returncode != 0
    assert "FINALIZE:" not in r.stdout
    assert _branches(repo) == before                         # finalize/one was not created.
    # With the correct subcommand, the same arguments create the branch.
    ok = _cli("finalize", "--repo", str(repo), "--apply", "one=exp-a")
    assert ok.returncode == 0, ok.stderr
    assert _branches(repo) == before | {"finalize/one"}
