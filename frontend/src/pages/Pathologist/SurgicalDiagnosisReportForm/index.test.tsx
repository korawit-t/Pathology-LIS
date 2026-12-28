import React from "react";
import { render, screen, fireEvent, act, waitFor, within } from "@testing-library/react";
import { Form, Input, Modal } from "antd";
import SurgicalReportForm from "./index";
import UserService from "../../../services/userService";
import SurgicalCaseService from "../../../services/surgicalCaseService";
import SurgicalReportService from "../../../services/surgicalReportService";
import type { User } from "../../../types/user";
import type { SurgicalCase, SurgicalSpecimen } from "../../../types/surgical";

vi.mock("../../../contexts/ThemeContext", () => ({
  useTheme: () => ({ isDarkMode: false }),
}));

vi.mock("../../../hooks/useAuth", () => ({
  useAuth: () => ({ updateUser: vi.fn() }),
}));

vi.mock("../../../services/microscopicImageService", () => ({
  default: {
    getImagesByCaseId: vi.fn().mockResolvedValue([]),
    updateImage: vi.fn(),
    uploadImage: vi.fn(),
  },
}));
vi.mock("../../../services/userService", () => ({
  default: { updateMyPreferences: vi.fn().mockResolvedValue({}) },
}));
vi.mock("../../../services/surgicalCaseService", () => ({
  default: {
    getConsultPdfBlob: vi.fn(),
    uploadConsultPdf: vi.fn(),
    approveConsultPdf: vi.fn(),
    deleteConsultPdf: vi.fn(),
  },
}));
vi.mock("../../../services/surgicalReportService", () => ({
  default: {
    getReportPdf: vi.fn(),
    getReportHistory: vi.fn().mockResolvedValue({ items: [] }),
    deleteReport: vi.fn(),
  },
}));
vi.mock("../../../services/reportGenerationService", () => ({
  default: { getPreview: vi.fn(), generate: vi.fn() },
}));
vi.mock("../../../services/wsiSettingService", () => ({
  default: { getCaseSlides: vi.fn().mockResolvedValue([]) },
}));

// Real Form.Item so tests can dirty the form the same way a real field would.
vi.mock("../../../components/ClinicalInfoSection", () => ({
  default: ({ name }: { name: string }) => (
    <Form.Item name={name}>
      <Input data-testid="clinical-input" />
    </Form.Item>
  ),
}));

// Exposes onUpdatePreference so tests can exercise item 4's merge behavior.
vi.mock("./components/ReportStationSettingsModal", () => ({
  default: ({ onUpdatePreference }: { onUpdatePreference: (p: unknown) => void }) => (
    <button onClick={() => onUpdatePreference({ show_navigator: false })}>
      trigger-update-preference
    </button>
  ),
}));

const { trivialMock } = vi.hoisted(() => ({
  trivialMock: (name: string) => () => <div data-testid={name} />,
}));
vi.mock("../../../components/PatientInfoCard", () => ({ default: trivialMock("mock-patient-info") }));
vi.mock("../../../components/SpecimenManagerSection/SpecimenManagerSection", () => ({ default: trivialMock("mock-specimen-manager") }));
vi.mock("./components/SpecimenIntegratedWorkblock", () => ({ default: trivialMock("mock-workblock") }));
vi.mock("./components/WsiSlidesSection", () => ({ default: trivialMock("mock-wsi-slides") }));
vi.mock("./components/MicroscopicImageCaptureModal", () => ({ default: trivialMock("mock-micro-capture") }));
vi.mock("../../../components/ReportPreviewModal", () => ({ default: trivialMock("mock-report-preview") }));
vi.mock("./components/IntegratedCaseDiagnosisEditor", () => ({ default: trivialMock("mock-integrated-editor") }));
vi.mock("./components/SurgicalReportToolbar", () => ({
  default: ({ onBack, onSignOff }: { onBack: () => void; onSignOff: () => void }) => (
    <div data-testid="mock-toolbar">
      <button onClick={onBack}>toolbar-back</button>
      <button onClick={onSignOff}>toolbar-sign-off</button>
    </div>
  ),
}));
vi.mock("./components/ReportHistorySection", () => ({ default: trivialMock("mock-report-history") }));
vi.mock("./components/PathologistDiagnosisManager", () => ({ default: trivialMock("mock-pathologist-manager") }));
vi.mock("./components/ReportMasterControl", () => ({
  default: ({ panelOpen }: { panelOpen: boolean }) =>
    panelOpen ? <div data-testid="mock-update-type-panel" /> : null,
}));
// Gated on `open` (unlike the trivial mocks) so a test can tell whether the
// sign-off page actually opened.
vi.mock("./components/FinalizeReportPage", () => ({
  default: ({ open }: { open: boolean }) =>
    open ? <div data-testid="mock-finalize-report" /> : null,
}));
vi.mock("./components/CaseFlagManager", () => ({ default: trivialMock("mock-case-flag-manager") }));
vi.mock("./components/CytoHistoCorrelationCard", () => ({ default: trivialMock("mock-cyto-histo") }));
vi.mock("./components/SurgicalReportNavigator", () => ({ default: trivialMock("mock-navigator") }));
vi.mock("../../../components/PdfPageSelector/PdfPageThumbnailStrip", () => ({ default: trivialMock("mock-pdf-thumbnail-strip") }));
vi.mock("../../../components/PdfPageSelector/PdfPagePreviewPane", () => ({ default: trivialMock("mock-pdf-preview-pane") }));
vi.mock("./components/AIGeneratePreviewModal", () => ({ default: trivialMock("mock-ai-generate") }));

const mockUseSurgicalReport = vi.fn();
vi.mock("../hooks/useSurgicalReport", () => ({
  useSurgicalReport: (...args: unknown[]) => mockUseSurgicalReport(...args),
}));

const makeSpecimen = (overrides: Partial<SurgicalSpecimen> = {}): SurgicalSpecimen =>
  ({
    id: 1,
    specimen_label: "A",
    specimen_name: "Test specimen",
    ...overrides,
  }) as SurgicalSpecimen;

const makeSurgicalCase = (overrides: Partial<SurgicalCase> = {}): SurgicalCase =>
  ({
    id: 100,
    accession_no: "S26-00001",
    status: "draft",
    specimens: [makeSpecimen()],
    reports: [],
    ...overrides,
  }) as SurgicalCase;

const makeHookReturn = (overrides: Record<string, unknown> = {}) => ({
  loading: false,
  pdfUrl: null,
  generatingPdf: false,
  surgicalCase: makeSurgicalCase(),
  allDiagnoses: [],
  currentDiagnosis: null,
  pathologists: [],
  isLocked: false,
  hasOriginalSigned: false,
  settings: {},
  isAwaitingApproval: false,
  diagnosisMode: "individual" as const,
  setDiagnosisMode: vi.fn(),
  handleSaveAsIndividualDraft: vi.fn().mockResolvedValue(undefined),
  handleSaveAsIntegratedDraft: vi.fn().mockResolvedValue(undefined),
  handleSaveAsCleanDraft: vi.fn().mockResolvedValue(undefined),
  handlePreviewPDF: vi.fn().mockResolvedValue(undefined),
  handleSelectDiagnosis: vi.fn(),
  refresh: vi.fn(),
  handleCompleteWorkflow: vi.fn().mockResolvedValue(true),
  setSurgicalCase: vi.fn(),
  ...overrides,
});

const baseUser = { id: 1, username: "path1", full_name: "Dr. Path" } as User;

const baseProps = {
  user: baseUser,
  caseId: "100",
  onBack: vi.fn(),
};

beforeEach(() => {
  vi.clearAllMocks();
  mockUseSurgicalReport.mockReturnValue(makeHookReturn());
  // Modal.confirm roots outlive the test that opened them.
  Modal.destroyAll();
  document.querySelectorAll(".ant-modal-root, .ant-modal-wrap").forEach((n) => n.remove());
});

describe("SurgicalDiagnosisReportForm/index", () => {
  it("renders the main form once case data has loaded", () => {
    render(<SurgicalReportForm {...baseProps} />);
    expect(screen.getByTestId("mock-toolbar")).toBeInTheDocument();
    expect(screen.getByTestId("mock-workblock")).toBeInTheDocument();
  });

  it("shows a loading spinner while data is loading and no case yet", () => {
    mockUseSurgicalReport.mockReturnValue(makeHookReturn({ loading: true, surgicalCase: null }));
    const { container } = render(<SurgicalReportForm {...baseProps} />);
    expect(container.querySelector(".ant-spin")).toBeInTheDocument();
    expect(screen.queryByTestId("mock-toolbar")).not.toBeInTheDocument();
  });

  it("shows the empty-specimens guard when the case has no specimens", () => {
    mockUseSurgicalReport.mockReturnValue(
      makeHookReturn({ surgicalCase: makeSurgicalCase({ specimens: [] }) }),
    );
    render(<SurgicalReportForm {...baseProps} />);
    expect(screen.getByText("No Specimens Found")).toBeInTheDocument();
    expect(screen.queryByTestId("mock-toolbar")).not.toBeInTheDocument();
  });

  it("auto-opens the consult PDF popup in its upload state while a consult round is active", async () => {
    mockUseSurgicalReport.mockReturnValue(
      makeHookReturn({
        surgicalCase: makeSurgicalCase({
          is_out_lab_consult: true,
          consult_status: "processing",
        }),
      }),
    );
    await act(async () => {
      render(<SurgicalReportForm {...baseProps} />);
    });
    expect(screen.getByText("Out-Lab Consult")).toBeInTheDocument();
    expect(screen.getByText("Click or drag PDF to upload")).toBeInTheDocument();
  });

  it("opens sign-off from a resolved consult round without demanding a diagnosis", async () => {
    // The whole point of the out-lab round: the diagnosis arrives as the
    // uploaded consult PDF and the editor stays read-only, so an
    // empty-diagnosis prompt here would be unanswerable — it used to leave the
    // case permanently unsignable.
    const getBlob = SurgicalCaseService.getConsultPdfBlob as ReturnType<typeof vi.fn>;
    const approve = SurgicalCaseService.approveConsultPdf as ReturnType<typeof vi.fn>;
    globalThis.URL.createObjectURL = vi.fn(() => "blob:consult-pdf");
    globalThis.URL.revokeObjectURL = vi.fn();
    getBlob.mockResolvedValue(new Blob(["pdf"], { type: "application/pdf" }));
    approve.mockResolvedValue({});

    mockUseSurgicalReport.mockReturnValue(
      makeHookReturn({
        surgicalCase: makeSurgicalCase({
          is_out_lab_consult: true,
          consult_status: "processing",
          consult_pdf_path: "/files/consult.pdf",
        }),
      }),
    );
    await act(async () => {
      render(<SurgicalReportForm {...baseProps} />);
    });

    // The popup auto-opens straight into its sign-off view.
    fireEvent.click(await screen.findByText("Sign Off"));

    await waitFor(() =>
      expect(screen.getByTestId("mock-finalize-report")).toBeInTheDocument(),
    );
    expect(screen.queryByText("Diagnosis is incomplete")).not.toBeInTheDocument();
  });

  it("auto-opens the completed-case popup and loads report history for a signed-out case", async () => {
    mockUseSurgicalReport.mockReturnValue(
      makeHookReturn({ surgicalCase: makeSurgicalCase({ status: "signed out" }) }),
    );
    await act(async () => {
      render(<SurgicalReportForm {...baseProps} />);
    });
    expect(screen.getByText("Case Already Signed Off")).toBeInTheDocument();
    expect(SurgicalReportService.getReportHistory).toHaveBeenCalledWith(100);
  });

  it("merges a partial preference update and persists only the changed field", async () => {
    render(<SurgicalReportForm {...baseProps} />);
    await act(async () => {
      fireEvent.click(screen.getByText("trigger-update-preference"));
    });
    expect(UserService.updateMyPreferences).toHaveBeenCalledWith({ show_navigator: false });
  });

  it("auto-saves after the configured interval once the form is dirty", async () => {
    vi.useFakeTimers();
    const handleSaveAsIndividualDraft = vi.fn().mockResolvedValue(undefined);
    mockUseSurgicalReport.mockReturnValue(makeHookReturn({ handleSaveAsIndividualDraft }));
    render(<SurgicalReportForm {...baseProps} />);

    fireEvent.change(screen.getByTestId("clinical-input"), { target: { value: "dirty" } });

    // Default auto_save_interval is 45s (user.preferences is undefined here).
    await act(async () => {
      vi.advanceTimersByTime(45_000);
    });
    expect(handleSaveAsIndividualDraft).toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("does not auto-save when auto_save preference is disabled", async () => {
    vi.useFakeTimers();
    const handleSaveAsIndividualDraft = vi.fn().mockResolvedValue(undefined);
    mockUseSurgicalReport.mockReturnValue(makeHookReturn({ handleSaveAsIndividualDraft }));
    const userWithAutoSaveOff = {
      ...baseUser,
      preferences: { auto_save: false },
    } as User;
    render(<SurgicalReportForm {...baseProps} user={userWithAutoSaveOff} />);

    fireEvent.change(screen.getByTestId("clinical-input"), { target: { value: "dirty" } });

    await act(async () => {
      vi.advanceTimersByTime(60_000);
    });
    expect(handleSaveAsIndividualDraft).not.toHaveBeenCalled();
    vi.useRealTimers();
  });

  // The hook rejects a save it refused (a new report with no specimen ticked
  // "Update Diagnosis") after saying why.
  const refusedSave = () => vi.fn().mockRejectedValue(new Error("refused"));

  // Modal.confirm renders on its own root; wait for the one dialog that says
  // `text` (antd prints a confirm's title twice, so text queries are ambiguous).
  const findConfirm = (text: string) =>
    waitFor(() => {
      const found = Array.from(document.querySelectorAll(".ant-modal-confirm")).filter((el) =>
        (el.textContent || "").includes(text),
      );
      if (found.length !== 1) throw new Error(`expected 1 confirm, saw ${found.length}`);
      return found[0] as HTMLElement;
    });

  const confirmShowing = (text: string) =>
    Array.from(document.querySelectorAll(".ant-modal-confirm")).some((el) =>
      (el.textContent || "").includes(text),
    );

  it("goes on to the sign-off checks after a save", async () => {
    render(<SurgicalReportForm {...baseProps} />);

    fireEvent.click(screen.getByText("toolbar-sign-off"));

    expect(await findConfirm("Diagnosis is incomplete")).toBeInTheDocument();
  });

  describe("a report after a signed one", () => {
    const signOffWith = async (values: Record<string, unknown>) => {
      mockUseSurgicalReport.mockReturnValue(makeHookReturn({ hasOriginalSigned: true }));
      render(<SurgicalReportForm {...baseProps} />);
      const form = mockUseSurgicalReport.mock.calls[0][2];
      act(() => form.setFieldsValue({ diagnoses: { 1: { diagnosis: "<p>x</p>" } }, ...values }));
      await act(async () => {
        fireEvent.click(screen.getByText("toolbar-sign-off"));
      });
    };

    it.each(["Revised", "Corrected"])("asks for the reason of a %s one", async (type) => {
      Element.prototype.scrollIntoView = vi.fn(); // not in jsdom
      await signOffWith({ global_entry_type: type, global_revision_reason: "  " });

      expect(await screen.findByTestId("mock-update-type-panel")).toBeInTheDocument();
      expect(screen.queryByTestId("mock-finalize-report")).not.toBeInTheDocument();
    });

    it.each([
      { global_entry_type: "Revised", global_revision_reason: "Slides were re-read" },
      { global_entry_type: "Addendum", global_revision_reason: "" },
    ])("goes on to sign-off with $global_entry_type and its reason", async (values) => {
      await signOffWith(values);

      expect(await screen.findByTestId("mock-finalize-report")).toBeInTheDocument();
      expect(screen.queryByTestId("mock-update-type-panel")).not.toBeInTheDocument();
    });
  });

  it("stops before sign-off when the save is refused", async () => {
    const handleSaveAsIndividualDraft = refusedSave();
    mockUseSurgicalReport.mockReturnValue(makeHookReturn({ handleSaveAsIndividualDraft }));
    render(<SurgicalReportForm {...baseProps} />);

    await act(async () => {
      fireEvent.click(screen.getByText("toolbar-sign-off"));
    });
    // Long enough for a confirm to have rendered had one been opened.
    await new Promise((r) => setTimeout(r, 100));

    expect(handleSaveAsIndividualDraft).toHaveBeenCalled();
    expect(confirmShowing("Diagnosis is incomplete")).toBe(false);
    expect(screen.queryByTestId("mock-finalize-report")).not.toBeInTheDocument();
  });

  it("stays on the page when Save & Leave's save is refused", async () => {
    const handleSaveAsIndividualDraft = refusedSave();
    mockUseSurgicalReport.mockReturnValue(makeHookReturn({ handleSaveAsIndividualDraft }));
    render(<SurgicalReportForm {...baseProps} />);
    fireEvent.change(screen.getByTestId("clinical-input"), { target: { value: "dirty" } });

    fireEvent.click(screen.getByText("toolbar-back"));
    const confirm = await findConfirm("You have unsaved changes.");
    await act(async () => {
      fireEvent.click(within(confirm).getByText("Save & Leave"));
    });

    expect(handleSaveAsIndividualDraft).toHaveBeenCalled();
    expect(baseProps.onBack).not.toHaveBeenCalled();
  });

  it("leaves after Save & Leave saves", async () => {
    render(<SurgicalReportForm {...baseProps} />);
    fireEvent.change(screen.getByTestId("clinical-input"), { target: { value: "dirty" } });

    fireEvent.click(screen.getByText("toolbar-back"));
    const confirm = await findConfirm("You have unsaved changes.");
    await act(async () => {
      fireEvent.click(within(confirm).getByText("Save & Leave"));
    });

    await waitFor(() => expect(baseProps.onBack).toHaveBeenCalled());
  });

  it("stays before sign-off when a newer version was loaded instead of saving", async () => {
    const handleSaveAsIndividualDraft = vi.fn().mockResolvedValue("reloaded");
    mockUseSurgicalReport.mockReturnValue(makeHookReturn({ handleSaveAsIndividualDraft }));
    render(<SurgicalReportForm {...baseProps} />);

    await act(async () => {
      fireEvent.click(screen.getByText("toolbar-sign-off"));
    });
    await new Promise((r) => setTimeout(r, 100));

    expect(confirmShowing("Diagnosis is incomplete")).toBe(false);
  });

  describe("auto-save", () => {
    beforeEach(() => {
      vi.useFakeTimers();
    });
    afterEach(() => {
      vi.useRealTimers();
    });
    const type = (value: string) =>
      fireEvent.change(screen.getByTestId("clinical-input"), { target: { value } });
    const wait = (seconds: number) =>
      act(async () => {
        await vi.advanceTimersByTimeAsync(seconds * 1000);
      });

    it("does not repeat a refused save until something is typed", async () => {
      const handleSaveAsIndividualDraft = refusedSave();
      mockUseSurgicalReport.mockReturnValue(makeHookReturn({ handleSaveAsIndividualDraft }));
      render(<SurgicalReportForm {...baseProps} />);

      type("one");
      await wait(46);
      await wait(90);
      expect(handleSaveAsIndividualDraft).toHaveBeenCalledTimes(1);

      type("two");
      await wait(46);
      expect(handleSaveAsIndividualDraft).toHaveBeenCalledTimes(2);
    });

    it("saves one at a time", async () => {
      let finish!: (value: string) => void;
      const handleSaveAsIndividualDraft = vi.fn(
        () => new Promise((resolve) => { finish = resolve; }),
      );
      mockUseSurgicalReport.mockReturnValue(makeHookReturn({ handleSaveAsIndividualDraft }));
      render(<SurgicalReportForm {...baseProps} />);

      type("one");
      await wait(46);
      fireEvent.keyDown(document, { key: "s", ctrlKey: true });
      expect(handleSaveAsIndividualDraft).toHaveBeenCalledTimes(1);

      // Typed while that save ran: still to be saved.
      type("two");
      await act(async () => finish("saved"));
      await wait(46);
      expect(handleSaveAsIndividualDraft).toHaveBeenCalledTimes(2);
    });

    it("is off while a newer version waits for a decision", async () => {
      const handleSaveAsIndividualDraft = vi.fn().mockResolvedValue("saved");
      mockUseSurgicalReport.mockReturnValue(
        makeHookReturn({ handleSaveAsIndividualDraft, newerVersionExists: true }),
      );
      render(<SurgicalReportForm {...baseProps} />);

      type("one");
      await wait(90);

      expect(handleSaveAsIndividualDraft).not.toHaveBeenCalled();
    });
  });
});
