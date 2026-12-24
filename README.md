<p align="center">
  <img src="docs/banner.svg" alt="Holdout. Run the code a model wrote and verify every claim in real time. A new model scores 97% against 83% and is still held, because it failed a task the old one always passed" width="100%">
</p>

<p align="center">
  <a href="#the-sandbox"><img src="https://img.shields.io/badge/Sandbox-Docker%20%2B%20gVisor-246047?style=flat-square" alt="Sandboxed with Docker and gVisor"></a>
  <a href="#tests"><img src="https://img.shields.io/badge/Python-3.11%2B-394149?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.11 or later"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-394149?style=flat-square" alt="MIT License"></a>
</p>

<p align="center">
  <a href="#the-sandbox">Sandbox</a> ·
  <a href="#tests">Tests</a>
</p>

# Holdout

To test a model that writes code, you have to run code you can't trust. It might loop forever, fill the disk, go looking for the answers or give itself full marks. Then the next version lands with a better average, and nobody notices what it forgot how to do.

Holdout sends a model a set of tasks, runs every answer in its own sealed container and grades it from outside.

The sandbox is tested against programs that attack it. If Docker has gVisor, a submission runs on gVisor's kernel instead of the host's. [What stops each attack](#the-sandbox)

## The sandbox

| Threat | What stops it |
| --- | --- |
| Sending data out | No network interface except loopback |
| Reading the host | No mounts. Files arrive through stdin into memory |
| Bugs in the host's kernel | [gVisor](https://gvisor.dev), if Docker has it |
| Memory, CPU or fork bombs | Hard limits, then the container is killed |
| Filling the host's disk | Read-only root, capped scratch space, capped output, Docker's own log file turned off |
| Faking the result line | The result carries a random code the submission can't read |

`tests/hostile.py` holds programs that attack the sandbox. The tests check that none of them gets out or uses up the machine.

Containers normally share the host's kernel. gVisor puts its own kernel in between, and Holdout uses it whenever Docker has it. Install gVisor for any code you expect to be hostile. It can have bugs too, so for the worst code, also use machines you can throw away.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The tests run real containers. They use gVisor if Docker has it. Set `HOLDOUT_RUNTIME=runc` to test without it.
