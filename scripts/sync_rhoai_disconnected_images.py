#!/usr/bin/env python3
"""Sync 3.6 and 3.7 workbench refs from params.env into rhoai-disconnected-images.yaml.

A disconnected list line is editable only when the nearest preceding ``#`` comment
is a ``# 3.6:`` or ``# 3.7:`` section header. Any other comment ends the section,
so 3.5, 2025, training, Ray, and pipeline lines stay byte-for-byte as they are.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from manifests.tools.commit_env_refs import parse_env_file

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_MAP = _REPO_ROOT / "ci" / "rhoai_disconnected_sync_map.yaml"
_DEFAULT_PARAMS = _REPO_ROOT / "manifests" / "rhoai" / "base" / "params.env"
_SECTION_INSERT_ORDER = ("3-6", "3-7")
_EMPTY_DISCONNECTED_FILE = "additional-images:\n"
_FALLBACK_INSERT_MARKER = "# 2025-2:"

_MANAGED_KEY_RE = re.compile(r"^odh-workbench-.+-ubi9-3-(?P<minor>6|7)$")
_RHOAI_LINE_RE = re.compile(r"^(- )(registry\.redhat\.io/rhoai/[^:@\s]+)(?::[^@\s]+)?(@sha256:[a-f0-9]{64})\s*$")
_IMAGE_PREFIX_RE = re.compile(r"^registry\.redhat\.io/rhoai/[^:@\s]+$")


@dataclass(frozen=True)
class StreamSection:
    suffix: str
    section_marker: str
    header_if_missing: str
    insert_before_marker: str


def load_map(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        loaded = yaml.safe_load(fh)
    if not isinstance(loaded, dict):
        msg = f"disconnected sync map must be a mapping: {path}"
        raise ValueError(msg)
    return loaded


def notebook_branch_to_additional_branch(map_doc: dict, notebook_branch: str) -> str:
    """Return the same branch name when this train may update the disconnected list."""
    branches = map_doc.get("branches") or []
    if notebook_branch not in branches:
        msg = f"unsupported notebooks branch for disconnected sync: {notebook_branch!r}"
        raise ValueError(msg)
    return notebook_branch


def is_managed_param_key(key: str) -> bool:
    """True for ``odh-workbench-*-ubi9-3-6`` and ``*-ubi9-3-7`` keys only."""
    return _MANAGED_KEY_RE.fullmatch(key) is not None


def stream_suffix_from_param_key(key: str) -> str | None:
    match = _MANAGED_KEY_RE.fullmatch(key)
    if match is None:
        return None
    return f"3-{match.group('minor')}"


def image_pull_prefix(pull_spec: str) -> str:
    head = pull_spec.strip().split("@", 1)[0]
    if ":" in head:
        head = head.rpartition(":")[0]
    if _IMAGE_PREFIX_RE.fullmatch(head) is None:
        msg = f"not a registry.redhat.io/rhoai workbench reference: {pull_spec!r}"
        raise ValueError(msg)
    return head


def workbench_refs_from_params(params_path: Path, *, key_prefix: str) -> dict[tuple[str, str], str]:
    """Map ``(image repo, stream suffix)`` to the params.env pull spec, in file order."""
    env = parse_env_file(params_path)
    out: dict[tuple[str, str], str] = {}
    for key, value in env.items():
        if not key.startswith(key_prefix) or not is_managed_param_key(key):
            continue
        if not value.startswith("registry.redhat.io/rhoai/"):
            continue
        suffix = stream_suffix_from_param_key(key)
        if suffix is None:
            continue
        out[image_pull_prefix(value), suffix] = value.strip()
    return out


def parse_stream_sections(map_doc: dict) -> dict[str, StreamSection]:
    raw = map_doc.get("stream_sections") or {}
    sections: dict[str, StreamSection] = {}
    for suffix, cfg in raw.items():
        if suffix not in _SECTION_INSERT_ORDER:
            msg = f"stream section {suffix!r} is outside the 3.6/3.7 sync allowlist"
            raise ValueError(msg)
        sections[str(suffix)] = StreamSection(
            suffix=str(suffix),
            section_marker=cfg["section_marker"],
            header_if_missing=cfg["header_if_missing"],
            insert_before_marker=cfg["insert_before_marker"],
        )
    return sections


def _nearest_comment(lines: list[str], index: int) -> str | None:
    for line in reversed(lines[: index + 1]):
        stripped = line.strip()
        if stripped.startswith("#"):
            return stripped
    return None


def _stream_for_comment(comment: str | None, stream_sections: dict[str, StreamSection]) -> str | None:
    if comment is None:
        return None
    for suffix in _SECTION_INSERT_ORDER:
        section = stream_sections.get(suffix)
        if section is not None and comment.startswith(section.section_marker):
            return suffix
    return None


def _stream_at(lines: list[str], index: int, stream_sections: dict[str, StreamSection]) -> str | None:
    return _stream_for_comment(_nearest_comment(lines, index), stream_sections)


def _find_line_starting(lines: list[str], marker: str) -> int | None:
    for idx, line in enumerate(lines):
        if line.strip().startswith(marker):
            return idx
    return None


def _insert_new_section(lines: list[str], section: StreamSection, image_lines: list[str]) -> list[str]:
    """Place a new section above ``# 3.5:``, else above ``# 2025-2:``, else at the end."""
    block = [section.header_if_missing, *image_lines, ""]
    for marker in (section.insert_before_marker, _FALLBACK_INSERT_MARKER):
        insert_at = _find_line_starting(lines, marker)
        if insert_at is not None:
            return [*lines[:insert_at], *block, *lines[insert_at:]]
    if lines and lines[-1] != "":
        return [*lines, "", *block]
    return [*lines, *block]


def _section_end(lines: list[str], header_at: int) -> int:
    for offset in range(header_at + 1, len(lines)):
        if lines[offset].strip().startswith("#"):
            return offset
    return len(lines)


def _existing_pairs(lines: list[str], stream_sections: dict[str, StreamSection]) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for idx, line in enumerate(lines):
        match = _RHOAI_LINE_RE.match(line)
        if match is None:
            continue
        stream = _stream_at(lines, idx, stream_sections)
        if stream is None:
            continue
        found.add((match.group(2), stream))
    return found


def update_disconnected_yaml(
    lines: list[str],
    desired: dict[tuple[str, str], str],
    stream_sections: dict[str, StreamSection],
    *,
    add_missing: bool,
) -> tuple[list[str], int]:
    """Return updated lines and the number of workbench pull specs changed or added."""
    changes = 0
    updated: list[str] = []
    for idx, line in enumerate(lines):
        match = _RHOAI_LINE_RE.match(line)
        stream = _stream_at(lines, idx, stream_sections) if match is not None else None
        if match is None or stream is None:
            updated.append(line)
            continue
        new_spec = desired.get((match.group(2), stream))
        if new_spec is None:
            updated.append(line)
            continue
        new_line = f"- {new_spec}"
        if new_line != line.rstrip():
            changes += 1
            updated.append(new_line)
        else:
            updated.append(line)

    if not add_missing:
        return updated, changes

    present = _existing_pairs(updated, stream_sections)
    missing_by_stream: dict[str, list[str]] = {}
    for (repo, stream), spec in desired.items():
        if stream not in stream_sections or (repo, stream) in present:
            continue
        missing_by_stream.setdefault(stream, []).append(f"- {spec}")

    for stream in _SECTION_INSERT_ORDER:
        new_lines = missing_by_stream.get(stream)
        section = stream_sections.get(stream)
        if not new_lines or section is None:
            continue
        header_at = _find_line_starting(updated, section.section_marker)
        if header_at is not None:
            insert_at = _section_end(updated, header_at)
            updated[insert_at:insert_at] = new_lines
        else:
            updated = _insert_new_section(updated, section, new_lines)
        changes += len(new_lines)

    return updated, changes


def sync_file(
    *,
    params_path: Path,
    disconnected_path: Path,
    map_path: Path,
    add_missing: bool,
    dry_run: bool = False,
) -> int:
    map_doc = load_map(map_path)
    key_prefix = str(map_doc.get("param_key_prefix", "odh-workbench-"))
    desired = workbench_refs_from_params(params_path, key_prefix=key_prefix)
    stream_sections = parse_stream_sections(map_doc)
    original = (
        disconnected_path.read_text(encoding="utf-8") if disconnected_path.is_file() else _EMPTY_DISCONNECTED_FILE
    )
    new_lines, changes = update_disconnected_yaml(
        original.splitlines(),
        desired,
        stream_sections,
        add_missing=add_missing,
    )
    if changes == 0 or dry_run:
        return changes
    rendered = "\n".join(new_lines)
    if original.endswith("\n") or original == "":
        rendered += "\n"
    disconnected_path.write_text(rendered, encoding="utf-8")
    return changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--notebook-branch",
        help="Notebooks branch that changed, for example rhoai-3.7-ea.1. The disconnected branch has the same name.",
    )
    parser.add_argument("--params", type=Path, default=_DEFAULT_PARAMS, help="Path to manifests/rhoai/base/params.env")
    parser.add_argument("--disconnected-yaml", type=Path, help="Path to rhoai-disconnected-images.yaml")
    parser.add_argument("--map", type=Path, default=_DEFAULT_MAP, help="Path to ci/rhoai_disconnected_sync_map.yaml")
    parser.add_argument("--no-add-missing", action="store_true", help="Only update lines that already exist")
    parser.add_argument("--dry-run", action="store_true", help="Report how many pull specs would change")
    args = parser.parse_args(argv)

    if args.disconnected_yaml is None:
        parser.error("--disconnected-yaml is required")

    if args.notebook_branch:
        target = notebook_branch_to_additional_branch(load_map(args.map), args.notebook_branch)
        print(f"notebooks branch {args.notebook_branch!r} -> additional-images branch {target!r}", file=sys.stderr)

    changes = sync_file(
        params_path=args.params,
        disconnected_path=args.disconnected_yaml,
        map_path=args.map,
        add_missing=not args.no_add_missing,
        dry_run=args.dry_run,
    )
    verb = "would apply" if args.dry_run else "applied"
    print(f"{verb} {changes} change(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
