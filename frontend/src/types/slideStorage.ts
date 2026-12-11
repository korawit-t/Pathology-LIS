export type StainCategory = "HE" | "Special" | "IHC" | "Gyne" | "NonGyne";

export interface SlideStorageBatchPayload {
  user_id: number;
  stain_category?: StainCategory;
  items: { stain_id: number; storage_location?: string; remark?: string }[];
  remark?: string;
}

/** PATCH /slide-storage/runs/{id}. A field left out is left as it is. */
export interface SlideStorageRunUpdatePayload {
  remark?: string;
  details?: { id: number; storage_location?: string; remark?: string }[];
  add_items?: { stain_id: number; storage_location?: string; remark?: string }[];
  remove_detail_ids?: number[];
}

export interface SlideStorageRunResponse {
  id: number;
  run_no: string;
  started_at: string;
  finished_at?: string;
  user_id: number;
  operator?: { id: number; full_name: string };
  stain_category?: StainCategory;
  remark?: string;
  details: SlideStorageDetailResponse[];
  discard_status?: boolean;
  discard_at?: string;
  discard_by?: { id: number; full_name: string };
}

export interface SlideStorageDetailResponse {
  id: number;
  run_id: number;
  stain_id?: number;
  gyne_stain_id?: number;
  nongyne_stain_id?: number;
  storage_location?: string;
  remark?: string;
  stored_at: string;
  stain?: {
    id?: number;
    slide_no?: string | number;
    test?: { name?: string };
    block?: { block_code?: string; specimen?: { case?: { accession_no?: string } } };
  };
  gyne_stain?: {
    id?: number;
    slide_no?: string | number;
    test?: { name?: string };
    case?: { accession_no?: string };
  };
  nongyne_stain?: {
    id?: number;
    slide_no?: string | number;
    test?: { name?: string };
    case?: { accession_no?: string };
  };
  run?: { id: number; run_no: string; stain_category?: string };
  discard_status?: boolean;
  discard_at?: string;
  discard_by?: { id: number; full_name: string };
}

export interface PendingStorageSlideNode {
  key: string | number;
  id: number;
  /** Human-readable label, e.g. `S26-00123 A1 (H&E #1)`. Not what a scanner
   * reads — the sticker's QR holds `barcodes` instead. */
  code: string;
  /** Every QR payload a sticker for this slide could carry, newest form
   * first: the slide's namespaced id (`BKK01-SBS-48215`), the bare id, and
   * the accession+block composite older stickers were printed with. Filed
   * slides outlive a change to the sticker layout, so all of them resolve.
   * Absent on case nodes. */
  barcodes?: string[];
  isCase: boolean;
  children?: PendingStorageSlideNode[];
}

export interface ScannedStorageSlide {
  id: number;
  code: string;
  accession_no: string;
  storage_location?: string;
  scannedAt: string;
}
