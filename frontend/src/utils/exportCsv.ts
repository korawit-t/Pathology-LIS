interface ExportColumn {
  header: string;
  key: string;
  render?: (value: unknown, row: Record<string, unknown>) => string | number;
}

interface ExportOptions {
  /** Rows written above the header — used to stamp the search criteria and
   *  totals onto the file so an exported report explains itself once it has
   *  been detached from the screen it came from. */
  preamble?: (string | number)[][];
}

// Excel runs a cell from a CSV as a formula when its text starts with one of
// these, and names, diagnoses and notes are typed by people.
const LOOKS_LIKE_FORMULA = /^\s*[=+\-@][\s\S]/;
// A negative number that reached here as a string (toFixed, "%") is a number.
const NEGATIVE_NUMBER = /^-\d+(\.\d+)?%?$/;

/** One CSV field. Text that would be read as a formula gets a leading
 *  apostrophe, the only way a CSV can say "this is text"; Excel shows it.
 *  Numbers are written as they are. A lone "-" or "+" is not a formula. */
function csvField(value: unknown): string {
  let s = value === null || value === undefined ? "" : String(value);
  if (typeof value !== "number" && LOOKS_LIKE_FORMULA.test(s) && !NEGATIVE_NUMBER.test(s)) {
    s = `'${s}`;
  }
  // \r too: left bare it ends the row, and the rest of the text starts a cell.
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** Download rows of cells as a CSV file. Every CSV the app writes goes through
 *  here, so that no page has its own copy of the escaping to forget. */
export function downloadCsv(filename: string, rows: unknown[][]) {
  const csv = rows.map((cells) => cells.map(csvField).join(",")).join("\n");
  // Leading BOM: without it Excel reads the file as ANSI and Thai text arrives
  // as mojibake, which is the whole reason this file is Excel-openable at all.
  const blob = new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename.endsWith(".csv") ? filename : `${filename}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

export function exportToCsv(
  filename: string,
  rows: Record<string, unknown>[],
  columns: ExportColumn[],
  options: ExportOptions = {},
) {
  downloadCsv(filename, [
    ...(options.preamble ?? []),
    columns.map((c) => c.header),
    ...rows.map((row) =>
      columns.map((c) => (c.render ? c.render(row[c.key], row) : row[c.key])),
    ),
  ]);
}
