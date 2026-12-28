/** A completed run's blocks have moved on: the dialog still corrects the
 *  machine, time and remark, but offers no way to change the block list. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { App as AntdApp } from "antd";
import EditProcessingRunModal from "./EditProcessingRunModal";
import TissueProcessingService from "../../../../services/tissueProcessingService";

vi.mock("../../../../services/tissueProcessingService", () => ({
  default: {
    getMachines: vi.fn().mockResolvedValue([{ id: 1, name: "M1" }]),
    getPrograms: vi.fn().mockResolvedValue([{ id: 1, name: "P1" }]),
    getPendingBlocks: vi.fn(),
    updateRun: vi.fn().mockResolvedValue({}),
  },
}));
vi.mock("../CreateProcessingRun/PendingBlocksModal", () => ({ default: () => null }));

const run = (status: string) =>
  ({
    id: 5,
    run_number: "PR-1",
    status,
    processor_name: "M1",
    program_name: "P1",
    start_at: "2026-12-20T09:00:00",
    remark: "",
    items: [
      {
        id: 1,
        block_id: 11,
        created_at: "2026-12-20T09:00:00",
        block: { block_code: "A1", accession_no: "S26-00001" },
      },
    ],
  }) as any;

const pending = [
  {
    key: "case-2",
    code: "S26-00002",
    isCase: true,
    children: [
      { key: 21, id: 21, code: "A1", full_code: "S26-00002 A1", isCase: false },
      { key: 22, id: 22, code: "B1", full_code: "S26-00002 B1", isCase: false },
    ],
  },
] as any;

const open = async (status: string) => {
  render(
    <AntdApp>
      <EditProcessingRunModal open run={run(status)} onClose={vi.fn()} onSuccess={vi.fn()} />
    </AntdApp>,
  );
  expect(await screen.findByText("S26-00001 A1")).toBeInTheDocument();
};

const savedPayload = async () => {
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(TissueProcessingService.updateRun).toHaveBeenCalled());
  return vi.mocked(TissueProcessingService.updateRun).mock.calls[0][1];
};

const save = async (status: string) => {
  await open(status);
  return savedPayload();
};

const scan = (code: string) => {
  fireEvent.change(screen.getByPlaceholderText("Scan barcode"), { target: { value: code } });
  fireEvent.click(screen.getByRole("button", { name: "Add" }));
};

describe("EditProcessingRunModal", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(TissueProcessingService.getPendingBlocks).mockResolvedValue(pending);
  });

  it("leaves the block list out for a completed run", async () => {
    const payload = await save("completed");

    expect(payload).not.toHaveProperty("block_ids");
    expect(screen.queryByPlaceholderText("Scan barcode")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "delete" })).not.toBeInTheDocument();
    expect(screen.getByText(/can't be added or removed/)).toBeInTheDocument();
  });

  it("still edits the blocks of a run in the machine", async () => {
    const payload = await save("processing");

    expect(payload.block_ids).toEqual([11]);
    expect(screen.getByPlaceholderText("Scan barcode")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "delete" })).toBeInTheDocument();
  });

  it("scans the block of the case it names, without opening Browse first", async () => {
    await open("processing");
    await waitFor(() => expect(TissueProcessingService.getPendingBlocks).toHaveBeenCalled());
    scan("S26-00002 A1");

    expect(await screen.findByText("S26-00002 A1")).toBeInTheDocument();
    expect((await savedPayload()).block_ids).toEqual([21, 11]);
  });

  it("doesn't take a bare A1 for the next case when the run has an A1 already", async () => {
    await open("processing");
    await waitFor(() => expect(TissueProcessingService.getPendingBlocks).toHaveBeenCalled());
    scan("A1");

    expect(await screen.findByText(/"A1" is in 2 cases/)).toBeInTheDocument();
    expect(screen.queryByText("S26-00002 A1")).not.toBeInTheDocument();
  });
});
