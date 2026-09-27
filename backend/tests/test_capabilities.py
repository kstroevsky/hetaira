from prometheus_observatory.capabilities import capability_inventory


def test_capability_inventory_keeps_lifecycle_dimensions_independent() -> None:
    inventory = capability_inventory()

    assert inventory.parent_ids == [f"NLP-{index:02d}" for index in range(1, 23)]
    assert inventory.counts["implementation_state"] == {"IMPLEMENTED": 4, "PARTIAL": 16}
    survival = next(record for record in inventory.children if record.id == "FIX-03-C1")
    assert survival.tranche == "C"
    assert survival.evaluation_state == "REFERENCE_EVALUATED"
    coordination = next(record for record in inventory.children if record.id == "FIX-04-C1")
    assert coordination.tranche == "C"
    assert coordination.implementation_state == "PARTIAL"
    assert coordination.evaluation_state == "UNEVALUATED"
    null_worlds = next(record for record in inventory.children if record.id == "STAT-01-C1")
    assert null_worlds.tranche == "C"
    assert null_worlds.implementation_state == "PARTIAL"
    assert null_worlds.evaluation_state == "REFERENCE_EVALUATED"
    families = next(record for record in inventory.children if record.id == "STAT-02-C1")
    assert families.tranche == "C"
    assert families.implementation_state == "PARTIAL"
    assert families.evaluation_state == "REFERENCE_EVALUATED"
    guarded_fits = next(record for record in inventory.children if record.id == "STAT-03-C1")
    assert guarded_fits.tranche == "C"
    assert guarded_fits.implementation_state == "PARTIAL"
    assert guarded_fits.evaluation_state == "UNEVALUATED"
    assert guarded_fits.promotion_state == "PROVISIONAL"
    reply_features = next(
        record for record in inventory.children if record.id == "NLP-01-FEATURES-D1"
    )
    assert reply_features.tranche == "D"
    assert reply_features.implementation_state == "PARTIAL"
    assert reply_features.method_role == "CHALLENGER"
    assert reply_features.evaluation_state == "REFERENCE_EVALUATED"
    assert reply_features.promotion_state == "PROVISIONAL"
    language_routing = next(
        record for record in inventory.children if record.id == "NLP-03-LANGUAGE-D1"
    )
    assert language_routing.tranche == "D"
    assert language_routing.implementation_state == "PARTIAL"
    assert language_routing.method_role == "BASELINE"
    assert language_routing.evaluation_state == "UNEVALUATED"
    assert language_routing.promotion_state == "PROVISIONAL"
    semantic_change = next(record for record in inventory.children if record.id == "SEM-01-D1")
    assert semantic_change.tranche == "D"
    assert semantic_change.parent_id == "NLP-11"
    assert semantic_change.implementation_state == "PARTIAL"
    assert semantic_change.evaluation_state == "UNEVALUATED"
    assert semantic_change.promotion_state == "PROVISIONAL"
    validity = next(record for record in inventory.children if record.id == "UI-01-A")
    assert validity.implementation_state == "PARTIAL"
    assert validity.method_role == "PRODUCTION"
    assert validity.evaluation_state == "UNEVALUATED"
    assert validity.promotion_state == "PROVISIONAL"
    assert validity.implementation_commit is None
