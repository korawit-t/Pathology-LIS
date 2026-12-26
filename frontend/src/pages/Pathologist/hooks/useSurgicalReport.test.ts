import { renderHook, waitFor, act } from "@testing-library/react";
import { Form, message } from "antd";
import { useSurgicalReport } from "./useSurgicalReport";
import SurgicalDiagnosisService from "../../../services/surgicalDiagnosisService";
import SurgicalCaseService from "../../../services/surgicalCaseService";
import type { User } from "../../../types/user";

vi.mock("../../../services/surgicalDiagnosisService", () => ({
  default: { getDiagnosesByCase: vi.fn(), bulkSaveDraft: vi.fn() },
}));
vi.mock("../../../services/surgicalCaseService", () => ({
  default: { getCaseById: vi.fn() },
}));
vi.mock("../../../services/userService", () => ({
  default: { getUsers: vi.fn().mockResolvedValue([]) },
}));
vi.mock("../../../services/systemSettingService", () => ({
  default: { getSettings: vi.fn().mockResolvedValue({}) },
}));
vi.mock("../../../services/surgicalReportService", () => ({ default: {} }));
vi.mock("../../../services/surgicalSpecimenService", () => ({ default: {} }));

const mockGetCase = SurgicalCaseService.getCaseById as ReturnType<typeof vi.fn>;
const mockGetDiagnoses = SurgicalDiagnosisService.getDiagnosesByCase as ReturnType<typeof vi.fn>;
const mockBulkSave = SurgicalDiagnosisService.bulkSaveDraft as ReturnType<typeof vi.fn>;

const user = { id: 5 } as User;
const signedDiagnosis = {
  id: 1,
  surgical_specimen_id: 7,
  diagnosis_level: "SPECIMEN",
  diagnosis_order: 1,
  status: "signed",
  entry_type: "Original",
  diagnosis: "Acute appendicitis",
};

const makeCase = (status: string) => ({
  id: 100,
  status,
  specimens: [{ id: 7, specimen_label: "A" }],
  reports: [{ id: 9, status: "published", signers: [] }],
});

const renderReport = async () => {
  const hook = renderHook(() => {
    const [form] = Form.useForm();
    return useSurgicalReport("100", user, form);
  });
  await waitFor(() => expect(hook.result.current.surgicalCase).not.toBeNull());
  await waitFor(() => expect(hook.result.current.loading).toBe(false));
  return hook;
};

beforeEach(() => {
  mockGetCase.mockReset();
  mockGetDiagnoses.mockReset();
  mockBulkSave.mockReset();
  vi.spyOn(message, "success").mockImplementation(() => undefined as never);
  vi.spyOn(message, "error").mockImplementation(() => undefined as never);
});

describe("useSurgicalReport — ensureAddendumDraft", () => {
  it("saves one addendum draft on a signed-out case, however many image actions ask at once", async () => {
    mockGetCase.mockResolvedValue(makeCase("signed out"));
    mockGetDiagnoses.mockResolvedValue([signedDiagnosis]);
    const { result } = await renderReport();

    let save!: () => void;
    mockBulkSave.mockReturnValue(new Promise((resolve) => { save = () => resolve({ order: 2 }); }));
    mockGetDiagnoses.mockResolvedValue([
      signedDiagnosis,
      { ...signedDiagnosis, id: 2, diagnosis_order: 2, status: "draft" },
    ]);

    let first!: Promise<boolean>;
    let second!: Promise<boolean>;
    act(() => {
      first = result.current.ensureAddendumDraft();
      second = result.current.ensureAddendumDraft();
    });
    save();

    await expect(first).resolves.toBe(true);
    await expect(second).resolves.toBe(true);
    expect(mockBulkSave).toHaveBeenCalledTimes(1);
    expect(mockBulkSave.mock.calls[0][0]).toMatchObject({
      case_id: 100,
      diagnoses: { 7: { diagnosis: "Acute appendicitis" } },
    });

    // The refetch brings the draft back, so the next image action goes straight through.
    await waitFor(() => expect(result.current.isLocked).toBe(false));
    await act(async () => {
      await expect(result.current.ensureAddendumDraft()).resolves.toBe(true);
    });
    expect(mockBulkSave).toHaveBeenCalledTimes(1);
  });

  it("refuses the image action when the draft can't be saved", async () => {
    mockGetCase.mockResolvedValue(makeCase("signed out"));
    mockGetDiagnoses.mockResolvedValue([signedDiagnosis]);
    const { result } = await renderReport();
    mockBulkSave.mockRejectedValue({ response: { status: 404, data: { detail: "Case not found" } } });

    await act(async () => {
      await expect(result.current.ensureAddendumDraft()).resolves.toBe(false);
    });
    expect(message.error).toHaveBeenCalledWith(expect.stringContaining("Case not found"));
  });

  it("saves nothing on a case that is not signed out", async () => {
    mockGetCase.mockResolvedValue(makeCase("pending diagnosis"));
    mockGetDiagnoses.mockResolvedValue([]);
    const { result } = await renderReport();

    await act(async () => {
      await expect(result.current.ensureAddendumDraft()).resolves.toBe(true);
    });
    expect(mockBulkSave).not.toHaveBeenCalled();
  });
});
