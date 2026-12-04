"""A surgical report after a signed one ("Add new report") saves only the
specimens ticked "Update Diagnosis". The others keep their earlier diagnosis:
they get no row in the new round, the new round's section of the report lists
only the ticked ones, and a report that shows the latest round alone still
lists every specimen."""

import pytest
from fastapi import HTTPException

from app.crud.surgical_diagnosis import bulk_save_draft_orchestrator
from app.crud.surgical_report import finalize_and_snapshot_orchestrator
from app.crud.surgical_report_builder import (
    _unchanged_specimen_diags,
    prepare_report_data,
)
from app.models.surgical_diagnosis import SurgicalDiagnosis
from app.models.surgical_specimen import SurgicalSpecimen
from app.schemas.surgical_bulk import DiagnosisEntry
from tests.factories import (
    build_bulk_save_payload,
    clear_system_settings,
    make_signable_case,
    make_system_setting,
)


def _two_specimen_case(db, registrar_id):
    case, spec_a = make_signable_case(db, registrar_id=registrar_id)
    spec_b = SurgicalSpecimen(case_id=case.id, specimen_label="B", specimen_name="Second Specimen")
    db.add(spec_b)
    db.commit()
    db.refresh(spec_b)
    return case, spec_a, spec_b


def _payload(case, spec_a, spec_b, pathologist_id, a, b, mode="individual", **overrides):
    """a / b: (diagnosis text, ticked)."""
    return build_bulk_save_payload(
        case.id, spec_a.id, pathologist_id,
        diagnosis_mode=mode,
        diagnoses={
            spec_a.id: DiagnosisEntry(diagnosis=a[0], is_active=a[1]),
            spec_b.id: DiagnosisEntry(diagnosis=b[0], is_active=b[1]),
        },
        **overrides,
    )


def _signed_first_report(db, admin_user, two_pathologists):
    registrar, _ = admin_user
    path1, _ = two_pathologists
    case, spec_a, spec_b = _two_specimen_case(db, registrar.id)
    finalize_and_snapshot_orchestrator(
        db, case.id,
        _payload(case, spec_a, spec_b, path1.id, ("first A", True), ("first B", True)),
        path1.id,
    )
    return case, spec_a, spec_b, path1


def _rows(db, case_id, order):
    return {
        d.surgical_specimen_id: d
        for d in db.query(SurgicalDiagnosis)
        .filter(SurgicalDiagnosis.case_id == case_id, SurgicalDiagnosis.diagnosis_order == order)
        .all()
    }


class TestSavingANewReport:
    def test_first_report_saves_every_specimen_whatever_the_tick(self, db, admin_user, two_pathologists):
        registrar, _ = admin_user
        path1, _ = two_pathologists
        case, spec_a, spec_b = _two_specimen_case(db, registrar.id)

        bulk_save_draft_orchestrator(
            db, _payload(case, spec_a, spec_b, path1.id, ("A", True), ("B", False)), path1.id
        )

        assert set(_rows(db, case.id, 1)) == {spec_a.id, spec_b.id}

    def test_unticked_specimen_gets_no_row_in_the_new_report(self, db, admin_user, two_pathologists):
        clear_system_settings(db)
        case, spec_a, spec_b, path1 = _signed_first_report(db, admin_user, two_pathologists)

        bulk_save_draft_orchestrator(
            db, _payload(case, spec_a, spec_b, path1.id, ("revised A", True), ("first B", False)), path1.id
        )

        round_2 = _rows(db, case.id, 2)
        assert set(round_2) == {spec_a.id}
        assert round_2[spec_a.id].diagnosis == "revised A"
        # The signed first report is left as it was.
        assert {d.diagnosis for d in _rows(db, case.id, 1).values()} == {"first A", "first B"}

    def test_unticking_after_a_save_takes_the_specimen_back_out(self, db, admin_user, two_pathologists):
        clear_system_settings(db)
        case, spec_a, spec_b, path1 = _signed_first_report(db, admin_user, two_pathologists)
        bulk_save_draft_orchestrator(
            db, _payload(case, spec_a, spec_b, path1.id, ("revised A", True), ("revised B", True)), path1.id
        )

        bulk_save_draft_orchestrator(
            db, _payload(case, spec_a, spec_b, path1.id, ("revised A", True), ("revised B", False)), path1.id
        )

        assert set(_rows(db, case.id, 2)) == {spec_a.id}

    def test_individual_report_with_nothing_ticked_is_refused(self, db, admin_user, two_pathologists):
        clear_system_settings(db)
        case, spec_a, spec_b, path1 = _signed_first_report(db, admin_user, two_pathologists)
        bulk_save_draft_orchestrator(
            db, _payload(case, spec_a, spec_b, path1.id, ("revised A", True), ("first B", False)), path1.id
        )

        with pytest.raises(HTTPException) as exc:
            bulk_save_draft_orchestrator(
                db, _payload(case, spec_a, spec_b, path1.id, ("revised A", False), ("first B", False)), path1.id
            )

        assert exc.value.status_code == 422
        assert "Update Diagnosis" in exc.value.detail
        # The draft saved before is still there.
        assert set(_rows(db, case.id, 2)) == {spec_a.id}

    def test_integrated_report_keeps_its_case_text_with_nothing_ticked(self, db, admin_user, two_pathologists):
        clear_system_settings(db)
        case, spec_a, spec_b, path1 = _signed_first_report(db, admin_user, two_pathologists)

        bulk_save_draft_orchestrator(
            db,
            _payload(
                case, spec_a, spec_b, path1.id, (None, False), (None, False),
                mode="integrated", case_diagnosis_text="combined revision",
            ),
            path1.id,
        )

        round_2 = _rows(db, case.id, 2)
        assert set(round_2) == {None}
        assert round_2[None].diagnosis == "combined revision"


class TestReportText:
    def test_new_report_section_lists_only_the_ticked_specimens(self, db, admin_user, two_pathologists):
        make_system_setting(db, is_cumulative_report=True)
        case, spec_a, spec_b, path1 = _signed_first_report(db, admin_user, two_pathologists)
        bulk_save_draft_orchestrator(
            db, _payload(case, spec_a, spec_b, path1.id, ("revised A", True), ("first B", False)), path1.id
        )

        summary = prepare_report_data(db, case.id)["diagnosis_summary"]
        addendum, original = summary.split("DIAGNOSIS REPORT")

        assert "ADDENDUM REPORT" in addendum
        assert "revised A" in addendum
        assert "first B" not in addendum
        assert "first A" in original and "first B" in original

    def test_latest_round_only_report_still_lists_unticked_specimens(self, db, admin_user, two_pathologists):
        make_system_setting(db, is_cumulative_report=False)
        case, spec_a, spec_b, path1 = _signed_first_report(db, admin_user, two_pathologists)
        bulk_save_draft_orchestrator(
            db, _payload(case, spec_a, spec_b, path1.id, ("revised A", True), ("first B", False)), path1.id
        )

        summary = prepare_report_data(db, case.id)["diagnosis_summary"]

        assert "ADDENDUM REPORT" in summary
        assert "DIAGNOSIS REPORT" not in summary
        assert "revised A" in summary
        assert "first B" in summary
        assert "first A" not in summary
        # A listed first, B second.
        assert summary.index("revised A") < summary.index("first B")


class _Diag:
    def __init__(self, specimen_id, diagnosis, level="SPECIMEN"):
        self.surgical_specimen_id = specimen_id
        self.diagnosis = diagnosis
        self.diagnosis_level = level


class TestUnchangedSpecimenDiags:
    def test_takes_the_newest_earlier_diagnosis(self):
        groups = {
            1: [_Diag(1, "A1"), _Diag(2, "B1")],
            2: [_Diag(1, "A2"), _Diag(2, "B2")],
            3: [_Diag(1, "A3")],
        }

        carried = _unchanged_specimen_diags(groups, 3, groups[3])

        assert [d.diagnosis for d in carried] == ["B2"]

    def test_skips_an_earlier_round_that_left_the_specimen_out(self):
        groups = {
            1: [_Diag(1, "A1"), _Diag(2, "B1")],
            2: [_Diag(1, "A2")],
            3: [_Diag(1, "A3")],
        }

        carried = _unchanged_specimen_diags(groups, 3, groups[3])

        assert [d.diagnosis for d in carried] == ["B1"]

    def test_stops_at_an_integrated_round(self):
        groups = {
            1: [_Diag(1, "A1"), _Diag(2, "B1")],
            2: [_Diag(None, "combined", level="CASE"), _Diag(1, None), _Diag(2, None)],
            3: [_Diag(1, "A3")],
        }

        assert _unchanged_specimen_diags(groups, 3, groups[3]) == []
