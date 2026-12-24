import runner

LOG = "1 pay 10\n2 fee 1\n3 pay -4\n"
runner.check([
    ("a time between events", ["totals.py", "--since", "2"], LOG, "fee 1\npay -4"),
    ("a time after every event", ["totals.py", "--since", "9"], LOG, ""),
    ("no time", ["totals.py"], LOG, "fee 1\npay 6"),
])
