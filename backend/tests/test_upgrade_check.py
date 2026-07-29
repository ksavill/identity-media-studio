"""Migration integrity and dry-run checks — all run offline (no live database)."""

from studio.tools.upgrade_check import (
    analyze_history,
    backend_root,
    load_script,
    offline_sql,
    pending_revisions,
)


def _script():
    return load_script(backend_root())


def test_repository_migration_history_is_linear_and_single_headed():
    report = analyze_history(_script())
    assert report.valid, report.issues
    assert report.single_head
    assert report.single_base
    assert report.duplicate_revisions == []
    assert report.revision_count >= 60


def test_pending_from_head_is_empty_and_from_none_is_full_history():
    script = _script()
    head = script.get_current_head()
    assert pending_revisions(script, head) == []
    full = pending_revisions(script, None)
    assert len(full) == analyze_history(script).revision_count
    # Apply order ends at the current head.
    assert full[-1] == head
    base = script.get_bases()[0]
    assert full[0] == base


def test_offline_sql_noop_range_succeeds():
    script = _script()
    head = script.get_current_head()
    sql, error = offline_sql(backend_root(), head, head)
    assert error is None
    assert sql is not None


def test_full_history_renders_executable_offline_sql():
    sql, error = offline_sql(backend_root(), "base", "head")
    assert error is None
    assert sql is not None
    assert "DO $migration$" in sql
    assert "20260725_000065" in sql
