import { useState, useEffect, useCallback, useMemo } from "react";
import { message } from "antd";
import type { FormInstance } from "antd";
import NongyneCaseImageService, {
  NongyneCaseImage,
} from "../../../services/nongyneCaseImageService";
import NongyneDiagnosisService from "../../../services/nongyneDiagnosisService";
import NongyneCytologyCaseService from "../../../services/nongyneCytoCaseService";
import NongyneReportService from "../../../services/nongyneReportService";
import UserService from "../../../services/userService";
import type { User } from "../../../types/user";
import type { NongyneCytologyCase } from "../../../types/nongyne";
import type {
  NongyneDiagnosisResponse,
  NongyneDiagnosisUpdate,
} from "../../../types/nongyneDiagnosis";
import logger from "../../../utils/logger";
import { getErrorDetail } from "../../../utils/errorHandler";
import { isStepUpRefusal } from "../../../components/auth/StepUpModal";
import {
  SIGN_AGAIN_SECONDS,
  clearedSignatures,
  signAgainNotice,
} from "../../../utils/clearedSignatures";

/**
 * Form values for the page's single antd <Form>: the case-level fields
 * (saved via NongyneCytologyCaseService.update) plus everything
 * NongyneDiagnosisUpdate covers (saved via NongyneDiagnosisService) — the
 * form mixes both onto one <Form>, so onFinish/handlePreviewPdf/saveDraft
 * all receive the union.
 */
export type NongyneOnFinishValues = NongyneDiagnosisUpdate & {
  clinical_history?: string | null;
  specimen_type?: string;
  collection_site?: string | null;
  received_volume_ml?: string | null;
  has_malignancy?: boolean;
  has_critical?: boolean;
};

/**
 * Case-scoped data lifecycle for the Nongyne diagnosis/sign-out page —
 * mirrors GyneCytoDiagnosis/hooks/useGyneDiagnosisData.ts's split (hook =
 * what does this case currently look like, component = what is the user
 * doing to it right now), not its exact shape: Nongyne has no diagnosis
 * category/adequacy/quality taxonomy, so there's no equivalent of Gyne's
 * categories/adequacyOptions/systemSettings here. Also owns the save-draft
 * and finalize/sign-off business logic (saveDraft, finalize) so both call
 * sites (onFinish, handlePreviewPdf, handleFinalize, handleOutLabConsult in
 * the page) share one persistence path instead of drifting independently.
 */
export function useNongyneDiagnosisData(
  caseId: string | number | undefined,
  form: FormInstance,
) {
  const [caseData, setCaseData] = useState<NongyneCytologyCase | null>(null);
  const [diagnosis, setDiagnosis] = useState<NongyneDiagnosisResponse | null>(null);
  // A new report started on a signed-out case and left unsigned. It is not the
  // case's result, so `diagnosis` stays the one on record until the
  // pathologist continues it.
  const [openAddendum, setOpenAddendum] = useState<NongyneDiagnosisResponse | null>(null);
  const [images, setImages] = useState<NongyneCaseImage[]>([]);
  const [descMap, setDescMap] = useState<Record<number, string>>({});
  const [allUsers, setAllUsers] = useState<User[]>([]);
  const [currentUser, setCurrentUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [activeReportId, setActiveReportId] = useState<number | null>(null);
  // Until the case and its diagnosis have both been read, the form is empty:
  // saving it would blank the case and start a second diagnosis. The page shows
  // no form before that.
  const [caseRead, setCaseRead] = useState(false);
  const [diagnosisRead, setDiagnosisRead] = useState(false);
  const [readFailed, setReadFailed] = useState(false);
  const loadFailed = readFailed && !(caseRead && diagnosisRead);

  const fetchImages = useCallback(() => {
    if (!caseId) return;
    NongyneCaseImageService.getImages(Number(caseId))
      .then((imgs) => {
        setImages(imgs);
        setDescMap(
          Object.fromEntries(imgs.map((i) => [i.id, i.description ?? ""])),
        );
      })
      .catch((e) => logger.error(e));
  }, [caseId]);

  const saveDesc = useCallback(
    async (imgId: number) => {
      await NongyneCaseImageService.update(imgId, {
        description: descMap[imgId] ?? "",
      });
    },
    [descMap],
  );

  // Bare re-fetch — deliberately does NOT touch the form. Also used as
  // ConsultPdfPanel's onRefresh; filling the form here would silently
  // overwrite in-progress, unsaved clinical_history/specimen_type edits
  // whenever a consult PDF is uploaded/deleted (this page's Form mixes
  // case-level and diagnosis-level fields in one <Form>, unlike Gyne's).
  const fetchCaseData = useCallback(() => {
    if (!caseId) return;
    NongyneCytologyCaseService.getById(Number(caseId))
      .then(setCaseData)
      .catch((e) => logger.error(e));
  }, [caseId]);

  /** `continueAddendum`: the page is writing the open new report, so that is
   * the entry to load; otherwise the one on record. */
  const fetchDiagnosis = useCallback(
    async (skipFormFill = false, continueAddendum = false) => {
      if (!caseId) {
        setLoading(false);
        return;
      }
      try {
        setLoading(true);
        const data = await NongyneDiagnosisService.getByCaseId(Number(caseId));
        if (data?.length > 0) {
          // Newest first.
          const open = data.find((d) => d.is_open_addendum) ?? null;
          const shown =
            (continueAddendum && open) || data.find((d) => !d.is_open_addendum) || data[0];
          setOpenAddendum(open);
          setDiagnosis(shown);
          if (!skipFormFill) form.setFieldsValue(shown);
        } else {
          setOpenAddendum(null);
          setDiagnosis(null);
        }
        setDiagnosisRead(true);
      } catch {
        setReadFailed(true);
        message.error("Failed to load diagnosis data.");
      } finally {
        setLoading(false);
      }
    },
    [caseId, form],
  );

  // Case + all users + current user, loaded together, plus filling the
  // case-level form fields. Disclosed, deliberate: UserService.getUsers()
  // stays unfiltered here (fetches every user), not narrowed to
  // pathologist/cytotechnologist roles the way Gyne's hook does — no
  // motivation to change that behavior as part of this extraction.
  const loadCase = useCallback(() => {
    if (!caseId) return;
    Promise.all([
      NongyneCytologyCaseService.getById(Number(caseId)),
      UserService.getUsers(),
      UserService.getCurrentUser(),
    ])
      .then(([caseRes, users, me]) => {
        setCaseData(caseRes);
        setAllUsers(users);
        setCurrentUser(me);
        form.setFieldsValue({
          clinical_history: caseRes.clinical_history,
          specimen_type: caseRes.specimen_type,
          collection_site: caseRes.collection_site,
          received_volume_ml: caseRes.received_volume_ml,
          has_malignancy: caseRes.has_malignancy ?? false,
          has_critical: caseRes.has_critical ?? false,
        });
        setCaseRead(true);
      })
      .catch((e) => {
        logger.error(e);
        setReadFailed(true);
      });
  }, [caseId, form]);

  useEffect(() => {
    loadCase();
  }, [loadCase]);

  useEffect(() => {
    fetchImages();
  }, [fetchImages]);

  useEffect(() => {
    fetchDiagnosis();
  }, [fetchDiagnosis]);

  /** Reads again whatever could not be read when the page opened. */
  const retryLoad = useCallback(() => {
    setReadFailed(false);
    if (!caseRead) loadCase();
    if (!diagnosisRead) fetchDiagnosis();
  }, [caseRead, diagnosisRead, loadCase, fetchDiagnosis]);

  // Fixed: dependency array now includes caseData?.status (matching Gyne's
  // already-correct equivalent) — was [caseId] only, so activeReportId
  // (gates the Request Consult UI) never refreshed after a sign-off
  // updated caseData.status within the same mount.
  useEffect(() => {
    if (!caseId) return;
    NongyneReportService.getReportsByCase(Number(caseId))
      .then((reports) => {
        const active = reports.find((r) =>
          ["pending_approval", "published"].includes(r.status),
        );
        setActiveReportId(active?.id ?? null);
      })
      .catch((e) => logger.error(e));
  }, [caseId, caseData?.status]);

  // Only ever used when the diagnosis carries no signers at all — i.e. the
  // cytotechnologist never signed off, because handing the case to a
  // pathologist is what records their signature and that writes a signers
  // array. So seeding a cytotechnologist row here can only ever produce an
  // unsigned one, and case.cytotechnologist_id is set merely by saving a
  // draft, not by signing. That row then blocked the whole sign-out under
  // "Require All Signatures (Non-Gyne)" and was a name on the report nobody
  // had put there. A screener who did sign off arrives via the diagnosis
  // instead, signature and all.
  const defaultSigners = useMemo(() => {
    const signers: {
      user_id: number;
      role: string;
      signed_at: string | null;
    }[] = [];
    const pathoId = caseData?.pathologist?.id || caseData?.pathologist_id;
    if (pathoId)
      signers.push({ user_id: pathoId, role: "primary", signed_at: null });
    return signers;
  }, [caseData]);

  // Shared persistence primitive for the page's Save Draft and Preview PDF
  // actions: splits case-level fields from diagnosis-level fields, creates
  // or updates the diagnosis (with the addendum diagnosis_order/entry_type
  // branch), then updates the case. No try/catch/message here — each
  // caller keeps its own, so its existing success/error UX is unaffected.
  const saveDraft = useCallback(
    async (
      values: NongyneOnFinishValues,
      opts: { isAddendumMode: boolean; prevDiagnosis: NongyneDiagnosisResponse | null },
    ) => {
      const {
        clinical_history,
        specimen_type,
        collection_site,
        received_volume_ml,
        has_malignancy,
        has_critical,
        signers,
        ...diagnosisValues
      } = values;

      // The diagnosis goes first. If the server refuses it (someone else saved
      // this case after the page was opened), the case keeps their fields too.
      //
      // An addendum is one new entry, not one per save: the first save (Save
      // Draft, Preview PDF or Sign-off, whichever comes first) creates it and
      // the later ones write to that draft. Only a signed entry is never
      // written over while addending.
      const isCreate =
        !diagnosis || (opts.isAddendumMode && diagnosis.status !== "draft");
      if (!isCreate) {
        const saved = await NongyneDiagnosisService.update(diagnosis.id, {
          ...diagnosisValues,
          signers,
        });
        // The server takes signatures off when the text they were given to
        // changes: say whose, and stop listing them as signed.
        const cleared = clearedSignatures(diagnosis.signers, saved?.signers);
        if (cleared.length > 0) {
          setDiagnosis(saved);
          form.setFieldValue("signers", saved.signers);
          message.warning({
            content: signAgainNotice(cleared, allUsers),
            key: "sign-again",
            duration: SIGN_AGAIN_SECONDS,
          });
        }
      } else {
        // Kept here as well as by the caller's refetch: Preview PDF doesn't
        // refetch, and the next save would create the entry a second time.
        const created = await NongyneDiagnosisService.create({
          ...diagnosisValues,
          case_id: Number(caseId),
          ...(opts.isAddendumMode && opts.prevDiagnosis
            ? {
                diagnosis_order: (opts.prevDiagnosis.diagnosis_order ?? 1) + 1,
                entry_type: "Addendum",
              }
            : { signers }),
        });
        if (created) setDiagnosis(created);
      }

      await NongyneCytologyCaseService.update(Number(caseId), {
        clinical_history: clinical_history ?? null,
        specimen_type,
        collection_site: collection_site ?? null,
        received_volume_ml: received_volume_ml ?? null,
        has_malignancy: has_malignancy ?? false,
        has_critical: has_critical ?? false,
      });
      setCaseData((prev) =>
        prev
          ? {
              ...prev,
              clinical_history,
              specimen_type,
              collection_site,
              received_volume_ml,
              has_malignancy,
              has_critical,
            }
          : prev,
      );
      return { isCreate };
    },
    [allUsers, caseId, diagnosis, form],
  );

  // Sign-off: stamps the current user's signer entry, persists slide/stain
  // quality + clinical history, marks the diagnosis signed, and publishes
  // the report (handling the pending/out-lab branches). Returns
  // true/false rather than navigating — the page still owns "go back after
  // a short delay" since that's a UI-navigation concern, not business logic.
  const finalize = useCallback(
    async (
      currentUserId: number | undefined,
      slideQuality: string | null,
      stainQuality: string | null,
      qualityComment: string | null,
      isCasePending: boolean,
      pendingReason: string,
      outLab?: { reason: string },
    ) => {
      if (!diagnosis || !caseId) return false;
      try {
        setSubmitting(true);
        const clinical_history = form.getFieldValue("clinical_history");
        const now = new Date().toISOString();

        const rawSigners: {
          user_id: number;
          role: string;
          signed_at: string | null;
        }[] = form.getFieldValue("signers") || [];
        const updatedSigners = rawSigners.map((s) =>
          Number(s.user_id) === Number(currentUserId)
            ? { ...s, signed_at: now }
            : s,
        );
        form.setFieldValue("signers", updatedSigners);

        await NongyneCytologyCaseService.update(Number(caseId), {
          clinical_history: clinical_history ?? null,
          slide_quality: slideQuality ?? undefined,
          stain_quality: stainQuality ?? undefined,
          quality_comment: qualityComment?.trim() || undefined,
        });
        setCaseData((prev) =>
          prev
            ? {
                ...prev,
                clinical_history: clinical_history ?? null,
                slide_quality: slideQuality ?? undefined,
                stain_quality: stainQuality ?? undefined,
                quality_comment: qualityComment?.trim() || undefined,
              }
            : prev,
        );

        await NongyneDiagnosisService.update(diagnosis.id, { status: "signed" });

        const publishedReport = (await NongyneReportService.publishReport(
          Number(caseId),
          updatedSigners,
          isCasePending,
          isCasePending ? pendingReason : undefined,
          outLab ? true : undefined,
          outLab?.reason,
        )) as { id: number; status: string };

        if (outLab) {
          message.success("Report signed off — flagged for Out-Lab Consult");
        } else if (publishedReport.status === "published") {
          message.success("Report finalized and published.");
        } else {
          message.success("Report submitted for approval.");
        }

        await fetchDiagnosis();
        return true;
      } catch (err) {
        if (isStepUpRefusal(err)) {
          // The prompt was put up and closed (see StepUpGate).
          message.info("Sign-off cancelled — identity was not confirmed.");
        } else {
          logger.error(err);
          // e.g. 409 naming whose signature "Require All Signatures" is still
          // waiting on — the server is the gate, so show its reason.
          message.error(getErrorDetail(err) ?? "Failed to finalize report.");
        }
        return false;
      } finally {
        setSubmitting(false);
      }
    },
    [diagnosis, caseId, form, fetchDiagnosis],
  );

  return {
    caseData,
    setCaseData,
    diagnosis,
    setDiagnosis,
    openAddendum,
    images,
    descMap,
    setDescMap,
    allUsers,
    currentUser,
    loading: loading || (!!caseId && !loadFailed && !(caseRead && diagnosisRead)),
    setLoading,
    loadFailed,
    retryLoad,
    submitting,
    setSubmitting,
    activeReportId,
    defaultSigners,
    fetchDiagnosis,
    fetchCaseData,
    fetchImages,
    saveDesc,
    saveDraft,
    finalize,
  };
}
