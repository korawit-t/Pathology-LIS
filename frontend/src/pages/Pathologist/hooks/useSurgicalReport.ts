import { useState, useEffect, useCallback, useRef } from "react";
import { FormInstance, message, Form, Modal } from "antd";
import SurgicalDiagnosisService from "../../../services/surgicalDiagnosisService";
import SurgicalSpecimenService from "../../../services/surgicalSpecimenService";
import UserService from "../../../services/userService";
import SurgicalCaseService from "../../../services/surgicalCaseService";
import { SurgicalCase, SurgicalSpecimen } from "../../../types/surgical";
import { SurgicalDiagnosis } from "../../../types/surgicalDiagnosis";
import { SurgicalReport } from "../../../types/surgicalReport";
import SurgicalReportService from "../../../services/surgicalReportService";
import SystemSettingService from "../../../services/systemSettingService";
import { prepareBulkSavePayload } from "../utils/prepareBulkSavePayload";
import { needsAddendumDraft } from "../utils/addendumDraft";
import { User } from "../../../types/user";
import { SystemSetting } from "../../../types/system";
import dayjs from "dayjs";
import logger from "../../../utils/logger";
import { isStepUpRefusal } from "../../../components/auth/StepUpModal";
import { getErrorDetail } from "../../../utils/errorHandler";
import { compareSpecimenLabels } from "../../../utils/blockLabel";
import {
  SIGN_AGAIN_SECONDS,
  clearedSignatures,
  signAgainNotice,
} from "../../../utils/clearedSignatures";
import { askAboutNewerVersion } from "../utils/newerVersionDialog";

type DiagnosisMode = "individual" | "integrated" | "clean";

/** "reloaded": the pathologist took a colleague's newer version instead of
 * saving, so the form now shows that and there is nothing left to save. A save
 * that was refused or called off rejects, after saying why. */
export type SaveOutcome = "saved" | "reloaded";

const newestDiagnosisId = (rows: { id: number }[]) =>
  Math.max(0, ...rows.map((d) => d.id));

export const useSurgicalReport = (
  caseId: string | undefined,
  user: User | null,
  form: FormInstance,
) => {
  const [allDiagnoses, setAllDiagnoses] = useState<SurgicalDiagnosis[]>([]);
  const [loading, setLoading] = useState(false);
  const [surgicalCase, setSurgicalCase] = useState<SurgicalCase | null>(null);
  const [specimen, setSpecimen] = useState<SurgicalSpecimen | null>(null);
  const [currentDiagnosis, setCurrentDiagnosis] =
    useState<SurgicalDiagnosis | null>(null);
  const [pathologists, setPathologists] = useState<User[]>([]);
  const [viewMode, setViewMode] = useState<"list" | "edit">("list");
  const [diagnosisMode, setDiagnosisMode] = useState<
    "individual" | "integrated" | "clean"
  >(user?.preferences?.default_diagnosis_mode || "individual");

  const isIndividualMode = diagnosisMode === "individual";
  const isIntegratedMode = diagnosisMode === "integrated";
  const isCleanMode = diagnosisMode === "clean";

  const isCombinedMode =
    diagnosisMode === "integrated" || diagnosisMode === "clean";

  // PDF State
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [generatingPdf, setGeneratingPdf] = useState(false);

  //State สำหรับเก็บ Settings
  const [settings, setSettings] = useState<SystemSetting | null>(null);

  // Computed Logic
  const hasOriginalSigned = allDiagnoses.some(
    (d) => d.entry_type === "Original" && d.status === "signed",
  );
  const isFirstEntry =
    allDiagnoses.length === 0 ||
    (allDiagnoses.length === 1 && currentDiagnosis?.id === allDiagnoses[0].id);

  // เพิ่มตัวแปรสำหรับเช็คสถานะรวม
  const hasDraft =
    surgicalCase?.specimens?.some((spec) => {
      const currentVal = form.getFieldValue(["diagnoses", spec.id, "status"]);
      return currentVal !== "signed";
    }) ?? false;

  // Which version of the report the form holds (see base_diagnosis_id).
  const loadedVersion = useRef<number | undefined>(undefined);
  // The gross texts the form was filled with, by specimen id. The gross room
  // writes them too, so only the ones edited here are saved from this page.
  const loadedGross = useRef<Record<string, string>>({});
  // Someone saved a newer one and the pathologist chose to keep editing.
  const [newerVersionExists, setNewerVersionExists] = useState(false);

  // Show the gross text on record for every specimen not edited here.
  const followGross = useCallback((specimens: SurgicalSpecimen[] | undefined) => {
    specimens?.forEach((spec) => {
      const path = ["gross_descriptions", spec.id];
      const shown = form.getFieldValue(path) || "";
      const onRecord = spec.gross_description || "";
      if (shown !== (loadedGross.current[spec.id] ?? "")) return;
      if (shown !== onRecord) form.setFieldValue(path, onRecord);
      loadedGross.current[spec.id] = onRecord;
    });
  }, [form]);

  // Resolves false when the case couldn't be loaded. `discardEdits` leaves
  // nothing typed here behind: setFieldsValue merges, so a specimen the loaded
  // version says nothing about would keep its text. `typedSince` is asked when
  // the answer is in: true leaves the text alone, because something was typed
  // while a save and this load were running.
  const fetchData = useCallback(async ({
    discardEdits = false,
    typedSince,
  }: { discardEdits?: boolean; typedSince?: () => boolean } = {}): Promise<boolean> => {
    if (!caseId || caseId === "undefined") return false;

    setLoading(true);
    try {
      const [pathologistsRes, caseData, settingsRes, allDiagsRes] =
        await Promise.all([
          UserService.getUsers({ role: "pathologist" }),
          SurgicalCaseService.getCaseById(caseId),
          SystemSettingService.getSettings(),
          SurgicalDiagnosisService.getDiagnosesByCase(Number(caseId)),
        ]);

      setPathologists(pathologistsRes);
      if (caseData.specimens) {
        caseData.specimens = [...caseData.specimens].sort((a, b) =>
          compareSpecimenLabels(a.specimen_label, b.specimen_label)
        );
      }
      setSurgicalCase(caseData);
      setSettings(settingsRes);

      const allFetchedDiags = Array.isArray(allDiagsRes)
        ? allDiagsRes
        : (allDiagsRes as {data: SurgicalDiagnosis[]}).data || [];
      setAllDiagnoses(allFetchedDiags);

      // ถ้ายังไม่เคยบันทึก Draft ใดๆ (allFetchedDiags.length === 0)
      // ให้ใช้ Preference ของหมอเป็นหลัก เพราะ caseData.diagnosis_mode คือค่า Default ตอนสร้างเคส (individual)
      let detectedMode: "individual" | "integrated" | "clean" = "individual";
      if (allFetchedDiags.length === 0) {
        detectedMode = (user?.preferences?.default_diagnosis_mode as "individual" | "integrated" | "clean") || "individual";
      } else {
        detectedMode = (caseData.diagnosis_mode as "individual" | "integrated" | "clean") || (user?.preferences?.default_diagnosis_mode as "individual" | "integrated" | "clean") || "individual";
      }
      setDiagnosisMode(detectedMode);

      // 🚩 0. เช็คก่อนว่าเคสนี้ "จบไปแล้วหรือยัง"
      const isCaseSignedOut =
        caseData.status === "signed out" || caseData.status === "published";

      // 🚩 1. ค้นหา Order สูงสุดที่มีอยู่
      const maxOrderInDB = Math.max(
        ...allFetchedDiags.map((d: SurgicalDiagnosis) => d.diagnosis_order || 1),
        1,
      );

      // 🚩 1.5 ตัดสินใจว่าจะใช้ Order ไหน
      // ถ้าเคสจบแล้ว และไม่มี Active Report (Draft) ของ Addendum อยู่เลย
      // แสดงว่าเรากำลังจะเริ่ม Order ใหม่ (+1)
      let effectiveOrder = maxOrderInDB;

      const hasActiveReport = caseData.reports?.some((r: SurgicalReport) =>
        ["draft", "pending", "pending_approval"].includes(r.status),
      );

      if (isCaseSignedOut && !hasActiveReport) {
        effectiveOrder = maxOrderInDB + 1;
      }

      // 🚩 2. หา Report ที่ยังไม่จบ (เหมือนเดิม แต่ใช้ค่าที่กรองแม่นขึ้น)
      const activeReport = caseData.reports?.find((r: SurgicalReport) =>
        ["draft", "pending", "pending_approval"].includes(r.status),
      );

      let currentSigners = [];

      if (activeReport && activeReport.signers?.length > 0) {
        // กรองด้วย effectiveOrder
        const currentOrderSigners = activeReport.signers.filter(
          (s) => s.diagnosis_order === effectiveOrder,
        );

        currentSigners = currentOrderSigners.map((s) => ({
          user_id: s.user_id,
          role: s.role,
          signed_at: s.signed_at,
          status: s.signed_at ? "signed" : "pending",
        }));
      }

      // 🚩 4. กรณี Fallback (ถ้ายังว่าง)
      if (currentSigners.length === 0) {
        // ถ้าเราอยู่ใน Order ใหม่ (+1) แน่นอนว่ายังไม่มีใครเซ็น
        // ระบบจะตกมาที่ PENDING โดยอัตโนมัติ ซึ่งถูกต้องสำหรับ Addendum ใหม่
        currentSigners = [
          {
            user_id: caseData.pathologist_id || user?.id,
            role: "primary",
            signed_at: null,
            status: "pending",
          },
        ];
      }

      // A signed report keeps its own type and reason; the one after it starts
      // as an Addendum.
      const updateOnRecord = allFetchedDiags.find(
        (d: SurgicalDiagnosis) =>
          effectiveOrder > 1 &&
          d.diagnosis_order === effectiveOrder &&
          (d.status !== "signed" || (!!activeReport && activeReport.status !== "draft")),
      );

      const masterValues: Record<string, unknown> = {
        case_id: caseData.id,
        diagnosis_mode: detectedMode,
        global_entry_type: updateOnRecord?.entry_type ?? "Addendum",
        global_revision_reason: updateOnRecord?.revision_reason ?? "",
        // 🚩 เซต Global Pathologists จากก้อนที่เราหาได้ด้านบน
        global_pathologists: currentSigners,
        case_diagnosis_text:
          allFetchedDiags.find(
            (d: SurgicalDiagnosis) =>
              d.diagnosis_level === "CASE" &&
              d.diagnosis_order === effectiveOrder,
          )?.diagnosis || "",
        clinical_diagnosis: caseData.clinical_diagnosis || "",
        has_malignancy: !!caseData.has_malignancy,
        has_critical: !!caseData.has_critical,
        is_pending: !!caseData.is_pending,
        pending_reason: caseData.pending_reason || "",
        is_out_lab_consult: !!caseData.is_out_lab_consult,
        consult_reason: caseData.consult_reason || "",
        consult_report_out_at: caseData.consult_report_out_at ? dayjs(caseData.consult_report_out_at) : null,
        stain_quality: caseData.stain_quality || undefined,
        tissue_quality: caseData.tissue_quality || undefined,
        slide_quality: caseData.slide_quality || undefined,
        quality_comment: caseData.quality_comment || undefined,
        diagnoses: {},
        gross_descriptions: {},
      };

      // A report after a signed one saves only the specimens ticked "Update
      // Diagnosis". Once it has been saved, a specimen with no row in it was
      // left unticked; before that, every specimen starts ticked.
      const roundSaved =
        effectiveOrder > 1 &&
        allFetchedDiags.some(
          (d: SurgicalDiagnosis) => d.diagnosis_order === effectiveOrder,
        );
      const isUpdatedThisRound = (specId: number) =>
        !roundSaved ||
        allFetchedDiags.some(
          (d: SurgicalDiagnosis) =>
            d.surgical_specimen_id === specId &&
            d.diagnosis_level === "SPECIMEN" &&
            d.diagnosis_order === effectiveOrder,
        );

      // จัดการข้อมูลรายชิ้น
      if (caseData.specimens) {
        caseData.specimens.forEach((spec: SurgicalSpecimen) => {
          masterValues.gross_descriptions[spec.id] =
            spec.gross_description || "";

          const latestSpecDiag = allFetchedDiags
            .filter(
              (d: SurgicalDiagnosis) =>
                d.surgical_specimen_id === spec.id &&
                d.diagnosis_level === "SPECIMEN",
            )
            .sort((a, b) => b.id - a.id)[0];

          if (latestSpecDiag) {
            masterValues.diagnoses[spec.id] = {
              ...latestSpecDiag,
              is_active: isUpdatedThisRound(spec.id),
              // 🚩 3. ในโหมด Individual เราก็ใช้ Signers ชุดเดียวกันจาก Report
              pathologists: currentSigners,
            };
          } else {
            masterValues.diagnoses[spec.id] = {
              entry_type: "Original",
              is_active: true,
              pathologists: currentSigners,
            };
          }
        });
      }

      if (typedSince?.()) {
        form.setFieldValue("global_pathologists", currentSigners);
        followGross(caseData.specimens);
      } else {
        form.setFieldsValue(masterValues);
        loadedGross.current = { ...(masterValues.gross_descriptions as Record<string, string>) };
      }
      if (discardEdits) {
        // Not resetFields(): it rebuilds these from the fields' numeric names
        // as arrays with a gap for every id below the first specimen's, and
        // the next save fails on the gaps.
        form.setFieldValue("diagnoses", masterValues.diagnoses);
        form.setFieldValue("gross_descriptions", masterValues.gross_descriptions);
      }
      loadedVersion.current = newestDiagnosisId(allFetchedDiags);
      setNewerVersionExists(false);
      setViewMode("edit");
      return true;
    } catch (error: any) {
      logger.error("Fetch error:", error);
      message.error(`โหลดข้อมูลล้มเหลว: ${error.message}`);
      return false;
    } finally {
      setLoading(false);
    }
  }, [caseId, form, user?.id, followGross]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  // Takes no arguments, so it can be handed straight to an onClick.
  const refresh = useCallback(() => fetchData(), [fetchData]);
  const discardEdits = useCallback(() => fetchData({ discardEdits: true }), [fetchData]);

  // แจ้งเตือนเรื่อง Addendum แยกออกมา
  useEffect(() => {
    // เช็คว่าถ้ามี Original ที่ Sign แล้ว และตอนนี้ฟอร์มถูกเซตเป็น Addendum แล้วจริงๆ
    const currentType = form.getFieldValue("entry_type");

    if (hasOriginalSigned && currentType === "Addendum" && !currentDiagnosis) {
      // ใช้ Key เพื่อป้องกัน Ant Design แสดง message ซ้ำซ้อน (Duplicate)
      message.info({
        content:
          "ผลล่าสุดถูกลงนามแล้ว ระบบเปิดบันทึกฉบับใหม่ (Addendum) ให้โดยอัตโนมัติ",
        key: "addendum-notify", // 🚩 Key เดียวกันจะทำให้ message ไม่ซ้อนกัน
        duration: 4,
      });
    }
  }, [hasOriginalSigned, currentDiagnosis, form]);

  const handleSelectDiagnosis = (diag: SurgicalDiagnosis) => {
    setCurrentDiagnosis(diag);
    form.setFieldsValue({
      ...diag,
      clinical_diagnosis: surgicalCase?.clinical_diagnosis,
    });
    setViewMode("edit");
  };

  // In Individual mode a report after a signed one is made of the specimens
  // ticked "Update Diagnosis", so one with none ticked has nothing to report
  // (the server refuses it too). Throws so the caller doesn't mark it saved.
  const refuseIfNoSpecimenTicked = () => {
    const specimens = surgicalCase?.specimens ?? [];
    if (!hasOriginalSigned || specimens.length === 0) return;
    const noneTicked = specimens.every(
      (spec) => form.getFieldValue(["diagnoses", spec.id, "is_active"]) === false,
    );
    if (noneTicked) {
      message.warning({
        content: "Tick Update Diagnosis on at least one specimen before saving the new report.",
        key: "save-draft",
      });
      throw new Error("No specimen ticked Update Diagnosis");
    }
  };

  // --- 1. สำหรับกดปุ่ม Individual ---
  const handleSaveAsIndividualDraft = async (): Promise<SaveOutcome | undefined> => {
    if (!surgicalCase?.id || !surgicalCase.specimens) return;
    refuseIfNoSpecimenTicked();

    // เช็คว่าปัจจุบันเป็นโหมดรวม (Integrated/Clean) หรือไม่
    const isCurrentlyCombined =
      diagnosisMode === "integrated" || diagnosisMode === "clean";

    // และเช็คว่ามี Draft ของโหมดรวมค้างอยู่ในระบบจริงไหม
    const hasCaseLevelDraft = allDiagnoses.some(
      (d) => d.diagnosis_level === "CASE" && d.status === "draft",
    );

    if (isCurrentlyCombined && hasCaseLevelDraft) {
      await confirmOrCancelSave({
        title: "สลับเป็นโหมดลงผลแยกชิ้น (Individual Mode)",
        content:
          "ระบบจะใช้ข้อมูลจากช่องแยกชิ้นเนื้อ และหยุดแสดงผลคำวินิจฉัยรวมเดิม ยืนยันหรือไม่?",
        okText: "ยืนยัน",
        cancelText: "ยกเลิก",
      });
    }
    return executeBulkSave("individual");
  };

  // Resolves on OK. Cancel rejects like any other save that didn't happen, so
  // the page doesn't call the text saved.
  const confirmOrCancelSave = (config: Parameters<typeof Modal.confirm>[0]) =>
    new Promise<void>((resolve, reject) => {
      Modal.confirm({
        ...config,
        onOk: () => resolve(),
        onCancel: () => reject(new Error("Save cancelled")),
      });
    });

  // --- 2. สำหรับกดปุ่ม Integrated ---
  const handleSaveAsIntegratedDraft = async (): Promise<SaveOutcome | undefined> => {
    if (!surgicalCase?.id || !surgicalCase.specimens) return;
    return executeBulkSave("integrated");
  };

  const handleSaveAsCleanDraft = async (): Promise<SaveOutcome | undefined> => {
    if (!surgicalCase?.id || !surgicalCase.specimens) return;
    // ถ้าเดิมเป็น Individual แล้วจะสลับมา Clean อาจจะเพิ่ม Modal ถามแบบเดียวกันได้
    // แต่ถ้ากด Save ในโหมดเดิมอยู่แล้ว ให้ Execute ได้เลย
    return executeBulkSave("clean");
  };

  // --- 3. ฟังก์ชันกลาง (หัวใจหลัก) ---
  const executeBulkSave = async (mode: DiagnosisMode): Promise<SaveOutcome> => {
    // 1. เช็คว่ามีข้อมูล "ข้ามโหมด" ค้างอยู่หรือไม่
    const hasCaseData = form.getFieldValue("case_diagnosis_text");
    const hasSpecimenData = Object.values(
      form.getFieldValue("diagnoses") || {},
    ).some((d: SurgicalDiagnosis | undefined) => !!d?.diagnosis?.trim());

    // 2. ถ้าจะเซฟโหมด Individual แต่มีข้อมูล Case level อยู่
    if (mode === "individual" && hasCaseData && hasCaseData !== "<p></p>") {
      await confirmOrCancelSave({
        title: "Confirm Switch to Individual",
        content:
          "You have saved diagnosis text in Integrated/Clean mode. Saving as Individual will clear that text. Continue?",
      });
    }

    // 3. ถ้าจะเซฟโหมด Integrated/Clean แต่มีข้อมูล Individual รายชิ้นอยู่
    if ((mode === "integrated" || mode === "clean") && hasSpecimenData) {
      await confirmOrCancelSave({
        title: "Confirm Switch to Combined Mode",
        content:
          "You have saved diagnosis text in Individual mode. Saving as Combined will clear that text. Continue?",
      });
    }

    // 4. ถ้าไม่มีข้อมูลข้ามโหมด หรือกดยืนยันแล้ว ให้เซฟตามปกติ
    return proceedWithSave(mode);
  };

  // Posts the form as a draft. When a colleague has saved the case since this
  // page loaded it, the pathologist decides whose text stays.
  const postDraft = async (mode: DiagnosisMode): Promise<SaveOutcome> => {
    for (;;) {
      try {
        const payload = prepareBulkSavePayload({
          form,
          surgicalCase,
          diagnosisMode: mode,
          user,
          baseDiagnosisId: loadedVersion.current,
          baseGross: { ...loadedGross.current },
        });
        const saved = await SurgicalDiagnosisService.bulkSaveDraft(payload);
        loadedVersion.current = saved?.latest_diagnosis_id ?? loadedVersion.current;
        Object.assign(loadedGross.current, payload.gross_descriptions);
        setNewerVersionExists(false);
        return "saved";
      } catch (error: any) {
        if (error?.response?.status !== 412) throw error;
        setNewerVersionExists(true);
        const choice = await askAboutNewerVersion({ canOverwrite: true });
        if (choice === "load" && (await fetchData({ discardEdits: true }))) return "reloaded";
        if (choice !== "overwrite") throw error;
        const [diagnoses, caseNow] = await Promise.all([
          SurgicalDiagnosisService.getDiagnosesByCase(Number(caseId)),
          SurgicalCaseService.getCaseById(Number(caseId)),
        ]);
        loadedVersion.current = newestDiagnosisId(diagnoses);
        followGross(caseNow.specimens);
        // What is still different was edited here, and replaces theirs.
        caseNow.specimens?.forEach((spec) => {
          loadedGross.current[spec.id] = spec.gross_description || "";
        });
      }
    }
  };

  const sayWhoSignsAgain = (before: { user_id: number; signed_at?: string | null }[]) => {
    const cleared = clearedSignatures(before, form.getFieldValue("global_pathologists"));
    if (cleared.length === 0) return;
    message.warning({
      content: signAgainNotice(cleared, pathologists),
      key: "sign-again",
      duration: SIGN_AGAIN_SECONDS,
    });
  };

  // แยก Logic การเซฟจริงออกมาเป็นฟังก์ชันย่อย
  const proceedWithSave = async (mode: DiagnosisMode): Promise<SaveOutcome> => {
    const formText = () =>
      JSON.stringify(prepareBulkSavePayload({ form, surgicalCase, diagnosisMode: mode, user }));
    setLoading(true);
    try {
      const sent = formText();
      const signersBefore = form.getFieldValue("global_pathologists");
      if ((await postDraft(mode)) === "reloaded") {
        void handlePreviewPDF();
        return "reloaded";
      }

      setDiagnosisMode(mode);
      // Use setFields with touched:false so onValuesChange is NOT fired,
      // preventing the form from becoming dirty again right after save.
      form.setFields([{ name: "diagnosis_mode", value: mode, touched: false }]);

      message.success({ content: `บันทึกร่างแบบ ${mode.toUpperCase()} เรียบร้อยแล้ว`, key: "save-draft", duration: 2 });
      await fetchData({ typedSince: () => formText() !== sent });
      sayWhoSignsAgain(signersBefore);
      // Not waited for: Sign Off goes on as soon as the text is saved.
      void handlePreviewPDF();
      return "saved";
    } catch (error: any) {
      const status = error?.response?.status;
      if (status === 423) {
        message.warning({ content: getErrorDetail(error) ?? "Case is locked.", duration: 6 });
      } else if (status !== 412) {
        // 412: the dialog has explained it.
        message.error({
          content: `บันทึกล้มเหลว: ${getErrorDetail(error) ?? error.message}`,
          duration: 6,
        });
      }
      throw error;
    } finally {
      setLoading(false);
    }
  };

  const handleCompleteWorkflow = async (finalizeData?: {
    stain_quality?: string;
    tissue_quality?: string;
    slide_quality?: string;
    quality_comment?: string;
    has_malignancy?: boolean;
    has_critical?: boolean;
    is_pending?: boolean;
    pending_reason?: string;
  }, successMessage?: string, onReloaded?: () => void) => {
    if (!surgicalCase?.id) return false;
    setLoading(true);

    try {
      // 0. Update main form state with Finalize Data so validation logic doesn't crash on old values
      if (finalizeData) {
        form.setFieldsValue({
          is_pending: finalizeData.is_pending,
          pending_reason: finalizeData.pending_reason,
          stain_quality: finalizeData.stain_quality,
          tissue_quality: finalizeData.tissue_quality,
          slide_quality: finalizeData.slide_quality,
          quality_comment: finalizeData.quality_comment,
        });
      }

      // 1. ดึงข้อมูลล่าสุดทั้งหมดที่หมอพิมพ์ค้างไว้ใน Form
      await form.validateFields();

      // 2. เตรียม Payload
      const payload = prepareBulkSavePayload({
        form,
        surgicalCase,
        diagnosisMode,
        user, // 🚩 อย่าลืมส่ง user เข้าไปด้วย (ถ้าใน Interface ใหม่ต้องการใช้หา default pathologist)
        baseDiagnosisId: loadedVersion.current,
        baseGross: { ...loadedGross.current },
        finalizeData,
      });

      // 3. ยิง API "One-Stop Service"
      await SurgicalReportService.finalizeAndSnapshot(
        Number(surgicalCase.id),
        payload,
      );

      message.success(successMessage ?? "Report signed off successfully");

      // 4. Clean up & Update UI
      await fetchData();
      await handlePreviewPDF(); // แสดง PDF ล่าสุด

      return true;
    } catch (error: any) {
      // กรณี Form validate ไม่ผ่าน (ลืมกรอกช่องแดง)
      if (error.errorFields) {
        message.error("กรุณากรอกข้อมูลที่จำเป็นให้ครบถ้วน");
      } else if (error.response?.status === 412) {
        setNewerVersionExists(true);
        if ((await askAboutNewerVersion({ canOverwrite: false })) === "load") {
          await fetchData({ discardEdits: true });
          onReloaded?.();
        }
      } else if (isStepUpRefusal(error)) {
        // The prompt was put up and closed (see StepUpGate) — the detail here
        // is the server's marker, not something to show a pathologist.
        message.info("ยกเลิกการปิดเคส — ยังไม่ได้ยืนยันตัวตน");
      } else if (!error.__stepUpHandled) {
        // Anything the interceptor has not already explained. Guarded because
        // the auth markers arrive in `detail` and must not be echoed as text.
        message.error(
          error.response?.data?.detail || "เกิดข้อผิดพลาดในการปิดเคส",
        );
      }
      return false;
    } finally {
      setLoading(false);
    }
  };

  const handlePreviewPDF = async () => {
    try {
      setGeneratingPdf(true);
      // ส่งแค่ caseId ไปก้อนเดียวจบ
      // Backend จะไป Query หาเองว่าเคสนี้ล่าสุดคือ Integrated (CASE) หรือ Individual (SPECIMEN)
      const blob = await SurgicalReportService.previewReportPdf(Number(caseId));

      const url = URL.createObjectURL(blob);
      setPdfUrl(url);
    } catch (error) {
      message.error("ไม่สามารถสร้างตัวอย่างรายงานได้");
    } finally {
      setGeneratingPdf(false);
    }
  };

  const diagnosesWatch = Form.useWatch("diagnoses", form);

  const isAwaitingApproval =
    surgicalCase?.reports?.some(
      (report: SurgicalReport) =>
        report.status === "pending" || report.status === "pending_approval",
    ) ?? false;

  const isLocked = (() => {
    // 1. ถ้ากำลังรออนุมัติ (Pending Approval) ล็อคแน่นอน
    if (isAwaitingApproval) return true;

    // 2. เช็คว่า "มีร่าง (Draft) ค้างอยู่หรือไม่" ไม่ว่าจะเป็นระดับชิ้น (Individual) หรือระดับเคส (Integrated)
    const hasDraft = allDiagnoses.some((d) => d.status === "draft");

    // 3. เช็คว่าเคสนี้ "เซ็นชื่อครบจบงานไปแล้วหรือยัง"
    // ถ้า Case Status เป็น 'signed' และไม่มี draft ใหม่เปิดขึ้นมา (เช่น กำลังจะทำ Addendum) ให้ล็อค
    if (surgicalCase?.status === "signed out" && !hasDraft) {
      return true;
    }

    // 4. ถ้ามี Draft ค้างอยู่ (ไม่ว่าจะเพิ่งสร้างใหม่หรือค้างไว้) -> ปลดล็อค (return false)
    if (hasDraft) return false;

    // 5. Default: ถ้ายังไม่เคยเซ็นเลย (Initial) -> ปลดล็อค
    return false;
  })();

  // Images live outside the form, so on a signed-out case nothing tells the
  // server an addendum is open until a draft row exists — and until then it
  // answers every image change with 423. Saving the form once as a draft, as
  // the Save button would, creates that row. The promise is shared so a second
  // image action made while it runs waits for this save instead of starting one.
  const addendumDraftSave = useRef<Promise<boolean> | null>(null);

  const ensureAddendumDraft = (): Promise<boolean> => {
    if (!surgicalCase || !needsAddendumDraft(surgicalCase.status, isAwaitingApproval, allDiagnoses)) {
      return Promise.resolve(true);
    }
    addendumDraftSave.current ??= (async () => {
      try {
        if ((await postDraft(diagnosisMode)) === "reloaded") return false;
        message.success({ content: "บันทึกร่าง Addendum แล้ว", key: "save-draft", duration: 2 });
        await fetchData();
        return true;
      } catch (error) {
        const detail = getErrorDetail(error);
        message.error(
          `บันทึกร่าง Addendum ไม่สำเร็จ จึงยังแก้ไขไม่ได้${detail ? `: ${detail}` : ""}`,
        );
        return false;
      } finally {
        addendumDraftSave.current = null;
      }
    })();
    return addendumDraftSave.current;
  };

  return {
    loading,
    pdfUrl,
    generatingPdf,
    surgicalCase,
    allDiagnoses, // เปลี่ยนชื่อเพื่อให้สอดคล้อง
    currentDiagnosis,
    pathologists,
    viewMode,
    isLocked,
    isAwaitingApproval,
    newerVersionExists,
    isFirstEntry,
    hasOriginalSigned,
    settings,
    diagnosisMode,
    setDiagnosisMode,
    setSurgicalCase,
    setViewMode,
    handleSelectDiagnosis,
    handleSaveAsIndividualDraft,
    handleSaveAsIntegratedDraft,
    handleSaveAsCleanDraft,
    handlePreviewPDF,
    refresh,
    discardEdits,
    handleCompleteWorkflow,
    ensureAddendumDraft,
  };
};
