"""Check config errors and worktree guards with a real temporary Git repo.

An incomplete config or missing interpreter fails early. A clean
checkout passes. A changed file or wrong commit causes a refusal.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from basanite import config as cfg_mod                     # noqa: E402
from basanite.guardrails import (REFUSAL_EXIT,             # noqa: E402
                                 assert_worktree_pristine, diff_hashes, protected_hashes,
                                 tracked_file_hashes)


def _write_cfg(tmp_path, **over):
    raw = dict(name="t", python=sys.executable, src_dirs=["pkg/src"],
               assert_packages=["pkg"], scope_files=["pkg/src/pkg/x.py"],
               pinned_commit="abc1234", shapes=[{"label": "s", "n": 3}])
    raw.update(over)
    p = tmp_path / "basanite.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    return p


def test_load_roundtrip_and_defaults(tmp_path):
    c = cfg_mod.load(_write_cfg(tmp_path))
    assert c.python == sys.executable and c.repeats == 1
    assert c.target == tmp_path / "target"          # Default without overrides.


def test_missing_required_field_fails_closed(tmp_path):
    p = _write_cfg(tmp_path)
    raw = json.loads(p.read_text(encoding="utf-8")); del raw["pinned_commit"]
    p.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(SystemExit):
        cfg_mod.load(p)


def test_dead_interpreter_fails_closed(tmp_path):
    with pytest.raises(SystemExit):
        cfg_mod.load(_write_cfg(tmp_path, python=str(tmp_path / "no-such-python.exe")))


@pytest.mark.parametrize("over, said", [
    ({"pinned_commit": ""}, "pinned_commit"), ({"pinned_commit": "main"}, "pinned_commit"), ({"pinned_commit": "abc"}, "pinned_commit"),
    ({"src_dirs": "src"}, "src_dirs"), ({"src_dirs": []}, "src_dirs"), ({"timeout_seconds": "soon"}, "timeout_seconds"),
    ({"python": "python"}, "python")])
def test_a_wrong_setting_is_named(tmp_path, over, said):
    with pytest.raises(SystemExit, match=said):
        cfg_mod.load(_write_cfg(tmp_path, **over))


def _git_repo(tmp_path) -> tuple[Path, str]:
    repo = tmp_path / "repo"; repo.mkdir()
    def g(*a): subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    g("init", "-q"); (repo / "f.txt").write_text("x", encoding="utf-8")
    g("add", "f.txt")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init", "--no-gpg-sign")
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    return repo, head


def test_pristine_repo_passes(tmp_path):
    repo, head = _git_repo(tmp_path)
    assert_worktree_pristine(repo, head, "T")       # A clean worktree passes.


def test_dirty_repo_refuses(tmp_path):
    repo, head = _git_repo(tmp_path)
    (repo / "f.txt").write_text("changed", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        assert_worktree_pristine(repo, head, "T")
    assert e.value.code == REFUSAL_EXIT


def test_wrong_commit_refuses(tmp_path):
    repo, _ = _git_repo(tmp_path)
    with pytest.raises(SystemExit) as e:
        assert_worktree_pristine(repo, "deadbee", "T")
    assert e.value.code == REFUSAL_EXIT


def test_protected_hashes_skip_ledger_and_diff_speaks_human(tmp_path):
    (tmp_path / "bench.py").write_text("a", encoding="utf-8")
    (tmp_path / "autoresearch.jsonl").write_text("ledger", encoding="utf-8")
    before = protected_hashes(tmp_path)
    assert "autoresearch.jsonl" not in before and "bench.py" in before
    (tmp_path / "bench.py").write_text("b", encoding="utf-8")
    (tmp_path / "new.py").write_text("c", encoding="utf-8")
    drift = diff_hashes(before, protected_hashes(tmp_path))
    assert any("CHANGED: bench.py" in d for d in drift)
    assert any("ADDED: new.py" in d for d in drift)


def test_tracked_file_hashes_covers_nested_git_files(tmp_path):
    repo, _ = _git_repo(tmp_path)
    nested = repo / "nested" / "case.txt"
    nested.parent.mkdir()
    nested.write_text("case", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "nested/case.txt"], check=True)
    hashes = tracked_file_hashes(repo)
    assert "nested/case.txt" in hashes
    assert len(hashes["nested/case.txt"]) == 64


def test_selfcheck_patched_cfgs_for_two_roots_do_not_collide(tmp_path):
    # A shared config would send both runs to the baseline, making the
    # ratio 1.0 regardless of the patch. Keep a config beside each root.
    from basanite.selfcheck import _patched_cfg
    inst = tmp_path / "inst"; inst.mkdir()
    src = _write_cfg(inst)
    assert src.name == "basanite.json"
    cfg = cfg_mod.load(src)
    r1 = tmp_path / "fix" / "root"; r1.mkdir(parents=True)
    r2 = tmp_path / "b" / "root"; r2.mkdir(parents=True)
    p1 = _patched_cfg(cfg, tmp_path, r1)
    p2 = _patched_cfg(cfg, tmp_path, r2)
    assert p1 != p2, "A shared config would compare the baseline to itself"
    import json as _json
    assert _json.loads(p1.read_text(encoding="utf-8"))["target_dir"] == str(r1)
    assert _json.loads(p2.read_text(encoding="utf-8"))["target_dir"] == str(r2)
