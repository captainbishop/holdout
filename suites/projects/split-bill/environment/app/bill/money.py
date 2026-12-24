def parse(text):
    """Turn "12.34" into 1234 cents."""
    whole, _, part = text.partition(".")
    return int(whole) * 100 + int(part.ljust(2, "0"))


def show(cents):
    """Turn 1234 cents into "12.34"."""
    return f"{cents // 100}.{cents % 100:02}"
