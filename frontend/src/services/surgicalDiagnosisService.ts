import api from "./httpClient";
import { SurgicalDiagnosis } from "../types/surgicalDiagnosis";
import type { BulkSaveDraft, BulkSaveResult } from "../types/surgicalBulk";

const SurgicalDiagnosisService = {
  // 3. ดึงรายการวินิจฉัยทั้งหมดของชิ้นเนื้อ (History List)
  getDiagnosesBySpecimen: async (
    specimenId: number,
  ): Promise<SurgicalDiagnosis[]> => {
    const response = await api.get<SurgicalDiagnosis[]>(
      `/surgical-diagnoses/specimen/${specimenId}`,
    );
    return response.data;
  },

  getDiagnosesByCase: async (caseId: number): Promise<SurgicalDiagnosis[]> => {
    const response = await api.get<SurgicalDiagnosis[]>(
      `/surgical-diagnoses/case/${caseId}`,
    );
    return response.data;
  },

  // 7. ลบการวินิจฉัย (เฉพาะ Draft)
  deleteDiagnosis: async (diagnosisId: number): Promise<void> => {
    await api.delete(`/surgical-diagnoses/${diagnosisId}`);
  },

  deleteCaseLevelDraft: async (caseId: number) => {
    // ยิงไปที่ Endpoint ที่เรากำลังจะไปสร้างใน Backend
    const response = await api.delete(
      `/surgical-diagnoses/case/${caseId}/case-level-draft`,
    );
    return response.data;
  },

  // 10. บันทึกร่างข้อมูลแบบกลุ่ม (Bulk Save Draft) 🚩 สำหรับโหมดใหม่
  // Rejects with the axios error: callers tell a refusal by its status
  // (412 newer version saved, 423 locked) and show the server's detail.
  bulkSaveDraft: async (payload: BulkSaveDraft): Promise<BulkSaveResult> => {
    const response = await api.post<BulkSaveResult>(
      "/surgical-diagnoses/bulk-save-draft",
      payload,
    );
    return response.data;
  },
};

export default SurgicalDiagnosisService;
