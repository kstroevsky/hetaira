from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AnnotationSet, AnnotationUnit, SplitUnitPolicy


def validate_split_policy_integrity(
    session: Session,
    annotation_set: AnnotationSet,
    *,
    policies: list[SplitUnitPolicy] | None = None,
) -> list[SplitUnitPolicy]:
    if annotation_set.sampling_spec.get("split_policy_required") and (
        annotation_set.sampling_spec.get("split_policy_state") != "frozen"
    ):
        raise ValueError("SplitUnitPolicy must be frozen before this operation")
    if policies is None:
        policies = list(
            session.scalars(
                select(SplitUnitPolicy)
                .where(SplitUnitPolicy.annotation_set_id == annotation_set.id)
                .order_by(SplitUnitPolicy.task, SplitUnitPolicy.id)
            )
        )
    required_tasks = set(annotation_set.sampling_spec.get("required_tasks", []))
    if not policies or {policy.task for policy in policies} != required_tasks:
        raise ValueError("typed SplitUnitPolicy identities must cover every task exactly once")
    if len({policy.task for policy in policies}) != len(policies):
        raise ValueError("duplicate SplitUnitPolicy task identities are not allowed")
    if any(policy.annotation_set_id != annotation_set.id for policy in policies):
        raise ValueError("SplitUnitPolicy belongs to a different reference population")

    units = list(
        session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == annotation_set.id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    )
    unit_splits = {unit.id: unit.split for unit in units}
    if not unit_splits:
        raise ValueError("SplitUnitPolicy reference population has no annotation units")

    for policy in policies:
        if policy.source_versions.get("snapshot_id") != annotation_set.snapshot_id:
            raise ValueError("SplitUnitPolicy snapshot identity does not match its reference")
        if (
            policy.source_versions.get("codebook_artifact_hash")
            != annotation_set.codebook_artifact_hash
        ):
            raise ValueError("SplitUnitPolicy codebook identity does not match its reference")
        covered: set[str] = set()
        for component in policy.connected_groups:
            component_id = str(component.get("component_id", ""))
            split = str(component.get("split", ""))
            component_units = [str(unit_id) for unit_id in component.get("unit_ids", [])]
            if not component_id or not component_units:
                raise ValueError("SplitUnitPolicy contains an invalid connected group")
            if policy.group_to_split.get(component_id) != split:
                raise ValueError("SplitUnitPolicy connected-group split identity is inconsistent")
            for unit_id in component_units:
                if unit_id in covered:
                    raise ValueError("SplitUnitPolicy unit appears in multiple connected groups")
                if unit_id not in unit_splits:
                    raise ValueError("SplitUnitPolicy references a unit outside its reference")
                if unit_splits[unit_id] != split:
                    raise ValueError(
                        "annotation-unit split no longer matches frozen SplitUnitPolicy assignment"
                    )
                covered.add(unit_id)
        if covered != set(unit_splits):
            raise ValueError("SplitUnitPolicy connected groups do not cover the reference exactly")
        if set(policy.group_to_split) != {
            str(component.get("component_id", "")) for component in policy.connected_groups
        }:
            raise ValueError("SplitUnitPolicy group-to-split map is not exact")

    expected_ids = annotation_set.sampling_spec.get("split_unit_policy_ids")
    expected_hashes = annotation_set.sampling_spec.get("split_unit_policy_hashes")
    if annotation_set.sampling_spec.get("split_policy_required"):
        if sorted(expected_ids or []) != sorted(policy.id for policy in policies):
            raise ValueError("reference SplitUnitPolicy identities changed after freeze")
        if sorted(expected_hashes or []) != sorted(policy.manifest_hash for policy in policies):
            raise ValueError("reference SplitUnitPolicy hashes changed after freeze")
    return policies


def split_policy_lineage(
    session: Session,
    annotation_set: AnnotationSet,
) -> dict[str, Any]:
    policies = validate_split_policy_integrity(session, annotation_set)
    return {
        "split_policy_ids": [policy.id for policy in policies],
        "split_policy_hashes": [policy.manifest_hash for policy in policies],
        "split_policy_versions": sorted({policy.policy_version for policy in policies}),
    }
