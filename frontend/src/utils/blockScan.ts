/** Scanners vary on case and on the separators they emit, and a hand-typed
 * accession no has its own spacing, so compare on letters and digits only. */
export const normalizeCode = (value: string): string =>
  value.toUpperCase().replace(/[^A-Z0-9]/g, "");

/** A block a scan box can pick. */
export interface ScanCandidate<T> {
  accessionNo?: string | null;
  /** The block's label, with or without the accession no in front of it. */
  blockCode?: string | null;
  item: T;
}

export type BlockScanResult<T> =
  | { status: "found"; item: T }
  | { status: "not_found" }
  | { status: "ambiguous"; caseCount: number };

/**
 * Find the block a scan (or a typed code) means. Returns null for an empty
 * input.
 *
 * Nearly every case has an A1, so the label alone doesn't say whose block it
 * is. It is accepted only while a single case in `candidates` has that block;
 * otherwise the accession no has to come with it.
 */
export function findScannedBlock<T>(
  candidates: ScanCandidate<T>[],
  rawInput: string,
): BlockScanResult<T> | null {
  const scanned = normalizeCode(rawInput);
  if (!scanned) return null;

  const full: ScanCandidate<T>[] = [];
  const labelOnly: ScanCandidate<T>[] = [];

  candidates.forEach((candidate) => {
    const accession = normalizeCode(candidate.accessionNo ?? "");
    const code = normalizeCode(candidate.blockCode ?? "");
    const label = code.startsWith(accession) ? code.slice(accession.length) : code;
    if (!label) return;
    if (accession + label === scanned) full.push(candidate);
    else if (label === scanned) labelOnly.push(candidate);
  });

  const matches = full.length > 0 ? full : labelOnly;
  if (matches.length === 0) return { status: "not_found" };

  const caseCount = new Set(matches.map((m) => m.accessionNo)).size;
  if (caseCount > 1) return { status: "ambiguous", caseCount };

  return { status: "found", item: matches[0].item };
}

/** What to tell someone whose code fits a block of more than one case. */
export const ambiguousBlockMessage = (rawInput: string, caseCount: number): string =>
  `"${rawInput.trim()}" is in ${caseCount} cases. Scan or type the accession no with it, or pick the block from the list.`;
