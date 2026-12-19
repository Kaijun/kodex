# KDX Alias Overlay

These instructions govern the maintained KDX overlay (`AGENTS.md`, `README.md`,
`.github/workflows/kdx-release.yml`, and everything under `alias/`). Upstream Codex
source remains outside this ownership boundary.

Upstream `openai/codex` removed its repository-root `AGENTS.md` in `#49713`; our
root [`AGENTS.md`](../AGENTS.md) serves as the KDX entry pointer and is part of the
workflow allowlist. If upstream ever reintroduces a root `AGENTS.md`, the `promote`
job's `git apply --index` will fail loudly rather than silently overwriting it. Do
not run upstream Rust formatting or test suites solely because KDX overlay files
changed.

## Overlay Scope

- Keep KDX-specific runtime identity, release automation inputs, installers, and
  VSIX tooling under `alias/`.
- Do not reintroduce `kdx-acp` or another ACP sidecar. KDX releases contain
  `kdx` and `kdx-code-mode-host` only.
- Do not copy the upstream VS Code extension source into this repository. Patch
  a downloaded VSIX reproducibly through `alias/vsix/rebrand.py`.
- Do not commit generated VSIX files or native release archives. Publish them as
  workflow artifacts and GitHub Release assets.
- Keep the overlay allowlist in `.github/workflows/kdx-release.yml` narrow
  (`AGENTS.md`, `README.md`, `.github/workflows/kdx-release.yml`, `alias/**`).

## Branch Model

- Make and review KDX-specific changes on `kdx-overlay`, never directly on
  `main`. Keep the complete KDX delta as one squashed overlay commit whose
  parent is the current stable upstream tag.
- Treat both `main` and `kdx-overlay` as verified branch pointers. A workflow
  may construct and build a candidate without moving either pointer.
- Promote only after every required CLI and VSIX build, validation, artifact,
  and Release publication step succeeds. The final job updates `main` and
  `kdx-overlay` atomically to the exact same candidate commit.
- On an upstream release, replay the allowlisted overlay diff onto the new tag
  and squash it back to one commit. Do not merge upstream into the overlay or
  accumulate one patch commit per release.
- Use `--force-with-lease` pinned to the `initial_main_sha` and
  `initial_overlay_sha` captured at workflow start in `detect`, never refetched
  inside `promote`. Mark generated commits with `[skip ci]`.
- Scheduled workflows run from `main` and must abort if `main` and `kdx-overlay`
  have diverged or `GITHUB_SHA` is stale, so an hourly cron never overwrites
  in-flight `kdx-overlay` fixes. Human patch pushes trigger from `kdx-overlay`.

## Maintenance Playbook

### 1. Syncing or Fixing a Broken Upstream Rust Release

The `build` job checks out the exact `openai/codex` release tag directly into
`${GITHUB_WORKSPACE}` (staging this overlay under `${RUNNER_TEMP}/overlay`) and
delegates build plumbing straight to upstream:

- **Rust toolchain**: read dynamically from `codex-rs/rust-toolchain.toml` and
  installed via `rustup` (`RUSTUP_TOOLCHAIN` set to avoid extra component fetches).
- **Zig version** (Linux musl): parsed dynamically from
  `.github/workflows/rust-release.yml`.
- **musl tools & V8**: invokes upstream's `.github/scripts/install-musl-build-tools.sh`,
  `./.github/actions/setup-rusty-v8`, and macOS `.github/scripts/prebuilt_v8_source.py`
  through a `PATH` `curl` shim backed by authenticated `gh release download` retries.

When `openai/codex` cuts a new `rust-vX.Y.Z` tag and the KDX `build` job fails:

1. Check upstream build changes against `.github/workflows/kdx-release.yml` (only
   update env vars like `CODEX_MUSL_RELEASE_LINK_FLAGS=1` or step conditions if
   upstream changed how it invokes those scripts).
2. Dry-run `alias/scripts/apply-alias.py` against a checkout of the target
   upstream tag (`--root /tmp/upstream --config alias/kdx.json`). Any missing or
   changed critical invariant must fail closed with an explicit `RuntimeError`.
3. Update `alias/scripts/apply-alias.py` and `alias/scripts/test_apply_alias.py`
   or `.github/workflows/kdx-release.yml` on `kdx-overlay`, never inside
   `codex-rs/`.

### 2. Modifying CLI Runtime Aliasing

- Edit `alias/scripts/apply-alias.py` and `alias/scripts/test_apply_alias.py`.
- Prefer **structural, self-discovering replacements** over brittle line-layout
  or hardcoded-path anchors:
  - Cargo `[[bin]]` targets are discovered across all `codex-rs/**/Cargo.toml`
    files; `codex` and `codex-code-mode-host` are **required** (fail closed if
    count != 1), while helper binaries (e.g., `codex-linux-sandbox`, retired
    `codex-execve-wrapper`) are **optional**.
  - Critical runtime anchors (`bin_name`, `override_usage`, `LATEST_RELEASE_URL`,
    check interval `Duration::hours(...)`, `strip_prefix("rust-v")`,
    `UpdateAction::StandaloneUnix` shell literal, and `get_update_action()`) must
    fail closed if match count != 1.
  - Cosmetic strings (doc comments, human-readable status messages, resume help
    examples) are best-effort so upstream copy edits never break releases.
- Note that `codex-rs/tui/src/updates.rs` is patched to read
  `releases/latest/download/kdx-update.json` (whose `tag_name` field matches
  `ReleaseInfo`) to avoid anonymous GitHub API rate limits.

### 3. Modifying the Installer

- Edit `alias/scripts/install.template.sh` and `alias/scripts/test_render_install.py`.
- Preserve SHA-256 verification, `file`/`codesign` binary checks, and atomic
  temp-file replacement (including rollback via temp-file `mv -f`).

### 4. Modifying VSIX Repackaging or Wrapper

All VSIX implementation, tests, and operator documentation live in `alias/vsix/`:

- `rebrand.py`: Marketplace discovery, extraction, rebranding, repacking, and
  validation.
- `extension-wrapper.js`: external CLI resolution, legacy setting migration,
  session-list filtering, and update checks/install.
- `test-wrapper.js`: wrapper activation, process redirection, and migration
  regression coverage.
- `README.md`: operator-facing build and release behavior.

Keep the upstream entrypoint as `out/extension-upstream.js` and the maintained
wrapper as `out/extension.js`. Prefer this stable module boundary over adding
weakly anchored edits to the minified upstream bundle.

## Non-Negotiable Invariants

- **External CLI mode**: Release VSIX files must not contain `extension/bin/`
  entries and must strip `TargetPlatform` from `extension.vsixmanifest` so the
  same external-runtime VSIX installs cleanly on both macOS arm64 and Linux x64.
- **CLI resolution order**: `kdx.cliExecutable`, `KDX_PATH`, process `PATH`,
  common KDX install locations, then the login shell (`-lc`).
- **Platform support**: On macOS arm64 or Linux x64, a missing/invalid local
  CLI offers an explicit install action; other platforms show a KDX CLI error
  and Release link. Never fall back to a bundled Codex executable.
- **Branding & JS safety**: Extension identity is `kaijun.kdx`. Validate visible
  metadata separately from protocol internals. Never rename internal `webview/`
  asset files/directories (an asset directory named `codex` previously injected
  `"codex" -> "kdx"` globally and corrupted `codex/event/*` app-server events).
  Never globally replace bare `codex` or `.codex` in JS bundles; use
  delimiter-bounded replacements (`".codex\""`, `".codex/"`, etc.) and word-boundary
  regexes for `CODEX_HOME`/`CODEX_MAX_LOG_LEVEL`/`CODEX_EXTENSION_WEBVIEW_DEV_SERVER_URL`.
  `validate_vsix` must assert `codex/event/` handlers stay intact, `kdx/event/`
  does not appear, and non-domain `chatgpt.*` IDs (e.g. `chatgpt.panelView`,
  `chatgpt.continueOnWindows`) are rewritten via regex while keeping `chatgpt.com`.
- **Child process env bridging**: `extension-wrapper.js` automatically mirrors
  `CODEX_*` keys in child process `env` to `KDX_*` (without overriding explicit
  `KDX_*` values) whenever redirecting commands to `kdx`.
- **Settings & migration**: All VS Code configuration reads/writes use `kdx`.
  Keep `kdx.localeOverride` and `kdx.appearanceDiffMarkerStyle` validated in
  `rebrand.py`. Preserve global migration from `chatgpt.*` (including
  `chatgpt.runCodexInWindowsSubsystemForLinux` -> `kdx.runKDXInWindowsSubsystemForLinux`).
- **Updates & releases**: Detect upstream Rust and Marketplace VSIX
  independently. Use `releases/latest/download/kdx-update.json` (never the
  rate-limited anonymous GitHub API). Verify SHA-256 before installing. VSIX
  updates may auto-install when enabled; CLI installs/updates require an
  explicit user click. Derive `<kdx-build>` deterministically from `rebrand.py`
  and `extension-wrapper.js` while keeping Marketplace `package.json.version`.

## Toolchain And Verification

- Use the `python3` already provided by the local environment or GitHub runner
  (support Python 3.9+ at runtime: use `Optional[...]` from `typing`, not
  `X | None` PEP 604 unions or parenthesized multi-context `with` blocks).
- Follow repository Python guidance and do not use `from __future__ import annotations`.
- Before pushing changes to `kdx-overlay`, run:

  ```shell
  python3 -m py_compile alias/scripts/apply-alias.py alias/scripts/render-install.py alias/scripts/test_apply_alias.py alias/scripts/test_render_install.py alias/vsix/rebrand.py
  python3 alias/scripts/test_apply_alias.py
  python3 alias/scripts/test_render_install.py
  uvx ruff check alias/scripts/ alias/vsix/rebrand.py
  uvx ruff format --check alias/scripts/ alias/vsix/rebrand.py
  node --check alias/vsix/extension-wrapper.js
  node alias/vsix/test-wrapper.js
  python3 alias/vsix/rebrand.py --platform darwin-arm64 --print-latest-json
  ```

- When verifying a real VSIX build locally, ensure its ZIP has no
  `extension/bin/` entries and no `TargetPlatform` in `extension.vsixmanifest`,
  install with `--force` into an isolated VS Code `--user-data-dir` and
  `--extensions-dir`, and confirm `kdx app-server` initializes cleanly.
