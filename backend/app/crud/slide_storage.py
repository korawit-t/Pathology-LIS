from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload, contains_eager
from sqlalchemy import desc, not_, select, or_, func
from app.models.slide_storage import SlideStorageRun, SlideStorageDetail
from app.schemas.slide_storage import SlideStorageRunCreateBatch, SlideStorageRunUpdate
from app.models.surgical_block_stain import SurgicalBlockStain
from app.models.surgical_block import SurgicalBlock
from app.models.surgical_specimen import SurgicalSpecimen
from app.models.anatomical_pathology_test import AnatomicalPathologyTest
from app.models.gyne_cyto_stain import GyneCytologyStain
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from app.models.system_setting import SystemSetting
from app.utils.disposal_guard import assert_cases_done
from app.utils.stain_filters import SPECIAL_STAIN_CATEGORIES
from app.utils.time import local_now
from app.utils.slide_barcode import (
    KIND_GYNE,
    KIND_NONGYNE,
    KIND_SURGICAL,
    slide_scan_codes,
)
from typing import Optional

def generate_slide_storage_run_number(db: Session):
    today_str = local_now().strftime("%Y%m%d")
    prefix = f"S-STORE-{today_str}"

    last_run = (
        db.query(SlideStorageRun)
        .filter(SlideStorageRun.run_no.like(f"{prefix}%"))
        .order_by(SlideStorageRun.run_no.desc())
        .first()
    )

    if not last_run:
        return f"{prefix}-001"

    try:
        last_seq_str = last_run.run_no.split("-")[-1]
        new_seq = int(last_seq_str) + 1
        return f"{prefix}-{new_seq:03d}"
    except (ValueError, IndexError):
        return f"{prefix}-001"

def _lab_code(db: Session) -> Optional[str]:
    """The namespace the sticker printer stamps into a slide's QR. Read per
    tree build rather than cached — it is a settings value, and a scan has to
    be matched against whatever is current."""
    master = (
        db.query(SystemSetting).filter(SystemSetting.hospital_slug == "master").first()
    )
    return master.lab_code if master else None


def get_pending_storage_slides_tree(db: Session, stain_category: Optional[str] = None):
    if stain_category == "Gyne":
        return get_pending_gyne_slides_tree(db)
    if stain_category == "NonGyne":
        return get_pending_nongyne_slides_tree(db)
    # Must exclude NULLs: a cytology storage row leaves stain_id NULL (only one
    # of the three FKs is used), and `id NOT IN (…, NULL)` is NULL, not TRUE —
    # one stored gyne slide would otherwise empty every surgical category.
    # The gyne/nongyne trees below already guard the same way.
    stored_subquery = select(SlideStorageDetail.stain_id).where(
        SlideStorageDetail.stain_id.isnot(None)
    )

    block_chain = (
        joinedload(SurgicalBlockStain.block)
        .joinedload(SurgicalBlock.specimen)
        .joinedload(SurgicalSpecimen.case)
    )

    base_filter = [
        SurgicalBlockStain.status.in_(["stained", "completed"]),
        not_(SurgicalBlockStain.id.in_(stored_subquery)),
    ]

    if stain_category == "HE":
        query = (
            db.query(SurgicalBlockStain)
            .join(AnatomicalPathologyTest, SurgicalBlockStain.test_id == AnatomicalPathologyTest.id)
            .options(block_chain, contains_eager(SurgicalBlockStain.test))
            .filter(*base_filter, AnatomicalPathologyTest.system_code == "HE_ROUTINE")
        )
    elif stain_category == "IHC":
        query = (
            db.query(SurgicalBlockStain)
            .join(AnatomicalPathologyTest, SurgicalBlockStain.test_id == AnatomicalPathologyTest.id)
            .options(block_chain, contains_eager(SurgicalBlockStain.test))
            .filter(
                *base_filter,
                func.lower(AnatomicalPathologyTest.category) == "ihc",
            )
        )
    elif stain_category == "Special":
        query = (
            db.query(SurgicalBlockStain)
            .join(AnatomicalPathologyTest, SurgicalBlockStain.test_id == AnatomicalPathologyTest.id)
            .options(block_chain, contains_eager(SurgicalBlockStain.test))
            .filter(
                *base_filter,
                # Lower-cased against the shared constant: the seeded tests are
                # "Histochem" but anything created from Admin → master data is
                # saved as "Special Stain", which a case-sensitive IN missed.
                func.lower(AnatomicalPathologyTest.category).in_(
                    SPECIAL_STAIN_CATEGORIES
                ),
                or_(
                    AnatomicalPathologyTest.system_code != "HE_ROUTINE",
                    AnatomicalPathologyTest.system_code.is_(None),
                ),
            )
        )
    else:
        query = (
            db.query(SurgicalBlockStain)
            .options(block_chain, joinedload(SurgicalBlockStain.test))
            .filter(*base_filter)
        )

    all_stains = query.all()
    lab_code = _lab_code(db)

    case_map = {}
    for stain in all_stains:
        block_obj = stain.block
        if not block_obj:
            continue
            
        spec_obj = block_obj.specimen
        if not spec_obj or not spec_obj.case:
            continue

        case_obj = spec_obj.case
        case_id = case_obj.id

        if case_id not in case_map:
            case_map[case_id] = {
                "key": f"case-{case_id}",
                "id": case_id,
                "code": case_obj.accession_no,
                "isCase": True,
                "children": [],
            }

        # label the slide nicely
        test_name = stain.test.name if stain.test else "H&E"
        slide_label = f"{case_obj.accession_no} {block_obj.block_code} ({test_name} #{stain.slide_no})"

        case_map[case_id]["children"].append(
            {
                "key": stain.id,
                "id": stain.id,
                "code": slide_label,
                "isCase": False,
                # What the sticker's QR actually holds — the slide's own
                # id. `code` above is for people to read and never matches a
                # scan.
                "barcodes": slide_scan_codes(
                    KIND_SURGICAL,
                    stain.id,
                    lab_code=lab_code,
                    legacy_accession_no=case_obj.accession_no,
                    legacy_block_code=block_obj.block_code,
                ),
            }
        )

    result = list(case_map.values())
    result.sort(key=lambda x: x["code"])

    return result

def get_pending_gyne_slides_tree(db: Session):
    stored_subquery = select(SlideStorageDetail.gyne_stain_id).where(SlideStorageDetail.gyne_stain_id.isnot(None))
    stains = (
        db.query(GyneCytologyStain)
        .options(joinedload(GyneCytologyStain.case), joinedload(GyneCytologyStain.test))
        .filter(
            GyneCytologyStain.status.in_(["stained", "completed"]),
            ~GyneCytologyStain.id.in_(stored_subquery),
        )
        .all()
    )
    lab_code = _lab_code(db)
    case_map: dict = {}
    for stain in stains:
        if not stain.case:
            continue
        case_id = stain.case_id
        if case_id not in case_map:
            case_map[case_id] = {
                "key": f"case-{case_id}",
                "id": case_id,
                "code": stain.case.accession_no,
                "isCase": True,
                "children": [],
            }
        test_name = stain.test.name if stain.test else "Pap"
        case_map[case_id]["children"].append({
            "key": stain.id,
            "id": stain.id,
            "code": f"{stain.case.accession_no} ({test_name} #{stain.slide_no})",
            "isCase": False,
            # A cytology slide has no block, so the sticker it was printed
            # with before slides carried ids put the slide number where a
            # surgical one puts the block code.
            "barcodes": slide_scan_codes(
                KIND_GYNE,
                stain.id,
                lab_code=lab_code,
                legacy_accession_no=stain.case.accession_no,
                legacy_block_code=f"#{stain.slide_no}" if stain.slide_no else "",
            ),
        })
    result = sorted(case_map.values(), key=lambda x: x["code"])
    return result


def get_pending_nongyne_slides_tree(db: Session):
    stored_subquery = select(SlideStorageDetail.nongyne_stain_id).where(SlideStorageDetail.nongyne_stain_id.isnot(None))
    stains = (
        db.query(NongyneCytologyStain)
        .options(joinedload(NongyneCytologyStain.case), joinedload(NongyneCytologyStain.test))
        .filter(
            NongyneCytologyStain.status.in_(["stained", "completed"]),
            ~NongyneCytologyStain.id.in_(stored_subquery),
        )
        .all()
    )
    lab_code = _lab_code(db)
    case_map: dict = {}
    for stain in stains:
        if not stain.case:
            continue
        case_id = stain.case_id
        if case_id not in case_map:
            case_map[case_id] = {
                "key": f"case-{case_id}",
                "id": case_id,
                "code": stain.case.accession_no,
                "isCase": True,
                "children": [],
            }
        test_name = stain.test.name if stain.test else "H&E"
        case_map[case_id]["children"].append({
            "key": stain.id,
            "id": stain.id,
            "code": f"{stain.case.accession_no} ({test_name} #{stain.slide_no})",
            "isCase": False,
            # A cytology slide has no block, so the sticker it was printed
            # with before slides carried ids put the slide number where a
            # surgical one puts the block code.
            "barcodes": slide_scan_codes(
                KIND_NONGYNE,
                stain.id,
                lab_code=lab_code,
                legacy_accession_no=stain.case.accession_no,
                legacy_block_code=f"#{stain.slide_no}" if stain.slide_no else "",
            ),
        })
    result = sorted(case_map.values(), key=lambda x: x["code"])
    return result


def create_slide_storage_run_batch(db: Session, obj_in: SlideStorageRunCreateBatch):
    auto_run_no = generate_slide_storage_run_number(db)

    db_run = SlideStorageRun(
        run_no=auto_run_no,
        user_id=obj_in.user_id,
        stain_category=obj_in.stain_category,
        started_at=local_now(),
        finished_at=local_now(),
        remark=obj_in.remark
    )

    try:
        db.add(db_run)
        db.flush() 

        for item in obj_in.items:
            if obj_in.stain_category == "Gyne":
                db_detail = SlideStorageDetail(
                    run_id=db_run.id,
                    gyne_stain_id=item.stain_id,
                    storage_location=item.storage_location,
                    remark=item.remark,
                )
            elif obj_in.stain_category == "NonGyne":
                db_detail = SlideStorageDetail(
                    run_id=db_run.id,
                    nongyne_stain_id=item.stain_id,
                    storage_location=item.storage_location,
                    remark=item.remark,
                )
            else:
                db_detail = SlideStorageDetail(
                    run_id=db_run.id,
                    stain_id=item.stain_id,
                    storage_location=item.storage_location,
                    remark=item.remark,
                )
            db.add(db_detail)

        db.commit()
        db.refresh(db_run)
        return db_run
    except Exception as e:
        db.rollback()
        raise e

def search_runs_by_accession(db: Session, accession_no: str, stain_category: Optional[str] = None):
    """Find all slide storage runs containing slides from the given accession number.
    Searches across surgical, gyne, and nongyne stain types."""
    from app.models.surgical_case import SurgicalCase
    from app.models.gyne_cyto_case import GyneCytologyCase
    from app.models.nongyne_cyto_case import NongyneCytologyCase

    # Surgical stain search
    surgical_ids = (
        db.query(SlideStorageRun.id)
        .join(SlideStorageRun.details)
        .join(SlideStorageDetail.stain)
        .join(SurgicalBlockStain.block)
        .join(SurgicalBlock.specimen)
        .join(SurgicalSpecimen.case)
        .filter(
            SurgicalCase.accession_no.ilike(f"%{accession_no}%"),
            SlideStorageDetail.stain_id.isnot(None),
        )
    )
    # Gyne stain search
    gyne_ids = (
        db.query(SlideStorageRun.id)
        .join(SlideStorageRun.details)
        .join(SlideStorageDetail.gyne_stain)
        .join(GyneCytologyStain.case)
        .filter(
            GyneCytologyCase.accession_no.ilike(f"%{accession_no}%"),
            SlideStorageDetail.gyne_stain_id.isnot(None),
        )
    )
    # NonGyne stain search
    nongyne_ids = (
        db.query(SlideStorageRun.id)
        .join(SlideStorageRun.details)
        .join(SlideStorageDetail.nongyne_stain)
        .join(NongyneCytologyStain.case)
        .filter(
            NongyneCytologyCase.accession_no.ilike(f"%{accession_no}%"),
            SlideStorageDetail.nongyne_stain_id.isnot(None),
        )
    )

    matched_ids = surgical_ids.union(gyne_ids).union(nongyne_ids)

    query = (
        db.query(SlideStorageRun)
        .filter(SlideStorageRun.id.in_(matched_ids))
        .options(
            joinedload(SlideStorageRun.details).joinedload(SlideStorageDetail.stain)
            .joinedload(SurgicalBlockStain.block).joinedload(SurgicalBlock.specimen),
            joinedload(SlideStorageRun.details).joinedload(SlideStorageDetail.stain)
            .joinedload(SurgicalBlockStain.test),
            joinedload(SlideStorageRun.details).joinedload(SlideStorageDetail.gyne_stain)
            .joinedload(GyneCytologyStain.case),
            joinedload(SlideStorageRun.details).joinedload(SlideStorageDetail.gyne_stain)
            .joinedload(GyneCytologyStain.test),
            joinedload(SlideStorageRun.details).joinedload(SlideStorageDetail.nongyne_stain)
            .joinedload(NongyneCytologyStain.case),
            joinedload(SlideStorageRun.details).joinedload(SlideStorageDetail.nongyne_stain)
            .joinedload(NongyneCytologyStain.test),
        )
    )
    if stain_category:
        query = query.filter(SlideStorageRun.stain_category == stain_category)

    return query.all()


def get_slide_storage_runs(db: Session, skip: int = 0, limit: int = 100, stain_category: Optional[str] = None):
    query = db.query(SlideStorageRun)
    if stain_category:
        query = query.filter(SlideStorageRun.stain_category == stain_category)
    return query.order_by(desc(SlideStorageRun.id)).offset(skip).limit(limit).all()

def get_slide_storage_run_detail(db: Session, run_id: int):
    return (
        db.query(SlideStorageRun)
        .options(
            # Surgical stain chain
            joinedload(SlideStorageRun.details)
            .joinedload(SlideStorageDetail.stain)
            .joinedload(SurgicalBlockStain.block)
            .joinedload(SurgicalBlock.specimen),
            joinedload(SlideStorageRun.details)
            .joinedload(SlideStorageDetail.stain)
            .joinedload(SurgicalBlockStain.test),
            # Gyne cyto stain
            joinedload(SlideStorageRun.details)
            .joinedload(SlideStorageDetail.gyne_stain)
            .joinedload(GyneCytologyStain.case),
            joinedload(SlideStorageRun.details)
            .joinedload(SlideStorageDetail.gyne_stain)
            .joinedload(GyneCytologyStain.test),
            # NonGyne cyto stain
            joinedload(SlideStorageRun.details)
            .joinedload(SlideStorageDetail.nongyne_stain)
            .joinedload(NongyneCytologyStain.case),
            joinedload(SlideStorageRun.details)
            .joinedload(SlideStorageDetail.nongyne_stain)
            .joinedload(NongyneCytologyStain.test),
        )
        .filter(SlideStorageRun.id == run_id)
        .first()
    )

def _slide_detail_options():
    return (
        joinedload(SlideStorageDetail.stain).joinedload(SurgicalBlockStain.block).joinedload(SurgicalBlock.specimen),
        joinedload(SlideStorageDetail.stain).joinedload(SurgicalBlockStain.test),
        joinedload(SlideStorageDetail.gyne_stain).joinedload(GyneCytologyStain.case),
        joinedload(SlideStorageDetail.gyne_stain).joinedload(GyneCytologyStain.test),
        joinedload(SlideStorageDetail.nongyne_stain).joinedload(NongyneCytologyStain.case),
        joinedload(SlideStorageDetail.nongyne_stain).joinedload(NongyneCytologyStain.test),
        joinedload(SlideStorageDetail.run),
        joinedload(SlideStorageDetail.discard_by),
    )

def _build_slide_detail_query(db: Session, discard: bool, search: str = "", stain_category: Optional[str] = None):
    from app.models.surgical_case import SurgicalCase
    from app.models.gyne_cyto_case import GyneCytologyCase
    from app.models.nongyne_cyto_case import NongyneCytologyCase

    q = db.query(SlideStorageDetail).filter(SlideStorageDetail.discard_status.is_(discard))
    if stain_category:
        q = q.join(SlideStorageDetail.run).filter(SlideStorageRun.stain_category == stain_category)
    if search:
        surgical_ids = (
            db.query(SlideStorageDetail.id)
            .join(SlideStorageDetail.stain)
            .join(SurgicalBlockStain.block)
            .join(SurgicalBlock.specimen)
            .join(SurgicalSpecimen.case)
            .filter(SurgicalCase.accession_no.ilike(f"%{search}%"))
        )
        gyne_ids = (
            db.query(SlideStorageDetail.id)
            .join(SlideStorageDetail.gyne_stain)
            .join(GyneCytologyStain.case)
            .filter(GyneCytologyCase.accession_no.ilike(f"%{search}%"))
        )
        nongyne_ids = (
            db.query(SlideStorageDetail.id)
            .join(SlideStorageDetail.nongyne_stain)
            .join(NongyneCytologyStain.case)
            .filter(NongyneCytologyCase.accession_no.ilike(f"%{search}%"))
        )
        matched_ids = surgical_ids.union(gyne_ids).union(nongyne_ids)
        q = q.filter(SlideStorageDetail.id.in_(matched_ids))
    return q

def get_stored_slide_details(db: Session, skip: int = 0, limit: int = 50, search: str = "", stain_category: Optional[str] = None):
    q = _build_slide_detail_query(db, discard=False, search=search, stain_category=stain_category)
    total = q.count()
    items = (
        q.options(*_slide_detail_options())
        .order_by(SlideStorageDetail.stored_at)
        .offset(skip)
        .limit(limit)
        .all()
    )
    return items, total

def get_disposed_slide_details(db: Session, skip: int = 0, limit: int = 50, search: str = "", stain_category: Optional[str] = None):
    q = _build_slide_detail_query(db, discard=True, search=search, stain_category=stain_category)
    total = q.count()
    items = (
        q.options(*_slide_detail_options())
        .order_by(desc(SlideStorageDetail.discard_at))
        .offset(skip)
        .limit(limit)
        .all()
    )
    return items, total

def _cases_of(details) -> list:
    """The case behind each stored slide, whichever of the three it is."""
    cases = []
    for d in details:
        if d.stain and d.stain.block and d.stain.block.specimen:
            cases.append(d.stain.block.specimen.case)
        elif d.gyne_stain:
            cases.append(d.gyne_stain.case)
        elif d.nongyne_stain:
            cases.append(d.nongyne_stain.case)
    return cases


def dispose_slide_details(db: Session, detail_ids: list, user_id: int):
    details = (
        db.query(SlideStorageDetail)
        .options(*_slide_detail_options())
        .filter(
            SlideStorageDetail.id.in_(detail_ids),
            # Already disposed: who did it and when stays as it was
            SlideStorageDetail.discard_status.is_(False),
        )
        .all()
    )
    assert_cases_done(db, _cases_of(details))

    now = local_now()
    db.query(SlideStorageDetail).filter(
        SlideStorageDetail.id.in_([d.id for d in details]),
        SlideStorageDetail.discard_status.is_(False),
    ).update(
        {"discard_status": True, "discard_at": now, "discard_by_id": user_id},
        synchronize_session=False,
    )
    db.commit()
    return db.query(SlideStorageDetail).options(*_slide_detail_options()).filter(
        SlideStorageDetail.id.in_(detail_ids)
    ).all()

def get_stored_slide_runs(db: Session, skip: int = 0, limit: int = 50, stain_category: Optional[str] = None):
    base_filter = [SlideStorageRun.discard_status.is_(False)]
    if stain_category:
        base_filter.append(SlideStorageRun.stain_category == stain_category)
    total = db.query(func.count(SlideStorageRun.id)).filter(*base_filter).scalar() or 0
    items = db.query(SlideStorageRun).filter(*base_filter).order_by(desc(SlideStorageRun.id)).offset(skip).limit(limit).all()
    return items, total

def get_disposed_slide_runs(db: Session, skip: int = 0, limit: int = 50, stain_category: Optional[str] = None):
    base_filter = [SlideStorageRun.discard_status.is_(True)]
    if stain_category:
        base_filter.append(SlideStorageRun.stain_category == stain_category)
    total = db.query(func.count(SlideStorageRun.id)).filter(*base_filter).scalar() or 0
    items = db.query(SlideStorageRun).filter(*base_filter).order_by(desc(SlideStorageRun.discard_at)).offset(skip).limit(limit).all()
    return items, total

def dispose_slide_runs(db: Session, run_ids: list, user_id: int):
    details = (
        db.query(SlideStorageDetail)
        .join(SlideStorageRun, SlideStorageDetail.run_id == SlideStorageRun.id)
        .options(*_slide_detail_options())
        .filter(
            SlideStorageDetail.run_id.in_(run_ids),
            SlideStorageRun.discard_status.is_(False),
        )
        .all()
    )
    assert_cases_done(db, _cases_of(details))

    now = local_now()
    db.query(SlideStorageRun).filter(
        SlideStorageRun.id.in_(run_ids), SlideStorageRun.discard_status.is_(False)
    ).update(
        {"discard_status": True, "discard_at": now, "discard_by_id": user_id},
        synchronize_session=False,
    )
    db.commit()
    return db.query(SlideStorageRun).filter(SlideStorageRun.id.in_(run_ids)).all()

def _stain_link(stain_category: Optional[str]):
    """Which of the three stain FKs a batch of this category fills, and the
    model it points at. Mirrors create_slide_storage_run_batch."""
    if stain_category == "Gyne":
        return "gyne_stain_id", GyneCytologyStain
    if stain_category == "NonGyne":
        return "nongyne_stain_id", NongyneCytologyStain
    return "stain_id", SurgicalBlockStain


def _clean_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    return value or None


def update_slide_storage_run(db: Session, run_id: int, obj_in: SlideStorageRunUpdate):
    """Edit a batch that is already stored: its remark, each slide's location
    and remark, slides filed late, and slides filed by mistake (which go back
    to the pending queue). Returns None when the batch does not exist.

    The run row is locked so two people editing one batch cannot interleave.
    Who changed what is kept by the audit listener, as for every other row."""
    run = (
        db.query(SlideStorageRun)
        .filter(SlideStorageRun.id == run_id)
        .with_for_update()
        .first()
    )
    if not run:
        return None
    if run.discard_status:
        raise HTTPException(
            status_code=409,
            detail="รอบการจัดเก็บนี้ถูกทำลายแล้ว แก้ไขไม่ได้",
        )

    details_by_id = {d.id: d for d in run.details}
    edit_ids = [d.id for d in obj_in.details]
    remove_ids = set(obj_in.remove_detail_ids)

    not_in_run = (set(edit_ids) | remove_ids) - details_by_id.keys()
    if not_in_run:
        raise HTTPException(
            status_code=400,
            detail=f"สไลด์ (detail id {sorted(not_in_run)}) ไม่ได้อยู่ในรอบการจัดเก็บนี้",
        )
    if len(set(edit_ids)) != len(edit_ids) or set(edit_ids) & remove_ids:
        raise HTTPException(
            status_code=400,
            detail="สไลด์แต่ละแผ่นแก้ไขหรือถอนออกได้ครั้งเดียวต่อการบันทึก",
        )
    if any(details_by_id[i].discard_status for i in set(edit_ids) | remove_ids):
        raise HTTPException(
            status_code=409,
            detail="สไลด์ที่ถูกทำลายแล้วแก้ไขหรือถอนออกไม่ได้",
        )

    fk_name, stain_model = _stain_link(run.stain_category)
    fk_col = getattr(SlideStorageDetail, fk_name)
    add_ids = [item.stain_id for item in obj_in.add_items]
    if len(set(add_ids)) != len(add_ids):
        raise HTTPException(status_code=400, detail="มีสไลด์ซ้ำกันในรายการที่เพิ่ม")
    if add_ids:
        found = {
            sid for (sid,) in db.query(stain_model.id).filter(stain_model.id.in_(add_ids))
        }
        missing = set(add_ids) - found
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"ไม่พบสไลด์ (stain id {sorted(missing)})",
            )
        # A slide lives in one storage row at a time. One being taken out of
        # this batch in the same save is free to come back in.
        stored = db.query(fk_col).filter(fk_col.in_(add_ids))
        if remove_ids:
            stored = stored.filter(~SlideStorageDetail.id.in_(remove_ids))
        already = {sid for (sid,) in stored}
        if already:
            raise HTTPException(
                status_code=409,
                detail=f"สไลด์ (stain id {sorted(already)}) ถูกจัดเก็บไว้แล้ว",
            )

    if len(details_by_id) - len(remove_ids) + len(add_ids) == 0:
        raise HTTPException(
            status_code=400,
            detail="รอบการจัดเก็บต้องมีสไลด์อย่างน้อย 1 แผ่น",
        )

    if "remark" in obj_in.model_fields_set:
        run.remark = _clean_text(obj_in.remark)

    for edit in obj_in.details:
        detail = details_by_id[edit.id]
        if "storage_location" in edit.model_fields_set:
            detail.storage_location = _clean_text(edit.storage_location)
        if "remark" in edit.model_fields_set:
            detail.remark = _clean_text(edit.remark)

    for detail_id in remove_ids:
        # delete-orphan on the relationship turns this into a DELETE.
        run.details.remove(details_by_id[detail_id])

    now = local_now()
    for item in obj_in.add_items:
        run.details.append(
            SlideStorageDetail(
                **{fk_name: item.stain_id},
                storage_location=_clean_text(item.storage_location),
                remark=_clean_text(item.remark),
                stored_at=now,
            )
        )

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.expire_all()
    return get_slide_storage_run_detail(db, run_id=run_id)


def delete_slide_storage_run(db: Session, run_id: int):
    db_obj = db.query(SlideStorageRun).filter(SlideStorageRun.id == run_id).first()
    if db_obj:
        if db_obj.discard_status or any(d.discard_status for d in db_obj.details):
            # The rows are the only record of who disposed of a slide and when
            raise HTTPException(
                status_code=409,
                detail="รอบการจัดเก็บนี้มีสไลด์ที่ถูกทำลายแล้ว ลบไม่ได้",
            )
        db.query(SlideStorageDetail).filter(SlideStorageDetail.run_id == run_id).delete()
        db.delete(db_obj)
        db.commit()
        return True
    return False
