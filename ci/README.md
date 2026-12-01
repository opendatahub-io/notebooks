# ci/ — Continuous Integration utilities

This directory contains Python scripts used by GitHub Actions workflows and the Makefile build system.

## Key modules

- `cached-builds/` — Logic for determining which images need rebuilding based on changed files
  - `gha_pr_changed_files.py` — Detects changed files in PRs to skip unchanged image builds
  - `gen_gha_matrix_jobs.py` — Generates GitHub Actions matrix job configurations
  - `makefile_helper.py` — Wraps `make` dry-run to extract build variables
  - `konflux_generate_component_*.py` — Generates Konflux/Tekton pipeline definitions
- `check-software-versions.py` — Validates package versions inside built images against expectations
- `check-rhoai-dih-digests.py` — Fails when RHOAI keeper (`jupyter-universal`, `codeserver-minimal`) or
  retiring-stub digests in `manifests/rhoai/base/params.env` are pre-GA (not on `registry.redhat.io`) or
  missing from the [Disconnected Install Helper](https://github.com/red-hat-data-services/rhoai-disconnected-install-helper);
  run by `check-params-env.sh` for `PRODUCT=rhoai`, skipped on EA (`rhoai-X.Y-ea.N`) branches
- `validate_json.py` — Validates JSON files across the repository
- `package_versions.py` — Parses and compares Python package version specifications
