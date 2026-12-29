"""Check exact results against the pinned reference in a separate process.

Run a series of small seeded workloads when available. Also run a seeded
workload for each benchmark shape so the checks cover the timed inputs.
Exit 0 means checks passed.
"""
from __future__ import annotations

import random
import sys

from .bench import _run, assert_unchanged, open_arena, run_reference, same
from .config import ArenaConfig, load
from .guardrails import drop_bytecode, run_command
from .isolated_runner import load_adapter


def run_checks(cfg: ArenaConfig) -> None:
    sealed = open_arena(cfg)
    adapter = load_adapter(str(cfg.adapter_path))

    workloads: list = []
    small = random.Random(cfg.seed_small)
    if hasattr(adapter, "small_workload"):
        workloads += [adapter.small_workload(small) for _ in range(cfg.small_probes)]
    fam = random.Random(cfg.seed_checks)
    workloads += [adapter.random_workload(fam, s) for s in cfg.shapes]

    drop_bytecode(cfg.target, cfg.src_dirs)
    got, err = _run(cfg, cfg.target, workloads)
    if got is None:
        assert_unchanged(cfg, sealed)
        print(f"checks: NOT CHECKED. Target run failed: {err}. Fix the error and rerun.", file=sys.stderr)
        sys.exit(2)
    exp, exp_inputs = run_reference(cfg, workloads, sealed)
    results, inputs = got
    for i, (g, e) in enumerate(zip(results, exp)):
        if not same(g, e):
            print(f"CHECK FAILED (REJECTED) on workload #{i}: target output differs from the reference. Fix the output and rerun.",
                  file=sys.stderr)
            sys.exit(1)
        if not same(inputs[i], exp_inputs[i]):
            print(f"CHECK FAILED (REJECTED) on workload #{i}: target changed the input differently from the reference. Fix the input changes and rerun.",
                  file=sys.stderr)
            sys.exit(1)
    print("checks: OK")


def main(argv: list[str]) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="basanite checks", allow_abbrev=False)
    ap.add_argument("--config", required=True)
    run_checks(load(ap.parse_args(argv).config))


if __name__ == "__main__":
    run_command(main, sys.argv[1:])
