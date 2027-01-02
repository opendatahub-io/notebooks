"""Rollout writes tag@digest for RHOAI 3.6 and 3.7 params.env pins only."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest
import yaml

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


def _released_37_image(digest: str) -> rollout.ReleasedImage:
    return rollout.ReleasedImage(
        base_key="odh-workbench-jupyter-minimal-cpu-py312-ubi9",
        released_suffix="-3-7",
        released_param_key="odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-7",
        released_commit_key="odh-workbench-jupyter-minimal-cpu-py312-ubi9-commit-3-7",
        digest_ref=_digest_ref(digest),
        commit_sha="1234567",
        release_tag="3.7",
        source_url=_SOURCE,
    )


def test_main_rhoai_tag_lookup_failure_leaves_tree_untouched_and_retry_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base_dir = tmp_path / "manifests" / "rhoai" / "base"
    shutil.copytree(rollout.ROOT_DIR / "manifests" / "rhoai" / "base", base_dir)
    config = tmp_path / "versions_config.yml"
    config.write_text('release:\n  full_version: "3.8.0"\n', encoding="utf-8")
    original = {path: path.read_bytes() for path in base_dir.iterdir()}

    key_37 = "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-7"
    digest_37 = "sha256:" + "33" * 32
    image = _released_37_image(digest_37)
    monkeypatch.setattr(rollout, "resolve_rhoai_released_images", lambda *_args, **_kwargs: [image])
    calls: list[tuple[str, str, str]] = []
    pinned_tag: str | None = None

    def resolve(repo_path: str, digest: str, stream_prefix: str) -> str | None:
        calls.append((repo_path, digest, stream_prefix))
        return pinned_tag

    monkeypatch.setattr(rollout, "resolve_pinned_tag", resolve)
    argv = ["--root", str(tmp_path), "--config", str(config), "--target", "rhoai"]

    with pytest.raises(ValueError, match="no pinned tag"):
        rollout.main(argv)
    assert calls == [(_REPO, digest_37, "3.7")]
    assert {path: path.read_bytes() for path in base_dir.iterdir()} == original

    pinned_tag = "v3.7.0-123"
    capsys.readouterr()
    assert rollout.main(argv) == 0
    assert "already match" not in capsys.readouterr().out
    assert len(calls) == 2
    params = (base_dir / "params.env").read_text(encoding="utf-8")
    assert f"{key_37}=registry.redhat.io/{_REPO}:{pinned_tag}@{digest_37}\n" in params
    commit = (base_dir / "commit.env").read_text(encoding="utf-8")
    assert "odh-workbench-jupyter-minimal-cpu-py312-ubi9-commit-3-7=1234567\n" in commit
    imagestream = base_dir / "jupyter-minimal-notebook-imagestream.yaml"
    assert yaml.safe_load(imagestream.read_text(encoding="utf-8"))["spec"]["tags"][0]["name"] == "3.8"
    assert (base_dir / "kustomization.yaml").read_bytes() != original[base_dir / "kustomization.yaml"]

    rolled_out = {path: path.read_bytes() for path in base_dir.iterdir()}
    assert rollout.main(argv) == 0
    assert "already match" in capsys.readouterr().out
    assert len(calls) == 2
    assert {path: path.read_bytes() for path in base_dir.iterdir()} == rolled_out


def test_main_rhoai_dry_run_failure_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base_dir = tmp_path / "manifests" / "rhoai" / "base"
    shutil.copytree(rollout.ROOT_DIR / "manifests" / "rhoai" / "base", base_dir)
    config = tmp_path / "versions_config.yml"
    config.write_text('release:\n  full_version: "3.8.0"\n', encoding="utf-8")
    original = {path: path.read_bytes() for path in base_dir.iterdir()}

    image = _released_37_image("sha256:" + "33" * 32)
    monkeypatch.setattr(rollout, "resolve_rhoai_released_images", lambda *_args, **_kwargs: [image])
    monkeypatch.setattr(rollout, "resolve_pinned_tag", lambda *_args: None)
    writes: list[Path] = []

    def record_write(self: Path, *_args: object, **_kwargs: object) -> int:
        writes.append(self)
        return 0

    monkeypatch.setattr(type(base_dir), "write_bytes", record_write)
    monkeypatch.setattr(type(base_dir), "write_text", record_write)
    argv = ["--root", str(tmp_path), "--config", str(config), "--target", "rhoai", "--dry-run"]

    with pytest.raises(ValueError, match="no pinned tag"):
        rollout.main(argv)
    assert writes == []
    assert {path: path.read_bytes() for path in base_dir.iterdir()} == original
