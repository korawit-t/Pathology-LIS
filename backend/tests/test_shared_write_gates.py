"""Who may send critical alerts, link slide scans, edit shared templates, and
when a co-signer may still sign. Every route here used to accept any lab
account, so the front desk could broadcast a malignancy alert or rewrite the
diagnosis text pathologists insert into their reports."""

import uuid
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.crud.gyne_report_crud import add_gyne_signer, process_gyne_cosign
from app.crud.nongyne_cyto_report import add_nongyne_signer, process_nongyne_cosign
from app.crud.notification_channel import create_channel
from app.crud.report_crud import add_signer_to_report, process_cosign
from app.crud.surgical_report import finalize_and_snapshot_orchestrator
from app.models.critical_notification_log import CriticalNotificationLog
from app.models.gyne_cyto_report import GyneReportSigner
from app.models.nongyne_cyto_report import NongyneReportSigner
from app.models.surgical_report import ReportSigner
from app.models.wsi_file import WsiFile
from app.models.wsi_slide_link import WsiSlideLink
from app.schemas.notification_channel import NotificationChannelCreate
from app.schemas.report_approval import ReportApproveRequest

from tests.conftest import _login, _make_user
from tests.factories import (
    build_bulk_save_payload,
    make_block,
    make_pending_gyne_report,
    make_pending_nongyne_report,
    make_signable_case,
    make_system_setting,
)


def _uid():
    return uuid.uuid4().hex[:10]


@pytest.fixture
def as_role(db, client):
    def login(*roles):
        user, pwd = _make_user(db, f"gate_{_uid()}", "GatePass1!", list(roles))
        return _login(client, user.username, pwd)

    return login


# --- Critical alerts ---------------------------------------------------------

BROADCAST = "app.routers.critical_notification_log.broadcast_to_channels"
OUTSIDERS = ["register", "financial", "histo", "gross", "immuno"]


@pytest.fixture
def alert(db, admin_user):
    case, _ = make_signable_case(db, registrar_id=admin_user[0].id)
    channel = create_channel(
        db, NotificationChannelCreate(name=f"ch-{_uid()}", platform="slack", credentials={"webhook_url": "https://example.test/x"})
    )
    row = CriticalNotificationLog(
        case_id=case.id, case_type="SURGICAL", notification_type="malignancy",
        notified_at=datetime(2026, 1, 15, 10), recipient_name="Dr. Original",
    )
    db.add(row)
    db.commit()
    return case, channel, row


@pytest.mark.parametrize("role", OUTSIDERS)
def test_alert_routes_refuse_other_staff(db, as_role, alert, role):
    case, channel, row = alert
    c = as_role(role)
    with patch(BROADCAST, new=AsyncMock(return_value=[])) as sent:
        r = c.post("/critical-notification-logs", json={
            "case_id": case.id, "case_type": "SURGICAL", "notification_type": "malignancy",
            "notified_at": "2026-01-15T10:00:00", "channel_ids": [channel.id],
        })
    assert r.status_code == 403
    sent.assert_not_called()
    assert c.get("/critical-notification-logs").status_code == 403
    assert c.get(f"/critical-notification-logs/case/{case.id}/SURGICAL").status_code == 403
    assert c.patch(f"/critical-notification-logs/{row.id}", json={"recipient_name": "x"}).status_code == 403
    db.refresh(row)
    assert row.recipient_name == "Dr. Original"


@pytest.mark.parametrize("role", ["pathologist", "senior_pathologist", "cytotechnologist", "lab_manager", "admin"])
def test_sign_off_roles_send_and_see_a_cases_alerts(as_role, alert, role):
    case, channel, _ = alert
    c = as_role(role)
    with patch(BROADCAST, new=AsyncMock(return_value=[])) as sent:
        r = c.post("/critical-notification-logs", json={
            "case_id": case.id, "case_type": "SURGICAL", "notification_type": "critical_value",
            "notified_at": "2026-01-15T10:00:00", "channel_ids": [channel.id],
        })
    assert r.status_code == 201
    sent.assert_called_once()
    assert c.get(f"/critical-notification-logs/case/{case.id}/SURGICAL").json()["total"] == 2


def test_whole_log_and_recipient_edit_are_the_admins(as_role, alert):
    _, _, row = alert
    c = as_role("pathologist")
    assert c.get("/critical-notification-logs").status_code == 403
    assert c.patch(f"/critical-notification-logs/{row.id}", json={"recipient_name": "x"}).status_code == 403


# --- Slide scans -------------------------------------------------------------

@pytest.mark.parametrize("role,allowed", [
    ("register", False), ("financial", False), ("gross", False), ("cytotechnologist", False),
    ("histo", True), ("pathologist", True), ("lab_manager", True),
])
def test_linking_a_scan_needs_a_wsi_role(db, as_role, admin_user, role, allowed):
    _, specimen = make_signable_case(db, registrar_id=admin_user[0].id)
    block = make_block(db, specimen.id)
    scan = WsiFile(file_path=f"/data/{_uid()}.svs", filename="s.svs")
    db.add(scan)
    db.flush()
    link = WsiSlideLink(wsi_file_id=scan.id, surgical_block_id=block.id, status="pending")
    db.add(link)
    db.commit()

    c = as_role(role)
    created = c.post("/wsi-links", json={"wsi_file_id": scan.id, "surgical_block_id": block.id})
    confirmed = c.patch(f"/wsi-links/{link.id}", json={"status": "confirmed"})

    assert (created.status_code, confirmed.status_code) == ((201, 200) if allowed else (403, 403))
    db.refresh(link)
    assert link.status == ("confirmed" if allowed else "pending")


# --- Shared templates --------------------------------------------------------

TEMPLATES = {
    "/diagnostic-templates": (
        {"category": "Skin", "diagnosis_content": "benign"},
        {"pathologist", "senior_pathologist", "cytotechnologist", "lab_manager"},
    ),
    "/gross-templates": (
        {"raw_content": "text"},
        {"gross", "pathologist", "senior_pathologist", "cytotechnologist", "lab_manager"},
    ),
    "/specimen-templates": ({}, {"gross", "pathologist", "senior_pathologist", "lab_manager"}),
    "/stain-panels": (
        {"test_ids": []},
        {"pathologist", "senior_pathologist", "cytotechnologist", "lab_manager"},
    ),
}
ROLES = [
    "register", "financial", "histo", "immuno", "gross",
    "cytotechnologist", "pathologist", "senior_pathologist", "lab_manager",
]


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("path", TEMPLATES)
def test_template_writes_follow_the_pages_that_edit_them(as_role, path, role):
    body, writers = TEMPLATES[path]
    kept = as_role("admin").post(path, json={"name": f"T-{_uid()}", **body}).json()["id"]

    c = as_role(role)
    assert c.get(path).status_code == 200  # everyone in the lab still uses them
    statuses = [
        c.post(path, json={"name": f"T-{_uid()}", **body}).status_code,
        c.patch(f"{path}/{kept}", json={"name": f"T-{_uid()}"}).status_code,
        c.delete(f"{path}/{kept}").status_code,
    ]
    if role in writers:
        assert all(s < 300 for s in statuses), statuses
    else:
        assert statuses == [403, 403, 403]


def test_the_other_template_write_routes_are_gated_too(as_role):
    c = as_role("register")
    assert c.put("/gross-templates/1", json={"raw_content": "x"}).status_code == 403
    assert c.patch("/specimen-templates/reorder", json={"category": "surgical", "ids": []}).status_code == 403


# --- Co-signing --------------------------------------------------------------

def _surgical(db, registrar, primary):
    make_system_setting(db, require_all_pathologists_sign=False, enable_approve_system=True)
    case, specimen = make_signable_case(db, registrar_id=registrar.id)
    return finalize_and_snapshot_orchestrator(
        db, case.id, build_bulk_save_payload(case.id, specimen.id, primary.id), primary.id
    )


def _cyto(make):
    def build(db, registrar, primary):
        result = make(db, registrar.id, primary.id)
        return result[-1] if isinstance(result, tuple) else result
    return build


KINDS = {
    "surgical": (_surgical, add_signer_to_report, process_cosign, ReportSigner),
    "gyne": (_cyto(make_pending_gyne_report), add_gyne_signer, process_gyne_cosign, GyneReportSigner),
    "nongyne": (_cyto(make_pending_nongyne_report), add_nongyne_signer, process_nongyne_cosign, NongyneReportSigner),
}


@pytest.fixture(params=KINDS)
def cosign_setup(request, db, admin_user, two_pathologists):
    build, add, cosign, signer_model = KINDS[request.param]
    primary, cosigner = two_pathologists
    report = build(db, admin_user[0], primary)
    add(db, report.id, cosigner.id, "co-signer", None, current_user=primary)

    def signer():
        db.expire_all()
        return db.query(signer_model).filter_by(report_id=report.id, user_id=cosigner.id).one()

    def sign(agreement, note=None):
        return cosign(db, report.id, cosigner,
                      ReportApproveRequest(action="APPROVED", agreement=agreement, agreement_note=note))

    def set_status(status):
        report.status = type(report.status)(status)
        db.commit()

    yield sign, signer, set_status

    # The settings row outlives the test; later files expect approval to be off.
    make_system_setting(db, require_all_pathologists_sign=False, enable_approve_system=False)


def test_published_report_cannot_be_signed_twice(cosign_setup):
    sign, signer, set_status = cosign_setup
    sign("disagree", "not convinced")
    first = signer().signed_at
    set_status("published")

    with pytest.raises(HTTPException) as exc:
        sign("agree")

    assert exc.value.status_code == 409
    row = signer()
    assert (row.agreement, row.agreement_note, row.signed_at) == ("disagree", "not convinced", first)


def test_first_signature_after_publication_still_works(cosign_setup):
    sign, signer, set_status = cosign_setup
    set_status("published")
    sign("agree")
    assert signer().signed_at is not None


def test_opinion_can_change_until_release(cosign_setup):
    sign, signer, _ = cosign_setup
    sign("disagree", "x")
    sign("agree")
    assert signer().agreement == "agree"


def test_cancelled_report_cannot_be_signed(cosign_setup):
    sign, signer, set_status = cosign_setup
    set_status("cancelled")
    with pytest.raises(HTTPException) as exc:
        sign("agree")
    assert exc.value.status_code == 409
    assert signer().signed_at is None
