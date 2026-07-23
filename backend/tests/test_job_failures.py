from studio.jobs.failures import classify_exception


def test_failure_classifier_separates_transient_and_permanent_errors():
    timeout = classify_exception(TimeoutError("provider timed out"))
    assert timeout.code == "service_temporarily_unavailable"
    assert timeout.transient is True

    missing = classify_exception(FileNotFoundError("local://missing.wav"))
    assert missing.code == "missing_asset"
    assert missing.transient is False
    assert "Restore or re-upload" in missing.remediation

    invalid = classify_exception(ValueError("segment is outside the audio"))
    assert invalid.code == "invalid_input"
    assert invalid.transient is False


def test_failure_classifier_recognizes_provider_retry_signals():
    rate_limit = classify_exception(RuntimeError("OpenAI returned 429: rate limit"))
    assert rate_limit.code == "provider_rate_limited"
    assert rate_limit.transient is True

    unavailable = classify_exception(RuntimeError("OpenAI returned 503: unavailable"))
    assert unavailable.code == "provider_unavailable"
    assert unavailable.transient is True
