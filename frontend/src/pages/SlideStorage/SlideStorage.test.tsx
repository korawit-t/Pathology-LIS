import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { App as AntdApp } from "antd";
import SlideStorage from ".";
import SlideStorageService from "../../services/slideStorageService";

vi.mock("../../contexts/ThemeContext", () => ({
  useTheme: () => ({ isDarkMode: false }),
}));
vi.mock("../../services/slideStorageService", () => ({
  default: { searchByAccession: vi.fn(), getRunDetails: vi.fn() },
}));

vi.mock("./SlideStorageList", () => ({
  default: ({
    stainCategory,
    onSelectRun,
    onEditRun,
  }: {
    stainCategory: string;
    onSelectRun: (r: unknown) => void;
    onEditRun?: (r: unknown) => void;
  }) => (
    <>
      <button onClick={() => onSelectRun({ id: 9, run_no: `SST-${stainCategory}-9` })}>
        pick-{stainCategory}
      </button>
      <button onClick={() => onEditRun?.({ id: 9, run_no: `SST-${stainCategory}-9` })}>
        edit-{stainCategory}
      </button>
    </>
  ),
}));
vi.mock("./components/EditSlideStorageBatch", () => ({
  default: ({
    run,
    onBack,
    onSaved,
  }: {
    run: { id: number; run_no?: string };
    onBack: () => void;
    onSaved: (r: unknown) => void;
  }) => (
    <>
      <span>editing-{run.run_no}</span>
      <button onClick={() => onSaved({ id: run.id, run_no: "SST-EDITED", details: [] })}>
        edit-save
      </button>
      <button onClick={onBack}>edit-cancel</button>
    </>
  ),
}));
vi.mock("./components/CreateSlideStorageBatch", () => ({
  default: ({ onSuccess }: { onSuccess: (r: unknown) => void }) => (
    <button onClick={() => onSuccess({ run_no: "SST-2026-0010" })}>batch-save</button>
  ),
}));
vi.mock("./components/SlideStorageDetails", () => ({
  default: ({ run }: { run: { run_no?: string } | null }) => (
    <span>details-of-{run?.run_no}</span>
  ),
}));
vi.mock("./components/SlideDisposalTab", () => ({
  default: () => <span>slide-disposal-tab</span>,
}));

const mocked = (fn: unknown) => fn as ReturnType<typeof vi.fn>;

beforeEach(() => {
  vi.clearAllMocks();
  mocked(SlideStorageService.searchByAccession).mockResolvedValue([
    { id: 3, run_no: "SST-2026-0003", started_at: "2026-09-01T09:00:00", details: [] },
  ]);
  mocked(SlideStorageService.getRunDetails).mockImplementation(async (id: number) => ({
    id,
    run_no: "SST-FULL",
    details: [{ id: 1 }],
  }));
});

const renderPage = () =>
  render(
    <AntdApp>
      <SlideStorage />
    </AntdApp>,
  );

const search = (value: string) => {
  const input = screen.getByPlaceholderText(/Search by Accession No/i);
  fireEvent.change(input, { target: { value } });
  fireEvent.keyDown(input, { key: "Enter" });
  fireEvent.keyUp(input, { key: "Enter" });
};

describe("SlideStorage categories", () => {
  it("keeps a tab per stain category plus the disposal tab", () => {
    renderPage();
    ["H&E Slide", "Special Stain", "IHC", "Gyne Cytology", "Non-Gyne Cytology"].forEach(
      (label) => expect(screen.getByText(label)).toBeInTheDocument(),
    );
  });

  it("opens on H&E", () => {
    renderPage();
    expect(screen.getByText("pick-HE")).toBeInTheDocument();
  });

  it("gives each category its own list", async () => {
    renderPage();
    fireEvent.click(screen.getByText("IHC"));
    expect(await screen.findByText("pick-IHC")).toBeInTheDocument();
  });

  it("keeps one category's open batch out of another's tab", async () => {
    // แต่ละ tab ถือ view/selectedRun ของตัวเอง สลับไปมาต้องไม่พาหน้ารายละเอียดข้ามไป
    renderPage();
    fireEvent.click(screen.getByText("pick-HE"));
    expect(await screen.findByText("details-of-SST-FULL")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Special Stain"));
    expect(await screen.findByText("pick-Special")).toBeInTheDocument();

    fireEvent.click(screen.getByText("H&E Slide"));
    expect(await screen.findByText("details-of-SST-FULL")).toBeInTheDocument();
  });

  it("fetches the full batch before showing details", async () => {
    // แถวในตารางไม่มีรายการสไลด์ครบ ต้องดึงรายละเอียดก่อน ไม่ใช่โชว์ของที่มีอยู่
    renderPage();
    fireEvent.click(screen.getByText("pick-HE"));

    await waitFor(() =>
      expect(SlideStorageService.getRunDetails).toHaveBeenCalledWith(9),
    );
  });

  it("stays on the list when the batch details cannot be loaded", async () => {
    mocked(SlideStorageService.getRunDetails).mockRejectedValue(new Error("boom"));
    renderPage();
    fireEvent.click(screen.getByText("pick-HE"));

    expect(await screen.findByText("Failed to load details")).toBeInTheDocument();
    expect(screen.getByText("pick-HE")).toBeInTheDocument();
  });

  it("shows the disposal tab on demand", async () => {
    renderPage();
    fireEvent.click(screen.getByText(/Disposal/i));
    expect(await screen.findByText("slide-disposal-tab")).toBeInTheDocument();
  });
});

describe("SlideStorage editing a stored batch", () => {
  it("opens the edit screen from the batch details with a fresh copy", async () => {
    renderPage();
    fireEvent.click(screen.getByText("pick-HE"));
    await screen.findByText("details-of-SST-FULL");

    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));

    expect(await screen.findByText("editing-SST-FULL")).toBeInTheDocument();
    expect(SlideStorageService.getRunDetails).toHaveBeenCalledTimes(2);
  });

  it("shows the saved batch afterwards", async () => {
    renderPage();
    fireEvent.click(screen.getByText("edit-HE"));
    fireEvent.click(await screen.findByText("edit-save"));

    expect(await screen.findByText("details-of-SST-EDITED")).toBeInTheDocument();
    expect(await screen.findByText("Storage batch SST-EDITED updated")).toBeInTheDocument();
  });

  it("goes back to the list when editing started there", async () => {
    renderPage();
    fireEvent.click(screen.getByText("edit-HE"));
    fireEvent.click(await screen.findByText("edit-cancel"));

    expect(await screen.findByText("pick-HE")).toBeInTheDocument();
  });

  it("goes back to the details when editing started there", async () => {
    renderPage();
    fireEvent.click(screen.getByText("pick-HE"));
    await screen.findByText("details-of-SST-FULL");
    fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
    fireEvent.click(await screen.findByText("edit-cancel"));

    expect(await screen.findByText("details-of-SST-FULL")).toBeInTheDocument();
  });

  it("does not offer to edit a disposed batch", async () => {
    mocked(SlideStorageService.getRunDetails).mockResolvedValue({
      id: 9,
      run_no: "SST-FULL",
      details: [],
      discard_status: true,
    });
    renderPage();
    fireEvent.click(screen.getByText("pick-HE"));
    await screen.findByText("details-of-SST-FULL");

    expect(screen.getByRole("button", { name: /Edit/ })).toBeDisabled();
  });
});

describe("SlideStorage accession search", () => {
  it("finds which batch a slide was filed into", async () => {
    renderPage();
    search("S26-00001");

    expect(await screen.findByText("SST-2026-0003")).toBeInTheDocument();
    await waitFor(() =>
      expect(SlideStorageService.searchByAccession).toHaveBeenCalledWith("S26-00001"),
    );
  });

  it("says plainly when a slide is in no batch", async () => {
    mocked(SlideStorageService.searchByAccession).mockResolvedValue([]);
    renderPage();
    search("S26-99999");

    expect(
      await screen.findByText('No storage batch found for "S26-99999"'),
    ).toBeInTheDocument();
  });

  it("reports a failed search", async () => {
    mocked(SlideStorageService.searchByAccession).mockRejectedValue(new Error("boom"));
    renderPage();
    search("S26-00001");

    expect(await screen.findByText("Search failed")).toBeInTheDocument();
  });

  it("does not search on an empty box", () => {
    renderPage();
    search("   ");
    expect(SlideStorageService.searchByAccession).not.toHaveBeenCalled();
  });
});
