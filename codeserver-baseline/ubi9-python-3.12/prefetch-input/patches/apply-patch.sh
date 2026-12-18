#!/bin/bash
set -euxo pipefail

##############################################################################
# This script is expected to be run as `root`                                #
# It applies patches and offline fixes to the prefetched code-server source  #
# for all supported architectures (amd64, arm64, ppc64le, s390x).            #
##############################################################################


# Mapping of `uname -m` values to equivalent GOARCH values
declare -A UNAME_TO_GOARCH
UNAME_TO_GOARCH["x86_64"]="amd64"
UNAME_TO_GOARCH["aarch64"]="arm64"
UNAME_TO_GOARCH["ppc64le"]="ppc64le"
UNAME_TO_GOARCH["s390x"]="s390x"

ARCH="${UNAME_TO_GOARCH[$(uname -m)]}"

if [[ "$ARCH" == "amd64" || "$ARCH" == "arm64" || "$ARCH" == "ppc64le" || "$ARCH" == "s390x" ]]; then
    # starting with node-22, c++20 is required (gcc-toolset-14 installed from prefetched RPMs)
    . /opt/rh/gcc-toolset-14/enable

    # [HERMETIC] CODESERVER_SOURCE_PREFETCH is set by Dockerfile ENV (points to prefetched code-server source).
    cd "${CODESERVER_SOURCE_PREFETCH}"

    # ppc64le/s390x: Disable @vscode/vsce-sign's postinstall script.
    #
    # WHAT IS @vscode/vsce-sign?
    #   It is a dependency of @vscode/vsce (the VS Code Extension CLI tool, used to
    #   package/publish/sign .vsix extension files).  Its postinstall script downloads
    #   a platform-specific native binary (bin/vsce-sign) that performs cryptographic
    #   signing and verification of VS Code extension packages.
    #
    # WHY DOES IT FAIL?
    #   The postinstall script only supports: linux-x64, linux-arm64, linux-arm,
    #   darwin-x64, darwin-arm64, win32-x64, win32-arm64, alpine-x64, alpine-arm64.
    #   On ppc64le/s390x, process.arch returns "ppc64"/"s390x" which the script does
    #   not recognise, so it throws:
    #     "The current platform (linux) and architecture (ppc64) is not supported."
    #   Microsoft has no plans to add ppc64le/s390x support (see github.com/microsoft/
    #   vscode-vsce/issues/1105, closed as "not planned").
    #
    # WHY IS IT SAFE TO REMOVE?
    #   @vscode/vsce-sign provides zero functionality to code-server:
    #
    #   1. Build time — @vscode/vsce is a devDependency in lib/vscode/build/package.json.
    #      code-server builds the VS Code Remote Extension Host (gulpfile.reh.js), which
    #      has zero references to vsce-sign.  The only reference is in gulpfile.vscode.js
    #      (desktop ASAR packaging), which code-server does not use.
    #
    #   2. Runtime — VS Code's extensionSignatureVerificationService.ts does import
    #      @vscode/vsce-sign at runtime for extension signature verification, BUT:
    #      a) code-server already applies patches/signature-verification.diff which
    #         hard-codes verifySignature=false, so the verify() path is never reached.
    #      b) Even without the patch, the code has graceful fallback: if the module
    #         fails to load, it logs a warning and skips verification (returns undefined).
    #
    #   3. External validation — b-data.ch (gitlab.b-data.ch/coder/code-server-builder)
    #      successfully builds and ships code-server on ppc64le/s390x by completely
    #      removing @vscode/vsce-sign: they downgrade @vscode/vsce from 3.6.1 to 2.20.1
    #      (which has no vsce-sign dependency at all).  They also apply an identical
    #      signature-verification.diff patch.  See:
    #        https://gitlab.b-data.ch/coder/code-server-builder (patches/4.105.0.patch)
    #        https://gitlab.b-data.ch/coder/code-server (patches/signature-verification.diff)
    #
    # HOW THE FIX WORKS:
    #   1. Patch the cached tarball: remove "postinstall" from its package.json so the
    #      download-binary script never runs.
    #   2. Patch the lockfile: set hasInstallScript=false (tells npm to skip lifecycle
    #      scripts) and remove the integrity hash (so npm accepts the modified tarball).
    #   Both steps are belt-and-suspenders — the lockfile flag alone is sufficient per
    #   npm documentation (see github.com/npm/cli/issues/2606), but patching the tarball
    #   adds defence in depth.
    #
    # [RIPGREP] code-server ≥4.122 uses @vscode/ripgrep-universal (no postinstall
    # download). Static bins from that tarball fail FIPS check-payload; Dockerfile
    # replaces them with the AIPCC/RHOAI Python-wheel rg via replace-aipcc-ripgrep.sh
    # after npm ci / build:vscode / release (same AIPCC source as hermetic 4.112).
    # [AGENT-BROWSER] Removed upstream; no postinstall override required.

    if [[ "$ARCH" == "ppc64le" || "$ARCH" == "s390x" ]]; then
        # Neutralize vsce-sign meta tarballs only (vscode-vsce-sign-2.*.tgz), not
        # platform optionalDeps (*-linux-x64-*.tgz). 1.122 also vendors vsce-sign
        # via extensions/copilot (multiple 2.0.x versions).
        mapfile -t VSCE_TGZS < <(find /prefetch/output/deps/npm -maxdepth 1 -type f \
            -name 'vscode-vsce-sign-2.*.tgz' 2>/dev/null | sort)
        if [[ ${#VSCE_TGZS[@]} -eq 0 ]]; then
            echo "WARNING: vsce-sign tarball not found in /prefetch/output/deps/npm/"
            echo "  Searched: vscode-vsce-sign-[0-9]*.tgz"
            find /prefetch/output/deps/npm -name "*vsce*" -type f 2>/dev/null || true
        fi
        for VSCE_TGZ in "${VSCE_TGZS[@]}"; do
            echo "Patching vsce-sign: removing postinstall for ${ARCH} (${VSCE_TGZ})"
            tmpdir=$(mktemp -d)
            tar xzf "${VSCE_TGZ}" -C "$tmpdir"
            jq 'del(.scripts.postinstall)' "$tmpdir/package/package.json" \
                > /tmp/pkg-tmp.json && mv /tmp/pkg-tmp.json "$tmpdir/package/package.json"
            tar czf "${VSCE_TGZ}" -C "$tmpdir" package
            rm -rf "$tmpdir"
        done
        # Tell npm not to run vsce-sign's postinstall (hasInstallScript=false) and
        # strip integrity so npm accepts the modified tarball. Cover every lockfile
        # that vendors @vscode/vsce-sign (build + extensions/copilot in 1.122).
        while IFS= read -r -d '' lockfile; do
            if jq -e '.packages["node_modules/@vscode/vsce-sign"]' "$lockfile" >/dev/null 2>&1; then
                echo "Patching vsce-sign hasInstallScript=false in ${lockfile}"
                jq '
                    (.packages["node_modules/@vscode/vsce-sign"].hasInstallScript = false) |
                    del(.packages["node_modules/@vscode/vsce-sign"].integrity)
                ' "$lockfile" > /tmp/lock-tmp.json && mv /tmp/lock-tmp.json "$lockfile"
            fi
        done < <(find lib/vscode -name package-lock.json -print0 2>/dev/null)
    fi

    # apply code-server's own patches to VS Code source
    while IFS= read -r src_patch || [[ -n "$src_patch" ]]; do
        [[ -z "$src_patch" ]] && continue
        echo "patches/$src_patch"
        patch -p1 < "patches/$src_patch"
    done < patches/series
    npm cache clean --force

    # GitHub Actions runners (16GB RAM) need reduced build parallelism.
    # GHA_BUILD is passed from the Dockerfile ARG, set only in the GHA workflow.
    if [[ "${GHA_BUILD:-false}" == "true" ]]; then
        "${CODESERVER_SOURCE_CODE}/patches/tweak-gha.sh"
    fi
else
  echo "Unsupported architecture: $ARCH" >&2
  exit 1
fi
