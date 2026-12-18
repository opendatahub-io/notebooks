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


_OTHER_DIGEST = "sha256:" + "b" * 64
_DIGEST_ONLY_36 = f"registry.redhat.io/{_REPO}@{_SAMPLE_DIGEST}"


def _fake_registry(monkeypatch: pytest.MonkeyPatch, images: dict[str, mod.skopeo_inspect.InspectedImage]) -> list[str]:
    """Patch skopeo so only ``images`` exist; return the list of inspected refs."""
    inspected: list[str] = []

    def inspect_image(image_ref: str) -> mod.skopeo_inspect.InspectedImage:
        inspected.append(image_ref)
        if image_ref not in images:
            msg = f"skopeo inspect failed for {image_ref}: manifest unknown"
            raise ValueError(msg)
        return images[image_ref]

    monkeypatch.setattr(mod.skopeo_inspect, "inspect_image", inspect_image)
    return inspected


def _labelled(version: str, release: str, digest: str = _SAMPLE_DIGEST) -> mod.skopeo_inspect.InspectedImage:
    return mod.skopeo_inspect.InspectedImage(
        digest=digest, payload={"Digest": digest, "Labels": {"version": version, "release": release}}
    )


def test_backfill_line_rejects_unpublished_v_prefix_of_unprefixed_catalog_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "lookup_tag_for_digest", lambda *_args: ["3.6.0-123", "123"])
    inspected = _fake_registry(monkeypatch, {})

    new_value, err = mod.backfill_line(_KEY_36, _DIGEST_ONLY_36)

    assert new_value == _DIGEST_ONLY_36
    assert err is not None
    assert f"registry.redhat.io/{_REPO}:v3.6.0-123 is not resolvable" in err
    assert f"registry.redhat.io/{_REPO}:v3.6.0-123" in inspected


def test_backfill_line_writes_unprefixed_catalog_tag_once_v_form_is_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "lookup_tag_for_digest", lambda *_args: ["3.6.0-123", "123"])
    _fake_registry(
        monkeypatch,
        {f"registry.redhat.io/{_REPO}:v3.6.0-123": mod.skopeo_inspect.InspectedImage(_SAMPLE_DIGEST, {})},
    )

    new_value, err = mod.backfill_line(_KEY_36, _DIGEST_ONLY_36)

    assert err is None
    assert new_value == f"registry.redhat.io/{_REPO}:v3.6.0-123@{_SAMPLE_DIGEST}"


def test_backfill_line_rejects_label_derived_tag_absent_from_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "lookup_tag_for_digest", lambda *_args: [])
    _fake_registry(monkeypatch, {f"quay.io/{_REPO}@{_SAMPLE_DIGEST}": _labelled("3.6.0", "1793421266")})

    new_value, err = mod.backfill_line(_KEY_36, _DIGEST_ONLY_36)

    assert new_value == _DIGEST_ONLY_36
    assert err is not None
    assert f"registry.redhat.io/{_REPO}:{_TAG_36} is not resolvable" in err


def test_backfill_line_rejects_label_derived_tag_with_different_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "lookup_tag_for_digest", lambda *_args: [])
    _fake_registry(
        monkeypatch,
        {
            f"quay.io/{_REPO}@{_SAMPLE_DIGEST}": _labelled("3.6.0", "1793421266"),
            f"registry.redhat.io/{_REPO}:{_TAG_36}": mod.skopeo_inspect.InspectedImage(_OTHER_DIGEST, {}),
        },
    )

    new_value, err = mod.backfill_line(_KEY_36, _DIGEST_ONLY_36)

    assert new_value == _DIGEST_ONLY_36
    assert err is not None
    assert f"resolves to {_OTHER_DIGEST}, not {_SAMPLE_DIGEST}" in err


def test_backfill_line_writes_verified_label_derived_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "lookup_tag_for_digest", lambda *_args: [])
    _fake_registry(
        monkeypatch,
        {
            f"quay.io/{_REPO}@{_SAMPLE_DIGEST}": _labelled("3.6.0", "1793421266"),
            f"registry.redhat.io/{_REPO}:{_TAG_36}": mod.skopeo_inspect.InspectedImage(_SAMPLE_DIGEST, {}),
        },
    )

    new_value, err = mod.backfill_line(_KEY_36, _DIGEST_ONLY_36)

    assert err is None
    assert new_value == f"registry.redhat.io/{_REPO}:{_TAG_36}@{_SAMPLE_DIGEST}"


def test_backfill_line_reports_missing_tag_when_no_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "lookup_tag_for_digest", lambda *_args: [])
    _fake_registry(monkeypatch, {})

    new_value, err = mod.backfill_line(_KEY_36, _DIGEST_ONLY_36)

    assert new_value == _DIGEST_ONLY_36
    assert err == f"{_KEY_36}: no pinned tag for digest {_SAMPLE_DIGEST}"
