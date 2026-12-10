from __future__ import annotations

import allure
import pytest

from tests.containers import base_image_test, conftest, docker_utils

# RHAI-150499. Same pin as the core workbench pyproject.toml files.
_KUBEFLOW_SDK_VERSION = "0.5.0+rhaiv.1"
# Make targets and image labels for the three images that preinstall the SDK.
_KUBEFLOW_SDK_IMAGE_MARKERS = ("jupyter-universal", "codeserver-minimal")


def ships_kubeflow_sdk(image_name: str) -> bool:
    """Universal Jupyter (CPU and CUDA) and minimal Code-Server.

    ``workbench_image`` is the image reference string. CI tags use the make
    target (``jupyter-universal-...``, ``cuda-jupyter-universal-...``,
    ``codeserver-minimal-...``). Built images repeat the same markers in the
    ``name`` label (``odh-workbench-jupyter-universal-*``,
    ``odh-workbench-codeserver-minimal-*``).
    """
    return any(marker in image_name for marker in _KUBEFLOW_SDK_IMAGE_MARKERS)


class TestKubeflowSdk:
    """Offline smoke for the preinstalled Kubeflow Trainer SDK."""

    @allure.issue("https://redhat.atlassian.net/browse/RHAI-150499")
    @allure.description("Verify the pinned Kubeflow SDK imports and can build the documented TrainJobTemplate.")
    def test_kubeflow_sdk_trainjob_template(self, workbench_image: str) -> None:
        # The fixture yields the image reference, not Image metadata.
        image = conftest.get_image_metadata(workbench_image)
        label_name = image.labels.get("name", "")
        if not any(ships_kubeflow_sdk(name) for name in (workbench_image, label_name)):
            pytest.skip(f"Image {workbench_image!r} does not preinstall the Kubeflow SDK")

        def check_kubeflow_sdk(expected_version: str) -> None:
            import importlib.metadata  # ruff: ignore[import-outside-top-level]

            import kubeflow  # pyright: ignore[reportMissingImports]  # ruff: ignore[import-outside-top-level]
            from kubeflow.trainer import (  # pyright: ignore[reportMissingImports]  # ruff: ignore[import-outside-top-level]
                CustomTrainer,
                TrainJobTemplate,
            )

            version = importlib.metadata.version("kubeflow")
            assert version == expected_version, f"Unexpected kubeflow version: {version}"
            assert kubeflow.__name__ == "kubeflow"

            def train_fn(learning_rate: str) -> str:
                return f"configured-learning-rate={learning_rate}"

            trainer = CustomTrainer(
                func=train_fn,
                func_args={"learning_rate": "0.01"},
                num_nodes=1,
                resources_per_node={"cpu": 1},
            )
            template = TrainJobTemplate(runtime="torch-distributed", trainer=trainer)
            assert template.runtime == "torch-distributed"
            assert template.trainer is trainer
            assert list(template.keys()) == ["trainer", "runtime", "initializer"]
            assert trainer.func(**trainer.func_args) == "configured-learning-rate=0.01"
            print(f"Kubeflow SDK smoke test passed: {version}")

        with docker_utils.running_container(workbench_image) as container:
            exit_code, output_bytes = container.exec(
                base_image_test.encode_python_function_execution_command_interpreter(
                    "python3",
                    check_kubeflow_sdk,
                    _KUBEFLOW_SDK_VERSION,
                )
            )

        output = output_bytes.decode()
        assert exit_code == 0, f"Kubeflow SDK smoke test failed: {output}"
        assert "Kubeflow SDK smoke test passed:" in output, output
