"""A server updated without `alembic upgrade head` says so (app/services/schema_check.py)."""

import logging

import pytest
from sqlalchemy import text

from app.services import schema_check

URL = "/version/database-status"


@pytest.fixture
def at_revision(db):
    """Put the database at a revision. A temporary table, seen by this
    session only: the test schema is not built by Alembic."""

    def _set(*revisions):
        db.execute(text("CREATE TEMPORARY TABLE alembic_version (version_num varchar(32)) ON COMMIT DROP"))
        for revision in revisions:
            db.execute(text("INSERT INTO alembic_version VALUES (:revision)"), {"revision": revision})

    yield _set
    db.rollback()


def _newest():
    scripts = schema_check._migrations()
    [head] = scripts.get_heads()
    return head, scripts.get_revision(head)


def test_up_to_date(db, at_revision):
    at_revision(_newest()[0])
    assert schema_check.pending_migrations(db) == []


def test_names_every_migration_not_run_oldest_first(db, at_revision):
    # The two that v3.5.0 lacks; later ones follow them.
    at_revision("d6efd91c4879")
    pending = schema_check.pending_migrations(db)
    revisions = [line.split()[0] for line in pending]
    assert revisions[:2] == ["9c41e7b05da2", "df36c9ff35f5"]
    assert revisions[-1] == _newest()[0]
    assert "freeze case fields on cyto reports" in pending[1]


@pytest.mark.parametrize("revisions", [(), ("0123456789ab",)])
def test_quiet_when_it_cannot_tell(db, at_revision, revisions):
    at_revision(*revisions)
    assert schema_check.pending_migrations(db) == []


def test_says_what_to_run_in_the_log(db, at_revision, caplog):
    at_revision("9c41e7b05da2")
    with caplog.at_level(logging.ERROR):
        schema_check.warn_if_migrations_pending(db)
    assert "df36c9ff35f5" in caplog.text
    assert "alembic upgrade head" in caplog.text


def test_admin_reads_it(admin_client, monkeypatch):
    monkeypatch.setattr(schema_check, "pending_migrations", lambda db: ["df36c9ff35f5 freeze"])
    r = admin_client.get(URL)
    assert r.status_code == 200
    assert r.json() == {"pending_migrations": ["df36c9ff35f5 freeze"]}


def test_only_admin(client, pathologist_client, clinician_client):
    assert pathologist_client.get(URL).status_code == 403
    assert clinician_client.get(URL).status_code == 403
