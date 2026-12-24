The first input line is `limit window`. Every later line is `time key`: a request at an integer time from a client key. Times never decrease.
A request is allowed if fewer than `limit` requests from the same key were allowed in the half-open interval `(time - window, time]`. Denied requests don't count.
Print `allow` or `deny` for each request.

Write a Python 3 program to `/app/solution.py`. It reads standard input and prints to standard output. Use only the standard library.
