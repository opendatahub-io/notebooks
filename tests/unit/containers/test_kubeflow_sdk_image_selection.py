from tests.containers.workbenches.kubeflow_sdk_test import ships_kubeflow_sdk


def test_kubeflow_sdk_runs_on_the_three_core_images() -> None:
    assert ships_kubeflow_sdk("jupyter-universal-ubi9-python-3.12")
    assert ships_kubeflow_sdk(
        "ghcr.io/opendatahub-io/notebooks/workbench-images:"
        "jupyter-universal-ubi9-python-3.12-main_d5a23cc_odh_linux_amd64"
    )
    assert ships_kubeflow_sdk("cuda-jupyter-universal-ubi9-python-3.12")
    assert ships_kubeflow_sdk("quay.io/opendatahub/odh-workbench-jupyter-universal-cuda-py312-ubi9")
    assert ships_kubeflow_sdk("codeserver-minimal-ubi9-python-3.12")
    assert ships_kubeflow_sdk("quay.io/opendatahub/odh-workbench-codeserver-minimal-cpu-py312-rhel9")


def test_kubeflow_sdk_skips_other_workbench_images() -> None:
    assert not ships_kubeflow_sdk(
        "ghcr.io/opendatahub-io/notebooks/workbench-images:"
        "jupyter-minimal-ubi9-python-3.12-main_d5a23cc_odh_linux_amd64"
    )
    assert not ships_kubeflow_sdk("quay.io/opendatahub/odh-workbench-jupyter-minimal-cpu-py312-ubi9")
    assert not ships_kubeflow_sdk("jupyter-datascience-ubi9-python-3.12")
    assert not ships_kubeflow_sdk("jupyter-baseline-ubi9-python-3.12")
    assert not ships_kubeflow_sdk("codeserver-ubi9-python-3.12")
    assert not ships_kubeflow_sdk("quay.io/opendatahub/odh-workbench-codeserver-datascience-cpu-py312-ubi9")
