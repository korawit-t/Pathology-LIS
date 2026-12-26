import re
import uuid
from pathlib import Path

from tests.conftest import _login, _make_user
from tests.factories import (
    make_signable_case,
    make_block,
    make_anatomical_pathology_test,
    make_patient,
    make_hospital,
)


def _order_molecular_test(db, pathologist_client, admin_user, is_external=False):
    registrar, _ = admin_user
    case, specimen = make_signable_case(db, registrar_id=registrar.id)
    block = make_block(db, specimen.id)
    ap_test = make_anatomical_pathology_test(
        db, category="Molecular", system_code=None, name="EGFR Mutation Analysis"
    )
    ap_test.is_external = is_external
    db.commit()

    resp = pathologist_client.post(
        "/surgical-block-stains",
        json={"block_id": block.id, "test_id": ap_test.id, "slide_no": 1},
    )
    assert resp.status_code == 200, resp.text
    return case, resp.json()


class TestMolecularCaseAutoCreation:
    def test_ordering_molecular_test_creates_molecular_case(self, db, pathologist_client, admin_user):
        case, stain = _order_molecular_test(db, pathologist_client, admin_user, is_external=False)

        listed = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id})
        assert listed.status_code == 200, listed.text
        items = listed.json()
        assert len(items) == 1

        mcase = items[0]
        assert re.match(r"^M\d{2}-\d{5}$", mcase["accession_no"])
        assert mcase["parent_case_id"] == case.id
        assert mcase["parent_case_accession_no"] == case.accession_no
        assert mcase["status"] == "pending"
        assert mcase["is_outlab"] is False

    def test_ordering_non_molecular_test_does_not_create_molecular_case(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        ihc_test = make_anatomical_pathology_test(db, category="IHC", system_code=None, name="ER")

        resp = pathologist_client.post(
            "/surgical-block-stains",
            json={"block_id": block.id, "test_id": ihc_test.id, "slide_no": 1},
        )
        assert resp.status_code == 200, resp.text

        listed = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id})
        assert listed.status_code == 200
        assert listed.json() == []


class TestMolecularCaseFinalize:
    def test_finalize_with_free_text_result(self, db, pathologist_client, admin_user):
        case, _ = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]

        resp = pathologist_client.post(
            f"/molecular-cases/{mcase['id']}/finalize",
            json={"result_text": "EGFR exon 19 deletion detected, VAF 12%"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "reported"
        assert body["reported_at"] is not None
        assert body["result_text"] == "EGFR exon 19 deletion detected, VAF 12%"

    def test_finalize_without_result_or_pdf_fails(self, db, pathologist_client, admin_user):
        case, _ = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]

        resp = pathologist_client.post(f"/molecular-cases/{mcase['id']}/finalize", json={})
        assert resp.status_code == 400

    def test_finalize_with_only_a_blank_rich_text_paragraph_fails(self, db, pathologist_client, admin_user):
        """result_text is now rich HTML from the same TipTap editor Surgical's
        diagnosis fields use — an "empty" editor still emits "<p></p>", which
        must not count as a real result (see html_text.is_blank_html)."""
        case, _ = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]

        resp = pathologist_client.post(
            f"/molecular-cases/{mcase['id']}/finalize", json={"result_text": "<p>&nbsp;</p>"}
        )
        assert resp.status_code == 400

    def test_outlab_pdf_upload_allows_finalize_without_free_text(self, db, pathologist_client, admin_user):
        case, _ = _order_molecular_test(db, pathologist_client, admin_user, is_external=True)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]
        assert mcase["is_outlab"] is True

        pdf_bytes = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
        upload = pathologist_client.post(
            f"/molecular-cases/{mcase['id']}/outlab-pdf",
            files={"file": ("result.pdf", pdf_bytes, "application/pdf")},
        )
        assert upload.status_code == 200, upload.text
        assert upload.json()["outlab_pdf_path"]

        resp = pathologist_client.post(f"/molecular-cases/{mcase['id']}/finalize", json={})
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "reported"


class TestMolecularCaseStandaloneRegistration:
    def test_create_standalone_case_has_no_parent(self, db, pathologist_client, admin_user):
        patient = make_patient(db, name="Standalone Patient")
        ap_test = make_anatomical_pathology_test(
            db, category="Molecular", system_code=None, name="BRAF Mutation Analysis"
        )

        resp = pathologist_client.post(
            "/molecular-cases",
            json={"patient_id": patient.id, "ap_test_id": ap_test.id, "hn": "HN-STANDALONE-1"},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert re.match(r"^M\d{2}-\d{5}$", body["accession_no"])
        assert body["parent_case_id"] is None
        assert body["parent_case_accession_no"] is None
        assert body["hn"] == "HN-STANDALONE-1"
        assert "Standalone Patient" in (body["patient_name"] or "")
        assert body["status"] == "pending"

        listed = pathologist_client.get("/molecular-cases", params={"status": "pending"})
        assert any(c["id"] == body["id"] for c in listed.json())

    def test_standalone_case_can_be_finalized(self, db, pathologist_client, admin_user):
        patient = make_patient(db, name="Standalone Patient 2")
        ap_test = make_anatomical_pathology_test(
            db, category="Molecular", system_code=None, name="KRAS Mutation Analysis"
        )
        create = pathologist_client.post(
            "/molecular-cases", json={"patient_id": patient.id, "ap_test_id": ap_test.id}
        )
        case_id = create.json()["id"]

        resp = pathologist_client.post(
            f"/molecular-cases/{case_id}/finalize", json={"result_text": "KRAS G12D detected"}
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "reported"


def _make_valid_pdf_bytes() -> bytes:
    """A minimal but genuinely parseable one-page PDF — the earlier
    hand-rolled `%PDF...trailer...%%EOF` stub is enough to satisfy the
    upload's magic-byte check but PyMuPDF can't rasterize it, so it can't
    exercise the cover-sheet merge path."""
    import io as _io
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = _io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class TestMolecularCaseOutlabPdfCoverSheet:
    def test_download_renders_cover_pages_with_case_info(self, db, pathologist_client, admin_user):
        import io as _io
        from pypdf import PdfReader

        case, _ = _order_molecular_test(db, pathologist_client, admin_user, is_external=True)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]

        upload = pathologist_client.post(
            f"/molecular-cases/{mcase['id']}/outlab-pdf",
            files={"file": ("result.pdf", _make_valid_pdf_bytes(), "application/pdf")},
        )
        assert upload.status_code == 200, upload.text

        resp = pathologist_client.get(f"/molecular-cases/{mcase['id']}/outlab-pdf")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/pdf"
        cover_pdf = resp.content
        assert cover_pdf.startswith(b"%PDF")

        reader = PdfReader(_io.BytesIO(cover_pdf))
        # One cover page per page of the upload, and nothing appended after
        # them — see get_outlab_pdf_with_cover for why the lab's own file is
        # no longer merged in behind the cover.
        assert len(reader.pages) == 1
        cover_text = reader.pages[0].extract_text() or ""
        # The cover shows the Molecular case's OWN accession (M26-...), not the
        # parent Surgical case's — but patient/hospital resolve through the parent
        # (letter-spacing CSS on the header splits "CONSULT" in extracted text,
        # so match on "EXTERNAL" rather than the exact heading string).
        assert mcase["accession_no"] in cover_text
        assert "EXTERNAL" in cover_text
        assert case.hospital.name in cover_text

    def test_standalone_case_cover_uses_own_accession(self, db, pathologist_client, admin_user):
        import io as _io
        from pypdf import PdfReader

        patient = make_patient(db, name="Cover Sheet Patient")
        ap_test = make_anatomical_pathology_test(db, category="Molecular", system_code=None, name="ROS1 FISH")
        ap_test.is_external = True
        db.commit()
        created = pathologist_client.post(
            "/molecular-cases", json={"patient_id": patient.id, "ap_test_id": ap_test.id}
        ).json()

        upload = pathologist_client.post(
            f"/molecular-cases/{created['id']}/outlab-pdf",
            files={"file": ("result.pdf", _make_valid_pdf_bytes(), "application/pdf")},
        )
        assert upload.status_code == 200, upload.text

        resp = pathologist_client.get(f"/molecular-cases/{created['id']}/outlab-pdf")
        assert resp.status_code == 200
        reader = PdfReader(_io.BytesIO(resp.content))
        cover_text = reader.pages[0].extract_text() or ""
        assert created["accession_no"] in cover_text


class TestMolecularCaseDemographicUpdate:
    def test_update_standalone_case_demographics(self, db, pathologist_client, admin_user):
        patient = make_patient(db, name="Editable Patient")
        hospital = make_hospital(db)
        ap_test = make_anatomical_pathology_test(db, category="Molecular", system_code=None, name="NRAS")
        created = pathologist_client.post(
            "/molecular-cases", json={"patient_id": patient.id, "ap_test_id": ap_test.id}
        ).json()

        resp = pathologist_client.patch(
            f"/molecular-cases/{created['id']}",
            json={
                "hospital_id": hospital.id,
                "hn": "HN-EDITED-1",
                "clinical_diagnosis": "Lung adenocarcinoma, R/O EGFR mutation",
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["hospital_id"] == hospital.id
        assert body["hn"] == "HN-EDITED-1"
        assert body["clinical_diagnosis"] == "Lung adenocarcinoma, R/O EGFR mutation"

        refetched = pathologist_client.get(f"/molecular-cases/{created['id']}").json()
        assert refetched["hospital_id"] == hospital.id
        assert refetched["hn"] == "HN-EDITED-1"

    def test_update_rejects_demographic_fields_on_parent_linked_case(self, db, pathologist_client, admin_user):
        case, _ = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]

        resp = pathologist_client.patch(f"/molecular-cases/{mcase['id']}", json={"hn": "HN-SHOULD-FAIL"})
        assert resp.status_code == 400

    def test_update_still_allows_result_fields_on_parent_linked_case(self, db, pathologist_client, admin_user):
        case, _ = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]

        resp = pathologist_client.patch(
            f"/molecular-cases/{mcase['id']}", json={"result_text": "Draft note", "is_outlab": True}
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["result_text"] == "Draft note"
        assert resp.json()["is_outlab"] is True


class TestMolecularCaseSearch:
    def test_search_matches_own_accession_no(self, db, pathologist_client, admin_user):
        patient = make_patient(db, name="Searchable Patient")
        ap_test = make_anatomical_pathology_test(db, category="Molecular", system_code=None, name="ALK FISH")
        created = pathologist_client.post(
            "/molecular-cases", json={"patient_id": patient.id, "ap_test_id": ap_test.id}
        ).json()

        resp = pathologist_client.get("/molecular-cases", params={"search": created["accession_no"]})
        assert resp.status_code == 200
        assert any(c["id"] == created["id"] for c in resp.json())

        resp_miss = pathologist_client.get("/molecular-cases", params={"search": "no-such-accession-xyz"})
        assert all(c["id"] != created["id"] for c in resp_miss.json())

    def test_search_matches_parent_case_accession_no(self, db, pathologist_client, admin_user):
        case, stain = _order_molecular_test(db, pathologist_client, admin_user)

        resp = pathologist_client.get("/molecular-cases", params={"search": case.accession_no})
        assert resp.status_code == 200
        items = resp.json()
        assert any(c["parent_case_id"] == case.id for c in items)

    def test_stain_id_filter_finds_the_case_spawned_from_that_order(self, db, pathologist_client, admin_user):
        """Lets StainManagementPage look up the accession of the Molecular
        case just spawned from a specific order, using only the created
        stain's own id (no need to know the Surgical case's numeric id)."""
        case, stain = _order_molecular_test(db, pathologist_client, admin_user)

        resp = pathologist_client.get("/molecular-cases", params={"stain_id": stain["id"]})
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 1
        assert items[0]["stain_id"] == stain["id"]
        assert items[0]["parent_case_id"] == case.id

    def test_search_matches_patient_name(self, db, pathologist_client, admin_user):
        patient = make_patient(db, name="UniqueFirstNameXyz")
        ap_test = make_anatomical_pathology_test(db, category="Molecular", system_code=None, name="EGFR")
        created = pathologist_client.post(
            "/molecular-cases", json={"patient_id": patient.id, "ap_test_id": ap_test.id}
        ).json()

        resp = pathologist_client.get("/molecular-cases", params={"search": "UniqueFirstNameXyz"})
        assert any(c["id"] == created["id"] for c in resp.json())


class TestMolecularCaseCancel:
    def test_cancel_removes_case_from_default_listing(self, db, pathologist_client, admin_user):
        case, _ = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]

        resp = pathologist_client.post(f"/molecular-cases/{mcase['id']}/cancel", json={"cancel_reason": "duplicate order"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["is_cancelled"] is True

        listed = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id})
        assert listed.json() == []


class TestMolecularCaseCascadeOnStainDeletion:
    def test_deleting_stain_hard_deletes_untouched_molecular_case(self, db, pathologist_client, admin_user):
        case, stain = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]

        resp = pathologist_client.delete(f"/surgical-block-stains/{stain['id']}")
        assert resp.status_code == 200, resp.text

        assert pathologist_client.get(f"/molecular-cases/{mcase['id']}").status_code == 404
        assert pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json() == []

    def test_deleting_stain_soft_cancels_molecular_case_with_a_result(self, db, pathologist_client, admin_user):
        case, stain = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]
        pathologist_client.patch(f"/molecular-cases/{mcase['id']}", json={"result_text": "draft finding"})

        resp = pathologist_client.delete(f"/surgical-block-stains/{stain['id']}")
        assert resp.status_code == 200, resp.text

        refetched = pathologist_client.get(f"/molecular-cases/{mcase['id']}")
        assert refetched.status_code == 200
        body = refetched.json()
        assert body["is_cancelled"] is True
        assert body["cancel_reason"] == "Parent stain order was deleted"
        assert body["result_text"] == "draft finding"

    def test_deleting_stain_is_blocked_when_molecular_case_already_reported(self, db, pathologist_client, admin_user):
        """A reported Molecular case is a signed-off clinical result — deleting
        its parent stain order must not be allowed to silently cancel it as a
        side effect. The user has to cancel the Molecular case explicitly."""
        case, stain = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]
        pathologist_client.post(f"/molecular-cases/{mcase['id']}/finalize", json={"result_text": "EGFR wild-type"})

        resp = pathologist_client.delete(f"/surgical-block-stains/{stain['id']}")
        assert resp.status_code == 400
        assert mcase["accession_no"] in resp.json()["detail"]

        # Nothing changed — stain still exists, case still reported and not cancelled.
        refetched = pathologist_client.get(f"/molecular-cases/{mcase['id']}").json()
        assert refetched["is_cancelled"] is False
        assert refetched["status"] == "reported"

    def test_deleting_stain_still_soft_cancels_a_reported_case_after_it_is_itself_cancelled(
        self, db, pathologist_client, admin_user
    ):
        """Once the Molecular case has been explicitly cancelled (regardless of
        its prior status), deleting the parent stain is no longer blocked."""
        case, stain = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]
        pathologist_client.post(f"/molecular-cases/{mcase['id']}/finalize", json={"result_text": "EGFR wild-type"})
        pathologist_client.post(f"/molecular-cases/{mcase['id']}/cancel", json={"cancel_reason": "duplicate order"})

        resp = pathologist_client.delete(f"/surgical-block-stains/{stain['id']}")
        assert resp.status_code == 200, resp.text

    def test_deleting_stain_with_no_molecular_case_is_unaffected(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        ihc_test = make_anatomical_pathology_test(db, category="IHC", system_code=None, name="ER Cascade")
        stain = pathologist_client.post(
            "/surgical-block-stains", json={"block_id": block.id, "test_id": ihc_test.id, "slide_no": 1}
        ).json()

        resp = pathologist_client.delete(f"/surgical-block-stains/{stain['id']}")
        assert resp.status_code == 200, resp.text


class TestMolecularCaseAssistPathologist:
    def test_ordering_from_stain_defaults_assist_pathologist_to_the_ordering_pathologist(
        self, db, pathologist_client, pathologist_user, admin_user
    ):
        ordering_pathologist, _ = pathologist_user
        case, _ = _order_molecular_test(db, pathologist_client, admin_user)

        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]
        assert mcase["assist_pathologist_id"] == ordering_pathologist.id
        assert mcase["assist_pathologist_name"]

    def test_ordering_from_stain_accepts_explicit_assist_pathologist_override(
        self, db, pathologist_client, admin_user, two_pathologists
    ):
        registrar, _ = admin_user
        _, other_pathologist = two_pathologists
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        ap_test = make_anatomical_pathology_test(
            db, category="Molecular", system_code=None, name="ALK Rearrangement"
        )

        resp = pathologist_client.post(
            "/surgical-block-stains",
            json={
                "block_id": block.id,
                "test_id": ap_test.id,
                "slide_no": 1,
                "assist_pathologist_id": other_pathologist.id,
            },
        )
        assert resp.status_code == 200, resp.text

        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]
        assert mcase["assist_pathologist_id"] == other_pathologist.id

    def test_standalone_registration_accepts_explicit_assist_pathologist(
        self, db, pathologist_client, two_pathologists
    ):
        assist_pathologist, _ = two_pathologists
        patient = make_patient(db, name="Assist Pathologist Patient")
        ap_test = make_anatomical_pathology_test(
            db, category="Molecular", system_code=None, name="NRAS Mutation Analysis"
        )

        resp = pathologist_client.post(
            "/molecular-cases",
            json={
                "patient_id": patient.id,
                "ap_test_id": ap_test.id,
                "assist_pathologist_id": assist_pathologist.id,
            },
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["assist_pathologist_id"] == assist_pathologist.id

    def test_assist_pathologist_is_editable_on_a_parent_linked_case(
        self, db, pathologist_client, admin_user, two_pathologists
    ):
        _, new_assist_pathologist = two_pathologists
        case, _ = _order_molecular_test(db, pathologist_client, admin_user)
        mcase = pathologist_client.get("/molecular-cases", params={"parent_case_id": case.id}).json()[0]

        resp = pathologist_client.patch(
            f"/molecular-cases/{mcase['id']}",
            json={"assist_pathologist_id": new_assist_pathologist.id},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["assist_pathologist_id"] == new_assist_pathologist.id


class TestMolecularCaseClinicianFilter:
    def test_clinician_filter_matches_standalone_case_own_clinician_name(self, db, pathologist_client):
        patient = make_patient(db, name="Clinician Filter Patient")
        ap_test = make_anatomical_pathology_test(db, category="Molecular", system_code=None, name="BRCA1/2 Panel")

        created = pathologist_client.post(
            "/molecular-cases",
            json={"patient_id": patient.id, "ap_test_id": ap_test.id, "clinician_name": "Dr. Somchai Uniquename"},
        ).json()

        resp = pathologist_client.get("/molecular-cases", params={"clinician": "Somchai Uniquename"})
        assert resp.status_code == 200
        assert any(c["id"] == created["id"] for c in resp.json())

        resp_miss = pathologist_client.get("/molecular-cases", params={"clinician": "no-such-clinician-xyz"})
        assert all(c["id"] != created["id"] for c in resp_miss.json())

    def test_clinician_filter_matches_parent_linked_case_via_parent_clinician_name(
        self, db, pathologist_client, admin_user
    ):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.clinician_name = "Dr. Parent Uniquename"
        db.commit()
        block = make_block(db, specimen.id)
        ap_test = make_anatomical_pathology_test(db, category="Molecular", system_code=None, name="JAK2 Mutation")

        resp = pathologist_client.post(
            "/surgical-block-stains", json={"block_id": block.id, "test_id": ap_test.id, "slide_no": 1}
        )
        assert resp.status_code == 200, resp.text

        listed = pathologist_client.get("/molecular-cases", params={"clinician": "Parent Uniquename"})
        assert resp.status_code == 200
        assert any(c["parent_case_id"] == case.id for c in listed.json())


class TestMolecularCaseResultPdf:
    def test_result_pdf_renders_placeholder_before_finalize(self, db, pathologist_client, admin_user):
        import io as _io
        from pypdf import PdfReader

        patient = make_patient(db, name="Result Pdf Patient")
        ap_test = make_anatomical_pathology_test(db, category="Molecular", system_code=None, name="TP53 Sequencing")
        created = pathologist_client.post(
            "/molecular-cases", json={"patient_id": patient.id, "ap_test_id": ap_test.id}
        ).json()

        resp = pathologist_client.get(f"/molecular-cases/{created['id']}/result-pdf")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/pdf"
        assert resp.content.startswith(b"%PDF")

        reader = PdfReader(_io.BytesIO(resp.content))
        text = reader.pages[0].extract_text() or ""
        assert created["accession_no"] in text
        assert "No result recorded yet" in text

    def test_result_pdf_renders_result_text_and_reporter_after_finalize(
        self, db, pathologist_client, pathologist_user, admin_user
    ):
        import io as _io
        from pypdf import PdfReader

        reporter, _ = pathologist_user
        patient = make_patient(db, name="Finalized Result Patient")
        ap_test = make_anatomical_pathology_test(db, category="Molecular", system_code=None, name="KIT Mutation Analysis")
        created = pathologist_client.post(
            "/molecular-cases", json={"patient_id": patient.id, "ap_test_id": ap_test.id}
        ).json()

        finalize = pathologist_client.post(
            f"/molecular-cases/{created['id']}/finalize",
            json={"result_text": "<p>KIT exon 11 mutation detected — <strong>unique marker XYZ123</strong></p>"},
        )
        assert finalize.status_code == 200, finalize.text

        resp = pathologist_client.get(f"/molecular-cases/{created['id']}/result-pdf")
        assert resp.status_code == 200
        reader = PdfReader(_io.BytesIO(resp.content))
        text = reader.pages[0].extract_text() or ""
        assert created["accession_no"] in text
        # Rendered as real HTML (rich text from the same TipTap editor Surgical
        # uses) — tags themselves must not leak into the extracted text.
        assert "unique marker XYZ123" in text
        assert "<p>" not in text and "<strong>" not in text
        assert (reporter.full_name or reporter.username) in text

    def test_result_pdf_404s_for_nonexistent_case(self, pathologist_client):
        resp = pathologist_client.get("/molecular-cases/999999999/result-pdf")
        assert resp.status_code == 404


_PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def _outlab_case(db, pathologist_client, admin_user):
    case, _ = _order_molecular_test(db, pathologist_client, admin_user, is_external=True)
    return pathologist_client.get(
        "/molecular-cases", params={"parent_case_id": case.id}
    ).json()[0]


def _upload(client, case_id):
    return client.post(
        f"/molecular-cases/{case_id}/outlab-pdf",
        files={"file": ("result.pdf", _PDF, "application/pdf")},
    )


class TestMolecularOutlabPdfPermissions:
    """Putting the external lab's PDF on file is not the same act as signing the
    case out.

    Both used to sit behind CAN_WRITE_REPORT, so the desk that opens the
    envelope — register, grossing, cytotech, lab manager — was shown an upload
    button by MolecularCaseDetailPage and got a 403 from it every time. The
    upload gate is now its own thing; finalize is untouched.

    Note on the client fixtures: every role client wraps the same TestClient, so
    a second actor is played by logging in again on that one object rather than
    by asking for another fixture.
    """

    def test_a_role_that_cannot_finalize_may_still_attach_the_pdf(
        self, db, client, pathologist_client, admin_user
    ):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        registrar, pwd = _make_user(
            db, f"reg_{uuid.uuid4().hex[:12]}", "RegPass1!", ["register"]
        )
        _login(client, registrar.username, pwd)

        r = _upload(client, mcase["id"])
        assert r.status_code == 200, r.text
        assert r.json()["outlab_pdf_path"]

    def test_but_that_role_still_cannot_finalize(
        self, db, client, pathologist_client, admin_user
    ):
        """The whole point of splitting the gate — attaching must not become a
        back door to signing out."""
        mcase = _outlab_case(db, pathologist_client, admin_user)
        registrar, pwd = _make_user(
            db, f"reg_{uuid.uuid4().hex[:12]}", "RegPass1!", ["register"]
        )
        _login(client, registrar.username, pwd)
        assert _upload(client, mcase["id"]).status_code == 200

        r = client.post(f"/molecular-cases/{mcase['id']}/finalize", json={})
        assert r.status_code == 403

    def test_the_referring_side_may_not_attach_anything(
        self, db, client, pathologist_client, admin_user
    ):
        """"clinician" and "hospital" are accounts for whoever sent the case in.
        They can read a result; altering what the case holds is not theirs."""
        mcase = _outlab_case(db, pathologist_client, admin_user)
        clinician, pwd = _make_user(
            db, f"clin_{uuid.uuid4().hex[:12]}", "ClinPass1!", ["clinician"]
        )
        _login(client, clinician.username, pwd)

        assert _upload(client, mcase["id"]).status_code == 403

    def test_a_signed_out_case_is_not_overwritten_by_the_desk(
        self, db, client, pathologist_client, admin_user
    ):
        """save_outlab_pdf removes the old file from disk before writing the new
        one, so this would destroy the signed-out result with nothing to
        recover from."""
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert _upload(pathologist_client, mcase["id"]).status_code == 200
        assert (
            pathologist_client.post(
                f"/molecular-cases/{mcase['id']}/finalize", json={}
            ).status_code
            == 200
        )

        registrar, pwd = _make_user(
            db, f"reg_{uuid.uuid4().hex[:12]}", "RegPass1!", ["register"]
        )
        _login(client, registrar.username, pwd)

        r = _upload(client, mcase["id"])
        assert r.status_code == 403
        assert "already been signed out" in r.json()["detail"]
        assert client.delete(f"/molecular-cases/{mcase['id']}/outlab-pdf").status_code == 403

    def test_a_pathologist_may_still_replace_it_after_sign_out(
        self, db, pathologist_client, admin_user
    ):
        """A corrected report from the external lab still has to have somewhere
        to go — and the person who signed the case out can answer for it."""
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert _upload(pathologist_client, mcase["id"]).status_code == 200
        assert (
            pathologist_client.post(
                f"/molecular-cases/{mcase['id']}/finalize", json={}
            ).status_code
            == 200
        )

        assert _upload(pathologist_client, mcase["id"]).status_code == 200


class TestMolecularCaseCount:
    """The dashboard's Molecular tiles read this instead of listing cases.

    Counts are asserted as deltas, never absolutes: conftest commits to a real
    Postgres and rows from earlier tests in the same run are still there, so a
    hardcoded total would pass alone and fail in a full suite.
    """

    def _count(self, client, **params):
        resp = client.get("/molecular-cases/count", params=params)
        assert resp.status_code == 200, resp.text
        return resp.json()["count"]

    def _make_pending(self, db, client, *, is_external=False):
        patient = make_patient(db, name=f"Count Patient {uuid.uuid4().hex[:8]}")
        ap_test = make_anatomical_pathology_test(
            db, category="Molecular", system_code=None,
            name=f"Count Assay {uuid.uuid4().hex[:8]}",
        )
        ap_test.is_external = is_external
        db.commit()
        resp = client.post(
            "/molecular-cases",
            json={"patient_id": patient.id, "ap_test_id": ap_test.id},
        )
        assert resp.status_code == 201, resp.text
        return resp.json()

    def test_route_is_not_captured_as_a_case_id(self, pathologist_client):
        # /count must stay declared above /{case_id}; the other order makes
        # this 422 on int parsing instead of returning a count.
        resp = pathologist_client.get("/molecular-cases/count")
        assert resp.status_code == 200, resp.text
        assert isinstance(resp.json()["count"], int)

    def test_pending_count_rises_with_each_new_case(self, db, pathologist_client):
        before = self._count(pathologist_client, status="pending")
        self._make_pending(db, pathologist_client)
        self._make_pending(db, pathologist_client)
        assert self._count(pathologist_client, status="pending") == before + 2

    def test_is_outlab_filter_separates_the_two_tiles(self, db, pathologist_client):
        before_in = self._count(pathologist_client, status="pending", is_outlab=False)
        before_out = self._count(pathologist_client, status="pending", is_outlab=True)

        self._make_pending(db, pathologist_client, is_external=False)
        self._make_pending(db, pathologist_client, is_external=True)
        self._make_pending(db, pathologist_client, is_external=True)

        assert self._count(pathologist_client, status="pending", is_outlab=False) == before_in + 1
        assert self._count(pathologist_client, status="pending", is_outlab=True) == before_out + 2

    def test_cancelled_cases_drop_out_of_the_count(self, db, pathologist_client):
        case = self._make_pending(db, pathologist_client)
        before = self._count(pathologist_client, status="pending")

        resp = pathologist_client.post(
            f"/molecular-cases/{case['id']}/cancel",
            json={"cancel_reason": "specimen insufficient"},
        )
        assert resp.status_code == 200, resp.text
        assert self._count(pathologist_client, status="pending") == before - 1

    def test_reported_cases_leave_the_pending_count(self, db, pathologist_client):
        case = self._make_pending(db, pathologist_client)
        before = self._count(pathologist_client, status="pending")

        resp = pathologist_client.post(
            f"/molecular-cases/{case['id']}/finalize",
            json={"result_text": "<p>No mutation detected.</p>"},
        )
        assert resp.status_code == 200, resp.text
        assert self._count(pathologist_client, status="pending") == before - 1


class TestMolecularResultReleaseGate:
    """A Molecular result is released to the referring side only once a
    pathologist has signed the case out.

    Molecular keeps its result on the case row — there is no published-report
    snapshot to gate on the way Surgical/Gyne/Non-Gyne do — so both PDF
    endpoints sat behind CAN_READ_REPORT alone, which says who may read a
    finished report but nothing about when. A clinician could pull the
    external lab's PDF the moment the desk attached it, and /result-pdf
    rendered whatever draft sat in result_text. Same rule, and the same
    exemption for lab staff, as gyne_cyto_case.get_outlab_test_result."""

    def _clinician(self, db, client, mcase=None):
        """A referring account, assigned to the case's own hospital.

        The assignment matters: hospital scoping is a separate, earlier gate
        (see test_hospital_scoping_router.py), so an account with no hospitals
        is turned away before the release rule under test is ever reached —
        the test would then pass on the wrong 403. Left unassigned only where
        the case is irrelevant, as in the missing-case 404.
        """
        from app.crud.molecular_case import _effective_hospital_id
        from app.models.molecular_case import MolecularCase
        from app.models.organization import Hospital

        clinician, pwd = _make_user(
            db, f"clin_{uuid.uuid4().hex[:12]}", "ClinPass1!", ["clinician"]
        )
        if mcase is not None:
            case = db.query(MolecularCase).filter(MolecularCase.id == mcase["id"]).first()
            hospital_id = _effective_hospital_id(case)
            assert hospital_id is not None, "case needs a hospital to scope the clinician to"
            clinician.hospitals = (
                db.query(Hospital).filter(Hospital.id == hospital_id).all()
            )
            db.commit()
        _login(client, clinician.username, pwd)

    def test_referring_side_cannot_read_an_outlab_pdf_before_sign_out(
        self, db, client, pathologist_client, admin_user
    ):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert _upload(pathologist_client, mcase["id"]).status_code == 200
        self._clinician(db, client, mcase)

        r = client.get(f"/molecular-cases/{mcase['id']}/outlab-pdf")

        assert r.status_code == 403
        assert "awaiting pathologist sign-off" in r.json()["detail"]

    def test_referring_side_reads_it_once_the_case_is_reported(
        self, db, client, pathologist_client, admin_user
    ):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert _upload(pathologist_client, mcase["id"]).status_code == 200
        assert (
            pathologist_client.post(
                f"/molecular-cases/{mcase['id']}/finalize", json={}
            ).status_code
            == 200
        )
        self._clinician(db, client, mcase)

        r = client.get(f"/molecular-cases/{mcase['id']}/outlab-pdf")

        assert r.status_code == 200
        assert r.content.startswith(b"%PDF")

    def test_lab_staff_still_preview_the_pdf_before_sign_out(
        self, db, pathologist_client, admin_user
    ):
        """Reviewing the file is what sign-out is based on — gating the lab
        out of it would make the case unsignable."""
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert _upload(pathologist_client, mcase["id"]).status_code == 200

        r = pathologist_client.get(f"/molecular-cases/{mcase['id']}/outlab-pdf")

        assert r.status_code == 200

    def test_referring_side_cannot_read_an_unsigned_result_pdf(
        self, db, client, pathologist_client
    ):
        patient = make_patient(db, name="Unreleased Result Patient")
        ap_test = make_anatomical_pathology_test(
            db, category="Molecular", system_code=None, name="BRAF Sequencing"
        )
        created = pathologist_client.post(
            "/molecular-cases",
            json={
                "patient_id": patient.id,
                "ap_test_id": ap_test.id,
                "hospital_id": make_hospital(db).id,
            },
        ).json()
        self._clinician(db, client, created)

        r = client.get(f"/molecular-cases/{created['id']}/result-pdf")

        assert r.status_code == 403

    def test_a_missing_case_still_404s_for_the_referring_side(self, db, client):
        self._clinician(db, client)

        assert client.get("/molecular-cases/999999999/result-pdf").status_code == 404

    # The list is what the results portal calls. It carried the draft
    # result_text and the out-lab PDF's stored path (which /storage served),
    # so the gate on the two PDF endpoints could be walked around.

    def _draft_outlab_case(self, db, pathologist_client, admin_user):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert _upload(pathologist_client, mcase["id"]).status_code == 200
        assert pathologist_client.patch(
            f"/molecular-cases/{mcase['id']}", json={"result_text": "<p>Draft: KRAS G12D</p>"}
        ).status_code == 200
        return mcase

    @staticmethod
    def _listed(client, mcase):
        rows = client.get(
            "/molecular-cases", params={"parent_case_id": mcase["parent_case_id"]}
        ).json()
        [row] = [r for r in rows if r["id"] == mcase["id"]]
        return row

    def test_the_list_hides_an_unsigned_result_from_the_referring_side(
        self, db, client, pathologist_client, admin_user
    ):
        mcase = self._draft_outlab_case(db, pathologist_client, admin_user)
        self._clinician(db, client, mcase)

        row = self._listed(client, mcase)

        assert row["result_text"] is None
        assert row["outlab_pdf_path"] is None
        assert row["display_status"] == "pdf_received"  # the case itself still shows

    def test_the_list_shows_the_result_once_the_case_is_reported(
        self, db, client, pathologist_client, admin_user
    ):
        mcase = self._draft_outlab_case(db, pathologist_client, admin_user)
        assert pathologist_client.post(
            f"/molecular-cases/{mcase['id']}/finalize", json={}
        ).status_code == 200
        self._clinician(db, client, mcase)

        row = self._listed(client, mcase)

        assert "KRAS G12D" in row["result_text"]
        assert row["outlab_pdf_path"]

    def test_lab_staff_still_see_the_draft_in_the_list(
        self, db, pathologist_client, admin_user
    ):
        mcase = self._draft_outlab_case(db, pathologist_client, admin_user)

        row = self._listed(pathologist_client, mcase)

        assert "KRAS G12D" in row["result_text"]
        assert row["outlab_pdf_path"]

    def test_the_referring_side_cannot_fetch_the_pdf_through_storage(
        self, db, client, pathologist_client, admin_user
    ):
        mcase = self._draft_outlab_case(db, pathologist_client, admin_user)
        path = self._listed(pathologist_client, mcase)["outlab_pdf_path"]
        key = f"molecular/{Path(path).name}"
        assert pathologist_client.get(f"/storage/{key}").status_code == 200
        self._clinician(db, client, mcase)  # same TestClient: from here on, the clinician

        # By the absolute path the list used to hand out, and by its key.
        assert client.get(f"/storage/{path}").status_code == 403
        assert client.get(f"/storage/{key}").status_code == 403



class TestMolecularPdfReceivedStatus:
    """An out-lab case whose PDF is on file but that no pathologist has
    finalized yet reads "pdf_received" in display_status and in the status
    filter. Derived, never stored — `status` itself stays "pending", so the
    edit/cancel/release gates that key on it are untouched."""

    def _ids(self, client, parent_case_id, **params):
        resp = client.get(
            "/molecular-cases", params={"parent_case_id": parent_case_id, **params}
        )
        assert resp.status_code == 200, resp.text
        return [c["id"] for c in resp.json()]

    def _count(self, client, **params):
        resp = client.get("/molecular-cases/count", params=params)
        assert resp.status_code == 200, resp.text
        return resp.json()["count"]

    def test_an_outlab_case_still_waiting_on_the_lab_is_plain_pending(
        self, db, pathologist_client, admin_user
    ):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert mcase["display_status"] == "pending"

    def test_uploading_the_pdf_moves_it_to_pdf_received(
        self, db, pathologist_client, admin_user
    ):
        mcase = _outlab_case(db, pathologist_client, admin_user)

        resp = _upload(pathologist_client, mcase["id"])
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "pending"
        assert resp.json()["display_status"] == "pdf_received"

    def test_the_status_filter_puts_it_in_exactly_one_bucket(
        self, db, pathologist_client, admin_user
    ):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        parent_id = mcase["parent_case_id"]
        assert _upload(pathologist_client, mcase["id"]).status_code == 200

        assert self._ids(pathologist_client, parent_id, status="pdf_received") == [mcase["id"]]
        assert self._ids(pathologist_client, parent_id, status="pending") == []

    def test_the_count_moves_it_off_the_external_lab_tile(
        self, db, pathologist_client, admin_user
    ):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        before_external = self._count(pathologist_client, status="pending", is_outlab=True)
        before_received = self._count(pathologist_client, status="pdf_received")

        assert _upload(pathologist_client, mcase["id"]).status_code == 200

        assert self._count(pathologist_client, status="pending", is_outlab=True) == before_external - 1
        assert self._count(pathologist_client, status="pdf_received") == before_received + 1

    def test_finalizing_takes_it_to_reported(self, db, pathologist_client, admin_user):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert _upload(pathologist_client, mcase["id"]).status_code == 200
        before_received = self._count(pathologist_client, status="pdf_received")

        resp = pathologist_client.post(f"/molecular-cases/{mcase['id']}/finalize", json={})
        assert resp.status_code == 200, resp.text
        assert resp.json()["display_status"] == "reported"
        assert self._count(pathologist_client, status="pdf_received") == before_received - 1

    def test_removing_the_pdf_puts_it_back_to_pending(
        self, db, pathologist_client, admin_user
    ):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert _upload(pathologist_client, mcase["id"]).status_code == 200

        resp = pathologist_client.delete(f"/molecular-cases/{mcase['id']}/outlab-pdf")
        assert resp.status_code == 200, resp.text
        assert resp.json()["display_status"] == "pending"

    def test_a_pdf_left_on_an_in_house_case_does_not_count(
        self, db, pathologist_client, admin_user
    ):
        # The PDF panel is only shown for out-lab cases, so the status must not
        # point at a PDF the page does not display.
        case, _ = _order_molecular_test(db, pathologist_client, admin_user, is_external=False)
        mcase = pathologist_client.get(
            "/molecular-cases", params={"parent_case_id": case.id}
        ).json()[0]
        assert _upload(pathologist_client, mcase["id"]).status_code == 200

        fresh = pathologist_client.get(f"/molecular-cases/{mcase['id']}").json()
        assert fresh["display_status"] == "pending"
        assert self._ids(pathologist_client, case.id, status="pending") == [mcase["id"]]

    def test_cancellation_wins_over_a_received_pdf(
        self, db, pathologist_client, admin_user
    ):
        mcase = _outlab_case(db, pathologist_client, admin_user)
        assert _upload(pathologist_client, mcase["id"]).status_code == 200

        resp = pathologist_client.post(
            f"/molecular-cases/{mcase['id']}/cancel", json={"cancel_reason": "duplicate"}
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["display_status"] == "cancelled"


class TestMolecularAssistPathologistFilter:
    """The pathologist's My Worklist lists their own Molecular cases plus the
    ones nobody has been named on, so an unassigned case still reaches some
    pathologist rather than none."""

    def _setup(self, db, client):
        me, _ = _make_user(db, f"mol_me_{uuid.uuid4().hex[:10]}", "PathPass1!", ["pathologist"])
        other, _ = _make_user(db, f"mol_other_{uuid.uuid4().hex[:10]}", "PathPass1!", ["pathologist"])
        marker = uuid.uuid4().hex[:10]
        patient = make_patient(db, name=f"AssistFilter{marker}")
        ap_test = make_anatomical_pathology_test(
            db, category="Molecular", system_code=None, name=f"Assist Assay {marker}"
        )
        ids = {}
        for key, assist_id in (("mine", me.id), ("other", other.id), ("unassigned", None)):
            resp = client.post(
                "/molecular-cases",
                json={"patient_id": patient.id, "ap_test_id": ap_test.id, "assist_pathologist_id": assist_id},
            )
            assert resp.status_code == 201, resp.text
            ids[key] = resp.json()["id"]
        return me, marker, ids

    def _ids(self, client, **params):
        resp = client.get("/molecular-cases", params=params)
        assert resp.status_code == 200, resp.text
        return {c["id"] for c in resp.json()}

    def test_only_mine_without_include_unassigned(self, db, pathologist_client):
        me, marker, ids = self._setup(db, pathologist_client)
        assert self._ids(pathologist_client, search=marker, assist_pathologist_id=me.id) == {ids["mine"]}

    def test_include_unassigned_adds_the_cases_nobody_owns(self, db, pathologist_client):
        me, marker, ids = self._setup(db, pathologist_client)
        found = self._ids(
            pathologist_client, search=marker, assist_pathologist_id=me.id, include_unassigned=True
        )
        assert found == {ids["mine"], ids["unassigned"]}

    def test_count_applies_the_same_scope(self, db, pathologist_client):
        def count(**params):
            resp = pathologist_client.get("/molecular-cases/count", params=params)
            assert resp.status_code == 200, resp.text
            return resp.json()["count"]

        me, _ = _make_user(db, f"mol_cnt_{uuid.uuid4().hex[:10]}", "PathPass1!", ["pathologist"])
        before_scoped = count(assist_pathologist_id=me.id, include_unassigned=True)
        assert count(assist_pathologist_id=me.id) == 0

        patient = make_patient(db, name=f"AssistCount{uuid.uuid4().hex[:8]}")
        ap_test = make_anatomical_pathology_test(
            db, category="Molecular", system_code=None, name=f"Count Assay {uuid.uuid4().hex[:8]}"
        )
        for assist_id in (me.id, None):
            resp = pathologist_client.post(
                "/molecular-cases",
                json={"patient_id": patient.id, "ap_test_id": ap_test.id, "assist_pathologist_id": assist_id},
            )
            assert resp.status_code == 201, resp.text

        assert count(assist_pathologist_id=me.id) == 1
        assert count(assist_pathologist_id=me.id, include_unassigned=True) == before_scoped + 2
