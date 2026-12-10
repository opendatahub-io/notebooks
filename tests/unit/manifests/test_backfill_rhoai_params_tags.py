"""Unit tests for manifests.tools.backfill_rhoai_params_tags (no network)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from manifests.tools import backfill_rhoai_params_tags as mod

_SAMPLE_DIGEST = "sha256:11007a43ea33ab646e5a0be9bd63dafb2f0ac81d464b808d021305dc8acd38d9"
_REPO = "rhoai/odh-workbench-jupyter-minimal-cpu-py312-rhel9"
_KEY_36 = "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6"
_KEY_37 = "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-7"
_TAG_36 = "v3.6.0-1793421266"


def test_is_managed_param_key_is_limited_to_3_6_and_3_7() -> None:
    assert mod.is_managed_param_key(_KEY_36)
    assert mod.is_managed_param_key(_KEY_37)
    assert not mod.is_managed_param_key("odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5")
    assert not mod.is_managed_param_key("odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-4")
    assert not mod.is_managed_param_key("odh-workbench-jupyter-minimal-cpu-py312-ubi9-2025-2")


def test_stream_prefix_from_param_key() -> None:
    assert mod.stream_prefix_from_param_key(_KEY_36) == "3.6"
    assert mod.stream_prefix_from_param_key(_KEY_37) == "3.7"


def test_parse_and_format_rhoai_params_value() -> None:
    digest_only = f"registry.redhat.io/{_REPO}@{_SAMPLE_DIGEST}"
    repo, tag, digest = mod.parse_rhoai_params_value(digest_only)
    assert repo == _REPO
    assert tag is None
    assert digest == _SAMPLE_DIGEST

    tagged = f"registry.redhat.io/{_REPO}:{_TAG_36}@{_SAMPLE_DIGEST}"
    repo2, tag2, digest2 = mod.parse_rhoai_params_value(tagged)
    assert repo2 == _REPO
    assert tag2 == _TAG_36
    assert digest2 == _SAMPLE_DIGEST
    assert mod.format_rhoai_params_value(_REPO, _TAG_36, _SAMPLE_DIGEST) == tagged


def test_choose_pinned_tag_stays_on_requested_stream() -> None:
    tags = ["1793421266", "v3.6.0", "v3.6.0-1793421266", "v3.5.0-1786514915", "v3.7.0-1800000000"]
    assert mod.choose_pinned_tag(tags, "3.6") == "v3.6.0-1793421266"
    assert mod.choose_pinned_tag(tags, "3.7") == "v3.7.0-1800000000"


def test_backfill_line_keeps_existing_in_stream_tag() -> None:
    value = f"registry.redhat.io/{_REPO}:{_TAG_36}@{_SAMPLE_DIGEST}"
    new_value, err = mod.backfill_line(_KEY_36, value)
    assert err is None
    assert new_value == value


def test_backfill_line_leaves_older_streams_unchanged() -> None:
    value = f"registry.redhat.io/{_REPO}@{_SAMPLE_DIGEST}"
    for key in (
        "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5",
        "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-4",
        "odh-workbench-jupyter-minimal-cpu-py312-ubi9-2025-2",
    ):
        new_value, err = mod.backfill_line(key, value)
        assert err is None
        assert new_value == value


def test_backfill_line_rejects_unsupported_ref() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        mod.parse_rhoai_params_value("quay.io/foo/bar@sha256:" + "a" * 64)


def test_backfill_params_env_does_not_rewrite_older_streams(tmp_path: Path) -> None:
    body = "\n".join(
        [
            f"{_KEY_36}=registry.redhat.io/{_REPO}:{_TAG_36}@{_SAMPLE_DIGEST}",
            f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5=registry.redhat.io/{_REPO}@{_SAMPLE_DIGEST}",
            f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-4=registry.redhat.io/{_REPO}@{_SAMPLE_DIGEST}",
            f"odh-workbench-jupyter-minimal-cpu-py312-ubi9-2025-2=registry.redhat.io/{_REPO}@{_SAMPLE_DIGEST}",
            "",
        ]
    )
    params = tmp_path / "params.env"
    params.write_text(body, encoding="utf-8")

    changed, errors = mod.backfill_params_env(params, dry_run=False)

    assert errors == []
    assert changed == 0
    assert params.read_text(encoding="utf-8") == body
