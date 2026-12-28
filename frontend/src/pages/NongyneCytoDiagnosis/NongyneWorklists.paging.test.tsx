/**
 * Both Non-Gyne worklists fetched the newest 50 cases and drew page buttons
 * that fetched nothing, so the cases waiting longest could not be reached.
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import PathologistNongyneWorklist from "./PathologistNongyneWorklist";
import NongyneCytoWorklist from "./NongyneCytoWorklist";
import NongyneCytologyCaseService from "../../services/nongyneCytoCaseService";
import NongyneReportService from "../../services/nongyneReportService";

vi.mock("../../services/userService", () => ({
  default: { getCurrentUser: vi.fn().mockResolvedValue({ id: 1, roles: ["pathologist"] }) },
}));
vi.mock("../../services/systemSettingService", () => ({
  default: { getSettings: vi.fn().mockResolvedValue({ non_gyne_tat_days: 5 }) },
}));
vi.mock("../../services/holidayService", () => ({
  default: { getHolidayDateList: vi.fn().mockResolvedValue([]) },
}));
vi.mock("../../services/nongyneCytoCaseService", () => ({ default: { getAll: vi.fn() } }));
vi.mock("../../services/nongyneReportService", () => ({
  default: { getPendingCosignWorklist: vi.fn() },
}));

const accession = (n: number) => `N26-${String(n).padStart(5, "0")}`;
// Newest first, as the server sends them.
const CASES = Array.from({ length: 130 }, (_, i) => ({
  id: 130 - i,
  accession_no: accession(130 - i),
  status: "screened",
  is_reported: false,
  hn: "1",
  patient: { name: "Pt", ln: "Test" },
}));

const shown = () =>
  Array.from(document.querySelectorAll(".ant-table-tbody tr.ant-table-row")).map(
    (row) => row.textContent?.match(/N26-\d+/)?.[0],
  );
const goToPage = (n: number) =>
  fireEvent.click(document.querySelector(`.ant-pagination-item-${n}`)!);

beforeEach(() => {
  vi.mocked(NongyneCytologyCaseService.getAll).mockImplementation(async (params) => {
    const { skip = 0, limit = 20 } = params ?? {};
    return { items: CASES.slice(skip, skip + limit), total: CASES.length } as never;
  });
  vi.mocked(NongyneReportService.getPendingCosignWorklist).mockImplementation(
    async (page = 1, size = 20) => ({
      items: CASES.slice((page - 1) * size, page * size).map((c) => ({
        ...c,
        id: c.id + 9000,
        case_id: c.id,
      })),
      total: CASES.length,
      page,
      size,
    }),
  );
});

describe.each([
  ["cytotechnologist", NongyneCytoWorklist],
  ["pathologist", PathologistNongyneWorklist],
])("Non-Gyne worklist (%s) with more cases than one page", (_who, Worklist) => {
  it.each(["My New Cases", "Sign Required"])("%s starts with the oldest and reaches the last", async (tab) => {
    const onSelect = vi.fn();
    render(<Worklist onSelectCase={onSelect} standAlone={false} />);
    fireEvent.click(await screen.findByText(tab));
    await waitFor(() => expect(shown()[0]).toBe(accession(1)));

    goToPage(3);
    await waitFor(() => expect(shown()).toHaveLength(30));
    expect(shown().at(-1)).toBe(accession(130));
    fireEvent.click(document.querySelector(".ant-table-tbody tr.ant-table-row")!);
    expect(onSelect).toHaveBeenCalledWith(101, "nongyne");
  });

  it("All fetches the page chosen, and another tab starts at page 1", async () => {
    render(<Worklist onSelectCase={vi.fn()} standAlone={false} />);
    fireEvent.click(await screen.findByText("All"));
    await waitFor(() => expect(shown()).toContain(accession(130)));

    goToPage(3);
    await waitFor(() => expect(shown()).toHaveLength(30));
    expect(shown()).toContain(accession(1));

    fireEvent.click(screen.getByText("My New Cases"));
    await waitFor(() => expect(shown()).toHaveLength(50));
    expect(shown()[0]).toBe(accession(1));
  });
});
