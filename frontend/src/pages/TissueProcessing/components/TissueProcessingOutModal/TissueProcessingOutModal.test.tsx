/**
 * The modal used to send `block_out_total` but never `confirmed_block_ids`, so
 * the backend fell back to "every block in the run came out" and marked blocks
 * nobody had verified as "processed" — which is how blocks that never left the
 * processor showed up in the Embedding pending list.
 */

import React from "react";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { App as AntdApp } from "antd";
import ProcessOutModal from "./TissueProcessingOutModal";
import TissueProcessingService from "../../../../services/tissueProcessingService";

vi.mock("../../../../services/tissueProcessingService", () => ({
  default: { getRunById: vi.fn(), updateRunStatus: vi.fn() },
}));

const updateRunStatus = () =>
  TissueProcessingService.updateRunStatus as ReturnType<typeof vi.fn>;

const renderModal = async () => {
  render(
    <AntdApp>
      <ProcessOutModal runId={1} open onClose={vi.fn()} onSuccess={vi.fn()} />
    </AntdApp>,
  );
  await screen.findByText(/Block: A1/);
};

const confirmButton = () =>
  screen.getByRole("button", { name: /Confirm Process Out/i });

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.setItem("user", JSON.stringify({ id: 7 }));
  (TissueProcessingService.getRunById as ReturnType<typeof vi.fn>).mockResolvedValue({
    id: 1,
    run_number: "PR-20260817-01",
    block_in_total: 2,
    items: [
      { id: 10, block_id: 101, block: { id: 101, specimen_label: "A", block_no: 1 } },
      { id: 11, block_id: 102, block: { id: 102, specimen_label: "A", block_no: 2 } },
    ],
  });
  updateRunStatus().mockResolvedValue({});
});

describe("ProcessOutModal", () => {
  it("sends the verified blocks so unscanned ones aren't marked processed", async () => {
    await renderModal();

    fireEvent.click(screen.getByRole("button", { name: /Select All/i }));
    fireEvent.click(confirmButton());

    await waitFor(() => expect(updateRunStatus()).toHaveBeenCalled());
    expect(updateRunStatus()).toHaveBeenCalledWith(
      1,
      expect.objectContaining({
        status: "completed",
        confirmed_block_ids: [101, 102],
        block_out_total: 2,
      }),
    );
  });

  it("only confirms the blocks actually verified", async () => {
    await renderModal();

    fireEvent.click(screen.getByText(/Block: A1/));
    fireEvent.click(confirmButton());

    // Partial process-out warns first — the unverified block stays behind.
    fireEvent.click(await screen.findByRole("button", { name: /Confirm anyway/i }));

    await waitFor(() => expect(updateRunStatus()).toHaveBeenCalled());
    expect(updateRunStatus()).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ confirmed_block_ids: [101] }),
    );
  });

  it("blocks a confirm with nothing verified, which would revert the whole run", async () => {
    await renderModal();

    expect(confirmButton()).toBeDisabled();
  });

  describe("scanning a run with the same block of two cases", () => {
    const scan = (code: string) => {
      const input = screen.getByPlaceholderText("Scan block barcode...");
      fireEvent.change(input, { target: { value: code } });
      fireEvent.keyDown(input, { key: "Enter", code: "Enter", keyCode: 13 });
      fireEvent.keyUp(input, { key: "Enter", code: "Enter", keyCode: 13 });
    };

    beforeEach(() => {
      const block = (id: number, accession_no: string, block_code: string) => ({
        id,
        accession_no,
        block_code,
        specimen_label: block_code,
        block_no: 1,
      });
      (TissueProcessingService.getRunById as ReturnType<typeof vi.fn>).mockResolvedValue({
        id: 1,
        run_number: "PR-20261227-01",
        block_in_total: 3,
        items: [
          { id: 10, block_id: 101, block: block(101, "S26-00001", "A1") },
          { id: 11, block_id: 102, block: block(102, "S26-00002", "A1") },
          { id: 12, block_id: 103, block: block(103, "S26-00003", "B") },
        ],
      });
      render(
        <AntdApp>
          <ProcessOutModal runId={1} open onClose={vi.fn()} onSuccess={vi.fn()} />
        </AntdApp>,
      );
    });

    /** The case numbers of the rows marked as verified. */
    const verified = () =>
      Array.from(document.querySelectorAll(".ant-list-item"))
        .filter((row) => row.textContent!.includes("Verified"))
        .map((row) => row.querySelector(".ant-tag")!.textContent);

    it("verifies the block of the case that was scanned", async () => {
      await screen.findByText("S26-00002");
      scan("S26-00002 A1");

      expect(await screen.findByText("Block S26-00002 A1 scanned successfully")).toBeInTheDocument();
      expect(verified()).toEqual(["S26-00002"]);
    });

    it("doesn't verify the first case's block for a bare A1", async () => {
      await screen.findByText("S26-00002");
      scan("A1");

      expect(await screen.findByText(/"A1" is in 2 cases/)).toBeInTheDocument();
      expect(verified()).toEqual([]);
    });

    it("shows the block by the label it is printed with", async () => {
      expect(await screen.findByText("Block: B")).toBeInTheDocument();
      scan("B");

      expect(await screen.findByText("Block S26-00003 B scanned successfully")).toBeInTheDocument();
      expect(verified()).toEqual(["S26-00003"]);
    });
  });
});
