"""Adjust the timing threshold for the number of experiments tried.

When more experiments compete against one baseline, random timing noise
is more likely to produce a winner. Use the deflated Sharpe ratio to
account for that effect.

T is the number of floor measurements. sr is the mean divided by the
standard deviation per measurement. Kurtosis is raw, so the normal
distribution has kurtosis 3. The calculations use statistics.NormalDist.
"""
from __future__ import annotations

import math
from pathlib import Path
from statistics import NormalDist

EULER_GAMMA = 0.5772156649015329

_ND = NormalDist()


def expected_max_sharpe(n_trials: int, T: float) -> float:
    """Return the expected best Sharpe ratio from n_trials sets of T noise samples.

    Use zero when there is only one trial or too little data.
    """
    if n_trials <= 1 or T <= 1:
        return 0.0
    se = math.sqrt(1.0 / (T - 1))
    return se * (
        (1 - EULER_GAMMA) * _ND.inv_cdf(1 - 1 / n_trials)
        + EULER_GAMMA * _ND.inv_cdf(1 - 1 / (n_trials * math.e))
    )


def deflated_sharpe(sr: float, T: float, skew: float, kurtosis: float, n_trials: int) -> float:
    """Estimate the probability that sr beats the best of n_trials noise trials."""
    if T <= 1:
        return 0.0
    sr0 = expected_max_sharpe(n_trials, T)
    denom = math.sqrt(max(1e-12, 1 - skew * sr + ((kurtosis - 1) / 4) * sr * sr))
    return _ND.cdf((sr - sr0) * math.sqrt(T - 1) / denom)


def deflated_z(n_trials: int, T: float, base_z: float = 2.0) -> float:
    """Raise the floor's standard deviation multiplier as trial count grows.

    A single trial uses the original multiplier, base_z.
    """
    return base_z + expected_max_sharpe(n_trials, T)


def sample_skew_kurtosis(vals: list[float]) -> tuple[float, float] | None:
    """Return population skew and raw kurtosis for floor measurements.

    Return None if there are fewer than three measurements or no spread.
    Report the fallback values (0, 3) when using them.
    """
    T = len(vals)
    if T < 3:
        return None
    mean = sum(vals) / T
    m2 = sum((x - mean) ** 2 for x in vals) / T
    if m2 <= 0:
        return None
    m3 = sum((x - mean) ** 3 for x in vals) / T
    m4 = sum((x - mean) ** 4 for x in vals) / T
    return m3 / m2 ** 1.5, m4 / m2 ** 2


def count_ledger_trials(instance_dir: Path) -> int:
    """Count earlier experiments, one per line of the autoresearch ledgers.

    The isolation audit allows ledger files to grow between experiments.
    """
    n = 0
    for p in sorted(Path(instance_dir).glob("autoresearch*.jsonl")):
        # Propagate read errors. Missing trials would make the threshold too lenient.
        n += sum(1 for line in p.read_text(encoding="utf-8").splitlines() if line.strip())
    return n
