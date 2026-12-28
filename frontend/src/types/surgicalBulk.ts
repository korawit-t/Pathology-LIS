// src/types/surgical_bulk.ts

export interface DiagnosisData {
  diagnosis: string | null;
  microscopic_description: string | null;
  is_active?: boolean;
  pathologists?: PathologistAssignment[];
}

export interface PathologistAssignment {
  user_id: number;
  role: string;
}

export type UpdateType = "Addendum" | "Corrected" | "Revised";

export interface BulkSaveDraft {
  case_id: number;

  // 🚩 1. ข้อมูลระดับ CASE (ที่จะไปอัปเดตลงตาราง SurgicalCase)
  diagnosis_mode: "individual" | "integrated" | "clean";
  clinical_diagnosis: string | null;
  has_malignancy: boolean;
  has_critical: boolean;
  is_pending: boolean;
  pending_reason: string | null;
  is_out_lab_consult?: boolean;
  consult_reason?: string | null;
  consult_report_out_at?: string | null;

  // New Quality Assessment
  stain_quality?: string;
  tissue_quality?: string;
  slide_quality?: string;
  quality_comment?: string;

  // 🚩 2. ข้อมูลระดับ SPECIMEN (ที่จะไปอัปเดตลงตาราง SurgicalSpecimen)
  /** Only the texts edited on this page: an unedited one sent back would undo
   * what the gross room has written since the page was opened. */
  gross_descriptions: { [specimen_id: string]: string };
  /** The gross text of every specimen as this page loaded it. The server
   * answers 412 when one that is being replaced (or signed) is another by now. */
  base_gross_descriptions?: { [specimen_id: string]: string };

  // 🚩 3. ข้อมูลระดับ DIAGNOSIS (ที่จะไปลงตาราง SurgicalDiagnosis)
  diagnoses: { [specimen_id: string]: DiagnosisData }; // สำหรับรายชิ้น
  case_diagnosis_text?: string | null; // สำหรับ Integrated Mode (CASE level)

  /** What kind of update a report after a signed one is, and why: both are
   * printed in its heading. The server ignores them for the first report. */
  global_entry_type?: UpdateType;
  global_revision_reason?: string | null;

  pathologists: PathologistAssignment[];
  signed_by_id?: number | null;

  /** Newest diagnosis row the page has loaded, 0 for none. The server answers
   * 412 when someone has saved the case since. */
  base_diagnosis_id?: number;
}

export interface BulkSaveResult {
  latest_diagnosis_id?: number;
}
