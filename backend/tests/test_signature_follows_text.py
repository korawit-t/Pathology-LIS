"""A signature stands for the text it was given to.

Signatures were matched on the user alone, so a result changed after somebody
had signed it went out over their name: Alpha signs "benign", Beta rewrites it
to "carcinoma" and signs, and the report carries both signatures.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.models.gyne_diagnosis import GyneDiagnosis
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.models.nongyne_diagnosis import NongyneDiagnosis
from app.models.surgical_diagnosis import SurgicalDiagnosis
from app.models.surgical_report import ReportSigner, SurgicalReport
from app.schemas.surgical_bulk import DiagnosisEntry
from app.utils.report_text import words
from app.utils.time import local_now
from main import app
from tests.conftest import _login, _make_user
from tests.factories import (
    build_bulk_save_payload,
    clear_system_settings,
    make_bare_gyne_case,
    make_bare_nongyne_case,
    make_signable_case,
    make_system_setting,
)

PWD = "TestPass1!"
BENIGN = "<p>BENIGN TISSUE</p>"
CANCER = "<p>INVASIVE CARCINOMA</p>"


@pytest.fixture(autouse=True)
def _isolate_system_settings(db):
    yield
    db.rollback()
    clear_system_settings(db)


@pytest.fixture
def people(db):
    """Three accounts, each with a signed-in client of its own."""

    def make(role):
        u = _make_user(db, f"sf_{uuid.uuid4().hex[:10]}", PWD, [role])[0]
        return u, _login(TestClient(app), u.username, PWD)

    return make("pathologist"), make("pathologist"), make("senior_pathologist")


def _now():
    return local_now().isoformat()


# ─── Surgical ────────────────────────────────────────────────────────────────


class TestSurgical:
    @pytest.fixture
    def case(self, db, people):
        return make_signable_case(db, registrar_id=people[0][0].id)

    def _body(self, case, people, dx=BENIGN, micro="m", gross=None):
        (alpha, _), (beta, _), _ = people
        surgical_case, specimen = case
        return build_bulk_save_payload(
            surgical_case.id,
            specimen.id,
            alpha.id,
            diagnoses={specimen.id: DiagnosisEntry(diagnosis=dx, microscopic_description=micro)},
            gross_descriptions={} if gross is None else {specimen.id: gross},
            pathologists=[
                {"user_id": alpha.id, "role": "primary"},
                {"user_id": beta.id, "role": "co-signer"},
            ],
        ).model_dump(mode="json")

    def _sign(self, client, case, body):
        r = client.post(f"/surgical-reports/{case[0].id}/finalize-snapshot", json=body)
        assert r.status_code == 200, r.text
        return r.json()["status"]

    def _save(self, client, body):
        r = client.post("/surgical-diagnoses/bulk-save-draft", json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def _signed(self, db, case) -> set:
        db.expire_all()
        report = db.query(SurgicalReport).filter_by(case_id=case[0].id).one()
        return {s.user_id for s in report.signers if s.signed_at}

    def test_a_changed_diagnosis_waits_for_the_first_signer_again(self, db, people, case):
        make_system_setting(db, require_all_pathologists_sign=True)
        (alpha, a), (beta, b), _ = people
        assert self._sign(a, case, self._body(case, people)) == "draft"

        assert self._sign(b, case, self._body(case, people, dx=CANCER)) == "draft"
        assert self._signed(db, case) == {beta.id}

        assert self._sign(a, case, self._body(case, people, dx=CANCER)) == "published"
        assert self._signed(db, case) == {alpha.id, beta.id}

    def test_so_does_a_changed_heading(self, db, people, case):
        make_system_setting(db, require_all_pathologists_sign=True)
        (alpha, a), (beta, b), _ = people
        for client in (a, b):
            self._sign(client, case, self._body(case, people))
        addendum = {**self._body(case, people), "global_entry_type": "Addendum"}
        self._sign(b, case, addendum)

        # A note on an addendum is not printed, so nobody signs again for it.
        self._save(a, {**addendum, "global_revision_reason": "cell block"})
        assert self._signed_round_two(db, case) == {beta.id}

        self._save(a, {**addendum, "global_entry_type": "Revised", "global_revision_reason": "re-read"})
        assert self._signed_round_two(db, case) == set()

    def _signed_round_two(self, db, case) -> set:
        db.expire_all()
        signers = db.query(ReportSigner).join(SurgicalReport).filter(
            SurgicalReport.case_id == case[0].id, ReportSigner.diagnosis_order == 2
        )
        return {s.user_id for s in signers if s.signed_at}

    def test_default_settings_a_co_signature_does_not_outlive_the_text(self, db, people, case):
        make_system_setting(db)
        (alpha, a), (beta, b), _ = people
        self._sign(b, case, self._body(case, people))
        assert self._signed(db, case) == {beta.id}

        assert self._sign(a, case, self._body(case, people, dx=CANCER)) == "published"

        assert self._signed(db, case) == {alpha.id}
        # Beta reads the new text and co-signs it, as anyone who has not signed.
        waiting = b.get("/surgical-reports/pending-cosign").json()["items"]
        assert [r["case_id"] for r in waiting] == [case[0].id]

    @pytest.mark.parametrize(
        "change", [{"micro": "other words"}, {"gross": "<p>3 cm nodule</p>"}]
    )
    def test_the_other_printed_text_counts_too(self, db, people, case, change):
        make_system_setting(db, require_all_pathologists_sign=True)
        (_, a), (_, b), _ = people
        self._sign(a, case, self._body(case, people, gross="<p>1 cm nodule</p>"))

        self._save(b, self._body(case, people, **{"gross": "<p>1 cm nodule</p>", **change}))

        assert self._signed(db, case) == set()

    def test_the_same_words_keep_the_signature(self, db, people, case):
        make_system_setting(db, require_all_pathologists_sign=True)
        (alpha, a), (beta, b), _ = people
        self._sign(a, case, self._body(case, people))

        same = self._body(case, people, dx="<div>BENIGN&nbsp; TISSUE</div>")
        assert self._sign(b, case, same) == "published"
        assert self._signed(db, case) == {alpha.id, beta.id}

    def test_your_own_rewrite_needs_your_signature_again(self, db, people, case):
        """Saved, not signed: the signature on record was for the old text."""
        make_system_setting(db, require_all_pathologists_sign=True)
        (_, a), (beta, b), _ = people
        self._sign(a, case, self._body(case, people))
        self._save(a, self._body(case, people, dx=CANCER))

        assert self._sign(b, case, self._body(case, people, dx=CANCER)) == "draft"
        assert self._signed(db, case) == {beta.id}

    def test_an_addendum_leaves_the_first_report_signed(self, db, people, case):
        make_system_setting(db)
        (alpha, a), _, _ = people
        self._sign(a, case, self._body(case, people))
        self._save(a, self._body(case, people, dx=CANCER))

        db.expire_all()
        first = (
            db.query(ReportSigner)
            .join(SurgicalReport)
            .filter(SurgicalReport.case_id == case[0].id, ReportSigner.diagnosis_order == 1)
        )
        assert {s.user_id for s in first if s.signed_at} == {alpha.id}


# ─── Cytology ────────────────────────────────────────────────────────────────


KINDS = {
    "gyne": (make_bare_gyne_case, GyneDiagnosis, "interpretation", "require_all_gyne_sign"),
    "nongyne": (make_bare_nongyne_case, NongyneDiagnosis, "diagnosis", "require_all_non_gyne_sign"),
}


class _Cyto:
    def __init__(self, db, people, kind):
        self.db, self.kind = db, kind
        (self.alpha, self.a), (self.beta, self.b), (self.senior, self.s) = people
        make_case, self.model, self.field, self.require_all = KINDS[kind]
        self.case = make_case(db, registrar_id=self.alpha.id)

    def signers(self, alpha=False, beta=False):
        return [
            {"user_id": self.alpha.id, "role": "primary", "signed_at": _now() if alpha else None},
            {"user_id": self.beta.id, "role": "co-signer", "signed_at": _now() if beta else None},
        ]

    def create(self, client, text, signers, **more):
        r = client.post(
            f"/{self.kind}-diagnosis",
            json={"case_id": self.case.id, self.field: text, "signers": signers, **more},
        )
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def put(self, client, diag_id, **body):
        r = client.put(f"/{self.kind}-diagnosis/{diag_id}", json=body)
        assert r.status_code == 200, r.text

    def publish(self, client, signers):
        return client.post(
            f"/{self.kind}-cyto-reports/{self.case.id}/publish", json={"signers": signers}
        )

    def signed(self, diag_id) -> set:
        self.db.expire_all()
        return {s["user_id"] for s in self.db.get(self.model, diag_id).signers if s["signed_at"]}


@pytest.fixture(params=["gyne", "nongyne"])
def cyto(request, db, people):
    return _Cyto(db, people, request.param)


class TestCytology:
    @pytest.mark.parametrize("sends_signers", [True, False])
    def test_a_changed_result_takes_the_signature_off(self, db, cyto, sends_signers):
        make_system_setting(db, **{cyto.require_all: True})
        diag = cyto.create(cyto.a, BENIGN, cyto.signers(alpha=True))
        assert cyto.signed(diag) == {cyto.alpha.id}

        more = {"signers": cyto.signers(alpha=True)} if sends_signers else {}
        cyto.put(cyto.b, diag, **{cyto.field: CANCER}, **more)
        assert cyto.signed(diag) == set()

        r = cyto.publish(cyto.b, cyto.signers(alpha=True, beta=True))
        assert r.status_code == 409, r.text
        assert "still waiting on a signature" in r.json()["detail"]

    def test_the_same_words_keep_the_signature(self, db, cyto):
        make_system_setting(db, **{cyto.require_all: True})
        diag = cyto.create(cyto.a, BENIGN, cyto.signers(alpha=True))

        cyto.put(
            cyto.b,
            diag,
            **{cyto.field: "<div>BENIGN TISSUE </div>"},
            signers=cyto.signers(alpha=True, beta=True),
        )

        assert cyto.signed(diag) == {cyto.alpha.id, cyto.beta.id}
        assert cyto.publish(cyto.b, cyto.signers(alpha=True, beta=True)).status_code == 200

    def test_whoever_changes_it_may_sign_the_new_text(self, db, cyto):
        make_system_setting(db, **{cyto.require_all: True})
        diag = cyto.create(cyto.a, BENIGN, cyto.signers(alpha=True))

        cyto.put(
            cyto.b,
            diag,
            **{cyto.field: CANCER},
            signers=cyto.signers(alpha=True, beta=True),
        )

        assert cyto.signed(diag) == {cyto.beta.id}

    def test_only_the_primary_signs_leaves_the_list_alone(self, db, cyto):
        """With the setting off the screen stamps every listed signer on
        purpose, so there is no signature here to protect."""
        make_system_setting(db)
        diag = cyto.create(cyto.a, BENIGN, cyto.signers(alpha=True, beta=True))
        cyto.put(cyto.b, diag, **{cyto.field: CANCER})
        assert cyto.signed(diag) == {cyto.alpha.id, cyto.beta.id}


class TestScreener:
    """A non-gyne screener signs when handing the case over, before the
    pathologist writes the result."""

    def test_the_screening_signature_outlives_the_pathologists_text(self, db, people):
        make_system_setting(
            db, require_all_non_gyne_sign=True, enable_non_gyne_approve_system=True
        )
        cyto = _Cyto(db, people, "nongyne")
        screener = {"user_id": cyto.alpha.id, "role": "cytotechnologist", "signed_at": _now()}
        primary = {"user_id": cyto.beta.id, "role": "primary", "signed_at": None}
        diag = cyto.create(cyto.a, BENIGN, [screener, primary])

        cyto.put(cyto.b, diag, diagnosis=CANCER, signers=[screener, primary])
        assert cyto.signed(diag) == {cyto.alpha.id}
        assert cyto.publish(cyto.b, [screener, primary]).status_code == 200

        report = db.query(NongyneCytoReport).filter_by(case_id=cyto.case.id).one()
        assert cyto.s.post(
            f"/approvals/nongyne/{report.id}", json={"action": "REJECT", "comment": "x"}
        ).status_code == 200
        assert cyto.signed(diag) == {cyto.alpha.id}


class TestSentBack:
    def test_non_gyne_returned_by_the_approver_is_signed_again_by_everyone(self, db, people):
        make_system_setting(
            db, require_all_non_gyne_sign=True, enable_non_gyne_approve_system=True
        )
        cyto = _Cyto(db, people, "nongyne")
        diag = cyto.create(cyto.a, BENIGN, cyto.signers(alpha=True))
        cyto.put(cyto.b, diag, signers=cyto.signers(alpha=True, beta=True))
        assert cyto.publish(cyto.a, cyto.signers(alpha=True, beta=True)).status_code == 200
        report = db.query(NongyneCytoReport).filter_by(case_id=cyto.case.id).one()

        r = cyto.s.post(
            f"/approvals/nongyne/{report.id}", json={"action": "REJECT", "comment": "check"}
        )

        assert r.status_code == 200, r.text
        assert cyto.signed(diag) == set()
        # It is back on both worklists; a signature kept it off its owner's.
        for client, person in ((cyto.a, cyto.alpha), (cyto.b, cyto.beta)):
            listed = client.get(
                "/nongyne-cytology",
                params={"exclude_signed_by": person.id, "search": cyto.case.accession_no},
            ).json()
            assert cyto.case.id in [c["id"] for c in listed["items"]]
        assert cyto.publish(cyto.a, cyto.signers(alpha=True, beta=True)).status_code == 409

    def test_gyne_disagreed_with_at_review_is_signed_again(self, db, people):
        make_system_setting(db)
        cyto = _Cyto(db, people, "gyne")
        diag = cyto.create(cyto.a, BENIGN, cyto.signers(alpha=True))
        cyto.case.status = "pending_review"
        db.commit()

        r = cyto.s.post(
            f"/gyne-cyto-reports/cases/{cyto.case.id}/complete-review",
            json={"review_result": "disagree", "discrepancy_level": "major"},
        )

        assert r.status_code == 200, r.text
        assert cyto.signed(diag) == set()


class TestNextReport:
    def test_an_addendum_does_not_borrow_the_first_reports_signature(self, db, people):
        make_system_setting(db, require_all_non_gyne_sign=True)
        cyto = _Cyto(db, people, "nongyne")
        first = cyto.create(cyto.a, BENIGN, cyto.signers(alpha=True))
        cyto.put(cyto.b, first, signers=cyto.signers(alpha=True, beta=True))
        assert cyto.publish(cyto.a, cyto.signers(alpha=True, beta=True)).status_code == 200
        second = cyto.create(cyto.a, CANCER, cyto.signers(alpha=True), entry_type="Addendum")

        r = cyto.publish(cyto.a, cyto.signers(alpha=True, beta=True))
        assert r.status_code == 409, r.text

        cyto.put(cyto.b, second, signers=cyto.signers(alpha=True, beta=True))
        assert cyto.publish(cyto.b, cyto.signers(alpha=True, beta=True)).status_code == 200
        assert cyto.signed(second) == {cyto.alpha.id, cyto.beta.id}

    @pytest.mark.parametrize("require_all", [True, False])
    @pytest.mark.parametrize("sends_signers", [True, False])
    def test_a_gyne_revision_starts_unsigned(self, db, people, require_all, sends_signers):
        make_system_setting(db, require_all_gyne_sign=require_all)
        cyto = _Cyto(db, people, "gyne")
        first = cyto.create(cyto.a, BENIGN, cyto.signers(alpha=True))
        body = {"interpretation": CANCER, "revised_reason": "second look"}
        if sends_signers:
            # What the screen sends; under require-all a claim makes no difference.
            body["signers"] = cyto.signers(alpha=require_all)

        r = cyto.b.put(f"/gyne-diagnosis/{first}/revise", json=body)

        assert r.status_code == 200, r.text
        assert cyto.signed(r.json()["id"]) == set()
        assert cyto.signed(first) == {cyto.alpha.id}


# ─── One diagnosis row cannot be written, or marked signed, on its own ───────


class TestNoSingleRowWrites:
    def test_a_draft_cannot_be_marked_signed(self, db, people):
        make_system_setting(db)
        (alpha, a), (_, b), _ = people
        case, specimen = make_signable_case(db, registrar_id=alpha.id)
        body = build_bulk_save_payload(case.id, specimen.id, alpha.id).model_dump(mode="json")
        assert a.post("/surgical-diagnoses/bulk-save-draft", json=body).status_code == 200
        row = db.query(SurgicalDiagnosis).filter_by(case_id=case.id).one()
        change = {"status": "signed", "diagnosis": CANCER}

        assert b.patch(f"/surgical-diagnoses/{row.id}", json=change).status_code == 405
        created = b.post(
            "/surgical-diagnoses",
            json={
                **change,
                "case_id": case.id,
                "surgical_specimen_id": specimen.id,
                "diagnosis_level": "SPECIMEN",
            },
        )
        assert created.status_code in (404, 405)

        db.expire_all()
        row = db.query(SurgicalDiagnosis).filter_by(case_id=case.id).one()
        assert (row.status, row.diagnosis) == ("draft", "Test diagnosis")


class TestWords:
    @pytest.mark.parametrize(
        "a, b",
        [
            ("<p>a</p><p>b</p>", "a b"),
            ("x &amp;&nbsp;y", "<div>x & y</div>"),
            (None, "<p></p>"),
            ("a<!-- note -->", "a"),
        ],
    )
    def test_markup_and_spacing_do_not_count(self, a, b):
        assert words(a) == words(b)

    def test_a_less_than_sign_is_not_a_tag(self):
        assert words("size <5 mm and >3 mm") != words("size <9 mm and >3 mm")
        assert words("CEA<normal, CA19-9 >1000") != words("CEA<high, CA19-9 >1000")
        assert words("<p>Mass <Rt breast></p>") != words("<p>Mass <Lt breast></p>")
