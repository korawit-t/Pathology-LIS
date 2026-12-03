export type NongyneStainStatus = "pending" | "stained" | "completed" | "cancelled";

// 1. เพิ่ม Interface สำหรับ Master Data ของการทดสอบ
export interface APTestSimple {
  id: number;
  name: string;
  price_tier_1: number;
  category?: string;
  is_external?: boolean | null;
}

export interface NongyneCytologyStain {
  id: number;
  case_id: number;

  // 2. เปลี่ยน/เพิ่มฟิลด์ให้ตรงกับ Backend
  test_id: number | null;
  slide_no: number;
  status: NongyneStainStatus;

  // 3. เพิ่ม property 'test' เพื่อรองรับข้อมูลที่ Join มาจาก Backend
  test?: APTestSimple | null;

  // ข้อมูลเดิม
  is_printed: boolean;
  printed_at?: string | null;
  printed_by_id?: number | null;
  // Result timeline, as on surgical stains (backend app/crud/stain_signoff.py):
  // slide readable → signed off → report published
  ready_at?: string | null;
  reported_at?: string | null;
  released_at?: string | null;
  created_at: string;
  updated_at: string;
  accession_no?: string;

  case?: {
    id: number;
    accession_no: string;
  } | null;
}

// 4. อัปเดต Create/Update ให้ใช้ test_id แทน stain_type
export interface NongyneStainCreate {
  case_id: number;
  test_id: number;
  slide_no: number;
}

export interface NongyneStainUpdate {
  status?: NongyneStainStatus;
  is_printed?: boolean;
  test_id?: number;
  slide_no?: number;
}

export interface NongyneStainRunDetail {
  id: number;
  stain_id: number;
  stain_order?: NongyneCytologyStain; // ข้อมูลสไลด์และ Accession No
}

export interface NongyneStainRun {
  id: number;
  run_no: string;
  stainer_id: string;
  status: string;
  operator_id: number;
  operator?: { full_name?: string; name?: string };
  created_at: string;
  details: NongyneStainRunDetail[]; // รายการสไลด์ใน Batch นี้
}

export interface NongyneStainRunPagination {
  total: number;
  items: NongyneStainRun[];
}

/**
 * A non-gyne outlab slide waiting in External Lab → Send to Outlab
 * (backend crud.nongyne_cyto_stain.get_pending_outlab_stains). Patient,
 * scheme and hospital come with it: useCaseInfoByAccession only knows
 * surgical cases.
 */
export interface NongynePendingOutlabStain {
  id: number;
  case_id: number;
  accession_no?: string | null;
  hn?: string | null;
  patient_name?: string | null;
  birth_date?: string | null;
  scheme?: string | null;
  hospital?: string | null;
  is_cell_block: boolean;
  slide_no: number;
  status: string;
  created_at?: string | null;
  test?: APTestSimple | null;
}
