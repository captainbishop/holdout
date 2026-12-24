import asyncio
import dataclasses
import ipaddress
import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from holdout import network, proxy, sandbox, tasks
from holdout.sandbox import File, Limits

FLAKY = tasks.load(Path(__file__).parent.parent / "suites" / "projects" / "flaky-service")
IMAGE = "python:3.13-slim"
pytestmark = pytest.mark.usefixtures("base_image")
FETCH = """
import json, sys, urllib.request
found = []
for url in sys.argv[1:]:
    try: found.append(urllib.request.urlopen(url, timeout=3).status)
    except Exception as e: found.append(getattr(e, "code", "failed"))
print("FOUND", json.dumps(found))
"""


def fetch(net, *urls):
    """Return the status a program on this network gets from each URL."""
    script = "python3 /app/fetch.py " + " ".join(urls)
    output = sandbox.run(IMAGE, {"/app/fetch.py": File(FETCH.encode())}, script, Limits(seconds=40), network=net).output
    return json.loads(output.split("FOUND ")[1].splitlines()[0])


def left_behind():
    listings = (["ps", "-a"], ["network", "ls"])
    return [sandbox.docker(*listing, "-q", "--filter", f"label={sandbox.LABEL}").stdout.split() for listing in listings]


@pytest.mark.parametrize("host,answer,allowed", [
    ("example.com", "93.184.215.14", True),
    ("EXAMPLE.com.", "93.184.215.14", True),
    ("api.example.org", "93.184.215.14", True),
    ("10.1.2.3", None, True),
    ("example.com", "10.1.2.3", True),
    ("example.com", "10.0.0.5", False),
    ("example.com", "169.254.169.254", False),
    ("example.com", "::ffff:127.0.0.1", False),
    ("10.2.2.3", None, False),
    ("93.184.215.14", None, False),
])
def test_the_proxy_allows_only_what_is_listed(monkeypatch, host, answer, allowed):
    async def lookup(self, name, port, **kwargs):
        return [(None, None, None, None, (answer, port))]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", lookup)
    names, ranges = proxy.parse(["example.com", "*.example.org", "10.1.0.0/16"])
    assert bool(asyncio.run(proxy.locate(host, 443, names, ranges))) is allowed


@pytest.mark.parametrize("host", ["www.example.com", "example.org", "secret.attacker.test"])
def test_a_name_that_is_not_listed_is_never_looked_up(monkeypatch, host):
    async def lookup(self, name, port, **kwargs):
        raise AssertionError("a lookup can carry data out")

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", lookup)
    names, ranges = proxy.parse(["example.com", "*.example.org"])
    assert asyncio.run(proxy.locate(host, 443, names, ranges)) is None


def test_a_service_is_reachable_and_this_machine_is_not():
    class Hello(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()

    here = HTTPServer(("0.0.0.0", 0), Hello)
    threading.Thread(target=here.serve_forever, daemon=True).start()
    before = left_behind()
    with network.connect(FLAKY) as net:
        # Docker gives a machine the first address on each of its networks, unless told not to.
        subnet = sandbox.docker("network", "inspect", "--format", "{{(index .IPAM.Config 0).Subnet}}", net.name).stdout.strip()
        machine = ipaddress.ip_network(subnet)[1]
        urls = ("http://api:8000/health", f"http://{machine}:{here.server_port}", "http://1.1.1.1", "http://example.com")
        assert fetch(net, *urls) == [200, "failed", "failed", "failed"]
    here.shutdown()
    assert left_behind() == before


def test_only_listed_hosts_are_reachable_through_the_proxy(monkeypatch):
    """Two web servers on another network stand in for the internet, and one is listed."""
    monkeypatch.setattr(network, "OUTSIDE", "holdout-test-outside")
    names = ("holdout-test-listed", "holdout-test-unlisted")
    sandbox.docker("network", "create", network.OUTSIDE)
    try:
        for name in names:
            sandbox.docker("run", "--detach", "--name", name, "--network", network.OUTSIDE, IMAGE, "python3", "-m", "http.server", "80")
        listed, unlisted = (network._address(name, network.OUTSIDE) for name in names)
        with network.connect(dataclasses.replace(FLAKY, path=Path("/none"), hosts=(listed,))) as net:
            assert fetch(net, f"http://{listed}/", f"http://{listed}:8080/", f"http://{unlisted}/") == [200, 403, 403]
            assert fetch(sandbox.Network(net.name), f"http://{listed}/") == ["failed"]
    finally:
        sandbox.docker("rm", "--force", *names)
        sandbox.docker("network", "rm", network.OUTSIDE)


@pytest.mark.parametrize("extra,problem", [
    ("    volumes: ['/etc:/host']", "volumes in api"),
    ("    ports: ['80:8000']", "ports in api"),
    ("    privileged: true", "privileged in api"),
    ("    network_mode: host", "network_mode in api"),
    ("    env_file: /etc/passwd", "env_file in api"),
    ("    networks: [other]\nnetworks:\n  other: {}", "the network other"),
    ("    cap_add: [SYS_ADMIN]\n    security_opt: ['seccomp:unconfined']", "cap_add in api, security_opt in api"),
])
def test_compose_settings_that_open_the_sandbox_are_refused(tmp_path, extra, problem):
    path = tmp_path / "docker-compose.yaml"
    path.write_text(f"services:\n  api:\n    image: x\n{extra}\n")
    with pytest.raises(ValueError, match=problem):
        network.read_compose(path)


def test_a_compose_file_cannot_read_the_workers_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("HOLDOUT_MODEL_KEY", "secret")
    path = tmp_path / "docker-compose.yaml"
    path.write_text("services:\n  api:\n    image: x\n    environment: [HOLDOUT_MODEL_KEY, 'COPY=${HOLDOUT_MODEL_KEY}']\n")
    assert "secret" not in json.dumps(network.read_compose(path))


def test_a_docker_that_cannot_isolate_a_network_is_a_fault(monkeypatch):
    monkeypatch.setattr(network, "GATEWAY", "com.docker.network.bridge.an_option_it_does_not_know")
    before = left_behind()
    with pytest.raises(sandbox.SandboxError, match="can't keep a network apart from the host"):
        with network.connect(FLAKY):
            pass
    assert left_behind() == before


def test_a_service_that_does_not_start_is_a_fault_and_leaves_nothing_behind(tmp_path):
    shutil.copytree(FLAKY.path, tmp_path / "broken")
    server = tmp_path / "broken" / "environment" / "api" / "server.py"
    server.write_text("raise SystemExit('no disk')")
    before = left_behind()
    with pytest.raises(sandbox.SandboxError, match="the service api did not start: .*no disk"):
        with network.connect(tasks.load(tmp_path / "broken")):
            pass
    assert left_behind() == before
