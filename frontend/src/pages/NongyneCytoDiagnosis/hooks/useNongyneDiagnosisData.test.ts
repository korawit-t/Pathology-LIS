import { renderHook, waitFor, act } from "@testing-library/react";
import { message } from "antd";
import { useNongyneDiagnosisData } from "./useNongyneDiagnosisData";
import NongyneCaseImageService from "../../../services/nongyneCaseImageService";
import NongyneDiagnosisService from "../../../services/nongyneDiagnosisService";
import NongyneCytologyCaseService from "../../../services/nongyneCytoCaseService";
import NongyneReportService from "../../../services/nongyneReportService";
import UserService from "../../../services/userService";
import type { FormInstance } from "antd";

vi.mock("../../../services/nongyneCaseImageService", () => ({
  default: { getImages: vi.fn(), update: vi.fn() },
}));
vi.mock("../../../services/nongyneDiagnosisService", () => ({
  default: { getByCaseId: vi.fn(), update: vi.fn(), create: vi.fn() },
}));
vi.mock("../../../services/nongyneCytoCaseService", () => ({
  default: { getById: vi.fn(), update: vi.fn() },
}));
vi.mock("../../../services/nongyneReportService", () => ({
  default: { getReportsByCase: vi.fn(), publishReport: vi.fn() },
}));
vi.mock("../../../services/userService", () => ({
  default: { getUsers: vi.fn(), getCurrentUser: vi.fn() },
}));
vi.mock("antd", async () => {
  const actual = await vi.importActual<typeof import("antd")>("antd");
  return { ...actual, message: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() } };
});

const makeForm = (fieldValues: Record<string, unknown> = {}) =>
  ({
    setFieldsValue: vi.fn(),
    getFieldValue: vi.fn((name: string) => fieldValues[name]),
    setFieldValue: vi.fn(),
  }) as unknown as FormInstance;

const makeCaseData = (overrides: Record<string, unknown> = {}) => ({
  id: 400,
  accession_no: "N26-00001",
  status: "registered",
  clinical_history: "Some history",
  specimen_type: "Fluid",
  collection_site: "Ascitic fluid",
  received_volume_ml: "50",
  has_malignancy: false,
  has_critical: false,
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  (NongyneCytologyCaseService.getById as ReturnType<typeof vi.fn>).mockResolvedValue(makeCaseData());
  (UserService.getUsers as ReturnType<typeof vi.fn>).mockResolvedValue([]);
  (UserService.getCurrentUser as ReturnType<typeof vi.fn>).mockResolvedValue({ id: 1 });
  (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockResolvedValue([]);
  (NongyneCaseImageService.getImages as ReturnType<typeof vi.fn>).mockResolvedValue([]);
  (NongyneReportService.getReportsByCase as ReturnType<typeof vi.fn>).mockResolvedValue([]);
});

describe("useNongyneDiagnosisData", () => {
  it("does nothing and stays loading:false when caseId is undefined", async () => {
    const form = makeForm();
    const { result } = renderHook(() => useNongyneDiagnosisData(undefined, form));

    expect(result.current.loading).toBe(false);
    expect(NongyneCytologyCaseService.getById).not.toHaveBeenCalled();
    expect(NongyneDiagnosisService.getByCaseId).not.toHaveBeenCalled();
  });

  it("loads case data + users + current user together and fills the case-level form fields", async () => {
    const form = makeForm();
    renderHook(() => useNongyneDiagnosisData("400", form));

    await waitFor(() =>
      expect(form.setFieldsValue).toHaveBeenCalledWith(
        expect.objectContaining({
          clinical_history: "Some history",
          specimen_type: "Fluid",
          collection_site: "Ascitic fluid",
          received_volume_ml: "50",
          has_malignancy: false,
          has_critical: false,
        }),
      ),
    );
  });

  it("loads diagnosis and fills the form when one exists", async () => {
    const diag = { id: 900, case_id: 400, status: "draft", diagnosis_order: 1, entry_type: "Initial" };
    (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockResolvedValue([diag]);
    const form = makeForm();
    const { result } = renderHook(() => useNongyneDiagnosisData("400", form));

    await waitFor(() => expect(result.current.diagnosis).toEqual(diag));
    expect(form.setFieldsValue).toHaveBeenCalledWith(diag);
  });

  it("leaves diagnosis null without filling the form when none exists", async () => {
    const form = makeForm();
    const { result } = renderHook(() => useNongyneDiagnosisData("400", form));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.diagnosis).toBeNull();
  });

  it("fetchDiagnosis(true) updates diagnosis without filling the form", async () => {
    const diag = { id: 901, case_id: 400, status: "draft", diagnosis_order: 2, entry_type: "Addendum" };
    (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockResolvedValue([diag]);
    const form = makeForm();
    const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
    await waitFor(() => expect(result.current.loading).toBe(false));
    form.setFieldsValue = vi.fn();

    await act(async () => {
      await result.current.fetchDiagnosis(true);
    });

    expect(result.current.diagnosis).toEqual(diag);
    expect(form.setFieldsValue).not.toHaveBeenCalled();
  });

  describe("a new report left unsigned on a signed-out case", () => {
    const onRecord = { id: 900, status: "signed", diagnosis_order: 1, diagnosis: "Benign" };
    const open = {
      id: 901, status: "draft", diagnosis_order: 2, diagnosis: "Draft words", is_open_addendum: true,
    };
    beforeEach(() => {
      // Newest first, as the server sends them.
      (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockResolvedValue([open, onRecord]);
    });

    it("is not loaded as the case's result", async () => {
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));

      await waitFor(() => expect(result.current.diagnosis).toEqual(onRecord));
      expect(result.current.openAddendum).toEqual(open);
      expect(form.setFieldsValue).toHaveBeenCalledWith(onRecord);
      expect(form.setFieldsValue).not.toHaveBeenCalledWith(open);
    });

    it("is the entry loaded while the page is writing it", async () => {
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.loading).toBe(false));

      await act(async () => {
        await result.current.fetchDiagnosis(true, true);
      });

      expect(result.current.diagnosis).toEqual(open);
    });
  });

  it("shows an error message when loading diagnosis fails", async () => {
    (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockRejectedValue(new Error("boom"));
    const form = makeForm();
    renderHook(() => useNongyneDiagnosisData("400", form));

    await waitFor(() => expect(message.error).toHaveBeenCalledWith("Failed to load diagnosis data."));
  });

  describe("until the case and its diagnosis have both been read", () => {
    const diag = { id: 900, case_id: 400, status: "draft", diagnosis_order: 1, entry_type: "Original" };
    const getCase = NongyneCytologyCaseService.getById as ReturnType<typeof vi.fn>;
    const getDiagnoses = NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>;

    beforeEach(() => {
      getDiagnoses.mockResolvedValue([diag]);
    });

    it("keeps loading while only the diagnosis has been read", async () => {
      getCase.mockReturnValue(new Promise(() => {}));
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));

      await waitFor(() => expect(result.current.diagnosis).toEqual(diag));

      expect(result.current.loading).toBe(true);
      expect(result.current.loadFailed).toBe(false);
    });

    it("says that the case could not be read, and reads it again on request", async () => {
      getCase.mockRejectedValueOnce(new Error("network"));
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.loadFailed).toBe(true));
      expect(result.current.loading).toBe(false);

      act(() => result.current.retryLoad());

      await waitFor(() => expect(result.current.caseData).toEqual(makeCaseData()));
      expect(result.current.loadFailed).toBe(false);
      expect(result.current.loading).toBe(false);
      expect(form.setFieldsValue).toHaveBeenCalledWith(
        expect.objectContaining({ clinical_history: "Some history" }),
      );
      // The diagnosis had been read: it is not asked for again.
      expect(getDiagnoses).toHaveBeenCalledTimes(1);
    });

    it("does the same for the diagnosis", async () => {
      getDiagnoses.mockReset().mockRejectedValueOnce(new Error("network")).mockResolvedValue([diag]);
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.loadFailed).toBe(true));

      act(() => result.current.retryLoad());

      await waitFor(() => expect(result.current.diagnosis).toEqual(diag));
      expect(result.current.loadFailed).toBe(false);
      expect(form.setFieldsValue).toHaveBeenCalledWith(diag);
      expect(getCase).toHaveBeenCalledTimes(1);
    });

    it("leaves an open page alone when a later refetch fails", async () => {
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.loading).toBe(false));
      getDiagnoses.mockRejectedValue(new Error("network"));

      await act(async () => {
        await result.current.fetchDiagnosis();
      });

      expect(result.current.loadFailed).toBe(false);
      expect(result.current.loading).toBe(false);
      expect(result.current.diagnosis).toEqual(diag);
    });
  });

  it("builds descMap from image descriptions, falling back to empty string", async () => {
    (NongyneCaseImageService.getImages as ReturnType<typeof vi.fn>).mockResolvedValue([
      { id: 1, description: "lesion" },
      { id: 2, description: null },
    ]);
    const form = makeForm();
    const { result } = renderHook(() => useNongyneDiagnosisData("400", form));

    await waitFor(() => expect(result.current.images).toHaveLength(2));
    expect(result.current.descMap).toEqual({ 1: "lesion", 2: "" });
  });

  it("saveDesc sends the current descMap entry for the given image", async () => {
    (NongyneCaseImageService.getImages as ReturnType<typeof vi.fn>).mockResolvedValue([
      { id: 1, description: "old" },
    ]);
    const form = makeForm();
    const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
    await waitFor(() => expect(result.current.descMap).toEqual({ 1: "old" }));

    await act(async () => {
      await result.current.saveDesc(1);
    });

    expect(NongyneCaseImageService.update).toHaveBeenCalledWith(1, { description: "old" });
  });

  it("fetchCaseData updates caseData without re-filling the form (ConsultPdfPanel onRefresh path)", async () => {
    const form = makeForm();
    const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
    await waitFor(() => expect(result.current.caseData).not.toBeNull());
    form.setFieldsValue = vi.fn();
    (NongyneCytologyCaseService.getById as ReturnType<typeof vi.fn>).mockResolvedValue(
      makeCaseData({ clinical_history: "Updated" }),
    );

    await act(async () => {
      result.current.fetchCaseData();
      await Promise.resolve();
    });

    await waitFor(() =>
      expect(result.current.caseData).toEqual(expect.objectContaining({ clinical_history: "Updated" })),
    );
    expect(form.setFieldsValue).not.toHaveBeenCalled();
  });

  it("activeReportId picks the first pending_approval/published report", async () => {
    (NongyneReportService.getReportsByCase as ReturnType<typeof vi.fn>).mockResolvedValue([
      { id: 1, status: "draft" },
      { id: 2, status: "pending_approval" },
      { id: 3, status: "published" },
    ]);
    const form = makeForm();
    const { result } = renderHook(() => useNongyneDiagnosisData("400", form));

    await waitFor(() => expect(result.current.activeReportId).toBe(2));
  });

  it("re-fetches activeReportId when caseData's status changes (regression: was missing from deps)", async () => {
    const form = makeForm();
    const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
    // Mount alone already fires this effect twice (once for the initial
    // caseData:null -> {status:"registered"} transition, since caseData?.status
    // is itself a dep) — let that fully settle before capturing a baseline,
    // rather than assuming a specific small absolute count.
    await waitFor(() => expect(result.current.caseData?.status).toBe("registered"));
    const callsBeforeStatusChange = (NongyneReportService.getReportsByCase as ReturnType<typeof vi.fn>).mock
      .calls.length;

    (NongyneCytologyCaseService.getById as ReturnType<typeof vi.fn>).mockResolvedValue(
      makeCaseData({ status: "published" }),
    );
    await act(async () => {
      result.current.fetchCaseData();
      await Promise.resolve();
    });

    // The real regression guard: a SECOND status change (registered ->
    // published) triggers the effect again. With the pre-fix [caseId]-only
    // deps, this call would never happen no matter how many times
    // caseData.status changes after mount.
    await waitFor(() =>
      expect(NongyneReportService.getReportsByCase).toHaveBeenCalledTimes(callsBeforeStatusChange + 1),
    );
  });

  it("fetches users unfiltered (locked-in, deliberate divergence from Gyne's role-filtered hook)", async () => {
    const form = makeForm();
    renderHook(() => useNongyneDiagnosisData("400", form));

    await waitFor(() => expect(UserService.getUsers).toHaveBeenCalledWith());
  });

  describe("defaultSigners", () => {
    it("seeds the assigned pathologist only", async () => {
      (NongyneCytologyCaseService.getById as ReturnType<typeof vi.fn>).mockResolvedValue(
        makeCaseData({ pathologist_id: 7, cytotechnologist_id: 9 }),
      );
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));

      await waitFor(() => expect(result.current.caseData).not.toBeNull());

      expect(result.current.defaultSigners).toEqual([
        { user_id: 7, role: "primary", signed_at: null },
      ]);
    });

    it("does not seed an unsigned cytotechnologist row", async () => {
      // cytotechnologist_id is set merely by saving a draft, so seeding it
      // here produced a signatory who had not signed — which blocked the
      // sign-out under require_all_non_gyne_sign and put an unearned name on
      // the report. A screener who did sign off comes in via the diagnosis.
      (NongyneCytologyCaseService.getById as ReturnType<typeof vi.fn>).mockResolvedValue(
        makeCaseData({ cytotechnologist_id: 9 }),
      );
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));

      await waitFor(() => expect(result.current.caseData).not.toBeNull());

      expect(result.current.defaultSigners).toEqual([]);
    });
  });

  describe("saveDraft", () => {
    const values = {
      clinical_history: "Updated history",
      specimen_type: "FNA",
      collection_site: "Thyroid",
      received_volume_ml: "10",
      has_malignancy: true,
      has_critical: false,
      signers: [{ user_id: 1, role: "primary", signed_at: null }],
      diagnosis: "Malignant cells present.",
    };

    it("updates the case and the existing diagnosis when one exists and not in addendum mode", async () => {
      const diag = { id: 900, case_id: 400, status: "draft", diagnosis_order: 1, entry_type: "Initial" };
      (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockResolvedValue([diag]);
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.diagnosis).toEqual(diag));

      let outcome: { isCreate: boolean } | undefined;
      await act(async () => {
        outcome = await result.current.saveDraft(values, { isAddendumMode: false, prevDiagnosis: null });
      });

      expect(outcome).toEqual({ isCreate: false });
      // Regression guard: has_malignancy/has_critical must reach the CASE
      // service (previously only onFinish did this — handlePreviewPdf let
      // them silently fall through into the diagnosis payload instead).
      expect(NongyneCytologyCaseService.update).toHaveBeenCalledWith(
        400,
        expect.objectContaining({ has_malignancy: true, has_critical: false }),
      );
      expect(NongyneDiagnosisService.update).toHaveBeenCalledWith(
        900,
        expect.objectContaining({ diagnosis: "Malignant cells present.", signers: values.signers }),
      );
      expect(NongyneDiagnosisService.create).not.toHaveBeenCalled();
    });

    it("says whose signature came off and stops listing it", async () => {
      const signer = (signed_at: string | null) => [{ user_id: 2, role: "primary", signed_at }];
      const diag = { id: 900, status: "draft", signers: signer("2026-12-26T09:00:00") };
      const after = { ...diag, signers: signer(null) };
      (UserService.getUsers as ReturnType<typeof vi.fn>).mockResolvedValue([
        { id: 2, full_name: "Dr. Beta" },
      ]);
      (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockResolvedValue([diag]);
      (NongyneDiagnosisService.update as ReturnType<typeof vi.fn>).mockResolvedValueOnce(after);
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.allUsers).toHaveLength(1));
      await waitFor(() => expect(result.current.diagnosis).toEqual(diag));

      await act(async () => {
        await result.current.saveDraft(values, { isAddendumMode: false, prevDiagnosis: null });
      });

      expect(message.warning).toHaveBeenCalledWith(
        expect.objectContaining({ content: expect.stringContaining("sign again: Dr. Beta") }),
      );
      expect(form.setFieldValue).toHaveBeenCalledWith("signers", after.signers);
      expect(result.current.diagnosis).toEqual(after);
    });

    it("creates a new diagnosis when none exists yet", async () => {
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.loading).toBe(false));

      let outcome: { isCreate: boolean } | undefined;
      await act(async () => {
        outcome = await result.current.saveDraft(values, { isAddendumMode: false, prevDiagnosis: null });
      });

      expect(outcome).toEqual({ isCreate: true });
      expect(NongyneDiagnosisService.create).toHaveBeenCalledWith(
        expect.objectContaining({
          case_id: 400,
          diagnosis: "Malignant cells present.",
          signers: values.signers,
        }),
      );
    });

    it("leaves the case as it is when the server refuses the diagnosis", async () => {
      // Somebody else saved the first draft after this page was opened.
      (NongyneDiagnosisService.create as ReturnType<typeof vi.fn>).mockRejectedValueOnce(
        new Error("409"),
      );
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.loading).toBe(false));

      await act(async () => {
        await expect(
          result.current.saveDraft(values, { isAddendumMode: false, prevDiagnosis: null }),
        ).rejects.toThrow("409");
      });

      expect(NongyneCytologyCaseService.update).not.toHaveBeenCalled();
      expect(result.current.caseData).toEqual(makeCaseData());
    });

    it("creates an addendum diagnosis with an incremented diagnosis_order when in addendum mode", async () => {
      const diag = {
        id: 900,
        case_id: 400,
        status: "signed",
        diagnosis_order: 1,
        entry_type: "Initial",
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      };
      (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockResolvedValue([diag]);
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.diagnosis).toEqual(diag));

      await act(async () => {
        await result.current.saveDraft(values, { isAddendumMode: true, prevDiagnosis: diag });
      });

      expect(NongyneDiagnosisService.update).not.toHaveBeenCalled();
      expect(NongyneDiagnosisService.create).toHaveBeenCalledWith(
        expect.objectContaining({ case_id: 400, diagnosis_order: 2, entry_type: "Addendum" }),
      );
      // The card still shows who signed the first round; the addendum has its own.
      expect(
        (NongyneDiagnosisService.create as ReturnType<typeof vi.fn>).mock.calls[0][0],
      ).not.toHaveProperty("signers");
    });

    it.each([
      ["the first entry", false],
      ["an addendum", true],
    ])("saves %s once however many times it is saved", async (_, isAddendumMode) => {
      // Preview PDF, Save Draft and Sign-off each save; every one of them used
      // to add another row, and the earlier ones stayed drafts for good.
      const signed = { id: 900, case_id: 400, status: "signed", diagnosis_order: 1, entry_type: "Initial" };
      (NongyneDiagnosisService.create as ReturnType<typeof vi.fn>).mockResolvedValue({
        id: 901,
        case_id: 400,
        status: "draft",
      });
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.loading).toBe(false));
      const opts = { isAddendumMode, prevDiagnosis: isAddendumMode ? (signed as never) : null };

      const creates: boolean[] = [];
      for (let i = 0; i < 3; i += 1) {
        await act(async () => {
          creates.push((await result.current.saveDraft(values, opts)).isCreate);
        });
      }

      expect(creates).toEqual([true, false, false]);
      expect(NongyneDiagnosisService.create).toHaveBeenCalledTimes(1);
      expect(NongyneDiagnosisService.update).toHaveBeenCalledTimes(2);
      expect(NongyneDiagnosisService.update).toHaveBeenCalledWith(
        901,
        expect.objectContaining({ diagnosis: "Malignant cells present." }),
      );
    });
  });

  describe("finalize", () => {
    const diag = { id: 900, case_id: 400, status: "draft", diagnosis_order: 1, entry_type: "Initial" };

    beforeEach(() => {
      (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockResolvedValue([diag]);
      (NongyneReportService.publishReport as ReturnType<typeof vi.fn>).mockResolvedValue({
        id: 1,
        status: "published",
      });
    });

    const setup = async () => {
      const form = makeForm({
        clinical_history: "Final history",
        signers: [
          { user_id: 1, role: "primary", signed_at: null },
          { user_id: 2, role: "cytotechnologist", signed_at: null },
        ],
      });
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.diagnosis).toEqual(diag));
      return { form, result };
    };

    it("returns false and does nothing when there is no diagnosis yet", async () => {
      (NongyneDiagnosisService.getByCaseId as ReturnType<typeof vi.fn>).mockResolvedValue([]);
      const form = makeForm();
      const { result } = renderHook(() => useNongyneDiagnosisData("400", form));
      await waitFor(() => expect(result.current.loading).toBe(false));

      let ok: boolean | undefined;
      await act(async () => {
        ok = await result.current.finalize(1, "good", "good", "", false, "");
      });

      expect(ok).toBe(false);
      expect(NongyneReportService.publishReport).not.toHaveBeenCalled();
    });

    it("stamps only the current user's signer entry and marks the diagnosis signed", async () => {
      const { form, result } = await setup();

      await act(async () => {
        await result.current.finalize(1, "good", "good", "", false, "");
      });

      expect(form.setFieldValue).toHaveBeenCalledWith("signers", [
        { user_id: 1, role: "primary", signed_at: expect.any(String) },
        { user_id: 2, role: "cytotechnologist", signed_at: null },
      ]);
      expect(NongyneDiagnosisService.update).toHaveBeenCalledWith(900, { status: "signed" });
    });

    it("reports 'published' success messaging on the normal finalize path", async () => {
      const { result } = await setup();

      await act(async () => {
        await result.current.finalize(1, "good", "good", "", false, "");
      });

      expect(message.success).toHaveBeenCalledWith("Report finalized and published.");
      expect(NongyneReportService.publishReport).toHaveBeenCalledWith(
        400,
        expect.any(Array),
        false,
        undefined,
        undefined,
        undefined,
      );
    });

    it("reports the out-lab-consult success message and flags the publish call", async () => {
      const { result } = await setup();

      await act(async () => {
        await result.current.finalize(1, "good", "good", "", true, "awaiting", { reason: "Need expert opinion" });
      });

      expect(message.success).toHaveBeenCalledWith("Report signed off — flagged for Out-Lab Consult");
      expect(NongyneReportService.publishReport).toHaveBeenCalledWith(
        400,
        expect.any(Array),
        true,
        "awaiting",
        true,
        "Need expert opinion",
      );
    });

    it("shows an error message and returns false when publishing fails", async () => {
      (NongyneReportService.publishReport as ReturnType<typeof vi.fn>).mockRejectedValue(new Error("boom"));
      const { result } = await setup();

      let ok: boolean | undefined;
      await act(async () => {
        ok = await result.current.finalize(1, "good", "good", "", false, "");
      });

      expect(ok).toBe(false);
      expect(message.error).toHaveBeenCalledWith("Failed to finalize report.");
    });
  });
});
