"""Load the settings for one benchmark setup from basanite.json.

Keep target-specific details in the config, adapter and fixtures. Set
python to the absolute path of the intended interpreter so runs use the
same environment.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

REQUIRED = (
    "name",            # Name of the benchmark setup
    "python",          # Absolute path to the target's Python interpreter
    "src_dirs",        # Checkout-relative folders to put first on sys.path
    "assert_packages", # Packages that must import from inside the checkout
    "scope_files",     # Checkout-relative files the target may change
    "pinned_commit",   # Commit that anchors the target and reference
    "shapes",          # Workload descriptors interpreted by the adapter
)


@dataclass(frozen=True)
class ArenaConfig:
    name: str
    python: str
    src_dirs: tuple[str, ...]
    assert_packages: tuple[str, ...]
    scope_files: tuple[str, ...]
    pinned_commit: str
    shapes: tuple[dict, ...]
    instance_dir: Path
    venv_site: str = ""            # Optional path to the target's site-packages
    repeats: int = 1               # Runs per workload shape
    timeout_seconds: int = 600     # Timeout for one runner process
    seed_checks: int = 7           # Seed for benchmark shapes in checks
    seed_small: int = 1234         # Seed for small workloads in checks
    small_probes: int = 6          # Number of small workloads in checks
    extra: dict = field(default_factory=dict)   # Additional adapter settings
    # Selfcheck overrides paths to use scratch copies.
    target_dir: str = ""
    reference_dir: str = ""
    adapter_file: str = ""
    config_file: str = ""          # load() sets the config path for the child process.

    @property
    def target(self) -> Path:
        return self.instance_dir / (self.target_dir or "target")

    @property
    def reference(self) -> Path:
        return self.instance_dir / (self.reference_dir or "reference")

    @property
    def config_path(self) -> Path:
        return Path(self.config_file) if self.config_file else self.instance_dir / "basanite.json"

    @property
    def adapter_path(self) -> Path:
        return self.instance_dir / (self.adapter_file or "adapter.py")


def _check_shapes(shapes) -> None:
    """Require unique labels so each shape keeps its own time or penalty."""
    if not isinstance(shapes, list) or not shapes or not all(isinstance(s, dict) for s in shapes):
        raise SystemExit("basanite.json: set shapes to a nonempty list of objects")
    labels = [s.get("label", f"shape{i}") for i, s in enumerate(shapes)]
    if not all(isinstance(label, str) for label in labels) or len(set(labels)) != len(labels):
        raise SystemExit(f"basanite.json: use distinct strings for labels in shapes. Got {labels}")


def _check_values(raw: dict) -> None:
    """Name the field that has a wrong value before anything runs."""
    for key in ("src_dirs", "assert_packages", "scope_files"):
        if not isinstance(raw[key], list) or not all(isinstance(x, str) and x for x in raw[key]):
            raise SystemExit(f"basanite.json: set {key} to a list of nonempty strings")
    if not raw["src_dirs"]:
        raise SystemExit("basanite.json: name at least one folder in src_dirs")
    # An empty value would match every commit, and a branch name can move.
    if not re.fullmatch(r"[0-9a-f]{7,64}", str(raw["pinned_commit"])):
        raise SystemExit("basanite.json: set pinned_commit to the commit id, at least 7 characters of 0-9 and a-f")
    for key in ("repeats", "timeout_seconds", "seed_checks", "seed_small", "small_probes"):
        if type(raw.get(key, 1)) is not int:
            raise SystemExit(f"basanite.json: set {key} to a whole number")


def load(config_path: str | Path) -> ArenaConfig:
    p = Path(config_path).resolve()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"{p.name}: could not read the settings: {e}") from None
    if not isinstance(raw, dict):
        raise SystemExit(f"{p.name}: the settings must be a JSON object")
    missing = [k for k in REQUIRED if k not in raw]
    if missing:
        raise SystemExit(f"basanite.json: add the missing required fields {missing} (see config.REQUIRED)")
    _check_values(raw)
    _check_shapes(raw["shapes"])
    py = raw["python"]
    if not isinstance(py, str) or not Path(py).is_absolute() or not Path(py).is_file():
        # Validate the interpreter before benchmarking so the setup error cannot count as a penalty.
        raise SystemExit(f"basanite.json: Python interpreter not found at {py}. Set python to a full path.")
    known = {"name", "python", "src_dirs", "assert_packages", "scope_files", "pinned_commit",
             "shapes", "venv_site", "repeats", "timeout_seconds",
             "seed_checks", "seed_small", "small_probes",
             "target_dir", "reference_dir", "adapter_file"}
    return ArenaConfig(
        name=raw["name"], python=py,
        src_dirs=tuple(raw["src_dirs"]), assert_packages=tuple(raw["assert_packages"]),
        scope_files=tuple(raw["scope_files"]), pinned_commit=raw["pinned_commit"],
        shapes=tuple(raw["shapes"]), instance_dir=p.parent,
        venv_site=raw.get("venv_site", ""), repeats=int(raw.get("repeats", 1)),
        timeout_seconds=int(raw.get("timeout_seconds", 600)),
        seed_checks=int(raw.get("seed_checks", 7)), seed_small=int(raw.get("seed_small", 1234)),
        small_probes=int(raw.get("small_probes", 6)),
        target_dir=raw.get("target_dir", ""), reference_dir=raw.get("reference_dir", ""),
        adapter_file=raw.get("adapter_file", ""), config_file=str(p),
        extra={k: v for k, v in raw.items() if k not in known},
    )
