import React from "react";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { App as AntdApp } from "antd";
import CreateReleaseForm from "./CreateReleaseForm";
import SlideBlockReleaseService from "../../services/slideBlockReleaseService";

vi.mock("../../contexts/ThemeContext", () => ({
  useTheme: () => ({ isDarkMode: false }),
}));
vi.mock("../../hooks/useAuth", () => ({
  useAuth: () => ({ user: { id: 1, username: "staff", full_name: "Staff One" } }),
}));
vi.mock("../../services/slideBlockReleaseService", () => ({
  default: { verifyAccession: vi.fn(), create: vi.fn() },
}));
vi.mock("../../services/userService", () => ({
  default: { getUsers: vi.fn().mockResolvedValue([]) },
}));
vi.mock("../../services/systemSettingService", () => ({
  default: { getSettings: vi.fn().mockResolvedValue({}) },
}));
vi.mock("../../services/surgicalCaseService", () => ({ default: {} }));
vi.mock("../../services/gyneCytoCaseService", () => ({ default: {} }));
vi.mock("../../services/nongyneCytoCaseService", () => ({ default: {} }));

const mocked = (fn: unknown) => fn as ReturnType<typeof vi.fn>;

const nongyneCase = (overrides = {}) => ({
  id: 7,
  accession_no: "N26-00012",
  patient_name: "นาง สมศรี ใจงาม",
  case_type: "NONGYNE_CYTO",
  is_slide_released: false,
  is_block_released: false,
  specimens: [],
  stains: [{ name: "Pap", status: "COMPLETED" }],
  has_cell_block: true,
  cell_block_status: "ready",
  ...overrides,
});

const renderForm = () =>
  render(
    <AntdApp>
      <CreateReleaseForm onBack={vi.fn()} onSuccess={vi.fn()} />
    </AntdApp>,
  );

const verify = async (accessionNo: string) => {
  const input = screen.getByPlaceholderText(/Scan barcode/i);
  fireEvent.change(input, { target: { value: accessionNo } });
  fireEvent.submit(input.closest("form") as Element);
  await screen.findByText("Current release status:");
};

const blockRow = () => screen.getByText("ขอบล็อกหมายเลข").parentElement as HTMLElement;

beforeEach(() => vi.clearAllMocks());

describe("CreateReleaseForm — non-gyne cell block", () => {
  it("offers block release like surgical when the case has a cell block", async () => {
    mocked(SlideBlockReleaseService.verifyAccession).mockResolvedValue(nongyneCase());
    renderForm();
    await verify("N26-00012");

    expect(screen.getByRole("radio", { name: "Block only" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Slide + Block" })).toBeInTheDocument();
    expect(screen.getByText(/^Block:/)).toBeInTheDocument();
    // วัสดุในเคส: cell block พร้อมสถานะ
    expect(screen.getAllByText("N26-00012 (Cell block)").length).toBeGreaterThan(0);
    expect(screen.getByText("ready")).toBeInTheDocument();
  });

  it("fills the block row with the cell block once Block is chosen", async () => {
    mocked(SlideBlockReleaseService.verifyAccession).mockResolvedValue(nongyneCase());
    renderForm();
    await verify("N26-00012");

    // เริ่มที่ Slide — บรรทัดบล็อกยังว่าง
    expect(within(blockRow()).queryByText("N26-00012 (Cell block)")).toBeNull();

    fireEvent.click(screen.getByRole("radio", { name: "Slide + Block" }));

    await waitFor(() =>
      expect(within(blockRow()).getByText("N26-00012 (Cell block)")).toBeInTheDocument(),
    );
    expect(within(blockRow()).getByText("1")).toBeInTheDocument();
  });

  it("sends the block release for the non-gyne case", async () => {
    mocked(SlideBlockReleaseService.verifyAccession).mockResolvedValue(nongyneCase());
    mocked(SlideBlockReleaseService.create).mockResolvedValue({ release_no: "REL-2026-0009" });
    renderForm();
    await verify("N26-00012");

    fireEvent.click(screen.getByRole("radio", { name: "Block only" }));
    fireEvent.change(screen.getByPlaceholderText(/ชื่อ-สกุลผู้รับ/), {
      target: { value: "Dr. Somchai" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm Release/ }));

    await waitFor(() =>
      expect(SlideBlockReleaseService.create).toHaveBeenCalledWith(
        expect.objectContaining({
          case_id: 7,
          case_type: "NONGYNE_CYTO",
          release_type: "BLOCK",
          recipient_name: "Dr. Somchai",
        }),
      ),
    );
  });

  it("stays slide-only when the non-gyne case has no cell block", async () => {
    mocked(SlideBlockReleaseService.verifyAccession).mockResolvedValue(
      nongyneCase({ has_cell_block: false, cell_block_status: null }),
    );
    renderForm();
    await verify("N26-00012");

    expect(screen.getByRole("radio", { name: "Slide" })).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "Block only" })).toBeNull();
    expect(screen.queryByText(/^Block:/)).toBeNull();
  });

  it("does not offer a cell block whose preparation failed", async () => {
    mocked(SlideBlockReleaseService.verifyAccession).mockResolvedValue(
      nongyneCase({ has_cell_block: false, cell_block_status: "failed" }),
    );
    renderForm();
    await verify("N26-00012");

    expect(screen.queryByRole("radio", { name: "Block only" })).toBeNull();
    expect(screen.getByText(/Preparation failed/)).toBeInTheDocument();
  });
});
