# codeserver-minimal/ubi9-python-3.12

Minimal code-server (VS Code in the browser) image with Python 3.12, built for
Open Data Hub and OpenShift AI workbenches. This variant keeps the shared
code-server runtime, debugging, Jupyter kernel, and OpenShift tooling, but does
not add the data-science package collection. The Kubeflow Trainer SDK is
preinstalled; version ownership and bumps are in
[Kubeflow Trainer SDK](../../docs/kubeflow-sdk.md).

## Code-server version

| Component | Version |
|-----------|---------|
| code-server | **v4.122.1** (submodule `prefetch-input/code-server`) |
| VS Code | **1.122.1** |
| Node.js (RPM) | **22.22.0** (`nodejs:22` module) |

Hermetic-build customizations live in **`prefetch-input/patches/code-server-v4.122.1/`**
(overlay copied over the submodule at build time). See that directory's
[`README.md`](prefetch-input/patches/code-server-v4.122.1/README.md) for the full
list of overrides, what gets overwritten vs. preserved from older releases, and
how to regenerate lockfiles when bumping code-server again.

User-facing VS Code extensions (Python, Jupyter) and built-in build `.vsix` files
are documented in [`../Extensions.md`](../Extensions.md).

## Hermetic build overview

Every dependency (RPMs, npm packages, Python wheels, generic tarballs) is
prefetched ahead of time and served from a local `cachi2/` directory. No
network access is needed during the image build itself.

There are three ways to build this image:

| Environment | Prefetch method | Build command |
|---|---|---|
| **Local (laptop)** | `prefetch-all.sh` | `make codeserver-minimal-ubi9-python-3.12` |
| **GitHub Actions** | Automatic (workflow step) | Push to PR — CI runs automatically |
| **Konflux** | Tekton `prefetch-dependencies` task | Managed by pipeline |

---

## Building locally

### Prerequisites

| Tool | Purpose |
|------|---------|
| GNU Make 4.0+ (`gmake` on macOS) | Runs the build pipeline |
| `podman` (or `docker`) | Container build engine |
| Repo `.venv` (`uv sync`) | Runs prefetch scripts (`pyyaml`, `packaging`, `uv`) |
| `wget`, `jq`, `hermeto` | Downloads artifacts, npm tarballs, RPMs |
| `yq` | Optional; npm prefetch step |

Set **`RELEASE_PYTHON_VERSION=3.12`** and **`BUILD_ARCH`** when running
`prefetch-all.sh` locally. GHA sets these automatically; without them, pip
prefetch can skip wheels the image still needs at build time. See
[lockfile generators — Local development](../../scripts/lockfile-generators/README.md#local-development).

### Step 1 — Initialize git submodules

The code-server source is vendored as a git submodule:

```bash
git submodule update --init --recursive
```

### Step 2 — Prefetch all dependencies

Run from the **repository root**:

```bash
uv sync
source .venv/bin/activate

# Optional: clear pip cache when switching arch or fixing a bad prefetch
# rm -rf cachi2/output/deps/pip

# Upstream ODH (default) — BUILD_ARCH must match the platform you will build
RELEASE_PYTHON_VERSION=3.12 BUILD_ARCH=linux/arm64 \
  ./scripts/lockfile-generators/prefetch-all.sh \
    --component-dir codeserver-minimal/ubi9-python-3.12

# Downstream RHDS:
RELEASE_PYTHON_VERSION=3.12 BUILD_ARCH=linux/arm64 \
  ./scripts/lockfile-generators/prefetch-all.sh \
    --component-dir codeserver-minimal/ubi9-python-3.12 --rhds \
    --activation-key my-key --org my-org
```

This single command orchestrates all five lockfile generators:
1. Generic artifacts (GPG keys, node headers, oc client, VS Code extensions)
2. Pip wheels (`uv`, `micropipenv`, `debugpy`, `ipykernel`, `jupyter`,
   `notebook`, `ripgrep`, and their transitive dependencies via the RH index)
3. NPM packages (code-server + VS Code extensions)
4. RPMs (gcc, nodejs, nginx, openblas, etc. via Hermeto)
5. Go modules (go.mod/go.sum via Hermeto; used by images that build Go binaries)

Lockfiles are organized into variant subdirectories under `prefetch-input/`:

```text
prefetch-input/
├── repos/           # shared DNF repo definitions (ubi, centos, epel, rhsm-pulp)
├── odh/             # upstream lockfiles (UBI + CentOS Stream repos)
│   ├── rpms.in.yaml           # references ../repos/*.repo
│   ├── rpms.lock.yaml
│   ├── artifacts.in.yaml
│   └── artifacts.lock.yaml
├── rhds/            # downstream lockfiles (RHEL subscription repos)
│   ├── rpms.in.yaml           # references ../repos/*.repo + /etc/yum.repos.d/redhat.repo
│   └── artifacts.in.yaml
├── code-server/     # git submodule (shared)
└── patches/         # patch files (shared)
```

After running, dependencies are in:

```text
cachi2/output/deps/
├── generic/    # GPG keys, VS Code .vsix extensions (ripgrep from pip, oc from RPM)
├── rpm/        # RPM packages + repodata/ (includes openshift-clients)
├── npm/        # npm tarballs
└── pip/        # Python wheels (RHOAI index: ripgrep, uv, micropipenv, etc.)
```

> **Tip:** You only need to re-run this when inputs change (e.g. after editing
> `pyproject.toml`, `rpms.in.yaml`, or `artifacts.in.yaml`). The downloaded
> files in `cachi2/` can be reused across builds.

This image currently ships the CPU flavor only.

Verify prefetch before building (example checks):

```bash
ls cachi2/output/deps/pip/ripgrep*         # skipped when RELEASE_PYTHON_VERSION is wrong
ls cachi2/output/deps/rpm/aarch64/repos.d/
```

### Step 3 — Build the image

The Makefile auto-detects `cachi2/output/` and adds the volume mount
automatically:

```bash
# On macOS, use gmake (GNU Make 4.0+)
gmake codeserver-minimal-ubi9-python-3.12 \
    BUILD_ARCH=linux/arm64 \
    PUSH_IMAGES=no
```

| Variable | Default | Description |
|---|---|---|
| `BUILD_ARCH` | `linux/amd64` | Target platform (`linux/amd64`, `linux/arm64`, etc.) — must match prefetch |
| `RELEASE_PYTHON_VERSION` | `3.12` | Image Python (Makefile target name); set when **prefetching** for pip markers |
| `PUSH_IMAGES` | `yes` | Set to `no` to skip pushing to registry |
| `CONTAINER_BUILD_CACHE_ARGS` | `--no-cache` | Pass `""` to enable layer caching |

The Makefile evaluates each target independently: if the target directory has
a `prefetch-input/` subdirectory AND `cachi2/output/` exists, it injects
`--volume .../cachi2/output:/prefetch/output:Z`. Other (non-hermetic) image
targets are completely unaffected.

### Alternative: manual podman build

If you prefer to run `podman build` directly instead of `make`:

```bash
podman build \
    -f codeserver-minimal/ubi9-python-3.12/Dockerfile.konflux.cpu \
    --platform linux/amd64 \
    -t codeserver-test \
    --build-arg BASE_IMAGE=quay.io/opendatahub/odh-base-image-cpu-py312-c9s:latest \
    --build-arg PYLOCK_FLAVOR=cpu \
    -v "$(realpath ./cachi2/output)":/prefetch/output:z \
    -v "$(realpath ./cachi2/output/deps/rpm/x86_64/repos.d)":/etc/yum.repos.d/:z \
    .
```

#### Build arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `BASE_IMAGE` | Yes | Base image to build from (e.g. `quay.io/opendatahub/odh-base-image-cpu-py312-c9s:latest`) |
| `PYLOCK_FLAVOR` | Yes | Python lockfile flavor (`cpu` or `cuda`). Selects `uv.lock.d/pylock.<flavor>.toml` |

---

## Building on GitHub Actions

The CI workflow (`.github/workflows/build-notebooks-TEMPLATE.yaml`) handles
hermetic builds automatically for codeserver targets:

1. A **"Prefetch hermetic build dependencies"** step runs before the build.
   It resolves `COMPONENT_DIR` and `DOCKERFILE` via
   `get_build_directory` and `get_build_dockerfile`, installs `pyyaml` and
   `uv`, and executes `prefetch-all.sh`.
2. The **"Build"** step runs `make codeserver-minimal-ubi9-python-3.12` as usual.
   The Makefile auto-detects the `cachi2/output/` directory created in step 1
   and injects the volume mount.

This is transparent — no special CI configuration is needed beyond the
workflow template. Targets without a `prefetch-input/` directory skip the
prefetch step entirely.

### How it works

The step does **not** derive the component directory from the target name by
string-splitting (an earlier version of the workflow used
`sed 's|-|/|'`, which broke for targets like `codeserver-baseline-...`).
Instead, the Makefile is the single source of truth: each image target emits a
machine-parsed line (`#*# Image build directory: <dir> #(MACHINE-PARSED LINE)#*#`),
and the step resolves `COMPONENT_DIR` and `DOCKERFILE` from it via
`ci/cached-builds/gha_pr_changed_files.py` (`get_build_directory` /
`get_build_dockerfile`). If the target cannot be resolved, the step fails the
build instead of silently skipping.

Hermetic builds are detected from the resolved files: the step runs
`prefetch-all.sh --component-dir <dir> --flavor <flavor>` when the component
ships a `prefetch-input/` directory (the flavor comes from the Dockerfile
suffix, defaulting to `cpu`), and fails the build when a subscription
(`inputs.subscription: true`) build is missing its `prefetch-input/rhds/`
variant. Targets without a `prefetch-input/` directory are unaffected.

The full step is defined in
[`.github/workflows/build-notebooks-TEMPLATE.yaml`](../../.github/workflows/build-notebooks-TEMPLATE.yaml)
(search for "Prefetch hermetic build dependencies"); treat that workflow as the
single source of truth rather than copying its YAML.

### ARM64 note

On arm64 GHA runners, `prefetch-all.sh` skips lockfile regeneration for RPMs
(which requires an x86_64 container) and downloads directly from the committed
`rpms.lock.yaml` using Hermeto. This avoids needing QEMU for cross-architecture
container builds.

---

## Building on Konflux

In the downstream Konflux environment, hermetic builds use a different
mechanism:

1. The Tekton PipelineRun (`.tekton/odh-workbench-codeserver-*-pull-request.yaml` and `-push.yaml`)
   defines `prefetch-input` entries that tell [cachi2](https://github.com/containerbuildsystem/cachi2)
   which lockfiles to process.
2. The `prefetch-dependencies` Tekton task runs before the build, downloading
   all dependencies into `/prefetch/output/deps/`.
3. The build uses `Dockerfile.konflux.cpu`, which is tailored for hermetic
   Konflux and local prefetch builds.
4. Konflux injects cachi2 repos automatically and manages network isolation
   at the pipeline level.
5. **Resource limits:** The codeserver PipelineRuns set `taskRunSpecs` for the
   `build-images` task (8 CPU, 32Gi memory) so the post-build rsync step
   (which transfers the large image from the remote builder) does not OOM or
   drop the connection. See [docs/konflux.md](../../docs/konflux.md).

Developers do not need to run `prefetch-all.sh` for Konflux builds — the
pipeline handles everything. The lockfiles (`rpms.lock.yaml`,
`artifacts.lock.yaml`, `requirements.cpu.txt`, `package-lock.json`) must be
committed and up-to-date.

### Tekton prefetch-input structure

```yaml
# .tekton/odh-workbench-codeserver-...-pull-request.yaml (abbreviated)
- name: prefetch-input
  value:
  - path: codeserver-minimal/ubi9-python-3.12/prefetch-input/odh   # use 'rhds' for downstream
    type: rpm
  - path: codeserver-minimal/ubi9-python-3.12/prefetch-input/odh
    type: generic
  - path: codeserver-minimal/ubi9-python-3.12
    type: pip
    requirements_files: ["requirements.cpu.txt"]
  - path: codeserver-minimal/ubi9-python-3.12/prefetch-input/code-server/lib/vscode/extensions
    type: npm
  # ... more npm entries ...
```

---

## Why the `cachi2` volume mount?

The `-v $(realpath ./cachi2):/prefetch:z` flag (added automatically by the
Makefile, or manually for direct `podman build`) is the key to making hermetic
builds work locally.

**In production (Konflux/Tekton):** The CI pipeline runs a `prefetch-dependencies`
task before the build. This task uses [cachi2](https://github.com/containerbuildsystem/cachi2)
to download every dependency listed in the lockfiles and injects them into the
build environment at `/prefetch/output/deps/`. The build steps never touch the
network — all `dnf install`, `npm ci --offline`, and `uv pip install --no-index`
commands read exclusively from that directory.

**Locally:** There is no Konflux pipeline, so you simulate the same setup by
volume-mounting the `./cachi2` directory (populated by `prefetch-all.sh`) into
the container at `/prefetch`. This gives the Dockerfile the same
`/prefetch/output/deps/` tree it expects:

| Path inside container | Contents |
|-----------------------|----------|
| `/prefetch/output/deps/rpm/` | All RPM packages plus `repodata/` metadata. The Dockerfile points dnf at this directory as a local repo |
| `/prefetch/output/deps/pip/` | Python wheels prefetched from the RHOAI index. Installed with `uv pip install --no-index --find-links /prefetch/output/deps/pip` |
| `/prefetch/output/deps/npm/` | npm tarballs. `package-lock.json` resolved URLs are rewritten to `file:///prefetch/output/deps/npm/` so `npm ci --offline` finds them |
| `/prefetch/output/deps/generic/` | GPG keys, VS Code .vsix extensions. Ripgrep comes from the RHOAI Python wheel in deps/pip; the oc client is installed via the openshift-clients RPM (deps/rpm). Node headers from nodejs-devel RPM; Electron download skipped. |

The `:z` suffix is a SELinux relabel flag for podman — it allows the container
process to read the bind-mounted directory on SELinux-enabled hosts (Fedora,
RHEL). On macOS or systems without SELinux you can omit it.

## How repo injection works

Repos are injected by the **infrastructure**, not by the Dockerfile:

- **Local/GHA**: The Makefile volume-mounts `cachi2/output/deps/rpm/{arch}/repos.d/`
  at `/etc/yum.repos.d/`, overlaying the base image's default repos.
- **Konflux**: The `buildah-oci-ta` task volume-mounts `YUM_REPOS_D_FETCHED`
  at `/etc/yum.repos.d/` in the same way.

Both environments replace the base image's default repos with hermeto-generated
repos. These repos include module metadata (`modules.yaml`) because
`rpms.in.yaml` declares `moduleEnable: [nodejs:22]`. The Dockerfile then runs
`dnf module enable nodejs:22 -y` in each stage that installs nodejs packages.

---

## Running the image locally

After building (e.g. `make codeserver-minimal-ubi9-python-3.12` or `podman build ...`), run the
image with Podman and open code-server in your browser:

```bash
podman run -d --name codeserver -p 8888:8888 <your-image-name>:latest
```

Then open **http://localhost:8888/codeserver/**. Nginx listens on 8888 and proxies to
code-server on 8787.

To bind a local directory as the workspace (e.g. for development):

```bash
podman run -d --name codeserver \
  -p 8888:8888 \
  -v /path/to/your/workspace:/opt/app-root/src:Z \
  <your-image-name>:latest
```

Use `:Z` on Fedora/RHEL for SELinux; omit on macOS. Stop with `podman stop codeserver`
and remove with `podman rm codeserver`.

---

## Copilot: optional strip + bring-your-own (BYO)

By default the image **ships** proprietary GitHub Copilot and Claude agent SDK
binaries compiled during the hermetic build (`STRIP_COPILOT_PROPRIETARY=false`).
AI chat surfaces stay **enabled** (`chat.disableAIFeatures: false`) for Device Code
auth validation (RHAIENG-6400).

Set **`STRIP_COPILOT_PROPRIETARY=true`** at build time (Docker `--build-arg` or
`build-args/*.conf`) to remove proprietary Copilot artifacts via
`strip-copilot-proprietary.sh` before the image is assembled. That mode also:

- disables AI chat by default (`chat.disableAIFeatures: true`)
- opens workspace `README.md` on startup with BYO instructions
- prints a terminal hint until `install-byo-copilot.sh` has been run

Runtime behavior follows the build-time flag via `ENV STRIP_COPILOT_PROPRIETARY`.

### Verify stripped build

```bash
chmod +x codeserver-minimal/ubi9-python-3.12/scripts/verify-no-copilot.sh
./codeserver-minimal/ubi9-python-3.12/scripts/verify-no-copilot.sh \
  quay.io/opendatahub/workbench-images:codeserver-ubi9-python-3.12-3.6_$(date +%Y%m%d)
```

Build with stripping enabled, for example:

```bash
STRIP_COPILOT_PROPRIETARY=true make -C codeserver-minimal/ubi9-python-3.12 ...
```

### Run locally

```bash
podman run -d --name codeserver -p 8888:8888 <image-tag>
# Open http://localhost:8888/codeserver/
```

### Enable Copilot on stripped images (user BYO — your license, not redistributed)

When `STRIP_COPILOT_PROPRIETARY=true`, the workbench opens `README.md` on first
launch with these instructions. Opening a **terminal** also prints a short hint
until `install-byo-copilot.sh` has been run.

Inside the workbench terminal (or via `podman exec`):

```bash
install-byo-copilot.sh
podman restart codeserver   # from host — gallery config loads at startup
```

Then reload the browser, sign in to GitHub, and use Copilot with your subscription.

**Important:** run `install-byo-copilot.sh` **before** signing in. If you already
signed in and see *"extension cannot be installed because it was not found"*, run the
script, restart the workbench, and retry setup.

Options: `install-byo-copilot.sh --help`, `--offline` for air-gapped VSIX sideload.

---

## Runtime and container tests

- **PYTHONPATH:** The image sets `ENV PYTHONPATH=/opt/app-root/lib/python3.12/site-packages` so that the app Python interpreter and runtime-installed packages (e.g. `pip install mysql-connector-python`) are found. See [docs/mysql-test-failure-analysis.md](docs/mysql-test-failure-analysis.md) for details.
- **Image metadata in CI:** On GitHub Actions, container tests run against rootful Podman. Image labels can be returned in `ContainerConfig` instead of `Config`; the test suite reads from both so code-server detection and the MySQL connection test work in CI. See [tests/containers/docs/github-vs-local-image-metadata.md](../../tests/containers/docs/github-vs-local-image-metadata.md).
