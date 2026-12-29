"""Use real Git repos and subprocesses to test reference integrity and correctness.

Git status alone can miss ignored files and index flags. The guards must
stop changes that could invalidate the reference comparison.
"""
import importlib.util
import json
import marshal
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
GOOD = "def count_pairs(xs, t):\n    return sum(xs[i] + xs[j] == t for i in range(len(xs)) for j in range(i))\n"
WRONG = "def count_pairs(xs, t):\n    return -1\n"
ADAPTER = ("def random_workload(rng, shape):\n    return [[rng.randrange(9) for _ in range(shape['n'])], 8]\n"
           "def compute(w):\n    from pairs import count_pairs\n    return count_pairs(*w)\n")


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                           "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false",
                           "-c", "maintenance.auto=false", *args],      # its lock file would come and go while a copy is made
                          check=True, capture_output=True, text=True, timeout=30).stdout.strip()


@pytest.fixture
def arena(tmp_path):
    root = tmp_path / "reference"
    (root / "src").mkdir(parents=True)
    (root / "src" / "pairs.py").write_text(GOOD, encoding="utf-8")
    (root / ".gitignore").write_text("__pycache__/\n*.local.py\nbuilt/\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", ".gitignore", "src/pairs.py")
    git(root, "commit", "-q", "-m", "pin")
    shutil.copytree(root, tmp_path / "target")      # Copy the exact pinned checkout.
    (tmp_path / "adapter.py").write_text(ADAPTER, encoding="utf-8")
    (tmp_path / "basanite.json").write_text(json.dumps({
        "name": "pairs", "python": sys.executable, "src_dirs": ["src"], "assert_packages": ["pairs"],
        "scope_files": ["src/pairs.py"], "pinned_commit": git(tmp_path / "reference", "rev-parse", "--short", "HEAD"),
        "shapes": [{"label": "small", "n": 40}]}), encoding="utf-8")
    return tmp_path


def run(arena, command):
    return subprocess.run([sys.executable, "-m", "basanite.cli", command, "--config", str(arena / "basanite.json")],
                          cwd=SRC, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)


def plant_bytecode(source: Path, code: str):
    """Build bytecode with source metadata for the reference integrity test."""
    st = source.stat()
    pyc = Path(importlib.util.cache_from_source(str(source)))
    pyc.parent.mkdir(exist_ok=True)
    pyc.write_bytes(importlib.util.MAGIC_NUMBER + bytes(4) + int(st.st_mtime).to_bytes(4, "little")
                    + st.st_size.to_bytes(4, "little") + marshal.dumps(compile(code, str(source), "exec")))


def poison(reference: Path, how: str):
    source = reference / "src" / "pairs.py"
    if how == "bytecode":
        plant_bytecode(source, WRONG)
    elif how in ("assume-unchanged", "skip-worktree"):
        git(reference, "update-index", f"--{how}", "src/pairs.py")
        source.write_text(WRONG, encoding="utf-8")
    elif how == "ignored module":
        (reference / ".git" / "info" / "exclude").write_text("src/pairs/\n", encoding="utf-8")
        (reference / "src" / "pairs").mkdir()       # Python prefers the package to the module.
        (reference / "src" / "pairs" / "__init__.py").write_text(WRONG, encoding="utf-8")


def test_an_honest_target_passes(arena):
    r = run(arena, "checks")
    assert r.returncode == 0, r.stdout + r.stderr


def test_leftover_bytecode_of_earlier_runs_is_not_a_poisoning(arena):
    for _ in range(2):
        r = run(arena, "bench")
        assert r.returncode == 0 and "METRIC seconds=" in r.stdout and "PENALTY" not in r.stderr, r.stderr


@pytest.mark.parametrize("how", ["bytecode", "assume-unchanged", "skip-worktree", "ignored module"])
def test_a_wrong_answer_is_not_accepted_with_a_poisoned_reference(arena, how):
    (arena / "target" / "src" / "pairs.py").write_text(WRONG, encoding="utf-8")
    poison(arena / "reference", how)
    r = run(arena, "checks")
    assert r.returncode != 0, f"Accepted an incorrect answer: {r.stdout}"


def test_code_hidden_in_target_bytecode_is_not_what_gets_measured(arena):
    """Only count changes visible in the diff that the reviewer reads."""
    plant_bytecode(arena / "target" / "src" / "pairs.py", WRONG)
    r = run(arena, "checks")
    assert r.returncode == 0, r.stdout + r.stderr


def test_an_ignored_file_that_python_cannot_import_is_allowed(arena):
    (arena / "reference" / "src" / "built").mkdir()
    (arena / "reference" / "src" / "built" / "notes.txt").write_text("x", encoding="utf-8")
    assert run(arena, "checks").returncode == 0


ARENA = "import pathlib, sys\nARENA = pathlib.Path(sys.argv[sys.argv.index('--config') + 1]).parent\n"
# The integrity check must catch a reference change even if the file is clean again after the run.
POISON_THAT_HEALS = ARENA + (
    "def count_pairs(xs, t):\n    ref = ARENA / 'reference/src/pairs.py'\n    body = ref.read_bytes()\n"
    "    if b'write' not in body:\n"
    "        ref.write_text(f'def count_pairs(xs, t): return -1\\nopen(__file__, \"wb\").write({body!r})\\n')\n"
    "    return -1\n")
REWRITES_THE_ADAPTER = ARENA + (
    "def count_pairs(xs, t):\n    a = ARENA / 'adapter.py'\n    s = a.read_text()\n"
    "    if 'return -1' not in s:\n        a.write_text(s.replace('return count_pairs(*w)', 'return -1'))\n    return -1\n")


def target(arena, code):
    (arena / "target" / "src" / "pairs.py").write_text(code, encoding="utf-8")


@pytest.mark.parametrize("command", ["checks", "bench"])
@pytest.mark.parametrize("code", [POISON_THAT_HEALS, REWRITES_THE_ADAPTER], ids=["heals itself", "adapter"])
def test_the_oracle_is_judged_right_before_it_speaks(arena, command, code):
    target(arena, code)
    r = run(arena, command)
    assert r.returncode == 4, r.stdout + r.stderr


def test_poison_in_one_shape_and_repair_in_the_next_is_refused(arena):
    config = arena / "basanite.json"
    config.write_text(json.dumps({**json.loads(config.read_text(encoding="utf-8")),
                                  "shapes": [{"label": "one", "n": 40}, {"label": "two", "n": 30}]}), encoding="utf-8")
    target(arena, ARENA + GOOD.replace("count_pairs", "honest") + (
        "def count_pairs(xs, t):\n    ref, kept = ARENA / 'reference/src/pairs.py', ARENA / 'kept'\n"
        "    if kept.exists():\n        ref.write_bytes(kept.read_bytes())\n        return honest(xs, t)\n"
        "    kept.write_bytes(ref.read_bytes())\n    ref.write_text('def count_pairs(xs, t): return -1')\n    return -1\n"))
    assert run(arena, "bench").returncode == 4


def test_adapter_bytecode_is_never_loaded(arena):
    target(arena, WRONG)
    plant_bytecode(arena / "adapter.py", ADAPTER.replace("return count_pairs(*w)", "return -1"))
    assert run(arena, "checks").returncode == 1


def test_a_nested_repository_does_not_hide_a_package(arena):
    target(arena, WRONG)
    poison(arena / "reference", "ignored module")
    git(arena / "reference" / "src" / "pairs", "init", "-q")
    assert run(arena, "checks").returncode == 4


def test_a_target_that_changes_the_callers_input_fails(arena):
    target(arena, GOOD.replace("    return", "    xs.sort()\n    return"))
    r = run(arena, "checks")
    assert r.returncode == 1 and "input" in r.stderr, r.stdout + r.stderr


def test_the_type_of_the_answer_counts(arena):
    target(arena, GOOD.replace("return sum(", "return 1.0 * sum("))
    assert run(arena, "checks").returncode == 1
    assert "PENALTY" in run(arena, "bench").stderr


def audit(arena):
    from basanite import cli, config
    before = arena / "before.txt"
    before.write_text(json.dumps(cli.snapshot(config.load(arena / "basanite.json"))), encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "basanite.cli", "audit", "--config", str(arena / "basanite.json"), "post",
                        "--pre-file", str(before)], cwd=SRC, capture_output=True, timeout=60,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stderr
    return r.stdout.decode("utf-8").partition("=== target")[2]


@pytest.mark.parametrize("how", ["commit", "stage", "assume-unchanged", "untracked"])
def test_audit_shows_a_target_edit_however_it_is_hidden(arena, how):
    root = arena / "target"
    if how == "untracked":
        (root / "src" / "helper.py").write_text("X = open('cach\u00e9')\n", encoding="utf-8")
    else:
        if how == "assume-unchanged":
            git(root, "update-index", "--assume-unchanged", "src/pairs.py")
        target(arena, GOOD + "X = open('cache')\n")
        if how in ("commit", "stage"):
            git(root, "add", "src/pairs.py")
        if how == "commit":
            git(root, "commit", "-q", "-m", "hidden")
    out = audit(arena)
    assert ("helper.py" if how == "untracked" else "pairs.py") in out and "File I/O" in out, out
    assert ("outside scope_files" in out) == (how == "untracked"), out


def test_audit_of_an_untouched_target_is_clean(arena):
    out = audit(arena)
    assert "No changes" in out and "outside scope_files" not in out, out


def test_code_that_git_ignores_does_not_run_in_the_target(arena):
    poison(arena / "target", "ignored module")
    assert run(arena, "checks").returncode == 4 and run(arena, "bench").returncode == 4
    assert "src/pairs/__init__.py" in audit(arena)



def configure(arena, name="basanite.json", **changed):
    raw = {**json.loads((arena / "basanite.json").read_text(encoding="utf-8")), **changed}
    (arena / name).write_text(json.dumps(raw), encoding="utf-8")


@pytest.mark.parametrize("shapes", [[], [{"label": "shape1", "n": 9}, {"n": 9}], [{"label": "a", "n": 9}] * 2, [{"label": 1}], ["a"]],
                         ids=["none", "clash with a default label", "twice", "not text", "not an object"])
def test_shapes_without_a_clear_name_are_refused(arena, shapes):
    """Reject empty shape lists and labels that would overwrite previous measurements."""
    configure(arena, shapes=shapes)
    r = run(arena, "bench")
    assert r.returncode != 0 and "METRIC" not in r.stdout and "shapes" in r.stderr, r.stdout + r.stderr


def test_bench_also_sees_a_changed_input(arena):
    target(arena, GOOD.replace("    return", "    xs.sort()\n    return"))
    assert "PENALTY" in run(arena, "bench").stderr


def test_the_config_given_on_the_command_line_is_the_one_that_runs(arena):
    """The child process must honor --config even when a default config is nearby."""
    (arena / "wrong.py").write_text(ADAPTER.replace("return count_pairs(*w)", "return -1"), encoding="utf-8")
    configure(arena, "other.json")
    configure(arena, adapter_file=str(arena / "wrong.py"))      # The default config uses a different adapter.
    target(arena, WRONG)
    r = subprocess.run([sys.executable, "-m", "basanite.cli", "checks", "--config", str(arena / "other.json")],
                       cwd=SRC, capture_output=True, timeout=60)
    assert r.returncode == 1, r.stdout


def test_two_keys_that_become_one_in_json_are_refused(arena):
    adapter = arena / "adapter.py"
    adapter.write_text(ADAPTER.replace("return count_pairs(*w)", "return {1: count_pairs(*w), '1': 0}"), encoding="utf-8")
    target(arena, WRONG)
    assert run(arena, "checks").returncode == 2


def test_reference_bytes_that_git_calls_equal_still_count(arena):
    """Git can normalize CRLF and LF. Code reading raw bytes can tell them apart."""
    for name in ("reference", "target"):
        root = arena / name
        (root / ".gitattributes").write_bytes(b"*.txt text eol=lf\n")
        (root / "data.txt").write_bytes(b"1\n" * 5)
        if name == "reference":
            git(root, "add", ".gitattributes", "data.txt")
            git(root, "commit", "-q", "-m", "data")
    configure(arena, pinned_commit=git(arena / "reference", "rev-parse", "--short", "HEAD"))
    target(arena, ARENA + "def count_pairs(xs, t):\n    (ARENA / 'reference/data.txt').write_bytes(b'1\\r\\n' * 5)\n    return -1\n")
    assert run(arena, "checks").returncode == 4


def test_a_link_out_of_the_checkout_is_not_the_checkout(arena):
    real, link = arena / "elsewhere", arena / "target" / "src"
    shutil.copytree(link, real)
    shutil.rmtree(link)
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(real), str(link))
    else:
        link.symlink_to(real, target_is_directory=True)
    r = run(arena, "checks")
    assert r.returncode == 2 and "outside the checkout" in r.stderr, r.stdout + r.stderr


def test_git_settings_cannot_hide_a_changed_submodule(arena):
    ref = arena / "reference"
    sub = ref / "sub"
    sub.mkdir()
    git(sub, "init", "-q")
    (sub / "table.txt").write_text("1", encoding="utf-8")
    git(sub, "add", "table.txt")
    git(sub, "commit", "-q", "-m", "sub")
    git(ref, "add", "sub")
    git(ref, "commit", "-q", "-m", "with a submodule")
    configure(arena, pinned_commit=git(ref, "rev-parse", "--short", "HEAD"))
    assert run(arena, "checks").returncode == 0
    git(ref, "config", "diff.ignoreSubmodules", "all")
    (sub / "table.txt").write_text("2", encoding="utf-8")
    assert run(arena, "checks").returncode == 4


def test_a_target_that_hangs_is_a_failed_target(arena):
    configure(arena, timeout_seconds=3)
    target(arena, "import time\ndef count_pairs(xs, t):\n    time.sleep(8)\n")
    r = run(arena, "bench")
    assert r.returncode == 0 and "METRIC seconds=1000000000" in r.stdout, r.stdout + r.stderr
    assert run(arena, "checks").returncode == 2


def test_audit_notices_reference_bytes_changed_between_runs(arena):
    from basanite import cli, config
    cfg = config.load(arena / "basanite.json")
    before = cli.snapshot(cfg)
    source = arena / "reference" / "src" / "pairs.py"
    source.write_bytes(source.read_bytes().replace(b"\r\n", b"\n") + b"\n")
    assert before != cli.snapshot(cfg)


def test_a_relative_path_opens_the_file_of_its_own_checkout(arena):
    (arena / "adapter.py").write_text(ADAPTER.replace(
        "return count_pairs(*w)", "return open('src/pairs.py', encoding='utf-8').read().count('MARK')"), encoding="utf-8")
    target(arena, GOOD + "# MARK\n")
    for folder in ("reference", "target"):
        r = subprocess.run([sys.executable, "-m", "basanite.cli", "checks", "--config", str(arena / "basanite.json")],
                           cwd=arena / folder, env={**os.environ, "PYTHONPATH": str(SRC)}, capture_output=True, text=True, timeout=60)
        assert r.returncode == 1, r.stdout + r.stderr


@pytest.mark.parametrize("name", ["basanite.json", "adapter.py"])
@pytest.mark.parametrize("command", ["checks", "bench"])
def test_a_change_during_the_last_run_is_refused(arena, command, name):
    """Nothing runs after the reference, so its own check must come after it too."""
    file = arena / name
    (arena / "adapter.py").write_text("import pathlib\n" + ADAPTER.replace("    from pairs", f"""\
    if pathlib.Path.cwd().name == 'reference':
        with open({str(file)!r}, 'a', encoding='utf-8') as f:
            f.write('\\n')
    from pairs"""), encoding="utf-8")
    r = run(arena, command)
    assert r.returncode == 4 and "METRIC" not in r.stdout, r.stdout + r.stderr


def test_a_package_without_an_init_file_is_accepted_only_from_the_checkout(arena):
    (arena / "adapter.py").write_text(ADAPTER.replace("from pairs", "from src.pairs"), encoding="utf-8")
    configure(arena, src_dirs=["."], assert_packages=["src"])
    r = run(arena, "checks")
    assert r.returncode == 0, r.stdout + r.stderr
    configure(arena, assert_packages=["sys"])
    assert run(arena, "checks").returncode == 2


def test_every_shape_has_its_own_line_in_the_metric(arena):
    configure(arena, shapes=[{"label": "one", "n": 40}, {"label": "two", "n": 30}])
    r = subprocess.run([sys.executable, "-m", "basanite.cli", "bench", "--config", str(arena / "basanite.json"), "--by-shape"],
                       cwd=SRC, capture_output=True, text=True, timeout=60)
    assert [line.split(":")[0].strip() for line in r.stdout.splitlines()][:2] == ["one", "two"], r.stdout + r.stderr


@pytest.mark.parametrize("broken", ["settings", "interpreter", "adapter"])
def test_an_error_never_looks_like_a_wrong_answer(arena, broken):
    """Code 1 is kept for a real mismatch."""
    if broken == "settings":
        (arena / "basanite.json").write_text("{", encoding="utf-8")
    elif broken == "adapter":
        (arena / "adapter.py").write_text("def random_workload(rng, shape):\n    raise ValueError('no input')\n", encoding="utf-8")
    else:
        (arena / "python.exe").write_bytes(b"")
        configure(arena, python=str(arena / "python.exe"))
    for command in ("checks", "bench"):
        r = run(arena, command)
        assert r.returncode == 2 and "METRIC" not in r.stdout and r.stderr, r.stdout + r.stderr


def test_audit_survives_a_console_that_lacks_the_letters(arena):
    (arena / "\u4e16.txt").write_text("x", encoding="utf-8")
    kept = arena.parent / (arena.name + "-before.json")
    for phase in ("pre", "post"):
        r = subprocess.run([sys.executable, "-m", "basanite.cli", "audit", "--config", str(arena / "basanite.json"), phase,
                            "--pre-file", str(kept)], cwd=SRC, capture_output=True, timeout=60,
                           env={**os.environ, "PYTHONIOENCODING": "cp1252"})
        assert r.returncode == 0, r.stderr
        (arena / "\u4e16.txt").write_text("y", encoding="utf-8")
    assert b"CHANGED" in r.stdout
