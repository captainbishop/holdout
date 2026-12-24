import runner

runner.check([
    ("several kinds", ["totals.py"], "1 pay 10\n2 fee 1\n3 pay -4\nbroken\n", "fee 1\npay 6"),
    ("an empty log", ["totals.py"], "", ""),
    ("a total of zero", ["totals.py"], "1 pay 5\n2 pay -5\n", "pay 0"),
])
