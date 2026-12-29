"""Keep the README, the specification and the security page true."""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from basanite import bench, cli, config, guardrails     # noqa: E402
from basanite.example import fixtures                   # noqa: E402

PAGES = ("README.md", "SPEC.md", "SECURITY.md", "CONTRIBUTING.md")


def page(name):
    return (ROOT / name).read_text(encoding="utf-8")


def first_column(name, header):
    """Return the code words in the first column of the table with this header."""
    table = page(name).split(f"| {header} |", 1)[1].split("\n\n", 1)[0]
    return re.findall(r"^\| `([^`]+)`", table, re.M)


def test_the_readme_names_every_change_of_the_example():
    assert first_column("README.md", "Change") == [f[0] for f in fixtures.FIXTURES]


def test_the_readme_lists_every_command():
    assert first_column("README.md", "Command") == list(cli.COMMANDS)


def test_the_readme_lists_every_required_setting():
    assert first_column("README.md", "Setting") == list(config.REQUIRED)


def test_the_specification_names_the_penalty_and_the_refusal():
    assert f"the value {int(bench.PENALTY)}" in page("SPEC.md")
    for command in ("checks", "bench"):
        assert f"| `{command}` | {guardrails.REFUSAL_EXIT} | Refused" in page("SPEC.md")
    assert f"| any | {guardrails.NOT_CHECKED_EXIT} | Not checked" in page("SPEC.md")


@pytest.mark.parametrize("name", PAGES)
def test_links_lead_to_files_of_the_repository(name):
    own = "https://github.com/master5d/basanite/blob/main/"
    for target in re.findall(r"\]\(([^)#\s]+)", page(name)):
        assert target.startswith("https://") and not target.startswith(own) or (ROOT / target.removeprefix(own)).is_file(), target


def test_each_promise_names_a_test_that_exists():
    table = page("SPEC.md").split("| Promise | Test |", 1)[1].split("\n\n", 1)[0]
    rows = [x for x in table.splitlines() if x.startswith("| ") and not x.startswith("| ---")]
    named = re.findall(r"\| `(test_\w+)` \|$", "\n".join(rows), re.M)
    tests = {t for f in (ROOT / "tests").glob("test_*.py")
             for t in re.findall(r"^def (test_\w+)", f.read_text(encoding="utf-8"), re.M)}
    assert rows and len(rows) == len(named) == len(set(named)), "a promise has no test of its own"
    assert set(named) <= tests
