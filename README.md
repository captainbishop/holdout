<p align="center">
  <img src="docs/banner.svg" alt="Holdout. Run the code a model wrote and verify every claim in real time. A new model scores 97% against 83% and is still held, because it failed a task the old one always passed" width="100%">
</p>

<p align="center">
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-394149?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.11 or later"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-394149?style=flat-square" alt="MIT License"></a>
</p>

# Holdout

To test a model that writes code, you have to run code you can't trust. It might loop forever, fill the disk, go looking for the answers or give itself full marks. Then the next version lands with a better average, and nobody notices what it forgot how to do.

Holdout sends a model a set of tasks, runs every answer in its own sealed container and grades it from outside.
