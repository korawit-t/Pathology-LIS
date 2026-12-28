from app.dependencies.auth import InternalStaffOnly, NotForReleasedOnlyAccounts, RoleChecker

# --- กลุ่มสิทธิ์สำหรับการเข้าถึงข้อมูล (Access) ---
CAN_ACCESS_PATIENT = RoleChecker(
    ["admin", "lab_manager", "register", "pathologist", "senior_pathologist", "gross", "cytotechnologist"]
)
CAN_ACCESS_SURGICAL_SPECIMEN = RoleChecker(
    ["admin", "lab_manager", "register", "gross", "pathologist", "senior_pathologist"]
)
CAN_ACCESS_GROSS_IMAGE = RoleChecker(["admin", "lab_manager", "gross", "pathologist", "senior_pathologist"])
CAN_ACCESS_MICROSCOPIC_IMAGE = RoleChecker(["admin", "pathologist", "senior_pathologist"])
# Cytotechnologists are explicitly included for gyne/non-gyne image uploads
# because they are the role that actually screens cytology cases.
# lab_manager mirrors CAN_WRITE_{GYNE,NONGYNE}_CYTO_REPORT.
CAN_ACCESS_GYNE_CYTO_IMAGE = RoleChecker(
    ["admin", "pathologist", "senior_pathologist", "cytotechnologist", "lab_manager"]
)
CAN_ACCESS_NONGYNE_CYTO_IMAGE = RoleChecker(
    ["admin", "pathologist", "senior_pathologist", "cytotechnologist", "lab_manager"]
)
CAN_ACCESS_SURGICAL_BLOCK = RoleChecker(
    ["admin", "lab_manager", "gross", "pathologist", "senior_pathologist"]
)
CAN_ACCESS_GROSSING_ASSIST = RoleChecker(["admin", "lab_manager", "gross", "pathologist"])
# Recording gross work: the descriptions, and the case status that moves with
# them up to "grossed" (crud.surgical_case.update_case).
CAN_GROSS = RoleChecker(["pathologist", "gross", "admin", "lab_manager"])

# --- กลุ่มสิทธิ์สำหรับการจัดการรายงาน (Reporting) ---
CAN_WRITE_REPORT = RoleChecker(["admin", "pathologist", "senior_pathologist"])
CAN_READ_REPORT = RoleChecker(["admin", "lab_manager", "pathologist", "senior_pathologist", "register", "hospital", "clinician"])
# Added next to a read role on routes that serve work before sign-out (draft
# previews, diagnosis entries, co-sign worklists, tumor-registry coding). The
# read roles include register, the front desk, which only ever sees a result
# once it is published, like the referring side (CLINICIAN_FACING_ROLES).
# Use the one made for the route's read role, so that an account with several
# roles gets what one of them would (sees_only_released_results).
# CAN_READ_UNRELEASED_WORK is for routes with no read role.
CAN_READ_UNRELEASED_WORK = NotForReleasedOnlyAccounts()
CAN_READ_UNRELEASED_REPORT = NotForReleasedOnlyAccounts(CAN_READ_REPORT)

# Attaching the PDF an external lab sent back is clerical work — whoever opens
# the envelope does it. Kept separate from CAN_WRITE_REPORT because that gate
# also governs finalizing, and putting a result on file is not the same act as
# signing it out. Everyone in the lab, but nobody outside it: "hospital" and
# "clinician" are accounts for the referring side, which has no business
# altering what a case holds.
CAN_UPLOAD_OUTLAB_RESULT = RoleChecker(
    ["admin", "lab_manager", "register", "gross", "cytotechnologist", "pathologist", "senior_pathologist"]
)

CAN_APPROVE = RoleChecker(["senior_pathologist", "admin"])

# --- สิทธิ์สำหรับ Gyne Cytology ---
CAN_WRITE_GYNE_CYTO_REPORT = RoleChecker(["admin", "pathologist", "senior_pathologist", "cytotechnologist", "lab_manager"])
CAN_READ_GYNE_CYTO_REPORT = RoleChecker(["admin", "pathologist", "senior_pathologist", "cytotechnologist", "lab_manager", "register", "hospital", "clinician"])
CAN_READ_UNRELEASED_GYNE_CYTO = NotForReleasedOnlyAccounts(CAN_READ_GYNE_CYTO_REPORT)
CAN_APPROVE_GYNE_CYTO = RoleChecker(["admin", "senior_pathologist", "cytotechnologist"])
# Completing a gyne QC review (agree / disagree on a case in pending_review) is
# the pathologist's verdict on someone else's screening, so it is narrower than
# CAN_WRITE_GYNE_CYTO_REPORT and admin does NOT pass it by role alone — an admin
# account that also holds "pathologist" still does. Checked in
# crud.gyne_qc_guard rather than as a route Depends, so a refusal is written to
# the audit log before the 403 goes out. Mirrored in the frontend as
# GYNE_QC_REVIEWER_ROLES (src/constants/roles.constants.ts).
CAN_REVIEW_GYNE_QC = RoleChecker(["pathologist", "senior_pathologist"], admin_bypass=False)
CAN_APPROVE_OUTLAB_RESULT = RoleChecker(["pathologist", "senior_pathologist", "admin"])

# --- สิทธิ์สำหรับ NonGyne Cytology ---
CAN_WRITE_NONGYNE_CYTO_REPORT = RoleChecker(["admin", "pathologist", "senior_pathologist", "cytotechnologist", "lab_manager"])
# Signing out is the pathologist's act, as in surgical (CAN_WRITE_REPORT). The
# screener writes the draft and hands the case over ("Send to Pathologist").
# Mirrored in the frontend as NONGYNE_SIGN_OUT_ROLES (constants/roles.constants.ts).
CAN_SIGN_OUT_NONGYNE_CYTO = RoleChecker(["admin", "pathologist", "senior_pathologist"])
CAN_READ_NONGYNE_CYTO_REPORT = RoleChecker(["admin", "pathologist", "senior_pathologist", "cytotechnologist", "lab_manager", "register", "hospital", "clinician"])
CAN_READ_UNRELEASED_NONGYNE_CYTO = NotForReleasedOnlyAccounts(CAN_READ_NONGYNE_CYTO_REPORT)
# Cytotechnologists screen non-gyne specimens and can approve, same as gyne.
# Defined separately so it can be tightened independently if lab policy changes.
CAN_APPROVE_NONGYNE_CYTO = RoleChecker(["admin", "senior_pathologist", "cytotechnologist"])

# --- สิทธิ์สำหรับ Cyto-Path Concordance QC ---
# Cytotechnologists can read: the point of the feature is that a screener sees
# their own numbers. crud.scope_to_user pins them to their own rows.
CAN_READ_CYTO_PATH_QC = RoleChecker(["admin", "pathologist", "senior_pathologist", "cytotechnologist", "lab_manager"])
# Grading a case is a judgement on someone else's screening, so the screener is
# not in it — same reasoning as CAN_WRITE_REPORT gating cyto-histo correlation.
CAN_WRITE_CYTO_PATH_QC = RoleChecker(["admin", "pathologist", "senior_pathologist", "lab_manager"])

# --- สิทธิ์สำหรับ Internal Consult ---
CAN_REQUEST_CONSULT = RoleChecker(["admin", "pathologist", "senior_pathologist", "cytotechnologist"])

# --- กลุ่มสิทธิ์สำหรับการตั้งค่า (Settings) ---
CAN_MANAGE_SETTINGS = RoleChecker(["admin", "lab_manager", "pathologist", "senior_pathologist"])

CAN_MANAGE_USERS = RoleChecker(["admin", "lab_manager"])

# 1b. Clearing someone else's second factor, for the lost-phone case. Kept as
# its own gate rather than folded into CAN_MANAGE_USERS: this is the one
# routine action that lowers another account's protection, so who holds it
# should be a decision someone made on purpose.
CAN_RESET_USER_MFA = RoleChecker(["admin", "lab_manager"])

# 2. การตั้งค่าระบบหลัก (Branding, Logo, Global Config)
CAN_MANAGE_SYSTEM_SETTINGS = RoleChecker(["admin"])

# 2b. Outbound HIS export log (view + manual retry)
CAN_VIEW_HIS_EXPORT_LOG = RoleChecker(["admin"])

# 2c. Importing reports from an old system into the legacy report tables.
# A one-off data migration that writes patient reports in bulk (and can
# delete a whole batch again), so admin only. Mirrored in the frontend as
# PAGE_PERMISSIONS["legacy-import"].
CAN_IMPORT_LEGACY_REPORT = RoleChecker(["admin"])

# 3. WSI Viewer
CAN_VIEW_WSI = RoleChecker(["admin", "lab_manager", "pathologist", "senior_pathologist", "histo"])

# --- กลุ่มสิทธิ์สำหรับการจัดเก็บและทำลายชิ้นเนื้อ (Specimen Storage) ---
# ตรงกับ pagePermissions["specimen-storage"] ฝั่ง frontend — คนที่ยกกล่องจริง
# คือ gross/histo ส่วน lab_manager/admin ดูแลภาพรวม
CAN_MANAGE_SPECIMEN_STORAGE = RoleChecker(["admin", "lab_manager", "gross", "histo"])

# การยืนยันว่าทำลายไปแล้ว (และการยกเลิกใบ) เป็นการปิดรายการถาวร จึงแยกกว้างกว่า
# การหยิบของ: ต้องเป็นระดับที่รับผิดชอบได้ ไม่ใช่ใครก็ได้ที่เข้าห้องเก็บ
CAN_APPROVE_SPECIMEN_DISPOSAL = RoleChecker(["admin", "lab_manager", "senior_pathologist"])

# --- การจัดเก็บสไลด์ (Slide Storage) ---
# ตรงกับ pagePermissions["slide-storage"] ฝั่ง frontend ใช้กับทุก route ที่เขียน
# (เก็บ แก้ไขรอบ ทำลาย ลบรอบ) — การอ่านยังเปิดให้ทุก role ในแล็บ
CAN_MANAGE_SLIDE_STORAGE = RoleChecker(["admin", "lab_manager", "histo"])

# --- การจัดเก็บบล็อก (Block Storage) ---
# กว้างกว่าสไลด์ตรงที่มี gross: แท็บ Block Storage / Block Disposal อยู่ในหน้า
# Block Management (pagePermissions["surgical-blocks"]) ซึ่งเป็นหน้าของ gross ด้วย
# ไม่ใช่แค่หน้า "block-storage" การอ่านเปิดไว้เพราะหน้า accession แสดงที่เก็บบล็อก
CAN_MANAGE_BLOCK_STORAGE = RoleChecker(["admin", "lab_manager", "gross", "histo"])

# --- การจัดเก็บและทำลายสิ่งส่งตรวจ Non-Gyne Cytology ---
# คนที่จับสิ่งส่งตรวจ non-gyne (fluid/FNA/sputum) จริงคือ cytotechnologist ไม่ใช่
# gross/histo จึงไม่ reuse CAN_MANAGE_SPECIMEN_STORAGE ที่ผูกกับห้องเก็บชิ้นเนื้อ
# ส่วนการยืนยัน/ยกเลิกใบยังใช้ CAN_APPROVE_SPECIMEN_DISPOSAL ตัวเดียวกับ surgical
# ทำให้คนสร้างใบกับคนปิดใบเป็นคนละกลุ่มโดยอัตโนมัติ
CAN_MANAGE_NONGYNE_SPECIMEN_STORAGE = RoleChecker(
    ["admin", "lab_manager", "cytotechnologist"]
)


# --- Diagnosis Search (free-text case finder report) ---
# Reads specimen + diagnosis text across every surgical case, so it is kept to
# the internal staff who compile registry/statistics submissions. External
# roles (hospital/clinician) are deliberately absent: they get their own
# cases through the public-search endpoints, not a department-wide text query.
CAN_READ_DIAGNOSIS_SEARCH = RoleChecker(
    ["admin", "lab_manager", "pathologist", "senior_pathologist", "cytotechnologist"]
)

# --- Cyto statistics (Report Analytics) ---
# Two of these routes list cases with HN and patient name (the summary-table
# drill-down and the QC case list), so they get exactly the internal-staff
# roles of the Report Analytics page ("report-analytics" in the frontend's
# pagePermissions.ts) and no external role.
CAN_READ_CYTO_STATISTICS = RoleChecker(
    ["admin", "lab_manager", "histo", "gross", "immuno", "cytotechnologist", "register", "pathologist", "senior_pathologist"]
)

# --- IHC TAT (Report Analytics → Surgical → IHC TAT) ---
# Lists every hospital's IHC requests with patient names, so — same reasoning
# as CAN_READ_CYTO_STATISTICS — the Report Analytics page's internal roles
# and no external one. CAN_READ_REPORT would have let clinician/hospital in
# and kept immuno (the IHC bench) out.
CAN_READ_IHC_TAT = RoleChecker(
    ["admin", "lab_manager", "histo", "gross", "immuno", "cytotechnologist", "register", "pathologist", "senior_pathologist"]
)

# --- Removing a case (surgical, gyne, non-gyne) ---
# Hard delete (a case still at registered) is admin's alone; cancelling a case
# already in the workflow is admin's or the lab manager's.
CAN_DELETE_CASE = RoleChecker(["admin"])
CAN_CANCEL_CASE = RoleChecker(["admin", "lab_manager"])

# --- รอบเครื่องเตรียมชิ้นเนื้อ (Tissue Processing) ---
# ตรงกับ pagePermissions["tissue-processing"] ฝั่ง frontend — สร้าง แก้ และปิดรอบ
# เปลี่ยนสถานะบล็อกกับเคส
CAN_RUN_TISSUE_PROCESSING = RoleChecker(["admin", "lab_manager", "gross", "histo"])

# --- หล่อบล็อก (Embedding) ---
# Same roles as tissue processing, the step before it (the page itself shows to
# histo/lab_manager/admin). The router used to check only that someone was
# signed in, so the front desk could embed blocks too.
CAN_RUN_EMBEDDING = RoleChecker(["admin", "lab_manager", "gross", "histo"])

# --- การส่งสไลด์ให้พยาธิแพทย์ (Slide Dispatch) ---
# ตรงกับ pagePermissions["slide-dispatch"] ฝั่ง frontend — สร้างและยกเลิกใบส่ง
# เปลี่ยนสถานะเคสกับพยาธิแพทย์ประจำเคส จึงไม่ใช่ของเจ้าหน้าที่ทุกคน ส่วนการอ่าน
# ใบส่งยังเปิดให้เจ้าหน้าที่ภายใน (พยาธิแพทย์ดูใบที่ส่งมาหาตัวเองใน My Worklist)
CAN_DISPATCH_SLIDES = RoleChecker(["admin", "lab_manager", "histo"])

# The whole audit trail, user rows included. Only the Audit Log page (admin)
# reads it.
CAN_READ_AUDIT_LOG = RoleChecker(["admin"])

# Handing a case's slides or blocks over to someone outside the lab, and
# cancelling that record. Mirrors PAGE_PERMISSIONS["slide-block-release"].
CAN_RELEASE_SLIDE_BLOCK = RoleChecker(["admin", "lab_manager", "gross", "histo", "cytotechnologist"])

# --- Critical / malignancy alerts ---
# Sending an alert broadcasts a patient's name, HN and result to the clinicians'
# chat groups, and a case's alerts say what it was flagged as before release.
# The people who sign cases out (the three sign-off pages) do both. The whole
# log, and correcting who was told, belong to the admin's Critical Notification
# Log page.
CAN_SEND_CRITICAL_NOTIFICATION = RoleChecker(
    ["admin", "lab_manager", "pathologist", "senior_pathologist", "cytotechnologist"]
)
CAN_MANAGE_CRITICAL_NOTIFICATION_LOG = RoleChecker(["admin"])

# --- Shared templates ---
# Everyone in the lab inserts these into their work, so a change lands in other
# people's reports. Writing follows the pages that hold the edit buttons;
# reading stays open to all lab staff.
CAN_MANAGE_DIAGNOSTIC_TEMPLATE = RoleChecker(
    ["admin", "lab_manager", "pathologist", "senior_pathologist", "cytotechnologist"]
)
# Gross page, and the gross text on the non-gyne diagnosis pages.
CAN_MANAGE_GROSS_TEMPLATE = RoleChecker(
    ["admin", "lab_manager", "gross", "pathologist", "senior_pathologist", "cytotechnologist"]
)
# Master Data, and the specimen section of the gross and surgical report pages.
CAN_MANAGE_SPECIMEN_TEMPLATE = RoleChecker(
    ["admin", "lab_manager", "gross", "pathologist", "senior_pathologist"]
)
# The surgical and non-gyne stain ordering pages.
CAN_MANAGE_STAIN_PANEL = RoleChecker(
    ["admin", "lab_manager", "pathologist", "senior_pathologist", "cytotechnologist"]
)

# Closes a whole router to clinician/hospital accounts; see InternalStaffOnly.
# Applied in main.py to every router no referring-side page calls. Routers
# those pages do call declare their own InternalStaffOnly(open_to_external=...).
INTERNAL_STAFF_ONLY = InternalStaffOnly()
