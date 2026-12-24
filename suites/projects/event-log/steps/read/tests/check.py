import runner

LOG = ["5 pay 10", "", "  7   refund  -3 ", "8 pay", "9 pay 1 2", "x pay 4", "10 pay 1.5", "11 fee 0"]
runner.check([
    ("valid and invalid lines", ["-c", f"import events; print(list(events.read({LOG!r})))"], "",
     "[(5, 'pay', 10), (7, 'refund', -3), (11, 'fee', 0)]"),
    ("no lines", ["-c", "import events; print(list(events.read([])))"], "", "[]"),
    ("one line at a time", ["-c", "import events, itertools; print(next(iter(events.read(itertools.repeat('1 a 2')))))"], "", "(1, 'a', 2)"),
])
