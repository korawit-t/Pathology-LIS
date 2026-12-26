import { describe, it, expect } from "vitest";
import { ambiguousBlockMessage, findScannedBlock } from "./blockScan";

const block = (accessionNo: string, blockCode: string, id: number) => ({
  accessionNo,
  blockCode,
  item: id,
});

const waiting = [
  block("S26-00001", "A1", 1),
  block("S26-00001", "A10", 2),
  block("S26-00002", "A1", 3),
  block("S26-00002", "B1", 4),
];

describe("findScannedBlock", () => {
  it.each(["S26-00001 A1", "s26-00001 a1", "S2600001A1", "  S26-00001/A1\t"])(
    "finds the block of the case it names: %s",
    (typed) => {
      expect(findScannedBlock(waiting, typed)).toEqual({ status: "found", item: 1 });
    },
  );

  it("tells the same block of two cases apart", () => {
    expect(findScannedBlock(waiting, "S26-00002 A1")).toEqual({ status: "found", item: 3 });
  });

  it("doesn't take A10 for A1", () => {
    expect(findScannedBlock(waiting, "S26-00001 A10")).toEqual({ status: "found", item: 2 });
    expect(findScannedBlock(waiting, "S26-00002 A10")).toEqual({ status: "not_found" });
  });

  it("refuses a label that more than one case has", () => {
    expect(findScannedBlock(waiting, "A1")).toEqual({ status: "ambiguous", caseCount: 2 });
    expect(ambiguousBlockMessage(" A1 ", 2)).toContain('"A1" is in 2 cases');
  });

  it("takes a label alone while one case has it", () => {
    expect(findScannedBlock(waiting, "b1")).toEqual({ status: "found", item: 4 });
  });

  it("doesn't pick a block from the accession no alone", () => {
    expect(findScannedBlock([block("S26-00003", "A1", 9)], "S26-00003")).toEqual({
      status: "not_found",
    });
  });

  it("reads codes that hold the accession no already", () => {
    const stored = [
      block("S26-00001", "S26-00001 A1", 1),
      block("S26-00001", "S26-00001 A10", 2),
      block("S26-00002", "S26-00002 A1", 3),
    ];
    expect(findScannedBlock(stored, "S26-00001 A1")).toEqual({ status: "found", item: 1 });
    expect(findScannedBlock(stored, "A10")).toEqual({ status: "found", item: 2 });
    expect(findScannedBlock(stored, "A1")).toEqual({ status: "ambiguous", caseCount: 2 });
  });

  it("works with blocks lettered across the case", () => {
    const lettered = [block("S26-00001", "A", 1), block("S26-00001", "AA", 2)];
    expect(findScannedBlock(lettered, "S26-00001 A")).toEqual({ status: "found", item: 1 });
    expect(findScannedBlock(lettered, "AA")).toEqual({ status: "found", item: 2 });
  });

  it("ignores an empty scan", () => {
    expect(findScannedBlock(waiting, "  ")).toBeNull();
  });
});
