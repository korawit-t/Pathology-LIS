"""Tests for app/services/audit_service.py. The listener is registered once,
globally, at app startup (see main.py) — by the time any test runs, it's
already active on every Session (including the `db` fixture's), so these
tests exercise it by performing real CREATE/UPDATE/DELETE on TRACKED_MODELS
instances and checking the resulting AuditLog rows, rather than calling
register_audit_listeners() again (which would double-register it)."""

import uuid

import pytest

from app.crud.nongyne_diagnosis import create_nongyne_diagnosis
from app.crud.surgical_diagnosis import bulk_save_draft_orchestrator
from app.models.audit_log import AuditLog
from app.models.llm_profile import LlmProfile
from app.models.notification_channel import NotificationChannel
from app.models.notification_rule import NotificationRule
from app.models.scheduled_notification_rule import ScheduledNotificationRule
from app.models.nongyne_cyto_report import NongyneCytoReport, NongyneReportStatus
from app.models.surgical_diagnosis import SurgicalDiagnosis
from app.models.surgical_report import ReportStatus, SurgicalReport
from app.models.user import User
from app.models.organization import Hospital
from app.context import current_user_id, current_ip
from app.schemas.nongyne_diagnosis import NongyneDiagnosisCreate
from tests.factories import (
    build_bulk_save_payload,
    make_bare_gyne_case,
    make_bare_nongyne_case,
    make_hospital,
    make_patient,
    make_signable_case,
    make_system_setting,
)


def _make_tracked_user(db, **overrides) -> User:
    fields = dict(
        username=f"audit_{uuid.uuid4().hex[:8]}",
        hashed_password="hashed-secret-value",
        full_name="Audit Test User",
        roles=["clinician"],
        status=True,
        is_temporary_password=False,
    )
    fields.update(overrides)
    user = User(**fields)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _logs_for(db, resource_type: str, resource_id: int):
    return (
        db.query(AuditLog)
        .filter(AuditLog.resource_type == resource_type, AuditLog.resource_id == resource_id)
        .all()
    )


class TestCreateTracking:
    def test_logs_a_create_entry_with_the_current_user_and_ip(self, db, admin_user):
        # user_id is a real FK to users.id, so the "acting" user in the
        # context var must be a real, already-committed user.
        actor, _ = admin_user
        token_user = current_user_id.set(actor.id)
        token_ip = current_ip.set("10.0.0.5")
        try:
            user = _make_tracked_user(db)
        finally:
            current_user_id.reset(token_user)
            current_ip.reset(token_ip)

        logs = _logs_for(db, "User", user.id)
        assert len(logs) == 1
        assert logs[0].action == "CREATE"
        assert logs[0].user_id == actor.id
        assert logs[0].ip_address == "10.0.0.5"
        assert logs[0].new_values["username"] == user.username

    def test_excludes_sensitive_columns_from_the_snapshot(self, db):
        user = _make_tracked_user(db)

        logs = _logs_for(db, "User", user.id)
        assert "hashed_password" not in logs[0].new_values

    def test_does_not_log_untracked_models(self, db):
        hospital = Hospital(name=f"Untracked Hospital {uuid.uuid4().hex[:6]}", code=f"H{uuid.uuid4().hex[:6]}")
        db.add(hospital)
        db.commit()
        db.refresh(hospital)

        assert _logs_for(db, "Hospital", hospital.id) == []


class TestUpdateTracking:
    def test_logs_only_the_changed_columns(self, db):
        user = _make_tracked_user(db, full_name="Original Name")

        user.full_name = "Updated Name"
        db.commit()

        logs = [l for l in _logs_for(db, "User", user.id) if l.action == "UPDATE"]
        assert len(logs) == 1
        assert logs[0].old_values == {"full_name": "Original Name"}
        assert logs[0].new_values == {"full_name": "Updated Name"}

    def test_changing_a_sensitive_column_produces_no_update_entry(self, db):
        user = _make_tracked_user(db)

        user.hashed_password = "a-new-hash"
        db.commit()

        logs = [l for l in _logs_for(db, "User", user.id) if l.action == "UPDATE"]
        assert logs == []

    def test_no_op_commit_does_not_log_an_update(self, db):
        user = _make_tracked_user(db)
        before = len([l for l in _logs_for(db, "User", user.id) if l.action == "UPDATE"])

        db.commit()  # nothing changed

        after = len([l for l in _logs_for(db, "User", user.id) if l.action == "UPDATE"])
        assert after == before


class TestDeleteTracking:
    def test_logs_a_delete_entry_with_a_snapshot_of_the_deleted_row(self, db):
        user = _make_tracked_user(db, full_name="To Be Deleted")
        user_id = user.id

        db.delete(user)
        db.commit()

        logs = [l for l in _logs_for(db, "User", user_id) if l.action == "DELETE"]
        assert len(logs) == 1
        assert logs[0].old_values["full_name"] == "To Be Deleted"
        assert "hashed_password" not in logs[0].old_values


def _updates(db, resource_type: str, resource_id: int):
    db.expire_all()
    return [entry for entry in _logs_for(db, resource_type, resource_id) if entry.action == "UPDATE"]


class TestReportTextAfterSignOut:
    """Text columns are left out of the log for size while a case is being
    written up. Once it has been signed out, what the text said before an edit
    was kept nowhere at all."""

    def _diagnosis(self, db, admin_user, status):
        case, specimen = make_signable_case(db, registrar_id=admin_user[0].id)
        row = SurgicalDiagnosis(
            case_id=case.id,
            surgical_specimen_id=specimen.id,
            diagnosis="Benign",
            diagnosis_order=1,
            status=status,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def test_editing_a_signed_diagnosis_keeps_both_texts(self, db, admin_user):
        row = self._diagnosis(db, admin_user, "signed")

        row.diagnosis = "Adenocarcinoma"
        db.commit()

        (entry,) = _updates(db, "SurgicalDiagnosis", row.id)
        assert entry.old_values == {"diagnosis": "Benign"}
        assert entry.new_values == {"diagnosis": "Adenocarcinoma"}

    def test_taking_the_signature_off_in_the_same_save_does_not_hide_it(self, db, admin_user):
        row = self._diagnosis(db, admin_user, "signed")

        row.status = "draft"
        row.diagnosis = "Adenocarcinoma"
        db.commit()

        (entry,) = _updates(db, "SurgicalDiagnosis", row.id)
        assert entry.old_values == {"status": "signed", "diagnosis": "Benign"}

    def test_writing_up_a_draft_is_not_logged(self, db, admin_user):
        row = self._diagnosis(db, admin_user, "draft")

        row.diagnosis = "Benign, favour"
        db.commit()

        assert _updates(db, "SurgicalDiagnosis", row.id) == []

    @pytest.mark.parametrize(
        "status,logged",
        [(None, False), ("DRAFT", False), ("PENDING_APPROVAL", True), ("PUBLISHED", True)],
    )
    def test_nongyne_text_follows_the_case_report(self, db, admin_user, status, logged):
        case = make_bare_nongyne_case(db, registrar_id=admin_user[0].id)
        diag = create_nongyne_diagnosis(db, NongyneDiagnosisCreate(case_id=case.id, diagnosis="Negative"))
        if status:
            db.add(NongyneCytoReport(
                case_id=case.id,
                hospital_id=case.hospital_id,
                accession_no=case.accession_no,
                status=getattr(NongyneReportStatus, status),
            ))
            db.commit()
        db.refresh(diag)

        diag.diagnosis = "Positive for malignancy"
        db.commit()

        texts = [entry.old_values.get("diagnosis") for entry in _updates(db, "NongyneDiagnosis", diag.id)]
        assert ("Negative" in texts) is logged

    @pytest.mark.parametrize("signed_out", [True, False])
    def test_gross_text_saved_from_the_report_form(self, db, admin_user, pathologist_user, signed_out):
        """That save writes with Query.update(), which the listener never sees."""
        case, specimen = make_signable_case(db, registrar_id=admin_user[0].id)
        specimen.gross_description = "One piece, 2 cm"
        db.commit()
        if signed_out:
            db.add(SurgicalReport(
                case_id=case.id,
                hospital_id=case.hospital_id,
                accession_no=case.accession_no,
                status=ReportStatus.PUBLISHED,
            ))
        db.commit()

        def save(text):
            payload = build_bulk_save_payload(
                case.id, specimen.id, pathologist_user[0].id, gross_descriptions={str(specimen.id): text}
            )
            bulk_save_draft_orchestrator(db, payload, current_user_id=pathologist_user[0].id)

        save("One piece, 2 cm")  # unchanged: nothing to record
        assert _updates(db, "SurgicalSpecimen", specimen.id) == []

        save("Two pieces, 5 cm")

        entries = _updates(db, "SurgicalSpecimen", specimen.id)
        assert specimen.gross_description == "Two pieces, 5 cm"
        if not signed_out:
            assert entries == []
            return
        (entry,) = entries
        assert entry.old_values == {"gross_description": "One piece, 2 cm"}
        assert entry.new_values == {"gross_description": "Two pieces, 5 cm"}


class TestHospitalAccess:
    """Which hospitals' reports an outside account can read."""

    def test_granting_and_removing_a_hospital_is_logged(self, db):
        first, second = make_hospital(db), make_hospital(db)
        user = _make_tracked_user(db, hospitals=[first])
        (created,) = _logs_for(db, "User", user.id)
        assert created.new_values["hospital_ids"] == [first.id]

        user.hospitals = [first, second]
        db.commit()
        user.hospitals = []
        db.commit()

        changes = [
            (entry.old_values, entry.new_values)
            for entry in sorted(_updates(db, "User", user.id), key=lambda entry: entry.id)
        ]
        assert changes == [
            ({"hospital_ids": [first.id]}, {"hospital_ids": [first.id, second.id]}),
            ({"hospital_ids": [first.id, second.id]}, {"hospital_ids": []}),
        ]

    def test_saving_the_same_hospitals_is_not_a_change(self, db):
        hospital = make_hospital(db)
        user = _make_tracked_user(db, hospitals=[hospital])

        user.hospitals = [hospital]
        db.commit()

        assert _updates(db, "User", user.id) == []


class TestPatientIdentity:
    def test_changing_name_and_cid_is_logged(self, db):
        patient = make_patient(db, name="Somchai")
        old_cid = patient.cid

        patient.name = "Somsak"
        patient.cid = uuid.uuid4().hex[:13]
        db.commit()

        (entry,) = _updates(db, "Patient", patient.id)
        assert entry.old_values == {"name": "Somchai", "cid": old_cid}
        assert entry.new_values == {"name": "Somsak", "cid": patient.cid}


class TestCytologyCases:
    """Editing, cancelling and deleting a surgical case were on record; doing
    the same to a gyne or non-gyne case left nothing."""

    @pytest.mark.parametrize("kind, resource_type, make_case", [
        ("gyne", "GyneCytologyCase", make_bare_gyne_case),
        ("nongyne", "NongyneCytologyCase", make_bare_nongyne_case),
    ])
    def test_edit_cancel_and_delete(self, db, admin_client, admin_user, kind, resource_type, make_case):
        user, _ = admin_user
        case, mistake = (make_case(db, registrar_id=user.id) for _ in range(2))
        mistake_id, mistake_no = mistake.id, mistake.accession_no
        case.collection_site = "Cervix"
        db.commit()
        seen = {entry.id for c in (case, mistake) for entry in _logs_for(db, resource_type, c.id)}
        url = f"/{kind}-cytology"

        assert admin_client.patch(f"{url}/{case.id}", json={"collection_site": "Vaginal vault"}).status_code == 200
        assert admin_client.post(f"{url}/{case.id}/cancel", json={"reason": "Wrong patient"}).status_code == 200
        assert admin_client.delete(f"{url}/{mistake_id}").status_code == 204

        db.expire_all()
        edit, cancel, delete = [
            entry
            for case_id in (case.id, mistake_id)
            for entry in sorted(_logs_for(db, resource_type, case_id), key=lambda e: e.id)
            if entry.id not in seen
        ]
        assert {entry.user_id for entry in (edit, cancel, delete)} == {user.id}
        assert (edit.action, edit.old_values, edit.new_values) == (
            "UPDATE", {"collection_site": "Cervix"}, {"collection_site": "Vaginal vault"}
        )
        assert cancel.action == "UPDATE"
        assert cancel.new_values["is_cancelled"] is True
        assert cancel.new_values["cancel_reason"] == "Wrong patient"
        assert (delete.action, delete.old_values["accession_no"]) == ("DELETE", mistake_no)


class TestSettings:
    def test_turning_a_rule_off_is_logged(self, db, admin_client, admin_user):
        setting = make_system_setting(db, enable_gyne_qc_system=True, require_all_gyne_sign=True)

        r = admin_client.patch("/system-settings/update", json={"enable_gyne_qc_system": False, "require_all_gyne_sign": True})
        assert r.status_code == 200, r.text

        (entry,) = _updates(db, "SystemSetting", setting.id)
        assert entry.user_id == admin_user[0].id
        assert entry.old_values == {"enable_gyne_qc_system": True}
        assert entry.new_values == {"enable_gyne_qc_system": False}

    def test_a_new_channel_target_is_logged_without_the_credentials(self, db):
        channel = NotificationChannel(platform="slack", name="Alerts", credentials={"token": "s3cret-one"})
        db.add(channel)
        db.commit()
        channel_id = channel.id
        channel.credentials = {"token": "s3cret-two"}
        db.commit()
        db.delete(channel)
        db.commit()

        create, update, delete = sorted(
            _logs_for(db, "NotificationChannel", channel_id), key=lambda e: e.id
        )
        assert [e.action for e in (create, update, delete)] == ["CREATE", "UPDATE", "DELETE"]
        assert create.new_values["name"] == delete.old_values["name"] == "Alerts"
        assert update.old_values["credentials"] != update.new_values["credentials"]
        for entry in (create, update, delete):
            assert "s3cret" not in f"{entry.old_values} {entry.new_values}"

    @pytest.mark.parametrize("make, field, old, new", [
        (lambda: NotificationRule(event_key=f"e_{uuid.uuid4().hex[:8]}", channel_ids=[1]), "channel_ids", [1], [2]),
        (lambda: ScheduledNotificationRule(rule_type="outlab", channel_ids=[1]), "channel_ids", [1], [2]),
        (lambda: LlmProfile(display_name="Local", model="m", base_url="http://ai.lan"),
         "base_url", "http://ai.lan", "http://elsewhere"),
    ], ids=["rule", "scheduled_rule", "llm_profile"])
    def test_where_results_are_sent_is_logged(self, db, make, field, old, new):
        row = make()
        db.add(row)
        db.commit()
        db.refresh(row)
        setattr(row, field, new)
        db.commit()

        (entry,) = _updates(db, type(row).__name__, row.id)
        assert (entry.old_values, entry.new_values) == ({field: old}, {field: new})
        db.delete(row)
        db.commit()
