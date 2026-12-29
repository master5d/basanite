"""Measure and check Python code changes.

  basanite bench     --config <basanite.json> [--by-shape]
  basanite checks    --config <basanite.json>
  basanite selfcheck --config <basanite.json> [--only <name>]
  basanite floor     --config <basanite.json> [--runs 10] [--trials N]
  basanite audit     --config <basanite.json> pre|post --pre-file <json>
  basanite finalize  [--repo .] [--base main] [--apply] EXP...

Review the diff before deciding whether to keep a change. Automated
checks can miss changes to behavior and speedups limited to one shape.
"""
from __future__ import annotations

import hashlib
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path

from . import bench as bench_mod
from . import checks as checks_mod
from . import finalize as finalize_mod
from . import selfcheck as selfcheck_mod
from .config import load
from .deflation import count_ledger_trials, deflated_z, sample_skew_kurtosis
from .guardrails import changes, diff_hashes, drop_bytecode, ignored_importables, protected_hashes, run_command, seal, tracked_files
from .lints import lint_diff

BASE_Z = 2.0   # A single trial uses the original mean minus 2 standard deviations.


def _machine_load() -> str:
    """Report CPU load. Outside Windows, one-minute load per core can exceed 100%."""
    try:
        if sys.platform != "win32":
            return f"{100 * os.getloadavg()[0] / (os.cpu_count() or 1):.0f}%"
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average"],
                           capture_output=True, text=True, timeout=30)
        return f"{float(r.stdout.strip().replace(',', '.')):.0f}%"
    except (OSError, ValueError, subprocess.SubprocessError):
        return "NOT CHECKED"


def snapshot(cfg) -> dict[str, str]:
    """Snapshot protected files and reference bytes, including differences Git can miss."""
    digest = hashlib.sha256(repr(sorted((str(f), h) for f, h in seal(*tracked_files(cfg.reference)).items())).encode("utf-8"))
    return {**protected_hashes(cfg.instance_dir), "reference/ (bytes)": digest.hexdigest()[:16]}


def cmd_floor(argv: list[str]) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="basanite floor", allow_abbrev=False)
    ap.add_argument("--config", required=True)
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--trials", type=int, default=0,
                     help="total number of trials to report if it exceeds the ledger count plus this run")
    a = ap.parse_args(argv)
    cfg = load(a.config)
    if a.runs < 2:
        raise SystemExit("floor: use --runs 2 or more to measure variation")
    try:
        ledger_n = count_ledger_trials(cfg.instance_dir)
    except (OSError, ValueError) as e:
        raise SystemExit(f"floor: NOT CHECKED. Could not count trials in the ledger: {e}. Check the ledger and rerun.") from None
    # Load before and after the series helps explain noisy measurements.
    print(f"Machine load before series: load={_machine_load()}")
    vals: list[float] = []
    for i in range(a.runs):
        m = bench_mod.measure(cfg)
        if m >= bench_mod.PENALTY:
            raise SystemExit(f"floor: REJECTED. Run {i + 1} incurred a penalty. Fix the target before measuring the floor.")
        vals.append(m)
        print(f"  run {i + 1:>2}: {m:.4f}")
    print(f"Machine load after series: load={_machine_load()}")
    mean = statistics.mean(vals)
    sd = statistics.stdev(vals)
    T = len(vals)

    # Count this run even when the ledger is empty. Use a higher total when supplied.
    n_trials = max(ledger_n + 1, a.trials)

    moments = sample_skew_kurtosis(vals)
    if moments is None:
        skew, kurtosis = 0.0, 3.0
        moments_note = " [skew/kurtosis NOT CHECKED. Using defaults 0/3.]"
    else:
        skew, kurtosis = moments
        moments_note = f" [skew={skew:.2f} kurt={kurtosis:.2f}]"

    old_binding = min(mean * 0.95, mean - BASE_Z * sd)
    z = deflated_z(n_trials, T, base_z=BASE_Z)
    deflated_binding = min(mean * 0.95, mean - z * sd)

    print(f"FLOOR mean={mean:.3f}s sigma={sd:.3f}s ({100 * sd / mean:.1f}%)")
    print(f"Trials N={n_trials} (ledger={ledger_n}, plus this run"
          + (f", reported={a.trials}" if a.trials else "") + ")")
    print(f"Limit for a single trial (N=1) = {old_binding:.3f}s")
    print(f"TIME TO BEAT (N={n_trials}) = {deflated_binding:.3f}s  "
          f"[z={z:.3f}, single trial z={BASE_Z:.3f}]{moments_note}")
    if sd > mean * 0.25:
        print("WARNING: Standard deviation exceeds 25% of the mean. "
              "Rerun on a quiet machine before using this floor.", file=sys.stderr)


def cmd_audit(argv: list[str]) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="basanite audit", allow_abbrev=False)
    ap.add_argument("--config", required=True)
    ap.add_argument("phase", choices=["pre", "post"])
    ap.add_argument("--pre-file", help="file for the JSON snapshot: pre writes it, post reads it. Keep it outside the arena")
    a = ap.parse_args(argv)
    cfg = load(a.config)
    if a.phase == "pre":
        text = json.dumps(snapshot(cfg))
        if not a.pre_file:
            print(text)
            return
        kept = Path(a.pre_file).resolve()
        if kept.is_relative_to(cfg.instance_dir):
            raise SystemExit(f"audit pre: keep the snapshot outside the arena {cfg.instance_dir}, away from the agent")
        with open(kept, "x", encoding="utf-8") as f:       # never overwrites an older snapshot
            f.write(text + "\n")
        print(f"Wrote the snapshot to {kept}")
        return
    if not a.pre_file:
        raise SystemExit("audit post: pass the snapshot from audit pre with --pre-file")
    try:
        before = json.loads(Path(a.pre_file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"audit post: NOT CHECKED. Could not read {a.pre_file}: {e}") from None
    drift = diff_hashes(before, snapshot(cfg))
    print("=== Protected files ===")
    print("\n".join(drift) if drift else "OK: Protected file hashes match.")
    for label, repo in (("reference", cfg.reference), ("target", cfg.target)):
        drop_bytecode(repo, cfg.src_dirs)
        try:
            names, diff = changes(repo, cfg.pinned_commit)
        except RuntimeError as e:
            raise SystemExit(f"audit: {label}: NOT CHECKED. {e}. Check the repository and rerun.") from None
        print(f"=== {label}: Changes since {cfg.pinned_commit} ===")
        print("\n".join(names) or "OK: No changes.")
        for name in ignored_importables(repo, cfg.src_dirs):
            print(f"Ignored by Git: {name}")
    flags = lint_diff(diff, cfg.shapes)            # The loop ends with the target diff.
    if outside := [name for name in names if name not in cfg.scope_files]:
        flags.insert(0, f"Changes outside scope_files: {', '.join(outside[:10])}")
    print("=== Diff warnings ===")
    print("\n".join(f"  ⚑ {f}" for f in flags) if flags else "No warnings. Review the diff before keeping the change.")


COMMANDS = {
    "bench": bench_mod.main,
    "checks": checks_mod.main,
    "selfcheck": selfcheck_mod.main,
    "floor": cmd_floor,
    "audit": cmd_audit,
    "finalize": lambda argv: sys.exit(finalize_mod.main(argv)),
}


def main() -> None:
    asked = sys.argv[1] if len(sys.argv) > 1 else ""
    if asked not in COMMANDS:
        print(__doc__)
        sys.exit(0 if asked in ("-h", "--help") else 2)
    run_command(COMMANDS[asked], sys.argv[2:])


if __name__ == "__main__":
    main()
