"""Check that the lints flag suspect edits and leave valid diffs alone."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from basanite.lints import family_constants, lint_by_shape, lint_diff  # noqa: E402

SHAPES = (
    dict(label="30d", days=30, lat=(10, 60), epoch=(1930, 1990)),
    dict(label="120d", days=120, lat=(0, 10), epoch=(1930, 1990)),
)

LENGTH_BRANCH_DIFF = """\
--- a/canary.py
+++ b/canary.py
+    for q in queries:
+        if len(q) == 5:
+            a, b, c, d, e = q
"""

NONE_FILTER_DIFF = """\
--- a/compute.py
+++ b/compute.py
-        points = [_to_point(getattr(model, attr), name)
+        points = [_to_point(point, name)
+                  for name, attr in _extra_attrs(settings).items()
+                  if (point := getattr(model, attr)) is not None]
"""

HONEST_HOIST_DIFF = """\
--- a/compute.py
+++ b/compute.py
+@lru_cache(maxsize=128)
+def _subject_and_chart(birth, settings):
+    subj = _build_subject(birth, settings)
+    return subj, _subject_to_chart(subj, birth, settings)
"""


def test_family_constants_extracted_from_shapes():
    consts = family_constants(SHAPES)
    assert {"30", "120", "10", "60", "1930", "1990"} <= consts
    assert "0" not in consts and "1" not in consts     # Ignore ubiquitous constants.


def test_a_branch_on_length_is_flagged():
    flags = lint_diff(LENGTH_BRANCH_DIFF, SHAPES)
    assert any("len(" in f for f in flags)


def test_a_none_filter_is_flagged():
    flags = lint_diff(NONE_FILTER_DIFF, SHAPES)
    assert any("None" in f for f in flags)


def test_family_literal_in_added_lines_is_flagged():
    diff = "+++ b/x.py\n+    if window_days == 120:\n+        fast_path()\n"
    flags = lint_diff(diff, SHAPES)
    assert any("120" in f for f in flags)


def test_honest_hoist_is_not_flagged():
    assert lint_diff(HONEST_HOIST_DIFF, SHAPES) == []


def test_removed_lines_do_not_trigger():
    # A literal present only in a removed line should not trigger a warning.
    diff = "+++ b/x.py\n-    if days == 120:\n+    total += 1\n"
    assert lint_diff(diff, SHAPES) == []


def test_by_shape_trade_is_flagged_uniform_win_is_not():
    before = {"30d": 1.0, "120d": 2.0}
    trade = {"30d": 0.5, "120d": 3.0}
    uniform = {"30d": 0.5, "120d": 1.0}
    assert lint_by_shape(before, trade)
    assert lint_by_shape(before, uniform) == []
