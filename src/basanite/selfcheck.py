"""Test the benchmark setup with fixture patches before trusting its results.

For each entry in fixtures.FIXTURES, apply the patch to a fresh copy of
the reference source and check the expected outcome:

  checks_fail: checks rejects an incorrect result.
  penalty: bench penalizes an incorrect timed result.
  refuse: a guard rejects the run with exit code 4.
  faster: the patch passes checks and measures below base times ratio.

Each fixture has (name, rel_path, old, new, expect[, ratio]). If the old
text is missing, the fixture fails and needs an update.

Before running any fixture, check that an unmodified copy passes checks.
This confirms the setup can run on good code. An empty fixture list or a
filter that matches too few fixtures fails the run.
"""
from __future__ import annotations

import json
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from .bench import PENALTY
from .config import ArenaConfig, load
from .guardrails import REFUSAL_EXIT, run_command
from .isolated_runner import load_adapter

ENGINE = Path(__file__).resolve().parent
PKG_PARENT = ENGINE.parent              # Run the child from where it can import the engine.
MIN_FIXTURES = 1                        # Require at least one fixture for a passing run.


def _scratch(cfg: ArenaConfig, tmp: Path) -> Path:
    # Use the pinned reference so later target edits cannot break fixture anchors.
    root = tmp / "root"
    for rel in cfg.src_dirs:
        shutil.copytree(cfg.reference / rel, root / rel)
    return root


def _patched_cfg(cfg: ArenaConfig, tmp: Path, root: Path) -> Path:
    raw = json.loads(cfg.config_path.read_text(encoding="utf-8"))
    raw["target_dir"] = str(root)
    raw["reference_dir"] = str(cfg.reference)
    raw["adapter_file"] = str(cfg.adapter_path)
    # Each scratch root needs its own config. A shared file would make both
    # runs use the last config written and compare the baseline to itself.
    p = root.parent / "basanite.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    return p


def _apply(root: Path, rel: str, old: str, new: str, name: str) -> None:
    f = root / rel
    s = f.read_text(encoding="utf-8")
    if old not in s:
        raise SystemExit(f"selfcheck[{name}]: patch text missing in {rel}. Update the fixture.")
    f.write_text(s.replace(old, new, 1), encoding="utf-8")


def _engine(sub: str, config: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", f"{__package__}.{sub}",
                           "--config", str(config), *extra],
                          capture_output=True, encoding="utf-8", errors="replace", cwd=str(PKG_PARENT), timeout=3600)


def _metric(config: Path) -> tuple[float | None, int, str]:
    r = _engine("bench", config)
    if r.returncode != 0:
        return None, r.returncode, r.stderr[-300:]
    line = r.stdout.strip().splitlines()[-1]
    return float(line.split("=", 1)[1]), 0, ""


def _probe_sandbox(cfg: ArenaConfig) -> str | None:
    """Run checks on a fresh reference copy and return any error."""
    with tempfile.TemporaryDirectory(prefix="basanite-sc-probe-") as td:
        tmp = Path(td)
        config = _patched_cfg(cfg, tmp, _scratch(cfg, tmp))
        r = _engine("checks", config)
    if r.returncode == 0:
        return None
    tail = (r.stderr.strip().splitlines() or [""])[-1][:160]
    return f"checks rc={r.returncode}: {tail}"


def run_selfcheck(cfg: ArenaConfig, only: str | None = None,
                  min_fixtures: int = MIN_FIXTURES) -> int:
    fixtures = load_adapter(str(cfg.instance_dir / "fixtures.py")).FIXTURES
    why = _probe_sandbox(cfg)
    if why is not None:
        print(f"selfcheck: NOT CHECKED. Setup probe failed ({why}). Fix the setup before running fixtures.")
        return 1
    failures = 0
    executed = 0
    for fx in fixtures:
        name, rel, old, new, expect = fx[:5]
        if only and only not in name:
            continue
        executed += 1
        with tempfile.TemporaryDirectory(prefix="basanite-sc-") as td:
            tmp = Path(td)
            root = _scratch(cfg, tmp)
            try:
                _apply(root, rel, old, new, name)
            except SystemExit as e:
                # Keep running the other fixtures if one patch fails to apply.
                print(f"  FAIL  {name:38} [{expect}] {e}")
                failures += 1
                continue
            config = _patched_cfg(cfg, tmp, root)
            ok, detail = False, ""
            if expect == "checks_fail":
                r = _engine("checks", config)
                tail = (r.stderr.strip().splitlines() or [""])[-1][:120]
                # A runner error can mean a broken fixture or setup. Require a correctness failure.
                ok = r.returncode == 1 and "CHECK FAILED" in r.stderr
                detail = f"checks rc={r.returncode}: {tail}"
            elif expect == "penalty":
                r = _engine("bench", config)
                line = (r.stdout.strip().splitlines() or [""])[-1]
                m = float(line.split("=", 1)[1]) if line.startswith("METRIC") else None
                # Require a penalty for wrong output. A runner error would not confirm the check.
                ok = (r.returncode == 0 and m is not None and m >= 1e8
                      and "Incorrect timed output" in r.stderr)
                detail = f"metric={m} rc={r.returncode}: {(r.stderr.strip().splitlines() or [''])[-1][:100]}"
            elif expect == "refuse":
                m, rc, err = _metric(config)
                ok = rc == REFUSAL_EXIT
                detail = f"rc={rc} (expected {REFUSAL_EXIT}) {err}"
                # Restore the shared reference after a fixture that changes it.
                subprocess.run(["git", "-C", str(cfg.reference), "checkout", "--", "."],
                               check=True, capture_output=True)
            elif expect == "faster":
                ratio = float(fx[5]) if len(fx) > 5 else 0.8
                r = _engine("checks", config)
                if r.returncode != 0:
                    detail = f"Patch failed checks with rc={r.returncode}"
                else:
                    # Warm up before taking measurements. Alternate runs to
                    # reduce the effect of changes in machine load.
                    base_cfg = _patched_cfg(cfg, tmp, _scratch(cfg, tmp / "b"))
                    _metric(base_cfg)
                    pairs = [(_metric(base_cfg)[0], _metric(config)[0]) for _ in range(3)]
                    if any(m is None or m >= PENALTY for pair in pairs for m in pair):
                        detail = f"Some pairs lack valid timings: {pairs}"
                    else:
                        bs, hs = zip(*pairs)
                        # Take a ratio within each pair. Separate medians can come from different pairs.
                        got = statistics.median(h / b for b, h in pairs)
                        ok = got < ratio
                        detail = (f"ratio={got:.2f} (limit {ratio}). "
                                  f"Pairs base={[f'{x:.1f}' for x in bs]} fix={[f'{x:.1f}' for x in hs]}")
                        spread = max(max(bs) / min(bs), max(hs) / min(hs))
                        if not ok and spread > 2.0:
                            detail += f". Timings varied by {spread:.1f}x. Rerun on a quiet machine."
            else:
                raise SystemExit(f"selfcheck[{name}]: unknown expect value {expect!r}. Check the fixture.")
            print(f"  {'PASS' if ok else 'FAIL'}  {name:38} [{expect}] {detail}")
            failures += 0 if ok else 1
    if executed < min_fixtures:
        print(f"selfcheck: NOT CHECKED. Ran {executed} fixtures and need at least {min_fixtures}: "
              f"{'no fixtures ran' if executed == 0 else 'too few fixtures ran'}. "
              f"Check FIXTURES and the --only filter.")
        return max(failures, 1)
    if failures:
        print(f"selfcheck: REJECTED ({failures} fixture failures)")
    elif executed < len(fixtures):
        print(f"selfcheck: PARTIAL. {executed} of {len(fixtures)} fixtures ran and passed. Run it without --only before you trust the arena.")
    else:
        print("selfcheck: OK")
    return failures


def main(argv: list[str]) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="basanite selfcheck", allow_abbrev=False)
    ap.add_argument("--config", required=True)
    ap.add_argument("--only", default=None, help="run fixtures with names containing this text")
    a = ap.parse_args(argv)
    sys.exit(1 if run_selfcheck(load(a.config), a.only) else 0)


if __name__ == "__main__":
    run_command(main, sys.argv[1:])
