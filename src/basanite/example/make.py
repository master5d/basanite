"""Build a ready arena in a new folder."""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHAPES = [{"label": "few values", "n": 5000, "span": 50}, {"label": "many values", "n": 5000, "span": 5000}]


def git(root, *args):
    done = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=example", "-c", "user.email=example@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    if done.returncode != 0:
        raise SystemExit(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def make(folder: Path) -> Path:
    try:
        folder.mkdir(parents=True)
    except FileExistsError:
        raise SystemExit(f"{folder} exists already. Name a folder that does not exist yet.") from None
    reference = folder / "reference"
    (reference / "src").mkdir(parents=True)
    shutil.copyfile(HERE / "pairs.py", reference / "src" / "pairs.py")
    git(reference, "init", "-q")
    git(reference, "symbolic-ref", "HEAD", "refs/heads/main")      # the user can have another default name
    git(reference, "config", "core.autocrlf", "false")
    git(reference, "add", "src/pairs.py")
    git(reference, "commit", "-q", "-m", "The code before any change")
    git(reference, "worktree", "add", "-q", "-b", "agent", str((folder / "target").resolve()))
    for name in ("adapter.py", "fixtures.py"):
        shutil.copyfile(HERE / name, folder / name)
    config = folder / "basanite.json"
    config.write_text(json.dumps({
        "name": "pairs", "python": sys.executable, "src_dirs": ["src"], "assert_packages": ["pairs"],
        "scope_files": ["src/pairs.py"], "pinned_commit": git(reference, "rev-parse", "--short", "HEAD"),
        "shapes": SHAPES}, indent=2) + "\n", encoding="utf-8")
    return config


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="a folder that does not exist yet")
    print(make(parser.parse_args().folder))


if __name__ == "__main__":
    main()
