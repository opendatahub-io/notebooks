from __future__ import annotations

import asyncio
import importlib.util
import json
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock, call

import pytest

if TYPE_CHECKING:
    from pytest import MonkeyPatch

_REPO_ROOT = Path(__file__).resolve().parents[3]
_MODULE_PATH = _REPO_ROOT / "scripts" / "update-commit-latest-env.py"
_SPEC = importlib.util.spec_from_file_location("update_commit_latest_env", _MODULE_PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
update_env = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(update_env)


def test_find_latest_tag_selects_newest_matching_tag_and_forwards_logging(monkeypatch: MonkeyPatch) -> None:
    tags = ["not-a-main-tag", f"main-{'a' * 40}", f"main-{'b' * 40}"]
    inspected: list[tuple[str, bool]] = []

    def inspect_config(
        image_url: str,
        semaphore: asyncio.Semaphore,
        *,
        log_failure: bool,
    ) -> tuple[str, dict[str, str]]:
        inspected.append((image_url, log_failure))
        created = "2026-01-02T00:00:00Z" if image_url.endswith("a" * 40) else "2026-01-03T00:00:00Z"
        return image_url, {"created": created}

    monkeypatch.setattr(update_env, "skopeo_list_tags", AsyncMock(return_value=tags))
    monkeypatch.setattr(update_env, "skopeo_inspect_config", AsyncMock(side_effect=inspect_config))

    result = asyncio.run(
        update_env.find_latest_tag_by_skopeo_created(
            "quay.io/example/image", update_env.ODH_TAG_PATTERN, asyncio.Semaphore(1), log_failure=False
        )
    )

    assert result == f"main-{'b' * 40}"
    assert inspected == [
        (f"quay.io/example/image:main-{'a' * 40}", False),
        (f"quay.io/example/image:main-{'b' * 40}", False),
    ]


def test_find_latest_tag_returns_none_without_matching_tags(monkeypatch: MonkeyPatch) -> None:
    inspect_config = AsyncMock()

    monkeypatch.setattr(update_env, "skopeo_list_tags", AsyncMock(return_value=["rhoai-3.6", "latest"]))
    monkeypatch.setattr(update_env, "skopeo_inspect_config", inspect_config)

    result = asyncio.run(
        update_env.find_latest_tag_by_skopeo_created(
            "quay.io/example/image", update_env.ODH_TAG_PATTERN, asyncio.Semaphore(1)
        )
    )

    assert result is None
    inspect_config.assert_not_awaited()


def test_find_latest_tag_returns_none_when_all_inspects_fail(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(
        update_env,
        "skopeo_list_tags",
        AsyncMock(return_value=[f"main-{'a' * 40}", f"main-{'b' * 40}"]),
    )
    monkeypatch.setattr(update_env, "skopeo_inspect_config", AsyncMock(return_value=("unused", None)))

    result = asyncio.run(
        update_env.find_latest_tag_by_skopeo_created(
            "quay.io/example/image", update_env.ODH_TAG_PATTERN, asyncio.Semaphore(1)
        )
    )

    assert result is None


def test_find_latest_rhoai_tag_enables_failure_logging_explicitly(monkeypatch: MonkeyPatch) -> None:
    semaphore = asyncio.Semaphore(1)
    helper = AsyncMock(return_value="rhoai-3.6")

    monkeypatch.setattr(update_env, "find_latest_tag_by_skopeo_created", helper)

    result = asyncio.run(update_env.find_latest_rhoai_tag_by_created("quay.io/example/image", semaphore))

    assert result == "rhoai-3.6"
    helper.assert_awaited_once_with("quay.io/example/image", update_env.RHOAI_TAG_PATTERN, semaphore, log_failure=True)


def test_find_latest_odh_main_tag_disables_failure_logging_on_fallback(monkeypatch: MonkeyPatch) -> None:
    semaphore = asyncio.Semaphore(1)
    helper = AsyncMock(return_value=f"main-{'a' * 40}")

    monkeypatch.setattr(update_env, "quay_list_matching_tags", AsyncMock(return_value=[]))
    monkeypatch.setattr(update_env, "find_latest_tag_by_skopeo_created", helper)

    result = asyncio.run(update_env.find_latest_odh_main_tag("quay.io/example/image", semaphore))

    assert result == f"main-{'a' * 40}"
    helper.assert_awaited_once_with("quay.io/example/image", update_env.ODH_TAG_PATTERN, semaphore, log_failure=False)


def test_load_workbench_images_filters_comments_and_non_workbench_entries(tmp_path: Path) -> None:
    params = tmp_path / "params.env"
    params.write_text(
        "# comment\n"
        "odh-workbench-jupyter-minimal-cpu-py312-ubi9-n=quay.io/opendatahub/image:tag\n"
        "pipeline-runtime-n=dummy\n"
        "odh-workbench-rstudio-n=quay.io/opendatahub/rstudio:tag\n",
        encoding="utf-8",
    )

    assert update_env.load_workbench_images(params) == [
        ("odh-workbench-jupyter-minimal-cpu-py312-ubi9-n", "quay.io/opendatahub/image:tag"),
        ("odh-workbench-rstudio-n", "quay.io/opendatahub/rstudio:tag"),
    ]


@pytest.mark.parametrize(
    ("image", "expected"),
    [
        ("quay.io/opendatahub/image:tag", ("quay.io/opendatahub/image", "tag")),
        ("quay.io/opendatahub/image", ("quay.io/opendatahub/image", "")),
    ],
)
def test_parse_image_ref(image: str, expected: tuple[str, str]) -> None:
    assert update_env.parse_image_ref(image) == expected


def test_parse_quay_repository_rejects_other_hosts() -> None:
    with pytest.raises(ValueError, match=r"not a quay\.io repository"):
        update_env.parse_quay_repository("registry.example/image")


def test_skopeo_list_tags_handles_invalid_payload(monkeypatch: MonkeyPatch) -> None:
    process = AsyncMock(returncode=0)
    process.communicate.return_value = (b'{"Tags": "not-a-list"}', b"")
    monkeypatch.setattr(update_env.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))

    result = asyncio.run(update_env.skopeo_list_tags("quay.io/example/image", asyncio.Semaphore(1)))

    assert result == []


def test_skopeo_inspect_config_uses_argument_list_and_extracts_config(monkeypatch: MonkeyPatch) -> None:
    process = AsyncMock(returncode=0)
    config = {"config": {"Labels": {"vcs-ref": "abcdef1234567"}}}
    process.communicate.return_value = (json.dumps(config).encode(), b"")
    create_process = AsyncMock(return_value=process)
    monkeypatch.setattr(update_env.asyncio, "create_subprocess_exec", create_process)

    result = asyncio.run(update_env.skopeo_inspect_config("quay.io/example/image:tag", asyncio.Semaphore(1)))

    assert result == ("quay.io/example/image:tag", config)
    assert create_process.await_args == call(
        "skopeo",
        "inspect",
        "--override-os=linux",
        "--override-arch=amd64",
        "--retry-times=3",
        "--config",
        "docker://quay.io/example/image:tag",
        stdout=update_env.asyncio.subprocess.PIPE,
        stderr=update_env.asyncio.subprocess.PIPE,
    )


def test_skopeo_inspect_config_handles_missing_skopeo(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(update_env.asyncio, "create_subprocess_exec", AsyncMock(side_effect=FileNotFoundError))

    result = asyncio.run(update_env.skopeo_inspect_config("quay.io/example/image:tag", asyncio.Semaphore(1)))

    assert result == ("quay.io/example/image:tag", None)


def test_communicate_kills_process_after_timeout(monkeypatch: MonkeyPatch) -> None:
    process = AsyncMock()
    process.kill = Mock()

    async def communicate_forever() -> tuple[bytes, bytes]:
        await asyncio.sleep(1)
        return b"", b""

    process.communicate.side_effect = communicate_forever
    monkeypatch.setattr(update_env, "SKOPEO_TIMEOUT_SEC", 0.001)

    with pytest.raises(TimeoutError):
        asyncio.run(update_env._communicate(process))

    process.kill.assert_called_once_with()
    process.wait.assert_awaited_once_with()


def test_write_commit_env_sorts_and_uses_utf8(tmp_path: Path) -> None:
    destination = tmp_path / "commit-latest.env"

    update_env.write_commit_env([("z-key", "last"), ("a-key", "first")], destination)

    assert destination.read_text(encoding="utf-8") == "a-key=first\nz-key=last\n"


@pytest.mark.parametrize("failure", ["missing", "timeout", "json", "unexpected", "nonzero"])
@pytest.mark.parametrize("log_failure, should_log", [(False, False), (True, True)])
def test_skopeo_inspect_config_honors_failure_logging(
    monkeypatch: MonkeyPatch,
    failure: str,
    log_failure: bool,
    should_log: bool,
) -> None:
    log = Mock()
    monkeypatch.setattr(update_env, "log", log)

    class Process:
        returncode = 1 if failure == "nonzero" else 0

    create_process = (
        AsyncMock(side_effect=FileNotFoundError) if failure == "missing" else AsyncMock(return_value=Process())
    )
    communicate_side_effect = {
        "timeout": TimeoutError,
        "unexpected": RuntimeError("boom"),
    }.get(failure)
    if communicate_side_effect is not None:
        communicate = AsyncMock(side_effect=communicate_side_effect)
    elif failure == "json":
        communicate = AsyncMock(return_value=(b"not-json", b""))
    elif failure == "nonzero":
        communicate = AsyncMock(return_value=(b"", b"inspect failed"))
    else:
        communicate = AsyncMock(return_value=(b"", b""))

    monkeypatch.setattr(update_env.asyncio, "create_subprocess_exec", create_process)
    monkeypatch.setattr(update_env, "_communicate", communicate)

    result = asyncio.run(
        update_env.skopeo_inspect_config("quay.io/example/image:tag", asyncio.Semaphore(1), log_failure=log_failure)
    )

    assert result == ("quay.io/example/image:tag", None)
    assert (log.error.called or log.exception.called) is should_log


_DIGEST = "sha256:" + "ab" * 32
_REPO = "odh-workbench-jupyter-minimal-cpu-py312-rhel9"
_KEY_36 = "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6"
_KEY_35 = "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5"
_COMMIT_36 = "odh-workbench-jupyter-minimal-cpu-py312-ubi9-commit-3-6"


@pytest.mark.parametrize(
    ("variable", "expected"),
    [
        (_KEY_36, _COMMIT_36),
        (
            "odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-7",
            "odh-workbench-jupyter-minimal-cpu-py312-ubi9-commit-3-7",
        ),
        (_KEY_35, None),
        ("odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-4", None),
        ("odh-workbench-jupyter-minimal-cpu-py312-ubi9-2025-2", None),
    ],
)
def test_released_commit_key_maps_only_3_6_and_3_7(variable: str, expected: str | None) -> None:
    assert update_env.released_commit_key(variable) == expected


def test_rhoai_image_base_rewrites_ubi9_suffix_from_url() -> None:
    base = update_env.rhoai_image_base(
        "odh-workbench-jupyter-minimal-cpu-py312-ubi9-n",
        "quay.io/opendatahub/odh-workbench-jupyter-minimal-cpu-py312-ubi9:odh-stable",
    )

    assert base == "quay.io/rhoai/odh-workbench-jupyter-minimal-cpu-py312-rhel9"


def test_rhoai_image_base_maps_universal_cuda_entry_to_rhel9_repo() -> None:
    base = update_env.rhoai_image_base(
        "odh-workbench-jupyter-universal-cuda-py312-n",
        "quay.io/opendatahub/odh-workbench-jupyter-universal-cuda-py312:odh-stable",
    )

    assert base == "quay.io/rhoai/odh-workbench-jupyter-universal-cuda-py312-rhel9"


def test_collect_rhoai_entries_uses_rhoai_commit_key_for_universal_cuda(monkeypatch: MonkeyPatch) -> None:
    inspected: list[str] = []

    async def inspect(
        image_url: str, semaphore: asyncio.Semaphore, *, log_failure: bool = True
    ) -> tuple[str, dict | None]:
        del semaphore, log_failure
        await asyncio.sleep(0)
        inspected.append(image_url)
        return image_url, {"config": {"Labels": {"vcs-ref": "abcdef1234567890"}}}

    monkeypatch.setattr(update_env, "skopeo_inspect_config", inspect)

    entries = asyncio.run(
        update_env.collect_rhoai_entries(
            [
                (
                    "odh-workbench-jupyter-universal-cuda-py312-n",
                    "quay.io/opendatahub/odh-workbench-jupyter-universal-cuda-py312:odh-stable",
                )
            ],
            "rhoai-3.7",
            asyncio.Semaphore(1),
        )
    )

    assert entries == [("odh-workbench-jupyter-universal-cuda-py312-ubi9-commit-n", "abcdef1")]
    assert inspected == ["quay.io/rhoai/odh-workbench-jupyter-universal-cuda-py312-rhel9:rhoai-3.7"]


def test_digest_inspect_refs_accepts_tag_and_digest_only() -> None:
    tagged = f"registry.redhat.io/rhoai/{_REPO}:v3.6.0-1@{_DIGEST}"
    digest_only = f"registry.redhat.io/rhoai/{_REPO}@{_DIGEST}"
    expected = (
        f"registry.redhat.io/rhoai/{_REPO}@{_DIGEST}",
        f"quay.io/rhoai/{_REPO}@{_DIGEST}",
    )

    assert update_env.digest_inspect_refs(tagged) == expected
    assert update_env.digest_inspect_refs(digest_only) == expected
    assert update_env.digest_inspect_refs(f"quay.io/rhoai/{_REPO}@{_DIGEST}") is None


def test_merge_released_commit_env_updates_managed_keys_in_place(tmp_path: Path) -> None:
    commit = tmp_path / "commit.env"
    original = (
        "# header\n"
        f"{_COMMIT_36}=aaaaaaa\n"
        "odh-workbench-jupyter-minimal-cpu-py312-ubi9-commit-3-5=bbbbbbb\n"
        "odh-workbench-jupyter-minimal-cpu-py312-ubi9-commit-3-4=ccccccc\n"
    )
    commit.write_text(original, encoding="utf-8")

    update_env.merge_released_commit_env(
        commit,
        {
            _COMMIT_36: "1111111",
            "odh-workbench-jupyter-minimal-cpu-py312-ubi9-commit-3-7": "2222222",
        },
    )

    text = commit.read_text(encoding="utf-8")
    assert text.startswith("# header\n")
    assert f"{_COMMIT_36}=1111111\n" in text
    assert "ubi9-commit-3-5=bbbbbbb\n" in text
    assert "ubi9-commit-3-4=ccccccc\n" in text
    assert text.endswith("ubi9-commit-3-7=2222222\n")


def test_collect_released_entries_inspects_only_3_6_and_3_7(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    params = tmp_path / "params.env"
    params.write_text(
        f"{_KEY_36}=registry.redhat.io/rhoai/{_REPO}:v3.6.0-1@{_DIGEST}\n"
        f"{_KEY_35}=registry.redhat.io/rhoai/{_REPO}@{_DIGEST}\n",
        encoding="utf-8",
    )
    inspected: list[str] = []

    async def inspect(
        image_url: str, semaphore: asyncio.Semaphore, *, log_failure: bool = True
    ) -> tuple[str, dict | None]:
        del semaphore, log_failure
        await asyncio.sleep(0)
        inspected.append(image_url)
        host = urllib.parse.urlparse(f"//{image_url}").hostname
        if host == "registry.redhat.io":
            return image_url, None
        return image_url, {"config": {"Labels": {"vcs-ref": "abcdef1234567890"}}}

    monkeypatch.setattr(update_env, "RHOAI_PARAMS", params)
    monkeypatch.setattr(update_env, "skopeo_inspect_config", inspect)

    entries = asyncio.run(update_env.collect_released_entries(asyncio.Semaphore(1)))

    assert entries == [(_COMMIT_36, "abcdef1")]
    assert inspected == [
        f"registry.redhat.io/rhoai/{_REPO}@{_DIGEST}",
        f"quay.io/rhoai/{_REPO}@{_DIGEST}",
    ]
