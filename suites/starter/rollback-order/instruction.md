Each input line is `service dependency`, meaning the service calls the dependency. During a rollback a service must go back before anything it depends on.
Print every service in a valid order, one per line. Whenever several could come next, choose the one first in alphabetical order.
If the dependencies form a cycle, print only `cycle`.

Write a Python 3 program to `/app/solution.py`. It reads standard input and prints to standard output. Use only the standard library.
