from __future__ import annotations

import numpy as np

from prometheus_observatory.experimental_lab.frontier_bt import (
    BT_ALGORITHM,
    L2_REG,
    fit_bradley_terry,
    fit_bradley_terry_fit,
)


def test_newman_recovers_ranking_and_records_algorithm_metadata() -> None:
    people = ["a", "b", "c"]
    comparisons = [("a", "b")] * 12 + [("a", "c")] * 10 + [("b", "c")] * 8
    fit = fit_bradley_terry_fit(people, comparisons)
    scores = fit_bradley_terry(people, comparisons)
    assert scores == fit.scores
    assert scores["a"] > scores["b"] > scores["c"]
    assert abs(sum(scores.values()) - 1.0) < 1e-12
    assert fit.algorithm == BT_ALGORITHM
    assert fit.converged is True
    assert fit.iterations >= 1
    assert fit.max_abs_delta >= 0.0
    assert np.isfinite(fit.loglik)


def test_empty_comparisons_are_equal_and_small_n_contracts() -> None:
    equal = fit_bradley_terry(["a", "b", "c"], [])
    assert equal == {"a": 1.0 / 3.0, "b": 1.0 / 3.0, "c": 1.0 / 3.0}
    assert fit_bradley_terry([], []) == {}
    assert fit_bradley_terry(["solo"], []) == {"solo": 1.0}
    empty_fit = fit_bradley_terry_fit(["a", "b"], [])
    assert empty_fit.identification == "regularized_disconnected"
    assert empty_fit.identified is False


def test_disconnected_observed_graph_is_labelled_regularized() -> None:
    fit = fit_bradley_terry_fit(["a", "b", "c"], [("a", "b")] * 4)
    assert fit.identified is False
    assert fit.identification == "regularized_disconnected"
    assert fit.scores["a"] > fit.scores["b"]
    connected = fit_bradley_terry_fit(
        ["a", "b", "c"],
        [("a", "b"), ("b", "c"), ("c", "a"), ("a", "c"), ("b", "a")],
    )
    assert connected.identified is True
    assert connected.identification == "identified"


def test_ridge_once_is_symmetric_half_l2_not_stacked() -> None:
    people = ["a", "b"]
    comparisons = [("a", "b")] * 6
    fit = fit_bradley_terry_fit(people, comparisons, l2=L2_REG)
    # Directed ridge-once adds l2/2 in both directions and never seeds wins with l2.
    w_ab = 6.0 + L2_REG / 2.0
    w_ba = L2_REG / 2.0
    pi = np.array([fit.scores["a"], fit.scores["b"]], dtype=float)
    numer_a = w_ab * pi[1] / (pi[0] + pi[1])
    denom_a = w_ba / (pi[0] + pi[1])
    updated_a = numer_a / denom_a
    numer_b = w_ba * pi[0] / (pi[0] + pi[1])
    denom_b = w_ab / (pi[0] + pi[1])
    updated_b = numer_b / denom_b
    total = updated_a + updated_b
    assert abs(updated_a / total - fit.scores["a"]) < 1e-9
    stacked_wins_a = L2_REG + 6.0 + L2_REG / 2.0
    stacked_wins_b = L2_REG + L2_REG / 2.0
    assert stacked_wins_a != w_ab + w_ba
    assert stacked_wins_b != w_ba + w_ab
    swapped = fit_bradley_terry_fit(people, [("b", "a")] * 6, l2=L2_REG)
    assert abs(swapped.scores["a"] - fit.scores["b"]) < 1e-12
    assert abs(swapped.scores["b"] - fit.scores["a"]) < 1e-12
