import { downloadCsv, exportToCsv } from "./exportCsv";

/** The text of the file the last export saved, without the BOM. */
let saved = "";
const RealBlob = globalThis.Blob;

beforeEach(() => {
  saved = "";
  vi.stubGlobal(
    "Blob",
    class extends RealBlob {
      constructor(parts: BlobPart[], options?: BlobPropertyBag) {
        super(parts, options);
        saved = parts.join("").replace(/^\uFEFF/, "");
      }
    },
  );
  URL.createObjectURL = vi.fn(() => "blob:test");
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const field = (value: unknown) => {
  downloadCsv("f", [[value]]);
  return saved;
};

describe("text that a spreadsheet would run as a formula", () => {
  it.each([
    ["=1+1", "'=1+1"],
    ["+1+1", "'+1+1"],
    ["-Adenocarcinoma", "'-Adenocarcinoma"],
    ["- Adenocarcinoma", "'- Adenocarcinoma"],
    ["-2+3", "'-2+3"],
    ["@SUM(A1)", "'@SUM(A1)"],
    ["\t=1+1", "'\t=1+1"],
    ['=HYPERLINK("http://example.test","open")', `"'=HYPERLINK(""http://example.test"",""open"")"`],
  ])("%j is written as text", (value, written) => {
    expect(field(value)).toBe(written);
  });

  it("cannot start a new cell from the middle of a value", () => {
    // A bare \r ends the row, which would leave "=1+1" at the start of one.
    expect(field("note\r=1+1")).toBe('"note\r=1+1"');
  });
});

describe("values that are left as they are", () => {
  it.each([
    [-5, "-5"],
    [-1.25, "-1.25"],
    [0, "0"],
    ["-12.5", "-12.5"],
    ["-12.5%", "-12.5%"],
    ["-", "-"],
    ["+", "+"],
    ["ER+, PR-", '"ER+, PR-"'],
    ["S26-00001", "S26-00001"],
    ["", ""],
    [null, ""],
    [undefined, ""],
  ])("%j", (value, written) => {
    expect(field(value)).toBe(written);
  });
});

it("covers cells, rendered cells, headers and the preamble of a table export", () => {
  exportToCsv(
    "table",
    [{ name: "=1+1", delta: -3 }],
    [
      { header: "Name", key: "name" },
      { header: "=2+2", key: "name", render: (v) => `@${v}` },
      { header: "Delta", key: "delta" },
    ],
    { preamble: [["Search", "=3+3"]] },
  );

  expect(saved).toBe(["Search,'=3+3", "Name,'=2+2,Delta", "'=1+1,'@=1+1,-3"].join("\n"));
});

it("is the only place that writes a CSV file", () => {
  // Five report pages used to carry their own copy of the escaping.
  const sources = import.meta.glob("../**/*.{ts,tsx}", {
    query: "?raw",
    import: "default",
    eager: true,
  }) as Record<string, string>;
  const writers = Object.entries(sources)
    .filter(([path, code]) => !path.includes(".test.") && code.includes("text/csv"))
    .map(([path]) => path);

  expect(writers).toEqual(["./exportCsv.ts"]);
});
