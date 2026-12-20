# Contributing to Anti-Sherex

Define the expected outcome and write the smallest failing test for each enforcement change. Keep the supervisor deterministic and independent of agent adapters. Never accept agent claims as evidence, record raw secrets, or run a real runaway workload.

Use private temporary ledgers for tests. Keep both default YAML files identical. Review trust boundaries, SQLite transactions, reserved upper bounds and failure paths when changing interfaces. Update the threat model and examples when guarantees change.

Run `python -m pytest -q`, `ruff check .`, `ruff format --check .` and `python benchmarks/simulate.py` before submitting. Keep real task files and credentials outside the checkout.
