from __future__ import annotations

import numpy as np
import pytest

from prometheus_observatory.person_profiles.psych.questionnaires import (
    cronbach_alpha,
    mcdonald_omega,
)


def test_mcdonald_omega_fails_closed_on_single_respondent_and_short_n() -> None:
    with pytest.raises(ValueError, match="mcdonald_omega_unidentified_single_respondent"):
        mcdonald_omega(np.array([1.0, 2.0, 3.0, 4.0]))
    with pytest.raises(ValueError, match="mcdonald_omega_unidentified_single_respondent"):
        mcdonald_omega(np.array([[1.0, 2.0, 3.0, 5.0]]))
    short = np.arange(29 * 4, dtype=float).reshape(29, 4)
    with pytest.raises(ValueError, match="mcdonald_omega_unidentified_single_respondent"):
        mcdonald_omega(short)


def test_mcdonald_omega_is_not_cronbach_alpha_on_multi_respondent_matrix() -> None:
    rng = np.random.default_rng(20270101)
    latent = rng.normal(size=40)
    noise = rng.normal(scale=0.35, size=(40, 5))
    matrix = latent[:, None] + noise
    omega = mcdonald_omega(matrix)
    alpha = cronbach_alpha(matrix)
    assert omega is not None
    assert alpha is not None
    assert 0.0 <= omega <= 0.999
    assert omega != alpha
