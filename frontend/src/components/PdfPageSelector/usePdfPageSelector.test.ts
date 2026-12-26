import { renderHook, waitFor } from "@testing-library/react";
import { act } from "react";
import { usePdfPageSelector } from "./usePdfPageSelector";
import { extractPdfPages, loadPdfDocument } from "./pdfPageUtils";

vi.mock("./pdfPageUtils", () => ({
  extractPdfPages: vi.fn(),
  loadPdfDocument: vi.fn(),
  renderAllPdfThumbnails: vi.fn().mockResolvedValue([]),
  renderPdfPage: vi.fn().mockResolvedValue("data:,"),
}));
vi.mock("../../utils/logger", () => ({ default: { error: vi.fn() } }));

const extract = vi.mocked(extractPdfPages);
const loadPdf = vi.mocked(loadPdfDocument);

const pdf = (name: string) => new File(["%PDF"], name, { type: "application/pdf" });
const deferred = <T,>() => {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
};

/** What the caller would upload if the user pressed the button now. */
const setup = async (file: File) => {
  let ready: File | null | undefined;
  const view = renderHook(({ f }) => usePdfPageSelector(f, (r) => { ready = r; }), {
    initialProps: { f: file },
  });
  await waitFor(() => expect(view.result.current.pageCount).toBe(3));
  return { ...view, ready: () => ready };
};

beforeEach(() => {
  vi.clearAllMocks();
  loadPdf.mockResolvedValue({ doc: { numPages: 3 }, destroy: vi.fn() } as never);
});

describe("usePdfPageSelector", () => {
  it("hands over the whole file while every page is ticked", async () => {
    const whole = pdf("result.pdf");
    const { ready } = await setup(whole);
    expect(ready()).toBe(whole);
  });

  it("never offers the whole file when the ticked pages can't be taken out of it", async () => {
    extract.mockRejectedValue(new Error("Input document to `PDFDocument.load` is encrypted"));
    const whole = pdf("locked.pdf");
    const { result, ready } = await setup(whole);

    act(() => result.current.togglePage(2));

    await waitFor(() => expect(result.current.extractFailed).toBe(true));
    expect(ready()).toBeNull();

    // All pages again is a choice the user makes, and needs no extraction.
    act(() => result.current.selectAll());
    expect(ready()).toBe(whole);
    expect(result.current.extractFailed).toBe(false);
  });

  it("has nothing to upload while the ticked pages are being taken out", async () => {
    const job = deferred<File>();
    extract.mockReturnValue(job.promise);
    const { result, ready } = await setup(pdf("result.pdf"));

    act(() => result.current.togglePage(2));
    expect(ready()).toBeNull();

    const subset = pdf("subset.pdf");
    await act(async () => job.resolve(subset));
    expect(ready()).toBe(subset);
  });

  it("goes by the last tick when an earlier one finishes later", async () => {
    const first = deferred<File>();
    const second = deferred<File>();
    extract.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    const { result, ready } = await setup(pdf("result.pdf"));

    act(() => result.current.togglePage(2));
    act(() => result.current.togglePage(3));
    const wanted = pdf("page-1.pdf");
    await act(async () => second.resolve(wanted));
    await act(async () => first.resolve(pdf("pages-1-3.pdf")));

    expect(ready()).toBe(wanted);
  });

  it("drops the previous file as soon as another is chosen", async () => {
    const { rerender, ready } = await setup(pdf("patient-a.pdf"));
    loadPdf.mockReturnValue(new Promise(() => {}) as never);

    rerender({ f: pdf("patient-b.pdf") });
    expect(ready()).toBeNull();
  });
});
