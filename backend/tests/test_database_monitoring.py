import httpx

from studio.services.database_monitoring import _issues
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


def test_database_monitoring_issues_are_advisory_and_specific():
    issues = _issues(
        [
            {
                "table": "jobs",
                "sequential_scans": 500,
                "index_scans": 10,
                "live_rows": 2000,
                "dead_rows": 1000,
                "dead_tuple_ratio": 1 / 3,
            }
        ],
        [
            {
                "table": "jobs",
                "index": "ix_jobs_broken",
                "scans": 0,
                "size_bytes": 1024,
                "unique": False,
                "valid": False,
                "ready": False,
            }
        ],
        query_monitoring_available=False,
    )
    assert {issue["code"] for issue in issues} == {
        "query_monitoring_unavailable",
        "table_dead_tuple_pressure",
        "sequential_scan_hotspot",
        "invalid_index",
    }
    assert all("DROP " not in issue["remediation"] for issue in issues)


async def test_database_monitoring_api_and_metrics_are_query_text_free():
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            unauthorized = await client.get("/api/v1/operations/database")
            assert unauthorized.status_code == 401
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            response = await client.get(
                "/api/v1/operations/database",
                params={"refresh": "true"},
            )
            metrics = await client.get("/api/v1/metrics")

    assert response.status_code == 200, response.text
    body = response.json()
    assert {"assets", "jobs"} <= {table["table"] for table in body["tables"]}
    assert body["indexes"]
    assert all(index["valid"] and index["ready"] for index in body["indexes"])
    assert all("query" not in query for query in body["queries"])
    assert all(set(query) == {
        "query_id",
        "calls",
        "total_exec_seconds",
        "mean_exec_ms",
        "rows",
        "shared_blocks_hit",
        "shared_blocks_read",
        "temp_blocks_written",
    } for query in body["queries"])

    assert metrics.status_code == 200, metrics.text
    assert "studio_db_monitoring_snapshot_success 1" in metrics.text
    assert 'studio_db_table_dead_tuple_ratio{table="jobs"}' in metrics.text
    assert "studio_db_index_valid" in metrics.text
    assert "SELECT " not in metrics.text
