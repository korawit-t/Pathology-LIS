/** Nearly every case has an A1. The scan box took the first one waiting,
 *  whichever patient it belonged to, and the row only said "A1". */
import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { App as AntdApp } from "antd";
import CreateProcessingRun from "./CreateProcessingRun";
import TissueProcessingService from "../../../../services/tissueProcessingService";

vi.mock("../../../../hooks/useAuth", () => ({ useAuth: () => ({ user: { id: 7 } }) }));
vi.mock("../../../../services/tissueProcessingService", () => ({
  default: {
    getMachines: vi.fn().mockResolvedValue([]),
    getPrograms: vi.fn().mockResolvedValue([]),
    getPendingBlocks: vi.fn(),
    createRun: vi.fn(),
  },
}));

const node = (accession: string, id: number, code: string, extra = {}) => ({
  key: id,
  id,
  code,
  full_code: `${accession} ${code}`,
  isCase: false,
  is_decal: false,
  ...extra,
});

const pending = [
  {
    key: "case-1",
    code: "S26-00001",
    isCase: true,
    children: [
      node("S26-00001", 11, "A1"),
      node("S26-00001", 12, "B1", { is_decal: true, decal_end_at: null }),
    ],
  },
  {
    key: "case-2",
    code: "S26-00002",
    isCase: true,
    children: [node("S26-00002", 21, "A1"), node("S26-00002", 22, "C1")],
  },
];

const scan = (code: string) => {
  const input = screen.getByPlaceholderText(/สแกนบาร์โค้ดตลับเนื้อ/);
  fireEvent.change(input, { target: { value: code } });
  fireEvent.keyDown(input, { key: "Enter", code: "Enter", keyCode: 13 });
  fireEvent.keyUp(input, { key: "Enter", code: "Enter", keyCode: 13 });
};

const open = async () => {
  render(
    <AntdApp>
      <CreateProcessingRun onBack={vi.fn()} />
    </AntdApp>,
  );
  await waitFor(() => expect(TissueProcessingService.getPendingBlocks).toHaveBeenCalled());
};

const rows = () =>
  Array.from(document.querySelectorAll("tr.ant-table-row")).map(
    (r) => r.querySelector("td")!.textContent,
  );

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(TissueProcessingService.getPendingBlocks).mockResolvedValue(pending as any);
});

describe("CreateProcessingRun scan box", () => {
  it("works before the pick list was ever opened, and shows whose block it is", async () => {
    await open();
    scan("S26-00002 A1");

    expect(await screen.findByText("S26-00002 A1")).toBeInTheDocument();
    expect(rows()).toEqual(["S26-00002 A1"]);
  });

  it("doesn't guess the case of a bare A1", async () => {
    await open();
    scan("A1");

    expect(await screen.findByText(/"A1" มีอยู่ใน 2 เคส/)).toBeInTheDocument();
    expect(rows()).toEqual([]);
  });

  it("still takes a label only one case has", async () => {
    await open();
    scan("C1");

    expect(await screen.findByText("S26-00002 C1")).toBeInTheDocument();
  });

  it("refuses a block still in decalcification, like the pick list does", async () => {
    await open();
    scan("S26-00001 B1");

    expect(await screen.findByText(/ตลับ S26-00001 B1 ยังทำ Decal ไม่เสร็จ/)).toBeInTheDocument();
    expect(rows()).toEqual([]);
  });

  it("adds a block once", async () => {
    await open();
    scan("S26-00001 A1");
    await screen.findByText("S26-00001 A1");
    scan("S26-00001 A1");

    expect(await screen.findByText("ตลับนี้ถูกสแกนไปแล้ว")).toBeInTheDocument();
    expect(rows()).toEqual(["S26-00001 A1"]);
  });
});
