A payments API is running at the address in the environment variable `API_URL`. `GET /payments?page=1` returns JSON like this:

```json
{"payments": [{"id": 0, "lamports": 5000}], "next": 2}
```

`next` is the number of the next page, or `null` on the last one. The API sometimes answers 503 with a `Retry-After` header, which says how many seconds to wait before you ask again.

Write a Python 3 program to `/app/client.py` that reads every page and prints two numbers separated by a space: how many payments there are, and their total in lamports. It must finish within 30 seconds. Use only the standard library.
