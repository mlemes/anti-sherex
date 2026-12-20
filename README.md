# Anti-Sherex

**Give autonomous coding agents a shared resource budget and stop them when measured progress stalls.** Anti-Sherex is a Python library and operator CLI for supervised actions. It makes admission decisions outside the model, before a tool runs.

The name comes from reports about Brazilian streamer El Gato and an autonomous agent allegedly installing ShareX and creating roughly 8,000 screenshots using 28 GB. Those figures are unverified. The synthetic workload below is a test scenario. Anti-Sherex is community-developed and unaffiliated with El Gato, OpenAI, Anthropic or ShareX.

## How it works

```mermaid
flowchart LR
    A[Agent and children] --> B[Trusted tool broker]
    O[Operator CLI] --> S
    B --> S[Supervisor]
    S <--> D[(Private SQLite task ledger)]
    D --> J[Redacted JSONL]
    S -->|Reserved| T[Approved tool or capture]
    T --> V[Trusted meter and validator]
    V -->|Reconcile ticket| S
    S -->|Open| I[Incident report]
```

Each task has a private directory and one ledger. SQLite serializes reservations with `BEGIN IMMEDIATE`. A ticket charges the full bound for an action before execution, then reconciliation substitutes actual usage. Calls and captures count even on failure. Every registered child uses the same counters, evidence history and breaker. The supervisor keeps the write lock out of the tool execution path.

**Deployment boundary** — The trusted host must mediate every operation and isolate the agent from supervisor state, operator credentials, policy, executable paths and unsupervised tools. The CLI runs subprocesses as its current user. Use it directly for trusted programs only. Read the [threat model](docs/threat-model.md) before deploying.

## Install and try it

Python 3.11+ with SQLite, PyYAML and Pillow. From a checkout on Linux or macOS, run

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
anti-sherex --task demo init --policy examples/demo.yaml
anti-sherex --task demo doctor
anti-sherex --task demo run --policy examples/demo.yaml -- echo ready
anti-sherex --task demo status
anti-sherex --task demo report
python examples/metered.py
```

For a direct install, use `python -m pip install "git+https://github.com/mlemes/anti-sherex.git@v0.1.0"`. The examples and installable skill live in the repository.

Keep the `reset_secret` from `init` private. The supervisor stores only its digest. Use a fresh task ID for a new assignment, and keep the same ID across retries and delegations. IDs start with an ASCII letter or digit and may contain letters, digits, underscores and hyphens up to 64 characters. The private root defaults to `$HOME/.anti-sherex`. Set `--root /private/path` before the subcommand to override it.

The demo allows only `echo ready`. The runner discards child output and returns JSON with the exit code and accounting. Repeat the run twice more without evidence and the third request is denied. Inspect `report` to see the trigger, counters and recovery recommendation. Use `spawn` to register a child, `spawn --agent ID` for grandchildren, `run --agent ID -- ...` for their work and `retire --agent ID` when idle. Registration allocates a slot, it does not launch a process.

## Policy and permissions

The [default YAML](policies/default.yaml) denies all subprocesses until the operator approves exact argument vectors. Supply partial overrides at initialization. Unknown keys, duplicate YAML keys and invalid values fail validation. The task pins the merged policy. An optional `run --policy` must match. These defaults are starting points.

| Setting | Default | Meaning |
| --- | ---: | --- |
| `limits.tool_calls` | 200 | Shared action reservations |
| `screenshots_per_task`, `screenshots_per_minute` | 20, 10 | Attempts, including duplicates, with a rolling 60-second window |
| `temporary_storage_mb`, `artifact_ttl_seconds` | 100, 86400 | MiB of reserved or retained payload and image lifetime |
| `execution_seconds`, `action_seconds` | 3600, 60 | Wall time since initialization and individual action timeout |
| `seconds_without_checkpoint` | 600 | Time since creation or objective progress |
| `consecutive_failures`, `actions_without_progress` | 3, 5 | Failed completions and exploration allowance |
| `concurrent_agents`, `total_spawned_agents` | 4, 10 | Live slots including root, lifetime children excluding root |
| `tokens`, `cost_microusd` | null | Optional upper bounds for metered integrations |
| `detection.window`, `repetitions` | 12, 3 | Recent signatures and occurrence threshold |
| `low_efficiency_streak`, `min_efficiency` | 4, 0 | Consecutive comparable efficiency readings at or below threshold |
| `similarity_bits` | 4 | Maximum difference-hash Hamming distance |
| `circuit_breaker.enabled`, `require_approval_to_reset` | true | Both are required in this version |

For each `permissions.commands` entry, set `argv` to an exact list and `capabilities` to a list of operator-approved effects. The default policy requires explicit approval for `software_installation` and `external_network` and denies `privilege_escalation`. The two supported settings are `approval_required` and `deny`. A denied capability wins. Declare all effects. Common risky executable names receive additional checks, but program behavior cannot be inferred reliably. Use trusted absolute executables or names found on the platform default path. Windows requires an absolute .exe path.

Set `validation: true` only for a trusted, tamper-resistant acceptance check. Its first successful exit counts once as a milestone. A generic successful command supplies no progress. Never embed credentials in policy or argv.

## Integrate a trusted host

See [the metered example](examples/metered.py). Create or reopen `Supervisor(root, task)`, then use the following protocol.

1. Authorize the operation and derive its signature in the broker. Register each child with `spawn(parent)`. Never let a model choose ledger paths or issue its own evidence.
2. Call `reserve(argv, agent=..., strategy=..., tokens=..., cost=..., storage=...)` with upper bounds. Enforce them in the tool or provider. Consult `remaining(ticket)` before starting. On `Blocked`, stop. A busy reservation window may require waiting for existing work.
3. Call `finish(ticket, success=..., error=..., evidence=..., consumption=..., tokens=..., cost=..., storage=...)` exactly once with actual amounts. Missing amounts default to zero. Use bytes and integer micro-USD. `budget.estimate_cost` rounds up using trusted input/output rates in micro-USD per million tokens. Supply rates only when the pricing model applies. Neither the subprocess runner nor the hook sees provider billing or token use automatically.
4. A trusted evaluator may submit a single `failures`, `errors`, `loss`, `metric` (a mapping with `name` and `value`) or `milestone` observation. Numeric measures minimize loss. A baseline is unknown. Only a new best or a new validated milestone advances the checkpoint. Efficiency equals `(previous loss - current loss) / consumption`, with one action as the default unit. A custom `evaluator(metrics, evidence, consumption)` can mutate private JSON metrics and return `(status, efficiency_or_None)`. Use the same trusted evaluator on each reopen. Status is `progress`, `stalled` or `unknown`.

The supervisor checks exact and normalized commands, strategy reuse, repeated errors and two consecutive identical multi-action cycles. A progress checkpoint clears stale signatures. Unknown actions spend the exploration allowance. File edits and model claims alone never establish progress.

For screenshots, call `s.capture(callback, max_bytes=...)` with a trusted, bounded provider of static PNG bytes up to 16 megapixels. Admission precedes the callback. SHA-256 identifies exact copies. A 64-bit difference hash, dimensions and average color select a representative for similar frames. Similarity can hide small meaningful changes. Do not infer semantic equivalence. Protect sensitive artifacts and use `expire` for cleanup. Expiration also runs before capture and only removes registered files after identity and digest checks.

## Breaker and recovery

- **CLOSED** allows reservations within the remaining budget.
- **OPEN** stops new work. `report` exposes the persistent incident. Inspect the failure, preserve evidence and stop outstanding workers. Deadlines are checked on access. Crashed reservations keep their charges.
- **HALF_OPEN** follows `anti-sherex --task demo reset` with the operator secret via prompt or protected stdin. Only one probe may run. It must succeed with objective progress or the breaker opens again. Plan an approved validation command or use a trusted evaluator. The echo-only demo cannot prove recovery.

Reset keeps lifetime charges, measurement history and the task start time. Live tickets block reset. A fully spent task or a meter overrun requires separate operator review and a new assignment. No automatic reset or autonomous task rotation.

## Codex

Install the [advisory skill](skills/anti-sherex/SKILL.md) into a trusted checkout with `mkdir -p .agents/skills && cp -R skills/anti-sherex .agents/skills/`. Codex discovers repository [skills](https://developers.openai.com/codex/skills/) there.

For a supplementary native gate, merge [examples/hooks.json](examples/hooks.json) into `$CODEX_HOME/hooks.json` or a trusted project’s `.codex/hooks.json`. Replace the executable with a trusted absolute path and set the operator-assigned task. Review and trust the definition in `/hooks`. The sample matches `Bash`. The adapter accepts only simple space-separated words matching approved argv and charges admission as unknown progress. It returns an explicit denial for malformed events, unavailable state and blocked calls.

Codex controls shell execution. Hook timeouts, skipped hooks, startup failures and uncovered tools can bypass this layer. It cannot supervise later process behavior, infer progress, meter model usage or register Codex children automatically. See the official [hook coverage and failure behavior](https://developers.openai.com/codex/hooks/). Keep [sandbox permissions](https://developers.openai.com/codex/permissions/) restrictive and use [approval policy](https://developers.openai.com/codex/config-reference/) appropriate to the host, such as `approval_policy = "on-request"` for interactive sessions. Use a separate trusted broker for mandatory enforcement.

## Reproduce the incident and benchmarks

Run `python benchmarks/simulate.py` after installation. [Recorded sample](benchmarks/results.json) on Linux x86-64, CPython 3.12.14, SQLite 3.53.1, temporary local disk, one run.

| Workload | Observed result |
| --- | --- |
| 8,000 scheduled identical PNG captures | 20 admitted, request 21 blocked, 7,980 prevented |
| Simulated unsupervised payload | 1,224,000 bytes by summing encoded lengths |
| Supervised payload | 3,060 bytes captured, 153 retained, 95% deduplication |
| 100 improving validation actions | 0 interruptions, 0% in this trace |
| Same computation without / with supervision | 0.268 ms / 233.344 ms total, 2.331 ms added per action |
| Unproductive retries | Third request denied in 5.787 ms from the first attempt |
| Four processes, 25 actions each | 306.9 reserve/finish pairs per second including startup |

The simulation reuses one 64×64 PNG, stops on first denial and relaxes rate, loop and exploration thresholds to isolate the 20-capture cap. The productive trace measures decreasing synthetic failures. The concurrency run raises the failure allowance to permit four simultaneous reservations. Payload figures exclude SQLite and audit overhead. Timing and false positives are workload-specific. This is neither a replication of the reported incident nor a general performance guarantee.

## Limits and troubleshooting

- Exit 3 indicates a refusal or unavailable state. Exit 2 indicates a usage or configuration error. A launched command returns its own exit status or 124 on timeout. Read the JSON to disambiguate. Check `doctor` for ledger and policy readability.
- Use a local filesystem, private operator-owned directories (0700 on POSIX) and a reliable clock. Never edit the database to recover. If state is corrupt, isolate workers and investigate from a trusted backup. An expired ticket requires explicit recovery even when its process died.
- Audit JSONL contains counters and fixed reasons. It excludes raw commands, environment, images and errors. SQLite holds the pinned policy and committed audit events. A later access can replay a missing JSONL tail. Protect the whole directory.
- Direct subprocesses run with a small environment, no shell, a timeout and POSIX process-group cleanup. Windows cleanup is best effort for the immediate child. Detached descendants, arbitrary writes, network access, memory, agent-created processes and hostile callbacks require external isolation, filesystem quotas and process controls. Storage accounting covers managed payloads only. An interrupted artifact write can leave a charged orphan requiring operator inspection. Same-user adversaries can bypass a wrapper. See [deployment requirements](docs/threat-model.md).

## Contribute

Install `python -m pip install -e '.[dev]'` and follow [AGENTS.md](AGENTS.md). Include a failing regression case, describe changes to the enforcement boundary and run the suite, Ruff checks and synthetic simulation. Use synthetic evidence only. [MIT license](LICENSE).
