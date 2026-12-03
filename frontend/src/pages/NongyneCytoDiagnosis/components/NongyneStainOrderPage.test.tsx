import React from "react";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import NongyneStainOrderPage, { toStainOrderCaseInfo } from "./NongyneStainOrderPage";
import AnatomicalPathologyTestService, { AnatomicalPathologyTest } from "../../../services/anatomicalTestService";
import NongyneStainService from "../../../services/nongyneStainService";
import StainPanelService, { StainPanel } from "../../../services/stainPanelService";
import NotificationRuleService from "../../../services/notificationRuleService";
import type { NongyneCytologyCase } from "../../../types/nongyne";

vi.mock("../../../services/anatomicalTestService", () => ({
  default: { getAllTests: vi.fn() },
}));
vi.mock("../../../services/nongyneStainService", () => ({
  default: { getByCaseId: vi.fn(), create: vi.fn(), delete: vi.fn() },
}));
vi.mock("../../../services/stainPanelService", () => ({
  default: { getPanels: vi.fn() },
}));
vi.mock("../../../services/notificationRuleService", () => ({
  default: { triggerEvent: vi.fn() },
}));
// Covered in ManageStainPanelsModal.test.tsx; a black box here.
vi.mock("../../Pathologist/SurgicalDiagnosisReportForm/components/BlockGridView/ManageStainPanelsModal", () => ({
  default: ({ open, stainOrderTests }: { open: boolean; stainOrderTests: AnatomicalPathologyTest[] }) =>
    open ? (
      <div data-testid="mock-manage-panels-modal">{stainOrderTests.map((t) => t.name).join(",")}</div>
    ) : null,
}));

const mockGetAllTests = AnatomicalPathologyTestService.getAllTests as ReturnType<typeof vi.fn>;
const mockGetByCaseId = NongyneStainService.getByCaseId as ReturnType<typeof vi.fn>;
const mockCreate = NongyneStainService.create as ReturnType<typeof vi.fn>;
const mockDelete = NongyneStainService.delete as ReturnType<typeof vi.fn>;
const mockGetPanels = StainPanelService.getPanels as ReturnType<typeof vi.fn>;
const mockTriggerEvent = NotificationRuleService.triggerEvent as ReturnType<typeof vi.fn>;

const makeTest = (overrides: Partial<AnatomicalPathologyTest> = {}): AnatomicalPathologyTest => ({
  id: 1,
  name: "Pap",
  category: "Cytology",
  price_tier_1: 100,
  is_external: false,
  ...overrides,
});

const stain = (id: number, slide_no: number, test: object, status = "pending") => ({
  id,
  case_id: 7,
  test_id: (test as { id: number }).id,
  slide_no,
  status,
  is_printed: false,
  test,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
});

const baseProps = {
  open: true,
  caseId: 7,
  caseInfo: { accession_no: "N26-00123", hn: "1234567", name: "นาย สมชาย ใจดี", clinician: "Dr. A" },
  onClose: vi.fn(),
  onChanged: vi.fn(),
};

beforeEach(() => {
  vi.clearAllMocks();
  mockGetAllTests.mockResolvedValue({
    data: [
      makeTest({ id: 1, name: "Pap", category: "Cytology" }),
      makeTest({ id: 2, name: "CK7", category: "IHC" }),
      makeTest({ id: 3, name: "PAS", category: "Special Stain" }),
      makeTest({ id: 4, name: "GMS", category: "Histochem" }),
      makeTest({ id: 5, name: "EGFR", category: "Molecular" }),
      makeTest({ id: 6, name: "H&E", category: "Histochem", system_code: "HE_ROUTINE" }),
      makeTest({ id: 8, name: "TTF-1", category: "IHC", is_external: true }),
    ],
  });
  // The case already has its routine Pap slides 1–2
  mockGetByCaseId.mockResolvedValue([
    stain(50, 1, { id: 1, name: "Pap", category: "Cytology" }, "stained"),
    stain(51, 2, { id: 1, name: "Pap", category: "Cytology" }, "stained"),
  ]);
  mockGetPanels.mockResolvedValue([]);
  mockCreate.mockImplementation((payload) => Promise.resolve({ id: 100 + payload.test_id, ...payload }));
  mockDelete.mockResolvedValue(undefined);
  mockTriggerEvent.mockResolvedValue({ success: true, detail: "ok" });
});

describe("NongyneStainOrderPage", () => {
  it("renders nothing when closed", () => {
    const { container } = render(<NongyneStainOrderPage {...baseProps} open={false} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the case in the header", async () => {
    render(<NongyneStainOrderPage {...baseProps} />);
    expect(await screen.findByText("N26-00123")).toBeInTheDocument();
    expect(screen.getByText("1234567")).toBeInTheDocument();
    expect(screen.getByText("นาย สมชาย ใจดี")).toBeInTheDocument();
  });

  it("offers IHC and special stains only — not routine cytology, H&E or Molecular", async () => {
    render(<NongyneStainOrderPage {...baseProps} />);
    expect(await screen.findByText("CK7")).toBeInTheDocument();
    expect(screen.getByText("PAS")).toBeInTheDocument();
    expect(screen.getByText("GMS")).toBeInTheDocument();
    expect(screen.queryByText("EGFR")).not.toBeInTheDocument();
    expect(screen.queryByText("H&E")).not.toBeInTheDocument();
    // Pap is on the case (Current Orders filters it out too)
    expect(screen.queryByText("Pap")).not.toBeInTheDocument();
    expect(screen.getByText("All (4)")).toBeInTheDocument();
  });

  it("switching tabs shows that category's tests with its own search", async () => {
    render(<NongyneStainOrderPage {...baseProps} />);
    await screen.findByText("CK7");

    fireEvent.click(screen.getByText(/^Special Stain \(/));
    expect(screen.getByText("PAS")).toBeInTheDocument();
    expect(screen.getByText("GMS")).toBeInTheDocument();
    expect(screen.queryByText("CK7")).not.toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("Search Special Stain..."), { target: { value: "gm" } });
    expect(screen.queryByText("PAS")).not.toBeInTheDocument();
  });

  it("orders staged tests after the case's last slide and notifies per category", async () => {
    render(<NongyneStainOrderPage {...baseProps} />);
    fireEvent.click(await screen.findByText("CK7"));
    fireEvent.click(screen.getByText("PAS"));
    fireEvent.click(screen.getByText(/Confirm Order — 2 Tests/));

    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(2));
    expect(mockCreate).toHaveBeenCalledWith({ case_id: 7, test_id: 2, slide_no: 3 });
    expect(mockCreate).toHaveBeenCalledWith({ case_id: 7, test_id: 3, slide_no: 4 });
    await waitFor(() => expect(baseProps.onChanged).toHaveBeenCalled());
    expect(mockTriggerEvent).toHaveBeenCalledWith(
      "stain_order_ihc",
      expect.objectContaining({ id_case: "N26-00123", hn: "1234567", tests: "CK7", count: "1", block: "Cell block" }),
    );
    expect(mockTriggerEvent).toHaveBeenCalledWith(
      "stain_order_special",
      expect.objectContaining({ tests: "PAS", count: "1" }),
    );
  });

  it("lists the case's IHC / special orders with status, OUTLAB and delete for pending only", async () => {
    mockGetByCaseId.mockResolvedValue([
      stain(50, 1, { id: 1, name: "Pap", category: "Cytology" }, "stained"),
      stain(60, 2, { id: 8, name: "TTF-1", category: "IHC", is_external: true }, "sent"),
      stain(61, 3, { id: 3, name: "PAS", category: "Special Stain" }, "pending"),
    ]);
    mockGetAllTests.mockResolvedValue({ data: [] });
    render(<NongyneStainOrderPage {...baseProps} />);

    const table = (await screen.findByText("Current Orders")).parentElement as HTMLElement;
    const ttfRow = (await within(table).findByText("TTF-1")).closest("tr") as HTMLElement;
    expect(within(ttfRow).getByText("OUTLAB")).toBeInTheDocument();
    expect(within(ttfRow).getByText("sent")).toBeInTheDocument();
    expect(within(ttfRow).queryByRole("button", { name: "delete" })).not.toBeInTheDocument();

    const pasRow = within(table).getByText("PAS").closest("tr") as HTMLElement;
    expect(within(pasRow).getByText("SS")).toBeInTheDocument();
    expect(within(pasRow).getByRole("button", { name: "delete" })).toBeInTheDocument();
    expect(within(table).queryByText("Pap")).not.toBeInTheDocument();
  });

  it("deletes a pending order only after the confirm is accepted", async () => {
    mockGetByCaseId.mockResolvedValue([stain(61, 3, { id: 2, name: "CK7", category: "IHC" })]);
    mockGetAllTests.mockResolvedValue({ data: [] });
    render(<NongyneStainOrderPage {...baseProps} />);

    fireEvent.click(await screen.findByRole("button", { name: "delete" }));
    const dialog = await waitFor(() => {
      const el = document.body.querySelector<HTMLElement>(".ant-popconfirm");
      if (!el) throw new Error("popconfirm not open");
      return el;
    });
    expect(mockDelete).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByText("Remove"));

    await waitFor(() => expect(mockDelete).toHaveBeenCalledWith(61));
    await waitFor(() => expect(baseProps.onChanged).toHaveBeenCalled());
  });

  it("shows the backend's reason when a delete is refused", async () => {
    mockGetByCaseId.mockResolvedValue([stain(61, 3, { id: 2, name: "CK7", category: "IHC" })]);
    mockGetAllTests.mockResolvedValue({ data: [] });
    mockDelete.mockRejectedValue({
      response: { data: { detail: "CK7 already has an IHC result recorded; clear the result first." } },
    });
    render(<NongyneStainOrderPage {...baseProps} />);

    fireEvent.click(await screen.findByRole("button", { name: "delete" }));
    const dialog = await waitFor(() => {
      const el = document.body.querySelector<HTMLElement>(".ant-popconfirm");
      if (!el) throw new Error("popconfirm not open");
      return el;
    });
    fireEvent.click(within(dialog).getByText("Remove"));

    expect(await screen.findByText(/clear the result first/)).toBeInTheDocument();
    expect(baseProps.onChanged).not.toHaveBeenCalled();
  });

  it("applies a panel's orderable tests and skips the rest", async () => {
    mockGetPanels.mockResolvedValue([
      {
        id: 1,
        name: "Lung Panel",
        category: "Lung",
        is_active: true,
        items: [
          { id: 1, test_id: 2, sort_order: 0, test: makeTest({ id: 2, name: "CK7", category: "IHC" }) },
          { id: 2, test_id: 5, sort_order: 1, test: makeTest({ id: 5, name: "EGFR", category: "Molecular" }) },
        ],
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
      {
        id: 2,
        name: "Molecular Only",
        category: "General",
        is_active: true,
        items: [{ id: 3, test_id: 5, sort_order: 0, test: makeTest({ id: 5, name: "EGFR", category: "Molecular" }) }],
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ] as StainPanel[]);
    render(<NongyneStainOrderPage {...baseProps} />);
    await screen.findByText("CK7");

    fireEvent.click(screen.getByText("Panels (1)"));
    expect(screen.queryByText("Molecular Only")).not.toBeInTheDocument();
    fireEvent.click(await screen.findByText("Lung Panel"));

    expect(await screen.findByText(/Confirm Order — 1 Test$/)).toBeInTheDocument();
    expect(await screen.findByText(/skipped 1 that can't be ordered/)).toBeInTheDocument();
  });

  it("gives the panel editor the same test list as the surgical page", async () => {
    render(<NongyneStainOrderPage {...baseProps} />);
    await screen.findByText("CK7");
    fireEvent.click(screen.getByText(/^Panels/));
    fireEvent.click(screen.getByText("Manage Panels"));
    expect(screen.getByTestId("mock-manage-panels-modal")).toHaveTextContent("EGFR");
  });

  it("Back closes the page", async () => {
    render(<NongyneStainOrderPage {...baseProps} />);
    fireEvent.click(await screen.findByText("Back"));
    expect(baseProps.onClose).toHaveBeenCalled();
  });
});

describe("toStainOrderCaseInfo", () => {
  it("joins title, first and last name", () => {
    const info = toStainOrderCaseInfo({
      accession_no: "N26-1",
      hn: "99",
      clinician_name: "Dr. B",
      patient: { id: 1, name: "สมหญิง", ln: "ใจดี", title: { id: 2, title: "นาง" } },
    } as NongyneCytologyCase);
    expect(info).toEqual({ accession_no: "N26-1", hn: "99", name: "นาง สมหญิง ใจดี", clinician: "Dr. B" });
  });
});
