#!/usr/bin/env python3
"""Orchestrate /fix-cve workflows (RHAIENG-7190, RHAI-151198).

Usage:
    python scripts/cve/fix_cve.py --dry-run
    python scripts/cve/fix_cve.py --branch rhoai-3.5 --dry-run
    python scripts/cve/fix_cve.py RHOAIENG-91786 --dry-run
    python scripts/cve/fix_cve.py --count 2 --dry-run
    python scripts/cve/fix_cve.py CVE-2026-78676 --single --dry-run

The default plan is one pull request for every fixable Python CVE on a
release branch. ``--single`` keeps the older one-CVE plan.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from scripts.cve.cve_groups import (
    BranchBatch,
    CVEGroup,
    _validate_branch,
    batch_groups_by_branch,
    discover_open_groups,
    group_from_issue,
    resolve_input,
)
from scripts.cve.jira_client import JiraClient
from scripts.cve.plan_fix import build_branch_plan, format_branch_plan

ISSUE_FIELDS = "key,summary,status,labels,description,issuetype,issuelinks,project,components,due"


def _load_issue_from_fixture(fixture_dir: Path, issue_key: str) -> dict[str, Any]:
    fixture_path = (fixture_dir / f"{issue_key}.json").resolve()
    if fixture_path.parent != fixture_dir.resolve() or not fixture_path.is_file():
        raise SystemExit(f"fixture not found for {issue_key}: {fixture_path}")
    return json.loads(fixture_path.read_text(encoding="utf-8"))


def _group_from_loaded_issue(issue: dict[str, Any], issue_key: str) -> CVEGroup:
    cve_id = issue["fields"]["labels"][0]
    branch = "rhoai-3.5"
    for label in issue["fields"]["labels"]:
        if label.startswith("CVE-"):
            cve_id = label
    match = re.search(r"\[(rhoai-\d+\.\d+)]", issue["fields"]["summary"])
    if match:
        branch = match.group(1)
    return CVEGroup(
        cve_id=cve_id,
        branch=branch,
        rhoaieng_keys=[issue_key] if issue_key.startswith("RHOAIENG-") else [],
        rhai_keys=[issue_key] if issue_key.startswith("RHAI-") else [],
        rhaieng_keys=[issue_key] if issue_key.startswith("RHAIENG-") else [],
        summaries={issue_key: issue["fields"]["summary"]},
    )


def _as_batches(groups: list[CVEGroup], *, single: bool) -> list[BranchBatch]:
    if single:
        return [BranchBatch(branch=group.branch, groups=[group]) for group in groups]
    return batch_groups_by_branch(groups)


def _batches_for_branches(
    client: JiraClient,
    branches: set[str],
    *,
    seed: list[CVEGroup],
    max_results: int,
) -> list[BranchBatch]:
    discovered = [group for group in discover_open_groups(client, max_results=max_results) if group.branch in branches]
    known = {(group.cve_id, group.branch) for group in discovered}
    for group in seed:
        if group.branch in branches and (group.cve_id, group.branch) not in known:
            discovered.append(group)
    return batch_groups_by_branch(discovered)


def _resolve_batches(
    client: JiraClient | None,
    args: argparse.Namespace,
) -> list[BranchBatch]:
    fixture_file = None
    if args.issue_key and args.fixture_dir:
        fixture_file = args.fixture_dir / f"{args.issue_key}.json"

    if args.issue_key and args.fixture_dir and client is None:
        issue = _load_issue_from_fixture(args.fixture_dir, args.issue_key)
        return _as_batches([_group_from_loaded_issue(issue, args.issue_key)], single=args.single)

    if client and fixture_file is not None and fixture_file.is_file():
        issue = _load_issue_from_fixture(args.fixture_dir, args.issue_key)
        groups = [group_from_issue(client, issue)]
        if args.single:
            return _as_batches(groups, single=True)
        branches = {_validate_branch(args.branch)} if args.branch else {group.branch for group in groups}
        return _batches_for_branches(client, branches, seed=groups, max_results=args.max_results)

    if not client:
        raise SystemExit("Jira client required (set JIRA credentials or use --fixture-dir offline)")

    if args.issue_key:
        groups = resolve_input(client, args.issue_key, branch=args.branch)
        if args.single:
            return _as_batches(groups, single=True)
        branches = {_validate_branch(args.branch)} if args.branch else {group.branch for group in groups}
        return _batches_for_branches(client, branches, seed=groups, max_results=args.max_results)

    groups = discover_open_groups(client, max_results=args.max_results)
    if args.branch:
        branch = _validate_branch(args.branch)
        groups = [group for group in groups if group.branch == branch]
    if args.single:
        groups = sorted(groups, key=lambda group: (-len(group.source_keys), group.cve_id))
        return _as_batches(groups[: args.count], single=True)
    return batch_groups_by_branch(groups)[: args.count]


def _anchor_issue(client: JiraClient | None, group: CVEGroup, args: argparse.Namespace) -> dict[str, Any]:
    anchor_key = group.anchor_key or args.issue_key
    if args.fixture_dir and anchor_key:
        try:
            return _load_issue_from_fixture(args.fixture_dir, anchor_key)
        except SystemExit:
            pass
    if client and anchor_key:
        return client.get_issue(anchor_key, ISSUE_FIELDS)
    raise SystemExit(f"unable to load anchor issue for group {group.group_key}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "issue_key",
        nargs="?",
        help="CVE id, RHOAIENG/RHAI ProdSec key, or legacy RHAIENG parent key. Selects that release branch.",
    )
    parser.add_argument("--branch", help="Plan only this release branch (for example rhoai-3.5)")
    parser.add_argument(
        "--count",
        type=int,
        default=1,
        help="Number of release-branch batches to plan. With --single, number of CVE groups.",
    )
    parser.add_argument(
        "--single",
        action="store_true",
        help="Plan one CVE per pull request instead of every fixable CVE on the branch",
    )
    parser.add_argument("--max-results", type=int, default=500, help="Max Jira issues to scan")
    parser.add_argument("--repo", default="red-hat-data-services/notebooks")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--fixture-dir",
        type=Path,
        default=Path("tests/unit/scripts/cve/fixtures/classify"),
        help="Offline Jira fixtures keyed by issue id",
    )
    parser.add_argument("--dry-run", action="store_true", help="Plan only; no git/PR/Jira writes")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON plan output")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable plan JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    client: JiraClient | None
    try:
        client = JiraClient.from_env()
    except Exception:
        client = None

    batches = _resolve_batches(client, args)
    if not batches:
        print("No actionable CVE groups found.")
        return 1

    exit_code = 0
    for batch in batches:
        anchors = {group.anchor_key: _anchor_issue(client, group, args) for group in batch.groups}
        plan = build_branch_plan(
            batch,
            anchor_issues=anchors,
            repo=args.repo,
            repo_root=args.repo_root,
            dry_run=args.dry_run,
        )

        if args.json:
            indent = 2 if args.pretty else None
            print(json.dumps(plan.to_dict(), indent=indent))
        else:
            print(format_branch_plan(plan))

        if plan.verdict in {"not_fixable", "needs_info"}:
            exit_code = 2

        if args.dry_run and not args.json:
            print("\nDry-run only — no git commits, PRs, or Jira updates performed.")

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
