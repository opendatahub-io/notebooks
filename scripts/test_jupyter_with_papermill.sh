#! /usr/bin/env bash

## Description:
##
## This script is intended to be invoked via the Makefile test-% target of the notebooks repository and assumes the deploy9-% target
## has been previously executed.  It replaces the legacy 'test_with_papermill' function previously defined in the Makefile.
##
## The script will first check to ensure a notebook workload is running and have a k8s service object exposed.  Once verified:
##  - the relevant imagestream manifest from https://github.com/opendatahub-io/notebooks/tree/main/manifests/odh/base is copied
##		into the running pod to act as the "source of truth" when asserting against installed version of py packages
##  - a test_notebook.ipynb will be copied into the running pod if it is defined in jupyter/*/test/test_notebook.ipynb
##      - for images inherited from the datascience notebook image, the minimal and datascience notebook test files are
##          sequentially copied into the running pod
##  - for each test_notebook.ipynb file that is copied into the running pod, a test suite is invoked via papermill
##      - test execution is considered failed if the papermill output contains the string 'FAILED'
##
## Currently this script only supports jupyter notebooks running on ubi9.
##
## Dependencies:
##
##    - git:        https://www.man7.org/linux/man-pages/man1/git.1.html
##    - kubectl:    https://kubernetes.io/docs/reference/kubectl/
##      - a local copy of kubectl is downloaded via the Makefile bin/kubectl target, and stored in bin/kubectl within the notebooks repo
##    - yq:         https://mikefarah.gitbook.io/yq
##      - a local copy of yq is downloaded via the Makefile bin/yq target, and stored in bin/yq within the notebooks repo
##    - wget:       https://www.man7.org/linux/man-pages/man1/wget.1.html
##    - curl:       https://www.man7.org/linux/man-pages/man1/curl.1.html
##    - kill:       https://www.man7.org/linux/man-pages/man1/kill.1.html
##
## Usage:
##
##      test_jupyter_with_papermill.sh <makefile test target>
##          - Intended to be invoked from the test-% target of the Makefile
##          - Arguments
##              - <makefile test target>
##                  - the resolved wildcard value from the Makefile test-% pattern-matching rule
##
##


set -uxo pipefail

# Description:
#   Returns the underlying operating system of the notebook based on the notebook name
#		- presently, all jupyter notebooks run on ubi9
#		- c9s image names map to the ubi9 source tree (e.g. jupyter/baseline/ubi9-python-3.12)
#
# Arguments:
#   $1 : Name of the notebook workload running on the cluster
#
# Returns:
#   Name of operating system for the notebook or empty string if not recognized
function _get_os_flavor()
{
    local full_notebook_name="${1:-}"

    local os_flavor=
    case "${full_notebook_name}" in
        *ubi9-*)
            os_flavor='ubi9'
            ;;
        *c9s-*)
            os_flavor='c9s'
            ;;
        *)
            ;;
    esac

    printf '%s' "${os_flavor}"
}

# Description:
#   Returns the accelerator of the notebook based on the notebook name
#		- Due to existing build logic, cuda- prefix missing on pytorch target name
#
# Arguments:
#   $1 : Name of the notebook workload running on the cluster
#
# Returns:
#   Name of accelerator required for the notebook or empty string if none required
function _get_accelerator_flavor()
{
    local full_notebook_name="${1:-}"

    local accelerator_flavor=
    case "${full_notebook_name}" in
        *cuda-* | jupyter-pytorch-*)
            accelerator_flavor='cuda'
            ;;
        *rocm-*)
            accelerator_flavor='rocm'
            ;;
        *)
            ;;
    esac

    printf '%s' "${accelerator_flavor}"
}

# Description:
#   Returns the absolute path of notebook resources in the notebooks/ repo based on the notebook name
#
# Arguments:
#   $1 : Name of the notebook identifier
#   $2 : [optional] Subdirectory to append to computed absolute path
#		- path should NOT start with a leading /
#
# Returns:
#   Absolute path to the jupyter notebook directory for the given notebook test target
function _get_jupyter_notebook_directory()
{
    local notebook_id="${1:-}"
    local subpath="${2:-}"

    local jupyter_base="${root_repo_directory}/jupyter"
    local directory="${jupyter_base}/${notebook_id}/${os_flavor}-${python_flavor}${subpath:+"/$subpath"}"

    printf '%s' "${directory}"
}

# Description:
#   Returns the notebook name as defined by the app label of the relevant kustomization.yaml
#   Unfortunately a necessary preprocessing function due to numerous naming inconsistencies
#   with the Makefile targets and notebooks repo
#
# Arguments:
#   $1 : Value of the test-% wildcard from the notebooks repo Makefile
#
# Returns:
#   Name of the notebook as defined by the workload app label
function _get_notebook_name()
{
    local test_target="${1:-}"

    local raw_notebook_name=
    raw_notebook_name=$( tr '.' '-' <<< "${test_target#'cuda-'}" )

    local jupyter_notebook_prefix='jupyter'
    local rocm_target_prefix="rocm-${jupyter_notebook_prefix}"

    local notebook_name=
    case "${raw_notebook_name}" in
        *$jupyter_minimal_notebook_id*)
            local jupyter_stem="${raw_notebook_name#*"$jupyter_notebook_prefix"}"
            notebook_name="${jupyter_notebook_prefix}${jupyter_stem}"
            ;;
        $rocm_target_prefix*)
            notebook_name=jupyter-rocm${raw_notebook_name#"$rocm_target_prefix"}
            ;;
        jupyter-pytorch-llmcompressor-ubi9-python-3-12)
            # Kustomize uses shortened namePrefix/label (llmc) for this notebook
            notebook_name="jupyter-pytorch-llmc-ubi9-python-3-12"
            ;;
        *)
            notebook_name="${raw_notebook_name}"
            ;;
    esac

    printf '%s' "${notebook_name}"
}

# Description:
#   A blocking function that queries the cluster to until the notebook workload enters a Ready state
#	Once the workload is Ready, the function will port-forward to the relevant Service resource and attempt
#   to ping the Jupyterlab API endpoint.  Upon success, the port-forward process is terminated.
#
# Arguments:
#   $1 : Name of the notebook as defined by the workload app label
#
# Returns:
#   Name of the notebook as defined by the workload app label
function _wait_for_workload()
{
    local notebook_name="${1:-}"

    "${kbin}" wait --for=condition=ready pod -l app="${notebook_name}" --timeout=600s
    "${kbin}" port-forward "svc/${notebook_name}-notebook" 8888:8888 &
    local pf_pid=$!
    curl --retry 5 --retry-delay 5 --retry-connrefused http://localhost:8888/notebook/opendatahub/jovyan/api ;
    kill ${pf_pid}
}

# Description:
#   Computes the absolute path of the imagestream manifest for the notebook under test
#
# Arguments:
#   $1 : Name of the notebook identifier
#
# Returns:
#   Absolute path to the iamgestream manifest file corresponding to the notebook under test
function _get_source_of_truth_filepath()
{
    local notebook_id="${1##*/}"

    local manifest_directory="${root_repo_directory}/manifests"
    local imagestream_directory="${manifest_directory}/$( [ "${PRODUCT:-odh}" = 'rhoai' ] && echo 'rhoai' || echo 'odh' )/base"

    local file_suffix='notebook-imagestream.yaml'
    local filename=
    case "${notebook_id}" in
        runtime-baseline)
            filename="runtime-baseline-imagestream.yaml"
            ;;
        codeserver-baseline)
            filename="code-server-baseline-${file_suffix}"
            ;;
        *${jupyter_baseline_notebook_id}*)
            filename="jupyter-baseline-${file_suffix}"
            ;;
        *$jupyter_minimal_notebook_id*)
            filename="jupyter-${accelerator_flavor:+"$accelerator_flavor"-}${notebook_id}-${file_suffix}"
            if [ "${accelerator_flavor}" = 'cuda' ]; then
                filename="jupyter-${notebook_id}-gpu-${file_suffix}"
            fi
            ;;
        *$jupyter_universal_notebook_id*)
            # universal's cuda variant ships in a dedicated -gpu- ImageStream
            filename="jupyter-${accelerator_flavor:+"$accelerator_flavor"-}${notebook_id}-${file_suffix}"
            if [ "${accelerator_flavor}" = 'cuda' ]; then
                filename="jupyter-${notebook_id}-gpu-${file_suffix}"
            fi
            ;;
        *$jupyter_datascience_notebook_id* | *$jupyter_trustyai_notebook_id*)
            filename="jupyter-${notebook_id}-${file_suffix}"
            ;;
        *llmcompressor*)
            filename="jupyter-pytorch-llmcompressor-imagestream.yaml"
            ;;
        *$jupyter_pytorch_notebook_id* | *$jupyter_tensorflow_notebook_id*)
            filename="jupyter-${accelerator_flavor:+"$accelerator_flavor"-}${notebook_id}-${file_suffix}"
            if [ "${accelerator_flavor}" = 'cuda' ]; then
                filename="jupyter-${notebook_id}-${file_suffix}"
            fi
            ;;
    esac


    local filepath="${imagestream_directory}/${filename}"

    if ! [ -e "${filepath}" ]; then
        printf '%s\n' "Unable to determine imagestream manifest for '${test_target}'.  Computed filepath '${filepath}' does not exist."
        exit 1
    fi

    printf '%s' "${filepath}"
}

# Description:
#   Extracts the major.minor version of a package from the requirements.txt file
#
# Arguments:
#   $1 : Package name (e.g., nbgitpuller)
#   $2 : Path to requirements.txt file
#
# Returns:
#   Major.minor version string (e.g., "1.3") or empty if not found
function _get_package_version_from_requirements()
{
    local package_name="${1:-}"
    local requirements_file="${2:-}"

    if [ -f "${requirements_file}" ]; then
        # Extract version like "1.3.0" from "nbgitpuller==1.3.0 ; ..." and return major.minor
        local full_version
        full_version=$(grep -E "^${package_name}==" "${requirements_file}" | sed -E 's/.*==([0-9]+\.[0-9]+).*/\1/' | head -1)
        printf '%s' "${full_version}"
    fi
}

# Description:
#   Creates an 'expected_version.json' file based on the relevant imagestream manifest within the notebooks repo relevant to the notebook under test on the
#   running pod to be used as the "source of truth" for test_notebook.ipynb tests that assert on package version.
#
#	Each test suite that asserts against package versions must include necessary logic to honor this file.
#
# Arguments:
#   $1 : Name of the notebook identifier
function _create_test_versions_source_of_truth()
{
    local notebook_id="${1:-}"

    local version_filename='expected_versions.json'

    local test_version_truth_filepath=
    test_version_truth_filepath="$( _get_source_of_truth_filepath "${notebook_id}" )" || true
    if ! [ -e "${test_version_truth_filepath}" ]; then
        printf '%s\n' "Imagestream manifest not found at: ${test_version_truth_filepath}. Check manifests/odh/base for the correct path."
        exit 1
    fi

    # Get the requirements file path for this notebook to extract actual package versions.
    # CUDA/ROCm images use requirements.{cuda,rocm}.txt only (no requirements.cpu.txt); using
    # .cpu.txt there misses pins and falls back to stale defaults (e.g. nbgitpuller 1.2 vs 1.3).
    local notebook_dir
    notebook_dir="$(_get_jupyter_notebook_directory "${notebook_id}")"
    # CUDA/ROCM stacks use requirements.{cuda,rocm}.txt only (e.g. pytorch+llmcompressor has no requirements.cpu.txt)
    local requirements_file="${notebook_dir}/requirements.cpu.txt"
    case "${accelerator_flavor}" in
        cuda)
            if [ -f "${notebook_dir}/requirements.cuda.txt" ]; then
                requirements_file="${notebook_dir}/requirements.cuda.txt"
            fi
            ;;
        rocm)
            if [ -f "${notebook_dir}/requirements.rocm.txt" ]; then
                requirements_file="${notebook_dir}/requirements.rocm.txt"
            fi
            ;;
    esac

    # Extract versions from the notebook's requirements file, with fallbacks for compatibility
    local nbdime_version
    nbdime_version="$(_get_package_version_from_requirements 'nbdime' "${requirements_file}")"
    nbdime_version="${nbdime_version:-4.0}"

    local nbgitpuller_version
    nbgitpuller_version="$(_get_package_version_from_requirements 'nbgitpuller' "${requirements_file}")"
    nbgitpuller_version="${nbgitpuller_version:-1.3}"

    # llmcompressor-only packages are not listed in ImageStream annotations; read pins from lock output.
    local compressed_tensors_version=''
    local lm_eval_version=''
    local speculators_version=''
    if [[ "${notebook_id}" == *llmcompressor* ]]; then
        compressed_tensors_version="$(_get_package_version_from_requirements 'compressed-tensors' "${requirements_file}")"
        lm_eval_version="$(_get_package_version_from_requirements 'lm-eval' "${requirements_file}")"
        speculators_version="$(_get_package_version_from_requirements 'speculators' "${requirements_file}")"
    fi

    expected_versions=$("${yqbin}" '.spec.tags[0].annotations | .["opendatahub.io/notebook-software"] + .["opendatahub.io/notebook-python-dependencies"]' "${test_version_truth_filepath}" |
        "${yqbin}" -N -p json -o yaml |
        nbdime_version=${nbdime_version} nbgitpuller_version=${nbgitpuller_version} \
        compressed_tensors_version=${compressed_tensors_version} lm_eval_version=${lm_eval_version} speculators_version=${speculators_version} \
        "${yqbin}" '. + [{"name": "nbdime", "version": strenv(nbdime_version)}, {"name": "nbgitpuller", "version": strenv(nbgitpuller_version)}]
          + (strenv(compressed_tensors_version) | select(. != "") | [{"name": "compressed-tensors", "version": .}] // [])
          + (strenv(lm_eval_version) | select(. != "") | [{"name": "lm-eval", "version": .}] // [])
          + (strenv(speculators_version) | select(. != "") | [{"name": "speculators", "version": .}] // [])' |
        "${yqbin}" -N -o json '[ .[] | (.name | key) = "key" | (.version | key) = "value" ] | from_entries')

    # Following disabled shellcheck intentional as the intended behavior is for those ${1}, ${2} variables to only be expanded when running within kubernetes
    # shellcheck disable=SC2016
    "${kbin}" exec "${notebook_workload_name}" -- /bin/sh -c 'touch "${1}"; printf "%s\n" "${2}" > "${1}"' -- "${version_filename}" "${expected_versions}"
}

# Description:
#   jupyter_client shuts the kernel down with SIGINT. In these OpenShift pods that
#   os.kill can raise EPERM after the notebook assertions have already passed.
#   Returns success only for that shutdown failure.
#
# Arguments:
#   $1 : File containing papermill's combined stdout and stderr
function _papermill_exit_is_kernel_signal_eperm()
{
    local log_file="${1:-}"
    [[ -n "${log_file}" && -f "${log_file}" ]] || return 1
    # kill(2) reports this as EPERM, which Python renders as Errno 1. Keep
    # Errno 13 as a fallback for older/runtime-specific error formatting.
    grep -q -e 'PermissionError: \[Errno 1\] Operation not permitted' -e 'PermissionError: \[Errno 13\] Permission denied' "${log_file}" \
        && grep -q 'os\.kill(self\.pid, sig)' "${log_file}" \
        && grep -q 'Ran .* tests in .*OK' "${log_file}" \
        && ! grep -q -e 'PapermillExecutionError' -e 'CellExecutionError' -e 'FAILED (' "${log_file}"
}

# Description:
#   Internal function that runs test notebooks WITHOUT creating expected_versions.json.
#   Used by _test_datascience_notebook to run parent tests using the derived image's manifest.
#
# Arguments:
#   $1 : Name of the notebook identifier (for locating test files)
function _run_test_notebooks_only()
{
    local notebook_id="${1:-}"

    local test_notebook_file='test_notebook.ipynb'
    local repo_test_directory=
    repo_test_directory="$(_get_jupyter_notebook_directory "${notebook_id}" "test")"
    local output_file_prefix=
    output_file_prefix=$(tr '/' '-' <<< "${notebook_id}_${os_flavor}")

    "${kbin}" cp "${repo_test_directory}/." "${notebook_workload_name}:./"

    local papermill_log=
    papermill_log="$(mktemp)"
    local papermill_status=0
    set +e
    "${kbin}" exec "${notebook_workload_name}" -- /bin/sh -c "export IPY_KERNEL_LOG_LEVEL=DEBUG; python3 -m papermill ${test_notebook_file} ${output_file_prefix}_output.ipynb --kernel python3 --log-level DEBUG --stderr-file ${output_file_prefix}_error.txt" 2>&1 | tee "${papermill_log}"
    papermill_status=${PIPESTATUS[0]}
    set -e
    if [[ "${papermill_status}" -ne 0 ]] && ! _papermill_exit_is_kernel_signal_eperm "${papermill_log}"; then
        rm -f "${papermill_log}"
        echo "ERROR: The ${notebook_id} ${os_flavor} notebook encountered a failure. To investigate the issue, you can review the logs located in the ocp-ci cluster on 'artifacts/notebooks-e2e-tests/jupyter-${notebook_id}-${os_flavor}-${python_flavor}-test-e2e' directory or run 'cat ${output_file_prefix}_error.txt' within your container. The make process has been aborted."
        exit 1
    fi
    if [[ "${papermill_status}" -ne 0 ]]; then
        printf '%s\n' "WARNING: papermill exited ${papermill_status} while signaling the kernel after the notebook tests passed (PermissionError EPERM). Continuing."
    fi
    rm -f "${papermill_log}"

	# Papermill may not create --stderr-file when the notebook writes nothing to stderr; grep exits 2 if the file is missing.
	"${kbin}" exec "${notebook_workload_name}" -- /bin/sh -c 'f="'"${output_file_prefix}"'_error.txt"; [ -f "$f" ] || : >"$f"'

    local test_result=
    local grep_status=0
    # Bash 5.3 exits on a failing command substitution under set -e. Keep grep's
    # status (0 = FAILED found, 1 = not found, 2 = error) for the case below.
    test_result=$("${kbin}" exec "${notebook_workload_name}" -- /bin/sh -c "grep FAILED ${output_file_prefix}_error.txt" 2>&1) || grep_status=$?
    case "${grep_status}" in
        0)
            printf '\n\n%s\n' "ERROR: The ${notebook_id} ${os_flavor} notebook encountered a test failure. The make process has been aborted."
            "${kbin}" exec "${notebook_workload_name}" -- /bin/sh -c "cat ${output_file_prefix}_error.txt"
            exit 1
            ;;
        1)
            printf '\n%s\n\n' "The ${notebook_id} ${os_flavor} notebook tests ran successfully"
            ;;
        2)
            printf '\n\n%s\n' "ERROR: The ${notebook_id} ${os_flavor} notebook encountered an unexpected failure. The make process has been aborted."
            printf '%s\n\n' "${test_result}"
            exit 1
            ;;
        *)
    esac
}

# Description:
#   Main "test runner" function that copies the relevant test_notebook.ipynb file for the notebook under test into
#	the running pod and then invokes papermill within the pod to actually execute test suite.
#
#	Script will return non-zero exit code in the event all unit tests were not successfully executed.  Diagnostic messages
#	are printed in the event of a failure.
#
# Arguments:
#   $1 : Name of the notebook identifier
function _run_test()
{
    local notebook_id="${1:-}"

    # Create expected_versions.json from the correct imagestream for THIS test
    _create_test_versions_source_of_truth "${notebook_id}"

    # Run the test notebooks
    _run_test_notebooks_only "${notebook_id}"
}

# Description:
#	Checks if the notebook under test is derived from the datasciences notebook.  This determination is subsequently used to know whether or not
#	additional papermill tests should be invoked against the running notebook resource.
#
#	The notebook_id argument provided to the function is simply checked against a hard-coded array of notebook ids known to inherit from the
# 	datascience notebook.
#
#	Returns successful exit code if the notebook inherits from the datascience image.
#
# Arguments:
#   $1 : Name of the notebook identifier
function _image_derived_from_datascience()
{
    local notebook_id="${1:-}"

    local datascience_derived_images=("${jupyter_datascience_notebook_id}" "${jupyter_trustyai_notebook_id}" "${jupyter_tensorflow_notebook_id}" "${jupyter_pytorch_notebook_id}" "pytorch+llmcompressor")

    printf '%s\0' "${datascience_derived_images[@]}" | grep -Fz -- "${notebook_id}"
}

# Description:
#	Convenience function that will invoke the minimal and datascience papermill tests against the running notebook workload
#
# Arguments:
#   $1 : [optional] The actual image's notebook_id to use for expected_versions.json
#        If not provided, uses datascience manifest (original behavior)
function _test_datascience_notebook()
{
    local actual_image_id="${1:-${jupyter_datascience_notebook_id}}"

    # Create expected_versions.json once from the ACTUAL image being tested
    # This ensures derived images (pytorch+llmcompressor, trustyai, etc.) use their own
    # manifest versions, not the parent datascience manifest
    _create_test_versions_source_of_truth "${actual_image_id}"

    # Run minimal and datascience tests without recreating expected_versions.json
    _run_test_notebooks_only "${jupyter_minimal_notebook_id}"
    _run_test_notebooks_only "${jupyter_datascience_notebook_id}"
}

function _get_notebook_id() {
    local notebook_id=

    # Due to existing logic - cuda accelerator value needs to be treated as empty string
    local accelerator="${accelerator_flavor}"
    accelerator="${accelerator_flavor##'cuda'}"


    case "${notebook_workload_name}" in
        *runtime-baseline-*)
            notebook_id="runtime-baseline"
            ;;
        *codeserver-baseline-*)
            notebook_id="codeserver-baseline"
            ;;
        *jupyter-${jupyter_baseline_notebook_id}-*)
            notebook_id="${jupyter_baseline_notebook_id}"
            ;;
        *${jupyter_minimal_notebook_id}-*)
            notebook_id="${jupyter_minimal_notebook_id}"
            ;;
        *${jupyter_datascience_notebook_id}-*)
            notebook_id="${jupyter_datascience_notebook_id}"
            ;;
        *-${jupyter_trustyai_notebook_id}-*)
            notebook_id="${jupyter_trustyai_notebook_id}"
            ;;
        *${jupyter_universal_notebook_id}-*)
            notebook_id="${jupyter_universal_notebook_id}"
            ;;
        *-llmc-*)
            notebook_id="pytorch+llmcompressor"
            ;;
        *${jupyter_tensorflow_notebook_id}-*)
            notebook_id="${accelerator:+$accelerator/}${jupyter_tensorflow_notebook_id}"
            ;;
        *${jupyter_pytorch_notebook_id}-*)
            notebook_id="${accelerator:+$accelerator/}${jupyter_pytorch_notebook_id}"
            ;;
        *)
            printf '%s\n' "No matching condition found for ${notebook_workload_name}."
            exit 1
            ;;
    esac

    echo "${notebook_id}"
}

# Description:
# 	"Orchestration" function computes necessary parameters and prepares the running notebook workload for papermill tests to be invoked
#		- notebook_id is calculated based on the workload name and computed accelerator value
#		- Appropriate "source of truth" file to be used in asserting package version is copied into the running pod
#		- papermill is installed on the running pod
#		- All relevant tests based on the notebook_id are invoked
function _handle_test()
{
    local notebook_id=
    notebook_id=$(_get_notebook_id)

    "${kbin}" exec "${notebook_workload_name}" -- /bin/sh -c "python3 -m pip install papermill"

    if _image_derived_from_datascience "${notebook_id}" ; then
        # Pass the actual notebook_id so derived images use their own manifest
        # for expected_versions.json, not the parent datascience manifest
        _test_datascience_notebook "${notebook_id}"
    fi

    if [ -n "${notebook_id}" ] && ! [ "${notebook_id}" = "${jupyter_datascience_notebook_id}" ]; then
        _run_test "${notebook_id}"
    fi
}

test_target="${1:-}"

# Hard-coded list of supported "notebook_id" values - based on notebooks/ repo Makefile
jupyter_minimal_notebook_id='minimal'
jupyter_baseline_notebook_id='baseline'
jupyter_datascience_notebook_id='datascience'
jupyter_trustyai_notebook_id='trustyai'
jupyter_universal_notebook_id='universal'
jupyter_pytorch_notebook_id='pytorch'
jupyter_tensorflow_notebook_id='tensorflow'

notebook_name=$( _get_notebook_name "${test_target}" )
python_flavor="python-${test_target//*-python-/}"  # <-- python-3.11
os_flavor=$(_get_os_flavor "${test_target}")
accelerator_flavor=$(_get_accelerator_flavor "${test_target}")

root_repo_directory=$(readlink -f "$(git rev-parse --show-toplevel)")

kbin=$(readlink -f "${root_repo_directory}/bin/kubectl")
yqbin=$(readlink -f "${root_repo_directory}/bin/yq")

# Unit tests source this script to exercise _get_notebook_id / _get_source_of_truth_filepath only —
# skip the kubectl/yq install check when sourced (bin/ may be empty locally).
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    if ! [ -e "${kbin}" ]; then
        printf "%s" "missing bin/kubectl"
        exit 1
    fi

    if ! [ -e "${yqbin}" ]; then
        printf "%s" "missing bin/yq"
        exit 1
    fi
fi

function main() {
  printf '%s\n' "Waiting for ${notebook_name} workload to be ready.  This could take a few minutes..."
  _wait_for_workload "${notebook_name}"

  notebook_workload_name=$("${kbin}" get pods -l app="${notebook_name}" -o jsonpath='{.items[0].metadata.name}')

  _handle_test
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    main "$@"
fi
