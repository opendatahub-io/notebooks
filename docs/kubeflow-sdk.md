# Kubeflow Trainer SDK in the core workbenches

[RHAI-150499](https://redhat.atlassian.net/browse/RHAI-150499) preinstalls the Kubeflow
Trainer SDK in the three core Python 3.12 workbench images:

| Dashboard name | Image directory | Flavors |
| --- | --- | --- |
| Jupyter \| CPU \| Python 3.12 | `jupyter/universal/ubi9-python-3.12` | CPU |
| Jupyter \| CUDA \| Python 3.12 | `jupyter/universal/ubi9-python-3.12` | CUDA (same `pyproject.toml`) |
| Code Server \| CPU \| Python 3.12 | `codeserver-minimal/ubi9-python-3.12` | CPU |

Both products (ODH and RHOAI) install from the RH-index lock for that directory.
The dependency is the distribution `kubeflow`.

## Ownership

The **Kubeflow Trainer component owners** choose the SDK build that was tested with
the Trainer operator and the training runtimes shipped in a RHOAI release. They
publish that build on the AIPCC channels those images already resolve
(`cpu-torch2.13-el9.8` for the CPU images, `cuda13.0-torch2.13-el9.8` for the CUDA
image), including a wheel for every architecture in the image's
`tool.uv.required-environments`.

The **Notebooks team** records that exact version in this repository and rebuilds
the three images. Do not float the pin. A later index publish must not change the
SDK inside an image rebuild until Notebooks commits a new pin.

## Updating the pin

1. Take the validated requirement from the Trainer owners, for example
   `kubeflow==0.5.0+rhaiv.1`.
2. Set that same requirement in `[project].dependencies` of both `pyproject.toml`
   files above.
3. Refresh locks for those directories only:

   ```bash
   make refresh-lock-files DIR=jupyter/universal/ubi9-python-3.12
   make refresh-lock-files DIR=codeserver-minimal/ubi9-python-3.12
   ```

4. Set `Kubeflow` on the recommended ImageStream tag to the locked major.minor
   (`0.5` for `0.5.0+rhaiv.1`) in both `manifests/odh/base/` and
   `manifests/rhoai/base/` for:

   - `jupyter-universal-notebook-imagestream.yaml`
   - `jupyter-universal-gpu-notebook-imagestream.yaml`
   - `code-server-minimal-notebook-imagestream.yaml`

5. Update the expected version in:

   - `tests/test_main.py` (`_KUBEFLOW_SDK_REQUIREMENT` and `_KUBEFLOW_MANIFEST_VERSION`)
   - `tests/containers/workbenches/kubeflow_sdk_test.py` (`_KUBEFLOW_SDK_VERSION`)
   - `jupyter/universal/ubi9-python-3.12/test/test_notebook.ipynb` (`TestKubeflow`)

6. If the new wheel changes the `kubernetes`, `pydantic`, or `pydantic-core` pins,
   update `_UNIVERSAL_KUBEFLOW_DOWNGRADES` in `tests/test_pylock_downgrade.py`.
   That allowlist covers only the two universal Jupyter locks. A downgrade of
   those packages in any other image still fails.
7. Rebuild the three images. Konflux comment triggers are on the matching
   `.tekton/*-pull-request.yaml` files (`pipelinesascode.tekton.dev/on-comment`).

If lock generation cannot find a wheel for an architecture listed in
`required-environments` (Code-Server includes `ppc64le` and `s390x`), stop and
request that wheel from AIPCC. Do not drop the architecture from the image to
make the lock succeed.

`kubeflow==0.5.0+rhaiv.1` requires `kubernetes<36` and `pydantic==2.13.4`.
On the universal image that moves `kubernetes` from 37.0.3 to 35.0.0,
`pydantic` from 2.14.4 to 2.13.4, and `pydantic-core` from 2.50.5 to 2.46.4.
Those caps come from the SDK wheel, not from a floating resolve. The downgrade
guard allowlists those three versions on the universal locks only.

## Checks

- `tests/test_main.py` checks the exact `pyproject.toml` pin and the recommended
  ImageStream entry.
- `tests/containers/workbenches/kubeflow_sdk_test.py` imports `kubeflow`, checks
  the installed version, and builds a `TrainJobTemplate` with `CustomTrainer`.
  It runs only on the three images above. Other workbench images skip it.
  That is the documented training workflow without a cluster. Submitting the same
  template (`TrainerClient().train(**template)`) needs a cluster with the Trainer
  operator and is outside image CI.
- `jupyter/universal/ubi9-python-3.12/test/test_notebook.ipynb` repeats that check
  for the Jupyter images when the workbench notebook smoke runs.
