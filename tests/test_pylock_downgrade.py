"""Fail when tracked user-facing pins in image pylocks regress vs a git baseline (typically main).

Compares each ``pylock*.toml`` to the same path at ``NOTEBOOKS_DOWNGRADE_BASE_REF`` (default:
``origin/main`` if present) so accidental downgrades (e.g. pandas 2.3 → 2.1) are caught in
``make test`` once the baseline ref is available locally or in CI.
"""

from __future__ import annotations

import os
import subprocess
import tomllib
from typing import TYPE_CHECKING

import packaging.markers
import packaging.utils
import packaging.version
import pytest

from tests import PROJECT_ROOT
from tests.test_main import _iter_image_pyproject_pylock_files

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

# PyPI names for packages we advertise in ImageStream ``notebook-python-dependencies``
# (same intent as ``tests.test_main`` / ``manifests/tools/update_imagestream_annotations_from_pylock``).
# kubernetes, pydantic, and pydantic-core are not advertised. RHAI-150499 tracks them
# because kubeflow==0.5.0+rhaiv.1 forces the universal image onto older pins.
_TRACKED_PYPI_RAW: tuple[str, ...] = (
    "accelerate",
    "boto3",
    "codeflare-sdk",
    "datasets",
    "feast",
    "jupyterlab",
    "kafka-python-ng",
    "kfp",
    "kubeflow",
    "kubernetes",
    "matplotlib",
    "mlflow",
    "numpy",
    "odh-elyra",
    "pandas",
    "psycopg",
    "pydantic",
    "pydantic-core",
    "pymongo",
    "pyodbc",
    "scikit-learn",
    "scipy",
    "tensorboard",
    "tensorflow",
    "tensorflow-rocm",
    "torch",
    "torchvision",
    "transformers",
    "trustyai",
    "llmcompressor",
    "skl2onnx",
    "nvidia-cuda-runtime-cu12",
    "mysql-connector-python",
)

TRACKED_PACKAGES_CANONICAL: frozenset[str] = frozenset(packaging.utils.canonicalize_name(n) for n in _TRACKED_PYPI_RAW)

# Locked versions that are an intentional step down from the PR base.
# RHAIENG-7790: pandas 2.3.x cannot unpickle its own data (RHOAIENG-99347).
# 3.0.6 is fixed, but feast and mlflow cap pandas<3, so every image stays on 2.2.3.
_INTENTIONAL_DOWNGRADES: dict[str, str] = {
    "pandas": "2.2.3",
}

# RHAI-150499: kubeflow==0.5.0+rhaiv.1 requires kubernetes<36 and pydantic==2.13.4,
# which pulls pydantic-core 2.46.4. Only the universal Jupyter locks move backward.
# codeserver-minimal gains these packages and has no baseline pin to compare.
_UNIVERSAL_KUBEFLOW_DOWNGRADES: dict[str, str] = {
    "kubernetes": "35.0.0",
    "pydantic": "2.13.4",
    "pydantic-core": "2.46.4",
}
_UNIVERSAL_KUBEFLOW_LOCKS = (
    "jupyter/universal/ubi9-python-3.12/uv.lock.d/pylock.cpu.toml",
    "jupyter/universal/ubi9-python-3.12/uv.lock.d/pylock.cuda.toml",
)
_INTENTIONAL_DOWNGRADES_BY_LOCK: dict[str, dict[str, str]] = dict.fromkeys(
    _UNIVERSAL_KUBEFLOW_LOCKS,
    _UNIVERSAL_KUBEFLOW_DOWNGRADES,
)


def _resolve_base_ref() -> str | None:
    env = (os.environ.get("NOTEBOOKS_DOWNGRADE_BASE_REF") or "").strip()
    candidates: list[str | None] = [
        env or None,
        "origin/main",
        "main",
    ]
    for ref in candidates:
        if not ref:
            continue
        if _git_commit_exists(ref):
            return ref
    return None


def _git_commit_exists(ref: str) -> bool:
    p = subprocess.run(
        ["git", "-C", str(PROJECT_ROOT), "rev-parse", "--verify", f"{ref}^{{commit}}"],
        capture_output=True,
        check=False,
    )
    return p.returncode == 0


def _git_show_text(ref: str, rel_path: str) -> str | None:
    p = subprocess.run(
        ["git", "-C", str(PROJECT_ROOT), "show", f"{ref}:{rel_path}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if p.returncode != 0:
        return None
    return p.stdout


def _python_full_from_image_dir(directory: pathlib.Path) -> str:
    name = directory.name
    try:
        _ubi, _lang, pyver = name.split("-")
    except ValueError as e:
        raise ValueError(f"Expected ubi9-python-X.Y directory name, got {name!r}") from e
    return pyver


def _parse_pylock_versions_for_linux(pylock_text: str, python_full: str) -> dict[str, str]:
    doc = tomllib.loads(pylock_text)
    marker_env = {
        "python_full_version": f"{python_full}.0",
        "python_version": python_full,
        "implementation_name": "cpython",
        "sys_platform": "linux",
        "platform_machine": "x86_64",
    }
    out: dict[str, str] = {}
    for p in doc.get("packages", []):
        name = p.get("name")
        version = p.get("version")
        if name is None or version is None:
            continue
        if "marker" in p and not packaging.markers.Marker(p["marker"]).evaluate(marker_env):
            continue
        # Last wins when the lockfile lists the same name multiple times for overlapping markers.
        prev = out.get(name)
        if prev is not None and prev != version:
            raise AssertionError(
                f"Ambiguous pylock for {name!r} under linux/{python_full}: "
                f"matched multiple versions ({prev}, {version})"
            )
        out[name] = version
    return out


def _iter_downgrades(
    current: dict[str, str],
    baseline: dict[str, str],
    *,
    allowed_for_lock: dict[str, str] | None = None,
) -> Iterator[tuple[str, packaging.version.Version, packaging.version.Version]]:
    for raw_name, cur_s in current.items():
        cn = packaging.utils.canonicalize_name(raw_name)
        if cn not in TRACKED_PACKAGES_CANONICAL:
            continue
        base_s = baseline.get(raw_name)
        if base_s is None:
            # Baseline may use a different normalized spelling; try canonical key scan
            for bk, bv in baseline.items():
                if packaging.utils.canonicalize_name(bk) == cn:
                    base_s = bv
                    break
            else:
                continue
        try:
            cur_v = packaging.version.parse(cur_s)
            base_v = packaging.version.parse(base_s)
        except packaging.version.InvalidVersion:
            continue
        if cur_v < base_v:
            allowed = _INTENTIONAL_DOWNGRADES.get(cn)
            if allowed is None and allowed_for_lock is not None:
                allowed = allowed_for_lock.get(cn)
            if allowed is not None and cur_v == packaging.version.parse(allowed):
                continue
            yield (raw_name, cur_v, base_v)


def test_pylock_tracked_packages_not_downgraded_vs_git_base(subtests):
    if os.environ.get("NOTEBOOKS_DOWNGRADE_CHECK", "").strip().lower() in ("0", "false", "no"):
        pytest.skip("NOTEBOOKS_DOWNGRADE_CHECK disabled")

    if not (PROJECT_ROOT / ".git").exists():
        pytest.skip("Not a git checkout; downgrade check skipped")

    base_ref = _resolve_base_ref()
    if base_ref is None:
        pytest.skip(
            "No git baseline ref found (tried NOTEBOOKS_DOWNGRADE_BASE_REF, origin/main, main). "
            "Fetch the default branch, e.g. `git fetch origin main:refs/remotes/origin/main`, "
            "or set NOTEBOOKS_DOWNGRADE_BASE_REF to a local commit."
        )

    for lock_path in sorted(_iter_image_pyproject_pylock_files()):
        if not lock_path.is_file():
            continue
        rel = str(lock_path.relative_to(PROJECT_ROOT)).replace("\\", "/")
        pyproject_dir = lock_path.parent
        if pyproject_dir.name == "uv.lock.d":
            pyproject_dir = pyproject_dir.parent
        try:
            python_full = _python_full_from_image_dir(pyproject_dir)
        except ValueError:
            continue

        base_text = _git_show_text(base_ref, rel)
        if base_text is None:
            continue

        current_text = lock_path.read_text(encoding="utf-8")
        try:
            cur_map = _parse_pylock_versions_for_linux(current_text, python_full)
        except tomllib.TOMLDecodeError as e:
            with subtests.test(msg=rel):
                raise AssertionError(f"Invalid TOML in current pylock (downgrade check): {rel}") from e
            continue
        except AssertionError as e:
            with subtests.test(msg=rel):
                raise AssertionError(f"Failed to parse current pylock for downgrade check: {rel}") from e
            continue

        try:
            base_map = _parse_pylock_versions_for_linux(base_text, python_full)
        except tomllib.TOMLDecodeError:
            # Baseline ref may not have valid TOML at this path (e.g. older lockfile format).
            continue
        except AssertionError as e:
            with subtests.test(msg=rel):
                raise AssertionError(f"Failed to parse baseline pylock for downgrade check: {rel}") from e
            continue

        downgrades = list(
            _iter_downgrades(cur_map, base_map, allowed_for_lock=_INTENTIONAL_DOWNGRADES_BY_LOCK.get(rel))
        )
        with subtests.test(msg=rel):
            if not downgrades:
                continue
            lines = [
                f"Tracked package downgrade(s) vs {base_ref} in {rel}:",
                "  (pin is older than baseline — if intentional, bump baseline or adjust pins explicitly)",
            ]
            for name, cur_v, base_v in sorted(downgrades, key=lambda t: t[0].lower()):
                lines.append(f"  - {name}: {cur_v} < {base_v} (baseline)")
            pytest.fail("\n".join(lines))


def test_universal_kubeflow_downgrades_are_allowlisted() -> None:
    current = {"kubernetes": "35.0.0", "pydantic": "2.13.4", "pydantic-core": "2.46.4"}
    baseline = {"kubernetes": "37.0.3", "pydantic": "2.14.4", "pydantic-core": "2.50.5"}
    allowed = _INTENTIONAL_DOWNGRADES_BY_LOCK["jupyter/universal/ubi9-python-3.12/uv.lock.d/pylock.cpu.toml"]

    assert list(_iter_downgrades(current, baseline, allowed_for_lock=allowed)) == []
    assert list(_iter_downgrades(current, baseline, allowed_for_lock=_UNIVERSAL_KUBEFLOW_DOWNGRADES)) == []


def test_kubernetes_and_pydantic_downgrades_fail_outside_the_allowlist() -> None:
    current = {"kubernetes": "35.0.0", "pydantic": "2.13.4", "pydantic-core": "2.46.4"}
    baseline = {"kubernetes": "37.0.3", "pydantic": "2.14.4", "pydantic-core": "2.50.5"}

    names = {name for name, _cur, _base in _iter_downgrades(current, baseline)}

    assert names == {"kubernetes", "pydantic", "pydantic-core"}


def test_further_universal_kubeflow_downgrade_still_fails() -> None:
    current = {"kubernetes": "34.0.0", "pydantic": "2.13.4", "pydantic-core": "2.46.4"}
    baseline = {"kubernetes": "37.0.3", "pydantic": "2.14.4", "pydantic-core": "2.50.5"}

    names = {
        name
        for name, _cur, _base in _iter_downgrades(current, baseline, allowed_for_lock=_UNIVERSAL_KUBEFLOW_DOWNGRADES)
    }

    assert names == {"kubernetes"}
