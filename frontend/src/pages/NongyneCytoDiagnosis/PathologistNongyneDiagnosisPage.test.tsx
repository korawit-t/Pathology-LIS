import React from "react";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { App as AntdApp } from "antd";
import PathologistNongyneDiagnosisPage from "./PathologistNongyneDiagnosisPage";
import NongyneReportService from "../../services/nongyneReportService";
import NongyneDiagnosisService from "../../services/nongyneDiagnosisService";
import type { NongyneCytologyCase } from "../../types/nongyne";

vi.mock("../../contexts/ThemeContext", () => ({
  useTheme: () => ({ isDarkMode: false }),
}));

vi.mock("../../services/nongyneDiagnosisService", () => ({
  default: {
    update: vi.fn().mockResolvedValue({}),
    create: vi.fn().mockResolvedValue({}),
    previewReportPdf: vi.fn(),
    getReportPdf: vi.fn(),
  },
}));
vi.mock("../../services/nongyneCytoCaseService", () => ({
  default: {
    update: vi.fn().mockResolvedValue({}),
  },
}));
vi.mock("../../services/notificationRuleService", () => ({
  default: { triggerEvent: vi.fn() },
}));
vi.mock("../../services/systemSettingService", () => ({
  default: { getSettings: vi.fn().mockResolvedValue({ require_all_non_gyne_sign: false }) },
}));
vi.mock("../../services/nongyneReportService", () => ({
  default: {
    getReportsByCase: vi.fn().mockResolvedValue([]),
    getReportPdf: vi.fn(),
    publishReport: vi.fn(),
  },
}));

const { trivialMock } = vi.hoisted(() => ({
  trivialMock: (name: string) => () => <div data-testid={name} />,
}));
vi.mock("../../components/PatientInfoCard", () => ({ default: trivialMock("mock-patient-info") }));
vi.mock("../../components/ReportPreviewModal", () => ({ default: trivialMock("mock-report-preview") }));
vi.mock("../../components/PathologistDiagnosis/PathologistDiagnosisManager", () => ({ default: trivialMock("mock-pathologist-manager") }));
vi.mock("../../components/InternalConsult/ConsultRequestModal", () => ({ default: trivialMock("mock-consult-request") }));
vi.mock("../../components/InternalConsult/ConsultHistorySection", () => ({ default: trivialMock("mock-consult-history") }));
vi.mock("../../components/OutlabConsult/ConsultPdfPanel", () => ({ default: trivialMock("mock-consult-pdf-panel") }));
vi.mock("./components/NongyneIHCResultPanel", () => ({ default: trivialMock("mock-ihc-panel") }));
vi.mock("./components/NongyneCytologyImageCaptureModal", () => ({ default: trivialMock("mock-image-capture") }));
vi.mock("../../components/SecureImage", () => ({ default: trivialMock("mock-secure-image") }));
vi.mock("../../components/CytoCorrelationManager", () => ({ default: trivialMock("mock-cyto-correlation") }));
vi.mock("../Pathologist/SurgicalDiagnosticTemplate/DiagnosticTemplateSystem", () => ({ default: trivialMock("mock-diagnostic-template") }));
vi.mock("../Gross/components/GrossTemplateSystem", () => ({ default: trivialMock("mock-gross-template") }));
// Unlike the other stubs, this one honours `open` — the sign-off flow's
// whole point is *when* this page appears (only after the draft saved).
vi.mock("./components/NongyneSignOffPage", () => ({
  default: ({ open }: { open: boolean }) =>
    open ? <div data-testid="mock-sign-off" /> : null,
}));
// A controlled stand-in for the tiptap editor so tests can assert what the
// form actually hands to saveDraft (the real editor needs a DOM range API).
vi.mock("../../components/Editors/SimpleTiptapEditor", () => ({
  default: ({
    value,
    onChange,
    placeholder,
  }: {
    value?: string;
    onChange?: (v: string) => void;
    placeholder?: string;
  }) => (
    <textarea
      aria-label={placeholder}
      value={value ?? ""}
      onChange={(e) => onChange?.(e.target.value)}
    />
  ),
}));

const mockUseNongyneDiagnosisData = vi.fn();
vi.mock("./hooks/useNongyneDiagnosisData", () => ({
  useNongyneDiagnosisData: (...args: unknown[]) => mockUseNongyneDiagnosisData(...args),
}));

const makeCaseData = (overrides: Partial<NongyneCytologyCase> = {}): NongyneCytologyCase =>
  ({
    id: 400,
    accession_no: "N26-00001",
    status: "registered",
    is_out_lab_consult: false,
    patient: { name: "Somsri", ln: "Jaidee", hn: "HN004" },
    ...overrides,
  }) as NongyneCytologyCase;

const makeHookReturn = (overrides: Record<string, unknown> = {}) => ({
  caseData: makeCaseData(),
  setCaseData: vi.fn(),
  diagnosis: null,
  setDiagnosis: vi.fn(),
  images: [],
  descMap: {},
  setDescMap: vi.fn(),
  allUsers: [],
  currentUser: { id: 9, roles: ["pathologist"] },
  loading: false,
  setLoading: vi.fn(),
  loadFailed: false,
  retryLoad: vi.fn(),
  submitting: false,
  setSubmitting: vi.fn(),
  activeReportId: null,
  defaultSigners: [],
  fetchDiagnosis: vi.fn(),
  fetchCaseData: vi.fn(),
  fetchImages: vi.fn(),
  saveDesc: vi.fn(),
  saveDraft: vi.fn().mockResolvedValue({ isCreate: false }),
  finalize: vi.fn().mockResolvedValue(true),
  ...overrides,
});

const baseProps = { caseId: "400", onBack: vi.fn() };

/** What the server answers when the case already has a first draft. */
const alreadySaved = (where: string) => ({
  response: { status: 409, data: { detail: `Saved by someone else (${where}).` } },
});

// PathologistNongyneDiagnosisPage doesn't use App.useApp(), but message/App
// static calls elsewhere in the tree are safest under a real <App> context.
const renderPage = (props: Partial<typeof baseProps> = {}) =>
  render(
    <AntdApp>
      <PathologistNongyneDiagnosisPage {...baseProps} {...props} />
    </AntdApp>,
  );

beforeEach(() => {
  vi.clearAllMocks();
  mockUseNongyneDiagnosisData.mockReturnValue(makeHookReturn());
  (NongyneReportService.getReportsByCase as ReturnType<typeof vi.fn>).mockResolvedValue([]);
  globalThis.URL.createObjectURL = vi.fn(() => "blob:mock-report-pdf");
  globalThis.URL.revokeObjectURL = vi.fn();
});

describe("PathologistNongyneDiagnosisPage", () => {
  it("shows a loading spinner while data is loading", () => {
    mockUseNongyneDiagnosisData.mockReturnValue(makeHookReturn({ loading: true }));
    const { container } = renderPage();
    expect(container.querySelector(".ant-spin")).toBeInTheDocument();
  });

  it("offers nothing to save or preview when the case could not be loaded", () => {
    const retryLoad = vi.fn();
    const onBack = vi.fn();
    mockUseNongyneDiagnosisData.mockReturnValue(
      makeHookReturn({ caseData: null, loadFailed: true, retryLoad }),
    );
    renderPage({ onBack });

    expect(screen.getByText("This case could not be loaded")).toBeInTheDocument();
    expect(screen.queryByText("Save Draft")).not.toBeInTheDocument();
    expect(screen.queryByText("Preview PDF")).not.toBeInTheDocument();
    expect(screen.queryByText("Sign-off")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Enter diagnosis...")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retryLoad).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it("renders the main form once case data has loaded", () => {
    renderPage();
    expect(screen.getByText("N26-00001")).toBeInTheDocument();
    expect(screen.getByTestId("mock-pathologist-manager")).toBeInTheDocument();
  });

  it("renders the IHC panel when the case is a cell block", () => {
    mockUseNongyneDiagnosisData.mockReturnValue(
      makeHookReturn({ caseData: makeCaseData({ is_cell_block: true } as never) }),
    );
    renderPage();
    expect(screen.getByTestId("mock-ihc-panel")).toBeInTheDocument();
  });

  it("does not render the IHC panel when the case is not a cell block", () => {
    renderPage();
    expect(screen.queryByTestId("mock-ihc-panel")).not.toBeInTheDocument();
  });

  it("auto-opens the completed-case popup and loads report history for a finalized case", async () => {
    mockUseNongyneDiagnosisData.mockReturnValue(
      makeHookReturn({ caseData: makeCaseData({ status: "published" }) }),
    );
    renderPage();
    expect(await screen.findByText("Case Already Signed Off")).toBeInTheDocument();
    expect(NongyneReportService.getReportsByCase).toHaveBeenCalledWith(400);
  });

  it("does not auto-open the completed-case popup for a draft case", async () => {
    renderPage();
    await screen.findByText("N26-00001");
    expect(screen.queryByText("Case Already Signed Off")).not.toBeInTheDocument();
  });

  it("selecting a report in the completed-case popup fetches and renders its PDF", async () => {
    mockUseNongyneDiagnosisData.mockReturnValue(
      makeHookReturn({ caseData: makeCaseData({ status: "published" }) }),
    );
    (NongyneReportService.getReportsByCase as ReturnType<typeof vi.fn>).mockResolvedValue([
      { id: 901, status: "published", created_at: "2026-07-01T00:00:00Z" },
    ]);
    (NongyneReportService.getReportPdf as ReturnType<typeof vi.fn>).mockResolvedValue(
      new Blob(["fake-pdf"], { type: "application/pdf" }),
    );

    renderPage();
    await screen.findByText("Case Already Signed Off");

    await waitFor(() => expect(NongyneReportService.getReportPdf).toHaveBeenCalledWith(901));
    const iframe = await screen.findByTitle("Report PDF");
    expect(iframe).toHaveAttribute("src", "blob:mock-report-pdf");
  });

  describe("Sign-off", () => {
    // The hook owns the form fill in real use; it's mocked here, so seed the
    // required fields (specimen_type, diagnosis) the same way it would.
    const renderWithFilledForm = (hookReturn: ReturnType<typeof makeHookReturn>) => {
      mockUseNongyneDiagnosisData.mockImplementation(
        (_caseId: unknown, form: { setFieldsValue: (v: unknown) => void }) => {
          React.useEffect(() => {
            form.setFieldsValue({
              specimen_type: "Fluid",
              diagnosis: "Adenocarcinoma",
            });
          }, [form]);
          return hookReturn;
        },
      );
      return renderPage();
    };

    const withDiagnosis = (overrides: Record<string, unknown> = {}) =>
      makeHookReturn({
        diagnosis: { id: 55, diagnosis: "Previously saved" },
        ...overrides,
      });

    it("saves the draft before opening the sign-off page", async () => {
      const saveDraft = vi.fn().mockResolvedValue({ isCreate: false });
      const fetchDiagnosis = vi.fn().mockResolvedValue(undefined);
      renderWithFilledForm(withDiagnosis({ saveDraft, fetchDiagnosis }));

      expect(screen.queryByTestId("mock-sign-off")).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: /Sign-off/i }));

      await waitFor(() => expect(saveDraft).toHaveBeenCalledTimes(1));
      expect(saveDraft.mock.calls[0][0]).toMatchObject({
        specimen_type: "Fluid",
        diagnosis: "Adenocarcinoma",
      });
      expect(fetchDiagnosis).toHaveBeenCalledWith(false, false);
      expect(await screen.findByTestId("mock-sign-off")).toBeInTheDocument();
    });

    it.each([["lab_manager"], ["cytotechnologist"]])(
      "keeps the button off for a %s, who can still save the draft",
      (role) => {
        renderWithFilledForm(withDiagnosis({ currentUser: { id: 9, roles: [role] } }));

        expect(screen.getByRole("button", { name: /Sign-off/i })).toBeDisabled();
        expect(screen.getByRole("button", { name: /Save Draft/i })).toBeEnabled();
      },
    );

    it("picks up edits made since the last manual Save Draft", async () => {
      const saveDraft = vi.fn().mockResolvedValue({ isCreate: false });
      renderWithFilledForm(withDiagnosis({ saveDraft }));

      fireEvent.change(screen.getByLabelText("Enter diagnosis..."), {
        target: { value: "Suspicious for malignancy" },
      });
      fireEvent.click(screen.getByRole("button", { name: /Sign-off/i }));

      await waitFor(() => expect(saveDraft).toHaveBeenCalledTimes(1));
      expect(saveDraft.mock.calls[0][0]).toMatchObject({
        diagnosis: "Suspicious for malignancy",
      });
    });

    it("keeps the sign-off page closed when the draft save fails", async () => {
      const saveDraft = vi.fn().mockRejectedValue(new Error("network down"));
      renderWithFilledForm(withDiagnosis({ saveDraft }));

      fireEvent.click(screen.getByRole("button", { name: /Sign-off/i }));

      await waitFor(() => expect(saveDraft).toHaveBeenCalledTimes(1));
      expect(screen.queryByTestId("mock-sign-off")).not.toBeInTheDocument();
    });

    it("says why the server refused the save", async () => {
      const saveDraft = vi.fn().mockRejectedValue(alreadySaved("sign-off"));
      renderWithFilledForm(withDiagnosis({ saveDraft }));

      fireEvent.click(screen.getByRole("button", { name: /Sign-off/i }));

      expect(
        await screen.findByText("Sign-off cancelled. Saved by someone else (sign-off)."),
      ).toBeInTheDocument();
    });

    it("blocks sign-off (and the save) when a required field is empty", async () => {
      const saveDraft = vi.fn().mockResolvedValue({ isCreate: false });
      // specimen_type filled, diagnosis left empty — the diagnosis Form.Item
      // is noStyle, so the toast is the only feedback the user gets.
      mockUseNongyneDiagnosisData.mockImplementation(
        (_caseId: unknown, form: { setFieldsValue: (v: unknown) => void }) => {
          React.useEffect(() => {
            form.setFieldsValue({ specimen_type: "Fluid" });
          }, [form]);
          return withDiagnosis({ saveDraft });
        },
      );
      renderPage();

      fireEvent.click(screen.getByRole("button", { name: /Sign-off/i }));

      expect(await screen.findByText("Diagnosis is required.")).toBeInTheDocument();
      expect(saveDraft).not.toHaveBeenCalled();
      expect(screen.queryByTestId("mock-sign-off")).not.toBeInTheDocument();
    });

    it("does not demand a diagnosis the consult-locked editor cannot take", async () => {
      // The whole point of an out-lab round: the diagnosis arrives as the
      // uploaded consult PDF and the editor stays read-only, so requiring the
      // typed fields here used to leave the case permanently unsignable.
      const saveDraft = vi.fn().mockResolvedValue({ isCreate: false });
      mockUseNongyneDiagnosisData.mockReturnValue(
        withDiagnosis({
          saveDraft,
          fetchDiagnosis: vi.fn().mockResolvedValue(undefined),
          caseData: makeCaseData({
            is_out_lab_consult: true,
            consult_status: "processing",
            consult_pdf_path: "/files/consult.pdf",
          }),
        }),
      );
      renderPage();

      fireEvent.click(screen.getByRole("button", { name: /Sign-off/i }));

      // saveDraft running at all is the assertion: the required-field gate
      // rejects before it when the rule still fires. (Not asserting the
      // absence of the toast — antd's static message root outlives the test
      // that raised it, so the previous test's copy is still in the DOM.)
      await waitFor(() => expect(saveDraft).toHaveBeenCalledTimes(1));
      expect(saveDraft.mock.calls[0][0]).toMatchObject({ diagnosis: undefined });
      expect(await screen.findByTestId("mock-sign-off")).toBeInTheDocument();
    });
  });

  it("signs out a returned consult without saving the signed entry again", async () => {
    // The server refuses to change it (423), which would cancel the sign-off.
    const saveDraft = vi.fn();
    mockUseNongyneDiagnosisData.mockReturnValue(
      makeHookReturn({
        saveDraft,
        diagnosis: { id: 55, diagnosis: "Previously signed", status: "signed" },
        caseData: makeCaseData({
          status: "published",
          is_out_lab_consult: true,
          consult_status: "processing",
          consult_pdf_path: "/files/consult.pdf",
        }),
      }),
    );
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: /Sign-off/i }));

    expect(await screen.findByTestId("mock-sign-off")).toBeInTheDocument();
    expect(saveDraft).not.toHaveBeenCalled();
  });

  describe("New report (report 2 onwards)", () => {
    const REASON_PLACEHOLDER = "Explain why this report is being revised...";
    const REASON_REQUIRED = "Please specify the reason for revision.";

    const startNewReport = async (overrides: Record<string, unknown> = {}) => {
      mockUseNongyneDiagnosisData.mockReturnValue(
        makeHookReturn({
          caseData: makeCaseData({ status: "published", specimen_type: "Fluid" }),
          diagnosis: { id: 55, diagnosis: "Previously signed" },
          fetchDiagnosis: vi.fn().mockResolvedValue(undefined),
          ...overrides,
        }),
      );
      renderPage();
      fireEvent.click(await screen.findByRole("button", { name: /Add New Report/i }));
      return screen.findByPlaceholderText(REASON_PLACEHOLDER);
    };

    it("puts the reason box at the top of the form, before the report fields", async () => {
      const reason = await startNewReport();
      const comment = screen.getByPlaceholderText("Additional comments or remarks...");
      expect(
        reason.compareDocumentPosition(comment) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      expect(
        reason.compareDocumentPosition(screen.getByLabelText("Enter diagnosis...")) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    });

    it("Save Draft without a reason says so instead of doing nothing", async () => {
      const saveDraft = vi.fn().mockResolvedValue({ isCreate: true });
      await startNewReport({ saveDraft });

      fireEvent.click(screen.getByRole("button", { name: /Save Draft/i }));

      // Inline under the box, plus the toast — the toast is what tells the
      // user why the click did nothing.
      await waitFor(() =>
        expect(screen.getAllByText(REASON_REQUIRED).length).toBeGreaterThanOrEqual(2),
      );
      expect(saveDraft).not.toHaveBeenCalled();
    });

    it("does not accept a reason that is only spaces", async () => {
      const saveDraft = vi.fn().mockResolvedValue({ isCreate: true });
      const reason = await startNewReport({ saveDraft });

      fireEvent.change(reason, { target: { value: "   " } });
      fireEvent.click(screen.getByRole("button", { name: /Sign-off/i }));

      expect((await screen.findAllByText(REASON_REQUIRED)).length).toBeGreaterThan(0);
      expect(saveDraft).not.toHaveBeenCalled();
      expect(screen.queryByTestId("mock-sign-off")).not.toBeInTheDocument();
    });

    it("continues the one saved earlier instead of starting another", async () => {
      const open = {
        id: 66, diagnosis: "Half written", diagnosis_order: 2, status: "draft",
        revision_reason: "Cell block came back", is_open_addendum: true,
        created_at: "2026-12-20T09:30:00",
      };
      const setDiagnosis = vi.fn();
      const saveDraft = vi.fn().mockResolvedValue({ isCreate: false });
      mockUseNongyneDiagnosisData.mockReturnValue(
        makeHookReturn({
          caseData: makeCaseData({ status: "published", specimen_type: "Fluid" }),
          diagnosis: { id: 55, diagnosis: "Previously signed", status: "signed" },
          openAddendum: open,
          setDiagnosis,
          saveDraft,
          fetchDiagnosis: vi.fn().mockResolvedValue(undefined),
        }),
      );
      renderPage();

      fireEvent.click(await screen.findByRole("button", { name: /Continue New Report/i }));

      expect(setDiagnosis).toHaveBeenCalledWith(open);
      expect(await screen.findByText("Continuing New Report")).toBeInTheDocument();
      expect(screen.getByPlaceholderText(REASON_PLACEHOLDER)).toHaveValue("Cell block came back");
      expect(screen.getByLabelText("Enter diagnosis...")).toHaveValue("Half written");

      fireEvent.click(screen.getByRole("button", { name: /Save Draft/i }));
      await waitFor(() => expect(saveDraft).toHaveBeenCalledTimes(1));
      expect(saveDraft.mock.calls[0][0]).toMatchObject({
        diagnosis: "Half written",
        revision_reason: "Cell block came back",
      });
    });

    it("saves the new report with its reason once one is given", async () => {
      const saveDraft = vi.fn().mockResolvedValue({ isCreate: true });
      const reason = await startNewReport({ saveDraft });

      fireEvent.change(reason, { target: { value: "Wrong specimen site" } });
      fireEvent.click(screen.getByRole("button", { name: /Save Draft/i }));

      await waitFor(() => expect(saveDraft).toHaveBeenCalledTimes(1));
      expect(saveDraft.mock.calls[0][0]).toMatchObject({
        revision_reason: "Wrong specimen site",
        diagnosis: "Previously signed",
      });
      expect(saveDraft.mock.calls[0][1]).toMatchObject({ isAddendumMode: true });
    });
  });

  it("says why Preview PDF could not save, and shows no preview", async () => {
    mockUseNongyneDiagnosisData.mockReturnValue(
      makeHookReturn({ saveDraft: vi.fn().mockRejectedValue(alreadySaved("preview")) }),
    );
    renderPage();

    fireEvent.click(screen.getByRole("button", { name: /Preview PDF/i }));

    expect(await screen.findByText("Saved by someone else (preview).")).toBeInTheDocument();
    expect(NongyneDiagnosisService.previewReportPdf).not.toHaveBeenCalled();
  });

  it("revokes the previous preview PDF when Preview PDF is clicked twice without closing the modal", async () => {
    let blobCounter = 0;
    globalThis.URL.createObjectURL = vi.fn(() => `blob:mock-preview-${++blobCounter}`);
    (NongyneDiagnosisService.previewReportPdf as ReturnType<typeof vi.fn>).mockResolvedValue(
      new Blob(["fake-pdf"], { type: "application/pdf" }),
    );

    renderPage();
    const previewButton = screen.getByRole("button", { name: /Preview PDF/i });

    fireEvent.click(previewButton);
    await waitFor(() => expect(globalThis.URL.createObjectURL).toHaveBeenCalledTimes(1));

    fireEvent.click(previewButton);
    await waitFor(() => expect(globalThis.URL.createObjectURL).toHaveBeenCalledTimes(2));

    expect(globalThis.URL.revokeObjectURL).toHaveBeenCalledWith("blob:mock-preview-1");
  });
});
