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
    items: [{ id: 1, block_id: 11, created_at: "2026-12-20T09:00:00", block: { block_code: "A1" } }],
  }) as any;

const save = async (status: string) => {
  render(
    <AntdApp>
      <EditProcessingRunModal open run={run(status)} onClose={vi.fn()} onSuccess={vi.fn()} />
    </AntdApp>,
  );
  expect(await screen.findByText("A1")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(TissueProcessingService.updateRun).toHaveBeenCalled());
  return vi.mocked(TissueProcessingService.updateRun).mock.calls[0][1];
};

describe("EditProcessingRunModal", () => {
  beforeEach(() => vi.clearAllMocks());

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
});
