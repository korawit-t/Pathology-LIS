import os
import base64
import io
import logging
import re
from PIL import Image
from sqlalchemy.orm import Session
from datetime import date
from app.utils.time import local_now
from app.utils.storage_paths import find_for_report
from app.utils.submitted_sections import build_submitted_sections_text as _build_submitted_text
from app.utils.html_text import (
    clean_report_html,
    escape_text,
    html_or_plain_text_to_lines,
    is_blank_html,
    text_to_escaped_html_br,
)
from app.utils.surgical_labels import label_sort_key
from app.utils.report_round_heading import round_heading_html, round_label
from dateutil.relativedelta import relativedelta
from collections import defaultdict
from app.models.surgical_case import SurgicalCase
from app.models.surgical_block import SurgicalBlock
from app.models.surgical_diagnosis import SurgicalDiagnosis
from app.models.surgical_report import SurgicalReport, ReportStatus, ReportType, ReportSigner
from app.models.user import User
from app.crud.system_setting import get_master_settings
from app.models.tumor_registry import TumorRegistry
from app.crud.organization import resolve_lab_header

try:
    import fitz  # PyMuPDF
    FITZ_AVAILABLE = True
except ImportError:
    FITZ_AVAILABLE = False

logger = logging.getLogger(__name__)


def _darken_hex(hex_color: str, factor: float = 0.65) -> str:
    """Return a darkened version of a hex color (e.g. #0056b3 → #003a8c)."""
    hex_color = hex_color.lstrip("#")
    r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
    r, g, b = int(r * factor), int(g * factor), int(b * factor)
    return f"#{r:02x}{g:02x}{b:02x}"


def get_image_base64_from_path(file_path: str, max_width: int = 1024):
    """
    แปลงไฟล์ภาพเป็น Base64 พร้อมย่อขนาดอัตโนมัติ
    เพื่อป้องกันปัญหา PDF Generator ค้างจากข้อมูลที่หนักเกินไป
    """
    if not file_path or not os.path.exists(file_path):
        return None

    try:
        with Image.open(file_path) as img:
            # Flatten any transparency onto white before converting to JPEG.
            # Direct convert("RGB") fills transparent pixels with black — use
            # paste-with-mask instead so transparent areas become white (paper colour).
            if img.mode in ("RGBA", "LA"):
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.getchannel("A"))
                img = bg
            elif img.mode == "P":
                img = img.convert("RGBA")
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.getchannel("A"))
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")

            if img.width > max_width:
                ratio = max_width / float(img.width)
                new_height = int(float(img.height) * ratio)
                img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=75, optimize=True)

            encoded_string = base64.b64encode(buffer.getvalue()).decode("utf-8")
            return f"data:image/jpeg;base64,{encoded_string}"

    except Exception as e:
        logger.error("Error encoding image: %s", e)
        return None


def get_consult_pdf_thumbnails_base64(pdf_path: str, max_width: int = 1000, dpi: int = 150) -> list:
    """
    Rasterize every page of an external consult PDF into base64 JPEG data
    URIs, for embedding on the generated consult cover sheet (one page's
    worth of image per PDF page — not a small thumbnail, sized generously
    so it stays sharp). Returns [] if the file is missing/unreadable.
    """
    if not FITZ_AVAILABLE or not pdf_path or not os.path.exists(pdf_path):
        return []

    doc = None
    try:
        doc = fitz.open(pdf_path)
        pages = []
        zoom = dpi / 72.0
        for page in doc:
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

            if img.width > max_width:
                ratio = max_width / float(img.width)
                new_height = int(float(img.height) * ratio)
                img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=75, optimize=True)

            encoded_string = base64.b64encode(buffer.getvalue()).decode("utf-8")
            pages.append(f"data:image/jpeg;base64,{encoded_string}")

        return pages

    except Exception as e:
        logger.error("Error rasterizing consult PDF pages: %s", e)
        return []
    finally:
        if doc is not None:
            doc.close()


def _calculate_patient_age(birth_date: date, ref_date: date = None) -> dict:
    if not birth_date:
        return {"years": None, "display": "-"}

    if not ref_date:
        ref_date = date.today()

    diff = relativedelta(ref_date, birth_date)
    years_only = diff.years

    if diff.years >= 2:
        display = f"{diff.years} Y"
    elif diff.years >= 1:
        display = f"{diff.years} Y {diff.months} M"
    elif diff.months >= 1:
        display = f"{diff.months} M {diff.days} D"
    else:
        display = f"{diff.days} D"

    return {"years": years_only, "display": display}


GROSS_IMAGE_WIDTH = 600
MICRO_IMAGE_WIDTH = 800


def _report_image_base64(image_url: str, max_width: int, what: str):
    """Gross URLs carry a "/storage/" prefix and microscopic ones don't (see
    save_microscopic_image_local); storage_paths resolves both under the
    upload root, and logs the key when the file is missing."""
    path = find_for_report(image_url, what)
    return get_image_base64_from_path(str(path), max_width=max_width) if path else None


def render_snapshot_images(images_snapshot: dict) -> dict:
    """Rebuild the gross_images / micro_images template payloads of one
    report version from its images_snapshot (see app/crud/report_images.py)."""
    payload = {"gross_images": [], "micro_images": []}
    for key, kind, width, what in (
        ("gross_images", "gross", GROSS_IMAGE_WIDTH, "gross image"),
        ("micro_images", "micro", MICRO_IMAGE_WIDTH, "microscopic image"),
    ):
        for entry in images_snapshot.get(kind) or []:
            b64 = _report_image_base64(entry["image_url"], width, what)
            if b64:
                payload[key].append({**entry, "base64": b64})
    return payload


def _specimen_heading(label: str | None, name: str | None) -> str:
    """"A: Margin <superior>, breast" as HTML — both are plain text."""
    return f"<b>{escape_text(label)}: {escape_text(name)}</b>"


def _prepare_specimen_and_images(db: Session, db_case, active_specimen_ids):
    spec_texts = []
    gross_images_payload = []
    micro_images_payload = []

    sorted_specimens = sorted(db_case.specimens, key=lambda x: label_sort_key(x.specimen_label))
    active_specimens = [
        s for s in sorted_specimens
        if active_specimen_ids is None or s.id in active_specimen_ids
    ]

    for s in active_specimens:
        label = s.specimen_label or ""
        name = s.specimen_name or ""
        spec_texts.append(f"{label}: {name}")

        if hasattr(s, "gross_images") and s.gross_images:
            for g_img in s.gross_images:
                if getattr(g_img, "show_in_report", True) is False:
                    continue
                g_b64 = _report_image_base64(g_img.image_url, GROSS_IMAGE_WIDTH, "gross image")
                if g_b64:
                    gross_images_payload.append(
                        {
                            "base64": g_b64,
                            "image_url": g_img.image_url,
                            "label": s.specimen_label,
                        }
                    )

        if hasattr(s, "microscopic_images") and s.microscopic_images:
            for m_img in s.microscopic_images:
                if getattr(m_img, "show_in_report", True) is False:
                    continue
                m_b64 = _report_image_base64(m_img.image_url, MICRO_IMAGE_WIDTH, "microscopic image")
                if m_b64:
                    micro_images_payload.append(
                        {
                            "base64": m_b64,
                            "image_url": m_img.image_url,
                            "label": s.specimen_label,
                            "desc": getattr(m_img, "description", "-"),
                            "mag": getattr(m_img, "magnification", "-"),
                            "stain": getattr(m_img, "stain", "-"),
                        }
                    )

    gross_footer_parts = []
    if db_case.gross_examiner_id:
        ex = db.query(User).filter(User.id == db_case.gross_examiner_id).first()
        if ex:
            gross_footer_parts.append(f"Examiner: {ex.report_name or ex.name}")
    if db_case.gross_assistant_id:
        asst = db.query(User).filter(User.id == db_case.gross_assistant_id).first()
        if asst:
            gross_footer_parts.append(f"Assistant: {asst.report_name or asst.name}")
    if db_case.gross_at:
        gross_footer_parts.append(
            f"Date of Examination: {db_case.gross_at.strftime('%d/%m/%Y')}"
        )
    gross_footer_text = (
        f"<br/><i>({escape_text(', '.join(gross_footer_parts))})</i>" if gross_footer_parts else ""
    )

    submitted_sections = []
    for s in active_specimens:
        blocks = (
            db.query(SurgicalBlock)
            .filter(SurgicalBlock.specimen_id == s.id)
            .order_by(SurgicalBlock.block_no.asc())
            .all()
        )
        submitted_sections.append({
            "specimen_label": s.specimen_label or "",
            "specimen_name": s.specimen_name or "",
            "is_entirely_submitted": bool(getattr(s, "is_entirely_submitted", False)),
            "blocks": [
                {
                    "block_no": b.block_no,
                    "block_code": b.block_code,
                    "tissue_count": b.tissue_count,
                    "tissue_description": b.tissue_description or "",
                    "is_tissue_uncountable": bool(b.is_tissue_uncountable),
                }
                for b in blocks
            ],
        })

    gross_combined = []
    for s, ss in zip(active_specimens, submitted_sections):
        label = ss["specimen_label"]
        gross_text = _specimen_heading(label, ss["specimen_name"])
        if s.gross_description:
            plain = html_or_plain_text_to_lines(s.gross_description)
            gross_text += f"<br/>{text_to_escaped_html_br(plain)}"

        submitted_line = _build_submitted_text(label, ss["is_entirely_submitted"], ss["blocks"])
        if submitted_line:
            gross_text += f"<br/>{escape_text(submitted_line)}"

        gross_combined.append(gross_text)

    gross_summary = "<br/>".join(gross_combined)
    if gross_footer_text:
        gross_summary += gross_footer_text

    return {
        "spec_summary": "\n".join(spec_texts),
        "gross_summary": gross_summary,
        "gross_images": gross_images_payload,
        "micro_images": micro_images_payload,
        "sorted_specimens": sorted_specimens,
        "submitted_sections": submitted_sections,
    }


def _get_grouped_diagnoses(db: Session, case_id: int):
    all_raw_diags = (
        db.query(SurgicalDiagnosis).filter(SurgicalDiagnosis.case_id == case_id).all()
    )

    final_list = [d for d in all_raw_diags if d.status == "signed"]

    draft_map = {}
    for d in all_raw_diags:
        if d.status == "draft":
            key = d.surgical_specimen_id if d.surgical_specimen_id else "integrated"
            if key not in draft_map or d.id > draft_map[key].id:
                draft_map[key] = d

    final_list.extend(draft_map.values())

    order_groups = defaultdict(list)
    for d in final_list:
        order_groups[d.diagnosis_order].append(d)

    return order_groups


def _without_trailing_breaks(text: str) -> str:
    """Not rstrip("<br/>"), which takes off letters: "pT4b" came out as "pT4"."""
    return re.sub(r"(?:\s|<br\s*/?>)+$", "", text)


def _get_microscopic_summary(order_groups):
    latest_micro = {}

    for order in sorted(order_groups.keys()):
        for d in order_groups[order]:
            if not is_blank_html(d.microscopic_description) and d.specimen:
                clean = clean_report_html(d.microscopic_description.strip())
                clean = re.sub(r"<p>(.*?)</p>", lambda m: m.group(1) + "<br/>", clean, flags=re.DOTALL)
                clean = re.sub(r"(<br\s*/?>){2,}", "<br/>", clean)
                clean = _without_trailing_breaks(clean)
                latest_micro[d.surgical_specimen_id] = {
                    "label": d.specimen.specimen_label or "",
                    "name": d.specimen.specimen_name or "",
                    "text": clean,
                }

    if not latest_micro:
        return None

    sorted_ids = sorted(latest_micro.keys(), key=lambda x: latest_micro[x]["label"])

    micro_texts = [
        f"{_specimen_heading(latest_micro[sid]['label'], latest_micro[sid]['name'])}<br/>{latest_micro[sid]['text']}"
        for sid in sorted_ids
    ]

    return "<br/>".join(micro_texts)


def _unchanged_specimen_diags(order_groups: dict, order: int, round_diags: list) -> list:
    """A report after a signed one holds only the specimens ticked "Update
    Diagnosis"; the others keep their earlier diagnosis. A report that shows the
    latest round alone still has to list them, so take each one from the newest
    earlier round that reported it. An integrated round reported every specimen
    in one case-level text, which can't be split back out, so the search stops
    there rather than reach past it to a diagnosis it replaced."""
    present = {d.surgical_specimen_id for d in round_diags}
    carried: dict = {}
    for earlier in sorted((o for o in order_groups if o < order), reverse=True):
        rows = order_groups[earlier]
        if any(str(d.diagnosis_level).endswith("CASE") for d in rows):
            break
        for d in rows:
            sid = d.surgical_specimen_id
            if sid is None or sid in present or sid in carried:
                continue
            if (d.diagnosis or "").strip():
                carried[sid] = d
    return list(carried.values())


def _get_diagnosis_html_summary(
    db: Session,
    db_case,
    order_groups: dict,
    current_mode: str,
    spec_data: dict,
    show_specimen_name: bool,
    cumulative_sort_direction: str = "desc",
    is_cumulative: bool = True,
):
    diag_texts = []
    comment_texts = []
    all_micro_images = []
    ROLE_PRIORITY = {"primary": 1, "consultant": 2, "co-signer": 3, "resident": 4}

    all_sorted_orders = sorted(
        order_groups.keys(), reverse=(cumulative_sort_direction == "desc")
    )
    # Whichever way the rounds are listed. Going by the first of the list made
    # an addendum print the report it replaced.
    latest_order = max(order_groups, default=None)

    display_orders = [o for o in all_sorted_orders if is_cumulative or o == latest_order]

    for order in display_orders:
        raw_items = order_groups[order]

        is_integrated_round = any(
            str(d.diagnosis_level).endswith("CASE") for d in raw_items
        )
        round_mode = "integrated" if is_integrated_round else "individual"
        if current_mode == "clean" and is_integrated_round:
            round_mode = "clean"

        if round_mode in ["clean", "integrated"]:
            case_items = [d for d in raw_items if d.surgical_specimen_id is None]
            diags_in_order = (
                [sorted(case_items, key=lambda x: x.id, reverse=True)[0]]
                if case_items
                else raw_items
            )
        else:
            diags_in_order = sorted(
                [d for d in raw_items if d.surgical_specimen_id is not None],
                key=lambda x: label_sort_key(x.specimen.specimen_label if x.specimen else ""),
            )

        if not diags_in_order:
            continue

        # The round's own rows set its heading; rows carried in from earlier
        # rounds are only listed under it.
        round_diags = diags_in_order
        if round_mode == "individual" and not is_cumulative:
            diags_in_order = sorted(
                round_diags + _unchanged_specimen_diags(order_groups, order, round_diags),
                key=lambda x: label_sort_key(x.specimen.specimen_label if x.specimen else ""),
            )

        first_diag = round_diags[0]
        all_types = [d.entry_type for d in round_diags if d.entry_type]
        entry_label = round_label(all_types)

        diag_texts.append(
            round_heading_html(
                all_types,
                first_diag.diagnosis_at or local_now(),
                first_diag.entry_type,
                first_diag.revision_reason,
            )
        )

        all_available_labels = sorted(
            [
                s.specimen_label
                for s in spec_data.get("sorted_specimens", [])
                if s.specimen_label
            ]
        )
        if all_available_labels:
            label_range = (
                f"{all_available_labels[0]}-{all_available_labels[-1]}"
                if len(all_available_labels) > 1
                else all_available_labels[0]
            )
        else:
            label_range = "Unknown"

        for d in diags_in_order:
            spec = d.specimen
            spec_display = ""

            if round_mode == "clean":
                spec_display = ""
            elif round_mode == "integrated":
                spec_display = f"<b>{escape_text(label_range)}:</b>"
            else:
                if spec:
                    spec_display = (
                        _specimen_heading(spec.specimen_label, spec.specimen_name)
                        if show_specimen_name
                        else f"<b>{escape_text(spec.specimen_label)}:</b>"
                    )
                else:
                    spec_display = f"<b>{escape_text(label_range)}:</b>"

            clean_diag = clean_report_html(d.diagnosis or "").replace("</p>", "<br/>").replace("<p>", "")
            # A leading/trailing empty <p></p> in the stored HTML (e.g. from an old
            # record saved before paste sanitization existed, or a template-apply
            # that never triggered the editor's own onBlur edge-trim) becomes a
            # leading/trailing <br/> here. It's invisible in the compact editor but
            # renders as a real blank line in the PDF's more generously spaced
            # diagnosis box, so strip *every* leading/trailing <br/> — not just one.
            clean_diag = re.sub(r"^(?:\s|<br\s*/?>)+", "", clean_diag)
            clean_diag = _without_trailing_breaks(clean_diag)

            sep = " " if round_mode == "clean" or not show_specimen_name else "<br/>"
            diag_texts.append(
                f"<div style='margin-bottom: 8px; line-height: 1.4;'><b style='display: inline;'>{spec_display}</b><span>{sep}{clean_diag}</span></div>"
            )

            if d.comment and d.diagnosis_order == order:
                comment_label = (
                    "Integrated"
                    if round_mode == "integrated"
                    else (spec.specimen_label if spec else "Unknown")
                )
                comment_texts.append(
                    f"<b>{escape_text(comment_label)} ({entry_label}):</b> {clean_report_html(d.comment)}"
                )

            if (
                order == latest_order
                and spec
                and hasattr(spec, "microscopic_images")
            ):
                for img in spec.microscopic_images:
                    if not any(
                        x["image_url"] == img.image_url for x in all_micro_images
                    ):
                        all_micro_images.append(
                            {
                                "image_url": img.image_url,
                                "magnification": img.magnification,
                                "stain": img.stain,
                            }
                        )

        signers = (
            db.query(ReportSigner)
            .join(SurgicalReport)
            .filter(
                SurgicalReport.case_id == db_case.id,
                SurgicalReport.status != "cancelled",
                ReportSigner.diagnosis_order == order,
                # An unsigned row is an assignment, not a signature — the line
                # below literally reads "Digitally Signed by", so listing a
                # co-signer who hasn't signed yet puts a claim on the released
                # report that nobody made.
                ReportSigner.signed_at.isnot(None),
            )
            .all()
        )

        if signers:
            signers.sort(key=lambda x: ROLE_PRIORITY.get(x.role, 99))
            names_str = ", ".join(
                [
                    f"{s.user.report_name or s.user.full_name} ({s.role.capitalize()})"
                    for s in signers
                ]
            )
            diag_texts.append(
                f"<div style='font-size: 11px; color: #475569;'><i>Digitally Signed by: {escape_text(names_str)}</i></div>"
            )
            diag_texts.append(
                "<hr style='border: 0; border-top: 1px dashed #cbd5e1; margin: 8px 0;' />"
            )

    return {
        "diagnosis_html": "".join(diag_texts),
        "comment_summary": "<br/>".join(comment_texts),
        "micro_images": all_micro_images,
        "latest_order": latest_order,
    }


def _get_icd_o_for_report(db: Session, case_id: int) -> dict | None:
    tr = db.query(TumorRegistry).filter(TumorRegistry.surgical_case_id == case_id).first()
    if not tr:
        return None
    if not tr.topography_code and not tr.morphology_code:
        return None
    return {
        "topography_code": tr.topography_code,
        "topography_desc": tr.topography_desc,
        "morphology_code": tr.morphology_code,
        "morphology_desc": tr.morphology_desc,
        "grade": tr.grade,
        "pt": tr.pt,
        "pn": tr.pn,
        "pm": tr.pm,
    }


def prepare_report_data(
    db: Session, case_id: int, active_specimen_ids: list[int] = None, preview_overrides: dict = None,
    target_report_id: int = None,
):
    ROLE_PRIORITY = {"primary": 1, "consultant": 2, "co-signer": 3, "resident": 4}

    settings = get_master_settings(db)

    is_approve_enabled = settings.enable_approve_system if settings else False

    lab_name_th = settings.lab_name_th if settings else "ชื่อห้องปฏิบัติการ"
    footer_text = (settings.surgical_report_footer or settings.report_footer_text or "") if settings else ""
    primary_color = settings.report_primary_color if settings else None
    primary_color_dark = _darken_hex(primary_color) if primary_color else None

    db_case = db.query(SurgicalCase).filter(SurgicalCase.id == case_id).first()
    if not db_case:
        return None

    lab_name_en, lab_address, logo_relative_path = resolve_lab_header(db_case.hospital, settings)
    if db_case.hospital and db_case.hospital.use_custom_report_header:
        lab_name_th = db_case.hospital.name

    spec_data = _prepare_specimen_and_images(db, db_case, active_specimen_ids)
    order_groups = _get_grouped_diagnoses(db, case_id)

    diag_summary = _get_diagnosis_html_summary(
        db,
        db_case,
        order_groups,
        db_case.diagnosis_mode or "individual",
        spec_data,
        settings.show_specimen_name if settings else True,
        cumulative_sort_direction="desc" if (settings.cumulative_report_newest_first if settings else True) else "asc",
        is_cumulative=settings.is_cumulative_report if settings else True,
    )

    final_pathologist_name = "Not Specified"

    actual_latest_order = max(order_groups.keys()) if order_groups else None

    if actual_latest_order is not None:
        signers_query = (
            db.query(ReportSigner)
            .join(SurgicalReport, ReportSigner.report_id == SurgicalReport.id)
            .filter(
                SurgicalReport.case_id == db_case.id,
                SurgicalReport.status != "cancelled",
                ReportSigner.diagnosis_order == actual_latest_order,
                # Same rule as the per-order block above: pathologist_name is
                # who reported the case, so it can only name people who signed.
                # Falls through to the case's assigned pathologist below while
                # nobody has signed yet (draft snapshots).
                ReportSigner.signed_at.isnot(None),
            )
        )
        if target_report_id is not None:
            # Scope to the specific report being resolved — a reused diagnosis_order
            # (e.g. a second out-lab-consult round reusing the prior round's order)
            # would otherwise pull in signers from an unrelated report at that order.
            signers_query = signers_query.filter(ReportSigner.report_id == target_report_id)
        latest_signers = signers_query.all()

        if latest_signers:
            latest_signers.sort(key=lambda x: ROLE_PRIORITY.get(x.role, 99))

            unique_names = []
            for s in latest_signers:
                name = s.user.report_name or s.user.full_name
                if name not in unique_names:
                    unique_names.append(name)

            final_pathologist_name = ", ".join(unique_names)

        elif db_case.pathologist:
            final_pathologist_name = (
                db_case.pathologist.report_name or db_case.pathologist.full_name
            )

    elif db_case.pathologist:
        final_pathologist_name = (
            db_case.pathologist.report_name or db_case.pathologist.full_name
        )

    current_version_count = (
        db.query(SurgicalReport)
        .filter(
            SurgicalReport.case_id == case_id,
            SurgicalReport.status.in_([ReportStatus.PUBLISHED, ReportStatus.PENDING_APPROVAL]),
        )
        .count()
    )
    next_version = current_version_count + 1

    ref_date = db_case.created_at.date() if db_case.created_at else date.today()
    age_info = _calculate_patient_age(db_case.patient.birth_date, ref_date)

    now = local_now()
    if is_approve_enabled:
        target_status = ReportStatus.PENDING_APPROVAL
        published_at_value = None
    else:
        target_status = ReportStatus.PUBLISHED
        published_at_value = now

    overrides = preview_overrides or {}
    is_pending_val = overrides.get("is_pending", db_case.is_pending)
    pending_reason_val = overrides.get("pending_reason", db_case.pending_reason if db_case.is_pending else None)

    from app.crud.outlab_consult_request import printable_consult_ids

    return {
        "case_id": db_case.id,
        "accession_no": db_case.accession_no,
        "patient_title": (
            db_case.patient.title.title
            if (db_case.patient and db_case.patient.title)
            else None
        ),
        "patient_name": db_case.patient.name if db_case.patient else "Unknown",
        "patient_ln": db_case.patient.ln if db_case.patient else None,
        "patient_hn": db_case.hn,
        "patient_cid": db_case.patient.cid if db_case.patient else None,
        "patient_birth_date": db_case.patient.birth_date if db_case.patient else None,
        "patient_age": age_info["years"],
        "patient_age_display": age_info["display"],
        "patient_gender": db_case.patient.gender if db_case.patient else None,
        "lab_name_th_snapshot": lab_name_th,
        "lab_name_en_snapshot": lab_name_en,
        "lab_address_snapshot": lab_address,
        "report_footer_snapshot": footer_text,
        # "" rather than None so "issued with no logo" stays distinct from a
        # pre-snapshot row (NULL), which follows current settings.
        "report_logo_path_snapshot": logo_relative_path or "",
        "collect_at": db_case.collect_at,
        "registered_at": db_case.created_at,
        "hospital_id": db_case.hospital_id,
        "hospital_name": db_case.hospital.name if db_case.hospital else None,
        "department_name": db_case.department.name if db_case.department else None,
        "clinician_name": db_case.clinician_name,
        "has_malignancy": db_case.has_malignancy,
        "has_critical": db_case.has_critical,
        "is_pending": is_pending_val,
        "pending_reason": pending_reason_val,
        "clinical_history_snapshot": db_case.clinical_diagnosis,
        "specimen_summary": spec_data["spec_summary"],
        "gross_description_summary": spec_data["gross_summary"],
        "submitted_sections_snapshot": spec_data["submitted_sections"],
        "gross_images": spec_data["gross_images"],
        "micro_images": spec_data["micro_images"],
        "microscopic_summary": _get_microscopic_summary(order_groups),
        "diagnosis_summary": diag_summary["diagnosis_html"],
        "pathologist_name": final_pathologist_name,
        "report_type": ReportType.FINAL.value,
        "status": target_status,
        "version_no": next_version,
        "published_at": published_at_value,
        "reported_at": local_now(),
        # Covers are rendered from the consult rows at print time (see
        # services.consult_cover); the single-consult columns stay empty on
        # new rounds and are read only for rounds issued before.
        "consult_ids_snapshot": printable_consult_ids(db, "surgical", db_case.id),
        "consult_pdf_path_snapshot": None,
        "consult_pdf_thumbnail_snapshot": None,
        "consult_pdf_approved_by_snapshot": None,
        "consult_pdf_approved_at_snapshot": None,
        "primary_color": primary_color,
        "primary_color_dark": primary_color_dark,
        "show_icd_o_in_report": settings.show_icd_o_in_report if settings else False,
        "icd_o_data": _get_icd_o_for_report(db, case_id) if (settings and settings.show_icd_o_in_report) else None,
    }
