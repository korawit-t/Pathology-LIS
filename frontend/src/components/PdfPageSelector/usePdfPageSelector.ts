import { useEffect, useRef, useState } from "react";
import {
  extractPdfPages,
  loadPdfDocument,
  renderAllPdfThumbnails,
  renderPdfPage,
  type LoadedPdf,
} from "./pdfPageUtils";
import logger from "../../utils/logger";

const PREVIEW_SCALE = 1.4;

export interface UsePdfPageSelectorResult {
  /** null while inspecting, or for single-page/unparsable PDFs (no picker UI needed). */
  pageCount: number | null;
  selectedPages: number[];
  thumbnails: string[];
  loadingThumbnails: boolean;
  previewPageNo: number | null;
  previewSrc: string | undefined;
  previewLoading: boolean;
  ensurePreview: (pageNo: number) => void;
  togglePage: (pageNo: number) => void;
  selectAll: () => void;
  clearAll: () => void;
  /** The ticked pages could not be taken out of this PDF (locked against
   * editing, or damaged), so nothing is ready to upload. */
  extractFailed: boolean;
}

/**
 * Drives the "select which pages to upload" flow: inspects the dropped PDF,
 * and — if it has more than one page — renders thumbnails (all pre-selected,
 * so leaving everything checked reproduces "upload the whole file") plus an
 * on-demand higher-res preview per page. Calls `onReady` with whatever File
 * should actually be uploaded (the original file, a page-subset PDF built
 * client-side, or null while no file matches the ticked pages: none is ticked,
 * the subset is still being built, or it can't be built). An unticked page may
 * be another patient's result, so the whole file is never a stand-in for a
 * subset. Presentation is left to the caller — see PdfPageThumbnailStrip /
 * PdfPagePreviewPane for the pieces this pairs with.
 */
export function usePdfPageSelector(
  file: File | null,
  onReady: (finalFile: File | null) => void,
): UsePdfPageSelectorResult {
  const [pageCount, setPageCount] = useState<number | null>(null);
  const [selectedPages, setSelectedPages] = useState<number[]>([]);
  const [thumbnails, setThumbnails] = useState<string[]>([]);
  const [loadingThumbnails, setLoadingThumbnails] = useState(false);
  const [previewPageNo, setPreviewPageNo] = useState<number | null>(null);
  const [previewCache, setPreviewCache] = useState<Record<number, string>>({});
  const [previewLoading, setPreviewLoading] = useState(false);
  const [extractFailed, setExtractFailed] = useState(false);
  const requestIdRef = useRef(0);
  // One per tick, so a slow subset can't replace the one ticked after it.
  const selectionIdRef = useRef(0);
  const docRef = useRef<LoadedPdf | null>(null);

  const ensurePreview = (pageNo: number) => {
    setPreviewPageNo(pageNo);
    if (previewCache[pageNo] || !docRef.current) return;
    const requestId = requestIdRef.current;
    setPreviewLoading(true);
    renderPdfPage(docRef.current.doc, pageNo, PREVIEW_SCALE)
      .then((src) => {
        if (requestIdRef.current !== requestId) return;
        setPreviewCache((prev) => ({ ...prev, [pageNo]: src }));
      })
      .catch((err) => logger.error("Failed to render page preview:", err))
      .finally(() => {
        if (requestIdRef.current !== requestId) return;
        setPreviewLoading(false);
      });
  };

  // Inspect + (if multi-page) render thumbnails whenever a new file is dropped.
  useEffect(() => {
    const requestId = ++requestIdRef.current;
    selectionIdRef.current++;
    docRef.current?.destroy();
    docRef.current = null;
    setPageCount(null);
    setSelectedPages([]);
    setThumbnails([]);
    setPreviewPageNo(null);
    setPreviewCache({});
    setExtractFailed(false);

    // Also while the new file is being read: the one handed over last is
    // another file.
    onReady(null);
    if (!file) return;

    setLoadingThumbnails(true);
    loadPdfDocument(file)
      .then(async (loaded) => {
        if (requestIdRef.current !== requestId) {
          await loaded.destroy();
          return;
        }
        if (loaded.doc.numPages <= 1) {
          await loaded.destroy();
          onReady(file);
          return;
        }
        docRef.current = loaded;
        const count = loaded.doc.numPages;
        setPageCount(count);
        setSelectedPages(Array.from({ length: count }, (_, i) => i + 1));
        onReady(file);
        const thumbs = await renderAllPdfThumbnails(loaded.doc);
        if (requestIdRef.current !== requestId) return;
        setThumbnails(thumbs);
        ensurePreview(1);
      })
      .catch((err) => {
        logger.error("Failed to inspect/render PDF:", err);
        if (requestIdRef.current !== requestId) return;
        // Don't block the upload just because preview parsing failed.
        onReady(file);
      })
      .finally(() => {
        if (requestIdRef.current !== requestId) return;
        setLoadingThumbnails(false);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file]);

  // Free the parsed document on unmount too.
  useEffect(() => () => { docRef.current?.destroy(); }, []);

  const applySelection = (pages: number[]) => {
    setSelectedPages(pages);
    setExtractFailed(false);
    if (!file || !pageCount) return;
    const selectionId = ++selectionIdRef.current;
    if (pages.length === pageCount) {
      onReady(file);
      return;
    }
    // Nothing to upload until the subset exists: the last file handed over
    // still has the page that was just unticked.
    onReady(null);
    if (pages.length === 0) return;
    extractPdfPages(file, pages)
      .then((sliced) => {
        if (selectionIdRef.current !== selectionId) return;
        onReady(sliced);
      })
      .catch((err) => {
        logger.error("Failed to extract selected PDF pages:", err);
        if (selectionIdRef.current !== selectionId) return;
        setExtractFailed(true);
      });
  };

  const togglePage = (pageNo: number) => {
    const next = selectedPages.includes(pageNo)
      ? selectedPages.filter((p) => p !== pageNo)
      : [...selectedPages, pageNo];
    applySelection(next);
  };

  return {
    pageCount,
    selectedPages,
    thumbnails,
    loadingThumbnails,
    previewPageNo,
    previewSrc: previewPageNo ? previewCache[previewPageNo] : undefined,
    previewLoading,
    ensurePreview,
    togglePage,
    selectAll: () => {
      if (pageCount) applySelection(Array.from({ length: pageCount }, (_, i) => i + 1));
    },
    clearAll: () => applySelection([]),
    extractFailed,
  };
}
