from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.analyzer import DeterministicAnalyzer
from prometheus_observatory.annotation_workbench import AnnotationWorkbenchService
from prometheus_observatory.codebooks import register_codebooks
from prometheus_observatory.evaluation import evaluate_frozen_set
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    Annotation,
    AnnotationReview,
    AnnotationSetAnnotation,
    AnnotationUnit,
    Corpus,
    Message,
    MessageRevision,
    SegmentationMembership,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.segmentation import SnapshotSegmentationService

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def annotation_set(
    session: Session,
    tmp_path: Path,
    *,
    name: str = "gold-ru-v0",
    double_annotation_fraction: float = 0,
    target_size: int = 2,
    judgment_protocol: str = "legacy_review",
    split_policy_required: bool | None = False,
    legacy_frozen_split_contract: bool | None = None,
):
    register_codebooks(session)
    corpus = Corpus(name="Gold pilot", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    imported = ImportService(session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )
    if legacy_frozen_split_contract is None:
        legacy_frozen_split_contract = (
            judgment_protocol == "blind_ab_final_v1" and split_policy_required is False
        )
    created = AnnotationWorkbenchService(session).create_set(
        corpus_id=corpus.id,
        snapshot_id=imported.snapshot_id,
        name=name,
        target_size=target_size,
        codebook_key="foundational-conversation-ru",
        codebook_version="0.1.0",
        double_annotation_fraction=double_annotation_fraction,
        judgment_protocol=judgment_protocol,
        split_policy_required=split_policy_required,
        _legacy_frozen_split_contract=legacy_frozen_split_contract,
    )
    return created


def test_new_blind_reference_defaults_to_typed_split_policy(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="new-reference-default-split-policy",
        target_size=2,
        judgment_protocol="blind_ab_final_v1",
        split_policy_required=None,
        legacy_frozen_split_contract=False,
    )

    assert created.sampling_spec["split_policy_required"] is True
    assert created.sampling_spec["split_policy_state"] == "required_unfrozen"
    assert created.sampling_spec["split_strategy"] == "typed-policy-pending"
    listed = AnnotationWorkbenchService(db_session).list_units(created.id)
    assert {unit["split"] for unit in listed} == {"pending"}


def test_new_legacy_review_set_pins_snapshot_segmentation(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="legacy-review-with-snapshot-segmentation",
        target_size=2,
    )
    segmentation_run_id = created.sampling_spec["segmentation_run_id"]
    assert created.sampling_spec["segmentation_fingerprint"]
    units = AnnotationWorkbenchService(db_session).list_units(created.id)
    assert units
    for unit in units:
        membership = db_session.scalar(
            select(SegmentationMembership).where(
                SegmentationMembership.segmentation_run_id == segmentation_run_id,
                SegmentationMembership.revision_id == unit["revision_id"],
            )
        )
        assert membership is not None


def test_new_blind_reference_rejects_explicit_legacy_split_contract(
    db_session: Session, tmp_path: Path
) -> None:
    with pytest.raises(
        ValueError,
        match="new blind reference sets require a typed SplitUnitPolicy",
    ):
        annotation_set(
            db_session,
            tmp_path,
            name="new-reference-legacy-split-rejected",
            target_size=2,
            judgment_protocol="blind_ab_final_v1",
            split_policy_required=False,
            legacy_frozen_split_contract=False,
        )


def test_blind_task_judgments_require_explicit_final_completion(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="reference-ru-pilot-v1",
        double_annotation_fraction=1,
        target_size=1,
        judgment_protocol="blind_ab_final_v1",
    )
    service = AnnotationWorkbenchService(db_session)
    unit = service.list_units(created.id, limit=1)[0]
    assert unit["object_type"] == "anchor_message"
    assert unit["annotations"] == []
    assert set(unit["judgment_progress"]) == {"A", "B", "FINAL"}
    assert all(progress["completed"] == 0 for progress in unit["judgment_progress"].values())
    assert {
        judgment["slot"] for judgment in service.unit_context(unit["id"], "A")["judgments"]
    } == {"A"}
    assert {
        judgment["slot"] for judgment in service.unit_context(unit["id"], "B")["judgments"]
    } == {"B"}
    assert {
        judgment["slot"] for judgment in service.unit_context(unit["id"], "FINAL")["judgments"]
    } == {"A", "B", "FINAL"}

    with pytest.raises(ValueError, match="FINAL adjudication requires"):
        service.submit_task_judgment(
            unit["id"],
            "dialogue_act",
            "FINAL",
            status="ABSENT",
            annotator="adjudicator-c",
            annotations=[],
        )
    for task in created.sampling_spec["required_tasks"]:
        for slot, annotator in (("A", "annotator-a"), ("B", "annotator-b")):
            service.submit_task_judgment(
                unit["id"],
                task,
                slot,
                status="ABSENT",
                annotator=annotator,
                annotations=[],
            )
        service.submit_task_judgment(
            unit["id"],
            task,
            "FINAL",
            status="ABSENT",
            annotator="adjudicator-c",
            annotations=[],
        )
    statistics = service.statistics(created.id)
    assert statistics["confirmed_units"] == 1
    assert statistics["double_annotation"]["completed"] == 1
    assert statistics["agreement"]["stage"] == "independent_A_vs_B_pre_adjudication"
    assert statistics["agreement"]["comparable_unit_kinds"] == 6
    assert statistics["freeze_ready"] is True
    assert service.freeze(created.id).status == "frozen"


def test_present_judgment_preserves_duplicate_labels_at_different_spans(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="reference-ru-multiplicity-v1",
        target_size=1,
        judgment_protocol="blind_ab_final_v1",
    )
    service = AnnotationWorkbenchService(db_session)
    unit = service.list_units(created.id, limit=1)[0]
    text = unit["text"]
    midpoint = max(1, len(text) // 2)
    service.submit_task_judgment(
        unit["id"],
        "dialogue_act",
        "A",
        status="PRESENT",
        annotator="annotator-a",
        annotations=[
            {
                "kind": "dialogue_act",
                "value": {"label": "ASSERT"},
                "spans": [{"start_codepoint": 0, "end_codepoint": midpoint}],
            },
            {
                "kind": "dialogue_act",
                "value": {"label": "ASSERT"},
                "spans": [{"start_codepoint": midpoint, "end_codepoint": len(text)}],
            },
        ],
    )
    context = service.unit_context(unit["id"], "A")
    judgment = next(item for item in context["judgments"] if item["task"] == "dialogue_act")
    assert judgment["status"] == "PRESENT"
    assert len(judgment["annotations"]) == 2
    assert judgment["annotations"][0]["value"] == judgment["annotations"][1]["value"]
    assert (
        judgment["annotations"][0]["evidence"][0]["start_codepoint"]
        != judgment["annotations"][1]["evidence"][0]["start_codepoint"]
    )


def test_reference_sampling_scans_snapshot_and_context_resolves_reply_target(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="reference-ru-context-v1",
        target_size=2,
        judgment_protocol="blind_ab_final_v1",
    )
    assert created.sampling_spec["strategy"] == "whole-snapshot-multistrata-bottom-hash-v1"
    assert created.sampling_spec["sampling_scope"] == "complete_snapshot"
    assert created.sampling_spec["scanned_units"] == 2
    assert created.sampling_spec["eligible_units"] == 2
    assert created.sampling_spec["split_strategy"] == "deterministic-group-balanced-v2"
    service = AnnotationWorkbenchService(db_session)
    reply_unit = next(
        unit for unit in service.list_units(created.id) if unit["strata"]["has_explicit_reply"]
    )
    context = service.unit_context(reply_unit["id"], "A")
    assert sum(message["labelable"] for message in context["messages"]) == 1
    assert any(
        message["context_role"] == "reply_target" and not message["labelable"]
        for message in context["messages"]
    )
    with pytest.raises(ValueError, match="slot B"):
        service.unit_context(reply_unit["id"], "B")


def test_reference_sampling_pins_segmentation_across_later_segmentation_runs(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="reference-ru-segmentation-pinned-v1",
        target_size=2,
        judgment_protocol="blind_ab_final_v1",
    )
    service = AnnotationWorkbenchService(db_session)
    pinned_run_id = created.sampling_spec["segmentation_run_id"]
    before_units = service.list_units(created.id)
    before_context = service.unit_context(before_units[0]["id"], "A")

    later = SnapshotSegmentationService(db_session).build(created.snapshot_id, gap_hours=1)
    assert later.id != pinned_run_id
    db_session.commit()

    replayed = service.create_set(
        corpus_id=created.corpus_id,
        snapshot_id=created.snapshot_id,
        name=created.name,
        target_size=2,
        codebook_key=created.codebook_key,
        codebook_version=created.codebook_version,
        judgment_protocol="blind_ab_final_v1",
    )
    after_units = service.list_units(replayed.id)
    after_context = service.unit_context(after_units[0]["id"], "A")

    assert replayed.sampling_spec["segmentation_run_id"] == pinned_run_id
    assert [(row["id"], row["split"]) for row in after_units] == [
        (row["id"], row["split"]) for row in before_units
    ]
    assert after_context["episode_id"] == before_context["episode_id"]
    assert [row["message_id"] for row in after_context["messages"]] == [
        row["message_id"] for row in before_context["messages"]
    ]


def test_blind_queue_never_assigns_b_to_the_same_a_annotator(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="reference-ru-blind-queue-v1",
        target_size=1,
        double_annotation_fraction=1,
        judgment_protocol="blind_ab_final_v1",
    )
    service = AnnotationWorkbenchService(db_session)
    unit = service.list_units(created.id, limit=1)[0]
    for task in created.sampling_spec["required_tasks"]:
        service.submit_task_judgment(
            unit["id"],
            task,
            "A",
            status="ABSENT",
            annotator="annotator-a",
            annotations=[],
        )

    assert service.next_blind_reference_item(created.id, annotator="annotator-a") is None
    blind_b = service.next_blind_reference_item(created.id, annotator="annotator-b")
    assert blind_b is not None
    assert blind_b["slot"] == "B"
    assert blind_b["blind"] is True


def test_canonical_reference_pilot_requires_all_80_eligible_anchors(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="small-source-set",
        target_size=2,
        judgment_protocol="blind_ab_final_v1",
    )

    with pytest.raises(ValueError, match="required 80, found 2"):
        AnnotationWorkbenchService(db_session).create_reference_pilot(created.corpus_id)
    db_session.rollback()


def test_independent_judgments_require_distinct_humans_and_abstain_has_no_labels(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="reference-ru-independent-v1",
        target_size=1,
        double_annotation_fraction=1,
        judgment_protocol="blind_ab_final_v1",
    )
    service = AnnotationWorkbenchService(db_session)
    unit = service.list_units(created.id, limit=1)[0]
    service.submit_task_judgment(
        unit["id"],
        "dialogue_act",
        "A",
        status="ABSENT",
        annotator="annotator-a",
        annotations=[],
    )
    with pytest.raises(ValueError, match="distinct annotators"):
        service.submit_task_judgment(
            unit["id"],
            "dialogue_act",
            "B",
            status="ABSENT",
            annotator="annotator-a",
            annotations=[],
        )
    with pytest.raises(ValueError, match="cannot contain"):
        service.submit_task_judgment(
            unit["id"],
            "proposition",
            "A",
            status="ABSTAIN",
            annotator="annotator-a",
            annotations=[
                {
                    "kind": "proposition",
                    "value": {"type": "claim"},
                    "spans": [{"start_codepoint": 0, "end_codepoint": 1}],
                }
            ],
        )


@pytest.mark.parametrize(
    ("text", "sender", "eligible", "reason"),
    [
        ("Да", "Иван", True, "eligible"),
        ("the dose makes the poison", "Ivan", False, "no_cyrillic_text"),
        ("https://example.com", "Иван", False, "no_cyrillic_text"),
        ("", "Иван", False, "empty_or_attachment_only"),
        ("Иван вошёл в группу", "Системное сообщение", False, "system_event"),
    ],
)
def test_russian_reference_candidate_eligibility(
    text: str, sender: str, eligible: bool, reason: str
) -> None:
    message = Message(raw_metadata={"source_sender_name": sender})
    revision = MessageRevision(text=text)
    assert AnnotationWorkbenchService._russian_candidate_eligibility(message, revision) == (
        eligible,
        reason,
    )


def test_gold_v1_enforces_deterministic_double_annotation_cohort(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(
        db_session,
        tmp_path,
        name="gold-ru-v1",
        double_annotation_fraction=0.5,
    )
    service = AnnotationWorkbenchService(db_session)
    units = service.list_units(created.id)
    double_units = [unit for unit in units if unit["strata"]["double_annotation_required"]]
    assert len(double_units) == 1
    assert created.sampling_spec["double_annotation_required"] == 1

    for unit in units:
        annotation = service.add_annotation(
            unit["id"],
            kind="proposition",
            value={"type": "claim", "text": unit["text"]},
            spans=[{"start_codepoint": 0, "end_codepoint": len(unit["text"])}],
            annotator="annotator-a",
        )
        service.review(annotation.id, decision="confirmed", reviewer="reviewer-a")
    statistics = service.statistics(created.id)
    assert statistics["total_units"] == 2
    assert statistics["confirmed_units"] == 2
    assert statistics["double_annotation"] == {
        "required": 1,
        "completed": 0,
        "fraction": 0.5,
    }
    assert statistics["freeze_ready"] is False
    with pytest.raises(ValueError, match="two confirmed annotators"):
        service.freeze(created.id)

    double_unit = double_units[0]
    second = service.add_annotation(
        double_unit["id"],
        kind="proposition",
        value={"type": "claim", "text": double_unit["text"]},
        spans=[{"start_codepoint": 0, "end_codepoint": len(double_unit["text"])}],
        annotator="annotator-b",
    )
    service.review(second.id, decision="confirmed", reviewer="reviewer-b")
    statistics = service.statistics(created.id)
    assert statistics["double_annotation"]["completed"] == 1
    assert statistics["agreement"] == {
        "comparable_unit_kinds": 1,
        "exact": 1,
        "raw_rate": 1,
    }
    assert statistics["freeze_ready"] is True
    assert service.freeze(created.id).status == "frozen"


def test_annotation_set_requires_review_before_cryptographic_freeze(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(db_session, tmp_path)
    service = AnnotationWorkbenchService(db_session)
    units = service.list_units(created.id)
    assert len(units) == 2
    assert {unit["split"] for unit in units} <= {"train", "development", "test"}
    with pytest.raises(ValueError, match="confirmed annotation"):
        service.freeze(created.id)

    annotation_ids: list[str] = []
    for unit in units:
        annotation = service.add_annotation(
            unit["id"],
            kind="proposition",
            value={"type": "claim", "text": unit["text"]},
            spans=[{"start_codepoint": 0, "end_codepoint": len(unit["text"])}],
            annotator="annotator-a",
        )
        annotation_ids.append(annotation.id)
        service.review(annotation.id, decision="confirmed", reviewer="reviewer-b")
    frozen = service.freeze(created.id)
    assert frozen.status == "frozen"
    assert frozen.manifest_hash and len(frozen.manifest_hash) == 64
    exported = service.export(created.id)
    assert exported["manifest_hash"] == frozen.manifest_hash
    assert len(exported["units"]) == 2
    assert db_session.scalar(select(func.count()).select_from(AnnotationReview)) == 2
    assert all(
        annotation.status == "provisional"
        for annotation in db_session.scalars(
            select(Annotation).where(Annotation.id.in_(annotation_ids))
        )
    )


def test_adjudication_supersedes_without_destroying_original_annotation(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(db_session, tmp_path)
    service = AnnotationWorkbenchService(db_session)
    unit = service.list_units(created.id, limit=1)[0]
    original = service.add_annotation(
        unit["id"],
        kind="dialogue_act",
        value={"label": "ASSERT"},
        spans=[{"start_codepoint": 0, "end_codepoint": len(unit["text"])}],
        annotator="annotator-a",
    )
    service.review(original.id, decision="disputed", reviewer="reviewer-b")
    replacement = service.add_annotation(
        unit["id"],
        kind="dialogue_act",
        value={"label": "AGREE"},
        spans=[{"start_codepoint": 0, "end_codepoint": len(unit["text"])}],
        annotator="adjudicator-c",
        supersedes_annotation_id=original.id,
    )
    db_session.refresh(original)
    assert original.superseded_by == replacement.id
    assert db_session.get(Annotation, original.id) is not None
    link = db_session.scalar(
        select(AnnotationSetAnnotation).where(
            AnnotationSetAnnotation.annotation_id == replacement.id
        )
    )
    assert link is not None and link.role == "adjudicated"


def test_manual_annotation_rejects_out_of_bounds_evidence(
    db_session: Session, tmp_path: Path
) -> None:
    created = annotation_set(db_session, tmp_path)
    service = AnnotationWorkbenchService(db_session)
    unit = service.list_units(created.id, limit=1)[0]
    with pytest.raises(ValueError, match="outside"):
        service.add_annotation(
            unit["id"],
            kind="stance",
            value={"position": "support"},
            spans=[{"start_codepoint": 0, "end_codepoint": len(unit["text"]) + 1}],
            annotator="annotator-a",
        )


def test_frozen_gold_set_evaluates_versioned_analysis_run(
    db_session: Session, tmp_path: Path
) -> None:
    register_codebooks(db_session)
    corpus = Corpus(name="Evaluation pilot", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    imported = ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )
    run = DeterministicAnalyzer(db_session).analyze(corpus.id)
    service = AnnotationWorkbenchService(db_session)
    created = service.create_set(
        corpus_id=corpus.id,
        snapshot_id=imported.snapshot_id,
        name="gold-ru-evaluation-v0",
        target_size=1,
        codebook_key="foundational-conversation-ru",
        codebook_version="0.1.0",
    )
    unit = service.list_units(created.id, limit=1)[0]
    machine = next(
        annotation
        for annotation in db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "dialogue_act",
            )
        )
        if annotation.evidence[0]["revision_id"] == unit["revision_id"]
    )
    evidence = machine.evidence[0]
    human = service.add_annotation(
        unit["id"],
        kind="dialogue_act",
        value={"label": machine.value["label"]},
        spans=[
            {
                "start_codepoint": evidence["start_codepoint"],
                "end_codepoint": evidence["end_codepoint"],
            }
        ],
        annotator="annotator-a",
    )
    service.review(human.id, decision="confirmed", reviewer="reviewer-b")
    service.freeze(created.id)
    report = evaluate_frozen_set(db_session, created.id, run.id)
    assert report["annotation_set_manifest_hash"]
    assert report["by_kind"]["dialogue_act"]["true_positive"] >= 1
    assert report["span_exact_match"] == 1


def test_tone_census_protocol_hides_strata_and_rejects_bad_target_span(
    db_session: Session, tmp_path: Path
) -> None:
    from datetime import UTC, datetime, timedelta

    from tone_archive import build_tone_archive

    from prometheus_observatory.tone.facts import build_tone_facts

    register_codebooks(db_session)
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    created = AnnotationWorkbenchService(db_session).create_set(
        corpus_id=archive.corpus.id,
        snapshot_id=archive.snapshot.id,
        name="tone-census-invented",
        target_size=4,
        codebook_key="tone-ru",
        codebook_version="0.2.0",
        seed="tone-census-seed",
        required_tasks=["tone_key", "tone_of_thing"],
        judgment_protocol="single_reader_census_v1",
    )
    assert created.sampling_spec["strategy"] == "probability-by-cue-v1"
    assert created.sampling_spec["judgment_protocol"] == "single_reader_census_v1"
    units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == created.id)
        )
    )
    assert units
    assert all(unit.split == "census" for unit in units)
    service = AnnotationWorkbenchService(db_session)
    context = service.unit_context(units[0].id, "FINAL")
    assert "strata" not in context
    listed = service.list_units(created.id)
    assert listed
    assert all("strata" not in row for row in listed)
    assert all("cell" not in row for row in listed)
    assert context["context_policy"]["next_turns"] == 0
    assert all(row["context_role"] != "next" for row in context["messages"])
    revision_text = context["messages"][0]["text"]
    with pytest.raises(ValueError, match="target span"):
        service.submit_task_judgment(
            units[0].id,
            "tone_of_thing",
            "FINAL",
            status="PRESENT",
            annotator="owner-reader",
            annotations=[
                {
                    "kind": "tone_of_thing",
                    "value": {
                        "label": "хорошо",
                        "target_start": -1,
                        "target_end": 2,
                    },
                    "spans": [{"start_codepoint": 0, "end_codepoint": min(2, len(revision_text))}],
                }
            ],
        )
    service.submit_task_judgment(
        units[0].id,
        "tone_of_thing",
        "FINAL",
        status="PRESENT",
        annotator="owner-reader",
        annotations=[
            {
                "kind": "tone_of_thing",
                "value": {
                    "label": "хорошо",
                    "target_start": 0,
                    "target_end": min(4, len(revision_text)),
                },
                "spans": [{"start_codepoint": 0, "end_codepoint": min(4, len(revision_text))}],
            }
        ],
    )
    frozen_source = annotation_set(
        db_session,
        tmp_path,
        name="gold-for-drift-guard",
        judgment_protocol="legacy_review",
        split_policy_required=False,
    )
    with pytest.raises(ValueError, match="frozen"):
        service.create_reference_drift_protocol(
            created.id,
            original_slot="FINAL",
            sample_size=1,
            seed="drift",
            washout_period_seconds=1,
            cadence_seconds=1,
            first_repeat_after=datetime.now(UTC) + timedelta(days=1),
        )
    assert frozen_source.status == "draft"


def test_tone_reaction_move_shows_next_turn_and_hides_strata(db_session: Session) -> None:
    from tone_archive import build_tone_archive

    from prometheus_observatory.tone.facts import build_tone_facts

    register_codebooks(db_session)
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    created = AnnotationWorkbenchService(db_session).create_set(
        corpus_id=archive.corpus.id,
        snapshot_id=archive.snapshot.id,
        name="tone-reaction-move-invented",
        target_size=4,
        codebook_key="tone-ru",
        codebook_version="0.2.0",
        seed="tone-reaction-seed",
        required_tasks=["tone_reaction_move"],
        judgment_protocol="single_reader_census_v1",
    )
    assert created.sampling_spec["context_policy"]["next_turns"] == 1
    units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == created.id)
        )
    )
    last_id = archive.messages["10"].id
    unit = next(row for row in units if row.object_id != last_id)
    service = AnnotationWorkbenchService(db_session)
    context = service.unit_context(unit.id, "FINAL")
    assert "strata" not in context
    assert "cue_class" not in context
    assert context["context_policy"]["next_turns"] == 1
    assert any(row["context_role"] == "next" for row in context["messages"])


def test_frozen_census_set_accepts_reference_drift_protocol(db_session: Session) -> None:
    from datetime import UTC, datetime, timedelta

    from tone_archive import build_tone_archive

    from prometheus_observatory.tone.facts import build_tone_facts

    register_codebooks(db_session)
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    service = AnnotationWorkbenchService(db_session)
    created = service.create_set(
        corpus_id=archive.corpus.id,
        snapshot_id=archive.snapshot.id,
        name="tone-census-drift-invented",
        target_size=2,
        codebook_key="tone-ru",
        codebook_version="0.2.0",
        seed="tone-drift-seed",
        required_tasks=["tone_key"],
        judgment_protocol="single_reader_census_v1",
    )
    units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == created.id)
        )
    )
    assert units
    for unit in units:
        service.submit_task_judgment(
            unit.id,
            "tone_key",
            "FINAL",
            status="ABSENT",
            annotator="owner-reader",
            annotations=[],
        )
    frozen = service.freeze(created.id)
    assert frozen.status == "frozen"
    protocol = service.create_reference_drift_protocol(
        created.id,
        original_slot="FINAL",
        sample_size=1,
        seed="drift",
        washout_period_seconds=1,
        cadence_seconds=1,
        first_repeat_after=datetime.now(UTC) + timedelta(days=1),
    )
    assert protocol.source_annotation_set_id == created.id
    assert protocol.sentinel_manifest
    assert protocol.sentinel_manifest[0]["source_split"] == "census"


def test_census_create_set_requires_tone_facts(db_session: Session) -> None:
    from tone_archive import build_tone_archive

    register_codebooks(db_session)
    archive = build_tone_archive(db_session)
    with pytest.raises(ValueError, match="snapshot_tone_facts"):
        AnnotationWorkbenchService(db_session).create_set(
            corpus_id=archive.corpus.id,
            snapshot_id=archive.snapshot.id,
            name="tone-census-without-facts",
            target_size=2,
            codebook_key="tone-ru",
            codebook_version="0.2.0",
            seed="tone-missing-facts",
            required_tasks=["tone_key"],
            judgment_protocol="single_reader_census_v1",
        )
