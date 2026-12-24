"""
Shared pytest fixtures for the Pathology LIS backend.

Database strategy:
  - Uses a dedicated test database (pathology_lis_test) to avoid touching production data.
  - Set TEST_DATABASE_URL env var to override (e.g. for CI).
  - Tables are created fresh at session start and dropped at session end.
  - Each test gets its own SessionLocal; committed data persists across tests in the same
    run but is wiped when the session ends. UUID-suffixed usernames prevent fixture conflicts.

Running:
    cd backend
    pytest              # all tests
    pytest -k auth      # only auth tests
"""

import getpass
import os

# Must be set BEFORE app imports so load_dotenv() doesn't clobber these.
# TEST_DATABASE_URL env var is required in CI. Locally, falls back to peer-auth
# using the OS username (the default on macOS + Homebrew Postgres).
os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL",
    f"postgresql+psycopg2://{getpass.getuser()}@localhost:5432/pathology_lis_test",
)
os.environ.setdefault("SECRET_KEY", "test-secret-key-not-for-production-use-only!")
os.environ.setdefault("ALGORITHM", "HS256")
os.environ.setdefault("ACCESS_TOKEN_EXPIRE_MINUTES", "30")
os.environ.setdefault("REFRESH_TOKEN_EXPIRE_DAYS", "3")
os.environ.setdefault("ALLOWED_ORIGINS", "http://localhost:5173")
os.environ.setdefault("ENVIRONMENT", "development")
# Empty means the default backend/uploads. Set so an UPLOAD_ROOT in a
# developer's .env (possibly a live share) is not picked up by the tests;
# tests that write files point settings.UPLOAD_ROOT at tmp_path themselves.
os.environ.setdefault("UPLOAD_ROOT", "")

import uuid
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from passlib.context import CryptContext

from app.db.database import Base, _set_session_time_zone
from main import app

_engine = create_engine(os.environ["DATABASE_URL"])
# The app sets every session to Asia/Bangkok (app/db/database.py), so tests do
# too. Without it, now() defaults followed the server: Bangkok on a developer's
# machine, UTC in the CI postgres container, where every created_at came out 7
# hours behind a local_now() stamp and comparisons between the two flipped.
event.listen(_engine, "connect", _set_session_time_zone)
_SessionFactory = sessionmaker(bind=_engine, autocommit=False, autoflush=False)
_pwd = CryptContext(schemes=["argon2"], deprecated="auto")


# ---------------------------------------------------------------------------
# Session-scoped: create/drop tables once per pytest run
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Clear every rate-limit counter before each test to prevent 429 errors.

    Routers define their own Limiter instances rather than sharing
    app.state.limiter, and auth.py additionally keeps a per-(username, IP) cap
    that is not a slowapi Limiter at all but holds state across requests just
    the same. Both kinds bleed between tests if left alone.

    Discovered rather than listed: a hardcoded list silently stops covering a
    router the moment someone adds one, and the symptom — unrelated tests
    failing with 429 once the suite grows — is thoroughly confusing to track
    down.
    """
    import sys

    stores = [getattr(app.state, "limiter", None)]
    for name, module in list(sys.modules.items()):
        if not name.startswith("app.routers"):
            continue
        for attr in vars(module).values():
            if hasattr(attr, "_storage") or hasattr(attr, "storage"):
                stores.append(attr)

    for holder in stores:
        for attr_name in ("_storage", "storage"):
            storage = getattr(holder, attr_name, None)
            reset = getattr(storage, "reset", None)
            if callable(reset):
                try:
                    reset()
                except Exception:
                    pass
    yield


@pytest.fixture(scope="session", autouse=True)
def _tables():
    Base.metadata.drop_all(bind=_engine)   # clean slate (handles crash-interrupted runs)
    Base.metadata.create_all(bind=_engine)
    yield
    Base.metadata.drop_all(bind=_engine)


# ---------------------------------------------------------------------------
# Function-scoped: fresh DB session for test data setup
# ---------------------------------------------------------------------------

@pytest.fixture
def db(_tables):
    """Session for creating test records. Each test gets a fresh connection."""
    session = _SessionFactory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


# ---------------------------------------------------------------------------
# Function-scoped: HTTP client (ASGI app uses its own get_db sessions)
# ---------------------------------------------------------------------------

@pytest.fixture
def client(_tables):
    """Unauthenticated TestClient. HTTP requests use their own DB sessions."""
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


# ---------------------------------------------------------------------------
# User factories (UUID suffix prevents conflicts between tests)
# ---------------------------------------------------------------------------

def _make_user(db, username: str, password: str, roles: list[str], status: bool = True):
    from app.models.user import User
    user = User(
        username=username,
        hashed_password=_pwd.hash(password),
        full_name=f"Test {username}",
        roles=roles,
        status=status,
        is_temporary_password=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, password


@pytest.fixture
def admin_user(db):
    return _make_user(db, f"admin_{uuid.uuid4().hex[:12]}", "AdminPass1!", ["admin"])


@pytest.fixture
def pathologist_user(db):
    return _make_user(db, f"path_{uuid.uuid4().hex[:12]}", "PathPass1!", ["pathologist"])


@pytest.fixture
def clinician_user(db):
    return _make_user(db, f"clin_{uuid.uuid4().hex[:12]}", "ClinPass1!", ["clinician"])


@pytest.fixture
def staff_user(db):
    # A lab account with no role any gate singles out. Tests that mean "any
    # logged-in user" use it. clinician_user used to stand in for that, until
    # InternalStaffOnly closed the lab routers to clinician and hospital
    # accounts.
    return _make_user(db, f"staff_{uuid.uuid4().hex[:12]}", "StaffPass1!", ["histo"])


@pytest.fixture
def lab_manager_user(db):
    return _make_user(db, f"labmgr_{uuid.uuid4().hex[:12]}", "LabMgrPass1!", ["lab_manager"])


@pytest.fixture
def inactive_user(db):
    return _make_user(db, f"inact_{uuid.uuid4().hex[:12]}", "InactPass1!", ["register"], status=False)


@pytest.fixture
def two_pathologists(db):
    """Two distinct pathologist users, e.g. for co-sign / two-round consult tests."""
    path1, _ = _make_user(db, f"path1_{uuid.uuid4().hex[:12]}", "PathPass1!", ["pathologist"])
    path2, _ = _make_user(db, f"path2_{uuid.uuid4().hex[:12]}", "PathPass1!", ["pathologist"])
    return path1, path2


# ---------------------------------------------------------------------------
# Pre-authenticated clients
# ---------------------------------------------------------------------------

def _login(client, username, password):
    r = client.post("/auth/login", data={"username": username, "password": password})
    assert r.status_code == 200, f"Login failed ({r.status_code}): {r.text}"
    return client


@pytest.fixture
def admin_client(client, admin_user):
    user, pwd = admin_user
    return _login(client, user.username, pwd)


@pytest.fixture
def pathologist_client(client, pathologist_user):
    user, pwd = pathologist_user
    return _login(client, user.username, pwd)


@pytest.fixture
def clinician_client(client, clinician_user):
    user, pwd = clinician_user
    return _login(client, user.username, pwd)


@pytest.fixture
def staff_client(client, staff_user):
    user, pwd = staff_user
    return _login(client, user.username, pwd)


@pytest.fixture
def lab_manager_client(client, lab_manager_user):
    user, pwd = lab_manager_user
    return _login(client, user.username, pwd)
