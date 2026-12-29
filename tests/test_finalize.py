"""Check branch planning and creation in a temporary Git repository.

Changes to separate files apply cleanly on separate branches. Changes
that share a file report a conflict unless grouping is enabled.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from basanite.finalize import FinalizeError, apply, main, plan                 # noqa: E402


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
    """Start with three files on main and a branch for accepted experiments."""
    r = tmp_path / "polygon"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.invalid")
    _git(r, "config", "user.name", "basanite-test")
    _git(r, "config", "commit.gpgsign", "false")
    _commit(r, {"a.py": "A = 1\n", "b.py": "B = 1\n", "c.py": "C = 1\n"}, "base")
    _git(r, "checkout", "-q", "-b", "autoresearch")
    return r


def _branches(repo):
    return set(_git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/").split())


def _files_in(repo, ref, base="main"):
    return set(_git(repo, "diff", "--name-only", f"{base}...{ref}").split())


@pytest.mark.parametrize("setting", ["diff.noprefix=true", "diff.mnemonicPrefix=true", "color.ui=always", "apply.whitespace=error"])
def test_git_settings_do_not_change_the_plan(repo, capsys, setting):
    e1 = _commit(repo, {"a.py": "A = 2  \n", "\u4e16.py": "x\n"}, "exp1")
    _git(repo, "config", *setting.split("="))
    assert main(["--repo", str(repo), "--apply", f"one={e1}"]) == 0, capsys.readouterr()
    assert "\u4e16.py" in capsys.readouterr().out


def test_a_branch_below_the_new_name_blocks_every_branch(repo, capsys):
    """Git cannot keep finalize/two next to finalize/two/old."""
    e1 = _commit(repo, {"a.py": "A = 2\n"}, "exp1")
    e2 = _commit(repo, {"b.py": "B = 2\n"}, "exp2")
    _git(repo, "branch", "finalize/two/old", "main")
    before = _branches(repo)
    assert main(["--repo", str(repo), "--apply", f"one={e1}", f"two={e2}"]) == 5
    assert "finalize/two/old" in capsys.readouterr().out and _branches(repo) == before


def test_all_branches_appear_or_none(repo):
    """A branch that appears after the plan stops the whole step."""
    e1 = _commit(repo, {"a.py": "A = 2\n"}, "exp1")
    e2 = _commit(repo, {"b.py": "B = 2\n"}, "exp2")
    ready = plan(repo, "main", [f"one={e1}", f"two={e2}"])
    _git(repo, "branch", "finalize/two", "main")
    before = _branches(repo)
    with pytest.raises(FinalizeError):
        apply(repo, ready)
    assert _branches(repo) == before


def test_disjoint_experiments_two_clean_branches(repo, capsys):
    e1 = _commit(repo, {"a.py": "A = 2\n"}, "exp1: speed up a")
    e2 = _commit(repo, {"b.py": "B = 2\n"}, "exp2: speed up b")
    before = _branches(repo)

    # A dry run reports the plan and leaves the branches alone.
    assert main(["--repo", str(repo), f"one={e1}", f"two={e2}"]) == 0
    out = capsys.readouterr().out
    assert "Branch finalize/one" in out and "Branch finalize/two" in out
    assert out.strip().endswith("FINALIZE: PLAN OK 2")
    assert _branches(repo) == before

    assert main(["--repo", str(repo), "--apply", f"one={e1}", f"two={e2}"]) == 0
    assert capsys.readouterr().out.strip().endswith("FINALIZE: APPLIED 2")
    assert _branches(repo) == before | {"finalize/one", "finalize/two"}

    mb = _git(repo, "rev-parse", "main")
    for br, own, val in (("finalize/one", "a.py", "A = 2\n"), ("finalize/two", "b.py", "B = 2\n")):
        assert _git(repo, "merge-base", "main", br) == mb
        assert _files_in(repo, br) == {own}
        assert _git(repo, "show", f"{br}:{own}") + "\n" == val
        assert _git(repo, "rev-list", "--count", f"main..{br}") == "1"
    # Both branches apply cleanly to the base, separately and together.
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-edit", "finalize/one")
    _git(repo, "merge", "-q", "--no-edit", "finalize/two")
    assert (repo / "a.py").read_text() == "A = 2\n" and (repo / "b.py").read_text() == "B = 2\n"
    # Preserve the original commit message and record its source.
    msg = _git(repo, "log", "-1", "--format=%B", "finalize/one")
    assert "exp1: speed up a" in msg and f"finalize: one = " in msg


def test_branch_experiment_uses_merge_base(repo):
    _git(repo, "checkout", "-q", "-b", "exp-c", "main")
    _commit(repo, {"c.py": "C = 2\n"}, "c1")
    _commit(repo, {"c.py": "C = 3\n", "d.py": "D = 1\n"}, "c2")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, {"a.py": "A = 9\n"}, "advance base")
    p = plan(repo, "main", ["exp-c"])
    assert p["ok"] and [u.branch for u in p["units"]] == ["finalize/exp-c"]
    e = p["experiments"][0]
    assert e.files == ["c.py", "d.py"]
    assert e.start == _git(repo, "merge-base", "main", "exp-c")


def test_shared_file_is_conflict_no_branches(repo, capsys):
    """Report a shared file and require the grouping flag before creating a branch."""
    e1 = _commit(repo, {"a.py": "A = 2\n", "b.py": "B = 2\n"}, "exp1")
    e2 = _commit(repo, {"a.py": "A = 3\n"}, "exp2")
    before = _branches(repo)
    for extra in ([], ["--apply"]):
        rc = main(["--repo", str(repo), *extra, f"one={e1}", f"two={e2}"])
        out = capsys.readouterr().out
        assert rc == 5
        assert "Shared file a.py: experiments one, two" in out
        assert out.strip().endswith("FINALIZE: CONFLICT 1")
        assert "Branch finalize/" not in out
        assert _branches(repo) == before

    # Group into a single branch with one commit per experiment.
    assert main(["--repo", str(repo), "--apply", "--group-overlapping",
                 f"one={e1}", f"two={e2}"]) == 0
    assert _branches(repo) == before | {"finalize/one+two"}
    assert _files_in(repo, "finalize/one+two") == {"a.py", "b.py"}
    assert _git(repo, "show", "finalize/one+two:a.py") == "A = 3"
    assert _git(repo, "rev-list", "--count", "main..finalize/one+two") == "2"


def test_mixed_conflict_blocks_everyone(repo):
    """A conflict blocks the whole plan, including an independent experiment."""
    e1 = _commit(repo, {"a.py": "A = 2\n"}, "exp1")
    e2 = _commit(repo, {"a.py": "A = 3\n"}, "exp2")
    e3 = _commit(repo, {"c.py": "C = 2\n"}, "exp3")
    before = _branches(repo)
    assert main(["--repo", str(repo), "--apply", f"x={e1}", f"y={e2}", f"z={e3}"]) == 5
    assert _branches(repo) == before
    p = plan(repo, "main", [f"x={e1}", f"y={e2}", f"z={e3}"], group_overlapping=True)
    assert p["ok"] and [u.branch for u in p["units"]] == ["finalize/x+y", "finalize/z"]


def test_diff_that_does_not_apply_on_merge_base_is_reported(repo, capsys):
    """The second experiment needs a line the first experiment added."""
    _commit(repo, {"a.py": "A = 2\n"}, "exp1")
    e2 = _commit(repo, {"a.py": "A = 3\n"}, "exp2")
    assert main(["--repo", str(repo), "--apply", f"two={e2}"]) == 5
    out = capsys.readouterr().out
    assert "REJECTED" in out and "FINALIZE: CONFLICT 1" in out
    assert "finalize/two" not in _branches(repo)


def test_existing_branch_not_overwritten(repo):
    e1 = _commit(repo, {"a.py": "A = 2\n"}, "exp1")
    _git(repo, "branch", "finalize/one", "main")
    assert main(["--repo", str(repo), "--apply", f"one={e1}"]) == 5
    assert _git(repo, "rev-parse", "finalize/one") == _git(repo, "rev-parse", "main")


def test_bad_input_is_exit_2(repo, capsys):
    assert main(["--repo", str(repo), "no-such-\u00e9"]) == 2
    assert capsys.readouterr().out.strip() == "FINALIZE: ERROR"
    with pytest.raises(FinalizeError, match="empty diff"):
        plan(repo, "main", ["main..main"])
    with pytest.raises(SystemExit) as ex:
        main(["--repo", str(repo), "--aply", "main"])    # A misspelled flag must fail.
    assert ex.value.code == 2


def test_json_mode_stdout_is_pure_json(repo, capsys):
    e1 = _commit(repo, {"a.py": "A = 2\n"}, "exp1")
    assert main(["--repo", str(repo), "--json", f"one={e1}"]) == 0
    cap = capsys.readouterr()
    doc = json.loads(cap.out)
    assert doc["ok"] and doc["units"][0]["branch"] == "finalize/one"
    assert "FINALIZE: PLAN OK 1" in cap.err
