"""Rollout writes tag@digest for RHOAI 3.6 and 3.7 params.env pins only."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from manifests.tools import rollout_tag_on_imagestreams as rollout

if TYPE_CHECKING:
    from pathlib import Path

_DIGEST_36 = "sha256:" + "11" * 32
_DIGEST_35 = "sha256:" + "22" * 32
_REPO = "rhoai/odh-workbench-jupyter-minimal-cpu-py312-rhel9"
_KEY_36 = "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6"
_KEY_35 = "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5"
_TAG = "v3.6.0-1793421266"
_SOURCE = "https://example.invalid/rhoai-build-config"


def _image(key: str, digest_ref: str) -> rollout.ReleasedImage:
    return rollout.ReleasedImage(
        base_key="odh-workbench-jupyter-minimal-cpu-py312-ubi9",
        released_suffix="-3-6" if key.endswith("-3-6") else "-3-5",
        released_param_key=key,
        released_commit_key=key.replace("-ubi9-", "-ubi9-commit-", 1),
        digest_ref=digest_ref,
        commit_sha="abcdef1",
        release_tag="3.6",
        source_url=_SOURCE,
    )


def _digest_ref(digest: str) -> str:
    return f"registry.redhat.io/{_REPO}@{digest}"


def test_sync_rhoai_params_env_pins_only_3_6_and_3_7(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    params = tmp_path / "params.env"
    params.write_text(
        f"{_KEY_36}={_digest_ref(_DIGEST_36)}\n{_KEY_35}={_digest_ref(_DIGEST_35)}\n",
        encoding="utf-8",
    )
    calls: list[tuple[str, str, str]] = []

    def resolve(repo_path: str, digest: str, stream_prefix: str) -> str:
        calls.append((repo_path, digest, stream_prefix))
        return _TAG

    monkeypatch.setattr(rollout, "resolve_pinned_tag", resolve)
    images = [_image(_KEY_36, _digest_ref(_DIGEST_36)), _image(_KEY_35, _digest_ref(_DIGEST_35))]

    assert rollout.sync_rhoai_params_env(tmp_path, images) is True

    text = params.read_text(encoding="utf-8")
    assert f"{_KEY_36}=registry.redhat.io/{_REPO}:{_TAG}@{_DIGEST_36}\n" in text
    assert f"{_KEY_35}={_digest_ref(_DIGEST_35)}\n" in text
    assert calls == [(_REPO, _DIGEST_36, "3.6")]

    assert rollout.sync_rhoai_params_env(tmp_path, images) is False
    assert params.read_text(encoding="utf-8") == text
    assert calls == [(_REPO, _DIGEST_36, "3.6")]


def test_sync_rhoai_params_env_raises_when_tag_lookup_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    params = tmp_path / "params.env"
    original = f"{_KEY_36}={_digest_ref(_DIGEST_36)}\n"
    params.write_text(original, encoding="utf-8")
    monkeypatch.setattr(rollout, "resolve_pinned_tag", lambda *_args: None)

    with pytest.raises(ValueError, match="no pinned tag"):
        rollout.sync_rhoai_params_env(tmp_path, [_image(_KEY_36, _digest_ref(_DIGEST_36))])

    assert params.read_text(encoding="utf-8") == original
