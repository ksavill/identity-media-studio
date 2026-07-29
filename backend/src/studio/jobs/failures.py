"""Stable, user-facing classification for worker failures."""

from dataclasses import dataclass

import httpx

from studio.services.engine_select import EngineUnavailable


@dataclass(frozen=True)
class FailureInfo:
    code: str
    message: str
    remediation: str
    transient: bool = False


def classify_exception(exc: Exception) -> FailureInfo:
    message = f"{type(exc).__name__}: {exc}"
    lowered = str(exc).lower()

    if isinstance(exc, EngineUnavailable):
        guidance = " ".join(exc.guidance).strip()
        return FailureInfo(
            "engine_unavailable",
            message,
            guidance or "Configure or install the requested engine, then retry.",
        )
    if isinstance(exc, FileNotFoundError):
        return FailureInfo(
            "missing_asset",
            message,
            "Restore or re-upload the missing media or model asset before retrying.",
        )
    if isinstance(exc, (TimeoutError, ConnectionError, httpx.TimeoutException, httpx.NetworkError)):
        return FailureInfo(
            "service_temporarily_unavailable",
            message,
            "The dependency was temporarily unavailable. Studio will retry automatically.",
            transient=True,
        )
    if "429" in lowered or "rate limit" in lowered:
        return FailureInfo(
            "provider_rate_limited",
            message,
            "The provider rate limit was reached. Studio will retry automatically.",
            transient=True,
        )
    if any(
        marker in lowered
        for marker in ("returned 500", "returned 502", "returned 503", "returned 504")
    ):
        return FailureInfo(
            "provider_unavailable",
            message,
            "The provider reported a temporary server error. Studio will retry automatically.",
            transient=True,
        )
    if any(marker in lowered for marker in ("api key", "auth token", "credential")):
        return FailureInfo(
            "missing_credentials",
            message,
            "Configure the required provider credentials in Settings before retrying.",
        )
    if "out of memory" in lowered or "cuda oom" in lowered:
        return FailureInfo(
            "resource_exhausted",
            message,
            "Free GPU memory, reduce the workload, or restart the worker before retrying.",
        )
    if isinstance(exc, ValueError):
        return FailureInfo(
            "invalid_input",
            message,
            "Review the job inputs and related media state before retrying.",
        )
    if any(
        marker in lowered
        for marker in ("not found", "no source asset", "no proxy asset", "no master asset")
    ):
        return FailureInfo(
            "missing_input",
            message,
            "Restore, re-upload, or regenerate the missing prerequisite before retrying.",
        )
    return FailureInfo(
        "internal_error",
        message,
        "Review the technical detail and verify the job inputs and engine configuration before retrying.",
    )
