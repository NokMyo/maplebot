# Dashboard refresh Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Apply approved five-card dashboard designs.

**Architecture:** Revise existing pure embed renderers; preserve source, state, launcher, and update protocol. One atomic release.
**Tech Stack:** Python, discord.py, unittest.
**Spec:** docs/superpowers/specs/2026-12-18-dashboard-refresh-design.md

## Global Constraints
No new dependencies, database changes, commands, scraping changes, or interval changes. Maintain unknown/error states and Discord embed limits.

## Review Focus
- Missing/stale channel data remains unknown, never cash shop ping.
- Malformed/long world lists fit Discord field limits and preserve explicit truncation.
- Previous Sunday retains image, schedule and next-announcement waiting.
- Expired maintenance is not inferred complete; planned progress remains distinct.
- Multiple versions/announcements, unavailable details and failure warning remain accurate.

### Task 1: Approved embed UI and release

**Files:** maplebot/boards.py, tests/test_design.py, VERSION, README.md.
**Interfaces:** render(kind,payload,updated,now,failed=False) returns list[discord.Embed].

- [x] Update renderer contract tests in tests/test_design.py for B fields, no attribution footer, failure warning, compact dates, event grouping/spacing, maintenance, latest last, marker/color and bounds.
- [x] Run `python -m unittest discover -s tests -p test_design.py -v` and verify expected failures.
- [x] Update renderers only; keep original image URL as full embed image, preserve fallback/error handling and bounds. B uses two alternating inline columns and full-width login/legend fields.
- [x] Run entire unittest suite, compileall, and pip check; inspect representative serialized embed payloads.
- [x] Bump version to 1.2.1 and document UI.
- [x] Independent review; fix long link overflow/warning preservation, legend coverage qualifier, and poster overflow. Run focused RED/GREEN and entire suite (46 tests).
- [ ] Publish atomic GitHub main commit using expected head SHA and verify remote content.
