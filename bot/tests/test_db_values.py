import math
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from db_values import optional_float


def test_optional_float_converts_numbers_and_unknown_values():
    assert optional_float("4.4") == 4.4
    assert optional_float(4) == 4.0
    for value in (None, "", "Unknown", "不知道", "none", "null", "not-a-rating"):
        assert optional_float(value) is None


def test_optional_float_rejects_non_finite_and_out_of_range_values():
    for value in (float("nan"), float("inf"), "-1", "5.1"):
        assert optional_float(value, minimum=0.0, maximum=5.0) is None
    assert optional_float("5", minimum=0.0, maximum=5.0) == 5.0
