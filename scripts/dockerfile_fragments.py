#!/usr/bin/env python3

"""
This script is inspired by the AIPCC `replace-markers.sh` script, invoked from `make regen`
  https://gitlab.com/redhat/rhel-ai/core/base-images/app/-/blob/main/containerfiles/replace-markers.sh

The original AIPCC version uses the `ed` command to replace everything between
 `### BEGIN <filename>` and `### END <filename>` with the content of the <filename>.

This script currently has the data inline, but this can be easily changed.
We could also support files, or maybe even `### BEGIN funcname("param1", "param2")` that would
 run Python function `funcname` and paste in the return value.
"""

from __future__ import annotations

import re
import textwrap
from typing import TYPE_CHECKING

import ntb

if TYPE_CHECKING:
    import pathlib

    from pyfakefs.fake_filesystem import FakeFilesystem

UV_VERSION_PREFIX = "UV version"
UV_REQUIREMENT_RE = re.compile(r"^uv==([^\\\s;]+)")
REQUIREMENTS_FORMAT = "requirements.{}.txt"

# restricting to the relevant directories significantly speeds up the processing
docker_directories = (
    ntb.ROOT_DIR / "base-images",
    ntb.ROOT_DIR / "jupyter",
    ntb.ROOT_DIR / "codeserver",
    ntb.ROOT_DIR / "codeserver-baseline",
    ntb.ROOT_DIR / "codeserver-minimal",
    ntb.ROOT_DIR / "runtimes",
)


def uv_version_from_requirements(requirements: pathlib.Path) -> str:
    """Return the pinned ``uv`` version from a hashed requirements file."""
    versions: set[str] = set()
    with open(requirements, "rt") as fp:
        for line in fp:
            match = UV_REQUIREMENT_RE.match(line.strip())
            if match:
                versions.add(match.group(1))
    if not versions:
        raise ValueError(f"No uv== pin found in {requirements}")
    if len(versions) > 1:
        raise ValueError(f"Conflicting uv pins in {requirements}: {sorted(versions)}")
    return next(iter(versions))


def uv_version_replacement(dockerfile: pathlib.Path) -> dict[str, str]:
    """Fill ``ARG UV_VERSION`` from the Dockerfile's matching requirements file."""
    begin = f"### BEGIN {UV_VERSION_PREFIX}"
    with open(dockerfile, "rt") as fp:
        has_marker = any(line.rstrip() == begin for line in fp)
    if not has_marker:
        return {}
    flavor = dockerfile.name.rsplit(".", 1)[-1]
    requirements = dockerfile.parent / REQUIREMENTS_FORMAT.format(flavor)
    if not requirements.is_file():
        raise ValueError(f"{dockerfile} has '{begin}' but {requirements} is missing")
    version = uv_version_from_requirements(requirements)
    return {UV_VERSION_PREFIX: f"ARG UV_VERSION={version}\n"}


def sanity_check(dockerfile: pathlib.Path, replacements: dict[str, str]):
    """Sanity check that we don't have any unexpected `### BEGIN`s and `### END`s"""
    begin = "#" * 3 + " BEGIN"
    end = "#" * 3 + " END"
    with open(dockerfile, "rt") as fp:
        for line_no, line in enumerate(fp, start=1):
            for prefix in (begin, end):
                if line.rstrip().startswith(prefix):
                    suffix = line[len(prefix) + 1 :].rstrip()
                    if suffix not in replacements:
                        raise ValueError(
                            f"Expected replacement for '{prefix} {suffix}' not found in {dockerfile}:{line_no}"
                        )


def main():
    subscription_manager_register_refresh = textwrap.dedent(r"""
        RUN /bin/bash <<'EOF'
        # If we have a Red Hat subscription prepared, refresh it
        set -Eeuxo pipefail
        if command -v subscription-manager &> /dev/null; then
          subscription-manager identity &>/dev/null && subscription-manager refresh || echo "No identity, skipping refresh."
        fi
        EOF
    """)

    replacements = {
        "AIPCC pip and uv config files": textwrap.dedent(r'''
            ARG INDEX_URL
            ENV PIP_INDEX_URL=${INDEX_URL}
            ENV UV_INDEX_URL=${INDEX_URL}
            COPY --chmod=664 --chown=1001:0 base-images/utils/pip.conf.in /opt/app-root/pip.conf
            COPY --chmod=664 --chown=1001:0 base-images/utils/uv.toml.in /opt/app-root/uv.toml
            RUN /bin/bash <<'EOF'
            set -Eeuxo pipefail
            if [ -z "${INDEX_URL}" ]; then
              echo "ERROR: INDEX_URL build arg is required" >&2
              exit 1
            fi
            sed -i "s|@INDEX_URL@|${INDEX_URL}|g" /opt/app-root/pip.conf
            sed -i "s|@INDEX_URL@|${INDEX_URL}|g" /opt/app-root/uv.toml
            EOF

            # Python and virtual env settings
            ENV VIRTUAL_ENV=${APP_ROOT} \
                PIP_CONFIG_FILE=/opt/app-root/pip.conf \
                UV_CONFIG_FILE=/opt/app-root/uv.toml \
                PIP_NO_CACHE_DIR=off \
                UV_NO_CACHE=true \
                PIP_DISABLE_PIP_VERSION_CHECK=1 \
                PYTHONUNBUFFERED=1 \
                PYTHONIOENCODING=utf-8 \
                LANG=en_US.UTF-8 \
                LC_ALL=en_US.UTF-8 \
                PS1="(app-root) \w\$ "'''),
        "PyPI pip and uv index": textwrap.dedent(r"""
            ENV PIP_INDEX_URL=https://pypi.org/simple
            ENV UV_INDEX_URL=https://pypi.org/simple
            ENV UV_DEFAULT_INDEX=https://pypi.org/simple
            RUN /bin/bash <<'EOF'
            set -Eeuxo pipefail
            if [ -f /opt/app-root/pip.conf ]; then
              sed -i 's|^index-url = .*|index-url = https://pypi.org/simple|' /opt/app-root/pip.conf
            fi
            if [ -f /opt/app-root/uv.toml ]; then
              sed -i 's|^index-url = .*|index-url = "https://pypi.org/simple"|' /opt/app-root/uv.toml
            fi
            EOF"""),
        "Subscribe with subscription manager": textwrap.dedent(subscription_manager_register_refresh),
        "upgrade first to avoid fixable vulnerabilities": textwrap.dedent(
            ntb.process_template_with_indents(t"""
            {subscription_manager_register_refresh}
            RUN --mount=type=bind,source=base-images/utils,target=/utils,ro \
                /utils/dnf-helper.sh upgrade

        """)
        ),
        "Install the oc client": textwrap.dedent(r"""
            RUN /bin/bash <<'EOF'
            set -Eeuxo pipefail
            curl -L https://mirror.openshift.com/pub/openshift-v4/$(uname -m)/clients/ocp/stable/openshift-client-linux.tar.gz \
                -o /tmp/openshift-client-linux.tar.gz
            tar -xzvf /tmp/openshift-client-linux.tar.gz oc
            rm -f /tmp/openshift-client-linux.tar.gz
            EOF

        """),
        "Dependencies for PDF export": textwrap.dedent(r"""
            RUN ./utils/install_pdf_deps.sh
        """),
        "mongocli-builder stage": textwrap.dedent(r"""
            ######################################################
            # mongocli-builder (build stage only, not published) #
            ######################################################
            FROM registry.access.redhat.com/ubi9/go-toolset:1.26.7-1789040808@sha256:685ccca486cc2c82b0818d835abecb1aed7a396e76ba416cfc47c28067f5d365 AS mongocli-builder

            ARG MONGOCLI_VERSION=2.0.4

            WORKDIR /tmp/
            RUN /bin/bash <<'EOF'
            set -Eeuxo pipefail
            curl -Lo mongodb-cli-mongocli-v${MONGOCLI_VERSION}.zip https://github.com/mongodb/mongodb-cli/archive/refs/tags/mongocli/v${MONGOCLI_VERSION}.zip
            unzip ./mongodb-cli-mongocli-v${MONGOCLI_VERSION}.zip
            cd ./mongodb-cli-mongocli-v${MONGOCLI_VERSION}/
            CGO_ENABLED=1 GOOS=linux go build -a -tags strictfipsruntime -o /tmp/mongocli ./cmd/mongocli/
            EOF
        """),
        "mongocli-builder stage with s390x support": textwrap.dedent(r"""
            ######################################################
            # mongocli-builder (build stage only, not published) #
            ######################################################
            FROM registry.access.redhat.com/ubi9/go-toolset:1.26.7-1789040808@sha256:685ccca486cc2c82b0818d835abecb1aed7a396e76ba416cfc47c28067f5d365 AS mongocli-builder

            ARG MONGOCLI_VERSION=2.0.4

            WORKDIR /tmp/

            ARG TARGETARCH

            # Keep s390x special-case from original (create dummy binary) but
            # include explicit curl/unzip steps from the delta for non-s390x.
            RUN /bin/bash <<'EOF'
            set -Eeuxo pipefail
            arch="${TARGETARCH:-$(uname -m)}"
            arch=$(echo "$arch" | cut -d- -f1)
            if [ "$arch" = "s390x" ]; then
                echo "Skipping mongocli build for ${arch}, creating dummy binary"
                mkdir -p /tmp && printf '#!/bin/sh\necho "mongocli not supported on s390x"\n' > /tmp/mongocli
                chmod +x /tmp/mongocli
            else
                echo "Building mongocli for ${arch}"
                curl -Lo mongodb-cli-mongocli-v${MONGOCLI_VERSION}.zip https://github.com/mongodb/mongodb-cli/archive/refs/tags/mongocli/v${MONGOCLI_VERSION}.zip
                unzip ./mongodb-cli-mongocli-v${MONGOCLI_VERSION}.zip
                cd ./mongodb-cli-mongocli-v${MONGOCLI_VERSION}/
                CGO_ENABLED=1 GOOS=linux GOARCH=${arch} GO111MODULE=on go build -a -tags strictfipsruntime -o /tmp/mongocli ./cmd/mongocli/
            fi
            EOF
        """),
        "Copy mongocli from builder": textwrap.dedent(r"""
            # Copy dynamically-linked mongocli built in earlier build stage
            COPY --from=mongocli-builder /tmp/mongocli /opt/app-root/bin/"""),
        "Install software and packages": textwrap.dedent(r"""
            echo "Installing software and packages"
            # Install Python packages from lockfile with hash verification
            # All dependencies are explicitly listed in pylock.toml (--no-deps)
            UV_NO_CACHE=true UV_LINK_MODE=copy UV_PREVIEW_FEATURES=pylock uv pip install \
                --strict --no-deps --no-config --no-progress \
                --require-hashes --compile-bytecode --index-strategy=unsafe-best-match \
                --requirements=./pylock.toml"""),
    }

    for docker_dir in docker_directories:
        for dockerfile in docker_dir.glob("**/Dockerfile*"):
            if not dockerfile.is_file():
                continue
            if dockerfile.is_relative_to(ntb.ROOT_DIR / "examples"):
                continue

            replacements_for_file = {**replacements, **uv_version_replacement(dockerfile)}
            sanity_check(dockerfile, replacements_for_file)

            for prefix, contents in replacements_for_file.items():
                ntb.blockinfile(
                    filename=dockerfile,
                    contents=contents,
                    prefix=prefix,
                )


if __name__ == "__main__":
    main()


class TestMain:
    def test_dry_run(self, fs: FakeFilesystem):
        for docker_dir in docker_directories:
            fs.add_real_directory(source_path=docker_dir, read_only=False)
        main()
