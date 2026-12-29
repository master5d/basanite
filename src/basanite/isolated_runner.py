"""Run a workload in a separate Python process.

Use the configured interpreter with
`<python> -I isolated_runner.py --config <basanite.json> --root <checkout>`.
Isolated mode ignores user site packages, Python environment variables
and the current directory. The runner puts checkout source directories
ahead of the configured site-packages path. This lets the target use
virtual environment dependencies while guarding against imports from an
editable install pointing at a different checkout.

Stdin takes a JSON list of workloads. Stdout returns a JSON pair of
results and final inputs so callers can check changes to inputs too.
The adapter must provide compute(workload) and return a canonical result
that can be encoded as JSON. It must also provide
random_workload(rng, shape) to generate workloads.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys


def load_adapter(path: str):
    """Load the adapter from source to match the file under review."""
    spec = importlib.util.spec_from_file_location("basanite_adapter", path)
    mod = importlib.util.module_from_spec(spec)
    with open(path, "rb") as source:
        exec(compile(source.read(), path, "exec"), mod.__dict__)
    return mod


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()

    cfg = json.loads(open(args.config, encoding="utf-8").read())
    root = os.path.abspath(args.root)
    arena = os.path.dirname(os.path.abspath(args.config))
    for rel in reversed(cfg["src_dirs"]):
        sys.path.insert(0, os.path.join(root, rel))
    if cfg.get("venv_site"):
        sys.path.append(os.path.join(arena, cfg["venv_site"]))

    adapter_path = os.path.join(arena, cfg.get("adapter_file") or "adapter.py")
    if not os.path.isfile(adapter_path):
        print(f"isolated_runner: adapter missing at {adapter_path}. Check the adapter path in the config.", file=sys.stderr)
        sys.exit(3)
    adapter = load_adapter(adapter_path)

    import importlib
    for name in cfg["assert_packages"]:
        mod = importlib.import_module(name)
        # Resolve symlinks before checking whether the import is inside the checkout.
        # A package without __init__.py has no file, only a list of folders.
        found = [mod.__file__] if getattr(mod, "__file__", None) else list(getattr(mod, "__path__", []))
        inside = os.path.normcase(os.path.realpath(root))
        outside = [loc for loc in map(os.path.realpath, found)
                   if not (os.path.normcase(loc) + os.sep).startswith(inside + os.sep)]
        if outside or not found:
            print(f"isolated_runner: imported {name} from {', '.join(outside) or 'Python itself'}, outside the checkout at {root}. "
                  f"Fix the import path and rerun.", file=sys.stderr)
            sys.exit(3)

    reqs = json.load(sys.stdin)
    results = [adapter.compute(r) for r in reqs]
    json.dump([results, reqs], sys.stdout)


if __name__ == "__main__":
    main()
