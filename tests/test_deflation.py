"""Check the deflated Sharpe formula, threshold trend and floor output.

The threshold must match the original for a single trial.
"""
import math
import subprocess
import sys
from pathlib import Path
from statistics import NormalDist

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from basanite.deflation import (EULER_GAMMA, count_ledger_trials, deflated_sharpe,   # noqa: E402
                                 deflated_z, expected_max_sharpe, sample_skew_kurtosis)

_ND = NormalDist()


def _hand_expected_max_sharpe(n, T):
    se = math.sqrt(1 / (T - 1))
    return se * ((1 - EULER_GAMMA) * _ND.inv_cdf(1 - 1 / n)
                 + EULER_GAMMA * _ND.inv_cdf(1 - 1 / (n * math.e)))


def _hand_deflated_sharpe(sr, T, skew, kurtosis, n):
    sr0 = _hand_expected_max_sharpe(n, T)
    denom = math.sqrt(1 - skew * sr + ((kurtosis - 1) / 4) * sr * sr)
    return _ND.cdf((sr - sr0) * math.sqrt(T - 1) / denom)


def test_expected_max_sharpe_matches_hand_computed_known_case():
    got = expected_max_sharpe(10, 100)
    want = _hand_expected_max_sharpe(10, 100)
    assert math.isclose(got, want, rel_tol=1e-12)
    assert math.isclose(got, 0.1582530836695399, rel_tol=1e-9)


def test_deflated_sharpe_matches_hand_computed_known_case():
    got = deflated_sharpe(0.2, 100, 0, 3, 10)
    want = _hand_deflated_sharpe(0.2, 100, 0, 3, 10)
    assert math.isclose(got, want, rel_tol=1e-12)
    assert math.isclose(got, 0.6595678839172782, rel_tol=1e-9)


def test_n_trials_le_1_or_T_le_1_gives_zero_expected_max_sharpe():
    assert expected_max_sharpe(1, 100) == 0.0
    assert expected_max_sharpe(0, 100) == 0.0
    assert expected_max_sharpe(50, 1) == 0.0


def test_deflated_sharpe_T_le_1_gives_zero():
    assert deflated_sharpe(0.5, 1, 0, 3, 10) == 0.0
    assert deflated_sharpe(0.5, 0, 0, 3, 10) == 0.0


def test_deflated_sharpe_falls_as_trials_grow_same_sr():
    # More trials make the same Sharpe ratio less convincing.
    vals = [deflated_sharpe(0.3, 60, 0.1, 3.5, n) for n in (1, 2, 5, 10, 50, 200)]
    assert all(a >= b for a, b in zip(vals, vals[1:]))
    assert vals[0] > vals[-1]


def test_deflated_z_n1_equals_base_z_exactly():
    assert deflated_z(1, 30, base_z=2.0) == 2.0
    assert deflated_z(0, 30, base_z=2.0) == 2.0


def test_deflated_z_tightens_monotonically_with_n():
    T = 40
    zs = [deflated_z(n, T, base_z=2.0) for n in (1, 2, 3, 5, 10, 20, 50)]
    assert all(a <= b for a, b in zip(zs, zs[1:]))
    assert zs[-1] > zs[0]


def test_sample_skew_kurtosis_normal_like_data_close_to_defaults():
    # The values are symmetric about zero, giving zero skew and finite kurtosis.
    vals = [-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0]
    skew, kurtosis = sample_skew_kurtosis(vals)
    assert math.isclose(skew, 0.0, abs_tol=1e-9)
    assert kurtosis > 0


def test_sample_skew_kurtosis_none_when_too_few_points_or_zero_variance():
    assert sample_skew_kurtosis([1.0, 2.0]) is None          # T<3
    assert sample_skew_kurtosis([5.0, 5.0, 5.0, 5.0]) is None  # sigma=0


def test_count_ledger_trials_counts_nonblank_lines_across_ledger_files(tmp_path):
    assert count_ledger_trials(tmp_path) == 0
    (tmp_path / "autoresearch.jsonl").write_text('{"a":1}\n{"a":2}\n\n', encoding="utf-8")
    (tmp_path / "autoresearch.notes.jsonl").write_text('{"a":3}\n', encoding="utf-8")
    (tmp_path / "bench.py").write_text("not a ledger", encoding="utf-8")
    assert count_ledger_trials(tmp_path) == 3


def _write_min_basanite_json(tmp_path):
    import json
    (tmp_path / "target").mkdir(exist_ok=True)
    (tmp_path / "reference").mkdir(exist_ok=True)
    raw = dict(name="t", python=sys.executable, src_dirs=["pkg/src"],
               assert_packages=["pkg"], scope_files=["pkg/src/pkg/x.py"],
               pinned_commit="abc1234", shapes=[{"label": "s", "n": 3}])
    p = tmp_path / "basanite.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    return p


def _run_floor(tmp_path, extra_args=(), vals="0.8, 1.2, 0.9, 1.1, 1.0"):
    import os
    stub = tmp_path / "measure_stub.py"
    stub.write_text(
        "import itertools, sys; sys.path.insert(0, sys.argv[1])\n"
        "from basanite import bench\n"
        f"_vals = itertools.cycle([{vals}])   # sd != 0: sigma-branch binds\n"
        "bench.measure = lambda cfg: next(_vals)\n"
        "from basanite.cli import cmd_floor\n"
        "cmd_floor(sys.argv[2:])\n",
        encoding="utf-8",
    )
    src = str(Path(__file__).resolve().parents[1] / "src")
    cfg_path = _write_min_basanite_json(tmp_path)
    r = subprocess.run(
        [sys.executable, str(stub), src, "--config", str(cfg_path),
         "--runs", "5", *extra_args],
        capture_output=True, text=True, timeout=60,
        env={**os.environ},
    )
    return r


def test_floor_prints_tested_n_line_and_no_ledger_means_n1():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        r = _run_floor(Path(td))
        assert r.returncode == 0, r.stderr
        assert "Trials N=1" in r.stdout
        assert "TIME TO BEAT" in r.stdout


def test_floor_n1_deflated_binding_equals_old_binding():
    import re
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        r = _run_floor(Path(td))
        assert r.returncode == 0, r.stderr
        old = float(re.search(r"single trial \(N=1\)\s+=\s+([\d.]+)s", r.stdout).group(1))
        deflated = float(re.search(r"BEAT \(N=1\)\s+=\s+([\d.]+)s", r.stdout).group(1))
        assert old == deflated


def test_floor_ledger_trials_tighten_the_deflated_binding():
    import re
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        r1 = _run_floor(tmp_path)
        assert r1.returncode == 0, r1.stderr
        (tmp_path / "autoresearch.jsonl").write_text(
            "\n".join('{"packet": %d}' % i for i in range(9)) + "\n", encoding="utf-8")
        r2 = _run_floor(tmp_path)
        assert r2.returncode == 0, r2.stderr
        assert "Trials N=10" in r2.stdout
        d1 = float(re.search(r"BEAT \(N=1\)\s+=\s+([\d.]+)s", r1.stdout).group(1))
        d2 = float(re.search(r"BEAT \(N=10\)\s+=\s+([\d.]+)s", r2.stdout).group(1))
        assert d2 < d1, "The deflated threshold must get stricter with more trials"


def test_floor_gives_no_threshold_when_a_run_was_a_penalty(tmp_path):
    for vals in ("1e9", "0.8, 1e9, 0.9, 1.1, 1.0"):
        r = _run_floor(tmp_path, vals=vals)
        assert r.returncode != 0 and "TIME TO BEAT" not in r.stdout, r.stdout


def test_floor_needs_more_than_one_run(tmp_path):
    r = _run_floor(tmp_path, ("--runs", "1"))
    assert r.returncode != 0 and "TIME TO BEAT" not in r.stdout, r.stdout


def test_floor_says_when_the_ledger_cannot_be_read(tmp_path):
    (tmp_path / "autoresearch.jsonl").mkdir()          # Reading this directory as a file fails.
    r = _run_floor(tmp_path)
    assert r.returncode != 0 and "TIME TO BEAT" not in r.stdout, r.stdout
