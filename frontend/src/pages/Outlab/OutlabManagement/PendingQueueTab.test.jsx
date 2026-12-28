import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { PendingQueueTab } from "./PendingQueueTab";
import SurgicalBlockService from "../../../services/surgicalBlockService";
import SurgicalCaseService from "../../../services/surgicalCaseService";
import SurgicalBlockStainService from "../../../services/surgicalBlockStainService";
import NongyneStainService from "../../../services/nongyneStainService";
import api from "../../../services/httpClient";

vi.mock("../../../services/surgicalBlockService", () => ({ default: { getBlocks: vi.fn() } }));
vi.mock("../../../services/surgicalCaseService", () => ({ default: { getCases: vi.fn() } }));
vi.mock("../../../services/surgicalBlockStainService", () => ({ default: { createOutlabRun: vi.fn() } }));
vi.mock("../../../services/nongyneStainService", () => ({ default: { getPendingOutlab: vi.fn() } }));
vi.mock("../../../services/httpClient", () => ({ default: { get: vi.fn() } }));
vi.mock("../../../hooks/useAuth", () => ({ useAuth: () => ({ user: { full_name: "Dr. Test" } }) }));

const externalPendingStain = (overrides = {}) => ({
  id: 1,
  status: "pending",
  test: { is_external: true, name: "HPV DNA", category: "Molecular" },
  ...overrides,
});

const makeBlock = (overrides = {}) => ({
  id: 1,
  accession_no: "S26-00001",
  specimen_label: "A",
  block_no: 1,
  stains: [externalPendingStain()],
  ...overrides,
});

// A non-gyne outlab slide waiting to go out (GET /nongyne-stains/pending-outlab).
const nongyneStain = (overrides = {}) => ({
  id: 50,
  case_id: 7,
  accession_no: "N26-00007",
  hn: "HN-777",
  patient_name: "นาง สมศรี ใจดี",
  birth_date: null,
  scheme: "บัตรทอง",
  hospital: "Hospital A",
  is_cell_block: true,
  slide_no: 1,
  status: "pending",
  created_at: "2026-11-20T09:00:00",
  test: { id: 3, name: "CK7", category: "IHC", price_tier_1: 0 },
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: [{ id: 1, name: "Reference Lab A" }] });
  SurgicalCaseService.getCases.mockResolvedValue({ items: [] });
  NongyneStainService.getPendingOutlab.mockResolvedValue([]);
});

const chooseLabAndConfirm = async () => {
  const dialog = await screen.findByRole("dialog");
  // Select destination lab (antd Select renders its placeholder as text, not an <input placeholder>)
  fireEvent.mouseDown(within(dialog).getByText("Select destination lab"));
  fireEvent.click(await screen.findByTitle("Reference Lab A"));
  fireEvent.click(within(dialog).getByRole("button", { name: "Confirm Send" }));
};

describe("PendingQueueTab", () => {
  it("only shows blocks with at least one external+pending stain", async () => {
    SurgicalBlockService.getBlocks.mockResolvedValue({
      items: [
        makeBlock({ id: 1, accession_no: "S26-00001" }),
        makeBlock({
          id: 2,
          accession_no: "S26-00002",
          stains: [{ id: 2, status: "pending", test: { is_external: false, name: "H&E" } }],
        }),
        makeBlock({
          id: 3,
          accession_no: "S26-00003",
          stains: [{ id: 3, status: "stained", test: { is_external: true, name: "IHC" } }],
        }),
      ],
    });

    render(<PendingQueueTab onSent={vi.fn()} />);

    await waitFor(() => expect(screen.getByText("S26-00001")).toBeInTheDocument());
    expect(screen.queryByText("S26-00002")).not.toBeInTheDocument();
    expect(screen.queryByText("S26-00003")).not.toBeInTheDocument();
  });

  it("names the block as its sticker does on a site that letters blocks across the case", async () => {
    SurgicalBlockService.getBlocks.mockResolvedValue({
      items: [makeBlock({ specimen_label: "2", block_no: 1, block_code: "D" })],
    });
    render(<PendingQueueTab onSent={vi.fn()} />);

    expect(await screen.findByText("D")).toBeInTheDocument();
    expect(screen.queryByText("21")).not.toBeInTheDocument();
  });

  it("disables Send button until at least one block is selected", async () => {
    SurgicalBlockService.getBlocks.mockResolvedValue({ items: [makeBlock()] });
    render(<PendingQueueTab onSent={vi.fn()} />);
    await waitFor(() => expect(screen.getByText("S26-00001")).toBeInTheDocument());

    expect(screen.getByRole("button", { name: /Send Outlab \(0\)/i })).toBeDisabled();

    fireEvent.click(screen.getAllByRole("checkbox")[1]); // [0] is select-all header
    expect(screen.getByRole("button", { name: /Send Outlab \(1\)/i })).not.toBeDisabled();
  });

  it("shows the logged-in user's full_name as Operator in the dispatch modal", async () => {
    // Regression: this used to read user?.first_name / user?.last_name, neither
    // of which exists on the User type (only full_name does) — so "Operator:"
    // always rendered blank.
    SurgicalBlockService.getBlocks.mockResolvedValue({ items: [makeBlock()] });
    render(<PendingQueueTab onSent={vi.fn()} />);
    await waitFor(() => expect(screen.getByText("S26-00001")).toBeInTheDocument());
    fireEvent.click(screen.getAllByRole("checkbox")[1]);
    fireEvent.click(screen.getByRole("button", { name: /Send Outlab \(1\)/i }));

    const dialog = await screen.findByRole("dialog");
    // "Operator:" is a <strong> sibling of the name text, both inside one
    // antd <Text> span — assert on that containing span, not the <strong> alone.
    expect(within(dialog).getByText(/Operator:/).closest("span")).toHaveTextContent("Operator: Dr. Test");
  });

  it("warns instead of submitting when no destination lab is chosen", async () => {
    SurgicalBlockService.getBlocks.mockResolvedValue({ items: [makeBlock()] });
    render(<PendingQueueTab onSent={vi.fn()} />);
    await waitFor(() => expect(screen.getByText("S26-00001")).toBeInTheDocument());
    fireEvent.click(screen.getAllByRole("checkbox")[1]);
    fireEvent.click(screen.getByRole("button", { name: /Send Outlab \(1\)/i }));

    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm Send" }));

    await waitFor(() => expect(SurgicalBlockStainService.createOutlabRun).not.toHaveBeenCalled());
  });

  it("submits only the external+pending stain ids for selected blocks and resets on success", async () => {
    SurgicalBlockService.getBlocks.mockResolvedValue({
      items: [
        makeBlock({
          id: 1,
          accession_no: "S26-00001",
          stains: [
            externalPendingStain({ id: 10 }),
            { id: 11, status: "stained", test: { is_external: true, name: "Already sent" } },
          ],
        }),
      ],
    });
    SurgicalBlockStainService.createOutlabRun.mockResolvedValue({});
    const onSent = vi.fn();
    render(<PendingQueueTab onSent={onSent} />);
    await waitFor(() => expect(screen.getByText("S26-00001")).toBeInTheDocument());
    fireEvent.click(screen.getAllByRole("checkbox")[1]);
    fireEvent.click(screen.getByRole("button", { name: /Send Outlab \(1\)/i }));
    await chooseLabAndConfirm();

    await waitFor(() =>
      expect(SurgicalBlockStainService.createOutlabRun).toHaveBeenCalledWith({
        destination_lab: "Reference Lab A",
        stain_ids: [10], // only the pending one, not the already-stained id 11
        nongyne_stain_ids: [],
        tracking_number: undefined,
      }),
    );
    await waitFor(() => expect(onSent).toHaveBeenCalled());
  });

  it("lists a non-gyne case's outlab slides as one row with its own patient details", async () => {
    SurgicalBlockService.getBlocks.mockResolvedValue({ items: [] });
    NongyneStainService.getPendingOutlab.mockResolvedValue([
      nongyneStain({ id: 50 }),
      nongyneStain({ id: 51, slide_no: 2, test: { id: 4, name: "TTF-1", category: "IHC", price_tier_1: 0 } }),
    ]);
    render(<PendingQueueTab onSent={vi.fn()} />);

    const row = (await screen.findByText("N26-00007")).closest("tr");
    expect(within(row).getByText("Non-gyne")).toBeInTheDocument();
    expect(within(row).getByText("นาง สมศรี ใจดี")).toBeInTheDocument();
    expect(within(row).getByText("HN: HN-777")).toBeInTheDocument();
    expect(within(row).getByText("Hospital A")).toBeInTheDocument();
    expect(within(row).getByText("Cell block")).toBeInTheDocument();
    expect(within(row).getByText("CK7 (IHC)")).toBeInTheDocument();
    expect(within(row).getByText("TTF-1 (IHC)")).toBeInTheDocument();
    // No block, so no block timeline button.
    expect(within(row).queryByTitle("Block Timeline")).not.toBeInTheDocument();
    // The surgical accession lookup is never asked about a non-gyne case.
    expect(SurgicalCaseService.getCases).not.toHaveBeenCalled();
  });

  it("sends surgical and non-gyne slides together in one run", async () => {
    SurgicalBlockService.getBlocks.mockResolvedValue({
      items: [makeBlock({ id: 1, stains: [externalPendingStain({ id: 10 })] })],
    });
    NongyneStainService.getPendingOutlab.mockResolvedValue([nongyneStain({ id: 50 })]);
    SurgicalBlockStainService.createOutlabRun.mockResolvedValue({});
    render(<PendingQueueTab onSent={vi.fn()} />);
    await screen.findByText("N26-00007");

    fireEvent.click(screen.getAllByRole("checkbox")[0]); // select all: one block + one non-gyne case
    fireEvent.click(screen.getByRole("button", { name: /Send Outlab \(2\)/i }));
    await chooseLabAndConfirm();

    await waitFor(() =>
      expect(SurgicalBlockStainService.createOutlabRun).toHaveBeenCalledWith({
        destination_lab: "Reference Lab A",
        stain_ids: [10],
        nongyne_stain_ids: [50],
        tracking_number: undefined,
      }),
    );
  });

  it("keeps the surgical queue on screen when the non-gyne queue fails to load", async () => {
    SurgicalBlockService.getBlocks.mockResolvedValue({ items: [makeBlock()] });
    NongyneStainService.getPendingOutlab.mockRejectedValue(new Error("boom"));
    render(<PendingQueueTab onSent={vi.fn()} />);
    expect(await screen.findByText("S26-00001")).toBeInTheDocument();
  });
});
