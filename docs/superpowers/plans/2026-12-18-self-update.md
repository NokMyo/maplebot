# Self-update Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax.

**Goal:** Owner-only GitHub update and 24-hour rollback with a supervised bot.
**Architecture:** Stable root launcher stages immutable releases and uses persistent transaction state and readiness files. Discord worker queues a request and reports the result via DM.
**Tech Stack:** Python 3.10+, Git, SQLite, discord.py, subprocess, fcntl.
**Spec:** docs/superpowers/specs/2026-12-18-self-update-design.md

## Global Constraints
Official fixed repository main only; no arbitrary command/branch from chat. Root credentials and DB never included in release exports. Rollback deadline 86400 seconds after successful ready. MCSManager stable launch command uses root venv. Preserve existing dashboards and commands.
## Review Focus
Expired rollback, duplicate request, non-owner request, failed candidate, interrupted transaction, dirty checkout, invalid Git path, failed or missing DM.

### Task 1 — persistent control and source staging
Files: maplebot/update_control.py, VERSION, tests/test_update_control.py, .gitignore.
- [x] Write failing tests for owner check, request exclusivity, exact deadline, published version resolution, safe git export and dirty checkout, environment and snapshot backup.
- [x] Run python -m unittest discover -s tests -p test_update_control.py -v; expect RED.
- [x] Implement Control, GitRelease, read_config, sqlite backup helpers; atomic JSON and fixed ref.
- [x] Run full unittest suite and compileall; expect green.
### Task 2 — supervisor
Files: launcher.py, tests/test_launcher.py.
- [x] Write tests for readiness commit, failed trial restore, interrupted trial recovery, expired rollback and same-version update; exercise real subprocess fixture for ready/failure.
- [x] Run test_launcher.py; expect RED.
- [x] Implement Supervisor using root control, clean Git export, staging venv install/pip check/test, start/wait/stop, pending and persisted status.
- [x] Run full suite and compileall; expect green.
### Task 3 — Discord commands and reporting
Files: maplebot/bot.py, tests/test_bot.py, README.md.
- [x] Write command tests for non-owner refusal and owner queue, version and readiness.
- [x] Run test_bot.py; expect RED.
- [x] Add /버전 /업데이트 /롤백 and owner resolution, readiness marker, result reporter. Document initial launch and config migration.
- [x] Run full suite, compileall, local Git fixture integration. Verify published main files after commit using GitHub connector.

## Verification
- 42 tests passed; compileall passed.
- Actual local Git archive, isolated virtual environment, pip install/check, candidate test suite and protocol compatibility passed.
- Independent review: fixed orphan worker, concurrent request race and stale ownership authorization; added readiness invalidation and trial command gate.
- Runtime Discord authentication, DM and MCSManager stop behavior need deployment verification. Long staging operations may delay a stop; errors report the failed stage rather than full subprocess output.
