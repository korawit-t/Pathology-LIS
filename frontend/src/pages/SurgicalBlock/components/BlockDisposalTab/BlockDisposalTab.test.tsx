/** The dialog listed only the ticked blocks on screen while every tick was
 *  sent: five blocks were disposed of after a dialog that named two. */
import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { App as AntdApp } from "antd";
import BlockDisposalTab from ".";
import BlockStorageService from "../../../../services/blockStorageService";
import type { BlockStorageDetailResponse } from "../../../../types/blockStorage";

vi.mock("../../../../services/blockStorageService", () => ({
  default: { getStoredBlocks: vi.fn(), getDisposedBlocks: vi.fn(), disposeBlocks: vi.fn() },
}));

const stored = (id: number, accession: string): BlockStorageDetailResponse => ({
  id,
  run_id: 1,
  storage_location: "ตู้ 1",
  block: { accession_no: accession, block_code: "A1" },
  run: { id: 1, run_no: "BST-1" },
});

const first = stored(1, "S26-00001");
const second = stored(2, "S26-00002");

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(BlockStorageService.getStoredBlocks).mockImplementation(
    async (skip = 0, _limit, search = "") => {
      if (search) return { items: search === "S26-00002" ? [second] : [], total: 1 };
      return { items: skip === 0 ? [first] : [second], total: 40 };
    },
  );
  vi.mocked(BlockStorageService.getDisposedBlocks).mockResolvedValue({ items: [], total: 0 });
  vi.mocked(BlockStorageService.disposeBlocks).mockResolvedValue([]);
  render(
    <AntdApp>
      <BlockDisposalTab />
    </AntdApp>,
  );
});

const panel = () => document.querySelector(".ant-tabs-tabpane-active") as HTMLElement;

const tick = async (accession: string) => {
  const row = (await within(panel()).findByText(accession)).closest("tr")!;
  fireEvent.click(within(row).getByRole("checkbox"));
};

const search = (text: string) => {
  const input = screen.getByPlaceholderText("Search Accession No.");
  fireEvent.change(input, { target: { value: text } });
  fireEvent.keyDown(input, { key: "Enter", code: "Enter", keyCode: 13 });
  fireEvent.keyUp(input, { key: "Enter", code: "Enter", keyCode: 13 });
};

// Modal.confirm lives outside the React tree: the one an earlier test opened
// can still be on its way out, so take the one this click adds.
const openDialog = async (count: number) => {
  const dialogs = () => document.querySelectorAll<HTMLElement>(".ant-modal-confirm");
  const before = dialogs().length;
  fireEvent.click(screen.getByText(`Dispose (${count})`));
  await waitFor(() => expect(dialogs().length).toBe(before + 1));
  return dialogs()[before];
};

describe("BlockDisposalTab", () => {
  it("lists every block it disposes of, whatever page it was ticked on", async () => {
    await tick("S26-00001");
    fireEvent.click(within(panel()).getByTitle("2"));
    await tick("S26-00002");

    const dialog = await openDialog(2);
    expect(within(dialog).getByText("S26-00001")).toBeInTheDocument();
    expect(within(dialog).getByText("S26-00002")).toBeInTheDocument();

    fireEvent.click(within(dialog).getByText("Confirm Disposal"));
    await waitFor(() => expect(BlockStorageService.disposeBlocks).toHaveBeenCalledWith([1, 2]));
  });

  it("names a tick the search has hidden", async () => {
    await tick("S26-00001");
    search("S26-00002");
    await within(panel()).findByText("S26-00002");
    expect(within(panel()).queryByText("S26-00001")).not.toBeInTheDocument();

    const dialog = await openDialog(1);
    expect(within(dialog).getByText("S26-00001")).toBeInTheDocument();
    expect(within(dialog).queryByText("S26-00002")).not.toBeInTheDocument();
  });

  it("can drop ticks that are no longer on screen", async () => {
    await tick("S26-00001");
    search("S26-00002");
    await within(panel()).findByText("S26-00002");

    fireEvent.click(screen.getByText("Clear selection"));

    expect(screen.getByText("Selected: 0 block(s)")).toBeInTheDocument();
    expect(screen.getByText("Dispose (0)").closest("button")).toBeDisabled();
  });
});
