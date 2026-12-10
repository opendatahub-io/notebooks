from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from scripts.cve.cve_groups import BranchBatch, CVEGroup
from scripts.cve.plan_fix import build_branch_plan, build_fix_plan, parse_constraints_text, parse_fixed_version

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "classify"


def _load_fixture(key: str) -> dict:
    with open(FIXTURE_DIR / f"{key}.json", encoding="utf-8") as handle:
        return json.load(handle)


def test_parse_fixed_version_before() -> None:
    assert parse_fixed_version("GitPython before 3.1.59 Remote Code Execution") == "3.1.59"


def test_parse_constraints_text() -> None:
    text = "# comment\npillow>=12.2.0\nurllib3>=2.7.0\n"
    assert parse_constraints_text(text) == {"pillow": "12.2.0", "urllib3": "2.7.0"}


def test_build_fix_plan_for_rhoaieng_gitpython() -> None:
    issue = _load_fixture("RHOAIENG-91786")
    group = CVEGroup(
        cve_id="CVE-2026-78676",
        branch="rhoai-3.5",
        rhoaieng_keys=["RHOAIENG-91786"],
        summaries={"RHOAIENG-91786": issue["fields"]["summary"]},
    )
    plan = build_fix_plan(group, anchor_issue=issue, dry_run=True)
    assert plan.classification.action == "autofix"
    assert plan.package == "gitpython"
    assert plan.floor_version == "3.1.59"
    assert plan.constraint_line == "gitpython>=3.1.59"
    assert plan.pr_branch == "fix/cve-CVE-2026-78676-rhoai-3.5"


def test_build_fix_plan_comment_keys_include_rhai() -> None:
    issue = _load_fixture("RHAI-3507")
    group = CVEGroup(
        cve_id="CVE-2026-78676",
        branch="rhoai-3.5",
        rhoaieng_keys=["RHOAIENG-91786"],
        rhai_keys=["RHAI-3507"],
        summaries={"RHAI-3507": issue["fields"]["summary"]},
    )
    plan = build_fix_plan(group, anchor_issue=issue, dry_run=True)
    assert plan.classification.action == "autofix"
    assert plan.package == "gitpython"
    assert plan.comment_keys == ["RHAI-3507", "RHOAIENG-91786"]
    payload = plan.to_dict()
    assert payload["rhai_count"] == 1
    assert payload["rhoaieng_count"] == 1


def _issue_for(template: dict, *, key: str, cve_id: str, summary: str) -> dict:
    issue = deepcopy(template)
    issue["key"] = key
    issue["fields"]["summary"] = summary
    issue["fields"]["labels"] = [
        cve_id,
        "SecurityTracking",
        "pscomponent:rhoai/odh-workbench-jupyter-minimal-cpu",
    ]
    return issue


def test_build_branch_plan_combines_python_cves_and_skips_go(monkeypatch) -> None:
    monkeypatch.setattr("scripts.cve.plan_fix.read_constraints_for_branch", lambda *a, **kw: "")
    monkeypatch.setattr("scripts.cve.plan_fix.find_open_pr", lambda *a, **kw: None)
    monkeypatch.setattr("scripts.cve.plan_fix.find_open_branch_pr", lambda *a, **kw: None)

    template = _load_fixture("RHOAIENG-91786")
    gitpython_issue = template
    urllib3_issue = _issue_for(
        template,
        key="RHOAIENG-22222",
        cve_id="CVE-2026-22222",
        summary="CVE-2026-22222 urllib3: before 2.6.0 [rhoai-3.5]",
    )
    higher_gitpython = _issue_for(
        template,
        key="RHOAIENG-33333",
        cve_id="CVE-2026-33333",
        summary="CVE-2026-33333 GitPython: before 3.2.0 [rhoai-3.5]",
    )
    golang_issue = _issue_for(
        template,
        key="RHOAIENG-11111",
        cve_id="CVE-2026-11111",
        summary="github.com/opencontainers/runc before 1.2.0 [rhoai-3.5]",
    )
    golang_issue["fields"]["labels"].append("ecosystem:golang")

    batch = BranchBatch(
        branch="rhoai-3.5",
        groups=[
            CVEGroup(
                cve_id="CVE-2026-78676",
                branch="rhoai-3.5",
                rhoaieng_keys=["RHOAIENG-91786"],
            ),
            CVEGroup(
                cve_id="CVE-2026-22222",
                branch="rhoai-3.5",
                rhoaieng_keys=["RHOAIENG-22222"],
            ),
            CVEGroup(
                cve_id="CVE-2026-33333",
                branch="rhoai-3.5",
                rhoaieng_keys=["RHOAIENG-33333"],
            ),
            CVEGroup(
                cve_id="CVE-2026-11111",
                branch="rhoai-3.5",
                rhoaieng_keys=["RHOAIENG-11111"],
            ),
        ],
    )
    plan = build_branch_plan(
        batch,
        anchor_issues={
            "RHOAIENG-91786": gitpython_issue,
            "RHOAIENG-22222": urllib3_issue,
            "RHOAIENG-33333": higher_gitpython,
            "RHOAIENG-11111": golang_issue,
        },
        dry_run=True,
    )

    assert plan.verdict is None
    assert plan.pr_branch == "fix/cves-rhoai-3.5"
    assert plan.pr_title == "fix(cve): Python floors on rhoai-3.5 (3 CVEs)"
    assert plan.constraint_lines == ["gitpython>=3.2.0", "urllib3>=2.6.0"]
    gitpython_entry = next(entry for entry in plan.constraint_entries if entry["package"] == "gitpython")
    assert gitpython_entry["cve_ids"] == ["CVE-2026-33333", "CVE-2026-78676"]
    assert [item["group_key"] for item in plan.to_dict()["skipped_groups"]] == ["CVE-2026-11111:rhoai-3.5"]
    assert "RHOAIENG-11111" not in plan.comment_keys
    assert "RHOAIENG-91786" in plan.comment_keys
