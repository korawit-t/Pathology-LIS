import type { Key } from "react";
import type {
  PendingStorageSlideNode,
  SlideStorageDetailResponse,
  StainCategory,
} from "../../types/slideStorage";

export const CATEGORY_LABEL: Record<StainCategory, string> = {
  HE: "H&E",
  Special: "Special Stain",
  IHC: "IHC",
  Gyne: "Gyne Cytology",
  NonGyne: "Non-Gyne Cytology",
};

/** Scanners vary on case and on the separators they emit, and a hand-typed
 * accession no has its own spacing, so compare on letters and digits only. */
export const normalizeCode = (value: string): string =>
  value.toUpperCase().replace(/[^A-Z0-9]/g, "");

export interface PendingSlideMatch {
  slide: PendingStorageSlideNode;
  accessionNo: string;
}

export type ScanResult =
  | { status: "found"; match: PendingSlideMatch }
  | { status: "not_found" }
  | { status: "ambiguous"; caseCount: number }
  | { status: "already_listed" };

/**
 * Find the pending slide a scan (or a typed code) means. Returns null for an
 * empty input. `listedIds` are the slides already on the screen's list.
 */
export function matchScannedSlide(
  pending: PendingStorageSlideNode[],
  rawInput: string,
  listedIds: Set<number>,
): ScanResult | null {
  const scanned = normalizeCode(rawInput);
  if (!scanned) return null;

  // A sticker's QR holds accession + block code run together, so it never
  // appears inside the readable `code` label — match it against `barcodes`.
  // Falling back to a prefix also lets staff type just an accession no.
  const exact: PendingSlideMatch[] = [];
  const prefix: PendingSlideMatch[] = [];

  pending.forEach((caseNode) => {
    caseNode.children?.forEach((slide) => {
      const codes = (slide.barcodes ?? [slide.code]).map(normalizeCode);
      if (codes.some((c) => c === scanned)) {
        exact.push({ slide, accessionNo: caseNode.code });
      } else if (codes.some((c) => c.startsWith(scanned))) {
        prefix.push({ slide, accessionNo: caseNode.code });
      }
    });
  });

  const candidates = exact.length > 0 ? exact : prefix;
  if (candidates.length === 0) return { status: "not_found" };

  // A full barcode is unique to one case; a short or partial one need not be,
  // and filing a slide under the wrong case is worse than making staff pick.
  const matchedCases = new Set(candidates.map((c) => c.accessionNo));
  if (matchedCases.size > 1) {
    return { status: "ambiguous", caseCount: matchedCases.size };
  }

  // One QR covers every slide cut from the same block, so a tech filing two
  // stains of one block scans the same code twice — take the next one not on
  // the list rather than refusing the second slide as a duplicate.
  const next = candidates.find((c) => !listedIds.has(c.slide.id));
  return next ? { status: "found", match: next } : { status: "already_listed" };
}

/** Every slide (not case) row in the pending tree whose key is selected. */
export function selectedPendingSlides(
  pending: PendingStorageSlideNode[],
  selectedKeys: Key[],
): PendingSlideMatch[] {
  const picked: PendingSlideMatch[] = [];
  pending.forEach((caseNode) => {
    caseNode.children?.forEach((slide) => {
      if (selectedKeys.includes(slide.key)) {
        picked.push({ slide, accessionNo: caseNode.code });
      }
    });
  });
  return picked;
}

/** The id of the slide a storage row points at, in whichever of the three
 * stain tables it lives. */
export const detailStainId = (r: SlideStorageDetailResponse): number | undefined =>
  r.stain_id ?? r.stain?.id ?? r.gyne_stain?.id ?? r.nongyne_stain?.id;

export const detailAccessionNo = (r: SlideStorageDetailResponse): string => {
  if (r.gyne_stain) return r.gyne_stain.case?.accession_no || "-";
  if (r.nongyne_stain) return r.nongyne_stain.case?.accession_no || "-";
  return r.stain?.block?.specimen?.case?.accession_no || "-";
};

export const detailSlideLabel = (r: SlideStorageDetailResponse): string => {
  if (r.gyne_stain) {
    const testName = r.gyne_stain.test?.name || "Pap";
    return `${testName} #${r.gyne_stain.slide_no}`;
  }
  if (r.nongyne_stain) {
    const testName = r.nongyne_stain.test?.name || "H&E";
    return `${testName} #${r.nongyne_stain.slide_no}`;
  }
  const blockCode = r.stain?.block?.block_code || "-";
  const slideNo = r.stain?.slide_no || "";
  const testName = r.stain?.test?.name || "H&E";
  return `${blockCode} (Slide #${slideNo}) — ${testName}`;
};
