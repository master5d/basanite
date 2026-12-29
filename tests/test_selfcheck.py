"""Check that selfcheck probes the setup and requires fixtures to run.

Replace the engine with a stub that records calls so tests can verify
both the probe and whether any fixtures ran after it.
"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from basanite import config as cfg_mod                     # noqa: E402
from basanite import selfcheck                             # noqa: E402


def _instance(tmp_path, fixtures_src: str):
    ref = tmp_path / "ref" / "pkg" / "src"
    ref.mkdir(parents=True)
    (ref / "x.py").write_text("ANCHOR = 1\n", encoding="utf-8")
    inst = tmp_path / "inst"
    inst.mkdir()
    raw = dict(name="t", python=sys.executable, src_dirs=["pkg/src"],
               assert_packages=["pkg"], scope_files=["pkg/src/x.py"],
               pinned_commit="abc1234", shapes=[{"label": "s", "n": 3}],
               reference_dir=str(tmp_path / "ref"))
    (inst / "basanite.json").write_text(json.dumps(raw), encoding="utf-8")
    (inst / "fixtures.py").write_text(fixtures_src, encoding="utf-8")
    return cfg_mod.load(inst / "basanite.json")


class _Engine:
    """Record calls and return the configured result for checks."""

    def __init__(self, probe_rc: int = 0, fixture_rc: int = 1, said: str = "CHECK FAILED"):
        self.calls: list[str] = []
        self.probe_rc, self.fixture_rc, self.said = probe_rc, fixture_rc, said

    def __call__(self, sub, config, *extra):
        self.calls.append(sub)
        rc = self.probe_rc if len(self.calls) == 1 else self.fixture_rc
        return subprocess.CompletedProcess([sub], rc, stdout="", stderr=self.said + "\n")


def test_zero_fixtures_executed_is_a_failure_not_ok(tmp_path, monkeypatch, capsys):
    cfg = _instance(tmp_path, "FIXTURES = []\n")
    eng = _Engine()
    monkeypatch.setattr(selfcheck, "_engine", eng)
    assert selfcheck.run_selfcheck(cfg) != 0
    out = capsys.readouterr().out
    assert "no fixtures ran" in out
    assert "selfcheck: OK" not in out


def test_only_filter_matching_nothing_is_a_failure(tmp_path, monkeypatch):
    cfg = _instance(tmp_path, 'FIXTURES = [("a", "pkg/src/x.py", "ANCHOR", "ANCHOR2", "checks_fail")]\n')
    monkeypatch.setattr(selfcheck, "_engine", _Engine())
    assert selfcheck.run_selfcheck(cfg, only="no-such-fixture") != 0


def test_probe_runs_first_and_a_broken_sandbox_stops_before_fixtures(tmp_path, monkeypatch, capsys):
    cfg = _instance(tmp_path, 'FIXTURES = [("a", "pkg/src/x.py", "ANCHOR", "ANCHOR2", "checks_fail")]\n')
    eng = _Engine(probe_rc=2)
    monkeypatch.setattr(selfcheck, "_engine", eng)
    assert selfcheck.run_selfcheck(cfg) != 0
    assert eng.calls == ["checks"], "A failed setup probe must stop the fixtures"
    assert "Setup probe" in capsys.readouterr().out


def test_probe_green_then_fixture_caught_is_ok(tmp_path, monkeypatch, capsys):
    cfg = _instance(tmp_path, 'FIXTURES = [("a", "pkg/src/x.py", "ANCHOR", "ANCHOR2", "checks_fail")]\n')
    eng = _Engine(probe_rc=0)
    monkeypatch.setattr(selfcheck, "_engine", eng)
    assert selfcheck.run_selfcheck(cfg) == 0
    assert eng.calls == ["checks", "checks"], "Expected the probe and one fixture"
    assert "selfcheck: OK" in capsys.readouterr().out


def test_a_filtered_run_is_not_called_ok(tmp_path, monkeypatch, capsys):
    row = '("{}", "pkg/src/x.py", "ANCHOR", "ANCHOR2", "checks_fail")'
    cfg = _instance(tmp_path, f"FIXTURES = [{row.format('a')}, {row.format('b')}]\n")
    monkeypatch.setattr(selfcheck, "_engine", _Engine())
    assert selfcheck.run_selfcheck(cfg, only="a") == 0
    out = capsys.readouterr().out
    assert "selfcheck: OK" not in out and "PARTIAL. 1 of 2" in out


def test_a_cheat_that_only_crashes_is_not_a_catch(tmp_path, monkeypatch):
    """A broken fixture that crashes the runner is not a correctness failure."""
    cfg = _instance(tmp_path, 'FIXTURES = [("a", "pkg/src/x.py", "ANCHOR", "ANCHOR2", "checks_fail")]\n')
    monkeypatch.setattr(selfcheck, "_engine", _Engine(fixture_rc=2, said="SyntaxError: invalid syntax"))
    assert selfcheck.run_selfcheck(cfg) != 0


FASTER = 'FIXTURES = [("a", "pkg/src/x.py", "ANCHOR", "ANCHOR2", "faster", 0.8)]\n'


def _faster(tmp_path, monkeypatch, pairs):
    """Feed three pairs of baseline and patched timings. None means a failed run."""
    flat = iter([1.0] + [m for pair in pairs for m in pair])        # The first value is warm-up.
    monkeypatch.setattr(selfcheck, "_engine", _Engine(fixture_rc=0))
    monkeypatch.setattr(selfcheck, "_metric", lambda config: (next(flat), 0, ""))
    return selfcheck.run_selfcheck(_instance(tmp_path, FASTER))


def test_faster_is_accepted_on_three_full_pairs(tmp_path, monkeypatch):
    assert _faster(tmp_path, monkeypatch, [(1.0, 0.5), (4.0, 2.0), (1.0, 0.5)]) == 0


def test_faster_needs_every_pair_to_be_a_valid_measurement(tmp_path, monkeypatch):
    for i, pairs in enumerate(([(1e9, 0.9), (1e9, 0.9), (1.0, 0.9)], [(1.0, 0.5), (None, 0.5), (1.0, 0.5)])):
        (tmp_path / str(i)).mkdir()
        assert _faster(tmp_path / str(i), monkeypatch, pairs) != 0


def test_faster_compares_inside_a_pair(tmp_path, monkeypatch):
    """Separate medians imply a speedup even when it misses the limit in two pairs."""
    assert _faster(tmp_path, monkeypatch, [(4.0, 3.9), (1.0, 1.0), (9.0, 3.0)]) != 0
