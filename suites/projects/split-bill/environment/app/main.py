import sys

from bill.money import parse
from bill.report import lines
from bill.split import split

total, *people = sys.stdin.read().splitlines()
weights = {name: int(weight) for name, weight in (person.rsplit(" ", 1) for person in people)}
print("\n".join(lines(split(parse(total), weights))))
