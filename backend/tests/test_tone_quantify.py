from __future__ import annotations

from prometheus_observatory.tone.quantify import (
    adjusted_count,
    census_share,
    classify_and_count,
    form18_adjusted_prevalence,
    manski_unresolved_bounds,
    pacc,
    rogan_gladen,
    single_message_badge,
)


def test_form18_rogan_gladen_clips_and_is_not_published() -> None:
    assert rogan_gladen(0.20, 0.70, 0.95) is not None
    raw = classify_and_count(8, 100)
    assert raw["p_raw"] == 0.08
    assert raw["published"] is False
    adj = adjusted_count(0.08, 0.70, 0.95)
    assert adj["p_adj"] is not None
    assert 0.0 <= adj["p_adj"] <= 1.0
    assert adj["published"] is False
    diagnostic = form18_adjusted_prevalence(
        p_raw=0.08,
        sensitivity_hits=70,
        sensitivity_n=100,
        specificity_hits=95,
        specificity_n=100,
        seed="form18-test",
        draws=400,
    )
    assert diagnostic["published"] is False
    assert diagnostic["role"] == "method_page_diagnostic"
    assert diagnostic["p_adj_median"] is not None
    assert diagnostic["p_adj_p05"] <= diagnostic["p_adj_median"] <= diagnostic["p_adj_p95"]


def test_pacc_and_census_share_stay_separate() -> None:
    guessed = pacc([0.1, 0.2, 0.8, 0.9], 0.7, 0.95)
    assert guessed["method"] == "pacc"
    assert guessed["published"] is False
    cells = {
        "act": {"N": 20, "n": 10, "a": 4, "b": 4, "u": 2},
        "sharp": {"N": 20, "n": 10, "a": 1, "b": 8, "u": 1},
        "play": {"N": 20, "n": 10, "a": 6, "b": 3, "u": 1},
        "none": {"N": 40, "n": 20, "a": 2, "b": 10, "u": 8},
    }
    published = census_share(cells, seed="form03-q", reading_count=150)
    assert published["source"] == "census"
    assert published["classify_and_count_used"] is False
    assert published["manski_upper"] >= published["manski_lower"]
    blocked = census_share(cells, seed="form03-q", reading_count=40)
    assert blocked["part_share_allowed"] is False
    assert blocked["published"] is False


def test_manski_never_imputes_unresolved_as_zero() -> None:
    bounds = manski_unresolved_bounds(marked=4, unmarked=4, unresolved=2)
    assert bounds["manski_lower"] == 0.4
    assert bounds["manski_upper"] == 0.6
    assert bounds["imputed_as_zero"] is False
    assert bounds["silence_is_consensus"] is False


def test_form01_never_labels_a_single_message() -> None:
    badge = single_message_badge("msg-invented-1", {"label": "в шутку"})
    assert badge["badge"] is None
    assert badge["allowed"] is False
    assert badge["form"] == "FORM-01"
