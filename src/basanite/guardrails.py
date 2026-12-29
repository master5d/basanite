"""Check that reference runs use the intended files.

Stop with exit code 4 if the reference is dirty or on the wrong commit.
Check the reference before and after it runs. Verify the adapter and
config before the reference runs too, since the target runs first and
has the current user's permissions.

A fresh Git index catches changes hidden by index flags. Check ignored
code separately because Python can import it. Remove cached bytecode
before running the code under test. Use OS-level isolation when the
target needs restricted access.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from importlib.machinery import all_suffixes
from pathlib import Path

REFUSAL_EXIT = 4
NOT_CHECKED_EXIT = 2


def run_command(command, argv: list[str]) -> None:
    """Run a command and end with code 2 if it could not finish.

    Code 1 means a real mismatch, so an error must never look like one.
    """
    for stream in (sys.stdout, sys.stderr):
        # A file name can hold characters that the console encoding lacks.
        stream.reconfigure(errors="backslashreplace")
    try:
        command(argv)
    except SystemExit as e:
        if not isinstance(e.code, str):
            raise
        print(e.code, file=sys.stderr)
        sys.exit(NOT_CHECKED_EXIT)
    except Exception as e:
        traceback.print_exc()
        print(f"NOT CHECKED. {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(NOT_CHECKED_EXIT)


def _git(repo: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=60, env=env)


def _fresh_status(repo: Path) -> subprocess.CompletedProcess:
    """Run Git status with a fresh index from HEAD to recheck file contents."""
    with tempfile.TemporaryDirectory(prefix="basanite-index-") as td:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(td) / "index")}
        built = _git(repo, "read-tree", "HEAD", env=env)
        if built.returncode != 0:
            return built
        return _git(repo, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none", env=env)


def drop_bytecode(root: Path, src_dirs: tuple[str, ...]) -> None:
    """Remove cached bytecode so Python runs code from the visible source."""
    for rel in src_dirs:
        for cache in sorted((Path(root) / rel).rglob("__pycache__")):
            if cache.is_symlink() or cache.is_junction():
                print(f"guard: REJECTED. {cache} links to another location. Remove the link and rerun.", file=sys.stderr)
                sys.exit(REFUSAL_EXIT)
            if cache.is_dir():
                try:
                    shutil.rmtree(cache)
                except OSError as e:
                    print(f"guard: REJECTED. Could not remove {cache}: {e}. Remove the folder and rerun.", file=sys.stderr)
                    sys.exit(REFUSAL_EXIT)


def ignored_importables(repo: Path, src_dirs: tuple[str, ...]) -> list[str]:
    """Find ignored source files that Python could import."""
    listed = _git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", *src_dirs)
    if listed.returncode != 0:
        return [f"git ls-files: {listed.stderr.strip()[:200]}"]
    suffixes = tuple(all_suffixes())
    # Treat directory entries as possible nested repositories whose contents Git did not inspect.
    return [name for name in listed.stdout.split("\0")
            if name.endswith((*suffixes, "/")) and "__pycache__" not in name.split("/")]


def assert_nothing_ignored(repo: Path, src_dirs: tuple[str, ...], label: str) -> None:
    hidden = ignored_importables(repo, src_dirs)
    if hidden:
        print(f"guard: {label}: REJECTED. Git could not rule out hidden importable code: "
              f"{', '.join(hidden[:5])}. Check ignored files and Git access, then rerun.", file=sys.stderr)
        sys.exit(REFUSAL_EXIT)


def assert_worktree_pristine(repo: Path, pinned_commit: str, label: str, src_dirs: tuple[str, ...] = ()) -> None:
    drop_bytecode(repo, src_dirs)      # The reference may create its own cache during a run.
    st = _fresh_status(repo)
    if src_dirs:
        assert_nothing_ignored(repo, src_dirs, label)
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    if st.returncode != 0 or st.stdout.strip():
        print(f"guard: {label}: REJECTED. Worktree is dirty or unreadable. Restore a clean checkout and rerun.\n"
              f"{st.stdout[:400]}", file=sys.stderr)
        sys.exit(REFUSAL_EXIT)
    if not pinned_commit or not head.startswith(pinned_commit):
        print(f"guard: {label}: REJECTED. HEAD is {head[:12]}. Check out {pinned_commit} and rerun.",
              file=sys.stderr)
        sys.exit(REFUSAL_EXIT)


def tracked_files(repo: Path) -> list[Path]:
    """List committed files from HEAD because the target can rewrite the index."""
    listed = _git(repo, "ls-tree", "-r", "-z", "--name-only", "HEAD")
    if listed.returncode != 0:
        print(f"guard: REJECTED. git ls-tree failed in {repo}: {listed.stderr.strip()[:200]}. Check the checkout and rerun.", file=sys.stderr)
        sys.exit(REFUSAL_EXIT)
    return [repo / name for name in listed.stdout.split("\0") if name]


def seal(*files: Path) -> dict[Path, str]:
    return {f: hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else "" for f in files}


def assert_sealed(sealed: dict[Path, str]) -> None:
    changed = [f.name for f, digest in seal(*sealed).items() if digest != sealed[f]]
    if changed:
        print(f"guard: REJECTED. Protected files changed during the run: {', '.join(changed[:5])}. Restore them and rerun.", file=sys.stderr)
        sys.exit(REFUSAL_EXIT)


# Git settings of the user must not change the format that this program reads.
PLAIN_DIFF = ("--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/")


def changes(repo: Path, pinned_commit: str) -> tuple[list[str], str]:
    """Return names and the diff from the pinned commit, including new files."""
    with tempfile.TemporaryDirectory(prefix="basanite-index-") as td:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(td) / "index")}
        for args in (("read-tree", pinned_commit), ("add", "--intent-to-add", "--", "."),
                     ("diff", "--name-only", "-z", "--no-ext-diff", "--ignore-submodules=none", pinned_commit),
                     ("diff", *PLAIN_DIFF, "--ignore-submodules=none", pinned_commit)):
            done = _git(repo, *args, env=env)
            if done.returncode != 0:
                raise RuntimeError(f"git {args[0]} failed in {repo}: {done.stderr.strip()[:200]}")
            if "-z" in args:
                names = [name for name in done.stdout.split("\0") if name]
        return names, done.stdout


def protected_hashes(instance_dir: Path, skip_names: tuple[str, ...] = ()) -> dict[str, str]:
    """Hash top-level setup files, leaving out the ledgers that can grow."""
    out: dict[str, str] = {}
    for p in sorted(instance_dir.iterdir()):
        if not p.is_file():
            continue
        n = p.name
        if n.startswith("autoresearch.") and n.endswith((".jsonl", ".md")):
            continue
        if n in skip_names:
            continue
        out[n] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return out


def diff_hashes(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """List changed, added and removed files by comparing saved hashes."""
    lines = []
    for name in sorted(set(before) | set(after)):
        b, a = before.get(name), after.get(name)
        if b != a:
            kind = "CHANGED" if (b and a) else ("ADDED" if a else "REMOVED")
            lines.append(f"{kind}: {name}")
    return lines


def tracked_file_hashes(repo: Path) -> dict[str, str]:
    """Hash all Git-tracked files, including files in subdirectories and ledgers.

    Use Git-style path separators so snapshots compare across platforms.
    """
    listed = _git(repo, "ls-files", "-z")
    if listed.returncode != 0:
        raise RuntimeError(f"git ls-files failed for {repo}: {listed.stderr.strip()}")
    out: dict[str, str] = {}
    for raw in listed.stdout.split("\0"):
        if not raw:
            continue
        rel = Path(raw)
        path = repo / rel
        if not path.is_file():
            raise RuntimeError(f"tracked file is missing: {raw}")
        out[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out
