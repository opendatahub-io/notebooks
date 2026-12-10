from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from scripts.ci import validate_renovate_config as validator
from tests.unit.scripts.ci import renovate_config_testdata as testdata

if TYPE_CHECKING:
    from collections.abc import Callable


def _odh_policy() -> validator.MintMakerRepoPolicy:
    return testdata.policy_by_label("ODH")


def _rhds_policy() -> validator.MintMakerRepoPolicy:
    return testdata.policy_by_label("RHDS")


def test_minimal_valid_config_passes_validation() -> None:
    errors = validator.validate_config(testdata.minimal_valid_config())
    assert errors == [], f"Expected minimal synthetic config to pass validation, got: {errors}"


@pytest.mark.parametrize(
    ("mutator", "expected_errors"),
    [
        pytest.param(
            lambda config: testdata.with_package_rules_removed(
                config,
                lambda rule: rule.get("description", "").startswith(validator.PREFIX_RULE_DESCRIPTION),
            ),
            [f"missing packageRule: {validator.PREFIX_RULE_DESCRIPTION!r}"],
            id="missing-prefix-rule",
        ),
        pytest.param(
            lambda config: testdata.remove_mintmaker_disable(config, _odh_policy()),
            ["missing ODH MintMaker disable rule for 'opendatahub-io/notebooks'"],
            id="missing-odh-disable",
        ),
        pytest.param(
            lambda config: testdata.remove_mintmaker_enable(config, _odh_policy()),
            ["missing ODH MintMaker enable rule for 'opendatahub-io/notebooks'"],
            id="missing-odh-enable",
        ),
        pytest.param(
            lambda config: testdata.mintmaker_enable_with_branches(config, _odh_policy(), ["stable"]),
            ["ODH enable rule matchBaseBranches must be ['main'], got ['stable']"],
            id="odh-enable-wrong-branches",
        ),
        pytest.param(
            lambda config: testdata.remove_mintmaker_disable(config, _rhds_policy()),
            ["missing RHDS MintMaker disable rule for 'red-hat-data-services/notebooks'"],
            id="missing-rhds-disable",
        ),
        pytest.param(
            lambda config: testdata.remove_mintmaker_enable(config, _rhds_policy()),
            ["missing RHDS MintMaker enable rule for 'red-hat-data-services/notebooks'"],
            id="missing-rhds-enable",
        ),
        pytest.param(
            lambda config: testdata.mintmaker_enable_with_branches(
                config,
                _rhds_policy(),
                ["rhoai-2.25"],
            ),
            [
                (
                    "RHDS enable rule matchBaseBranches must be "
                    "['rhoai-2.25', 'rhoai-3.3', 'rhoai-3.4', 'rhoai-3.5', 'rhoai-3.6'], got ['rhoai-2.25']"
                ),
            ],
            id="rhds-enable-wrong-branches",
        ),
        pytest.param(
            lambda config: testdata.with_package_rules_removed(
                config,
                lambda rule: rule.get("groupName") == "github-actions",
            ),
            ["missing github-actions group packageRule"],
            id="missing-github-actions-group",
        ),
        pytest.param(
            lambda config: testdata.with_package_rules_removed(
                config,
                lambda rule: rule.get("description", "").startswith(validator.CENTOS_STREAM_RULE_DESCRIPTION),
            ),
            [f"missing CentOS Stream pin packageRule: {validator.CENTOS_STREAM_RULE_DESCRIPTION!r}"],
            id="missing-centos-stream-pin",
        ),
        pytest.param(
            lambda config: {**config, "customManagers": []},
            [
                f"missing customManager: {validator.KONFLUX_BASE_MANAGER_DESCRIPTION!r}",
                f"missing customManager: {validator.ODH_BASE_MANAGER_DESCRIPTION!r}",
                f"missing customManager: {validator.RHOAI_PARAMS_MANAGER_DESCRIPTION!r}",
            ],
            id="missing-base-image-managers",
        ),
        pytest.param(
            lambda config: {
                **config,
                "customManagers": [testdata.odh_base_image_custom_manager()],
            },
            [
                f"missing customManager: {validator.KONFLUX_BASE_MANAGER_DESCRIPTION!r}",
                f"missing customManager: {validator.RHOAI_PARAMS_MANAGER_DESCRIPTION!r}",
            ],
            id="missing-konflux-base-manager",
        ),
        pytest.param(
            lambda config: testdata.with_package_rules_removed(
                config,
                lambda rule: rule.get("description", "").startswith(validator.ODH_BASE_DISABLE_RULE_DESCRIPTION),
            ),
            [f"missing packageRule: {validator.ODH_BASE_DISABLE_RULE_DESCRIPTION!r}"],
            id="missing-odh-base-disable",
        ),
        pytest.param(
            lambda config: testdata.with_package_rules_removed(
                config,
                lambda rule: rule.get("description", "").startswith(validator.ODH_BASE_ENABLE_RULE_DESCRIPTION),
            ),
            [f"missing packageRule: {validator.ODH_BASE_ENABLE_RULE_DESCRIPTION!r}"],
            id="missing-odh-base-enable",
        ),
    ],
)
def test_validate_config_reports_expected_errors(
    mutator: Callable[[dict[str, Any]], dict[str, Any]],
    expected_errors: list[str],
) -> None:
    config = mutator(testdata.minimal_valid_config())
    errors = validator.validate_config(config)
    assert errors == expected_errors, f"Expected validation errors {expected_errors!r}, got {errors!r}"


def test_validate_config_allows_short_renovate_json_include(tmp_path) -> None:
    (tmp_path / "renovate.json").write_text(
        '{"extends": ["github>red-hat-data-services/notebooks//.github/renovate.json5"]}\n',
        encoding="utf-8",
    )
    errors = validator.validate_config(testdata.minimal_valid_config(), config_dir=tmp_path)
    assert errors == [], f"Expected a short renovate.json include to pass, got: {errors}"


def test_validate_config_allows_mintmaker_rpm_preset_beside_json5(tmp_path) -> None:
    (tmp_path / "renovate.json").write_text(
        "{\n"
        '  "extends": [\n'
        '    "github>red-hat-data-services/notebooks//.github/renovate.json5",\n'
        f'    "{validator.MINTMAKER_RPM_LOCK_PRESET}"\n'
        "  ]\n"
        "}\n",
        encoding="utf-8",
    )
    errors = validator.validate_config(testdata.minimal_valid_config(), config_dir=tmp_path)
    assert errors == [], f"Expected the MintMaker RPM preset wrapper to pass, got: {errors}"


def test_validate_config_rejects_unknown_second_renovate_json_extend(tmp_path) -> None:
    (tmp_path / "renovate.json").write_text(
        '{"extends": ['
        '"github>red-hat-data-services/notebooks//.github/renovate.json5",'
        '"github>example/not-the-rpm-preset"'
        "]}\n",
        encoding="utf-8",
    )
    errors = validator.validate_config(testdata.minimal_valid_config(), config_dir=tmp_path)
    assert errors == [validator.RENOVATE_JSON_SHAPE_ERROR], f"Expected renovate.json include error, got: {errors}"


def test_validate_config_rejects_renovate_json_that_is_not_only_an_include(tmp_path) -> None:
    (tmp_path / "renovate.json").write_text("{}", encoding="utf-8")
    errors = validator.validate_config(testdata.minimal_valid_config(), config_dir=tmp_path)
    assert errors == [validator.RENOVATE_JSON_SHAPE_ERROR], f"Expected renovate.json include error, got: {errors}"


def test_konflux_versioning_rejects_duplicate_re2_capture_names() -> None:
    broken = (
        "regex:^(?:(?<major>\\d+)\\.(?<minor>\\d+)(?:\\.(?<patch>\\d+))?"
        "(?:-ea\\.(?<prerelease>\\d+-\\d+)|-(?<build>\\d+))|(?<build>\\d+))$"
    )
    body = broken.removeprefix("regex:")
    assert validator._re2_duplicate_named_groups(body) == ["build"]


def test_validate_config_rejects_long_renovate_json(tmp_path) -> None:
    lines = "\n".join(["{"] * validator.RENOVATE_JSON_MAX_LINES)
    (tmp_path / "renovate.json").write_text(lines + "\n", encoding="utf-8")
    errors = validator.validate_config(testdata.minimal_valid_config(), config_dir=tmp_path)
    assert errors == [validator.RENOVATE_JSON_SHAPE_ERROR], f"Expected renovate.json length error, got: {errors}"
