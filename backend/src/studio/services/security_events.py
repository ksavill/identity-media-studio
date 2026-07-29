"""Administrative security-event review over the existing audit log.

This does not introduce a second event stream. It classifies security-relevant
actions already recorded in the tamper-evident audit log and derives spike alerts so
an administrator can review authentication, access, credential, destructive, and
high-risk activity in one place.

Classification is rule-based (keyword rules over the action name) rather than a fixed
allow-list, so newly added security-relevant actions are covered without edits.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import AuditEvent

# Severity ordering for aggregation and alerting.
SEVERITY_ORDER = {"info": 0, "notice": 1, "warning": 2, "critical": 3}


@dataclass(frozen=True)
class Classification:
    category: str
    severity: str


# Ordered (predicate-substring, category, severity). The first matching rule wins, so
# more specific/dangerous rules are listed first.
_RULES: tuple[tuple[str, str, str], ...] = (
    ("emergency_disabled", "administration", "critical"),
    ("takedown", "administration", "critical"),
    ("legal_hold", "administration", "warning"),
    ("_denied", "policy_denial", "warning"),
    ("_blocked", "policy_denial", "warning"),
    ("_rejected", "policy_denial", "notice"),
    ("preflight_blocked", "policy_denial", "warning"),
    ("api_token_created", "credential", "notice"),
    ("api_token_revoked", "credential", "notice"),
    ("password", "credential", "warning"),
    ("sessions_revoked", "authentication", "notice"),
    ("service_account", "credential", "notice"),
    ("audit_export", "administration", "notice"),
    ("audit_retention", "administration", "info"),
    ("deletion_request", "destructive", "warning"),
    ("_deleted", "destructive", "warning"),
    ("_purged", "destructive", "warning"),
    ("emergency", "administration", "warning"),
    ("face_replacement", "high_risk", "notice"),
    ("_replaced", "high_risk", "notice"),
    ("share_created", "access", "notice"),
    ("asset_downloaded", "access", "info"),
    ("external_review", "access", "notice"),
    ("media_viewed", "access", "info"),
    ("settings_updated", "administration", "notice"),
)


def classify(action: str) -> Classification | None:
    """Return the security classification for an audit action, or None if it is not
    security-relevant."""
    name = (action or "").strip().lower()
    if not name:
        return None
    for needle, category, severity in _RULES:
        if needle in name:
            return Classification(category=category, severity=severity)
    return None


def security_action_names(candidates: list[str]) -> list[str]:
    """Subset of action names that classify as security-relevant (sorted, unique)."""
    return sorted({name for name in candidates if classify(name) is not None})


async def _known_actions(session: AsyncSession, since: datetime) -> list[str]:
    rows = await session.execute(
        sa.select(AuditEvent.action).where(AuditEvent.created_at >= since).distinct()
    )
    return [row[0] for row in rows]


async def review(
    session: AsyncSession,
    *,
    now: datetime | None = None,
    window_hours: int = 24,
    recent_limit: int = 100,
    denial_alert_threshold: int = 25,
) -> dict:
    """One administrator security-review snapshot over the audit window."""
    current = now or datetime.now(UTC)
    since = current - timedelta(hours=window_hours)

    # Only query actions that are actually security-relevant (bounded IN list derived
    # from the distinct actions present in the window).
    present = await _known_actions(session, since)
    security_actions = security_action_names(present)

    by_category: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    recent: list[dict] = []
    critical_events: list[dict] = []
    denial_count = 0

    if security_actions:
        rows = await session.execute(
            sa.select(
                AuditEvent.action,
                AuditEvent.actor,
                AuditEvent.entity_type,
                AuditEvent.entity_id,
                AuditEvent.created_at,
            )
            .where(
                AuditEvent.created_at >= since,
                AuditEvent.action.in_(security_actions),
            )
            .order_by(AuditEvent.created_at.desc())
        )
        for action, actor, entity_type, entity_id, created_at in rows:
            classification = classify(action)
            if classification is None:
                continue
            by_category[classification.category] = (
                by_category.get(classification.category, 0) + 1
            )
            by_severity[classification.severity] = (
                by_severity.get(classification.severity, 0) + 1
            )
            if classification.category == "policy_denial":
                denial_count += 1
            entry = {
                "action": action,
                "category": classification.category,
                "severity": classification.severity,
                "actor": actor,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "created_at": created_at,
            }
            if len(recent) < recent_limit:
                recent.append(entry)
            if classification.severity == "critical":
                critical_events.append(entry)

    alerts = _build_alerts(
        critical_events=critical_events,
        denial_count=denial_count,
        denial_alert_threshold=denial_alert_threshold,
        detected_at=current,
        window_hours=window_hours,
    )

    return {
        "generated_at": current,
        "window_hours": window_hours,
        "totals_by_category": dict(sorted(by_category.items())),
        "totals_by_severity": dict(sorted(by_severity.items())),
        "alerts": alerts,
        "recent": recent,
    }


def _build_alerts(
    *,
    critical_events: list[dict],
    denial_count: int,
    denial_alert_threshold: int,
    detected_at: datetime,
    window_hours: int,
) -> list[dict]:
    alerts: list[dict] = []
    if critical_events:
        actions = sorted({event["action"] for event in critical_events})
        alerts.append(
            {
                "code": "security_critical_events",
                "severity": "critical",
                "title": "Critical security events recorded",
                "summary": (
                    f"{len(critical_events)} critical security event(s) in the last "
                    f"{window_hours}h."
                ),
                "detected_at": detected_at,
                "evidence": {"count": len(critical_events), "actions": actions},
                "remediation": [
                    "Confirm each emergency disable or takedown was intentional.",
                    "Review the linked audit records.",
                ],
            }
        )
    if denial_count >= denial_alert_threshold:
        alerts.append(
            {
                "code": "security_policy_denial_spike",
                "severity": "warning",
                "title": "Elevated policy denials",
                "summary": (
                    f"{denial_count} policy denial(s) in the last {window_hours}h "
                    f"(threshold {denial_alert_threshold})."
                ),
                "detected_at": detected_at,
                "evidence": {
                    "count": denial_count,
                    "threshold": denial_alert_threshold,
                },
                "remediation": [
                    "Investigate whether a client or workflow is repeatedly blocked.",
                    "Verify access and quota configuration.",
                ],
            }
        )
    return alerts


def metric_counts(review_snapshot: dict) -> list[tuple[str, str, int]]:
    """(category, severity, count) tuples for Prometheus, from a review snapshot's
    recent+totals. Uses category totals and a severity breakdown."""
    category = review_snapshot.get("totals_by_category", {})
    severity = review_snapshot.get("totals_by_severity", {})
    counts: list[tuple[str, str, int]] = []
    for name, value in sorted(category.items()):
        counts.append(("category", name, int(value)))
    for name, value in sorted(severity.items()):
        counts.append(("severity", name, int(value)))
    return counts
