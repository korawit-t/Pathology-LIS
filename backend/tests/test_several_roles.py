"""Roles add up: a second role never takes away what the first one opens.

Reported from production on 2026-12-28. A cytotechnologist who also registers
cases could not write a gyne result: the page got 403 when it loaded the draft
back, took the case for one without a diagnosis, and the next save was refused
with 409. The rule for accounts that see released results only (register,
clinician, hospital) went by any one of an account's roles.
"""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute, iter_route_contexts

from app.core import roles as gates
from app.dependencies.auth import (
    CLINICIAN_FACING_ROLES,
    NotForReleasedOnlyAccounts,
    RoleChecker,
    sees_only_released_results,
)
from main import app
from tests.conftest import _make_user
from tests.factories import make_bare_gyne_case, make_bare_nongyne_case, make_pending_gyne_report

LAB_ROLES = [
    "admin", "lab_manager", "pathologist", "senior_pathologist", "cytotechnologist",
    "histo", "gross", "immuno", "financial",
]


def _login_as(client, db, roles):
    user, pwd = _make_user(db, f"u_{uuid.uuid4().hex[:10]}", "TestPass1!", roles)
    client.cookies.clear()
    assert client.post("/auth/login", data={"username": user.username, "password": pwd}).status_code == 200
    return user


def _gates_of(route):
    """The role gates of a route, its router's and main.py's included."""
    found, todo = [], [route.dependant]
    while todo:
        dependant = todo.pop()
        if isinstance(dependant.call, (RoleChecker, NotForReleasedOnlyAccounts)):
            found.append(dependant.call)
        todo.extend(dependant.dependencies)
    return found


def _opens(route_gates, *roles):
    user = SimpleNamespace(roles=list(roles), status=True)
    try:
        for gate in route_gates:
            gate(user)
    except HTTPException:
        return False
    return True


GATED_ROUTES = [
    (r, g) for r in iter_route_contexts(app.routes)
    if isinstance(r.original_route, APIRoute) and (g := _gates_of(r))
]
UNRELEASED_ROUTES = [
    (r, g) for r, g in GATED_ROUTES if any(isinstance(x, NotForReleasedOnlyAccounts) for x in g)
]


class TestEveryRoute:
    def test_the_routes_were_found(self):
        assert len(GATED_ROUTES) > 100
        assert len(UNRELEASED_ROUTES) > 20

    @pytest.mark.parametrize("extra", sorted(CLINICIAN_FACING_ROLES))
    def test_a_second_role_closes_nothing(self, extra):
        closed = [
            f"{role}: {sorted(route.methods)} {route.path}"
            for route, route_gates in GATED_ROUTES for role in LAB_ROLES
            if _opens(route_gates, role) and not _opens(route_gates, role, extra)
        ]
        assert closed == []

    @pytest.mark.parametrize("extra", sorted(CLINICIAN_FACING_ROLES))
    def test_two_roles_open_no_unreleased_work_that_neither_opens(self, extra):
        """Fails for a route that has a read role but uses the
        CAN_READ_UNRELEASED_* constant of another one."""
        opened = [
            f"{role}: {sorted(route.methods)} {route.path}"
            for route, route_gates in UNRELEASED_ROUTES for role in LAB_ROLES
            if _opens(route_gates, role, extra)
            and not _opens(route_gates, role) and not _opens(route_gates, extra)
        ]
        assert opened == []


class TestTheRule:
    @pytest.mark.parametrize("roles", [["register"], ["clinician"], ["hospital"], ["register", "clinician"]])
    def test_only_released_results(self, roles):
        user = SimpleNamespace(roles=roles)
        assert sees_only_released_results(user)
        assert sees_only_released_results(user, gates.CAN_READ_GYNE_CYTO_REPORT)

    def test_a_role_that_reads_the_report_lifts_it(self):
        user = SimpleNamespace(roles=["cytotechnologist", "register"])
        assert not sees_only_released_results(user, gates.CAN_READ_GYNE_CYTO_REPORT)
        # Alone, a cytotechnologist can't open a surgical report at all.
        assert sees_only_released_results(user, gates.CAN_READ_REPORT)

    def test_admin_lifts_it(self):
        user = SimpleNamespace(roles=["admin", "register"])
        assert not sees_only_released_results(user, gates.CAN_READ_REPORT)


@pytest.mark.parametrize("roles", [
    ["cytotechnologist", "register"], ["pathologist", "register"], ["lab_manager", "register"],
])
class TestCytologyWork:
    def test_a_gyne_draft_is_saved_read_back_and_saved_again(self, client, db, admin_user, roles):
        case = make_bare_gyne_case(db, registrar_id=admin_user[0].id)
        user = _login_as(client, db, roles)
        signers = [{"user_id": user.id, "role": "cytotechnologist", "signed_at": None}]

        assert client.post(
            "/gyne-diagnosis", json={"case_id": case.id, "signers": signers}
        ).status_code == 200
        draft = client.get(f"/gyne-diagnosis/case/{case.id}")
        assert draft.status_code == 200, draft.text
        saved = client.put(f"/gyne-diagnosis/{draft.json()['id']}", json={"note": "second save"})
        assert saved.status_code == 200, saved.text
        assert client.get(f"/gyne-diagnosis/case/{case.id}/history").status_code == 200
        assert client.post(f"/gyne-cyto-reports/cases/{case.id}/preview-data").status_code == 200

    def test_a_gyne_report_in_review_is_listed(self, client, db, admin_user, pathologist_user, roles):
        case, report = make_pending_gyne_report(db, admin_user[0].id, pathologist_user[0].id)
        _login_as(client, db, roles)

        listed = client.get(f"/gyne-cyto-reports/cases/{case.id}").json()

        assert [r["id"] for r in listed] == [report.id]
        assert client.get(f"/gyne-cyto-reports/{report.id}").status_code == 200

    def test_a_nongyne_draft_is_read_back(self, client, db, admin_user, roles):
        case = make_bare_nongyne_case(db, registrar_id=admin_user[0].id)
        _login_as(client, db, roles)

        r = client.get(f"/nongyne-diagnosis/case/{case.id}")

        assert r.status_code == 200, r.text


def test_the_front_desk_alone_still_reads_no_draft(client, db, admin_user, pathologist_user):
    case, report = make_pending_gyne_report(db, admin_user[0].id, pathologist_user[0].id)
    _login_as(client, db, ["register"])

    assert client.get(f"/gyne-diagnosis/case/{case.id}").status_code == 403
    assert client.get(f"/gyne-cyto-reports/{report.id}").status_code == 403
    assert client.get(f"/gyne-cyto-reports/cases/{case.id}").json() == []
