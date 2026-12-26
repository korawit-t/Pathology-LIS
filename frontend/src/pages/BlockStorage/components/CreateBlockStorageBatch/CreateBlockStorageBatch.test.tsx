/** The scan box looked for the text anywhere in the code: "S26-00001 A1" could
 *  file A10, and "A1" the last case that had one. */
import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { App as AntdApp } from "antd";
import CreateBlockStorageBatch from ".";
import BlockStorageService from "../../../../services/blockStorageService";

vi.mock("../../../../services/blockStorageService", () => ({
  default: { getPendingBlocksTree: vi.fn(), createStorageBatch: vi.fn() },
}));

const caseNode = (id: number, accession: string, blocks: [number, string][]) => ({
  key: `case-${id}`,
  id,
  code: accession,
  isCase: true,
  children: blocks.map(([blockId, label]) => ({
    key: blockId,
    id: blockId,
    code: `${accession} ${label}`,
    isCase: false,
  })),
});

const scan = (code: string) => {
  const input = screen.getByPlaceholderText("Scan block barcode...");
  fireEvent.change(input, { target: { value: code } });
  fireEvent.keyDown(input, { key: "Enter", code: "Enter", keyCode: 13 });
  fireEvent.keyUp(input, { key: "Enter", code: "Enter", keyCode: 13 });
};

beforeEach(async () => {
  vi.clearAllMocks();
  localStorage.setItem("user", JSON.stringify({ id: 7 }));
  vi.mocked(BlockStorageService.getPendingBlocksTree).mockResolvedValue([
    caseNode(1, "S26-00001", [[110, "A10"], [101, "A1"]]),
    caseNode(2, "S26-00002", [[201, "A1"]]),
  ]);
  render(
    <AntdApp>
      <CreateBlockStorageBatch onBack={vi.fn()} onSuccess={vi.fn()} />
    </AntdApp>,
  );
  await screen.findByPlaceholderText("Scan block barcode...");
});

describe("CreateBlockStorageBatch scan box", () => {
  it("files the block that was scanned, not the A10 that starts the same", async () => {
    scan("S26-00001 A1");
    expect(await screen.findByText("S26-00001 A1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Save & Finish \(1\)/ }));
    await waitFor(() => expect(BlockStorageService.createStorageBatch).toHaveBeenCalled());
    expect(
      vi.mocked(BlockStorageService.createStorageBatch).mock.calls[0][0].items,
    ).toEqual([{ block_id: 101, storage_location: "" }]);
  });

  it("asks for the accession no when two cases have that block", async () => {
    scan("A1");

    expect(await screen.findByText(/"A1" is in 2 cases/)).toBeInTheDocument();
    expect(screen.getByText("Blocks (0)")).toBeInTheDocument();
  });

  it("doesn't file a block from part of a code", async () => {
    scan("S26");

    expect(await screen.findByText("Block not found in pending storage queue")).toBeInTheDocument();
    expect(screen.getByText("Blocks (0)")).toBeInTheDocument();
  });
});
