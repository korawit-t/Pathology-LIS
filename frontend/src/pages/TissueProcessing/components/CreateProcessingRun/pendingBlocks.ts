import dayjs from "dayjs";
import type { PendingDataNode, ScannedBlock } from "../../../../types/tissueProcessing";
import { findScannedBlock } from "../../../../utils/blockScan";

/** A block still in decalcification can't go into the machine yet. */
export const isDecalPending = (block: PendingDataNode): boolean =>
  !!block.is_decal && !block.decal_end_at;

/** A pending block as a row of the run being put together. */
export const toScannedBlock = (accessionNo: string, block: PendingDataNode): ScannedBlock => ({
  id: block.id,
  accession_no: accessionNo,
  // Use full_code prepared by the backend so it displays as S26-xxx A1
  code: block.full_code || `${accessionNo} ${block.code}`,
  is_decal: !!block.is_decal,
  scannedAt: dayjs().format("HH:mm:ss"),
});

export type PendingBlockScan =
  | { status: "found"; block: ScannedBlock }
  | { status: "already_listed" }
  | { status: "in_decal"; code: string }
  | { status: "ambiguous"; caseCount: number }
  | { status: "not_found" };

/**
 * The pending block a scan (or a typed code) adds to a run. Null for an empty
 * input. `listed` are the blocks already in the run: they are looked at too, so
 * a second "A1" isn't taken for the next case that has one.
 */
export function scanPendingBlock(
  pending: PendingDataNode[],
  listed: ScannedBlock[],
  rawInput: string,
): PendingBlockScan | null {
  const result = findScannedBlock(
    [
      ...listed.map((block) => ({
        accessionNo: block.accession_no,
        blockCode: block.code,
        item: { block, inDecal: false },
      })),
      ...pending.flatMap((caseNode) =>
        (caseNode.children ?? []).map((node) => ({
          accessionNo: caseNode.code,
          blockCode: node.code,
          item: {
            block: toScannedBlock(caseNode.code, node),
            inDecal: isDecalPending(node),
          },
        })),
      ),
    ],
    rawInput,
  );
  if (!result) return null;
  if (result.status !== "found") return result;

  const { block, inDecal } = result.item;
  if (listed.some((b) => b.id === block.id)) return { status: "already_listed" };
  if (inDecal) return { status: "in_decal", code: block.code };
  return { status: "found", block };
}
