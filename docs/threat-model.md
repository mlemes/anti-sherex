# Threat model

## Purpose and scope

`anti_sherex` is a local supervisor for bounded agent tasks. It tracks task budgets and progress, provides screenshot capture, and can persist supervisor state. This document describes the intended security boundaries and risks; it does not claim that any particular control is implemented or effective.

## Assets

- Host files, credentials, and services accessible to the agent or tools.
- Supervisor state, audit records, task policy, and the reset credential.
- Budget integrity and availability, including limits on calls, storage, tokens, failures, screenshots, and agent spawning.
- Integrity and confidentiality of evidence used to judge task progress or completion.

## Trust boundaries and assumptions

The agent and its task input are untrusted. A trusted local broker is expected to own private state and the reset credential; the agent must be isolated from both. The broker, host OS, Python runtime, storage, and policy author are trusted. Tool authorization is a separate command-runner responsibility: a reservation is not permission to execute an arbitrary command. Evidence, callbacks, and tool output are untrusted unless independently validated by a trusted component. Isolation outside this supervisor is required to protect host resources.

## Threats and requirements

| Threat | Requirement |
| --- | --- |
| Malicious task or agent bypasses budgets, races updates, or reuses tickets | Enforce limits atomically in trusted broker state; bind reservations and completion to the correct task and ticket; reject invalid policy and task input. |
| Agent runs unauthorized commands or escapes its execution boundary | Require a separate allowlisted command runner; use a restricted environment, bounded timeouts, and process-group cleanup; isolate host access externally. |
| Agent tampers with state, logs, or reset credential | Keep state and credentials inaccessible to the agent; authenticate reset operations and protect persistent records. |
| Forged, oversized, or misleading evidence advances progress | Bound and validate evidence and captured data; do not treat agent-provided evidence as authoritative without trusted verification. |
| Resource exhaustion through repeated failures, screenshots, storage, tokens, or spawning | Apply cumulative and concurrency limits, account usage consistently, and fail closed when state cannot be safely updated. |
| Crash or concurrent operation causes inconsistent state or audit gaps | Use transactional updates and define recovery behavior; protect audit records from unauthorized modification. |

## Residual risk

This supervisor cannot by itself sandbox an agent, secure the host, establish that evidence is true, or prevent abuse through tools that bypass the trusted runner. A compromised broker, host, dependency, or policy author can defeat these controls. Configuration mistakes and incomplete accounting can also leave resource or authorization gaps. Deployments must review the runner, isolation, storage permissions, and evidence sources as part of their security boundary.

## Deployment checklist for v0.1

| Layer | Actual boundary |
| --- | --- |
| Advisory | The skill describes the workflow. A model may ignore it. |
| Tool | The trusted host assigns identities, enforces the fixed policy and measures results. Python reservations authorize resource use only. The optional Codex hook can explicitly deny covered events, but hook delivery is outside the supervisor. |
| Process | The CLI controls direct execution, environment, stdio and timeout. Use only audited executables and trusted working directories. POSIX process groups cannot contain a process that creates a new session. |
| OS | Deploy the broker under an independent identity with private, non-replaceable directories and trusted ancestors. Put untrusted execution in a separate sandbox with no access to those directories. Restrict egress and package installation, cap disk, memory and process count, and use a host watchdog. These controls are supplied by the operator. |

Do not expose arbitrary CLI arguments, Python imports, validator selection, the reset channel or task creation to the supervised agent. An allowlisted interpreter, script or project build can execute arbitrary code. Do not launch hostile code as the broker. On Windows provision restrictive ACLs separately.

The ledger checksum detects accidental changes. It provides no protection from a writer who can replace the ledger or roll it back. Path and link checks depend on exclusive control of parent directories. The trusted adapter must bound callback execution, enforce reservations upstream, supply honest usage, and confirm crashed workers have stopped before recovery. Once a ticket is issued, already-running effects cannot be revoked by opening the breaker. Treat artifacts, metrics, policy, and even signature hashes as private. Use task-specific directories on local storage with separate capacity for accounting metadata.
