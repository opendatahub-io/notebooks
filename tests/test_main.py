from __future__ import annotations

import dataclasses
import json
import logging
import os
import pathlib
import pprint
import re
import shutil
import subprocess
import sys
import tomllib
from collections import defaultdict
from typing import TYPE_CHECKING

import allure
import packaging.markers
import packaging.requirements
import packaging.specifiers
import packaging.utils
import packaging.version
import pytest
import yaml

from manifests.tools import notebook_metadata as manifests
from manifests.tools.commit_env_refs import parse_env_file
from manifests.tools.generate_kustomization import discover_config
from manifests.tools.generate_kustomization import (
    imagestream_stopped_producing_tags as _imagestream_stopped_producing_tags,
)
from manifests.tools.package_names import all_workbench_pip_names, manifest_name_to_pip
from tests import PROJECT_ROOT

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import Any

MAKE = shutil.which("gmake") or shutil.which("make") or "make"

_LOG = logging.getLogger(__name__)

# Bold yellow + reset; used for pylock mismatch headline and per-package summary lines when stderr is a TTY.
_ANSI_YELLOW = "\033[1;33m"
_ANSI_RESET = "\033[0m"
_PYLOCK_MISMATCH_HEADLINE = "⚠️ Pylock version mismatches for allowed multispecifier packages"


def _stderr_color_wrap_yellow(text: str) -> str:
    if os.environ.get("NO_COLOR", "").strip():
        return text
    if not sys.stderr.isatty():
        return text
    return f"{_ANSI_YELLOW}{text}{_ANSI_RESET}"


# Normalized PyPI names: allowed to use different dependency specifiers across
# pyproject.toml files. Pylock pins for these are still compared (warning-only)
# in test_image_pyprojects_version_alignment — across all image pylocks (every
# cpu/cuda/rocm/... file) so cross-workbench drift is visible.
PYPROJECT_MULTISPEC_IGNORED_PACKAGES: frozenset[str] = frozenset(
    {
        "setuptools",
        "wheel",
        "tensorboard",
        "torch",
        "torchvision",
        "triton",
        "numpy",
        "jupyterlab-lsp",
        "transformers",
        "datasets",
        "accelerate",
        "requests",
    }
)


def _iter_image_pyproject_pylock_files() -> Iterator[pathlib.Path]:
    """Yield every pylock.toml / uv.lock.d/pylock.*.toml for image and dependencies trees."""
    for pyproject_path in PROJECT_ROOT.glob("**/pyproject.toml"):
        directory = pyproject_path.parent
        if not is_image_directory(directory) and not is_dependencies_directory(pyproject_path):
            continue
        lock_dir = directory / "uv.lock.d"
        standalone = pyproject_path.with_name("pylock.toml")
        # Hybrid images commit both layouts; yield all for cross-image drift warnings.
        if lock_dir.is_dir() and standalone.is_file():
            yield standalone
            yield from sorted(lock_dir.glob("pylock.*.toml"))
        elif lock_dir.is_dir():
            yield from sorted(lock_dir.glob("pylock.*.toml"))
        else:
            yield standalone


def _warn_on_pylock_version_mismatch_for_packages(package_names: frozenset[str]) -> None:
    """Log a warning when a package is pinned to different versions across image pylocks.

    All ``pylock*.toml`` files are merged per package name (cpu, cuda, rocm, etc.), so
    drift between workbench images appears under one ``Package`` section; lock path shows flavor.
    """
    versions_by_pkg: dict[str, dict[str, str]] = defaultdict(dict)
    for lock_path in _iter_image_pyproject_pylock_files():
        if not lock_path.is_file():
            continue
        doc = tomllib.loads(lock_path.read_text())
        rel = str(lock_path.relative_to(PROJECT_ROOT))
        for pkg in doc.get("packages", []):
            name = pkg.get("name")
            version = pkg.get("version")
            if name is None or version is None or name not in package_names:
                continue
            versions_by_pkg[name][rel] = version

    mismatches: list[tuple[str, dict[str, str]]] = []
    for pkg_name in sorted(versions_by_pkg):
        mapping = versions_by_pkg[pkg_name]
        if len(set(mapping.values())) <= 1:
            continue
        mismatches.append((pkg_name, mapping))

    if not mismatches:
        return

    lines: list[str] = [_stderr_color_wrap_yellow(_PYLOCK_MISMATCH_HEADLINE)]
    for i, (pkg_name, mapping) in enumerate(mismatches):
        if i:
            lines.append("")
        versions_joined = ", ".join(sorted(set(mapping.values())))
        lines.append(_stderr_color_wrap_yellow(f"Package {pkg_name!r}"))
        lines.append(_stderr_color_wrap_yellow(f"  Pinned versions: {versions_joined}"))
        lines.append("  Per lockfile:")
        for rel_path, ver in sorted(mapping.items()):
            lines.append(f"    {rel_path}  ->  {ver}")
    _LOG.warning("\n".join(lines))


def _major_minor_from_version(version: str) -> str | None:
    try:
        parsed = packaging.version.Version(version)
    except packaging.version.InvalidVersion:
        return None
    return f"{parsed.major}.{parsed.minor}"


def _collect_pylock_major_minor_versions() -> dict[str, set[str]]:
    """Collect major.minor lock pins across all image pylocks keyed by canonical package name."""
    versions_by_pkg: dict[str, set[str]] = defaultdict(set)
    for lock_path in _iter_image_pyproject_pylock_files():
        if not lock_path.is_file():
            continue
        doc = tomllib.loads(lock_path.read_text())
        for pkg in doc.get("packages", []):
            name = pkg.get("name")
            version = pkg.get("version")
            if name is None or version is None:
                continue
            major_minor = _major_minor_from_version(version)
            if major_minor is None:
                continue
            canonical_name = packaging.utils.canonicalize_name(name)
            versions_by_pkg[canonical_name].add(major_minor)
    return versions_by_pkg


def test_dockerfiles_unintended_subscription_manager_pattern():
    """Konflux will not `subscription-manager register --org --activationkey` if the pattern matches.
    Because it is easy to be matched by mistake (e.g. in a string/comment on the same line), add a check.

    See the buildah task definition in https://github.com/konflux-ci/build-definitions for more details."""

    # https://github.com/konflux-ci/build-definitions/blob/main/task/buildah/0.6/buildah.yaml#L795-L813
    pattern = re.compile(r"^[^#]*subscription-manager.[^#]*register")

    skip_dirs = (
        PROJECT_ROOT / "scripts/lockfile-generators",  # RPM lockfile image optionally uses subscription-manager
    )
    for file in PROJECT_ROOT.glob("**/Dockerfile*"):
        if file.is_dir():
            continue
        if any(file.is_relative_to(d) for d in skip_dirs):
            continue
        with open(file, "r") as f:
            for line_no, line in enumerate(f, start=1):
                assert not pattern.match(line), (
                    f"Undesirable subscription-manager pattern that disables Konflux subscription found in {file}:{line_no}."
                    f" Modify the test if this is intended behaviour. But it is very reasonable to assume it is a mistake."
                )


# PQC (OCP 5.0): every shipped image must enable post-quantum crypto. AIPCC
# bases carry `update-crypto-policies --set DEFAULT:PQ` since 3.6-EA2, so
# images FROM them inherit PQC; in-repo C9S bases under base-images/ set it
# themselves (checked below). Any other base (e.g.
# registry.redhat.io/rhel9/python-312) requires the explicit policy line.
PQC_POLICY_RUN_RE = re.compile(r"update-crypto-policies\s+--set\s+DEFAULT:PQ")
PQC_ENABLED_BASE_PREFIXES = (
    "quay.io/aipcc/base-images/",
    "quay.io/opendatahub/odh-base-image",  # built in-repo by base-images/
)


def _dockerfile_for_build_args_conf(conf: pathlib.Path) -> pathlib.Path | None:
    """Map a build-args conf (cpu.conf / konflux.cuda.conf / ...) to its Dockerfile, if present."""
    variant = conf.name.removesuffix(".conf")
    dockerfile = conf.parent.parent / f"Dockerfile.{variant}"
    return dockerfile if dockerfile.is_file() else None


def test_dockerfiles_pqc_crypto_policy_coverage() -> None:
    """Every shipped image must enable the post-quantum crypto policy (OCP 5.0 PQC mandate).

    See RHOAIENG-84389. The policy must be set while running as root in a stage
    of the final image (non-root `update-crypto-policies` fails with
    "You must be root to run update-crypto-policies").
    """
    # In-repo C9S base images must set the policy themselves; images that
    # FROM them (ODH workbenches/runtimes) inherit it.
    for dockerfile in sorted(PROJECT_ROOT.glob("base-images/**/Dockerfile*")):
        if not dockerfile.is_file():
            continue
        assert PQC_POLICY_RUN_RE.search(dockerfile.read_text()), (
            f"{dockerfile.relative_to(PROJECT_ROOT)}: C9S base image must enable the post-quantum "
            "crypto policy: add `RUN update-crypto-policies --set DEFAULT:PQ` while running as root."
        )

    for conf in sorted(PROJECT_ROOT.glob("**/build-args/*.conf")):
        base_image = next(
            (line.split("=", 1)[1].strip() for line in conf.read_text().splitlines() if line.startswith("BASE_IMAGE=")),
            None,
        )
        if base_image is None:
            continue
        # repository without tag/digest
        repository = base_image.split(":", 1)[0]
        if repository.startswith(PQC_ENABLED_BASE_PREFIXES):
            continue
        dockerfile = _dockerfile_for_build_args_conf(conf)
        if dockerfile is None:
            continue
        assert PQC_POLICY_RUN_RE.search(dockerfile.read_text()), (
            f"{conf.relative_to(PROJECT_ROOT)}: base image {base_image} is not known to ship PQC, but "
            f"{dockerfile.relative_to(PROJECT_ROOT)} does not run `update-crypto-policies --set DEFAULT:PQ`."
        )


@pytest.mark.parametrize("manifests_directory", [manifests.MANIFESTS_ODH_DIR, manifests.MANIFESTS_RHOAI_DIR])
def test_image_pyprojects(subtests: pytest.Subtests, manifests_directory: pathlib.Path):
    for file in PROJECT_ROOT.glob("**/pyproject.toml"):
        logging.info(file)
        with subtests.test(msg="checking pyproject.toml", pipfile=file):
            directory = file.parent  # "ubi9-python-3.11"
            if not is_image_directory(directory):
                pytest.skip(f"skipping {directory.name}/pyproject.toml as it is not an image directory")
            _ubi, _lang, python = directory.name.split("-")

            pyproject = tomllib.loads(file.read_text())
            with subtests.test(msg="checking pyproject.toml", pyproject=file):
                assert "project" in pyproject, "pyproject.toml is missing a [project] section"
                assert "requires-python" in pyproject["project"], (
                    "pyproject.toml is missing a [project.requires-python] section"
                )
                major, minor = (int(v) for v in python.split("."))
                requires_python_specifier = packaging.specifiers.SpecifierSet(pyproject["project"]["requires-python"])
                assert requires_python_specifier.contains(f"{major}.{minor}.0", prereleases=True), (
                    "pyproject.toml requires-python does not include the expected Python minor version"
                )
                if minor > 0:
                    assert not requires_python_specifier.contains(f"{major}.{minor - 1}.0", prereleases=True), (
                        "pyproject.toml requires-python must not include the previous Python minor version"
                    )
                assert not requires_python_specifier.contains(f"{major}.{minor + 1}.0", prereleases=True), (
                    "pyproject.toml requires-python must not include the next Python minor version"
                )

                assert "dependencies" in pyproject["project"], (
                    "pyproject.toml is missing a [project.dependencies] section"
                )

                for dep_str in pyproject["project"]["dependencies"]:
                    req = packaging.requirements.Requirement(dep_str)
                    canonical = packaging.utils.canonicalize_name(req.name)
                    assert req.name == canonical, (
                        f"pyproject.toml dependency {req.name!r} is not canonical; should be {canonical!r}"
                    )

            uv_lock_d = file.parent / "uv.lock.d"
            standalone_pylock = file.with_name("pylock.toml")
            # Hybrid dual-product images (ODH public + RHOAI RH-index) intentionally keep both.
            # jupyter/universal is RH-index-only for both products (not hybrid).
            try:
                from scripts.pylocks_generator import (  # ruff: ignore[import-outside-top-level]
                    is_hybrid_public_rh_project,
                )
            except ImportError:  # pragma: no cover
                is_hybrid_public_rh_project = lambda _p: False  # ruff: ignore[lambda-assignment]
            hybrid_locks = is_hybrid_public_rh_project(file.parent)
            assert hybrid_locks or not (uv_lock_d.is_dir() and standalone_pylock.is_file()), (
                f"Both {uv_lock_d} and {standalone_pylock} exist. "
                f"These lock formats are mutually exclusive — having both means one is stale "
                f"and was not regenerated by pylocks_generator.py. "
                f"Delete the outdated file and re-run 'gmake refresh-lock-files'."
            )

            # Prefer uv.lock.d RH locks when present; else root public-index pylock.toml.
            # Hybrid projects keep both layouts — validate every applicable lock so a stale
            # standalone pylock.toml cannot slip past when only a variant lock is selected.
            pylock_paths: list[pathlib.Path] = []
            if uv_lock_d.is_dir():
                pylock_candidates = sorted(uv_lock_d.glob("pylock.*.toml"))
                assert pylock_candidates, (
                    f"uv.lock.d directory exists at {uv_lock_d} but contains no pylock.*.toml files. "
                    f"This likely means pylocks_generator.py failed. "
                    f"Delete the empty uv.lock.d directory or re-run the lockfile generator."
                )
                if hybrid_locks:
                    pylock_paths.extend(pylock_candidates)
                    if standalone_pylock.is_file():
                        pylock_paths.append(standalone_pylock)
                else:
                    pylock_paths.append(pylock_candidates[0])
            else:
                pylock_paths.append(standalone_pylock)
            # Filter packages by marker against the target Python version (universal locks
            # can fork the same package into multiple entries with mutually exclusive markers).
            # Pin platform_machine to x86_64: public-index Jupyter deps use Path B allowlist
            # ``== 'x86_64' or == 'aarch64'``. Host macOS reports ``arm64``, which is not
            # ``aarch64``, so those packages would otherwise vanish from the filtered lock.
            marker_env = {
                "python_full_version": f"{python}.0",
                "implementation_name": "cpython",
                "sys_platform": "linux",
                "platform_machine": "x86_64",
            }
            pylock_packages: dict[str, dict[str, Any]] = {}
            for pylock_path in pylock_paths:
                pylock = tomllib.loads(pylock_path.read_text())
                packages_for_lock: dict[str, dict[str, Any]] = {}
                for p in pylock["packages"]:
                    if "marker" in p and not packaging.markers.Marker(p["marker"]).evaluate(marker_env):
                        continue
                    assert p["name"] not in packages_for_lock, (
                        f"Duplicate package {p['name']} in {pylock_path.name} after marker "
                        f"filtering for Python {python}"
                    )
                    packages_for_lock[p["name"]] = p
                with subtests.test(
                    msg=f"checking {pylock_path.name} consistency with pyproject.toml",
                    pyproject=file,
                    pylock=str(pylock_path),
                ):
                    for d in pyproject["project"]["dependencies"]:
                        requirement = packaging.requirements.Requirement(d)

                        # Skip subproject meta-packages - they should NOT be in pylock.toml
                        # Their dependencies are expanded inline
                        if is_subproject_metapackage(requirement.name):
                            # Verify the subproject package is correctly excluded from pylock.toml
                            assert requirement.name not in packages_for_lock, (
                                f"Subproject meta-package {requirement.name} found in {pylock_path.name}. "
                                f"It should be excluded via --no-emit-package in scripts/pylocks_generator.sh"
                            )
                            continue

                        assert requirement.name in packages_for_lock, f"Dependency {d} is not in {pylock_path.name}"
                        assert "version" in packages_for_lock[requirement.name], (
                            f"Version missing for {requirement.name} in {pylock_path.name}"
                        )
                        version = packages_for_lock[requirement.name]["version"]
                        if requirement.specifier:
                            assert requirement.specifier.contains(version), (
                                f"Version of {d} in pyproject.toml does not match {version=} in {pylock_path.name}"
                            )
                # Imagestream / workbench package checks use the primary (first) lock only.
                if not pylock_packages:
                    pylock_packages = packages_for_lock

            with subtests.test(msg="checking imagestream manifest consistency with pylock.toml", pyproject=file):
                _skip_unimplemented_manifests(directory, manifests_directory)

                manifest = load_manifests_file_for(directory, manifests_directory)

                workbench_only_packages = [
                    "Kfp",
                    "JupyterLab",
                    "Odh-Elyra",
                    "Codeflare-SDK",
                ]

                with subtests.test(msg="checking the `notebook-software` array", pyproject=file):
                    for s in manifest.sw:
                        if s.get("name") == "Python":
                            assert s.get("version") == f"v{python}", (
                                "Python version in imagestream does not match Pipfile"
                            )
                        elif s.get("name") in ("R", "code-server"):
                            # TODO(jdanek): check not implemented yet
                            continue
                        elif s.get("name") in ("CUDA", "ROCm"):
                            expected_version = get_accelerator_version_for_directory(directory, s["name"])
                            if expected_version is None:
                                continue
                            manifest_version = s.get("version", "").lstrip("v")
                            assert manifest_version == expected_version, (
                                f"{s['name']} version in imagestream ({s.get('version')}) does not match "
                                f"build-args version ({expected_version})"
                            )
                        else:
                            e = next((dep for dep in manifest.dep if dep.get("name") == s.get("name")), None)
                            if e:
                                assert s.get("version") == e.get("version")
                            else:
                                pytest.fail(f"unexpected {s=}")

                with subtests.test(msg="checking accelerator versions for all variants", pyproject=file):
                    _check_all_accelerator_variants(directory, manifests_directory, subtests)

                with subtests.test(msg="checking the `notebook-python-dependencies` array", pyproject=file):
                    if manifest.stopped_producing_tags:
                        pytest.skip(
                            f"{manifest.filename.name} is deprecated and no longer receives new tags; "
                            "frozen annotations are not compared to the current pylock"
                        )
                    for d in manifest.dep:
                        name = d["name"]
                        if name in workbench_only_packages and manifest.metadata.type == manifests.NotebookType.RUNTIME:
                            continue

                        # Runtime llmcompressor currently resolves via lm-eval constraints to 0.9.x
                        # while the workbench line can resolve to 0.10.x.
                        if (
                            manifest.metadata.scope == "pytorch+llmcompressor"
                            and manifest.metadata.type == manifests.NotebookType.RUNTIME
                            and name == "LLM-Compressor"
                        ):
                            continue

                        normalized_name = manifest_name_to_pip(name)

                        # assert on name

                        resolved = pylock_packages.get(normalized_name, None)
                        if resolved is None:
                            with subtests.test(name):
                                pytest.fail(f"Dependency {name} ({normalized_name=}) is not in pylock.toml ({file=})")

                        # assert on version

                        manifest_version = d.get("version")
                        locked_version = resolved.get("version")
                        assert manifest_version is not None, f"{name}: missing version in manifest"
                        assert locked_version is not None, f"{name}: missing version in pylock.toml"

                        split_manifest_version = re.fullmatch(r"^v?(\d+)\.(\d+)", manifest_version)
                        assert split_manifest_version is not None, f"{name}: malformed {manifest_version=}"
                        parsed_locked_version = packaging.version.Version(locked_version)
                        assert (parsed_locked_version.major, parsed_locked_version.minor) == tuple(
                            int(v) for v in split_manifest_version.groups()
                        ), (
                            f"{name}: manifest {manifest.filename} declares {manifest_version}, but pylock.toml pins {locked_version}"
                        )

                with subtests.test(msg="checking pylock workbench packages are listed in manifest", pyproject=file):
                    if manifest.stopped_producing_tags:
                        pytest.skip(
                            f"{manifest.filename.name} is deprecated and no longer receives new tags; "
                            "frozen annotations are not compared to the current pylock"
                        )
                    known_pip_names = all_workbench_pip_names()
                    manifest_pip_names = {manifest_name_to_pip(d["name"]).lower() for d in manifest.dep}
                    workbench_only_pip = {manifest_name_to_pip(n).lower() for n in workbench_only_packages}
                    direct_deps = set()
                    for d in pyproject["project"]["dependencies"]:
                        req = packaging.requirements.Requirement(d)
                        if not is_subproject_metapackage(req.name):
                            direct_deps.add(req.name.lower())
                    for pip_name in pylock_packages:
                        if pip_name.lower() not in known_pip_names:
                            continue
                        if (
                            manifest.metadata.type == manifests.NotebookType.RUNTIME
                            and pip_name.lower() in workbench_only_pip
                        ):
                            continue
                        if pip_name.lower() not in manifest_pip_names:
                            with subtests.test(msg="missing manifest package", package=pip_name, pyproject=file):
                                pytest.fail(
                                    f"{pip_name} is in pylock.toml but missing from manifest {manifest.filename}"
                                    + (
                                        " (direct pyproject.toml dependency)"
                                        if pip_name.lower() in direct_deps
                                        else " (transitive; list in notebook-python-dependencies)"
                                    )
                                )


@pytest.mark.parametrize("manifests_directory", [manifests.MANIFESTS_ODH_DIR, manifests.MANIFESTS_RHOAI_DIR])
def test_image_manifests_version_alignment(subtests: pytest.Subtests, manifests_directory: pathlib.Path):
    """Check recommended-tag package versions across imagestreams, allowing lockfile-backed rolling drifts."""
    collected_manifests = []
    pylock_major_minor_versions = _collect_pylock_major_minor_versions()
    for file in PROJECT_ROOT.glob("**/pyproject.toml"):
        logging.info(file)
        directory = file.parent  # "ubi9-python-3.11"
        if not is_image_directory(directory):
            logging.debug(f"skipping {directory.name}/pyproject.toml as it is not an image directory")
            continue

        if _skip_unimplemented_manifests(directory, manifests_directory, call_skip=False):
            continue

        manifest = load_manifests_file_for(directory, manifests_directory)
        if manifest.stopped_producing_tags:
            # The newest tag is the last release that was published, not the rolling latest.
            continue
        collected_manifests.append(manifest)

    @dataclasses.dataclass
    class VersionData:
        manifest: Manifest
        version: str

    packages: dict[str, list[VersionData]] = defaultdict(list)
    for manifest in collected_manifests:
        for dep in manifest.dep:
            name = dep["name"]
            version = dep["version"]
            packages[name].append(VersionData(manifest=manifest, version=version))

    for name, data in packages.items():
        versions = [d.version for d in data]

        # if there is only a single version, all is good
        if len(set(versions)) == 1:
            continue

        mapping = {str(d.manifest.filename.relative_to(PROJECT_ROOT)): d.version for d in data}
        with subtests.test(msg=f"checking versions for {name} across the latest tags in all imagestreams"):
            # Allow drift only when each manifest major.minor is backed by some image pylock pin.
            pip_name = packaging.utils.canonicalize_name(manifest_name_to_pip(name))
            pylock_versions = pylock_major_minor_versions.get(pip_name, set())
            if len(pylock_versions) > 1 and set(versions).issubset(pylock_versions):
                _LOG.warning(
                    "Allowing rolling latest-tag version drift for %s; manifest versions=%s, pylock versions=%s. "
                    "Manifest breakdown: %s",
                    name,
                    sorted(set(versions)),
                    sorted(pylock_versions),
                    pprint.pformat(mapping),
                )
                continue
            # all hope is lost, the check has failed
            pytest.fail(f"{name} has multiple versions: {pprint.pformat(mapping)}")


def test_image_pyprojects_version_alignment(subtests: pytest.Subtests):
    requirements = defaultdict(list)
    for file in PROJECT_ROOT.glob("**/pyproject.toml"):
        logging.info(file)
        directory = file.parent  # "ubi9-python-3.11"

        if not is_image_directory(directory) and not is_dependencies_directory(file):
            logging.debug(f"skipping {directory.name}/pyproject.toml as it is not an image or dependencies directory")
            continue

        pyproject = tomllib.loads(file.read_text())
        for d in pyproject["project"]["dependencies"]:
            requirement = packaging.requirements.Requirement(d)
            requirements[requirement.name].append(requirement.specifier)

    with subtests.test(
        msg=(
            "pylock.toml pinned versions for multispecifier-ignored packages "
            "(compare across all image lockfiles; logging.warning if pins differ)"
        )
    ):
        _warn_on_pylock_version_mismatch_for_packages(PYPROJECT_MULTISPEC_IGNORED_PACKAGES)

    for name, data in requirements.items():
        actual_specs = {str(spec) for spec in data}
        # Unpinned specs are intentionally version-agnostic and should not
        # trigger alignment failures on their own.
        non_empty_specs = {spec for spec in actual_specs if spec}

        if len(non_empty_specs) <= 1:
            continue

        # Multispecifier packages are intentionally allowed to differ in pyproject.toml;
        # their pylock pins are checked above (warning-only).
        if name in PYPROJECT_MULTISPEC_IGNORED_PACKAGES:
            continue

        with subtests.test(
            msg=(f"checking pyproject [project.dependencies] specifiers for {name} across pyproject.toml files")
        ):
            # all hope is lost, the check has failed
            pytest.fail(
                f"{name} has multiple non-empty specifiers across pyproject.toml files: "
                f"{non_empty_specs}. Full breakdown: {pprint.pformat(data)}"
            )


_KUBEFLOW_SDK_REQUIREMENT = "kubeflow==0.5.0+rhaiv.1"
_KUBEFLOW_MANIFEST_VERSION = "0.5"
_KUBEFLOW_PYPROJECTS = (
    PROJECT_ROOT / "jupyter/universal/ubi9-python-3.12/pyproject.toml",
    PROJECT_ROOT / "codeserver-minimal/ubi9-python-3.12/pyproject.toml",
)
_KUBEFLOW_IMAGESTREAMS = (
    "jupyter-universal-notebook-imagestream.yaml",
    "jupyter-universal-gpu-notebook-imagestream.yaml",
    "code-server-minimal-notebook-imagestream.yaml",
)


def test_core_workbench_pyprojects_pin_kubeflow_sdk() -> None:
    """RHAI-150499: record the validated Trainer SDK pin on the core workbench images."""
    for pyproject_path in _KUBEFLOW_PYPROJECTS:
        pyproject = tomllib.loads(pyproject_path.read_text())
        assert _KUBEFLOW_SDK_REQUIREMENT in pyproject["project"]["dependencies"], pyproject_path


@pytest.mark.parametrize("variant", ["odh", "rhoai"])
def test_core_workbench_imagestreams_list_kubeflow_sdk(variant: str) -> None:
    """RHAI-150499: dashboard metadata on the recommended tag names the pinned SDK."""
    base = PROJECT_ROOT / "manifests" / variant / "base"
    for filename in _KUBEFLOW_IMAGESTREAMS:
        document = yaml.safe_load((base / filename).read_text())
        recommended = [
            tag
            for tag in document["spec"]["tags"]
            if tag["annotations"].get("opendatahub.io/workbench-image-recommended") == "true"
        ]
        assert len(recommended) == 1, filename
        deps = json.loads(recommended[0]["annotations"]["opendatahub.io/notebook-python-dependencies"])
        match = [dep for dep in deps if dep.get("name") == "Kubeflow"]
        assert match == [{"name": "Kubeflow", "version": _KUBEFLOW_MANIFEST_VERSION}], filename


def test_files_that_should_be_same_are_same(subtests: pytest.Subtests):
    file_groups = {
        "nginx/common.sh": [
            PROJECT_ROOT / "codeserver/ubi9-python-3.12/nginx/root/usr/share/container-scripts/nginx/common.sh",
        ],
    }
    for group_name, (first_file, *rest) in file_groups.items():
        with subtests.test(msg=f"Checking {group_name}"):
            for file in rest:
                # file.write_text(first_file.read_text())  # update rest according to first
                assert first_file.read_text() == file.read_text(), f"The files {first_file} and {file} do not match"


@allure.issue("RHOAIENG-42632")
def test_rhds_pipelines_use_rhds_args(subtests: pytest.Subtests):
    r"""RHDS pipelines (output-image under quay.io/rhoai/) must pair Dockerfile.konflux.*
    with konflux.* build-args conf files.

    ODH pipelines publish to quay.io/opendatahub/ and use build-args/<variant>.conf even
    when building Dockerfile.konflux.* — that pairing is valid and not checked here.
    """
    for file in PROJECT_ROOT.glob(".tekton/*.yaml"):
        with subtests.test(msg="checking tekton pipeline", pipeline=file):
            pipeline = yaml.safe_load(file.read_text())

            if pipeline["kind"] == "Pipeline":
                continue
            assert pipeline["kind"] == "PipelineRun", f"Expected PipelineRun, got {pipeline['kind']}"

            pipeline_type = (
                pipeline.get("metadata", {}).get("labels", {}).get("pipelines.appstudio.openshift.io/type", "")
            )
            assert pipeline_type in ("build", "test"), (
                f"Pipeline {file.relative_to(PROJECT_ROOT)} has unexpected type {pipeline_type!r}"
            )
            if pipeline_type != "build":
                continue

            dockerfile_param = None
            build_args_file_param = None
            output_image_param = None

            for param in pipeline["spec"]["params"]:
                if param["name"] == "dockerfile":
                    dockerfile_param = pathlib.Path(param["value"])
                if param["name"] == "build-args-file":
                    build_args_file_param = pathlib.Path(param["value"])
                if param["name"] == "output-image":
                    output_image_param = param["value"]

            if not output_image_param or not str(output_image_param).startswith("quay.io/rhoai/"):
                continue

            assert dockerfile_param is not None, (
                f"Pipeline {file.relative_to(PROJECT_ROOT)} is missing the required 'dockerfile' parameter"
            )

            assert dockerfile_param.name.startswith("Dockerfile.konflux"), (
                f"Pipeline {file.relative_to(PROJECT_ROOT)} publishes to quay.io/rhoai/ "
                f"but does not use a Dockerfile.konflux.* ({dockerfile_param.name})"
            )

            assert build_args_file_param is not None, (
                f"Pipeline {file.relative_to(PROJECT_ROOT)} builds a konflux Dockerfile ({dockerfile_param.name}) "
                f"but is missing the required 'build-args-file' parameter"
            )

            assert build_args_file_param.name.startswith("konflux."), (
                f"Pipeline {file.relative_to(PROJECT_ROOT)} builds a konflux Dockerfile but does not use konflux build-args"
            )


# Previous releases, newest first. kickoff-release records N-1 here via
# scripts/update_canonical_tag_order.py; the current release is prepended below.
_BASE_CANONICAL_TAG_ORDER = ["3.6", "3.5", "3.4", "2025.2", "2025.1", "2024.2", "2024.1", "2023.2", "2023.1", "1.2"]


def _canonical_tag_order_from_versions_config() -> list[str]:
    versions_config = yaml.safe_load((PROJECT_ROOT / "versions_config.yml").read_text())
    release = versions_config.get("release", {})
    full_version = release.get("full_version")
    if not isinstance(full_version, str):
        raise ValueError("versions_config.yml release.full_version must be a string")

    release_major_minor = _major_minor_from_version(full_version)
    if release_major_minor is None:
        raise ValueError(f"versions_config.yml release.full_version is invalid: {full_version!r}")

    return [release_major_minor, *[tag for tag in _BASE_CANONICAL_TAG_ORDER if tag != release_major_minor]]


CANONICAL_TAG_ORDER = _canonical_tag_order_from_versions_config()

_PLACEHOLDER_RE = re.compile(
    r"""
    ^
    ( .+? )                 # Group 1: base key (non-greedy)
    (                       # Group 2: version suffix
        -n                  #   latest tag
      | -n-\d+              #   old positional style (e.g. -n-1) -- a bug when found on rhds
      | -\d+-\d+            #   year-minor style (e.g. -2025-2)
    )
    _PLACEHOLDER
    $
    """,
    re.VERBOSE,
)


@pytest.mark.parametrize(
    "base_dir", [PROJECT_ROOT / "manifests" / "odh" / "base", PROJECT_ROOT / "manifests" / "rhoai" / "base"]
)
def test_imagestream_kustomization_consistency(subtests: pytest.Subtests, base_dir):
    """Validate that imagestream YAML files, kustomization.yaml replacements, and .env files are consistent."""
    kustomization = yaml.safe_load((base_dir / "kustomization.yaml").read_text())
    replacements = kustomization.get("replacements", [])

    # Build lookup: (imagestream_name, fieldPath_suffix) -> fieldPath_key
    # e.g. ("s2i-minimal-notebook", "spec.tags.0.from.name") -> "odh-workbench-...-n"
    params_replacements: dict[tuple[str, str], str] = {}
    commit_replacements: dict[tuple[str, str], str] = {}
    for r in replacements:
        field_path_key = r["source"]["fieldPath"].removeprefix("data.")
        configmap = r["source"]["name"]
        for target in r["targets"]:
            select = target.get("select", {})
            if "name" not in select:
                continue
            target_name = select["name"]
            for fp in target["fieldPaths"]:
                key = (target_name, fp)
                if configmap == "notebook-image-params":
                    assert key not in params_replacements, (
                        f"Duplicate params replacement for {key}: {params_replacements[key]!r} vs {field_path_key!r}"
                    )
                    params_replacements[key] = field_path_key
                elif configmap == "notebook-image-commithash":
                    assert key not in commit_replacements, (
                        f"Duplicate commit replacement for {key}: {commit_replacements[key]!r} vs {field_path_key!r}"
                    )
                    commit_replacements[key] = field_path_key

    param_env_keys = set(parse_env_file(base_dir / "params.env").keys()) | set(
        parse_env_file(base_dir / "params-latest.env").keys()
    )
    commit_env_keys = set(parse_env_file(base_dir / "commit.env").keys()) | set(
        parse_env_file(base_dir / "commit-latest.env").keys()
    )

    for is_file in sorted(base_dir.glob("*-imagestream.yaml")):
        is_data = yaml.safe_load(is_file.read_text())
        is_name = is_data["metadata"]["name"]
        tags = is_data["spec"]["tags"]
        tag_names = [t["name"] for t in tags]
        is_runtime = is_data["metadata"].get("labels", {}).get("opendatahub.io/runtime-image") == "true"
        # A frozen ImageStream keeps its last release tag at index 0. It does not
        # gain a rolling "-n" tag when new releases stop.
        stopped_producing_tags = _imagestream_stopped_producing_tags(is_data)
        has_kustomize_replacements = any(
            target.get("select", {}).get("name") == is_name for r in replacements for target in r["targets"]
        )

        with subtests.test(msg=f"imagestream {is_file.name}", imagestream=is_file.name):
            if is_runtime:
                # Runtime imagestreams have a single non-version tag; skip ordering/placeholder checks
                continue

            # --- Check 1: Tag ordering ---
            with subtests.test(msg=f"tag ordering in {is_file.name}"):
                # Find where this imagestream's tags fit in the canonical order
                canonical_positions = []
                for tn in tag_names:
                    if tn in CANONICAL_TAG_ORDER:
                        canonical_positions.append(CANONICAL_TAG_ORDER.index(tn))
                    else:
                        pytest.fail(
                            f"{is_file.name}: tag name {tn!r} is not in CANONICAL_TAG_ORDER. "
                            "Record the previous release in _BASE_CANONICAL_TAG_ORDER "
                            "(make kickoff-release, or scripts/update_canonical_tag_order.py)."
                        )
                assert canonical_positions == sorted(canonical_positions), (
                    f"{is_file.name}: tags are not in newest-to-oldest order. "
                    f"Got {tag_names}, expected order per CANONICAL_TAG_ORDER."
                )

            with subtests.test(msg=f"no duplicate tag names in {is_file.name}"):
                assert len(tag_names) == len(set(tag_names)), f"{is_file.name}: duplicate tag names found: {tag_names}"

            # --- Check 2 & 3: Placeholder consistency per tag ---
            for idx, tag in enumerate(tags):
                from_placeholder = tag["from"]["name"]
                commit_placeholder = tag["annotations"].get("opendatahub.io/notebook-build-commit")
                tag_name = tag["name"]

                with subtests.test(msg=f"placeholder consistency for tag {tag_name} in {is_file.name}"):
                    m = _PLACEHOLDER_RE.match(from_placeholder)
                    assert m, (
                        f"{is_file.name} tag {tag_name}: from.name placeholder {from_placeholder!r} "
                        f"does not match expected pattern '<base>-<suffix>_PLACEHOLDER'"
                    )
                    suffix = m.group(2)

                    if idx == 0 and not stopped_producing_tags:
                        assert suffix == "-n", (
                            f"{is_file.name} tag {tag_name} (index 0): expected suffix '-n' for latest tag, "
                            f"got {suffix!r} in {from_placeholder!r}"
                        )
                    else:
                        expected_suffix = "-" + tag_name.replace(".", "-")
                        assert suffix == expected_suffix, (
                            f"{is_file.name} tag {tag_name} (index {idx}): expected suffix {expected_suffix!r} "
                            f"matching tag name, got {suffix!r} in {from_placeholder!r}"
                        )

                # Check 3: commit placeholder matches from.name placeholder
                with subtests.test(msg=f"commit placeholder for tag {tag_name} in {is_file.name}"):
                    if commit_placeholder is None:
                        continue
                    m_from = _PLACEHOLDER_RE.match(from_placeholder)
                    if m_from is None:
                        # from.name already failed Check 2; skip derived check
                        continue
                    m_commit = _PLACEHOLDER_RE.match(commit_placeholder)
                    assert m_commit, (
                        f"{is_file.name} tag {tag_name}: commit placeholder {commit_placeholder!r} "
                        f"does not match expected pattern"
                    )
                    expected_commit = f"{m_from.group(1)}-commit{m_from.group(2)}_PLACEHOLDER"
                    assert commit_placeholder == expected_commit, (
                        f"{is_file.name} tag {tag_name}: commit placeholder mismatch. "
                        f"Expected {expected_commit!r} (derived from from.name), got {commit_placeholder!r}"
                    )

            if not has_kustomize_replacements:
                continue

            # --- Check 4: Kustomization replacement presence ---
            for idx, tag in enumerate(tags):
                tag_name = tag["name"]
                from_placeholder = tag["from"]["name"]
                m = _PLACEHOLDER_RE.match(from_placeholder)
                if not m:
                    continue
                param_key = f"{m.group(1)}{m.group(2)}"

                with subtests.test(msg=f"kustomize params replacement for tag {tag_name} in {is_file.name}"):
                    expected_target = f"spec.tags.{idx}.from.name"
                    actual_key = params_replacements.get((is_name, expected_target))
                    assert actual_key is not None, (
                        f"{is_file.name} tag {tag_name}: no kustomization replacement found for "
                        f"({is_name!r}, {expected_target!r})"
                    )
                    assert actual_key == param_key, (
                        f"{is_file.name} tag {tag_name}: kustomization replacement key mismatch. "
                        f"Expected {param_key!r}, got {actual_key!r}"
                    )

                commit_placeholder = tag["annotations"].get("opendatahub.io/notebook-build-commit")
                if commit_placeholder:
                    m_c = _PLACEHOLDER_RE.match(commit_placeholder)
                    if m_c:
                        commit_key = f"{m_c.group(1)}{m_c.group(2)}"
                        with subtests.test(msg=f"kustomize commit replacement for tag {tag_name} in {is_file.name}"):
                            expected_target = f"spec.tags.{idx}.annotations.[opendatahub.io/notebook-build-commit]"
                            actual_key = commit_replacements.get((is_name, expected_target))
                            assert actual_key is not None, (
                                f"{is_file.name} tag {tag_name}: no kustomization commit replacement found for "
                                f"({is_name!r}, {expected_target!r})"
                            )
                            assert actual_key == commit_key, (
                                f"{is_file.name} tag {tag_name}: kustomization commit replacement key mismatch. "
                                f"Expected {commit_key!r}, got {actual_key!r}"
                            )

            # --- Check 5: Env file key existence ---
            for _idx, tag in enumerate(tags):
                tag_name = tag["name"]
                from_placeholder = tag["from"]["name"]
                m = _PLACEHOLDER_RE.match(from_placeholder)
                if not m:
                    continue
                param_key = f"{m.group(1)}{m.group(2)}"

                with subtests.test(msg=f"env key for tag {tag_name} in {is_file.name}"):
                    assert param_key in param_env_keys, (
                        f"{is_file.name} tag {tag_name}: param key {param_key!r} not found in "
                        f"params.env or params-latest.env"
                    )

                commit_placeholder = tag["annotations"].get("opendatahub.io/notebook-build-commit")
                if commit_placeholder:
                    m_c = _PLACEHOLDER_RE.match(commit_placeholder)
                    if m_c:
                        commit_key = f"{m_c.group(1)}{m_c.group(2)}"
                        with subtests.test(msg=f"commit env key for tag {tag_name} in {is_file.name}"):
                            assert commit_key in commit_env_keys, (
                                f"{is_file.name} tag {tag_name}: commit key {commit_key!r} not found in "
                                f"commit.env or commit-latest.env"
                            )


def test_make_disable_pushing():
    # NOTE: the image below needs to exist in the Makefile
    lines = dryrun_make(["rocm-jupyter-minimal-ubi9-python-3.12"], env={"PUSH_IMAGES": ""})
    for line in lines:
        assert "podman push" not in line


def dryrun_make(make_args: list[str], env: dict[str, str] | None = None) -> list[str]:
    env = env or {}

    try:
        logging.info(f"Running make in --just-print mode for target(s) {make_args} with env {env}")
        lines = subprocess.check_output(
            [MAKE, "--just-print", *make_args], encoding="utf-8", env={**os.environ, **env}, cwd=PROJECT_ROOT
        ).splitlines()
        for line in lines:
            logging.debug(line)
        return lines
    except subprocess.CalledProcessError as e:
        print(e.stderr, e.stdout)
        raise


def is_suffix[T](main_sequence: Sequence[T], suffix_sequence: Sequence[T]):
    """Checks if a sequence (list or tuple) is a suffix of another sequence."""
    suffix_len = len(suffix_sequence)
    if suffix_len > len(main_sequence):
        return False
    return main_sequence[-suffix_len:] == suffix_sequence


def is_subproject_metapackage(package_name: str) -> bool:
    """Check if a package name is a subproject meta-package that should be excluded from pylock.toml.

    Subproject meta-packages are dependency-only packages (package = false) that group common dependencies.
    They are excluded from lock files via --no-emit-package in scripts/pylocks_generator.sh.
    """
    return package_name.startswith("odh-notebooks-meta-") and package_name.endswith("-deps")


_ODH_ONLY_MANIFEST_DIRS = (
    "codeserver-baseline",
    "codeserver-minimal",
    "jupyter/baseline",
    "runtimes/baseline",
)


def _skip_unimplemented_manifests(
    directory: pathlib.Path,
    manifests_directory: pathlib.Path | None = None,
    call_skip: bool = True,
) -> bool:
    """Skip image dirs with no manifest in the selected product tree.

    Baseline workbench/runtime images ship on ODH only; RHOAI has no imagestream manifests for them.
    """
    if manifests_directory == manifests.MANIFESTS_RHOAI_DIR:
        rel_parts = directory.relative_to(PROJECT_ROOT).parts
        for d in _ODH_ONLY_MANIFEST_DIRS:
            prefix_parts = pathlib.Path(d).parts
            if len(rel_parts) >= len(prefix_parts) and rel_parts[: len(prefix_parts)] == prefix_parts:
                if call_skip:
                    pytest.skip(f"Baseline manifests are ODH-only (no RHOAI manifest for {directory.parts})")
                return True
    return False


def is_image_directory(directory: pathlib.Path) -> bool:
    """image directory e.g. "ubi9-python-3.11"""
    if re.fullmatch(r"ubi9-python-\d+\.\d+", directory.name) is None:
        return False
    return (directory / "build-args").is_dir()


def test_is_image_directory_accepts_expected_pattern(tmp_path: pathlib.Path) -> None:
    directory = tmp_path / "ubi9-python-3.12"
    (directory / "build-args").mkdir(parents=True)

    assert is_image_directory(directory)


def test_is_image_directory_rejects_lookalike_three_token_name(tmp_path: pathlib.Path) -> None:
    directory = tmp_path / "foo-bar-baz"
    (directory / "build-args").mkdir(parents=True)

    assert not is_image_directory(directory)


def is_dependencies_directory(file: pathlib.Path) -> bool:
    return "dependencies" in file.relative_to(PROJECT_ROOT).parts


def get_accelerator_version_for_directory(directory: pathlib.Path, accelerator_name: str) -> str | None:
    """Parse the CUDA/ROCm version from BASE_IMAGE, if the tag encodes it."""
    flavor = accelerator_name.lower()
    conf_file = directory / "build-args" / f"konflux.{flavor}.conf"
    env = parse_env_file(conf_file)
    base_image = env.get("BASE_IMAGE", "")
    if re.search(
        rf"{re.escape(flavor)}-stable:\d+\.\d+\.\d+(?:-\d+)?$|{re.escape(flavor)}-[^:]+:\d+\.\d+\.\d+-stable-\d+$",
        base_image,
        flags=re.IGNORECASE,
    ):
        return None
    match = re.search(rf"{re.escape(flavor)}(\d+\.\d+)-torch", base_image, flags=re.IGNORECASE)
    if match:
        return match.group(1)
    match = re.search(rf"{re.escape(flavor)}-v?(\d+\.\d+)", base_image, flags=re.IGNORECASE)
    if not match:
        raise ValueError(f"Cannot extract {accelerator_name} version from {conf_file}: BASE_IMAGE={base_image}")
    return match.group(1)


def test_get_accelerator_version_for_directory_returns_none_for_gpu_stable_tag(tmp_path: pathlib.Path):
    directory = tmp_path / "jupyter" / "minimal" / "ubi9-python-3.12"
    conf_file = directory / "build-args" / "konflux.cuda.conf"
    conf_file.parent.mkdir(parents=True)
    conf_file.write_text("BASE_IMAGE=quay.io/aipcc/base-images/cuda-stable:3.5.0-1780598175\n")

    assert get_accelerator_version_for_directory(directory, "CUDA") is None


def _check_all_accelerator_variants(
    directory: pathlib.Path,
    manifests_directory: pathlib.Path,
    subtests: pytest.Subtests,
) -> None:
    """Check accelerator versions for all build-args variants (cuda, rocm) in a directory.

    Some directories (e.g. jupyter/minimal) have both konflux.cuda.conf and
    konflux.rocm.conf but extract_metadata_from_path only returns one accelerator
    flavor, so the other manifest never gets validated by the main test loop.
    """
    for conf_file in sorted(directory.glob("build-args/konflux.*.conf")):
        flavor = conf_file.stem.replace("konflux.", "")
        if flavor not in ("cuda", "rocm"):
            continue
        accel_name = "CUDA" if flavor == "cuda" else "ROCm"
        with subtests.test(msg=f"accelerator variant {flavor}", directory=str(directory)):
            expected_version = get_accelerator_version_for_directory(directory, accel_name)
            if expected_version is None:
                pytest.skip(f"{accel_name} version is not encoded in stable BASE_IMAGE for {directory}")

            try:
                manifest = load_manifests_file_for(directory, manifests_directory, accelerator_flavor=flavor)
            except FileNotFoundError:
                pytest.skip(f"No manifest file for {directory} with {flavor}")

            accel_entry = next((s for s in manifest.sw if s.get("name") == accel_name), None)
            assert accel_entry is not None, f"{manifest.filename.name}: missing {accel_name} entry in notebook-software"
            manifest_version = accel_entry.get("version", "").lstrip("v")
            assert manifest_version == expected_version, (
                f"{manifest.filename.name}: {accel_name} version in imagestream "
                f"({accel_entry.get('version')}) does not match build-args version ({expected_version})"
            )


@pytest.mark.parametrize(
    ("annotations", "labels", "expected"),
    [
        (
            {"opendatahub.io/deprecated": "true", "opendatahub.io/notebook-image-hidden": "true"},
            {},
            True,
        ),
        (
            {"opendatahub.io/deprecated": "true"},
            {"opendatahub.io/notebook-image-hidden": "true"},
            True,
        ),
        ({"opendatahub.io/deprecated": "true"}, {"opendatahub.io/notebook-image": "true"}, False),
        ({}, {"opendatahub.io/notebook-image-hidden": "true"}, False),
        (
            {"opendatahub.io/deprecated": "false", "opendatahub.io/notebook-image-hidden": "true"},
            {},
            False,
        ),
    ],
)
def test_imagestream_stopped_producing_tags(annotations: dict[str, str], labels: dict[str, str], expected: bool):
    imagestream = {"metadata": {"annotations": annotations, "labels": labels}}
    assert _imagestream_stopped_producing_tags(imagestream) is expected


_FROZEN_IMAGESTREAMS = {
    "jupyter-trustyai-notebook",
    "odh-trustyai-notebook",
    "jupyter-rocm-pytorch",
    "jupyter-rocm-tensorflow",
}


@pytest.mark.parametrize(
    "base_dir",
    [PROJECT_ROOT / "manifests" / "odh" / "base", PROJECT_ROOT / "manifests" / "rhoai" / "base"],
)
def test_frozen_imagestreams_omit_rolling_tag(base_dir: pathlib.Path):
    """Frozen ImageStreams keep pinned suffixes. Active ones still start at ``-n``."""
    _resources, workbenches, _runtime_files, _runtimes = discover_config(base_dir)
    frozen = [wb for wb in workbenches if wb.imagestream in _FROZEN_IMAGESTREAMS]
    assert frozen, f"{base_dir.parent.name}: expected frozen workbenches"
    for wb in workbenches:
        suffixes = [suffix for _base_key, suffix in wb.versions]
        if wb.imagestream in _FROZEN_IMAGESTREAMS:
            assert suffixes, f"{wb.imagestream}: expected pinned tags"
            assert "-n" not in suffixes, f"{wb.imagestream}: frozen ImageStream still has a rolling tag"
            continue
        assert suffixes and suffixes[0] == "-n", f"{wb.imagestream}: active ImageStream should keep a rolling -n tag"


def test_frozen_rolling_key_without_placeholder_is_allowed(tmp_path: pathlib.Path):
    """A leftover ``-n`` key for a frozen ImageStream is not a missing replacement."""
    source = PROJECT_ROOT / "manifests" / "odh" / "base"
    destination = tmp_path / "base"
    shutil.copytree(source, destination)
    latest = destination / "params-latest.env"
    latest.write_text(latest.read_text() + "odh-workbench-jupyter-trustyai-cpu-py312-ubi9-n=unused\n")

    _resources, workbenches, _runtime_files, _runtimes = discover_config(destination)
    trustyai = next(wb for wb in workbenches if wb.imagestream == "jupyter-trustyai-notebook")
    assert [suffix for _base_key, suffix in trustyai.versions] == ["-3-6"]


def test_unknown_params_key_still_requires_imagestream(tmp_path: pathlib.Path):
    source = PROJECT_ROOT / "manifests" / "odh" / "base"
    destination = tmp_path / "base"
    shutil.copytree(source, destination)
    latest = destination / "params-latest.env"
    latest.write_text(latest.read_text() + "odh-workbench-jupyter-not-a-real-image-py312-ubi9-n=unused\n")

    with pytest.raises(AssertionError, match="not-a-real-image"):
        discover_config(destination)


@dataclasses.dataclass
class Manifest:
    filename: pathlib.Path
    imagestream: dict[str, Any]
    metadata: manifests.NotebookMetadata
    sw: list[dict[str, Any]]
    dep: list[dict[str, Any]]
    stopped_producing_tags: bool = False


def _collect_rpms_lock_files() -> list[pathlib.Path]:
    # RHDS only: ODH images are not subject to Conforma rpm_packages.unique_version policy (47517e5ca).
    files = sorted(PROJECT_ROOT.glob("**/prefetch-input/rhds/rpms.lock.yaml"))
    assert files, "No RHDS rpms.lock.yaml files found under PROJECT_ROOT"
    return files


_KNOWN_EVR_MISMATCHES: frozenset[str] = frozenset()


@pytest.mark.parametrize("lockfile", _collect_rpms_lock_files(), ids=lambda p: str(p.relative_to(PROJECT_ROOT)))
def test_rpms_lock_nvr_consistency_across_arches(subtests: pytest.Subtests, lockfile: pathlib.Path):
    """Assert that every RPM name pinned in RHDS rpms.lock.yaml has the same EVR across all architectures.

    This only validates lockfile-installed RPMs. Packages inherited from the base
    image (e.g. openssl, python3) are not covered here; cross-arch consistency for
    those is enforced by Conforma's rpm_packages.unique_version policy post-build.
    See RHAIENG-5321.
    """
    data = yaml.safe_load(lockfile.read_text())
    arches = data.get("arches", [])
    if len(arches) <= 1:
        pytest.skip("only one architecture present; nothing to cross-check")

    packages_by_name: dict[str, dict[str, str]] = defaultdict(dict)
    for arch_entry in arches:
        arch = arch_entry["arch"]
        for pkg in arch_entry["packages"]:
            with subtests.test(msg=f"{pkg['name']} duplicate entry check", package=pkg["name"], arch=arch):
                by_arch = packages_by_name[pkg["name"]]
                assert arch not in by_arch, (
                    f"Duplicate RPM entry for package {pkg['name']!r} in arch {arch!r} "
                    f"within {lockfile.relative_to(PROJECT_ROOT)}"
                )
                by_arch[arch] = pkg["evr"]

    for pkg_name, evr_by_arch in packages_by_name.items():
        if len(evr_by_arch) <= 1:
            continue
        with subtests.test(msg=f"{pkg_name} EVR consistency", package=pkg_name):
            evrs = set(evr_by_arch.values())
            if pkg_name in _KNOWN_EVR_MISMATCHES and len(evrs) != 1:
                pytest.xfail(f"Pre-existing EVR mismatch for {pkg_name!r}: {evr_by_arch}")
            assert len(evrs) == 1, (
                f"RPM {pkg_name!r} has mismatched EVR across architectures in "
                f"{lockfile.relative_to(PROJECT_ROOT)}: {evr_by_arch}"
            )


def load_manifests_file_for(
    directory: pathlib.Path,
    manifests_directory: pathlib.Path,
    accelerator_flavor: str | None = None,
) -> Manifest:
    metadata = manifests.extract_metadata_from_path(directory)
    if accelerator_flavor is not None:
        metadata = dataclasses.replace(metadata, accelerator_flavor=accelerator_flavor)
    manifest_file = manifests.get_source_of_truth_filepath(
        manifests_directory=manifests_directory,
        metadata=metadata,
    )
    if not manifest_file.is_file():
        raise FileNotFoundError(
            f"Unable to determine imagestream manifest for '{directory}'. "
            f"Computed filepath '{manifest_file}' does not exist."
        )

    # ``get_source_of_truth_filepath`` always points at a single-document ImageStream manifest.
    imagestream = yaml.safe_load(manifest_file.read_text())
    recommended_tags = [
        tag
        for tag in imagestream["spec"]["tags"]
        if tag["annotations"].get("opendatahub.io/workbench-image-recommended", None) == "true"
    ]
    stopped_producing_tags = _imagestream_stopped_producing_tags(imagestream)
    assert len(recommended_tags) <= 1, "at most one tag may be recommended at a time"
    # A frozen ImageStream may keep several historical tags and no recommended tag.
    # Active ImageStreams still need a recommended tag, unless they have only one tag.
    if not stopped_producing_tags:
        assert recommended_tags or len(imagestream["spec"]["tags"]) == 1, (
            "Either there has to be recommended image, or there can be only one tag"
        )
    current_tag = recommended_tags[0] if recommended_tags else imagestream["spec"]["tags"][0]

    try:
        sw = json.loads(current_tag["annotations"]["opendatahub.io/notebook-software"])
        dep = json.loads(current_tag["annotations"]["opendatahub.io/notebook-python-dependencies"])
    except Exception as e:
        raise ValueError(f"invalid json syntax in {manifest_file}") from e

    return Manifest(
        filename=manifest_file,
        imagestream=imagestream,
        metadata=metadata,
        sw=sw,
        dep=dep,
        stopped_producing_tags=stopped_producing_tags,
    )


@pytest.mark.parametrize(
    "base_dir,expected_prefix",
    [
        (PROJECT_ROOT / "manifests" / "odh" / "base", "quay.io/opendatahub/"),
        (PROJECT_ROOT / "manifests" / "rhoai" / "base", "registry.redhat.io/rhoai/"),
    ],
)
def test_imagestream_imported_from_provenance(subtests: pytest.Subtests, base_dir: pathlib.Path, expected_prefix: str):
    """Validate openshift.io/imported-from annotations against provenance drift (issue #3931)."""
    bad_prefixes = ("quay.io/opendatahub/workbench-images", "quay.io/modh/")

    for is_file in sorted(base_dir.glob("*-imagestream.yaml")):
        is_data = yaml.safe_load(is_file.read_text())
        _is_name = is_data["metadata"]["name"]
        tags = is_data["spec"]["tags"]

        for tag in tags:
            tag_name = tag["name"]
            annotations = tag.get("annotations", {})
            imported_from = annotations.get("openshift.io/imported-from")

            with subtests.test(
                msg=f"imported-from present in {is_file.name} tag {tag_name}", imagestream=is_file.name, tag=tag_name
            ):
                assert imported_from, f"{is_file.name} tag {tag_name}: missing openshift.io/imported-from annotation"

                for bad in bad_prefixes:
                    assert not imported_from.startswith(bad), (
                        f"{is_file.name} tag {tag_name}: openshift.io/imported-from {imported_from!r} "
                        f"uses legacy/generic prefix {bad!r}"
                    )

                assert imported_from.startswith(expected_prefix), (
                    f"{is_file.name} tag {tag_name}: openshift.io/imported-from {imported_from!r} "
                    f"does not start with expected prefix {expected_prefix!r} for {base_dir.name}"
                )

                imported_basename = imported_from.split("/")[-1]
                from_name = tag["from"]["name"]
                normalized_imported_basename = imported_basename.replace("-rhel9", "-ubi9")
                m_from = _PLACEHOLDER_RE.match(from_name)

                assert m_from and m_from.group(1) == normalized_imported_basename, (
                    f"{is_file.name} tag {tag_name}: openshift.io/imported-from basename {imported_basename!r} "
                    f"(normalized: {normalized_imported_basename!r}) does not match from.name {from_name!r}"
                )
