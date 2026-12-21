# app/crud/system_setting.py
from datetime import datetime, timezone
from sqlalchemy.orm import Session, joinedload
from app.models.system_setting import SystemSetting
from app.schemas.system_setting import SystemSettingUpdate

MASTER_SLUG = "master"


def get_all_settings(db: Session):
    return (
        db.query(SystemSetting)
        .options(
            joinedload(SystemSetting.default_gyne_test),
            joinedload(SystemSetting.default_non_gyne_test),
        )
        .order_by(SystemSetting.id)
        .all()
    )


def get_master_settings(db: Session) -> SystemSetting | None:
    """The row that holds the site's settings, or None before one is saved.

    Every rule the server enforces (MFA, step-up, QC, required signatures,
    accession prefixes...) must be read through this. The other rows are extra
    login pages carrying a name and a logo, with every other column at its
    default: a query for "the first row" returns whichever one Postgres finds
    first, so adding a login page could switch those rules off.
    """
    return db.query(SystemSetting).filter(SystemSetting.hospital_slug == MASTER_SLUG).first()


def get_settings(db: Session, hospital_slug: str = MASTER_SLUG) -> SystemSetting | None:
    """The settings of one login page; None when there is no such page.

    Only the master row is created on demand. This is what the GET routes call
    with a slug taken from the URL, so creating whatever was asked for let
    anyone signed in add rows. A login page is added by ``update_settings``.
    """
    settings = (
        db.query(SystemSetting)
        .filter(SystemSetting.hospital_slug == hospital_slug)
        .options(
            joinedload(SystemSetting.default_gyne_test),
            joinedload(SystemSetting.default_non_gyne_test),
        )
        .first()
    )

    if not settings and hospital_slug == MASTER_SLUG:
        db.add(SystemSetting(hospital_slug=MASTER_SLUG))
        db.commit()
        # Loaded again so the relationships come with it.
        return get_settings(db)

    return settings


def update_settings(db: Session, obj_in: SystemSettingUpdate, hospital_slug: str = MASTER_SLUG):
    # ดึงค่าที่มีอยู่ปัจจุบัน
    db_obj = db.query(SystemSetting).filter(SystemSetting.hospital_slug == hospital_slug).first()

    # กรณีไม่มีข้อมูลเลย (Fail-safe)
    if not db_obj:
        db_obj = SystemSetting(hospital_slug=hospital_slug)
        db.add(db_obj)
        db.flush()

    # 🚩 ดึงข้อมูลเฉพาะที่มีการส่งค่ามาจริงๆ จาก Schema
    # ฟิลด์ใหม่ๆ (surgical_express_tat_days, etc.) จะถูก update โดยอัตโนมัติถ้ามีใน Schema
    update_data = obj_in.model_dump(exclude_unset=True)

    # Stamp when a policy first names a role, so the grace period has something
    # to count from. Set here rather than left to the caller: an anchor that can
    # be supplied by hand can also be pushed forward to buy another week, which
    # would make the deadline meaningless.
    if "mfa_required_roles" in update_data:
        now_required = bool(update_data.get("mfa_required_roles"))
        was_required = bool(db_obj.mfa_required_roles)
        if now_required and not was_required:
            db_obj.mfa_required_since = datetime.now(timezone.utc)
        elif not now_required:
            # No roles compelled any more; the clock should not keep running for
            # whenever somebody switches it back on.
            db_obj.mfa_required_since = None

    for field, value in update_data.items():
        if field == "hospital_slug":
            continue # Don't update the slug this way, it's used for lookup
        if hasattr(db_obj, field):  # กันเหนียว: ตรวจสอบว่า Model มีฟิลด์นี้จริง
            setattr(db_obj, field, value)

    db.add(db_obj)
    db.commit()
    db.refresh(db_obj)
    return db_obj


def delete_settings(db: Session, setting_id: int):
    # ป้องกันการลบ master
    db_obj = db.query(SystemSetting).filter(SystemSetting.id == setting_id).first()
    if not db_obj:
        return False
    if db_obj.hospital_slug == MASTER_SLUG:
        raise ValueError("Cannot delete the master login page.")
    
    db.delete(db_obj)
    db.commit()
    return True
