import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { App as AntdApp } from "antd";
import EditSlideStorageBatch from ".";
import SlideStorageService from "../../../../services/slideStorageService";
import type { SlideStorageRunResponse } from "../../../../types/slideStorage";

vi.mock("../../../../services/slideStorageService", () => ({
  default: { getPendingSlidesTree: vi.fn(), updateRun: vi.fn() },
}));

const mocked = (fn: unknown) => fn as ReturnType<typeof vi.fn>;

const storedSlide = (id: number, slideNo: number, extra: object = {}) => ({
  id,
  run_id: 5,
  stain_id: 10 + slideNo,
  stored_at: "2026-12-01T09:00:00",
  storage_location: "Drawer 1",
  remark: undefined,
  stain: {
    id: 10 + slideNo,
    slide_no: slideNo,
    test: { name: "H&E" },
    block: { block_code: "A1", specimen: { case: { accession_no: "S26-00100" } } },
  },
  ...extra,
});

const RUN: SlideStorageRunResponse = {
  id: 5,
  run_no: "S-STORE-20261201-001",
  started_at: "2026-12-01T09:00:00",
  user_id: 7,
  operator: { id: 7, full_name: "Tech" },
  stain_category: "HE",
  remark: "first pass",
  details: [
    storedSlide(101, 1),
    storedSlide(102, 2),
    storedSlide(103, 3, { discard_status: true }),
  ],
};

const PENDING_TREE = [
  {
    key: "case-1",
    id: 1,
    code: "S26-00123",
    isCase: true,
    children: [
      {
        key: 21,
        id: 21,
        code: "S26-00123 A1 (H&E #1)",
        isCase: false,
        barcodes: ["BKK01-SBS-21", "SBS-21", "S26-00123A01"],
      },
    ],
  },
];

// Row labels carry the accession: cytology slides of different cases all
// read "PAP #1" on their own.
const SLIDE_1 = "S26-00100 A1 (Slide #1) — H&E";
const SLIDE_2 = "S26-00100 A1 (Slide #2) — H&E";
const SLIDE_3 = "S26-00100 A1 (Slide #3) — H&E";

const onSaved = vi.fn<(run: SlideStorageRunResponse) => void>();

beforeEach(() => {
  vi.clearAllMocks();
  mocked(SlideStorageService.getPendingSlidesTree).mockResolvedValue(PENDING_TREE);
  mocked(SlideStorageService.updateRun).mockImplementation(async (id: number) => ({
    ...RUN,
    id,
  }));
});

// Modal.confirm mounts outside the rendered tree, and a closed one stays in
// the DOM through its leave animation — into the next test. Queries for the
// page's own buttons are scoped to the page so that copy is never matched.
let page: HTMLElement;

const renderEdit = (run: SlideStorageRunResponse = RUN) => {
  const result = render(
    <AntdApp>
      <EditSlideStorageBatch run={run} stainCategory="HE" onBack={vi.fn()} onSaved={onSaved} />
    </AntdApp>,
  );
  page = result.container;
  return result;
};

const saveButton = () => within(page).getByRole("button", { name: /Save Changes/i });

const scan = async (value: string) => {
  const input = await screen.findByPlaceholderText(/Scan a slide barcode/i);
  fireEvent.change(input, { target: { value } });
  fireEvent.keyDown(input, { key: "Enter" });
  fireEvent.keyUp(input, { key: "Enter" });
};

describe("EditSlideStorageBatch", () => {
  it("starts from what was stored, with nothing to save", async () => {
    renderEdit();
    await waitFor(() => expect(SlideStorageService.getPendingSlidesTree).toHaveBeenCalledWith("HE"));

    expect(screen.getByLabelText(`Location for ${SLIDE_1}`)).toHaveValue("Drawer 1");
    expect(screen.getByLabelText("Batch remark")).toHaveValue("first pass");
    expect(saveButton()).toBeDisabled();
  });

  it("sends only the slide whose location changed", async () => {
    renderEdit();
    fireEvent.change(screen.getByLabelText(`Location for ${SLIDE_1}`), {
      target: { value: "Cabinet B" },
    });
    fireEvent.click(saveButton());

    await waitFor(() =>
      expect(SlideStorageService.updateRun).toHaveBeenCalledWith(5, {
        details: [{ id: 101, storage_location: "Cabinet B", remark: "" }],
      }),
    );
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it("sends the batch remark on its own", async () => {
    renderEdit();
    fireEvent.change(screen.getByLabelText("Batch remark"), { target: { value: "recounted" } });
    fireEvent.click(saveButton());

    await waitFor(() =>
      expect(SlideStorageService.updateRun).toHaveBeenCalledWith(5, { remark: "recounted" }),
    );
  });

  it("asks before taking a stored slide out of the batch", async () => {
    renderEdit();
    fireEvent.click(screen.getByRole("button", { name: `Remove ${SLIDE_2}` }));
    expect(screen.getByText("Will be removed")).toBeInTheDocument();

    fireEvent.click(saveButton());
    const dialog = await screen.findByRole("dialog", { name: /Take 1 slide/ });
    // antd renders a confirm's title twice (one copy labels the dialog), so
    // check the body, which says where the slide goes.
    expect(within(dialog).getByText(/back to the pending storage queue/)).toBeInTheDocument();
    expect(SlideStorageService.updateRun).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole("button", { name: /Save Changes/i }));
    await waitFor(() =>
      expect(SlideStorageService.updateRun).toHaveBeenCalledWith(5, { remove_detail_ids: [102] }),
    );
  });

  it("undoes a removal before saving", async () => {
    renderEdit();
    fireEvent.click(screen.getByRole("button", { name: `Remove ${SLIDE_2}` }));
    fireEvent.click(screen.getByRole("button", { name: /Undo/i }));

    expect(screen.queryByText("Will be removed")).not.toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
  });

  it("adds a pending slide scanned into the batch", async () => {
    renderEdit();
    await scan("BKK01-SBS-21");

    expect(await screen.findByText("S26-00123 A1 (H&E #1)")).toBeInTheDocument();
    expect(screen.getByText("New")).toBeInTheDocument();

    fireEvent.click(saveButton());
    await waitFor(() =>
      expect(SlideStorageService.updateRun).toHaveBeenCalledWith(5, {
        add_items: [{ stain_id: 21, storage_location: "", remark: "" }],
      }),
    );
  });

  it("reports a scan that is not in the pending queue", async () => {
    renderEdit();
    await scan("S26-99999A01");

    expect(await screen.findByText("Slide not found in pending storage queue")).toBeInTheDocument();
  });

  it("leaves a disposed slide alone", () => {
    renderEdit();

    expect(screen.getByLabelText(`Location for ${SLIDE_3}`)).toBeDisabled();
    expect(screen.queryByRole("button", { name: `Remove ${SLIDE_3}` })).not.toBeInTheDocument();
    expect(screen.getByText("Disposed")).toBeInTheDocument();
  });

  it("will not empty the batch", async () => {
    renderEdit({ ...RUN, details: [storedSlide(101, 1)] });
    fireEvent.click(screen.getByRole("button", { name: `Remove ${SLIDE_1}` }));
    fireEvent.click(saveButton());

    expect(
      await screen.findByText("A storage batch must keep at least one slide"),
    ).toBeInTheDocument();
    expect(SlideStorageService.updateRun).not.toHaveBeenCalled();
  });

  it("shows why the server refused the change", async () => {
    mocked(SlideStorageService.updateRun).mockRejectedValue({
      response: { data: { detail: "สไลด์ถูกจัดเก็บไว้แล้ว" } },
    });
    renderEdit();
    fireEvent.change(screen.getByLabelText("Batch remark"), { target: { value: "x" } });
    fireEvent.click(saveButton());

    expect(await screen.findByText("Save failed: สไลด์ถูกจัดเก็บไว้แล้ว")).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("is read-only for a disposed batch", () => {
    renderEdit({ ...RUN, discard_status: true });

    expect(screen.getByText(/has been disposed and can no longer be edited/)).toBeInTheDocument();
    expect(within(page).queryByRole("button", { name: /Save Changes/i })).not.toBeInTheDocument();
    expect(SlideStorageService.getPendingSlidesTree).not.toHaveBeenCalled();
  });
});
