"""Time each workload shape and check its results against the reference.

Each shape gets fresh random input to discourage hard-coded answers and
caching. The target runs in a separate process. The reference checks both
the answer and the final state of the same input. A bad target run incurs
a penalty. A failed reference run stops the benchmark with exit code 2.

The metric adds the times for all shapes. Use --by-shape to see which
shapes got faster or slower. Alternate runs when comparing two versions
to reduce the effect of changes in machine load.
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
import time
from pathlib import Path

from .config import ArenaConfig, load
from .guardrails import (assert_nothing_ignored, assert_sealed, assert_worktree_pristine, drop_bytecode, run_command, seal,
                         tracked_files)
from .isolated_runner import load_adapter

PENALTY = 1e9
ENGINE = Path(__file__).resolve().parent


def open_arena(cfg: ArenaConfig) -> dict[Path, str]:
    """Check the setup and record the files that must stay unchanged."""
    assert_worktree_pristine(cfg.reference, cfg.pinned_commit, "REFERENCE", cfg.src_dirs)
    if not cfg.target_dir:             # Selfcheck uses a scratch copy without Git.
        assert_nothing_ignored(cfg.target, cfg.src_dirs, "TARGET")
    # Git can treat CRLF and LF as equal. Code that reads raw bytes can tell them apart.
    return seal(cfg.adapter_path, cfg.config_path, *tracked_files(cfg.reference))


def assert_unchanged(cfg: ArenaConfig, sealed: dict[Path, str]) -> None:
    """Refuse to judge if the reference, the config or the adapter changed."""
    assert_worktree_pristine(cfg.reference, cfg.pinned_commit, "REFERENCE", cfg.src_dirs)
    assert_sealed(sealed)


def run_reference(cfg: ArenaConfig, workloads: list, sealed: dict[Path, str]) -> list:
    """Return reference answers and final inputs. Check the setup around the run."""
    assert_unchanged(cfg, sealed)
    exp, err = _run(cfg, cfg.reference, workloads)
    assert_unchanged(cfg, sealed)
    if exp is None:
        print(f"REFERENCE: NOT CHECKED. The reference run failed ({err}). Fix the reference setup and retry.", file=sys.stderr)
        sys.exit(2)
    return exp


def same(got, exp) -> bool:
    """Compare JSON values exactly. Python's == treats 1, 1.0 and True as equal."""
    return json.dumps(got, sort_keys=True) == json.dumps(exp, sort_keys=True)


def _no_repeats(pairs: list) -> dict:
    """Reject duplicate JSON keys. Integer 1 and string '1' encode to the same key."""
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("The reply contains a duplicate JSON key")
    return out


def _run(cfg: ArenaConfig, root: Path, workloads: list) -> tuple[list | None, str]:
    """Return the answers and final inputs, or None with an error message.

    The run starts in its own checkout, so a relative path in the code
    opens the file of that checkout and not one shared by both runs.
    """
    try:
        proc = subprocess.run(
            [cfg.python, "-I", str(ENGINE / "isolated_runner.py"),
             "--config", str(cfg.config_path), "--root", str(root)],
            input=json.dumps(workloads), capture_output=True, encoding="utf-8", errors="replace",
            cwd=root, timeout=cfg.timeout_seconds)
    except subprocess.TimeoutExpired:
        return None, f"Run exceeded the {cfg.timeout_seconds}s timeout"
    except OSError as e:               # The setup is broken. This is not a penalty for the target.
        raise SystemExit(f"basanite: could not start {cfg.python} in {root}: {e}") from None
    if proc.returncode != 0:
        return None, proc.stderr[-500:]
    try:
        said = json.loads(proc.stdout, object_pairs_hook=_no_repeats)
    except ValueError as e:
        return None, f"Could not read a JSON reply from stdout: {e}"
    if not isinstance(said, list) or len(said) != 2 or any(
            not isinstance(part, list) or len(part) != len(workloads) for part in said):
        return None, "Wrong number of results"
    return said, ""


def recompile(cfg: ArenaConfig, root: Path) -> None:
    """Compile bytecode from visible source before timing starts."""
    drop_bytecode(root, cfg.src_dirs)
    dirs = [str(root / rel) for rel in cfg.src_dirs if (root / rel).is_dir()]
    if dirs:   # A broken source file will fail when the process tries to run it.
        try:
            subprocess.run([cfg.python, "-I", "-m", "compileall", "-q", *dirs], capture_output=True, timeout=cfg.timeout_seconds)
        except OSError as e:
            raise SystemExit(f"basanite: could not start {cfg.python}: {e}") from None


def measure_by_shape(cfg: ArenaConfig) -> dict[str, float]:
    sealed = open_arena(cfg)
    adapter = load_adapter(str(cfg.adapter_path))
    rng = random.Random()                 # Use fresh input on every call.
    out: dict[str, float] = {}
    for i, shape in enumerate(cfg.shapes):
        label = shape.get("label", f"shape{i}")
        w = adapter.random_workload(rng, shape)
        recompile(cfg, cfg.target)
        t0 = time.perf_counter()
        got, err = _run(cfg, cfg.target, [w])
        dt = time.perf_counter() - t0
        if got is None:
            print(f"bench: NOT CHECKED. Target run failed for {label}: {err}. Fix the error and rerun.", file=sys.stderr)
            out[label] = PENALTY
            continue
        if not same(got, run_reference(cfg, [w], sealed)):
            print(f"bench: PENALTY. Incorrect timed output for {label} (answer or final input). Run checks and fix the mismatch.", file=sys.stderr)
            out[label] = PENALTY
            continue
        out[label] = dt
    # A failed target run can still change the reference. Check it before returning.
    assert_unchanged(cfg, sealed)
    return out


def measure(cfg: ArenaConfig) -> float:
    by = measure_by_shape(cfg)
    return PENALTY if any(v >= PENALTY for v in by.values()) else sum(by.values())


def main(argv: list[str]) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="basanite bench", allow_abbrev=False)
    ap.add_argument("--config", required=True)
    ap.add_argument("--by-shape", action="store_true")
    args = ap.parse_args(argv)
    cfg = load(args.config)
    if args.by_shape:
        by = measure_by_shape(cfg)
        for label, t in by.items():
            print(f"  {label:>10}: {t:.3f}s")
        total = PENALTY if any(v >= PENALTY for v in by.values()) else sum(by.values())
    else:
        total = measure(cfg)
    print(f"METRIC seconds={total:.4f}")


if __name__ == "__main__":
    run_command(main, sys.argv[1:])
