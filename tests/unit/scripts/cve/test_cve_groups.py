from __future__ import annotations

import json
from pathlib import Path

from scripts.cve.cve_groups import (
    CVEGroup,
    group_issues,
    notebooks_prodsec_jql,
    notebooks_rhoaieng_jql,
    select_queue,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "classify"


def _load_fixture(key: str) -> dict:
    with open(FIXTURE_DIR / f"{key}.json", encoding="utf-8") as handle:
        return json.load(handle)


def test_notebooks_prodsec_jql_includes_rhai_and_rhoaieng() -> None:
    jql = notebooks_prodsec_jql()
    assert "project in (RHOAIENG, RHAI)" in jql
    assert 'component = "Notebooks Images"' in jql
    assert "labels = SecurityTracking" in jql
    assert "assignee" not in jql
    assert notebooks_rhoaieng_jql() == jql
    assert "assignee = currentUser()" in notebooks_prodsec_jql(assignee_scope="current")
    assert "assignee is EMPTY" in notebooks_prodsec_jql(assignee_scope="empty")


def _owned(key: str, project: str, cve: str, branch: str, account_id: str | None) -> dict:
    fields: dict = {
        "project": {"key": project},
        "summary": f"{cve} example [{branch}]",
        "labels": [cve],
        "issuelinks": [],
        "assignee": {"accountId": account_id} if account_id else None,
    }
    return {"key": key, "fields": fields}


def test_select_queue_prefers_mine_and_skips_other_owners() -> None:
    me = "me"
    other = "other"
    issues = [
        _owned("RHAI-1", "RHAI", "CVE-2026-0001", "rhoai-3.5", me),
        _owned("RHAI-2", "RHAI", "CVE-2026-0001", "rhoai-3.5", None),
        _owned("RHAI-3", "RHAI", "CVE-2026-0002", "rhoai-3.5", None),
        _owned("RHAI-4", "RHAI", "CVE-2026-0003", "rhoai-3.5", other),
        _owned("RHAI-5", "RHAI", "CVE-2026-0004", "rhoai-3.5", me),
        _owned("RHAI-6", "RHAI", "CVE-2026-0004", "rhoai-3.5", other),
    ]
    selection = select_queue(issues, me)
    assert selection.scope == "assigned-to-me"
    assert [group.group_key for group in selection.groups] == ["CVE-2026-0001:rhoai-3.5"]
    assert [group.group_key for group in selection.unassigned] == ["CVE-2026-0002:rhoai-3.5"]
    assert [item[0] for item in selection.skipped] == [
        "CVE-2026-0003:rhoai-3.5",
        "CVE-2026-0004:rhoai-3.5",
    ]


def test_select_queue_uses_unassigned_when_nothing_is_mine() -> None:
    issues = [_owned("RHAI-3", "RHAI", "CVE-2026-0002", "rhoai-3.5", None)]
    selection = select_queue(issues, "me")
    assert selection.scope == "unassigned"
    assert [group.group_key for group in selection.groups] == ["CVE-2026-0002:rhoai-3.5"]


def test_group_issues_merges_rhoaieng_and_rhai_by_cve_branch() -> None:
    rhoaieng = _load_fixture("RHOAIENG-91786")
    rhai = _load_fixture("RHAI-3507")
    groups = group_issues([rhoaieng, rhai])
    group = groups["CVE-2026-78676", "rhoai-3.5"]
    assert group.rhoaieng_keys == [rhoaieng["key"]]
    assert group.rhai_keys == [rhai["key"]]
    assert group.source_keys == [rhoaieng["key"], rhai["key"]]
    assert group.anchor_key == rhoaieng["key"]
    assert group.ticket_count == 2


def test_cve_group_anchor_prefers_rhai_when_no_rhoaieng() -> None:
    rhai = _load_fixture("RHAI-3507")
    group = CVEGroup(
        cve_id="CVE-2026-78676",
        branch="rhoai-3.5",
        rhai_keys=[rhai["key"]],
    )
    assert group.anchor_key == rhai["key"]
    assert group.source_keys == [rhai["key"]]
