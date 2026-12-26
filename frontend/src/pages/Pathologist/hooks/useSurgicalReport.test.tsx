import React from "react";
import { render, waitFor, act, screen, fireEvent } from "@testing-library/react";
import { Form, Modal, message, type FormInstance } from "antd";
import { useSurgicalReport } from "./useSurgicalReport";
import SurgicalDiagnosisService from "../../../services/surgicalDiagnosisService";
import SurgicalCaseService from "../../../services/surgicalCaseService";
import SurgicalReportService from "../../../services/surgicalReportService";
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
  default: {
    previewReportPdf: vi.fn().mockResolvedValue(new Blob(["pdf"])),
    finalizeAndSnapshot: vi.fn(),
  },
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
  return (
    <Form form={form}>
      {/* As on the page: a field named by the specimen's id, with a default. */}
      <Form.Item name={["diagnoses", SPEC_A, "is_active"]} initialValue={true} hidden>
        <input />
      </Form.Item>
    </Form>
  );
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

describe("useSurgicalReport — Update Type and its reason", () => {
  const published = { id: 1, status: "published", signers: [] };
  const second = (status: string) => [
    ...firstReport,
    {
      ...diag(3, SPEC_A, 2, status, "Revised"),
      revision_reason: "Slides were re-read",
    },
  ];
  const chosen = () => ({
    type: hook.form.getFieldValue("global_entry_type"),
    reason: hook.form.getFieldValue("global_revision_reason"),
  });
  const REVISED = { global_entry_type: "Revised", global_revision_reason: "Slides were re-read" };

  it("shows what the open draft was saved with, and sends it again", async () => {
    // The fields themselves are on the page only once their panel is opened.
    await load(second("draft"), [published, { id: 2, status: "draft", signers: [] }]);
    expect(chosen()).toEqual({ type: "Revised", reason: "Slides were re-read" });

    await act(async () => {
      await hook.handleSaveAsIndividualDraft();
      await hook.handleCompleteWorkflow();
    });

    const sent = (service: unknown) => (service as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(sent(SurgicalDiagnosisService.bulkSaveDraft)[0]).toMatchObject(REVISED);
    expect(sent(SurgicalReportService.finalizeAndSnapshot)[1]).toMatchObject(REVISED);
  });

  it("shows it while the report waits for approval", async () => {
    await load(second("signed"), [published, { id: 2, status: "pending_approval", signers: [] }]);

    expect(chosen()).toEqual({ type: "Revised", reason: "Slides were re-read" });
  });

  it.each([
    ["signed out", [published, { id: 2, status: "published", signers: [] }]],
    // Set back to work, with a signed report as its newest.
    ["pending diagnosis", [published, { id: 2, status: "published", signers: [] }]],
  ])("starts the report after a revised one as an addendum (%s)", async (status, reports) => {
    await load(second("signed"), reports);
    (SurgicalCaseService.getCaseById as ReturnType<typeof vi.fn>).mockResolvedValue({
      ...signedCase(reports),
      status,
    });
    await act(async () => {
      hook.form.setFieldsValue(REVISED);
      await hook.refresh();
    });

    expect(chosen()).toEqual({ type: "Addendum", reason: "" });
  });
});

describe("useSurgicalReport — a newer version saved by someone else", () => {
  const bulkSave = SurgicalDiagnosisService.bulkSaveDraft as ReturnType<typeof vi.fn>;
  const getDiagnoses = SurgicalDiagnosisService.getDiagnosesByCase as ReturnType<typeof vi.fn>;
  const getCase = SurgicalCaseService.getCaseById as ReturnType<typeof vi.fn>;
  const newerVersion = { response: { status: 412, data: { detail: "newer version" } } };
  const openCase = (signers: unknown[] = []) => ({
    ...signedCase([{ id: 1, status: "draft", signers }]),
    status: "pending diagnosis",
  });
  const draft = (id: number, specimenId: number) => diag(id, specimenId, 1, "draft", "Original");
  const text = (specimenId: number) => hook.form.getFieldValue(["diagnoses", specimenId, "diagnosis"]);
  const type = (value: string) =>
    act(() => hook.form.setFieldValue(["diagnoses", SPEC_A, "diagnosis"], value));

  // Resolves with the outcome, or with the error the save rejected with.
  const save = () => {
    let done!: Promise<unknown>;
    act(() => {
      done = hook.handleSaveAsIndividualDraft().catch((e: unknown) => e);
    });
    return done;
  };
  const choose = async (label: string) => {
    const button = await screen.findByRole("button", { name: label });
    await act(async () => {
      fireEvent.click(button);
    });
  };

  beforeEach(async () => {
    bulkSave.mockReset().mockResolvedValue({ latest_diagnosis_id: 5 });
    vi.spyOn(message, "warning").mockImplementation(() => undefined as never);
    vi.spyOn(message, "error").mockImplementation(() => undefined as never);
    vi.spyOn(message, "success").mockImplementation(() => undefined as never);
    await load([draft(3, SPEC_A), draft(4, SPEC_B)], []);
    getCase.mockResolvedValue(openCase());
  });
  afterEach(() => {
    act(() => Modal.destroyAll());
    document.querySelectorAll(".ant-modal-root").forEach((n) => n.remove());
    vi.restoreAllMocks();
  });

  it("sends which version it loaded, and the new one after each save", async () => {
    getDiagnoses.mockResolvedValue([draft(8, SPEC_A), draft(7, SPEC_B)]);

    await act(async () => expect(await save()).toBe("saved"));
    await act(async () => expect(await save()).toBe("saved"));

    expect(bulkSave.mock.calls.map(([payload]) => payload.base_diagnosis_id)).toEqual([4, 8]);
  });

  it("keeps what is typed while a save runs", async () => {
    let finish!: (value: unknown) => void;
    bulkSave.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    getDiagnoses.mockResolvedValue([draft(8, SPEC_A), draft(7, SPEC_B)]);

    const done = save();
    type("<p>typed meanwhile</p>");
    await act(async () => {
      finish({ latest_diagnosis_id: 8 });
      expect(await done).toBe("saved");
    });
    expect(text(SPEC_A)).toBe("<p>typed meanwhile</p>");

    await act(async () => expect(await save()).toBe("saved"));
    expect(bulkSave.mock.calls[1][0]).toMatchObject({
      base_diagnosis_id: 8,
      diagnoses: { [SPEC_A]: { diagnosis: "<p>typed meanwhile</p>" } },
    });
    // Nothing typed during that one: the form follows the server.
    expect(text(SPEC_A)).toBe("<p>diag 8</p>");
  });

  it("sends 0 for a case nobody has written yet", async () => {
    getDiagnoses.mockResolvedValue([]);
    await act(async () => {
      await hook.refresh();
    });
    await act(async () => expect(await save()).toBe("saved"));

    expect(bulkSave.mock.calls[0][0].base_diagnosis_id).toBe(0);
  });

  it("loads the newer version, with nothing left of the text typed here", async () => {
    type("<p>mine</p>");
    act(() => hook.form.setFieldValue(["diagnoses", SPEC_B, "diagnosis"], "<p>mine too</p>"));
    bulkSave.mockRejectedValueOnce(newerVersion);
    // The newer version says nothing about specimen B.
    getDiagnoses.mockResolvedValue([draft(9, SPEC_A)]);

    const done = save();
    await choose("Load the newer version");

    await act(async () => expect(await done).toBe("reloaded"));
    expect(text(SPEC_A)).toBe("<p>diag 9</p>");
    expect(text(SPEC_B)).toBeUndefined();
    expect(bulkSave).toHaveBeenCalledTimes(1);
    expect(hook.newerVersionExists).toBe(false);
  });

  it("can still save after the typed text was discarded", async () => {
    type("<p>mine</p>");
    await act(async () => {
      await hook.discardEdits();
    });
    expect(text(SPEC_A)).toBe("<p>diag 3</p>");

    await act(async () => expect(await save()).toBe("saved"));
    expect(Object.keys(bulkSave.mock.calls[0][0].diagnoses)).toEqual([String(SPEC_A), String(SPEC_B)]);
    expect(bulkSave.mock.calls[0][0].gross_descriptions).toEqual({});
  });

  it("keeps the text and stays unsaved on Keep Editing", async () => {
    type("<p>mine</p>");
    bulkSave.mockRejectedValueOnce(newerVersion);

    const done = save();
    await choose("Keep Editing");

    await act(async () => expect(await done).toBe(newerVersion));
    expect(text(SPEC_A)).toBe("<p>mine</p>");
    expect(hook.newerVersionExists).toBe(true);
    // The dialog has said it; no error on top.
    expect(message.error).not.toHaveBeenCalled();
  });

  it("replaces the newer version only when told to", async () => {
    type("<p>mine</p>");
    bulkSave.mockRejectedValueOnce(newerVersion);
    getDiagnoses.mockResolvedValue([draft(9, SPEC_A)]);

    const done = save();
    await screen.findByRole("button", { name: "Replace it with mine" });
    expect(bulkSave).toHaveBeenCalledTimes(1);
    await choose("Replace it with mine");

    await act(async () => expect(await done).toBe("saved"));
    expect(bulkSave.mock.calls[1][0]).toMatchObject({
      base_diagnosis_id: 9,
      diagnoses: { [SPEC_A]: { diagnosis: "<p>mine</p>" } },
    });
  });

  describe("gross text", () => {
    const withGross = (a: string, b: string) => {
      const record = openCase();
      record.specimens = record.specimens.map((s, i) => ({ ...s, gross_description: [a, b][i] }));
      return record;
    };
    const gross = (specimenId: number) => hook.form.getFieldValue(["gross_descriptions", specimenId]);
    const typeGross = (value: string) =>
      act(() => hook.form.setFieldValue(["gross_descriptions", SPEC_A], value));

    beforeEach(async () => {
      getCase.mockResolvedValue(withGross("old A", "old B"));
      await act(async () => {
        await hook.refresh();
      });
      expect(gross(SPEC_A)).toBe("old A");
    });

    it("sends only the text edited here, with what the page had loaded", async () => {
      typeGross("mine A");
      await act(async () => expect(await save()).toBe("saved"));

      expect(bulkSave.mock.calls[0][0]).toMatchObject({
        gross_descriptions: { [SPEC_A]: "mine A" },
        base_gross_descriptions: { [SPEC_A]: "old A", [SPEC_B]: "old B" },
      });
      expect(bulkSave.mock.calls[0][0].gross_descriptions).not.toHaveProperty(String(SPEC_B));
    });

    it("shows what the gross room wrote during a save, under the text typed meanwhile", async () => {
      let finish!: (v: unknown) => void;
      bulkSave.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
      const done = save();
      typeGross("mine A");
      getCase.mockResolvedValue(withGross("old A", "theirs B"));
      await act(async () => {
        finish({ latest_diagnosis_id: 8 });
        expect(await done).toBe("saved");
      });
      expect(gross(SPEC_A)).toBe("mine A");
      expect(gross(SPEC_B)).toBe("theirs B");

      await act(async () => expect(await save()).toBe("saved"));
      expect(bulkSave.mock.calls[1][0].gross_descriptions).toEqual({ [SPEC_A]: "mine A" });
    });

    it("replaces a newer text only when told to, and only the one edited here", async () => {
      typeGross("mine A");
      bulkSave.mockRejectedValueOnce(newerVersion);
      getCase.mockResolvedValue(withGross("theirs A", "theirs B"));

      const done = save();
      await choose("Replace it with mine");

      await act(async () => expect(await done).toBe("saved"));
      expect(bulkSave.mock.calls[1][0]).toMatchObject({
        base_gross_descriptions: { [SPEC_A]: "theirs A", [SPEC_B]: "theirs B" },
      });
      expect(bulkSave.mock.calls[1][0].gross_descriptions).toEqual({ [SPEC_A]: "mine A" });
    });

    it("names the text it shows at sign-out", async () => {
      const finalize = SurgicalReportService.finalizeAndSnapshot as ReturnType<typeof vi.fn>;
      finalize.mockResolvedValueOnce({});
      await act(async () => {
        await hook.handleCompleteWorkflow();
      });
      expect(finalize.mock.calls[0][1]).toMatchObject({
        gross_descriptions: {},
        base_gross_descriptions: { [SPEC_A]: "old A", [SPEC_B]: "old B" },
      });
    });
  });

  it("offers no overwrite at sign-out", async () => {
    (SurgicalReportService.finalizeAndSnapshot as ReturnType<typeof vi.fn>).mockRejectedValueOnce(
      newerVersion,
    );
    const onReloaded = vi.fn();
    let done!: Promise<boolean>;
    act(() => {
      done = hook.handleCompleteWorkflow(undefined, undefined, onReloaded);
    });
    await screen.findByRole("button", { name: "Load the newer version" });
    expect(screen.queryByRole("button", { name: "Replace it with mine" })).not.toBeInTheDocument();
    expect(
      (SurgicalReportService.finalizeAndSnapshot as ReturnType<typeof vi.fn>).mock.calls[0][1],
    ).toMatchObject({ base_diagnosis_id: 4 });

    await choose("Load the newer version");
    await act(async () => expect(await done).toBe(false));
    expect(onReloaded).toHaveBeenCalled();
  });

  it("does not pass a failed save off as saved", async () => {
    const failed = { response: { status: 423, data: { detail: "Waiting for approval." } } };
    bulkSave.mockRejectedValueOnce(failed);

    await act(async () => expect(await save()).toBe(failed));

    expect(message.warning).toHaveBeenCalledWith(
      expect.objectContaining({ content: "Waiting for approval." }),
    );
    expect(message.success).not.toHaveBeenCalled();
  });

  it("names the people whose signature came off", async () => {
    const signer = (signed_at: string | null) => ({
      user_id: 2, role: "primary", diagnosis_order: 1, signed_at,
    });
    const users = (await import("../../../services/userService")).default;
    (users.getUsers as ReturnType<typeof vi.fn>).mockResolvedValue([{ id: 2, full_name: "Dr. Beta" }]);
    getCase.mockResolvedValue(openCase([signer("2026-12-26T09:00:00")]));
    await act(async () => {
      await hook.refresh();
    });

    // The same signature is still there: nothing to say.
    await act(async () => expect(await save()).toBe("saved"));
    expect(message.warning).not.toHaveBeenCalled();

    getCase.mockResolvedValue(openCase([signer(null)]));
    await act(async () => expect(await save()).toBe("saved"));
    expect(message.warning).toHaveBeenCalledWith(
      expect.objectContaining({ content: expect.stringContaining("sign again: Dr. Beta") }),
    );
    (users.getUsers as ReturnType<typeof vi.fn>).mockResolvedValue([]);
  });
});
