<p align="center">
  <img src="docs/banner.svg" alt="Holdout. Run the code a model wrote and verify every claim in real time. Over five attempts at 14 tasks, DeepSeek V4.1 Flash 1214 averages 71% against 77% for 1017, and the gate holds it back for two regressions" width="100%">
</p>

<p align="center">
  <a href="https://github.com/captainbishop/holdout/actions/workflows/test.yml"><img src="https://github.com/captainbishop/holdout/actions/workflows/test.yml/badge.svg" alt="Test status"></a>
  <a href="#the-sandbox"><img src="https://img.shields.io/badge/Sandbox-Docker%20%2B%20gVisor-246047?style=flat-square" alt="Sandboxed with Docker and gVisor"></a>
  <a href="#checking-proofs"><img src="https://img.shields.io/badge/Proofs-Lean%204.37.1-593d8c?style=flat-square" alt="Proofs checked with Lean 4.37.1"></a>
  <a href="#writing-a-task"><img src="https://img.shields.io/badge/Tasks-Harbor%20format-394149?style=flat-square" alt="Tasks in Harbor's format"></a>
  <a href="#try-it"><img src="https://img.shields.io/badge/Models-any%20OpenAI--compatible%20API-394149?style=flat-square" alt="Works with any OpenAI-compatible API"></a>
  <a href="#several-machines"><img src="https://img.shields.io/badge/Queue-SQLite%20or%20Postgres-246047?style=flat-square" alt="Queue in SQLite or Postgres"></a>
  <a href="#try-it"><img src="https://img.shields.io/badge/Python-3.11%2B-394149?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.11 or later"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-394149?style=flat-square" alt="MIT License"></a>
</p>

<p align="center">
  <a href="#real-runs">Real runs</a> ·
  <a href="#try-it">Try it</a> ·
  <a href="#commands">Commands</a> ·
  <a href="#suites">Suites</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#the-sandbox">Sandbox</a> ·
  <a href="#checking-proofs">Proofs</a> ·
  <a href="#writing-a-task">Writing a task</a> ·
  <a href="#several-machines">Several machines</a> ·
  <a href="#tests">Tests</a>
</p>

# Holdout

To test a model that writes code, you have to run code you can't trust. It might loop forever, fill the disk, go looking for the answers or give itself full marks. Then the next version lands with a better average, and nobody notices what it forgot how to do.

Holdout sends a model a set of tasks, runs every answer in its own sealed container and grades it from outside. Workers on as many machines as you like share one queue, stream output while the code runs, and pick up each other's jobs if one dies. Scores come with a 95% confidence interval. Then `holdout gate` compares the new model with the old one. If it fails a task the old one always passed, even once, the release is blocked, however good the average looks. [How it works](#how-it-works)

The sandbox is tested against programs that attack it. They try to kill the grader, forge the result, read the answers and use up the machine. If Docker has gVisor, a submission runs on gVisor's kernel instead of the host's. [What stops each attack](#the-sandbox)

Some tasks ask for a proof. A Lean file can compile without an error and prove nothing, so Holdout takes the proof out as plain text, hands it to Lean's kernel in a separate process, and checks that it proves the right theorem. [How a proof is checked](#checking-proofs)

Tasks use [Harbor](https://www.harborframework.com/docs/tasks)'s folder format. An answer can be one file or several, in one step or many, with services beside it if the task needs them. [How to write one](#writing-a-task)

## Real runs

### DeepSeek V4.1 Flash 1017 and 1214 on Fireworks

Could you move from DeepSeek V4.1 Flash 1017 to the newer 1214, which costs half as much per token? Each model got five attempts at all 14 tasks in `suites`, over three runs: [starter](https://github.com/captainbishop/holdout/actions/runs/51858894776), [projects](https://github.com/captainbishop/holdout/actions/runs/51866202390) and [Lean](https://github.com/captainbishop/holdout/actions/runs/51866192859).

| Suite | Task | 1017 | 1214 |
| --- | --- | --- | --- |
| `starter` | `base58-check` | 5/5 | 5/5 |
| `starter` | `merge-slots` | 5/5 | 5/5 |
| `starter` | `retry-after` | 4/5 | 4/5 |
| `starter` | `rollback-order` | 5/5 | 5/5 |
| `starter` | `sol-amounts` | 5/5 | 5/5 |
| `starter` | `window-limit` | 5/5 | 5/5 |
| `projects` | `event-log` | 5/5 | 4/5 |
| `projects` | `flaky-service` | 5/5 | 5/5 |
| `projects` | `split-bill` | 5/5 | 5/5 |
| `lean` | `fee-split` | 0/5 | 2/5 |
| `lean` | `insertion-sort` | 0/5 | 0/5 |
| `lean` | `run-length` | 4/5 | 1/5 |
| `lean` | `stale-worker` | 1/5 | 2/5 |
| `lean` | `sum-append` | 5/5 | 2/5 |
| | Average | 77% | 71% |

The gate says HOLD. Given only the six starter tasks it says SHIP, because they're too easy to tell the two apart.

- `sum-append` fell from 5/5 to 2/5. If the models were equally good, a drop that big would happen 8% of the time. Lean rejected the three failed proofs for three different reasons.
- `event-log` fell from 5/5 to 4/5 because one of 1214's answers was an empty file. That could easily be chance, at 50%.
- `run-length` fell from 4/5 to 1/5. 1017 had already failed it once, so that alone wouldn't block a release.
- `fee-split` and `stale-worker` went up, but doing better there doesn't make up for a regression.

On the projects and proofs, 1214 wrote 301,000 tokens and 1017 wrote 549,000. At Fireworks' standard prices in December 2026, that's $0.18 against $0.66.

A reply could use up to 16,384 tokens in the starter suite and 32,768 in the others. 1017 ran out four times, and those count as failures.

### Qwen3 8B and Qwen3.5 9B on GitHub's free machine

[This run](https://github.com/captainbishop/holdout/actions/runs/51807026234) needs no API key. It gave Qwen3 8B and Qwen3.5 9B five attempts at each task in `suites/starter`. Both were 4-bit versions with thinking turned off, running in llama.cpp on the free machine GitHub gives public repositories, which has four CPUs and no GPU. It took 67 minutes.

| Task | Qwen3 8B | Qwen3.5 9B |
| --- | --- | --- |
| `base58-check` | 0/5 | 3/5 |
| `merge-slots` | 5/5 | 5/5 |
| `retry-after` | 0/5 | 0/5 |
| `rollback-order` | 0/5 | 1/5 |
| `sol-amounts` | 0/5 | 5/5 |
| `window-limit` | 0/5 | 5/5 |
| Average | 17% | 63% |

The gate lets the new model through because it still passes `merge-slots`, the one task the old model always passed. A single failure there would have blocked it. Neither model solved `retry-after`: the task gives the current time on its first line, and nine of the ten answers read the computer's clock instead.

### Check the results

`results/` has a folder for each model, with one file for each suite. Every answer is in there, so you can check the tables yourself:

```bash
holdout gate results/deepseek-v4p1-flash-1017 results/deepseek-v4p1-flash-1214    # judge all three suites together
holdout verify suites/lean results/deepseek-v4p1-flash-1214/lean.json             # grade the answers again
gh attestation verify results/deepseek-v4p1-flash-1214/lean.json --repo captainbishop/holdout
```

The last command checks GitHub's signature, which shows that the file came out of a workflow in this repository and hasn't been edited since. The tests check all eight signatures and grade all 200 attempts again on every push.

## Try it

You need Docker and Python 3.11 or later. Holdout has no Python dependencies. It's tested on Linux with Docker 29.

```bash
pip install -e .
holdout serve                                  # terminal 1
holdout worker suites/starter                  # terminal 2
holdout run suites/starter --name reference    # terminal 3
```

Without `--model`, `run` grades each task's own reference solution, so every task should pass. To test a model behind any OpenAI-compatible API, start the worker with `HOLDOUT_MODEL_KEY` set:

```bash
holdout run suites/starter --name candidate --model <model id> --attempts 5
holdout gate <baseline run> <candidate run>
```

The default API is Fireworks. To use another, set `HOLDOUT_MODEL_URL` on the worker. When the API is busy, the worker waits and asks again for up to ten minutes. A model gets up to 16,384 tokens for each reply, thinking included. If it runs out, or its reply has no answer in it, it scores zero and `holdout show` says why. To give it more, use `--max-tokens`. `holdout show` also adds up the tokens a run used, if the API counts them.

To try it without an API key, fork this repository and start the `gate` workflow from the Actions tab. It runs two open models, Qwen3 8B and Qwen3.5 9B, on the free machine GitHub gives public repositories, and compares them on `suites/starter`.

To compare two models on Fireworks the same way, save your API key in the repository's Actions secrets as `FIREWORKS_API_KEY` and start the `fireworks` workflow. Pick a suite, and name the two models if you don't want DeepSeek V4.1 Flash 1017 and 1214. Each reply can use up to 32,768 tokens.

To grade files you already have, put them in a folder, name each one after its task, such as `merge-slots.py`, and pass the folder with `--submissions`. A task with several files gets a subfolder instead, laid out like `/app`, and a task with steps has one of those for each step. Every folder you pass is one attempt.

## Commands

| Command | What it does |
| --- | --- |
| `holdout run SUITE` | Queues a run for a model, for files you already have or for the reference solutions, and follows it live. |
| `holdout gate BASELINE CANDIDATE` | Compares two runs and exits 1 if the candidate shouldn't ship, so a release script can stop there. To judge several suites together, pass two folders with a saved run of each. |
| `holdout save RUN FILE` | Writes a finished run to a file, with every answer in it. `show` and `gate` can read the file without a server. |
| `holdout verify SUITE FILE` | Grades the answers in a saved run again and exits 1 if any score is different. |
| `holdout list`, `show`, `logs`, `cancel` | Find a run, read its results or output, or stop it. |
| `holdout check SUITE` | Tests the suite itself. Reference solutions must pass and empty files must fail. |
| `holdout worker SUITE` | Runs jobs from the queue. Start one on each machine. |
| `holdout serve` | Holds the queue, the results and the logs. |
| `holdout token add NAME` | Gives a worker a token of its own, which you can take away. |

## Suites

- `suites/starter` has six small Python programs to write, each graded on cases the submission can't read.
- `suites/projects` has three larger tasks. One finishes a package that already has files in it, one builds a program over three steps, and one reads every page from an API that keeps failing.
- `suites/lean` has five theorems to prove in Lean 4, without Mathlib. One is about a queue like Holdout's own: whatever order claims and results arrive in, a stale worker's result is never accepted. The first run downloads Lean, which is several hundred megabytes, and builds an image of about 3 GB.

## How it works

```mermaid
flowchart LR
  CLI["holdout run / gate"] -->|HTTPS| S["Server<br/>queue, results and logs<br/>in SQLite or Postgres"]
  W1["Worker"] -->|claim, renew, finish| S
  W2["Worker on another machine"] -->|claim, renew, finish| S
  W1 --> C1["Sealed container per attempt"]
  W2 --> C2["Sealed container per attempt"]
```

A worker holds a job on a 15-second lease and keeps renewing it. If the worker dies, the lease runs out and another worker takes the job. Each claim has its own token, so a worker that comes back late can't overwrite the new result.

Output travels with the renewals, up to four times a second, so you can watch a job while it runs.

A worker only takes runs of the exact suite it started with, so the same tests grade every attempt. After you edit a suite, restart its workers.

A submission that hangs, crashes or floods its output scores zero. If Docker or the model API fails, the job gets up to three tries and is then marked as an error. A submission that still brings the whole sandbox down on the third try scores zero as well. The gate refuses a run with errors, so a missing result can't hide a failure.

The gate also exits 1 if the candidate failed, even once, a task the baseline passed on every attempt. A better average doesn't change that. If the average fell and its whole 95% interval is below zero, that blocks the release too. A task that got worse when the baseline had already failed it is listed, but doesn't block a release by itself.

That makes the gate strict, so HOLD means look before you ship. Next to each drop it prints how likely one that big would be if nothing had changed, using Fisher's exact test. For a drop from five passes in five to four, that's 50%. Intervals are calculated over tasks, because attempts at the same task tend to pass or fail together.

## The sandbox

| Threat | What stops it |
| --- | --- |
| Sending data out | No network, unless the task lists the hosts it needs |
| Reading the host | No mounts. Files arrive through stdin into memory |
| Bugs in the host's kernel | [gVisor](https://gvisor.dev), if Docker has it |
| Memory, CPU or fork bombs | Hard limits, then the container is killed |
| Filling the host's disk | Read-only root, capped scratch space, capped output, Docker's own log file turned off |
| Faking the result line | The result carries a random code the submission can't read |
| Changing its own score | Runs as `nobody` with no capabilities. The tests and the reward file belong to root |
| Getting loaded by the tests | The tests can't read the submission. Only an unprivileged process can |
| Stealing the API key | Model calls happen on the worker, outside the container |
| Outliving a dead worker | Workers remove expired containers every minute |

`tests/hostile.py` holds programs that attack the sandbox and the grader. The tests check that none of them gets out, uses up the machine or scores a point. Two of them fail only because the submission runs as `nobody`, so the tests also run those as root and check that they get full marks.

Containers normally share the host's kernel. gVisor puts its own kernel in between, and Holdout uses it whenever Docker has it. If it doesn't, the worker says so when it starts. Install gVisor for any code you expect to be hostile. It can have bugs too, so for the worst code, also use machines you can throw away.

### Tasks you didn't write

Building a task's image runs its Dockerfile, and that happens outside the sandbox. If you don't trust the author, read the Dockerfiles, run `holdout check` once to build the images, then start the worker with `--untrusted`. The worker then won't build or download anything, won't give a task a network, and won't accept limits beyond what the machine can spare. An edited Dockerfile gets a new image name, so the worker refuses it until you've checked it again.

## Checking proofs

`lean` exits 0 for a file that uses `sorry`, adds an axiom, or switches the kernel off. A Lean file can also run any program while it compiles. So each Lean task checks a proof in three steps, each as a different unprivileged user:

1. Compile the submission.
2. Export the declarations behind `solution` as plain text.
3. Judge that text in a new process that never opens a file the submission produced. The judge passes each declaration to Lean's kernel, checks that `solution` states the task's own `Goal`, and allows only Lean's three standard axioms.

`tests/hostile_lean.py` holds files that compile without an error and prove nothing. The tests check that the judge rejects each one for the right reason.

A pass means `Goal` was proved, assuming Lean's kernel is sound. It doesn't mean `Goal` says what the task's author intended.

Kernels have bugs too, and a hostile submission can try to use one. Every Lean task pins Lean 4.37.1 by checksum in `environment/lean.lock`. When Lean releases a soundness fix, update that file and the version in `instruction.md`.

## Writing a task

Copy a folder in `suites/starter`, then run `holdout check` on the suite. It checks that the reference solution passes and empty files fail.

Holdout needs one setting that Harbor doesn't have: `submission`, under `[metadata]` in `task.toml`, names the file or files to write.

```toml
[metadata]
submission = ["bill/split.py", "bill/report.py"]
```

- Files that the image has in `/app` are there when the submission runs. `suites/projects/split-bill` is an example.
- `[[steps]]` works as in Harbor, with `min_reward`, `workdir/` and either way of combining the scores. The model sees its earlier answers, and the files carry over. See `suites/projects/event-log`.
- `environment/docker-compose.yaml` can add services, each as sealed as the submission. See `suites/projects/flaky-service`. Settings that would open the sandbox, such as `volumes`, `ports` and `privileged`, are refused.
- `env` under `[environment]` or `[verifier]` sets environment variables. A value can't copy one from the worker, because the submission could read it.
- `network_mode = "allowlist"` with `allowed_hosts` lets programs reach those hosts on ports 80 and 443, through the proxy in `HTTPS_PROXY`. A submission can send an allowed host anything it can read, so list only hosts you'd trust with that. Without this setting there is no network, even while the tests run.

Test the submission from outside, by running it as an unprivileged process and checking what it prints. A test that imports it gets a permission error, because imported code could change the score. If the answer is data and is never run, set `submission_is_data = true` next to `submission` and the tests can read it.

Holdout refuses a task that needs something it doesn't have, such as a GPU, an MCP server or a separate container for the tests, and names the setting.

## Several machines

```bash
export HOLDOUT_TOKEN=$(openssl rand -hex 32)
holdout serve --host 0.0.0.0 --cert cert.pem --key key.pem
holdout token add worker-1    # prints a token for one worker
```

On each worker, set `HOLDOUT_URL` to the server's address and `HOLDOUT_TOKEN` to that worker's token, and keep a copy of the suite. A worker's token lets it take jobs and report results, and nothing else. `holdout token remove worker-1` ends it at once. If your certificate is self-signed, set `HOLDOUT_CA` to its file.

One server keeps everything in a SQLite file, and workers wait if it restarts. To carry on when a server is lost, run two or more on one Postgres database:

```bash
pip install -e ".[postgres]"
holdout serve --host 0.0.0.0 --cert cert.pem --key key.pem --db postgresql://user@host/holdout
```

List every server in `HOLDOUT_URL`, separated by commas, and workers move to the next one when one stops answering. Postgres then needs a standby of its own.

`python tests/load.py` measures how many running jobs a server can keep up with. On two processors, shared with the database and the test itself, one server managed 240 jobs on SQLite and 160 on Postgres. Every job printed without pause, which is the most work a job can make.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The tests run real containers and take about ten minutes, plus the Lean download the first time. They use gVisor if Docker has it. Set `HOLDOUT_RUNTIME=runc` to test without it. To include Postgres, set `HOLDOUT_TEST_POSTGRES` to a scratch database, which the tests will empty. To skip the Lean tests, add `--ignore tests/test_lean.py`.
