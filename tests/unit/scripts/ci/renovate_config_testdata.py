from __future__ import annotations

from typing import TYPE_CHECKING, Any

from scripts.ci.validate_renovate_config import (
    CENTOS_STREAM_ALLOWED_VERSIONS,
    CENTOS_STREAM_RULE_DESCRIPTION,
    EXPECTED_COMMIT_MESSAGE_PREFIX,
    EXPECTED_PREFIX_MATCH_BASE,
    KONFLUX_AIPCC_VERSIONING_TEMPLATE,
    KONFLUX_BASE_IMAGE_MATCH_STRING_RENOVATE,
    KONFLUX_BASE_MANAGER_DESCRIPTION,
    KONFLUX_BASE_MANAGER_FILE_PATTERN,
    MINTMAKER_POLICIES,
    ODH_BASE_DISABLE_RULE_DESCRIPTION,
    ODH_BASE_ENABLE_RULE_DESCRIPTION,
    ODH_BASE_GROUP_NAME,
    ODH_BASE_GROUP_SLUG,
    ODH_BASE_MANAGER_DESCRIPTION,
    ODH_BASE_MANAGER_FILE_PATTERN,
    ODH_BASE_PACKAGE_PATTERN,
    ODH_BASE_TAG_BUMP_BLOCK_RULE_DESCRIPTION,
    ODH_REPO,
    PREFIX_RULE_DESCRIPTION,
    REQUIRED_ENABLED_MANAGERS,
    RHOAI_PARAMS_36_ALLOWED_RULE_DESCRIPTION,
    RHOAI_PARAMS_36_ALLOWED_VERSIONS,
    RHOAI_PARAMS_36_GROUP_NAME,
    RHOAI_PARAMS_36_GROUP_RULE_DESCRIPTION,
    RHOAI_PARAMS_36_GROUP_SLUG,
    RHOAI_PARAMS_36_PACKAGE_PATTERN,
    RHOAI_PARAMS_37_ALLOWED_RULE_DESCRIPTION,
    RHOAI_PARAMS_37_ALLOWED_VERSIONS,
    RHOAI_PARAMS_37_GROUP_NAME,
    RHOAI_PARAMS_37_GROUP_RULE_DESCRIPTION,
    RHOAI_PARAMS_37_GROUP_SLUG,
    RHOAI_PARAMS_37_PACKAGE_PATTERN,
    RHOAI_PARAMS_DIGEST_BLOCK_RULE_DESCRIPTION,
    RHOAI_PARAMS_IMAGE_PACKAGE_PATTERN,
    RHOAI_PARAMS_MAJOR_MINOR_BLOCK_RULE_DESCRIPTION,
    RHOAI_PARAMS_MANAGER_DESCRIPTION,
    RHOAI_PARAMS_MANAGER_FILE_PATTERN,
    RHOAI_PARAMS_MATCH_STRING_RENOVATE,
    RHOAI_PARAMS_VERSIONING_TEMPLATE,
    MintMakerRepoPolicy,
)

if TYPE_CHECKING:
    from collections.abc import Callable


def prefix_rule() -> dict[str, Any]:
    return {
        "description": PREFIX_RULE_DESCRIPTION,
        "matchBaseBranches": EXPECTED_PREFIX_MATCH_BASE,
        "commitMessagePrefix": EXPECTED_COMMIT_MESSAGE_PREFIX,
    }


def mintmaker_gate_rules(policy: MintMakerRepoPolicy) -> list[dict[str, Any]]:
    return [
        {"matchRepositories": [policy.repository], "enabled": False},
        {
            "matchRepositories": [policy.repository],
            "matchBaseBranches": sorted(policy.enabled_branches),
            "enabled": True,
        },
    ]


def github_actions_group_rule() -> dict[str, Any]:
    return {
        "matchManagers": ["github-actions"],
        "groupName": "github-actions",
        "pinDigests": True,
    }


def centos_stream_pin_rule() -> dict[str, Any]:
    return {
        "description": CENTOS_STREAM_RULE_DESCRIPTION,
        "matchManagers": ["dockerfile"],
        "matchPackageNames": ["quay.io/centos/centos"],
        "allowedVersions": CENTOS_STREAM_ALLOWED_VERSIONS,
        "pinDigests": True,
    }


def konflux_base_image_custom_manager() -> dict[str, Any]:
    return {
        "customType": "regex",
        "description": KONFLUX_BASE_MANAGER_DESCRIPTION,
        "managerFilePatterns": [KONFLUX_BASE_MANAGER_FILE_PATTERN],
        "matchStrings": [KONFLUX_BASE_IMAGE_MATCH_STRING_RENOVATE],
        "versioningTemplate": KONFLUX_AIPCC_VERSIONING_TEMPLATE,
    }


def rhoai_params_env_custom_manager() -> dict[str, Any]:
    return {
        "customType": "regex",
        "description": RHOAI_PARAMS_MANAGER_DESCRIPTION,
        "managerFilePatterns": [RHOAI_PARAMS_MANAGER_FILE_PATTERN],
        "matchStrings": [RHOAI_PARAMS_MATCH_STRING_RENOVATE],
        "versioningTemplate": RHOAI_PARAMS_VERSIONING_TEMPLATE,
    }


def rhoai_params_env_group_rule(
    description: str,
    package_pattern: str,
    group_name: str,
    group_slug: str,
) -> dict[str, Any]:
    return {
        "description": description,
        "matchManagers": ["custom.regex"],
        "matchDatasources": ["docker"],
        "matchDepNames": [package_pattern],
        "matchPackageNames": [RHOAI_PARAMS_IMAGE_PACKAGE_PATTERN],
        "groupName": group_name,
        "groupSlug": group_slug,
        "pinDigests": True,
    }


def rhoai_params_env_allowed_rule(
    description: str,
    package_pattern: str,
    allowed_versions: str,
) -> dict[str, Any]:
    return {
        "description": description,
        "matchManagers": ["custom.regex"],
        "matchDepNames": [package_pattern],
        "allowedVersions": allowed_versions,
    }


def rhoai_params_env_digest_block_rule() -> dict[str, Any]:
    return {
        "description": RHOAI_PARAMS_DIGEST_BLOCK_RULE_DESCRIPTION,
        "matchManagers": ["custom.regex"],
        "matchUpdateTypes": ["digest"],
        "enabled": False,
    }


def rhoai_params_env_major_minor_block_rule() -> dict[str, Any]:
    return {
        "description": RHOAI_PARAMS_MAJOR_MINOR_BLOCK_RULE_DESCRIPTION,
        "matchManagers": ["custom.regex"],
        "matchUpdateTypes": ["major", "minor"],
        "enabled": False,
    }


def odh_base_image_custom_manager() -> dict[str, Any]:
    return {
        "customType": "regex",
        "description": ODH_BASE_MANAGER_DESCRIPTION,
        "managerFilePatterns": [ODH_BASE_MANAGER_FILE_PATTERN],
        "matchStrings": [KONFLUX_BASE_IMAGE_MATCH_STRING_RENOVATE],
        "versioningTemplate": "docker",
    }


def odh_base_image_disable_rule() -> dict[str, Any]:
    return {
        "description": ODH_BASE_DISABLE_RULE_DESCRIPTION,
        "matchManagers": ["custom.regex"],
        "matchDatasources": ["docker"],
        "matchPackageNames": [ODH_BASE_PACKAGE_PATTERN],
        "enabled": False,
    }


def odh_base_image_enable_rule() -> dict[str, Any]:
    return {
        "description": ODH_BASE_ENABLE_RULE_DESCRIPTION,
        "matchManagers": ["custom.regex"],
        "matchDatasources": ["docker"],
        "matchPackageNames": [ODH_BASE_PACKAGE_PATTERN],
        "matchRepositories": [ODH_REPO],
        "matchBaseBranches": ["main"],
        "enabled": True,
        "groupName": ODH_BASE_GROUP_NAME,
        "groupSlug": ODH_BASE_GROUP_SLUG,
        "separateMajorMinor": False,
        "separateMinorPatch": False,
        "pinDigests": True,
    }


def odh_base_image_tag_bump_block_rule() -> dict[str, Any]:
    return {
        "description": ODH_BASE_TAG_BUMP_BLOCK_RULE_DESCRIPTION,
        "matchManagers": ["custom.regex"],
        "matchDatasources": ["docker"],
        "matchPackageNames": [ODH_BASE_PACKAGE_PATTERN],
        "matchRepositories": [ODH_REPO],
        "matchBaseBranches": ["main"],
        "matchUpdateTypes": ["major", "minor", "patch"],
        "enabled": False,
    }


def minimal_valid_config(*extra_rules: dict[str, Any]) -> dict[str, Any]:
    package_rules: list[dict[str, Any]] = [prefix_rule()]
    for policy in MINTMAKER_POLICIES:
        package_rules.extend(mintmaker_gate_rules(policy))
    package_rules.append(github_actions_group_rule())
    package_rules.append(centos_stream_pin_rule())
    package_rules.append(odh_base_image_disable_rule())
    package_rules.append(odh_base_image_enable_rule())
    package_rules.append(odh_base_image_tag_bump_block_rule())
    package_rules.append(
        rhoai_params_env_group_rule(
            RHOAI_PARAMS_36_GROUP_RULE_DESCRIPTION,
            RHOAI_PARAMS_36_PACKAGE_PATTERN,
            RHOAI_PARAMS_36_GROUP_NAME,
            RHOAI_PARAMS_36_GROUP_SLUG,
        )
    )
    package_rules.append(
        rhoai_params_env_group_rule(
            RHOAI_PARAMS_37_GROUP_RULE_DESCRIPTION,
            RHOAI_PARAMS_37_PACKAGE_PATTERN,
            RHOAI_PARAMS_37_GROUP_NAME,
            RHOAI_PARAMS_37_GROUP_SLUG,
        )
    )
    package_rules.append(
        rhoai_params_env_allowed_rule(
            RHOAI_PARAMS_36_ALLOWED_RULE_DESCRIPTION,
            RHOAI_PARAMS_36_PACKAGE_PATTERN,
            RHOAI_PARAMS_36_ALLOWED_VERSIONS,
        )
    )
    package_rules.append(
        rhoai_params_env_allowed_rule(
            RHOAI_PARAMS_37_ALLOWED_RULE_DESCRIPTION,
            RHOAI_PARAMS_37_PACKAGE_PATTERN,
            RHOAI_PARAMS_37_ALLOWED_VERSIONS,
        )
    )
    package_rules.append(rhoai_params_env_digest_block_rule())
    package_rules.append(rhoai_params_env_major_minor_block_rule())
    package_rules.extend(extra_rules)
    return {
        "enabledManagers": list(REQUIRED_ENABLED_MANAGERS),
        "customManagers": [
            konflux_base_image_custom_manager(),
            odh_base_image_custom_manager(),
            rhoai_params_env_custom_manager(),
        ],
        "packageRules": package_rules,
    }


def with_package_rules_removed(
    config: dict[str, Any],
    predicate: Callable[[dict[str, Any]], bool],
) -> dict[str, Any]:
    package_rules = [rule for rule in config["packageRules"] if not (isinstance(rule, dict) and predicate(rule))]
    return {**config, "packageRules": package_rules}


def policy_by_label(label: str) -> MintMakerRepoPolicy:
    for policy in MINTMAKER_POLICIES:
        if policy.label == label:
            return policy
    msg = f"unknown MintMaker policy label: {label!r}"
    raise KeyError(msg)


def _is_mintmaker_repo_gate(rule: dict[str, Any], policy: MintMakerRepoPolicy) -> bool:
    """True for repo-wide MintMaker gates (not manager-scoped packageRules)."""
    return (
        rule.get("matchRepositories") == [policy.repository]
        and "matchManagers" not in rule
        and "matchPackageNames" not in rule
    )


def remove_mintmaker_disable(config: dict[str, Any], policy: MintMakerRepoPolicy) -> dict[str, Any]:
    return with_package_rules_removed(
        config,
        lambda rule: _is_mintmaker_repo_gate(rule, policy) and rule.get("enabled") is False,
    )


def remove_mintmaker_enable(config: dict[str, Any], policy: MintMakerRepoPolicy) -> dict[str, Any]:
    return with_package_rules_removed(
        config,
        lambda rule: (
            _is_mintmaker_repo_gate(rule, policy) and rule.get("enabled") is True and "matchBaseBranches" in rule
        ),
    )


def mintmaker_enable_with_branches(
    config: dict[str, Any],
    policy: MintMakerRepoPolicy,
    branches: list[str],
) -> dict[str, Any]:
    updated_rules: list[dict[str, Any]] = []
    for rule in config["packageRules"]:
        if not isinstance(rule, dict):
            updated_rules.append(rule)
            continue
        if _is_mintmaker_repo_gate(rule, policy) and rule.get("enabled") is True and "matchBaseBranches" in rule:
            updated_rules.append({**rule, "matchBaseBranches": branches})
            continue
        updated_rules.append(rule)
    return {**config, "packageRules": updated_rules}
