Each line of an event log is `time kind amount`: a whole number of seconds, a word, and a whole number that may be negative. Fields are separated by one or more spaces.

Write a Python 3 module to `/app/events.py` with one function, `read(lines)`. It takes an iterable of strings and yields a `(time, kind, amount)` tuple for each valid line, with the numbers as integers. Skip blank lines, lines with too few or too many fields, and lines whose numbers aren't whole. Use only the standard library.
