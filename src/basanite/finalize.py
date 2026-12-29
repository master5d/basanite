"""Plan separate Git branches for experiments so each change can be reviewed on its own.

  basanite finalize [--repo .] [--base main] [--prefix finalize/]
                    [--group-overlapping] [--apply] [--json] EXP...

EXP accepts [name=]REV or [name=]A..B. A local branch uses the diff from
its merge base with the base branch. A commit uses the diff from its
parent. An explicit range uses the diff between the two endpoints.

Experiments that share a file conflict by default. Use --group-overlapping
to put related experiments on one branch, one commit per experiment in
argument order.

The default dry run tests all patches in a temporary index. --apply
checks the full plan before creating local branches.

The final status line is FINALIZE: PLAN OK n, FINALIZE: APPLIED n,
FINALIZE: CONFLICT k or FINALIZE: ERROR. Exit code 0 means success.
Exit code 2 means an input or Git error. Exit code 5 means a conflict
such as a shared file, an existing branch or a patch that cannot apply.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .guardrails import PLAIN_DIFF

EXIT_OK, EXIT_INPUT, EXIT_CONFLICT = 0, 2, 5


class FinalizeError(Exception):
    """Report an input or Git error with exit code 2."""


def git(repo: Path, *args: str, stdin: bytes | None = None,
        env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-C", str(repo), *args], input=stdin,
                       capture_output=True, env=env, timeout=120)
    if check and r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip()
        raise FinalizeError(f"git {' '.join(args)}: {err or f'rc={r.returncode}'}")
    return r


def _out(repo: Path, *args: str) -> str:
    return git(repo, *args).stdout.decode("utf-8", "replace").strip()


def _rev(repo: Path, rev: str) -> str:
    r = git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}", check=False)
    if r.returncode != 0:
        raise FinalizeError(f"Not a commit: {rev!r}. Check the Git revision.")
    return r.stdout.decode().strip()


def _is_branch(repo: Path, rev: str) -> bool:
    return git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{rev}",
               check=False).returncode == 0


def _taken_by(repo: Path, branch: str) -> str:
    """Return the branch that blocks this name. Git cannot keep both a and a/b."""
    listed = _out(repo, "for-each-ref", "--format=%(refname)", "refs/heads/").splitlines()
    for name in (ref.removeprefix("refs/heads/") for ref in listed):
        if name == branch or name.startswith(branch + "/") or branch.startswith(name + "/"):
            return name
    return ""


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-.") or "exp"


@dataclass
class Experiment:
    name: str
    spec: str
    start: str          # Diff starts here and ends at tip.
    tip: str
    files: list[str] = field(default_factory=list)


@dataclass
class Unit:
    """A planned branch for one experiment or an explicit group."""
    branch: str
    base: str           # Merge base for the planned branch
    experiments: list[Experiment]
    clean: bool = True
    reason: str = ""


def parse_experiment(repo: Path, base_sha: str, raw: str) -> Experiment:
    name, _, spec = raw.rpartition("=") if "=" in raw else ("", "", raw)
    spec = spec.strip()
    if not spec:
        raise FinalizeError(f"Empty experiment: {raw!r}. Pass a revision or a range.")
    if ".." in spec:
        if "..." in spec:
            raise FinalizeError(f"Unsupported symmetric range: {spec!r}. Use A..B.")
        a, b = spec.split("..", 1)
        start, tip = _rev(repo, a), _rev(repo, b)
        default = b
    elif _is_branch(repo, spec):
        tip = _rev(repo, spec)
        start = _out(repo, "merge-base", base_sha, tip)
        default = spec
    else:
        tip = _rev(repo, spec)
        parents = _out(repo, "rev-list", "--parents", "-n", "1", tip).split()[1:]
        if len(parents) != 1:
            raise FinalizeError(f"{spec}: commit has {len(parents)} parents. Pass an explicit range A..B.")
        start = parents[0]
        default = f"exp-{tip[:7]}"
    listed = git(repo, "diff", "--no-renames", "--name-only", "-z", "--ignore-submodules=none", start, tip).stdout
    files = [name for name in listed.decode("utf-8", "replace").split("\0") if name]
    if not files:
        raise FinalizeError(f"{spec}: empty diff. Pass a revision or range with changes.")
    return Experiment(name=_slug(name or default), spec=spec, start=start, tip=tip,
                      files=sorted(files))


def find_overlaps(exps: list[Experiment]) -> dict[str, list[str]]:
    """Map shared files to the experiments that change them."""
    owners: dict[str, list[str]] = {}
    for e in exps:
        for f in e.files:
            owners.setdefault(f, []).append(e.name)
    return {f: names for f, names in sorted(owners.items()) if len(names) > 1}


def _groups(exps: list[Experiment]) -> list[list[Experiment]]:
    """Group experiments connected by shared files, in argument order."""
    parent = list(range(len(exps)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen: dict[str, int] = {}
    for i, e in enumerate(exps):
        for f in e.files:
            if f in seen:
                parent[find(i)] = find(seen[f])
            else:
                seen[f] = i
    out: dict[int, list[Experiment]] = {}
    for i, e in enumerate(exps):
        out.setdefault(find(i), []).append(e)
    return sorted(out.values(), key=lambda g: exps.index(g[0]))


def _patch(repo: Path, e: Experiment) -> bytes:
    return git(repo, "diff", *PLAIN_DIFF, "--binary", "--no-renames", "--full-index", "--ignore-submodules=none",
               "-U3", e.start, e.tip).stdout


def _build(repo: Path, unit: Unit, commit: bool) -> str | None:
    """Apply a branch's patches to its base in a temporary index.

    Raise FinalizeError if a patch fails. When commit is true, create one
    commit per experiment and return the tip SHA.
    """
    with tempfile.TemporaryDirectory(prefix="basanite-finalize-") as td:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(td) / "index")}
        git(repo, "read-tree", unit.base, env=env)
        head = unit.base
        for e in unit.experiments:
            r = git(repo, "apply", "--cached", "--binary", "--whitespace=nowarn", "-", stdin=_patch(repo, e),
                    env=env, check=False)
            if r.returncode != 0:
                msg = r.stderr.decode("utf-8", "replace").strip().splitlines()
                raise FinalizeError(f"{e.name}: patch does not apply to {unit.base[:12]}. Review the diff: "
                                    f"{msg[-1] if msg else 'rc=%d' % r.returncode}")
            if not commit:
                continue
            tree = git(repo, "write-tree", env=env).stdout.decode().strip()
            meta = _out(repo, "log", "-1", "--format=%an%x00%ae%x00%aI%x00%B", e.tip)
            an, ae, ad, body = meta.split("\x00", 3)
            msg = (f"{body.strip()}\n\nfinalize: {e.name} = {e.start[:12]}..{e.tip[:12]}\n")
            cenv = {**env, "GIT_AUTHOR_NAME": an, "GIT_AUTHOR_EMAIL": ae, "GIT_AUTHOR_DATE": ad}
            head = git(repo, "commit-tree", tree, "-p", head, stdin=msg.encode("utf-8"),
                       env=cenv).stdout.decode().strip()
        return head if commit else None


def plan(repo: Path, base: str, raw: list[str], prefix: str = "finalize/",
         group_overlapping: bool = False) -> dict:
    """Build the plan without changing the repository."""
    if not raw:
        raise FinalizeError("Pass at least one experiment")
    base_sha = _rev(repo, base)
    exps = [parse_experiment(repo, base_sha, r) for r in raw]
    names = [e.name for e in exps]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise FinalizeError(f"Duplicate experiment names: {', '.join(dup)}. Use name=REV to give each a unique name.")
    overlaps = find_overlaps(exps)
    units: list[Unit] = []
    if not overlaps or group_overlapping:
        for g in _groups(exps):
            mb = _out(repo, "merge-base", "--octopus", base_sha, *[e.tip for e in g])
            br = prefix + "+".join(e.name for e in g)
            u = Unit(branch=br, base=mb, experiments=g)
            if git(repo, "check-ref-format", f"refs/heads/{br}", check=False).returncode != 0:
                u.clean, u.reason = False, f"Git does not allow the branch name {br}. Choose a different name or prefix."
            elif taken := _taken_by(repo, br):
                u.clean, u.reason = False, f"Branch {taken} already exists. Choose a different name or prefix."
            else:
                try:
                    _build(repo, u, commit=False)
                except FinalizeError as ex:
                    u.clean, u.reason = False, str(ex)
            units.append(u)
    ok = (not overlaps or group_overlapping) and all(u.clean for u in units)
    return {"base": base, "base_sha": base_sha, "experiments": exps,
            "overlaps": overlaps, "grouped": group_overlapping, "units": units, "ok": ok}


def apply(repo: Path, p: dict) -> list[tuple[str, str]]:
    """Create local branches from an approved plan."""
    if not p["ok"]:
        raise FinalizeError("Resolve the conflicts in the plan before creating branches")
    built = [(u.branch, _build(repo, u, commit=True)) for u in p["units"]]
    # One transaction: Git creates all branches or none.
    git(repo, "update-ref", "--stdin", stdin="".join(f"create refs/heads/{br} {sha}\n" for br, sha in built).encode("utf-8"))
    return built


def format_plan(p: dict) -> str:
    lines = [f"Base: {p['base']} ({p['base_sha'][:12]})",
             f"Experiments: {len(p['experiments'])}"]
    for e in p["experiments"]:
        lines.append(f"  {e.name}: {e.spec} → {e.start[:12]}..{e.tip[:12]}, "
                     f"{len(e.files)} files: {', '.join(e.files)}")
    if p["overlaps"]:
        lines.append("CONFLICT: Shared files")
        for f, names in p["overlaps"].items():
            lines.append(f"  Shared file {f}: experiments {', '.join(names)}")
        if not p["grouped"]:
            lines.append("  Use --group-overlapping to plan one branch per group of overlapping experiments.")
    for u in p["units"]:
        mark = "OK" if u.clean else f"REJECTED: {u.reason}"
        lines.append(f"Branch {u.branch} from {u.base[:12]} ← "
                     f"{', '.join(e.name for e in u.experiments)} [{mark}]")
    return "\n".join(lines)


def _plan_json(p: dict) -> dict:
    return {"base": p["base"], "base_sha": p["base_sha"], "ok": p["ok"],
            "grouped": p["grouped"], "overlaps": p["overlaps"],
            "experiments": [{"name": e.name, "spec": e.spec, "start": e.start,
                             "tip": e.tip, "files": e.files} for e in p["experiments"]],
            "units": [{"branch": u.branch, "base": u.base, "clean": u.clean,
                       "reason": u.reason,
                       "experiments": [e.name for e in u.experiments]} for u in p["units"]]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="basanite finalize", allow_abbrev=False,
                                 description="Plan Git branches for accepted experiments. Dry run by default.",
                                 epilog=f"Exit codes are {EXIT_OK} for success, "
                                        f"{EXIT_INPUT} for an input or Git error, "
                                        f"and {EXIT_CONFLICT} for a conflict.")
    ap.add_argument("experiments", nargs="+", metavar="EXP",
                    help="[name=]REV (branch or commit) or [name=]A..B")
    ap.add_argument("--repo", default=".", help="experiment repository (default: current directory)")
    ap.add_argument("--base", default="main", help="base branch for the plan")
    ap.add_argument("--prefix", default="finalize/", help="prefix for new branch names")
    ap.add_argument("--group-overlapping", action="store_true",
                    help="group experiments that share files on one branch")
    ap.add_argument("--apply", action="store_true",
                    help="create local branches")
    ap.add_argument("--json", action="store_true", help="write the plan as JSON to stdout")
    a = ap.parse_args(argv)
    repo = Path(a.repo)
    try:
        p = plan(repo, a.base, a.experiments, a.prefix, a.group_overlapping)
    except FinalizeError as ex:
        print(f"Error: {ex}", file=sys.stderr)
        print("FINALIZE: ERROR")
        return EXIT_INPUT
    # In JSON mode, send status lines and notes to stderr so stdout stays valid JSON.
    say = (lambda m: print(m, file=sys.stderr)) if a.json else print
    if a.json:
        print(json.dumps(_plan_json(p), ensure_ascii=False, indent=2))
    else:
        print(format_plan(p))
    if not p["ok"]:
        n = len(p["overlaps"]) if p["overlaps"] and not p["grouped"] else \
            sum(not u.clean for u in p["units"])
        say(f"FINALIZE: CONFLICT {n}")
        return EXIT_CONFLICT
    if not a.apply:
        say("Dry run. Use --apply to create the local branches.")
        say(f"FINALIZE: PLAN OK {len(p['units'])}")
        return EXIT_OK
    try:
        built = apply(repo, p)
    except FinalizeError as ex:
        print(f"Error: {ex}", file=sys.stderr)
        say("FINALIZE: ERROR")
        return EXIT_INPUT
    for br, sha in built:
        say(f"Created local branch {br} at {sha[:12]}")
    say(f"FINALIZE: APPLIED {len(built)}")
    return EXIT_OK

if __name__ == "__main__":
    sys.exit(main())
