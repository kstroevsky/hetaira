"""Opt-in experimental laboratory. Default OFF; V-EL-5 gate on every run and read."""

from .gate import (
    CONSENT_TEXT_VERSION,
    RULES_VERSION,
    LabBannedOutputError,
    LabConflictError,
    LabConsentError,
    LabDisabledError,
    LabNotFoundError,
    LabSubmoduleDisabledError,
    sanitize_lab_payload,
)
from .service import (
    get_clinical,
    get_cognitive,
    get_lab_settings,
    get_latest_run,
    get_rankings,
    get_sensitivities,
    run_experimental_lab,
    update_lab_settings,
)

__all__ = [
    "CONSENT_TEXT_VERSION",
    "RULES_VERSION",
    "LabBannedOutputError",
    "LabConflictError",
    "LabConsentError",
    "LabDisabledError",
    "LabNotFoundError",
    "LabSubmoduleDisabledError",
    "get_clinical",
    "get_cognitive",
    "get_lab_settings",
    "get_latest_run",
    "get_rankings",
    "get_sensitivities",
    "run_experimental_lab",
    "sanitize_lab_payload",
    "update_lab_settings",
]
