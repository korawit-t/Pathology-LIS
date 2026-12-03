import api from "./httpClient";
import {
  NongyneCytologyStain,
  NongyneStainCreate,
  NongyneStainUpdate,
  NongyneStainRun,
  NongynePendingOutlabStain,
} from "../types/nongyne-stain";
import type { SignOffStain } from "../types/stains";

const NongyneStainService = {
  /**
   * ดึงรายการสไลด์ทั้งหมดของ Case หนึ่งๆ
   */
  getByCaseId: async (caseId: number): Promise<NongyneCytologyStain[]> => {
    const res = await api.get<NongyneCytologyStain[]>(
      `/nongyne-stains/case/${caseId}`,
    );
    return res.data;
  },

  /**
   * IHC / special stains for the sign-off page — the same set a sign-off can
   * record as reported (backend crud.nongyne_cyto_stain.get_case_signoff_stains)
   */
  getSignOffStains: async (caseId: number): Promise<SignOffStain[]> => {
    const res = await api.get<SignOffStain[]>(`/nongyne-stains/sign-off/${caseId}`);
    return res.data;
  },

  /**
   * สร้างสไลด์เพิ่ม (Manual Add เช่น ขอ Cell Block เพิ่ม)
   */
  create: async (payload: NongyneStainCreate): Promise<NongyneCytologyStain> => {
    const res = await api.post<NongyneCytologyStain>("/nongyne-stains", payload);
    return res.data;
  },

  /**
   * อัปเดตสถานะ (Status / Printed)
   */
  update: async (
    stainId: number,
    payload: NongyneStainUpdate,
  ): Promise<NongyneCytologyStain> => {
    const res = await api.patch<NongyneCytologyStain>(
      `/nongyne-stains/${stainId}`,
      payload,
    );
    return res.data;
  },

  /**
   * Remove an order nobody has started on (Stain Orders page). The backend
   * refuses with 400 once the slide is stained / sent / in a run, or while
   * the marker has an IHC result — the reason is in response.data.detail.
   */
  delete: async (stainId: number): Promise<void> => {
    await api.delete(`/nongyne-stains/${stainId}`);
  },

  /**
   * ดึงรายการสไลด์ที่ "เพิ่งลงทะเบียน" เพื่อนำมาจัด Batch ย้อม
   */
  getRegisteredQueue: async (): Promise<NongyneCytologyStain[]> => {
    const res = await api.get<NongyneCytologyStain[]>(
      "/nongyne-stains/registered-queue",
    );
    return res.data;
  },

  /**
   * Outlab slides not sent yet — the non-gyne rows of External Lab → Send to
   * Outlab. They are sent with SurgicalBlockStainService.createOutlabRun
   * (nongyne_stain_ids), in the same runs as surgical slides.
   */
  getPendingOutlab: async (): Promise<NongynePendingOutlabStain[]> => {
    const res = await api.get<NongynePendingOutlabStain[]>("/nongyne-stains/pending-outlab");
    return res.data;
  },

  /**
   * ดึงรายการสไลด์ที่รอพิมพ์ Label
   */
  getPendingPrint: async (): Promise<NongyneCytologyStain[]> => {
    const res = await api.get<NongyneCytologyStain[]>(
      "/nongyne-stains/pending-print",
    );
    return res.data;
  },

  /**
   * ยืนยันการส่งย้อมแบบกลุ่ม (Batch) ของแผนก Nongyne โดยเฉพาะ
   */
  createStainRun: async (
    stainerId: string,
    stainIds: number[],
    runName: string,
  ): Promise<any> => {
    const res = await api.post("/nongyne-stains/runs", {
      stainer_id: stainerId,
      stain_ids: stainIds,
      run_name: runName,
    });
    return res.data;
  },

  /**
   * ดึงรายการประวัติการย้อมทั้งหมด (พร้อมระบบ Pagination)
   * @param skip จำนวนรายการที่ข้าม
   * @param limit จำนวนรายการที่ดึงต่อหน้า
   */
  getAllRuns: async (
    skip: number = 0,
    limit: number = 20,
  ): Promise<{ total: number; items: NongyneStainRun[] }> => {
    const res = await api.get<{ total: number; items: NongyneStainRun[] }>(
      "/nongyne-stains/runs",
      {
        params: { skip, limit },
      },
    );
    return res.data;
  },

  printRunStickers: async (runId: number): Promise<Blob> => {
    const res = await api.get(`/nongyne-stains/runs/${runId}/print-stickers`, {
      responseType: "blob",
    });
    return res.data;
  },
};

export default NongyneStainService;
