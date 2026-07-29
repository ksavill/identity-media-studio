from datetime import UTC, datetime

from studio.services import security_events as se


def test_classify_rules_cover_expected_categories():
    assert se.classify("face_replacement_emergency_disabled") == se.Classification(
        "administration", "critical"
    )
    assert se.classify("subject_identity_deletion_requested").category == "destructive"
    assert se.classify("processing_quota_denied") == se.Classification(
        "policy_denial", "warning"
    )
    assert se.classify("api_token_created").category == "credential"
    assert se.classify("password_changed") == se.Classification("credential", "warning")
    assert se.classify("asset_share_created").category == "access"
    assert se.classify("face_replacement_requested").category == "high_risk"
    # Non-security actions are ignored.
    assert se.classify("identity_created") is None
    assert se.classify("") is None
    assert se.classify(None) is None


def test_security_action_names_filters_and_sorts():
    names = se.security_action_names(
        ["identity_created", "api_token_created", "emergency_disabled", "identity_created"]
    )
    assert names == ["api_token_created", "emergency_disabled"]


def test_build_alerts_flags_critical_and_denial_spikes():
    now = datetime(2026, 7, 24, 12, tzinfo=UTC)
    critical = [{"action": "emergency_disabled"}, {"action": "face_replacement_emergency_disabled"}]
    alerts = se._build_alerts(
        critical_events=critical,
        denial_count=30,
        denial_alert_threshold=25,
        detected_at=now,
        window_hours=24,
    )
    codes = {alert["code"] for alert in alerts}
    assert "security_critical_events" in codes
    assert "security_policy_denial_spike" in codes
    critical_alert = next(a for a in alerts if a["code"] == "security_critical_events")
    assert critical_alert["severity"] == "critical"
    assert critical_alert["evidence"]["count"] == 2


def test_build_alerts_quiet_when_below_thresholds():
    now = datetime(2026, 7, 24, 12, tzinfo=UTC)
    assert (
        se._build_alerts(
            critical_events=[],
            denial_count=5,
            denial_alert_threshold=25,
            detected_at=now,
            window_hours=24,
        )
        == []
    )


def test_metric_counts_emits_category_and_severity_dimensions():
    snapshot = {
        "totals_by_category": {"access": 3, "credential": 1},
        "totals_by_severity": {"info": 2, "notice": 2},
    }
    counts = se.metric_counts(snapshot)
    assert ("category", "access", 3) in counts
    assert ("severity", "notice", 2) in counts
    assert len(counts) == 4
