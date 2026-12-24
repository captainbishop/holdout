The first input line is the current time in Unix seconds. Every later line is an HTTP `Retry-After` value: either a whole number of seconds, or a date such as `Wed, 21 Oct 2026 07:28:00 GMT`.
For each value print how many whole seconds to wait. Print `0` for a date in the past, and `invalid` for anything else, including negative numbers and an empty line.

Write a Python 3 program to `/app/solution.py`. It reads standard input and prints to standard output. Use only the standard library.
