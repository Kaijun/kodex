#!/usr/bin/env python3
"""Apply a configurable runtime alias to an upstream release checkout."""

import argparse
import json
import re
from pathlib import Path
from typing import Optional


RUST_DOT_CODEX_SUFFIXES = ('"', "/", "\\", "-")


def load_alias(path: Path) -> dict[str, str]:
    alias = json.loads(path.read_text())
    required = {
        "display_name",
        "binary_name",
        "home_dir",
        "env_prefix",
        "repository",
        "release_prefix",
    }
    missing = required.difference(alias)
    if missing:
        raise ValueError(f"missing alias fields: {', '.join(sorted(missing))}")
    if not re.fullmatch(r"[a-z][a-z0-9-]*", alias["binary_name"]):
        raise ValueError("binary_name must be a lowercase command name")
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", alias["env_prefix"]):
        raise ValueError("env_prefix must be an uppercase environment prefix")
    if alias["home_dir"] != f".{alias['binary_name']}":
        raise ValueError("home_dir must be the dot-prefixed binary_name")
    return alias


def replace_exact(
    path: Path, old: str, new: str, expected: Optional[int] = None
) -> None:
    source = path.read_text()
    path.write_text(
        replace_exact_text(source, old, new, expected, source_name=str(path))
    )


def replace_exact_text(
    source: str,
    old: str,
    new: str,
    expected: Optional[int] = None,
    *,
    source_name: str = "source",
) -> str:
    count = source.count(old)
    if expected is not None and count != expected:
        raise RuntimeError(
            f"{source_name}: expected {expected} occurrence(s) of {old!r}, found {count}"
        )
    return source.replace(old, new)


def rewrite_rust_source(source: str, alias: dict[str, str]) -> str:
    binary = alias["binary_name"]
    replacements = (
        ("CODEX_", f"{alias['env_prefix']}_"),
        (".codex-plugin", f".{binary}-plugin"),
        ("codex-code-mode-host", f"{binary}-code-mode-host"),
        ("codex-command-runner", f"{binary}-command-runner"),
        ("codex-execve-wrapper", f"{binary}-execve-wrapper"),
        ("codex-linux-sandbox", f"{binary}-linux-sandbox"),
        ("codex-windows-sandbox", f"{binary}-windows-sandbox"),
        ("codex-arg0", f"{binary}-arg0"),
        ("codex-main", f"{binary}-main"),
        ("codex-path", f"{binary}-path"),
        ("--codex-run-as-", f"--{binary}-run-as-"),
        ("/etc/codex/", f"/etc/{binary}/"),
        ("codex_auth.age", f"{binary}_auth.age"),
    )
    for old, new in replacements:
        source = source.replace(old, new)
    for suffix in RUST_DOT_CODEX_SUFFIXES:
        source = source.replace(f".codex{suffix}", f"{alias['home_dir']}{suffix}")
    return source


def rewrite_unix_install_command(source: str, alias: dict[str, str]) -> str:
    # Support both upstream installer forms, including after env-prefix rewriting.
    legacy_command = (
        r"curl -fsSL https://chatgpt\.com/codex/install\.sh \| [A-Z_]+=1 sh"
    )
    pattern = (
        f'"{legacy_command}"'
        r'|r#"s=\$\(curl -fsSL https://chatgpt\.com/codex/install\.sh\)'
        r' && [A-Z_]+=1 eval "\$s""#'
    )
    runtime_pattern = (
        r'UpdateAction::StandaloneUnix\s*=>\s*\(\s*"sh",\s*&\[\s*"-c",\s*'
        f"(?:{pattern})"
    )
    count = len(re.findall(runtime_pattern, source))
    if count != 1:
        raise RuntimeError(
            f"expected 1 standalone Unix installer command, found {count}"
        )
    install_command = (
        f"s=$(curl -fsSL https://github.com/{alias['repository']}"
        '/releases/latest/download/install.sh) && eval "$s"'
    )
    # Also update matching upstream test expectations and the legacy doc comment.
    updated = re.sub(pattern, lambda _: f'r#"{install_command}"#', source)
    return re.sub(legacy_command, lambda _: install_command, updated)


def apply_runtime_identity(root: Path, alias: dict[str, str]) -> None:
    binary = alias["binary_name"]
    display = alias["display_name"]
    source_root = root / "codex-rs"
    for path in source_root.rglob("*.rs"):
        source = path.read_text()
        updated = rewrite_rust_source(source, alias)
        if updated != source:
            path.write_text(updated)

    binary_targets = (
        ("cli/Cargo.toml", "codex", binary),
        (
            "code-mode-host/Cargo.toml",
            "codex-code-mode-host",
            f"{binary}-code-mode-host",
        ),
        ("linux-sandbox/Cargo.toml", "codex-linux-sandbox", f"{binary}-linux-sandbox"),
        (
            "windows-sandbox-rs/Cargo.toml",
            "codex-windows-sandbox-setup",
            f"{binary}-windows-sandbox-setup",
        ),
        (
            "windows-sandbox-rs/Cargo.toml",
            "codex-command-runner",
            f"{binary}-command-runner",
        ),
    )
    for relative_path, old_name, new_name in binary_targets:
        replace_exact(
            source_root / relative_path,
            f'[[bin]]\nname = "{old_name}"',
            f'[[bin]]\nname = "{new_name}"',
            1,
        )

    # Upstream removed this crate with the patched zsh backend in October 2026.
    # Keep older release support without making other binary targets optional.
    legacy_manifest = source_root / "shell-escalation/Cargo.toml"
    if legacy_manifest.exists():
        replace_exact(
            legacy_manifest,
            '[[bin]]\nname = "codex-execve-wrapper"',
            f'[[bin]]\nname = "{binary}-execve-wrapper"',
            1,
        )

    replace_exact(
        source_root / "cli/Cargo.toml",
        'default-run = "codex"',
        f'default-run = "{binary}"',
        1,
    )

    cli = source_root / "cli/src/main.rs"
    replace_exact(cli, "/// Codex CLI", f"/// {display} CLI", 1)
    replace_exact(
        cli,
        "#[clap(\n    author,",
        f'#[clap(\n    name = "{binary}",\n    author,',
        1,
    )
    replace_exact(cli, 'bin_name = "codex",', f'bin_name = "{binary}",', 1)
    replace_exact(
        cli,
        'override_usage = "codex [OPTIONS] [PROMPT]\\n       codex [OPTIONS] <COMMAND> [ARGS]"',
        f'override_usage = "{binary} [OPTIONS] [PROMPT]\\n       {binary} [OPTIONS] <COMMAND> [ARGS]"',
        1,
    )
    replace_exact(cli, "Updating Codex via", f"Updating {display} via", 1)
    replace_exact(cli, "Please restart Codex.", f"Please restart {display}.", 1)

    resume = source_root / "utils/cli/src/resume_command.rs"
    replace_exact(resume, '"codex resume', f'"{binary} resume')

    updates = source_root / "tui/src/updates.rs"
    replace_exact(
        updates,
        'const LATEST_RELEASE_URL: &str = "https://api.github.com/repos/openai/codex/releases/latest";',
        f'const LATEST_RELEASE_URL: &str = "https://github.com/{alias["repository"]}/releases/latest/download/kdx-update.json";',
        1,
    )
    replace_exact(updates, "Duration::hours(20)", "Duration::hours(1)", 1)

    versions = source_root / "tui/src/update_versions.rs"
    replace_exact(
        versions,
        '.strip_prefix("rust-v")',
        f'.strip_prefix("{alias["release_prefix"]}")',
        1,
    )

    action = source_root / "tui/src/update_action.rs"
    source = rewrite_unix_install_command(action.read_text(), alias)
    old_function = (
        "pub fn get_update_action() -> Option<UpdateAction> {\n"
        "    UpdateAction::from_install_context(InstallContext::current())\n"
        "}"
    )
    new_function = (
        "pub fn get_update_action() -> Option<UpdateAction> {\n"
        "    Some(UpdateAction::StandaloneUnix)\n"
        "}"
    )
    if old_function not in source:
        raise RuntimeError(f"{action}: update action function changed upstream")
    action.write_text(source.replace(old_function, new_function))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    alias = load_alias(args.config)
    apply_runtime_identity(args.root.resolve(), alias)


if __name__ == "__main__":
    main()
