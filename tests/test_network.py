import ipaddress
import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from holdout import network, sandbox, tasks
from holdout.sandbox import File, Limits

FLAKY = tasks.load(Path(__file__).parent.parent / "suites" / "projects" / "flaky-service")
IMAGE = "python:3.13-slim"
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
