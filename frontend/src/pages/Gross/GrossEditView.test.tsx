import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App as AntdApp, Button, Form, Input, Modal } from "antd";
import GrossEditView from "./GrossEditView";
import { ThemeProvider } from "../../contexts/ThemeContext";
import GrossExaminationService from "../../services/grossExaminationService";
import SurgicalCaseService from "../../services/surgicalCaseService";
import SurgicalSpecimenService from "../../services/surgicalSpecimenService";
import type { SurgicalCase } from "../../types/surgical";

vi.mock("../../services/grossExaminationService", () => ({ default: { updateCase: vi.fn() } }));
vi.mock("../../services/surgicalCaseService", () => ({ default: { getCaseById: vi.fn() } }));
vi.mock("../../services/surgicalSpecimenService", () => ({
  default: { updateGrossDescription: vi.fn(), saveGrossDescriptionDraft: vi.fn() },
}));
vi.mock("../../hooks/useAuth", () => ({ useAuth: () => ({ updateUser: vi.fn() }) }));
vi.mock("./hooks/useGrossImages", () => ({
  useGrossImages: () => ({
    grossImages: [], fetchImagesAllSpecimens: vi.fn(), handleCaptureAndUpload: vi.fn(), handleDeleteImage: vi.fn(),
  }),
}));
vi.mock("./components/GrossImageCaptureModal", () => ({ default: () => null }));
vi.mock("./components/GrossImageGallery", () => ({ default: () => null }));
vi.mock("./components/GrossingAssistModal", () => ({ default: () => null }));
vi.mock("./components/GrossFinalizeSection", () => ({ default: () => null }));
vi.mock("../../components/PatientInfoCard", () => ({ default: () => null }));
vi.mock("../../components/SpecimenManagerSection/SpecimenManagerSection", () => ({ default: () => null }));
vi.mock("../../components/ClinicalInfoSection", () => ({
  default: () => <Form.Item name="clinical_diagnosis"><Input aria-label="clinical" /></Form.Item>,
}));
// The real one wraps a rich text editor; what matters is the field it edits.
vi.mock("../../components/GrossDescription/GrossDescriptionSection", () => ({
  default: ({ specimens, onTemplateUpdate }: {
    specimens: { id: number; specimen_label: string }[];
    onTemplateUpdate: (id: number, text: string) => void;
  }) => (
    <>
      {specimens.map((s) => (
        <div key={s.id}>
          <Form.Item name={["gross_descriptions", s.id]}>
            <Input aria-label={`gross ${s.specimen_label}`} />
          </Form.Item>
          <Button onClick={() => onTemplateUpdate(s.id, "from template")}>
            template {s.specimen_label}
          </Button>
        </div>
      ))}
    </>
  ),
}));

const getCase = vi.mocked(SurgicalCaseService.getCaseById);
const saveDraft = vi.mocked(SurgicalSpecimenService.saveGrossDescriptionDraft);
const saveFinal = vi.mocked(SurgicalSpecimenService.updateGrossDescription);
const updateCase = vi.mocked(GrossExaminationService.updateCase);

const A = 11;
const B = 12;

/** What the server has. The mocked services read and write it, with the 412 of
 * the real one. */
let server: SurgicalCase;
const specimenOf = (id: number | string) => server.specimens!.find((s) => String(s.id) === String(id))!;
const refused = { response: { status: 412 } };

const makeCase = (): SurgicalCase =>
  ({
    id: 5,
    accession_no: "S26-00005",
    status: "in progress",
    clinical_diagnosis: "breast mass",
    gross_at: "2026-12-01T03:00:00Z",
    gross_examiner_id: 3,
    pathologist_id: 4,
    specimens: [A, B].map((id, i) => ({
      id,
      specimen_label: String(i + 1),
      gross_description: `text ${i + 1}`,
      blocks: [{ id, block_code: "A", tissue_count: 1 }],
      updated_by_user: { id: 9, full_name: "Dr. Colleague" },
    })),
  }) as unknown as SurgicalCase;

const field = (label: string) => screen.getByLabelText<HTMLInputElement>(label);
const type = (label: string, value: string) => fireEvent.change(field(label), { target: { value } });
// By text, not getByRole: that asks jsdom for the computed style of every
// button and its parents, which on this page now and then takes 5 s for one
// lookup (18 s on CI) instead of 40 ms.
const buttonOf = (text: HTMLElement) => text.closest("button")!;
// Not counting a dialog that is closing: jsdom never ends its fade, so it stays
// in the page and would be taken for the one that opens next.
const onScreen = (name: RegExp | string) =>
  waitFor(() => {
    const open = screen.getAllByText(name).filter((el) => !el.closest(".ant-zoom-leave"));
    expect(open).toHaveLength(1);
    return open[0];
  });
const press = async (name: RegExp | string) => {
  const button = buttonOf(await onScreen(name));
  await waitFor(() => expect(button).not.toHaveClass("ant-btn-loading"));
  await act(async () => { fireEvent.click(button); });
};
const unsaved = () => screen.queryByText("● Unsaved");
const caseSent = () => JSON.parse(JSON.stringify(updateCase.mock.calls.at(-1)![1]));

const open = async (listed: SurgicalCase = makeCase()) => {
  const onBack = vi.fn();
  render(
    <ThemeProvider>
      <AntdApp>
        <GrossEditView activeCase={listed} onBack={onBack} onCaseSaved={vi.fn()} users={[]} settings={null} />
      </AntdApp>
    </ThemeProvider>,
  );
  await waitFor(() => expect(field("gross 1").value).toBe(specimenOf(A).gross_description));
  return { onBack };
};

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.setItem("user", JSON.stringify({ id: 1 }));
  server = makeCase();
  getCase.mockImplementation(async () => structuredClone(server));
  const store = async (id: number | string, body: { gross_description?: string | null; base_gross_description?: string }) => {
    const specimen = specimenOf(id);
    if (![body.base_gross_description, body.gross_description].includes(specimen.gross_description ?? "")) throw refused;
    specimen.gross_description = body.gross_description;
    return structuredClone(specimen);
  };
  saveDraft.mockImplementation(store as never);
  saveFinal.mockImplementation(store as never);
  updateCase.mockImplementation((async (_id: number, body: object) => {
    server = { ...server, ...JSON.parse(JSON.stringify(body)) };
    return server;
  }) as never);
});
afterEach(() => {
  act(() => Modal.destroyAll());
  document.querySelectorAll(".ant-modal-root").forEach((n) => n.remove());
});

describe("GrossEditView saving", () => {
  it("opens with the text on record, not the one the list was loaded with", async () => {
    const listed = makeCase();
    specimenOf(A).gross_description = "written after the list loaded";
    await open(listed);
    expect(field("gross 1").value).toBe("written after the list loaded");
  });

  it("sends only what was edited here", async () => {
    await open();
    type("gross 1", "mine");
    // Meanwhile a colleague saves the other specimen and the clinical diagnosis
    specimenOf(B).gross_description = "theirs";
    server.clinical_diagnosis = "breast mass, left";

    await press("Save Draft");

    await waitFor(() => expect(unsaved()).not.toBeInTheDocument());
    expect(saveDraft.mock.calls).toEqual([
      [String(A), { gross_description: "mine", base_gross_description: "text 1" }],
    ]);
    expect(caseSent()).toEqual({ status: "in progress" });
    expect(field("gross 2").value).toBe("theirs");
    expect(field("clinical").value).toBe("breast mass, left");
  });

  it("sends an edited case field, and the examiner and time it filled in itself", async () => {
    server.gross_examiner_id = undefined;
    server.gross_at = undefined;
    await open();
    type("clinical", "right breast mass");

    await press("Save Draft");

    await waitFor(() => expect(updateCase).toHaveBeenCalled());
    expect(caseSent()).toEqual({
      status: "in progress",
      clinical_diagnosis: "right breast mass",
      gross_examiner_id: 1,
      gross_at: expect.stringMatching(/^\d{4}-/),
    });
    expect(saveDraft).not.toHaveBeenCalled();
  });

  it("keeps what is typed while a save is running, as unsaved", async () => {
    await open();
    type("gross 1", "first");
    let finish!: () => void;
    const store = saveDraft.getMockImplementation()!;
    saveDraft.mockImplementationOnce(async (...args) => {
      await new Promise<void>((resolve) => { finish = resolve; });
      return store(...args);
    });

    await press("Save Draft");
    await waitFor(() => expect(saveDraft).toHaveBeenCalled());
    type("gross 1", "first and second");
    await act(async () => finish());

    await waitFor(() => expect(updateCase).toHaveBeenCalled());
    await waitFor(() => expect(buttonOf(screen.getByText("Save Draft"))).not.toHaveClass("ant-btn-loading"));
    expect(field("gross 1").value).toBe("first and second");
    expect(unsaved()).toBeInTheDocument();

    await press("Save Draft");
    await waitFor(() => expect(specimenOf(A).gross_description).toBe("first and second"));
  });

  it("counts a filled-in template as unsaved", async () => {
    await open();
    await press("template 2");
    expect(unsaved()).toBeInTheDocument();
  });
});

describe("GrossEditView when a colleague saved the same specimen", () => {
  // Saved between this page's re-read of the case and its own save.
  const colleagueSaves = (save: typeof saveDraft) => {
    const store = save.getMockImplementation()!;
    save.mockImplementationOnce(async (...args) => {
      specimenOf(A).gross_description = "theirs";
      return store(...args);
    });
  };

  it("asks, showing whose text it is, and replaces it only when told to", async () => {
    await open();
    type("gross 1", "mine");
    colleagueSaves(saveDraft);

    await press("Save Draft");
    expect(await screen.findByText("theirs")).toBeInTheDocument();
    expect(screen.getByText(/Dr\. Colleague saved it/)).toBeInTheDocument();
    expect(specimenOf(A).gross_description).toBe("theirs");

    await press("Replace it with mine");
    await waitFor(() => expect(specimenOf(A).gross_description).toBe("mine"));
    await waitFor(() => expect(unsaved()).not.toBeInTheDocument());
  });

  it("takes the saved text", async () => {
    await open();
    type("gross 1", "mine");
    colleagueSaves(saveDraft);

    await press("Save Draft");
    await press("Use the saved text");

    await waitFor(() => expect(field("gross 1").value).toBe("theirs"));
    await waitFor(() => expect(unsaved()).not.toBeInTheDocument());
    expect(specimenOf(A).gross_description).toBe("theirs");
  });

  it("keeps the typed text unsaved on Keep Editing, and saves the other specimen", async () => {
    await open();
    type("gross 1", "mine");
    type("gross 2", "mine too");
    colleagueSaves(saveDraft);

    await press("Save Draft");
    await press("Keep Editing");

    await waitFor(() => expect(specimenOf(B).gross_description).toBe("mine too"));
    await waitFor(() => expect(updateCase).toHaveBeenCalled());
    expect(field("gross 1").value).toBe("mine");
    expect(specimenOf(A).gross_description).toBe("theirs");
    expect(unsaved()).toBeInTheDocument();

    // Still asked on the next save, not written over.
    await press("Save Draft");
    expect(await onScreen("Replace it with mine")).toBeInTheDocument();
    expect(specimenOf(A).gross_description).toBe("theirs");
  });

  it.each(["Use the saved text", "Keep Editing"])(
    "does not mark the case grossed after %s",
    async (choice) => {
      const { onBack } = await open();
      type("gross 1", "mine");
      colleagueSaves(saveFinal);

      await press("Finalize");
      await press(choice);

      await waitFor(() => expect(buttonOf(screen.getByText("Finalize"))).not.toHaveClass("ant-btn-loading"));
      expect(updateCase).not.toHaveBeenCalled();
      expect(onBack).not.toHaveBeenCalled();
    },
  );

  it("finalizes when nobody else has written", async () => {
    const { onBack } = await open();
    type("gross 1", "mine");

    await press("Finalize");

    await waitFor(() => expect(onBack).toHaveBeenCalled());
    expect(specimenOf(A).gross_description).toBe("mine");
    expect(caseSent()).toEqual({ is_grossed: true, status: "grossed" });
  });
});
