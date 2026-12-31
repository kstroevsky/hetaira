"""Transparent worked examples. Run from repository root with Python 3."""
from fractions import Fraction as F
from itertools import product


def limits(yes, unresolved, eligible):
    if eligible is None or eligible == 0:
        return None
    if not 0 <= yes <= yes + unresolved <= eligible:
        raise ValueError("inconsistent units")
    return F(yes, eligible), F(yes + unresolved, eligible)


def difference(before, after):
    if before is None or after is None:
        return None
    return after[0] - before[1], after[1] - before[0]


early = [(72, 90), (2, 10)]
late = [(9, 10), (27, 90)]
pooled = [F(sum(x for x, _ in period), sum(n for _, n in period)) for period in (early, late)]
within = mix = F(0)
for (a, n), (b, m) in zip(early, late, strict=True):
    within += F(n + m, 200) * (F(b, m) - F(a, n))
    mix += (F(a, n) + F(b, m)) / 2 * F(m - n, 100)
assert within == F(10, 100) and mix == F(-48, 100)
assert pooled[1] - pooled[0] == within + mix == F(-38, 100)
print("within, composition, total change (pp)", within * 100, mix * 100, (within + mix) * 100)

# Known opportunity sets with independent unresolved outcomes. One record per question.
possible = []
for a, b in product(range(5), range(2)):
    possible.append(F(6 + b, 10) - F(4 + a, 10))
bounds = difference(limits(4, 4, 10), limits(6, 1, 10))
assert bounds == (min(possible), max(possible)) == (F(-2, 10), F(3, 10))
assert difference(limits(0, 0, 0), limits(2, 0, 4)) is None
assert limits(2, 0, None) is None
print("unresolved outcome difference bounds (pp)", *(b * 100 for b in bounds))
