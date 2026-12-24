"""An HTTP proxy that reaches only the hosts named on its command line.

A host is a name, `*.example.com`, an IP address or a range of them. A name works only if
it leads to a public address, so nobody can point it at the local network. This file runs
on its own inside a container, so it uses nothing but the standard library.
"""

import asyncio
import ipaddress
import socket
import sys
from urllib.parse import urlsplit

PORT = 3128
REMOTE_PORTS = (80, 443)


def parse(rules):
    """Separate names from address ranges."""
    names, ranges = [], []
    for rule in rules:
        try:
            ranges.append(ipaddress.ip_network(rule))
        except ValueError:
            names.append(rule.lower())
    return names, ranges


async def locate(host, port, names, ranges):
    """Return an address for the host that the rules allow, or None."""
    host, named = host.lower().rstrip("."), False
    try:
        found = [ipaddress.ip_address(host)]
    except ValueError:
        named = any(host == n or (n.startswith("*.") and host.endswith(n[1:])) for n in names)
        if not named:
            # Don't look the name up. A lookup is itself a way to send data out.
            return None
        answers = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        found = [ipaddress.ip_address(answer[4][0]) for answer in answers]
    for ip in found:
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if any(ip in r for r in ranges) or (named and ip.is_global and not ip.is_multicast):
            return str(ip)
    return None


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        writer.write_eof()
    except OSError:
        writer.close()


def refuse(writer, status):
    writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())


async def handle(reader, writer, names, ranges):
    remote = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        first, *headers = head.decode("latin-1").split("\r\n")
        method, target, version = first.split(" ")
        tunnel = method == "CONNECT"
        url = urlsplit("//" + target if tunnel else target)
        host, port = url.hostname, url.port or 80
        # Connect to the address that was checked. Looking the name up again could give a
        # different one.
        address = await locate(host, port, names, ranges) if port in REMOTE_PORTS else None
        if address is None:
            return refuse(writer, "403 Forbidden")
        source, remote = await asyncio.wait_for(asyncio.open_connection(address, port), 30)
        if tunnel:
            writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
        else:
            dropped = ("host:", "connection:", "proxy-")
            kept = [h for h in headers if h and not h.lower().startswith(dropped)]
            path = (url.path or "/") + (f"?{url.query}" if url.query else "")
            lines = [f"{method} {path} {version}", f"Host: {url.netloc}", "Connection: close", *kept, "", ""]
            remote.write("\r\n".join(lines).encode("latin-1"))
        await asyncio.gather(pipe(reader, remote), pipe(source, writer))
    except (OSError, ValueError, AttributeError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        if remote is None:
            refuse(writer, "502 Bad Gateway")
    finally:
        for side in filter(None, (writer, remote)):
            side.close()


async def main(rules):
    names, ranges = parse(rules)
    server = await asyncio.start_server(lambda r, w: handle(r, w, names, ranges), "0.0.0.0", PORT)
    print("ready", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
