"""Unit tests for scripts/sync_rhoai_disconnected_images.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.sync_rhoai_disconnected_images import (
    image_pull_prefix,
    is_managed_param_key,
    load_map,
    notebook_branch_to_additional_branch,
    parse_stream_sections,
    sync_file,
    update_disconnected_yaml,
    workbench_refs_from_params,
)

_MAP = Path(__file__).resolve().parents[3] / "ci" / "rhoai_disconnected_sync_map.yaml"
_REPO = "registry.redhat.io/rhoai/odh-workbench-jupyter-minimal-cpu-py312-rhel9"
_TRUSTYAI = "registry.redhat.io/rhoai/odh-workbench-jupyter-trustyai-cpu-py312-rhel9"
_CODESERVER = "registry.redhat.io/rhoai/odh-workbench-codeserver-minimal-cpu-py312-rhel9"
_TRAINING = "registry.redhat.io/rhoai/odh-th-torch-cpu-py312-rhel9"
_PIPELINE = "registry.redhat.io/rhoai/odh-pipeline-runtime-minimal-cpu-py312-rhel9"
_DIGEST_35 = "a" * 64
_DIGEST_2025 = "b" * 64
_DIGEST_34 = "c" * 64
_DIGEST_TRAINING = "d" * 64
_DIGEST_PIPELINE = "e" * 64
_DIGEST_36_OLD = "1" * 64
_DIGEST_36_NEW = "2" * 64
_DIGEST_37 = "3" * 64
_TAG_36 = "v3.6.0-1796411078"
_TAG_37 = "v3.7.0-1800000001"

_FROZEN_LIST = f"""\
additional-images:
# 3.5 training runtime images (additional)
- {_TRAINING}@{_DIGEST_TRAINING}
# Notebooks N-1 images. Addidtional list:
# 3.5: images
- {_REPO}@{_DIGEST_35}
# 2025-2: their inclusion on upcoming releases is due to RHAIRFE-895
- {_REPO}@{_DIGEST_2025}
# 2025-2: pipeline images, their inclusion on upcoming releases is due to RHAIRFE-895
- {_PIPELINE}@{_DIGEST_PIPELINE}
# 3.4: images
- {_REPO}@{_DIGEST_34}
"""

_EXPECTED_BRANCHES = {
    "rhoai-3.7": "rhoai-3.7",
    "rhoai-3.7-ea.1": "rhoai-3.7-ea.1",
    "rhoai-3.7-ea.2": "rhoai-3.7-ea.2",
    "rhoai-3.8": "rhoai-3.8",
    "rhoai-3.8-ea.1": "rhoai-3.8-ea.1",
    "rhoai-3.8-ea.2": "rhoai-3.8-ea.2",
    "rhoai-3.8EA1": "rhoai-3.8EA1",
}


def _sections():
    return parse_stream_sections(load_map(_MAP))


def test_managed_param_keys_are_3_6_and_3_7_only() -> None:
    assert is_managed_param_key("odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6")
    assert is_managed_param_key("odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-7")
    assert not is_managed_param_key("odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5")
    assert not is_managed_param_key("odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-4")
    assert not is_managed_param_key("odh-workbench-jupyter-minimal-cpu-py312-ubi9-2025-2")
    assert not is_managed_param_key("odh-workbench-jupyter-minimal-cpu-py312-ubi9-2025-1")
    assert not is_managed_param_key("odh-pipeline-runtime-minimal-cpu-py312-ubi9-3-6")


def test_branch_map_targets_3_7_and_3_8_trains() -> None:
    map_doc = load_map(_MAP)
    for notebook_branch, additional_branch in _EXPECTED_BRANCHES.items():
        assert notebook_branch_to_additional_branch(map_doc, notebook_branch) == additional_branch
    assert set(parse_stream_sections(map_doc)) == {"3-6", "3-7"}


def test_rhoai_3_6_is_not_a_disconnected_sync_target() -> None:
    with pytest.raises(ValueError, match=r"rhoai-3\.6"):
        notebook_branch_to_additional_branch(load_map(_MAP), "rhoai-3.6")


def test_image_pull_prefix_drops_tag_and_digest() -> None:
    spec = f"{_REPO}:{_TAG_36}@sha256:{_DIGEST_36_NEW}"
    assert image_pull_prefix(spec) == _REPO


def test_workbench_refs_ignore_older_streams_and_pipeline_keys(tmp_path: Path) -> None:
    params = tmp_path / "params.env"
    params.write_text(
        "\n".join(
            [
                f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5={_REPO}@sha256:{_DIGEST_35}",
                f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6={_REPO}:{_TAG_36}@sha256:{_DIGEST_36_NEW}",
                f"odh-pipeline-runtime-minimal-cpu-py312-ubi9-3-6={_PIPELINE}:{_TAG_36}@sha256:{_DIGEST_PIPELINE}",
                f"odh-workbench-codeserver-minimal-cpu-py312-ubi9-3-7={_CODESERVER}:{_TAG_37}@sha256:{_DIGEST_37}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    desired = workbench_refs_from_params(params, key_prefix="odh-workbench-")
    assert desired == {
        (_REPO, "3-6"): f"{_REPO}:{_TAG_36}@sha256:{_DIGEST_36_NEW}",
        (_CODESERVER, "3-7"): f"{_CODESERVER}:{_TAG_37}@sha256:{_DIGEST_37}",
    }


def test_updates_existing_3_6_line_and_leaves_3_5_unchanged(tmp_path: Path) -> None:
    existing = f"""\
# 3.6: images
- {_REPO}:{_TAG_36}@sha256:{_DIGEST_36_OLD}
# 3.5: images
- {_REPO}@sha256:{_DIGEST_35}
"""
    params = tmp_path / "params.env"
    params.write_text(
        "\n".join(
            [
                f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6={_REPO}:{_TAG_36}@sha256:{_DIGEST_36_NEW}",
                f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5={_REPO}@sha256:{'f' * 64}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    new_lines, changes = update_disconnected_yaml(
        existing.splitlines(),
        workbench_refs_from_params(params, key_prefix="odh-workbench-"),
        _sections(),
        add_missing=False,
    )
    assert changes == 1
    assert new_lines[1] == f"- {_REPO}:{_TAG_36}@sha256:{_DIGEST_36_NEW}"
    assert new_lines[3] == f"- {_REPO}@sha256:{_DIGEST_35}"


def test_inserts_3_6_then_3_7_before_2025_and_keeps_other_sections(tmp_path: Path) -> None:
    params = tmp_path / "params.env"
    params.write_text(
        "\n".join(
            [
                f"odh-workbench-jupyter-trustyai-cpu-py312-ubi9-3-6={_TRUSTYAI}:{_TAG_36}@sha256:{_DIGEST_36_NEW}",
                f"odh-workbench-codeserver-minimal-cpu-py312-ubi9-3-6={_CODESERVER}:{_TAG_36}@sha256:{_DIGEST_36_OLD}",
                f"odh-workbench-codeserver-minimal-cpu-py312-ubi9-3-7={_CODESERVER}:{_TAG_37}@sha256:{_DIGEST_37}",
                f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5={_REPO}@sha256:{'f' * 64}",
                f"odh-pipeline-runtime-minimal-cpu-py312-ubi9-3-6={_PIPELINE}:{_TAG_36}@sha256:{_DIGEST_PIPELINE}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    new_lines, changes = update_disconnected_yaml(
        _FROZEN_LIST.splitlines(),
        workbench_refs_from_params(params, key_prefix="odh-workbench-"),
        _sections(),
        add_missing=True,
    )
    blob = "\n".join(new_lines)
    assert changes == 3
    assert f"- {_TRAINING}@{_DIGEST_TRAINING}" in blob
    assert f"- {_REPO}@{_DIGEST_35}" in blob
    assert f"- {_REPO}@{_DIGEST_2025}" in blob
    assert f"- {_PIPELINE}@{_DIGEST_PIPELINE}" in blob
    assert f"- {_REPO}@{_DIGEST_34}" in blob
    assert "f" * 64 not in blob
    section_36 = blob.index("# 3.6: images")
    section_37 = blob.index("# 3.7: images")
    section_35 = blob.index("# 3.5: images")
    assert blob.index(f"- {_TRAINING}@{_DIGEST_TRAINING}") < section_36 < section_37 < section_35
    trustyai_at = blob.index(f"- {_TRUSTYAI}:{_TAG_36}@sha256:{_DIGEST_36_NEW}")
    codeserver_36_at = blob.index(f"- {_CODESERVER}:{_TAG_36}@sha256:{_DIGEST_36_OLD}")
    assert section_36 < trustyai_at < codeserver_36_at < section_37
    assert f"- {_CODESERVER}:{_TAG_37}@sha256:{_DIGEST_37}" in blob
    frozen_prefixes = (
        f"- {_TRAINING}@",
        f"- {_REPO}@{_DIGEST_35}",
        f"- {_REPO}@{_DIGEST_2025}",
        f"- {_PIPELINE}@",
        f"- {_REPO}@{_DIGEST_34}",
    )
    for line in _FROZEN_LIST.splitlines():
        if line.startswith(frozen_prefixes):
            assert line in new_lines


def test_appends_sections_when_the_3_5_anchor_is_absent(tmp_path: Path) -> None:
    params = tmp_path / "params.env"
    params.write_text(
        f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6={_REPO}:{_TAG_36}@sha256:{_DIGEST_36_NEW}\n",
        encoding="utf-8",
    )
    original = "additional-images:\n"
    new_lines, changes = update_disconnected_yaml(
        original.splitlines(),
        workbench_refs_from_params(params, key_prefix="odh-workbench-"),
        _sections(),
        add_missing=True,
    )
    blob = "\n".join(new_lines)
    assert changes == 1
    assert blob.startswith("additional-images:")
    assert f"- {_REPO}:{_TAG_36}@sha256:{_DIGEST_36_NEW}" in blob


def test_sync_creates_a_missing_disconnected_file(tmp_path: Path) -> None:
    params = tmp_path / "params.env"
    disconnected = tmp_path / "rhoai-disconnected-images.yaml"
    params.write_text(
        f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6={_REPO}:{_TAG_36}@sha256:{_DIGEST_36_NEW}\n",
        encoding="utf-8",
    )
    changes = sync_file(
        params_path=params,
        disconnected_path=disconnected,
        map_path=_MAP,
        add_missing=True,
        dry_run=False,
    )
    assert changes == 1
    assert disconnected.read_text(encoding="utf-8").startswith("additional-images:\n")
    assert f"{_TAG_36}@sha256:{_DIGEST_36_NEW}" in disconnected.read_text(encoding="utf-8")


def test_dry_run_does_not_rewrite_the_disconnected_file(tmp_path: Path) -> None:
    params = tmp_path / "params.env"
    disconnected = tmp_path / "rhoai-disconnected-images.yaml"
    params.write_text(
        f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6={_REPO}:{_TAG_36}@sha256:{_DIGEST_36_NEW}\n",
        encoding="utf-8",
    )
    disconnected.write_text(_FROZEN_LIST, encoding="utf-8")
    original = disconnected.read_bytes()
    changes = sync_file(
        params_path=params,
        disconnected_path=disconnected,
        map_path=_MAP,
        add_missing=True,
        dry_run=True,
    )
    assert changes == 1
    assert disconnected.read_bytes() == original
