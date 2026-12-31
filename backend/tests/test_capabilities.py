from prometheus_observatory.capabilities import capability_inventory


def test_capability_inventory_keeps_lifecycle_dimensions_independent() -> None:
    inventory = capability_inventory()

    assert inventory.parent_ids == [f"NLP-{index:02d}" for index in range(1, 23)]
    assert inventory.counts["implementation_state"] == {"IMPLEMENTED": 37}
    feature_dependencies = next(record for record in inventory.children if record.id == "RUN-01-B1")
    assert feature_dependencies.implementation_state == "IMPLEMENTED"
    assert feature_dependencies.evaluation_state == "UNEVALUATED"
    assert feature_dependencies.promotion_state == "PROVISIONAL"
    assert "SemanticStateWorkbench.test.tsx" in feature_dependencies.tests
    assert "no embedding-to-TF-IDF fallback" in feature_dependencies.configuration
    segmentation = next(record for record in inventory.children if record.id == "RUN-02-B1")
    assert segmentation.implementation_state == "IMPLEMENTED"
    assert segmentation.evaluation_state == "UNEVALUATED"
    assert segmentation.promotion_state == "PROVISIONAL"
    assert "test_network_sequence.py" in segmentation.tests
    assert "legacy rows retained for compatibility" in segmentation.configuration
    population_provenance = next(
        record for record in inventory.children if record.id == "RUN-03-B1"
    )
    assert population_provenance.implementation_state == "IMPLEMENTED"
    assert population_provenance.evaluation_state == "UNEVALUATED"
    assert population_provenance.promotion_state == "PROVISIONAL"
    assert "test_experimental_dynamics.py" in population_provenance.tests
    assert "historical legacy edges remain intact" in population_provenance.configuration
    execution_provenance = next(
        record for record in inventory.children if record.id == "RUN-04-B1"
    )
    assert execution_provenance.implementation_state == "IMPLEMENTED"
    assert execution_provenance.evaluation_state == "UNEVALUATED"
    assert execution_provenance.promotion_state == "PROVISIONAL"
    assert "executions/compare" in " ".join(execution_provenance.implementation_evidence)
    assert "bitwise replay" in execution_provenance.configuration
    observation = next(record for record in inventory.children if record.id == "OBS-01-B1")
    assert observation.implementation_state == "IMPLEMENTED"
    assert observation.evaluation_state == "UNEVALUATED"
    assert observation.promotion_state == "PROVISIONAL"
    assert observation.producer == "hetaira.source-completeness.v3"
    assert "trust-gated documented export boundaries" in observation.configuration
    opportunity = next(record for record in inventory.children if record.id == "OBS-02-B1")
    assert opportunity.implementation_state == "IMPLEMENTED"
    assert opportunity.evaluation_state == "UNEVALUATED"
    assert opportunity.promotion_state == "PROVISIONAL"
    assert opportunity.producer == "hetaira.opportunity-policy.v2"
    assert "trustworthy pre-event membership" in opportunity.configuration
    survival = next(record for record in inventory.children if record.id == "FIX-03-C1")
    assert survival.tranche == "C"
    assert survival.implementation_state == "IMPLEMENTED"
    assert survival.evaluation_state == "REFERENCE_EVALUATED"
    assert survival.promotion_state == "PROVISIONAL"
    assert survival.producer == "interaction-dynamics@0.12.0"
    reply_evidence = next(record for record in inventory.children if record.id == "FIX-01-A")
    assert reply_evidence.implementation_state == "IMPLEMENTED"
    assert reply_evidence.evaluation_state == "UNEVALUATED"
    assert reply_evidence.promotion_state == "PROVISIONAL"
    assert reply_evidence.producer == "conversation-graph-rules-ru@0.8.0"
    argument_abstention = next(record for record in inventory.children if record.id == "FIX-02-A")
    assert argument_abstention.implementation_state == "IMPLEMENTED"
    assert argument_abstention.promotion_state == "PROVISIONAL"
    assert argument_abstention.producer == "argument-relation-rules@0.4.0"
    coordination = next(record for record in inventory.children if record.id == "FIX-04-C1")
    assert coordination.tranche == "C"
    assert coordination.implementation_state == "IMPLEMENTED"
    assert coordination.evaluation_state == "UNEVALUATED"
    assert coordination.producer == "interaction-dynamics@0.12.0"
    null_worlds = next(record for record in inventory.children if record.id == "STAT-01-C1")
    assert null_worlds.tranche == "C"
    assert null_worlds.implementation_state == "IMPLEMENTED"
    assert null_worlds.evaluation_state == "REFERENCE_EVALUATED"
    assert null_worlds.promotion_state == "PROVISIONAL"
    families = next(record for record in inventory.children if record.id == "STAT-02-C1")
    assert families.tranche == "C"
    assert families.implementation_state == "IMPLEMENTED"
    assert families.evaluation_state == "REFERENCE_EVALUATED"
    assert families.promotion_state == "PROVISIONAL"
    guarded_fits = next(record for record in inventory.children if record.id == "STAT-03-C1")
    assert guarded_fits.tranche == "C"
    assert guarded_fits.implementation_state == "IMPLEMENTED"
    assert guarded_fits.evaluation_state == "UNEVALUATED"
    assert guarded_fits.promotion_state == "PROVISIONAL"
    assert guarded_fits.producer == "hetaira.fit-eligibility.v2"
    bounded_execution = next(record for record in inventory.children if record.id == "OPS-01-D1")
    assert bounded_execution.tranche == "D"
    assert bounded_execution.implementation_state == "IMPLEMENTED"
    assert bounded_execution.method_role == "PRODUCTION"
    assert bounded_execution.evaluation_state == "REFERENCE_EVALUATED"
    assert bounded_execution.promotion_state == "PROVISIONAL"
    assert bounded_execution.audit_ids == ["AUD-03", "AUD-35"]
    assert bounded_execution.dependencies == ["RUN-01-B1", "RUN-03-B1"]
    assert any(
        "ops-01-analysis-scale-1m-5dc6b99.json" in item
        for item in bounded_execution.implementation_evidence
    )
    immutable_payloads = next(record for record in inventory.children if record.id == "OPS-02-D1")
    assert immutable_payloads.tranche == "D"
    assert immutable_payloads.implementation_state == "IMPLEMENTED"
    assert immutable_payloads.method_role == "PRODUCTION"
    assert immutable_payloads.evaluation_state == "REFERENCE_EVALUATED"
    assert immutable_payloads.promotion_state == "PROVISIONAL"
    assert immutable_payloads.audit_ids == ["AUD-36"]
    assert immutable_payloads.dependencies == ["RUN-01-B1", "RUN-03-B1", "OPS-01-D1"]
    assert immutable_payloads.implementation_commit == "8adec0a"
    assert "pgvector remains a deferred derived index" in immutable_payloads.configuration
    reply_features = next(
        record for record in inventory.children if record.id == "NLP-01-FEATURES-D1"
    )
    assert reply_features.tranche == "D"
    assert reply_features.implementation_state == "IMPLEMENTED"
    assert reply_features.method_role == "CHALLENGER"
    assert reply_features.evaluation_state == "UNEVALUATED"
    assert reply_features.promotion_state == "PROVISIONAL"
    language_routing = next(
        record for record in inventory.children if record.id == "NLP-03-LANGUAGE-D1"
    )
    assert language_routing.tranche == "D"
    assert language_routing.implementation_state == "IMPLEMENTED"
    assert language_routing.method_role == "BASELINE"
    assert language_routing.evaluation_state == "UNEVALUATED"
    assert language_routing.promotion_state == "PROVISIONAL"
    assert language_routing.producer == "hetaira.language-routing.v2"
    semantic_change = next(record for record in inventory.children if record.id == "SEM-01-D1")
    assert semantic_change.tranche == "D"
    assert semantic_change.parent_id == "NLP-11"
    assert semantic_change.implementation_state == "IMPLEMENTED"
    assert semantic_change.evaluation_state == "UNEVALUATED"
    assert semantic_change.promotion_state == "PROVISIONAL"
    assert "LAB-01-D1" in semantic_change.dependencies
    semantic_identity = next(record for record in inventory.children if record.id == "DOM-01-D1")
    assert semantic_identity.tranche == "D"
    assert semantic_identity.parent_id == "NLP-22"
    assert semantic_identity.implementation_state == "IMPLEMENTED"
    assert semantic_identity.method_role == "PRODUCTION"
    assert semantic_identity.evaluation_state == "UNEVALUATED"
    assert semantic_identity.promotion_state == "PROVISIONAL"
    assert semantic_identity.audit_ids == ["AUD-29"]
    stance_trajectories = next(
        record for record in inventory.children if record.id == "DOM-02-D1"
    )
    assert stance_trajectories.tranche == "D"
    assert stance_trajectories.parent_id == "NLP-15"
    assert stance_trajectories.implementation_state == "IMPLEMENTED"
    assert stance_trajectories.method_role == "PRODUCTION"
    assert stance_trajectories.evaluation_state == "UNEVALUATED"
    assert stance_trajectories.promotion_state == "PROVISIONAL"
    assert stance_trajectories.audit_ids == ["AUD-29"]
    assert "OBS-03" in stance_trajectories.dependencies
    outcomes = next(record for record in inventory.children if record.id == "DOM-03-D1")
    assert outcomes.tranche == "D"
    assert outcomes.parent_id == "NLP-17"
    assert outcomes.implementation_state == "IMPLEMENTED"
    assert outcomes.method_role == "PRODUCTION"
    assert outcomes.evaluation_state == "UNEVALUATED"
    assert outcomes.promotion_state == "PROVISIONAL"
    assert outcomes.audit_ids == ["AUD-31", "AUD-32"]
    assert outcomes.dependencies == ["RUN-02-B1", "DOM-01-D1", "LAB-03-D1"]
    knowledge_flow = next(record for record in inventory.children if record.id == "DOM-04-D1")
    assert knowledge_flow.tranche == "D"
    assert knowledge_flow.parent_id == "NLP-09"
    acquisition = next(record for record in inventory.children if record.id == "REF-01-D1")
    assert acquisition.tranche == "D"
    assert acquisition.implementation_state == "IMPLEMENTED"
    assert acquisition.method_role == "PRODUCTION"
    assert acquisition.evaluation_state == "UNEVALUATED"
    assert acquisition.promotion_state == "PROVISIONAL"
    assert acquisition.audit_ids == ["AUD-38", "AUD-39"]
    assert acquisition.dependencies == ["RUN-02-B1", "NLP-01-FEATURES-D1"]
    domain_holdouts = next(record for record in inventory.children if record.id == "REF-01-D2")
    assert domain_holdouts.tranche == "D"
    assert domain_holdouts.implementation_state == "IMPLEMENTED"
    assert domain_holdouts.method_role == "PRODUCTION"
    assert domain_holdouts.evaluation_state == "UNEVALUATED"
    assert domain_holdouts.promotion_state == "PROVISIONAL"
    assert domain_holdouts.audit_ids == ["AUD-39"]
    assert domain_holdouts.dependencies == ["RUN-02-B1", "REF-01-D1"]
    promotion = next(record for record in inventory.children if record.id == "REF-02-D1")
    assert promotion.tranche == "D"
    assert promotion.implementation_state == "IMPLEMENTED"
    assert promotion.method_role == "PRODUCTION"
    assert promotion.evaluation_state == "UNEVALUATED"
    assert promotion.promotion_state == "PROVISIONAL"
    assert promotion.audit_ids == ["AUD-01", "AUD-39"]
    assert promotion.dependencies == ["REF-01-D1", "REF-04-D1", "LAB-03-D1"]
    assert knowledge_flow.implementation_state == "IMPLEMENTED"
    assert knowledge_flow.method_role == "PRODUCTION"
    assert knowledge_flow.evaluation_state == "UNEVALUATED"
    assert knowledge_flow.promotion_state == "PROVISIONAL"
    assert knowledge_flow.audit_ids == ["AUD-28", "AUD-30"]
    assert knowledge_flow.dependencies == [
        "RUN-02-B1",
        "OBS-02-B1",
        "DOM-01-D1",
        "DOM-03-D1",
        "LAB-03-D1",
    ]
    reference_drift = next(record for record in inventory.children if record.id == "REF-03-D1")
    assert reference_drift.tranche == "D"
    assert reference_drift.implementation_state == "IMPLEMENTED"
    assert reference_drift.evaluation_state == "UNEVALUATED"
    assert reference_drift.promotion_state == "PROVISIONAL"
    split_policy = next(record for record in inventory.children if record.id == "REF-04-D1")
    assert split_policy.tranche == "D"
    assert split_policy.implementation_state == "IMPLEMENTED"
    assert split_policy.evaluation_state == "UNEVALUATED"
    assert "DOM-01-D1" in split_policy.dependencies
    chronological = next(record for record in inventory.children if record.id == "REF-05-D1")
    assert chronological.tranche == "D"
    assert chronological.implementation_state == "IMPLEMENTED"
    assert chronological.evaluation_state == "UNEVALUATED"
    assert chronological.producer == "chronological-evaluation@0.2.0"
    assert chronological.dependencies == [
        "REF-02",
        "REF-03-D1",
        "REF-04-D1",
        "OBS-03",
        "LAB-03-D1",
    ]
    recovery_lab = next(record for record in inventory.children if record.id == "LAB-01-D1")
    assert recovery_lab.tranche == "D"
    assert recovery_lab.implementation_state == "IMPLEMENTED"
    assert recovery_lab.method_role == "PRODUCTION"
    assert recovery_lab.evaluation_state == "UNEVALUATED"
    assert recovery_lab.promotion_state == "PROVISIONAL"
    assert recovery_lab.producer == "recovery-lab@0.3.0"
    assert {"AUD-17", "AUD-20", "AUD-26"} <= set(recovery_lab.audit_ids)
    specification_lab = next(record for record in inventory.children if record.id == "LAB-02-D1")
    assert specification_lab.tranche == "D"
    assert specification_lab.implementation_state == "IMPLEMENTED"
    assert specification_lab.method_role == "PRODUCTION"
    assert specification_lab.evaluation_state == "UNEVALUATED"
    assert specification_lab.promotion_state == "PROVISIONAL"
    assert specification_lab.producer == "specification-family@0.2.0"
    assert {"AUD-24", "AUD-25"} <= set(specification_lab.audit_ids)
    uncertainty_lab = next(record for record in inventory.children if record.id == "LAB-03-D1")
    assert uncertainty_lab.tranche == "D"
    assert uncertainty_lab.implementation_state == "IMPLEMENTED"
    assert uncertainty_lab.method_role == "PRODUCTION"
    assert uncertainty_lab.evaluation_state == "UNEVALUATED"
    assert uncertainty_lab.promotion_state == "PROVISIONAL"
    assert uncertainty_lab.producer == "measurement-uncertainty-input@0.2.0"
    assert uncertainty_lab.audit_ids == ["AUD-23"]
    topic_state_lab = next(record for record in inventory.children if record.id == "LAB-04-D1")
    assert topic_state_lab.tranche == "D"
    assert topic_state_lab.implementation_state == "IMPLEMENTED"
    assert topic_state_lab.method_role == "PRODUCTION"
    assert topic_state_lab.evaluation_state == "UNEVALUATED"
    assert topic_state_lab.promotion_state == "PROVISIONAL"
    assert topic_state_lab.audit_ids == ["AUD-13", "AUD-14", "AUD-17", "AUD-18"]
    assert topic_state_lab.producer == "semantic-state-dynamics@0.19.0"
    assert "LAB-01-D1" in topic_state_lab.dependencies
    network_lab = next(record for record in inventory.children if record.id == "LAB-05-D1")
    assert network_lab.tranche == "D"
    assert network_lab.implementation_state == "IMPLEMENTED"
    assert network_lab.method_role == "PRODUCTION"
    assert network_lab.evaluation_state == "UNEVALUATED"
    assert network_lab.promotion_state == "PROVISIONAL"
    assert network_lab.audit_ids == ["AUD-10", "AUD-19", "AUD-20", "AUD-21"]
    assert network_lab.producer == "network-sequence-dynamics@0.14.0"
    assert network_lab.dependencies == ["RUN-02-B1", "OBS-02-B1", "STAT-02-C1", "LAB-01-D1"]
    validity = next(record for record in inventory.children if record.id == "UI-01-A")
    assert validity.implementation_state == "IMPLEMENTED"
    assert validity.method_role == "PRODUCTION"
    assert validity.evaluation_state == "UNEVALUATED"
    assert validity.promotion_state == "PROVISIONAL"
    assert validity.implementation_commit is None
    assert "RecoveryLabWorkbench.tsx" in validity.implementation_evidence
    assert "ArtifactDetails.test.tsx" in validity.tests
    reliability = next(record for record in inventory.children if record.id == "REL-01-A")
    assert reliability.implementation_state == "IMPLEMENTED"
    assert reliability.evaluation_state == "UNEVALUATED"
    assert reliability.promotion_state == "PROVISIONAL"
    assert "PostgreSQL 18 + pgvector" in reliability.configuration
    assert "e16d203ab7c4" in reliability.implementation_evidence
    assert "e4f5a6b7c8d9" in reliability.implementation_evidence
    assert "b7c8d9e0f1a2" in reliability.implementation_evidence
    assert ".github/workflows/reliability-gates.yml" in reliability.implementation_evidence
    assert "scripts/run_recovery_gate.py" in reliability.implementation_evidence
    assert "scripts/run_operator_corpus_gate.py" in reliability.implementation_evidence
    assert any("reasoning graph provenance" in test for test in reliability.tests)
    assert any("million-message" in test for test in reliability.tests)
    assert any("full-corpus/local-model" in test for test in reliability.tests)
    assert any("UNKNOWN provenance" in test for test in reliability.tests)
