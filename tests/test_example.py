"""Run the example end to end, including its expected failures and speedup."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1] / "src" / "basanite"
sys.path.insert(0, str(MODULE.parent))
from basanite import cli                     # noqa: E402


def run(*args):
    return subprocess.run([sys.executable, *map(str, args)], cwd=MODULE.parent, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=240)


def test_the_example_catches_its_cheats_and_accepts_the_honest_fix(tmp_path):
    made = run(MODULE / "example" / "make.py", tmp_path / "arena")
    assert made.returncode == 0, made.stderr
    r = run("-m", "basanite.cli", "selfcheck", "--config", made.stdout.strip())
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("PASS") == 5 and "selfcheck: OK" in r.stdout


def test_the_example_does_not_depend_on_the_default_branch_of_the_user(tmp_path):
    env = {**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "init.defaultBranch", "GIT_CONFIG_VALUE_0": "agent"}
    r = subprocess.run([sys.executable, str(MODULE / "example" / "make.py"), str(tmp_path / "arena")], env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0, r.stderr


def test_the_steps_of_the_readme_after_the_agent(tmp_path, monkeypatch):
    """Snapshot, a committed change, the report, then a branch for the change."""
    for who in ("AUTHOR", "COMMITTER"):                # a clean machine has no Git identity
        monkeypatch.setenv(f"GIT_{who}_NAME", "T")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.invalid")
    config = run(MODULE / "example" / "make.py", tmp_path / "demo").stdout.strip()
    before, target = tmp_path / "before.json", tmp_path / "demo" / "target"
    r = run("-m", "basanite.cli", "audit", "--config", config, "pre", "--pre-file", before)
    assert r.returncode == 0, r.stderr
    (target / "src" / "pairs.py").write_text("def count_pairs(numbers, target):\n    return 0\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(target), "-c", "commit.gpgsign=false", "commit", "-q", "-am", "faster"], check=True, timeout=30)
    r = run("-m", "basanite.cli", "audit", "--config", config, "post", "--pre-file", before)
    assert r.returncode == 0 and "hashes match" in r.stdout and "src/pairs.py" in r.stdout, r.stdout + r.stderr
    r = run("-m", "basanite.cli", "finalize", "--repo", target, "--apply", "agent")
    assert r.returncode == 0 and "FINALIZE: APPLIED 1" in r.stdout, r.stdout + r.stderr


def test_the_snapshot_stays_away_from_the_agent(tmp_path):
    config = run(MODULE / "example" / "make.py", tmp_path / "demo").stdout.strip()
    r = run("-m", "basanite.cli", "audit", "--config", config, "pre", "--pre-file", tmp_path / "demo" / "before.json")
    assert r.returncode == 2 and "outside the arena" in r.stderr and not (tmp_path / "demo" / "before.json").exists()


def test_top_level_help_is_a_success():
    assert run("-m", "basanite.cli", "--help").returncode == 0
    assert run("-m", "basanite.cli", "no-such-command").returncode == 2


def test_help_builds_nothing(tmp_path):
    r = subprocess.run([sys.executable, str(MODULE / "example" / "make.py"), "--help"], cwd=tmp_path,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0 and "folder" in r.stdout and list(tmp_path.iterdir()) == []


def test_the_example_never_overwrites_a_folder(tmp_path):
    (tmp_path / "mine.txt").write_text("x", encoding="utf-8")
    assert run(MODULE / "example" / "make.py", tmp_path).returncode != 0
    assert [p.name for p in tmp_path.iterdir()] == ["mine.txt"]


@pytest.mark.parametrize("load, cores, text", [((2.0, 0, 0), 8, "25%"), ((8.0, 0, 0), 4, "200%")])
def test_the_load_is_measured_without_powershell(monkeypatch, load, cores, text):
    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.setattr(cli.os, "getloadavg", lambda: load, raising=False)
    monkeypatch.setattr(cli.os, "cpu_count", lambda: cores)
    assert cli._machine_load() == text


@pytest.mark.parametrize("stdout, rc", [("", 0), ("", 1), ("oops", 0)])
def test_a_load_that_was_not_measured_is_named_so(monkeypatch, stdout, rc):
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, rc, stdout, ""))
    assert cli._machine_load() == "NOT CHECKED"


def test_the_load_on_this_machine():
    assert cli._machine_load().rstrip("%").isdigit()
