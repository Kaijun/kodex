#!/usr/bin/env python3
"""Apply a configurable runtime alias to an upstream release checkout.

Uses structural, self-discovering replacements so upstream refactors (file
moves, formatting tweaks, removed optional crates, or rewritten shell snippets)
keep working while critical invariants still fail closed.
"""

import argparse
import json
import re
from pathlib import Path
from typing import Callable, Optional


RUST_DOT_CODEX_SUFFIXES = ('"', "/", "\\", "-")
RUST_STRING_LITERAL = r'(?:r(?P<hashes>#+)".*?"(?P=hashes)|r"[^"]*"|"(?:\\.|[^"\\])*")'
BIN_TARGET_RE = re.compile(
    r'(\[\[bin\]\](?:(?!\[\[|\n\[)[\s\S])*?\bname\s*=\s*")([^"]+)(")'
)
DEFAULT_RUN_RE = re.compile(r'(default-run\s*=\s*)"codex"')
BIN_NAME_RE = re.compile(r'\bbin_name\s*=\s*"codex"')
OVERRIDE_USAGE_RE = re.compile(r'(override_usage\s*=\s*")([^"]*)(")')
LATEST_RELEASE_URL_RE = re.compile(
    r'(const\s+LATEST_RELEASE_URL\s*:\s*&str\s*=\s*)"https://api\.github\.com/repos/openai/codex/releases/latest"(\s*;)'
)
CHECK_INTERVAL_RE = re.compile(r"Duration::hours\(\s*(?:/\*.*?\*/\s*)?\d+\s*\)")
RELEASE_TAG_PREFIX_RE = re.compile(r'\.strip_prefix\(\s*"rust-v"\s*\)')
STANDALONE_UNIX_ARM_RE = re.compile(
    r'(UpdateAction::StandaloneUnix\s*=>\s*\(\s*"sh"\s*,\s*&\[\s*"-c"\s*,\s*)(?:'
    + RUST_STRING_LITERAL
    + r")",
    re.DOTALL,
)
GET_UPDATE_ACTION_SIG_RE = re.compile(
    r"pub\s+fn\s+get_update_action\s*\(\s*\)\s*->\s*Option<UpdateAction>\s*\{"
)
LEGACY_INSTALL_COMMAND_RE = re.compile(
    r"curl -fsSL https://chatgpt\.com/codex/install\.sh \| [A-Z_]+=1 sh"
)
CURRENT_INSTALL_COMMAND_RE = re.compile(
    r'r#"s=\$\(curl -fsSL https://chatgpt\.com/codex/install\.sh\)'
    r' && [A-Z_]+=1 eval "\$s""#'
)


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


def replace_regex_exact(
    source: str,
    pattern: re.Pattern[str],
    replacement: Callable[[re.Match[str]], str],
    expected: int,
    *,
    source_name: str = "source",
    description: str = "pattern",
) -> str:
    updated, count = pattern.subn(replacement, source)
    if count != expected:
        raise RuntimeError(
            f"{source_name}: expected {expected} {description} match(es), found {count}"
        )
    return updated


def find_single_file(
    source_root: Path,
    preferred: str,
    glob_pattern: str,
    predicate: Callable[[str], bool],
    *,
    description: str,
) -> Path:
    preferred_path = source_root / preferred
    if preferred_path.is_file():
        return preferred_path
    matches = [
        path
        for path in sorted(source_root.glob(glob_pattern))
        if path.is_file() and predicate(path.read_text())
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f"expected 1 {description} file matching {glob_pattern}, found {len(matches)}"
        )
    return matches[0]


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


def rewrite_cargo_manifests(source_root: Path, alias: dict[str, str]) -> None:
    binary = alias["binary_name"]
    required_targets = {
        "codex": binary,
        "codex-code-mode-host": f"{binary}-code-mode-host",
    }
    optional_targets = {
        "codex-linux-sandbox": f"{binary}-linux-sandbox",
        "codex-execve-wrapper": f"{binary}-execve-wrapper",
        "codex-windows-sandbox-setup": f"{binary}-windows-sandbox-setup",
        "codex-command-runner": f"{binary}-command-runner",
    }
    all_targets = {**required_targets, **optional_targets}
    counts: dict[str, int] = {name: 0 for name in all_targets}
    cli_manifest: Optional[Path] = None

    for manifest in sorted(source_root.rglob("Cargo.toml")):
        source = manifest.read_text()

        def replace_bin(match: re.Match[str]) -> str:
            nonlocal cli_manifest
            name = match.group(2)
            if name not in all_targets:
                return match.group(0)
            counts[name] += 1
            if name == "codex":
                cli_manifest = manifest
            return f"{match.group(1)}{all_targets[name]}{match.group(3)}"

        updated = BIN_TARGET_RE.sub(replace_bin, source)
        if manifest == cli_manifest:
            updated = replace_regex_exact(
                updated,
                DEFAULT_RUN_RE,
                lambda m: f'{m.group(1)}"{binary}"',
                1,
                source_name=str(manifest),
                description='default-run = "codex"',
            )
        if updated != source:
            manifest.write_text(updated)

    for required_name in required_targets:
        if counts[required_name] != 1:
            raise RuntimeError(
                f"expected 1 [[bin]] target named {required_name!r}, found {counts[required_name]}"
            )


def _enclosing_clap_attr(source: str, position: int) -> str:
    start = source.rfind("#[clap(", 0, position)
    if start == -1:
        return ""
    end = source.find(")]", position)
    if end == -1:
        return ""
    return source[start : end + 2]


def rewrite_cli_main(source_root: Path, alias: dict[str, str]) -> None:
    binary = alias["binary_name"]
    display = alias["display_name"]
    cli = find_single_file(
        source_root,
        "cli/src/main.rs",
        "**/src/main.rs",
        lambda s: bool(BIN_NAME_RE.search(s)),
        description="CLI main.rs",
    )
    source = cli.read_text()

    def replace_bin_name(match: re.Match[str]) -> str:
        attr = _enclosing_clap_attr(source, match.start())
        if re.search(r'\bname\s*=\s*"', attr):
            return f'bin_name = "{binary}"'
        return f'name = "{binary}",\n    bin_name = "{binary}"'

    source = replace_regex_exact(
        source,
        BIN_NAME_RE,
        replace_bin_name,
        1,
        source_name=str(cli),
        description='bin_name = "codex"',
    )

    def replace_override_usage(match: re.Match[str]) -> str:
        usage, count = re.subn(r"\bcodex\b", binary, match.group(2))
        if count < 1:
            raise RuntimeError(
                f"{cli}: override_usage did not contain 'codex': {match.group(2)!r}"
            )
        return f"{match.group(1)}{usage}{match.group(3)}"

    source = replace_regex_exact(
        source,
        OVERRIDE_USAGE_RE,
        replace_override_usage,
        1,
        source_name=str(cli),
        description="override_usage",
    )

    for old, new in (
        ("/// Codex CLI", f"/// {display} CLI"),
        ("Updating Codex via", f"Updating {display} via"),
        ("Please restart Codex.", f"Please restart {display}."),
    ):
        source = source.replace(old, new)

    cli.write_text(source)


def rewrite_resume_command(source_root: Path, alias: dict[str, str]) -> None:
    binary = alias["binary_name"]
    preferred = source_root / "utils/cli/src/resume_command.rs"
    candidates = (
        [preferred]
        if preferred.is_file()
        else sorted(source_root.rglob("*resume_command*.rs"))
    )
    for path in candidates:
        if not path.is_file():
            continue
        source = path.read_text()
        updated = source.replace('"codex resume', f'"{binary} resume')
        if updated != source:
            path.write_text(updated)


def rewrite_unix_install_command(source: str, alias: dict[str, str]) -> str:
    install_command = (
        f"s=$(curl -fsSL https://github.com/{alias['repository']}"
        '/releases/latest/download/install.sh) && eval "$s"'
    )
    updated = replace_regex_exact(
        source,
        STANDALONE_UNIX_ARM_RE,
        lambda m: f'{m.group(1)}r#"{install_command}"#',
        1,
        source_name="update_action.rs",
        description="standalone Unix installer command",
    )
    # Best-effort rewrite of matching upstream test expectations and doc comments.
    updated = CURRENT_INSTALL_COMMAND_RE.sub(lambda _: f'r#"{install_command}"#', updated)
    updated = re.sub(
        f'"{LEGACY_INSTALL_COMMAND_RE.pattern}"',
        lambda _: f'r#"{install_command}"#',
        updated,
    )
    return LEGACY_INSTALL_COMMAND_RE.sub(lambda _: install_command, updated)


def replace_get_update_action(source: str, source_name: str) -> str:
    matches = list(GET_UPDATE_ACTION_SIG_RE.finditer(source))
    if len(matches) != 1:
        raise RuntimeError(
            f"{source_name}: expected 1 get_update_action() definition, found {len(matches)}"
        )
    match = matches[0]
    depth = 1
    index = match.end()
    while index < len(source) and depth > 0:
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        index += 1
    if depth != 0:
        raise RuntimeError(
            f"{source_name}: unclosed brace in get_update_action() definition"
        )
    replacement = (
        "pub fn get_update_action() -> Option<UpdateAction> {\n"
        "    Some(UpdateAction::StandaloneUnix)\n"
        "}"
    )
    return source[: match.start()] + replacement + source[index:]


def rewrite_tui_updates(source_root: Path, alias: dict[str, str]) -> None:
    updates = find_single_file(
        source_root,
        "tui/src/updates.rs",
        "tui/src/**/*.rs",
        lambda s: "LATEST_RELEASE_URL" in s,
        description="TUI updates.rs",
    )
    source = updates.read_text()
    update_url = (
        f"https://github.com/{alias['repository']}/releases/latest/download/kdx-update.json"
    )
    source = replace_regex_exact(
        source,
        LATEST_RELEASE_URL_RE,
        lambda m: f'{m.group(1)}"{update_url}"{m.group(2)}',
        1,
        source_name=str(updates),
        description="LATEST_RELEASE_URL",
    )
    source = replace_regex_exact(
        source,
        CHECK_INTERVAL_RE,
        lambda _: "Duration::hours(1)",
        1,
        source_name=str(updates),
        description="update check interval Duration::hours(...)",
    )
    updates.write_text(source)

    versions = find_single_file(
        source_root,
        "tui/src/update_versions.rs",
        "tui/src/**/*.rs",
        lambda s: "extract_version_from_latest_tag" in s,
        description="TUI update_versions.rs",
    )
    versions_source = replace_regex_exact(
        versions.read_text(),
        RELEASE_TAG_PREFIX_RE,
        lambda _: f'.strip_prefix("{alias["release_prefix"]}")',
        1,
        source_name=str(versions),
        description='strip_prefix("rust-v")',
    )
    versions.write_text(versions_source)

    action = find_single_file(
        source_root,
        "tui/src/update_action.rs",
        "tui/src/**/*.rs",
        lambda s: "UpdateAction::StandaloneUnix" in s,
        description="TUI update_action.rs",
    )
    action_source = rewrite_unix_install_command(action.read_text(), alias)
    action_source = replace_get_update_action(action_source, str(action))
    action.write_text(action_source)


def apply_runtime_identity(root: Path, alias: dict[str, str]) -> None:
    source_root = root / "codex-rs"
    for path in source_root.rglob("*.rs"):
        source = path.read_text()
        updated = rewrite_rust_source(source, alias)
        if updated != source:
            path.write_text(updated)

    rewrite_cargo_manifests(source_root, alias)
    rewrite_cli_main(source_root, alias)
    rewrite_resume_command(source_root, alias)
    rewrite_tui_updates(source_root, alias)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    alias = load_alias(args.config)
    apply_runtime_identity(args.root.resolve(), alias)


if __name__ == "__main__":
    main()
