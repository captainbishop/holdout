Finish a Python 3 package that splits a bill. These files are already in `/app`:

`bill/money.py`

```python
def parse(text):
    """Turn "12.34" into 1234 cents."""
    whole, _, part = text.partition(".")
    return int(whole) * 100 + int(part.ljust(2, "0"))


def show(cents):
    """Turn 1234 cents into "12.34"."""
    return f"{cents // 100}.{cents % 100:02}"
```

`main.py`

```python
import sys

from bill.money import parse
from bill.report import lines
from bill.split import split

total, *people = sys.stdin.read().splitlines()
weights = {name: int(weight) for name, weight in (person.rsplit(" ", 1) for person in people)}
print("\n".join(lines(split(parse(total), weights))))
```

Write the two modules that are missing. Use only the standard library.

- `bill/split.py` has `split(cents, weights)`. `weights` maps each name to a positive whole number. Return a dict in the same order with each person's share in cents, in proportion to the weights. Round every share down, then hand out the cents left over one at a time, starting with the shares that lost the most to rounding. When two lost the same amount, the earlier name goes first.
- `bill/report.py` has `lines(shares)`. Return one line for each person: the name, padded with spaces to the longest name, then two spaces, then the amount from `show`. End with a line for `total`, padded the same way, which counts as a name when you work out the longest.
