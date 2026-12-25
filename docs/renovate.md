# Renovate Bot Configuration

This repository uses [Renovate](https://docs.renovatebot.com/) for automated dependency updates, configured via `.github/renovate.json5`.

## Config file format

The config uses [JSON5](https://json5.org/) (`.json5` extension) to allow inline comments.
If both `.github/renovate.json` and `.github/renovate.json5` exist, Renovate ignores the `.json5` file.

## Enabled managers

| Manager | Purpose | Schedule |
|---------|---------|----------|
| `tekton` | Updates task digests in `.tekton/` pipeline definitions | After 5am on Saturday |
| `dockerfile` | Updates `FROM` statements in Dockerfiles | Before 5am |
| `custom.regex` | Tracks `BASE_IMAGE=` references in Konflux and ODH build-args files, and RHOAI 3.6/3.7 `params.env` pins | Default |
| `github-actions` | Updates and pins GitHub Actions references | Default |

### Custom regex manager: BASE_IMAGE tracking

Workbench and runtime images store their base image references in shell-variable syntax (`BASE_IMAGE=registry/repo:tag`) inside build-args files. The built-in `dockerfile` manager cannot parse these, so two `customManagers` entries with `customType: "regex"` handle them:

- Konflux files: `(jupyter|codeserver|runtimes)/.+/build-args/konflux\..+\.conf$`
- ODH files: `(jupyter|codeserver|runtimes)/.+/build-args/(cpu|cuda|rocm)\.conf$`

Konflux pins target **AIPCC channel base images** under `quay.io/aipcc/base-images/` (for example `cpu-torch2.13-el9.8`, `cuda13.0-torch2.13-el9.8`). Tags are **numeric publish IDs** (for example `1791476595`), optionally followed by `@sha256:…` in the conf file. Renovate’s custom regex versioning treats those IDs as **build** metadata so publish-ID bumps classify as patch-like updates on RHDS release branches.

Legacy RHAI semver tags remain supported in the same manager until all branches migrate:

| Tag shape | Example | Notes |
|-----------|---------|-------|
| Channel publish ID | `1791476595` | Primary model ([ADR 0016](architecture/decisions/0016-adopt-a-la-carte-content-delivery-for-aipcc-notebooks.md)) |
| Stable + timestamp | `3.6.0-1784563933` | Legacy `*-el9.8` / bundle repos |
| EA | `3.6.0-ea.2-1789501857` | Unstable; `ignoreUnstable` gating on upstream `main` |

ODH build-args use Docker versioning for tags such as `latest`, `v12.9`, or `v7.14`, but Renovate is configured for **digest-only** updates on `quay.io/opendatahub/` pins (one grouped PR on `main`). Changing the image tag is done via `versions_config.yml` and `gmake sync-build-args-from-versions`, not Renovate.

Changing the Konflux `versioningTemplate` requires updating `KONFLUX_AIPCC_VERSIONING_TEMPLATE` in `scripts/ci/validate_renovate_config.py` and its tag fixture tests.

### Custom regex manager: RHOAI `params.env` (3.6 and 3.7)

[manifests/rhoai/base/params.env](../manifests/rhoai/base/params.env) pins released workbench images for operator ImageStreams. Keys ending in `-ubi9-3-6` and `-ubi9-3-7` use **`tag@digest`** (for example `registry.redhat.io/rhoai/…:v3.6.0-1793421266@sha256:…`) so MintMaker can track z-stream rebuilds. The regex uses `(?m)` because Renovate matches the whole file. `packageName` is `registry.redhat.io/rhoai/…` (the registry lookup) and `depName` is the params key (the 3.6 / 3.7 group). Older keys (`-ubi9-3-5`, `-3-4`, `-2025-*`) stay digest-only and are not selected by this manager.

| Policy | Behavior |
|--------|----------|
| Versioning | `v3.x.y-<unix-build-id>` (optional leading `v`). The build segment classifies as patch-like |
| Stream caps | `3-6` keys accept only `v3.6.*-*`; `3-7` keys accept only `v3.7.*-*` |
| Blocked updates | Major/minor jumps, including on upstream `main`; digest-only drift when the tag is unchanged |
| Grouping | Two PRs per branch: **rhoai params.env 3.6** and **rhoai params.env 3.7** |

Backfill tags with `uv run python manifests/tools/backfill_rhoai_params_tags.py`. Before it writes a tag, it uses `skopeo inspect` to confirm that the exact tag exists on `registry.redhat.io` and resolves to the pinned digest. You therefore need registry credentials. If no tag can be confirmed, the line is left unchanged and the tool reports an error. This manager does not rewrite `commit.env`.

Refresh the matching `commit.env` keys (`…-ubi9-commit-3-6` and `…-ubi9-commit-3-7`) from those pins:

```bash
uv run scripts/update-commit-latest-env.py --variant rhoai-released
```

The command reads `manifests/rhoai/base/params.env`, inspects each 3.6 and 3.7 image by digest, and writes the first 7 characters of `vcs-ref`. If `registry.redhat.io` cannot be read, it retries the same digest on `quay.io/rhoai`. Other `commit.env` lines, including 3.5 and older, stay as they are. `commit-latest.env` is unchanged.

`.github/workflows/update-commit-latest-env.yaml` runs this command on an RHDS `rhoai-X.Y` dispatch, after the `commit-latest.env` refresh, and opens one pull request when either file changes.

The same 3.6 and 3.7 pins are copied into `rhoai-disconnected-images.yaml` on the 3.7 and 3.8 trains. See [rhoai-disconnected-sync.md](rhoai-disconnected-sync.md).

### Base image upgrade policy

| Branch / Repo | Major/minor upgrades | Patch/build upgrades |
|---------------|---------------------|---------------------|
| `main` on `opendatahub-io/notebooks` | Allowed | Allowed |
| `rhoai-2.25`, `rhoai-3.3`, `rhoai-3.4`, `rhoai-3.5`, `rhoai-3.6` on `red-hat-data-services/notebooks` | Blocked | Allowed |
| Other branches, including RHDS `main` | Blocked | Allowed |

Channel identity changes (for example adopting `cuda13.0-torch2.13` instead of `cuda13.0-torch2.12`) are **repository ref changes**, not tag bumps within the same image name; MintMaker will not move you to a new channel repo automatically—update `versions_config.yml` and konflux confs via the release tooling.

## Deprecated options and migrations

Key Renovate option renames to be aware of when editing the config:

| Deprecated | Replacement | Notes |
|------------|-------------|-------|
| `fileMatch` | `managerFilePatterns` | Patterns must be wrapped in `/pattern/` delimiters. Deprecated since Renovate v40.9.1 (May 2025). Applies to both built-in managers and `customManagers`. |
| `regexManagers` | `customManagers` | Renamed; `customType` field distinguishes manager types. |
| `lookupNameTemplate` | `packageNameTemplate` | Auto-migrated. |
| `versionScheme` | `versioning` | Auto-migrated. |
| `allowedPostUpgradeCommands` | `allowedCommands` | Auto-migrated. |
| `masterIssue` | `dependencyDashboard` | Auto-migrated. |

Options currently used by this repository and not part of the migration table above:
- `datasourceTemplate` (valid in `customManagers`)
- `versioningTemplate` (valid in `customManagers`)
- `customType` (valid in `customManagers`)

## Tekton task references

MintMaker handles Tekton task references from `quay.io/redhat-appstudio-tekton-catalog/` and `quay.io/konflux-ci/tekton-catalog/`. They are grouped into a single PR per branch (`branchPrefix: "konflux/references/"`). The self-hosted workflow excludes the `tekton` manager because MintMaker supplies server-side migration support for these updates.

For major/minor updates, the PR body includes a link to the task's `MIGRATION.md` file in the [build-definitions](https://github.com/redhat-appstudio/build-definitions) repository.

## MintMaker and self-hosted Renovate

MintMaker runs on `opendatahub-io/notebooks` `main` and on the supported RHDS release branches `rhoai-2.25`, `rhoai-3.3`, `rhoai-3.4`, `rhoai-3.5`, and `rhoai-3.6`. It is disabled on ODH non-main branches and on RHDS `main`, EA, and EOL branches. MintMaker uses `platformCommit: "enabled"` and creates branches with the `konflux/mintmaker/` prefix.

The repository also has a self-hosted workflow at `.github/workflows/renovate-self-hosted.yaml`. It runs daily at 05:00 UTC for the configured repositories and can be started manually with `workflow_dispatch`, including lookup, full, and extract dry-run modes. Self-hosted runs process Dockerfiles, custom regex managers, and GitHub Actions; Tekton is intentionally excluded because MintMaker handles it.

`fullsend-ai/fullsend` is excluded from the `github-actions` updates by a package rule. fullsend is upgraded by changing `github.fullsend_ref` in `repos.yaml` and running `fullsend repos install`, which rewrites the fullsend workflow files together; a pin-only bump leaves them on different versions.

`"forkProcessing": "enabled"` permits Renovate to process forks, but does not independently schedule or launch runs there. Actual execution is controlled by MintMaker's branch configuration or the self-hosted workflow.

Validate the repository-specific configuration with:

```bash
make validate-renovate-config
```

## References

- [Renovate configuration options](https://docs.renovatebot.com/configuration-options/)
- [Konflux MintMaker docs](https://konflux.pages.redhat.com/docs/users/mintmaker/user.html)
- [Upstream MintMaker config](https://github.com/konflux-ci/mintmaker/blob/main/config/renovate/renovate.json)
- [ADR 0016: À-la-carte AIPCC content delivery](architecture/decisions/0016-adopt-a-la-carte-content-delivery-for-aipcc-notebooks.md)
