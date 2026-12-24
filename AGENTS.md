# KDX Repository Guide

This repository is the **KDX** overlay fork of `openai/codex`. All KDX-specific code,
release automation, and documentation live inside a narrow overlay on top of an exact
upstream release tag so upstream updates can be replayed cleanly without merge conflicts.

## Authoritative Runbook

Before inspecting or editing KDX code, read [`alias/AGENTS.md`](alias/AGENTS.md)
in full. It is the authoritative guide for architecture, invariants, maintenance
playbooks, and verification commands.

## Hard Rules

1. **Overlay allowlist only**: Only modify files matching:
   - `AGENTS.md`
   - `README.md`
   - `.github/workflows/kdx-release.yml`
   - `alias/**`
   Never edit upstream source (`codex-rs/**`, `codex-cli/**`, etc.) directly. Any
   upstream behavior change must be applied deterministically at build time by
   `alias/scripts/apply-alias.py` or `alias/vsix/rebrand.py`.
2. **Branch discipline**: Always make and push KDX changes on `kdx-overlay`, never
   directly on `main`. The release workflow squashes the allowlisted diff onto the
   latest stable `openai/codex` `rust-vX.Y.Z` tag and atomically promotes both
   `main` and `kdx-overlay` after CI passes.
3. **Do not run upstream Rust/Bazel suites** unless your task actually inspects or
   validates against upstream source; run the KDX verification checks documented in
   `alias/AGENTS.md`.
