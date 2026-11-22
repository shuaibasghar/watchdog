"""Small statistics helpers for repeated runs (no numpy needed)."""

import math
from collections.abc import Sequence

# Two-sided 95% critical values of Student's t for 1 to 10 degrees of freedom.
_T_95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228}


def mean_ci(values: Sequence[float]) -> tuple[float, float] | None:
    """Mean and the half width of its 95% confidence interval. None for no values.

    With one value there is no spread to estimate, so the half width is 0. For more than 11 values
    the normal value 1.96 is used.
    """
    if not values:
        return None
    n = len(values)
    mean = sum(values) / n
    if n == 1:
        return mean, 0.0
    variance = sum((v - mean) ** 2 for v in values) / (n - 1)
    t = _T_95.get(n - 1, 1.96)
    return mean, t * math.sqrt(variance / n)


def rate(hits: int, total: int) -> float | None:
    return None if total == 0 else hits / total
