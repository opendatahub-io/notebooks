"""Unit tests for ci/check-rhoai-dih-digests.py."""

from __future__ import annotations

import importlib
import textwrap
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

mod = importlib.import_module("ci.check-rhoai-dih-digests")

_REPO = "registry.redhat.io/rhoai"
_UNIVERSAL = f"{_REPO}/odh-workbench-jupyter-universal-cpu-py312-rhel9"
_CODESERVER_MINIMAL = f"{_REPO}/odh-workbench-codeserver-minimal-cpu-py312-rhel9"
_MINIMAL = f"{_REPO}/odh-workbench-jupyter-minimal-cpu-py312-rhel9"
_MINIMAL_PY311 = f"{_REPO}/odh-workbench-jupyter-minimal-cpu-py311-rhel9"


def _digest(char: str) -> str:
    return "sha256:" + char * 64


def _write_fixture(tmp_path: Path, params: str, dih_files: dict[str, str]) -> tuple[Path, Path]:
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    params_path = manifests / "params.env"
    params_path.write_text(textwrap.dedent(params))
    (manifests / "jupyter-minimal-notebook-imagestream.yaml").write_text(
        textwrap.dedent(
            """\
            ---
            kind: ImageStream
            metadata:
              annotations:
                opendatahub.io/deprecated: "true"
            spec:
              tags:
                - from:
                    name: odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5_PLACEHOLDER
                - from:
                    name: odh-workbench-jupyter-minimal-cpu-py311-ubi9-2025-1_PLACEHOLDER
            """
        )
    )
    (manifests / "jupyter-datascience-notebook-imagestream.yaml").write_text(
        textwrap.dedent(
            """\
            ---
            kind: ImageStream
            spec:
              tags:
                - from:
                    name: odh-workbench-jupyter-datascience-cpu-py312-ubi9-3-5_PLACEHOLDER
            """
        )
    )
    dih = tmp_path / "dih"
    dih.mkdir()
    for name, content in dih_files.items():
        (dih / name).write_text(textwrap.dedent(content))
    return params_path, dih


_PARAMS = f"""\
    # comment
    odh-workbench-jupyter-universal-cpu-py312-ubi9-3-6={_UNIVERSAL}@{_digest("a")}
    odh-workbench-codeserver-minimal-cpu-py312-ubi9-3-5={_CODESERVER_MINIMAL}@{_digest("b")}
    odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5={_MINIMAL}@{_digest("c")}
    odh-workbench-jupyter-minimal-cpu-py311-ubi9-2025-1={_MINIMAL_PY311}@{_digest("d")}
    odh-workbench-jupyter-datascience-cpu-py312-ubi9-3-5={_REPO}/not-gated@{_digest("e")}
    odh-workbench-jupyter-baseline-cpu-py312-c9s-3-5=quay.io/opendatahub/baseline@{_digest("f")}
    """

_DIH_36 = f"""\
    # Additional images:
        - {_CODESERVER_MINIMAL}@{_digest("b")}
        - {_MINIMAL}@{_digest("c")}
    # Unsupported Images:
        - {_MINIMAL_PY311}@{_digest("d")}
    """


def _run(params_path: Path, dih: Path, *extra: str) -> int:
    return mod.main(["--params", str(params_path), "--dih-dir", str(dih), "--branch", "main", *extra])


def _inspect_ok(_image_ref: str) -> tuple[bool, str]:
    return True, ""


class TestSelection:
    def test_keepers_and_deprecated_stubs_are_gated(self, tmp_path: Path) -> None:
        params_path, _ = _write_fixture(tmp_path, _PARAMS, {})
        entries = mod.select_entries(mod.parse_env_file(params_path), mod.deprecated_variables(params_path.parent))
        assert {(e.variable, e.reason) for e in entries} == {
            ("odh-workbench-jupyter-universal-cpu-py312-ubi9-3-6", "keeper"),
            ("odh-workbench-codeserver-minimal-cpu-py312-ubi9-3-5", "keeper"),
            ("odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-5", "retiring stub"),
            ("odh-workbench-jupyter-minimal-cpu-py311-ubi9-2025-1", "retiring stub"),
        }

    def test_universal_cuda_is_a_keeper(self) -> None:
        params = {"odh-workbench-jupyter-universal-cuda-py312-ubi9-3-7": f"{_REPO}/x@{_digest('a')}"}
        assert [e.reason for e in mod.select_entries(params, set())] == ["keeper"]

    def test_tag_release(self) -> None:
        assert mod.tag_release("odh-workbench-jupyter-minimal-cpu-py312-ubi9-3-6") == (3, 6)
        assert mod.tag_release("odh-workbench-jupyter-minimal-cpu-py311-ubi9-2025-1") < (3, 0)
        assert mod.tag_release("odh-workbench-jupyter-minimal-cpu-py312-ubi9-n") is None


class TestDihLoading:
    def test_ea_files_are_ignored(self, tmp_path: Path) -> None:
        _, dih = _write_fixture(
            tmp_path,
            _PARAMS,
            {
                "rhoai-3.6.md": _DIH_36,
                "rhoai-3.6.1-imagesetconfig.yaml": f"    - name: {_UNIVERSAL}@{_digest('9')}\n",
                "rhoai-3.7-ea.1.md": f"    - {_UNIVERSAL}@{_digest('a')}\n",
                "README.md": f"    - {_UNIVERSAL}@{_digest('a')}\n",
            },
        )
        releases = mod.load_dih_releases(dih)
        assert [r.name for r in releases] == ["rhoai-3.6"]
        assert f"{_UNIVERSAL}@{_digest('9')}" in releases[0].refs
        assert f"{_UNIVERSAL}@{_digest('a')}" not in releases[0].refs


class TestGate:
    def test_passes_when_older_tags_are_in_dih(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        params_path, dih = _write_fixture(tmp_path, _PARAMS, {"rhoai-3.6.md": _DIH_36})
        monkeypatch.setattr(mod, "skopeo_inspect", _inspect_ok)
        assert _run(params_path, dih) == 0
        out = capsys.readouterr().out
        assert "odh-workbench-jupyter-universal-cpu-py312-ubi9-3-6 (keeper): pending" in out

    def test_fails_when_keeper_digest_missing_from_dih(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        params = _PARAMS.replace(f"{_CODESERVER_MINIMAL}@{_digest('b')}", f"{_CODESERVER_MINIMAL}@{_digest('7')}")
        params_path, dih = _write_fixture(tmp_path, params, {"rhoai-3.6.md": _DIH_36})
        assert _run(params_path, dih, "--skip-registry-check") == 1
        assert "odh-workbench-codeserver-minimal-cpu-py312-ubi9-3-5 (keeper)" in capsys.readouterr().out

    def test_digest_only_in_ea_dih_counts_as_missing(self, tmp_path: Path) -> None:
        params = _PARAMS.replace(f"{_MINIMAL}@{_digest('c')}", f"{_MINIMAL}@{_digest('8')}")
        params_path, dih = _write_fixture(
            tmp_path,
            params,
            {"rhoai-3.6.md": _DIH_36, "rhoai-3.6-ea.2.md": f"    - {_MINIMAL}@{_digest('8')}\n"},
        )
        assert _run(params_path, dih, "--skip-registry-check") == 1

    def test_fails_when_digest_not_on_registry_redhat_io(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        params_path, dih = _write_fixture(tmp_path, _PARAMS, {"rhoai-3.6.md": _DIH_36})
        monkeypatch.setattr(mod, "skopeo_inspect", lambda ref: (_UNIVERSAL not in ref, "manifest unknown"))
        assert _run(params_path, dih) == 1
        assert "does not resolve on registry.redhat.io (pre-GA" in capsys.readouterr().out

    def test_fails_when_not_digest_pinned_to_registry_redhat_io(self, tmp_path: Path) -> None:
        params = _PARAMS.replace(f"{_UNIVERSAL}@{_digest('a')}", f"quay.io/rhoai/universal@{_digest('a')}")
        params_path, dih = _write_fixture(tmp_path, params, {"rhoai-3.6.md": _DIH_36})
        assert _run(params_path, dih, "--skip-registry-check") == 1

    def test_ea_branch_is_skipped(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        params = _PARAMS.replace(f"{_MINIMAL}@{_digest('c')}", f"{_MINIMAL}@{_digest('8')}")
        params_path, dih = _write_fixture(tmp_path, params, {"rhoai-3.6.md": _DIH_36})
        monkeypatch.setenv("GITHUB_BASE_REF", "rhoai-3.7-ea.2")
        assert mod.main(["--params", str(params_path), "--dih-dir", str(dih), "--skip-registry-check"]) == 0

    def test_ga_branch_is_not_skipped(self, tmp_path: Path) -> None:
        params = _PARAMS.replace(f"{_MINIMAL}@{_digest('c')}", f"{_MINIMAL}@{_digest('8')}")
        params_path, dih = _write_fixture(tmp_path, params, {"rhoai-3.6.md": _DIH_36})
        args = ["--params", str(params_path), "--dih-dir", str(dih), "--skip-registry-check"]
        assert mod.main([*args, "--branch", "rhoai-3.6"]) == 1

    def test_no_ga_dih_files_fails(self, tmp_path: Path) -> None:
        params_path, dih = _write_fixture(tmp_path, _PARAMS, {"rhoai-3.7-ea.1.md": _DIH_36})
        assert _run(params_path, dih, "--skip-registry-check") == 1
