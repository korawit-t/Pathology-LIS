/** "A1" used to stand for the last case on the list that had one, and the
 *  full "S26-00001 A1" was not found at all. */
import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { App as AntdApp } from "antd";
import CreateStainingRun from "./CreateStainingRun";
import SurgicalBlockStainService from "../../../../services/surgicalBlockStainService";

vi.mock("../../../../services/anatomicalTestService", () => ({
  default: {
    getAllTests: vi.fn().mockResolvedValue({ data: [{ id: 3, system_code: "HE_ROUTINE" }] }),
  },
}));
vi.mock("../../../../services/surgicalBlockStainService", () => ({
  default: { getPendingHETree: vi.fn(), createHEBatchRun: vi.fn(), printStickers: vi.fn() },
}));

const stain = (id: number, block_code: string) => ({
  key: `stain-${id}`,
  id,
  block_code,
  title: `${block_code} - H&E`,
  isCase: false,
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
  vi.mocked(SurgicalBlockStainService.getPendingHETree).mockResolvedValue([
    { key: "case-1", title: "S26-00001", isCase: true, children: [stain(101, "A1")] },
    { key: "case-2", title: "S26-00002", isCase: true, children: [stain(201, "A1")] },
  ] as any);
  render(
    <AntdApp>
      <CreateStainingRun onBack={vi.fn()} />
    </AntdApp>,
  );
  await waitFor(() => expect(SurgicalBlockStainService.getPendingHETree).toHaveBeenCalled());
});

describe("CreateStainingRun scan box", () => {
  it("stains the slide of the case that was scanned", async () => {
    vi.mocked(SurgicalBlockStainService.createHEBatchRun).mockResolvedValue({ id: 9 } as any);
    scan("S26-00001 A1");
    expect(await screen.findByText("S26-00001")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Save Run \(1\)/ }));
    await waitFor(() => expect(SurgicalBlockStainService.createHEBatchRun).toHaveBeenCalled());
    expect(
      vi.mocked(SurgicalBlockStainService.createHEBatchRun).mock.calls[0][0],
    ).toMatchObject({ items: [{ block_id: 101, slide_count: 1 }] });
  });

  it("asks for the accession no when two cases have that block", async () => {
    scan("A1");

    expect(await screen.findByText(/"A1" is in 2 cases/)).toBeInTheDocument();
    expect(screen.getByText("Current Basket (0 blocks)")).toBeInTheDocument();
  });
});
