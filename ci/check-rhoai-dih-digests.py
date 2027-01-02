#!/usr/bin/env python3
"""Fail when RHOAI keeper or retiring-stub digests in params.env are pre-GA or missing from the DIH.

Disconnected RHOAI installs mirror the workbench images that ``manifests/rhoai/base/params.env``
pins by digest. The latest (N) tag of each ImageStream comes from the operator CSV through
``params-latest.env``, but every versioned tag in ``params.env`` (``-3-6``, ``-2025-2``, ...)
is used verbatim. Those digests are mirrored only when they are GA (published on
``registry.redhat.io``) and listed in the ``additionalImages`` of the RHOAI Disconnected
Install Helper (DIH, https://github.com/red-hat-data-services/rhoai-disconnected-install-helper).

``ci/check-params-env.sh`` falls back to ``quay.io/rhoai`` when a ``registry.redhat.io`` digest
is not found, so a pre-GA digest passes it. This script closes that gap for:

* RHOAI keepers: ``jupyter-universal`` (CPU and CUDA) and ``codeserver-minimal``.
* Retiring stubs: every ``params.env`` entry referenced by an ImageStream annotated
  ``opendatahub.io/deprecated: "true"``. Entries drop out automatically when the stub
  ImageStream is removed.

Baseline images are not RHOAI product images and are never checked.

Checks for each gated entry:

1. The value is digest-pinned to ``registry.redhat.io/rhoai/...@sha256:...``.
2. GA: ``skopeo inspect`` resolves the digest on ``registry.redhat.io`` with no Quay fallback.
3. DIH: when a GA DIH release (``rhoai-X.Y[.Z].md`` or ``-imagesetconfig.yaml``, not ``-ea.N``)
   newer than the entry's tag exists, at least one of those releases lists the exact
   ``repository@digest``. Tags with no newer GA DIH release yet are reported as pending.

EA release trains (``rhoai-X.Y-ea.N`` branches) are not supported and are skipped.

Usage:
    python3 ci/check-rhoai-dih-digests.py
    python3 ci/check-rhoai-dih-digests.py --dih-dir ../rhoai-disconnected-install-helper
    python3 ci/check-rhoai-dih-digests.py --skip-registry-check  # offline, DIH only

Only the standard library is used so ``ci/check-params-env.sh`` can call it with the
system ``python3``.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

DIH_REPO_URL = "https://github.com/red-hat-data-services/rhoai-disconnected-install-helper.git"
DIH_DEFAULT_REF = "main"

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PARAMS_ENV = PROJECT_ROOT / "manifests" / "rhoai" / "base" / "params.env"

SKOPEO_RETRY_TIMES = "3"
COMMAND_TIMEOUT_SECONDS = 300

# Product keepers. ``jupyter-universal-cuda`` is matched as soon as versioned digests land.
KEEPER_RE = re.compile(r"^odh-workbench-(?:jupyter-universal-(?:cpu|cuda)|codeserver-minimal-cpu)-")
BASELINE_RE = re.compile(r"-baseline-")
EA_BRANCH_RE = re.compile(r"^rhoai-\d+\.\d+-ea\.\d+$")
GA_REF_RE = re.compile(r"^registry\.redhat\.io/rhoai/[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}$")
TAG_RE = re.compile(r"-(\d+)-(\d+)$")
DIH_GA_FILE_RE = re.compile(r"^rhoai-(\d+)\.(\d+)(?:\.(\d+))?(?:\.md|-imagesetconfig\.yaml)$")
DIH_REF_RE = re.compile(r"[a-z0-9][a-z0-9.-]*(?::\d+)?(?:/[a-z0-9._-]+)+@sha256:[0-9a-f]{64}")
DEPRECATED_RE = re.compile(r"""^\s*opendatahub\.io/deprecated:\s*["']?true["']?\s*$""", re.MULTILINE)
PLACEHOLDER_RE = re.compile(r"\bname:\s*([a-z0-9-]+)_PLACEHOLDER\b")

# Year-based tags (``2025-1``, ``2025-2``) predate RHOAI 3.0; place them after every 2.x DIH release.
_YEAR_TAG_RELEASE = (2, sys.maxsize)

Release = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Entry:
    variable: str
    image_ref: str
    reason: str  # "keeper" or "retiring stub"


@dataclass(frozen=True, slots=True)
class DihRelease:
    name: str
    release: Release
    refs: frozenset[str]


def parse_env_file(path: pathlib.Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def deprecated_variables(imagestreams_dir: pathlib.Path) -> set[str]:
    """Return params variables referenced by ImageStreams annotated ``opendatahub.io/deprecated: "true"``."""
    variables: set[str] = set()
    for path in sorted(imagestreams_dir.glob("*imagestream*.yaml")):
        text = path.read_text()
        if DEPRECATED_RE.search(text):
            variables.update(PLACEHOLDER_RE.findall(text))
    return variables


def select_entries(params: dict[str, str], stub_variables: set[str]) -> list[Entry]:
    entries: list[Entry] = []
    for variable, image_ref in params.items():
        if BASELINE_RE.search(variable):
            continue
        if KEEPER_RE.match(variable):
            entries.append(Entry(variable, image_ref, "keeper"))
        elif variable in stub_variables:
            entries.append(Entry(variable, image_ref, "retiring stub"))
    return entries


def tag_release(variable: str) -> Release | None:
    match = TAG_RE.search(variable)
    if match is None:
        return None
    major, minor = int(match.group(1)), int(match.group(2))
    if major >= 2000:
        return _YEAR_TAG_RELEASE
    return major, minor


def load_dih_releases(dih_dir: pathlib.Path) -> list[DihRelease]:
    """Collect image references from GA DIH files, grouped by X.Y release. EA files are ignored."""
    refs_by_release: dict[Release, set[str]] = {}
    for path in sorted(dih_dir.iterdir()):
        match = DIH_GA_FILE_RE.match(path.name)
        if match is None or not path.is_file():
            continue
        release = (int(match.group(1)), int(match.group(2)))
        refs_by_release.setdefault(release, set()).update(DIH_REF_RE.findall(path.read_text()))
    return [
        DihRelease(f"rhoai-{release[0]}.{release[1]}", release, frozenset(refs_by_release[release]))
        for release in sorted(refs_by_release)
    ]


def skopeo_inspect(image_ref: str) -> tuple[bool, str]:
    skopeo = shutil.which("skopeo")
    if skopeo is None:
        return False, "skopeo not found on PATH"
    try:
        result = subprocess.run(
            [skopeo, "inspect", "--retry-times", SKOPEO_RETRY_TIMES, "--raw", f"docker://{image_ref}"],
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"skopeo timed out after {COMMAND_TIMEOUT_SECONDS}s"
    if result.returncode != 0:
        return False, result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "skopeo failed"
    return True, ""


def check_entries(
    entries: Iterable[Entry],
    dih_releases: list[DihRelease],
    inspect: Callable[[str], tuple[bool, str]] | None,
) -> tuple[list[str], list[str]]:
    """Return (errors, notes). ``inspect=None`` skips the registry.redhat.io GA check."""
    errors: list[str] = []
    notes: list[str] = []
    for entry in entries:
        label = f"{entry.variable} ({entry.reason})"
        if not GA_REF_RE.match(entry.image_ref):
            errors.append(f"{label}: '{entry.image_ref}' is not digest-pinned to registry.redhat.io/rhoai/")
            continue

        if inspect is not None:
            ok, detail = inspect(entry.image_ref)
            if not ok:
                errors.append(
                    f"{label}: '{entry.image_ref}' does not resolve on registry.redhat.io"
                    f" (pre-GA or unpublished digest): {detail}"
                )

        release = tag_release(entry.variable)
        if release is None:
            errors.append(f"{label}: cannot parse the release tag from the variable name")
            continue
        newer = [dih for dih in dih_releases if dih.release > release]
        if not newer:
            notes.append(f"{label}: pending, no GA DIH release newer than its tag yet")
            continue
        if not any(entry.image_ref in dih.refs for dih in newer):
            names = ", ".join(dih.name for dih in newer)
            errors.append(f"{label}: '{entry.image_ref}' is missing from the DIH additionalImages ({names})")
    return errors, notes


def current_branch(explicit: str | None) -> str:
    if explicit:
        return explicit
    return os.environ.get("GITHUB_BASE_REF") or os.environ.get("GITHUB_REF_NAME") or ""


def clone_dih(ref: str, destination: pathlib.Path) -> None:
    subprocess.run(
        ["git", "clone", "--quiet", "--depth", "1", "--branch", ref, DIH_REPO_URL, str(destination)],
        check=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )


def run(args: argparse.Namespace, dih_dir: pathlib.Path) -> int:
    params_path: pathlib.Path = args.params
    imagestreams_dir: pathlib.Path = args.imagestreams_dir or params_path.parent

    entries = select_entries(parse_env_file(params_path), deprecated_variables(imagestreams_dir))
    dih_releases = load_dih_releases(dih_dir)
    if not dih_releases:
        print(f"ERROR: no GA DIH release files found in '{dih_dir}'")
        return 1

    print(f"Checking {len(entries)} RHOAI keeper/retiring-stub digests from '{params_path}'")
    print(f"GA DIH releases: {', '.join(dih.name for dih in dih_releases)}")
    inspect = None if args.skip_registry_check else skopeo_inspect
    if inspect is None:
        print("WARNING: registry.redhat.io GA check skipped (--skip-registry-check)")

    errors, notes = check_entries(entries, dih_releases, inspect)
    for note in notes:
        print(f"NOTE: {note}")
    for error in errors:
        print(f"ERROR: {error}")
    if errors:
        print(
            "RHOAI digest gate failed: pin GA digests that are listed in the DIH, or update the DIH"
            " (red-hat-data-services/rhoai-disconnected-install-helper) first."
        )
        return 1
    print("RHOAI digest gate passed")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--params", type=pathlib.Path, default=DEFAULT_PARAMS_ENV, help="RHOAI params.env path")
    parser.add_argument(
        "--imagestreams-dir",
        type=pathlib.Path,
        default=None,
        help="Directory with RHOAI ImageStream manifests (default: directory of --params)",
    )
    parser.add_argument("--dih-dir", type=pathlib.Path, default=None, help="Local DIH checkout (default: clone it)")
    parser.add_argument("--dih-ref", default=DIH_DEFAULT_REF, help="DIH branch to clone when --dih-dir is unset")
    parser.add_argument("--branch", default=None, help="Target branch (default: $GITHUB_BASE_REF or $GITHUB_REF_NAME)")
    parser.add_argument("--skip-registry-check", action="store_true", help="Skip the registry.redhat.io GA check")
    args = parser.parse_args(argv)

    branch = current_branch(args.branch)
    if EA_BRANCH_RE.match(branch):
        print(f"Skipping RHOAI digest gate on EA release train '{branch}' (not supported)")
        return 0

    if args.dih_dir is not None:
        return run(args, args.dih_dir)
    with tempfile.TemporaryDirectory(prefix="rhoai-dih-") as tmp:
        dih_dir = pathlib.Path(tmp) / "dih"
        try:
            clone_dih(args.dih_ref, dih_dir)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            print(f"ERROR: could not clone the DIH from '{DIH_REPO_URL}' ({args.dih_ref}): {exc}")
            return 1
        return run(args, dih_dir)


if __name__ == "__main__":
    sys.exit(main())
