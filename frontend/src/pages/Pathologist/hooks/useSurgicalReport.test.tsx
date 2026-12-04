import React from "react";
import { render, waitFor, act } from "@testing-library/react";
import { Form, type FormInstance } from "antd";
import { useSurgicalReport } from "./useSurgicalReport";
import SurgicalDiagnosisService from "../../../services/surgicalDiagnosisService";
import SurgicalCaseService from "../../../services/surgicalCaseService";
import type { User } from "../../../types/user";

vi.mock("../../../services/userService", () => ({
  default: { getUsers: vi.fn().mockResolvedValue([]) },
}));
vi.mock("../../../services/systemSettingService", () => ({
  default: { getSettings: vi.fn().mockResolvedValue({}) },
}));
vi.mock("../../../services/surgicalCaseService", () => ({
  default: { getCaseById: vi.fn() },
}));
vi.mock("../../../services/surgicalDiagnosisService", () => ({
  default: { getDiagnosesByCase: vi.fn(), bulkSaveDraft: vi.fn().mockResolvedValue({}) },
}));
vi.mock("../../../services/surgicalReportService", () => ({
  default: { previewReportPdf: vi.fn().mockResolvedValue(new Blob(["pdf"])) },
}));

const user = { id: 1, username: "path1", full_name: "Dr. Path" } as User;

const SPEC_A = 11;
const SPEC_B = 12;

// A case whose first report is signed: specimens A and B, both diagnosed in round 1.
const signedCase = (reports: unknown[]) => ({
  id: 100,
  accession_no: "S26-00002",
  status: "signed out",
  diagnosis_mode: "individual",
  specimens: [
    { id: SPEC_A, specimen_label: "1", specimen_name: "Appendix" },
    { id: SPEC_B, specimen_label: "2", specimen_name: "Gallbladder" },
  ],
  reports,
});

const diag = (id: number, specimenId: number, order: number, status: string, entryType: string) => ({
  id,
  case_id: 100,
  surgical_specimen_id: specimenId,
  diagnosis_level: "SPECIMEN",
  diagnosis_order: order,
  status,
  entry_type: entryType,
  diagnosis: `<p>diag ${id}</p>`,
});

const firstReport = [
  diag(1, SPEC_A, 1, "signed", "Original"),
  diag(2, SPEC_B, 1, "signed", "Original"),
];

let hook: ReturnType<typeof useSurgicalReport> & { form: FormInstance };

function Harness() {
  const [form] = Form.useForm();
  hook = { ...useSurgicalReport("100", user, form), form };
  return <Form form={form} />;
}

const ticked = (specimenId: number) =>
  hook.form.getFieldValue(["diagnoses", specimenId, "is_active"]);

async function load(diags: unknown[], reports: unknown[]) {
  (SurgicalCaseService.getCaseById as ReturnType<typeof vi.fn>).mockResolvedValue(signedCase(reports));
  (SurgicalDiagnosisService.getDiagnosesByCase as ReturnType<typeof vi.fn>).mockResolvedValue(diags);
  render(<Harness />);
  await waitFor(() => expect(hook.surgicalCase?.id).toBe(100));
  await waitFor(() => expect(ticked(SPEC_A)).toBeDefined());
}

beforeEach(() => {
  vi.clearAllMocks();
  globalThis.URL.createObjectURL = vi.fn(() => "blob:preview");
});

describe("useSurgicalReport — Update Diagnosis in a new report", () => {
  it("ticks every specimen of a new report that hasn't been saved yet", async () => {
    await load(firstReport, [{ id: 1, status: "published", signers: [] }]);

    expect(ticked(SPEC_A)).toBe(true);
    expect(ticked(SPEC_B)).toBe(true);
  });

  it("keeps a specimen unticked once the new report was saved without it", async () => {
    await load(
      [...firstReport, diag(3, SPEC_A, 2, "draft", "Addendum")],
      [
        { id: 1, status: "published", signers: [] },
        { id: 2, status: "draft", signers: [] },
      ],
    );

    expect(ticked(SPEC_A)).toBe(true);
    expect(ticked(SPEC_B)).toBe(false);
  });

  it("refuses to save a new report with no specimen ticked", async () => {
    await load(firstReport, [{ id: 1, status: "published", signers: [] }]);
    act(() => {
      hook.form.setFieldValue(["diagnoses", SPEC_A, "is_active"], false);
      hook.form.setFieldValue(["diagnoses", SPEC_B, "is_active"], false);
    });

    await expect(hook.handleSaveAsIndividualDraft()).rejects.toThrow();
    expect(SurgicalDiagnosisService.bulkSaveDraft).not.toHaveBeenCalled();
  });

  it("saves a new report with one specimen ticked and says which", async () => {
    await load(firstReport, [{ id: 1, status: "published", signers: [] }]);
    act(() => {
      hook.form.setFieldValue(["diagnoses", SPEC_B, "is_active"], false);
    });

    await act(async () => {
      await hook.handleSaveAsIndividualDraft();
    });

    await waitFor(() => expect(SurgicalDiagnosisService.bulkSaveDraft).toHaveBeenCalled());
    const payload = (SurgicalDiagnosisService.bulkSaveDraft as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(payload.diagnoses[SPEC_A].is_active).toBe(true);
    expect(payload.diagnoses[SPEC_B].is_active).toBe(false);
  });
});
