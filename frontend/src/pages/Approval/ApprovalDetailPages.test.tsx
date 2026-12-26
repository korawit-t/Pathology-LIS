import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { App as AntdApp } from "antd";
import GyneApprovalDetailPage from "./GyneApprovalDetailPage";
import NongyneApprovalDetailPage from "./NongyneApprovalDetailPage";
import GyneDiagnosisService from "../../services/gyneDiagnosisService";
import NongyneReportService from "../../services/nongyneReportService";

vi.mock("../../services/gyneDiagnosisService", () => ({
  default: { getReportById: vi.fn(), getReportsByCase: vi.fn(), getReportPdf: vi.fn() },
}));
vi.mock("../../services/nongyneReportService", () => ({
  default: { getReportById: vi.fn(), getReportsByCase: vi.fn(), getReportPdf: vi.fn() },
}));
vi.mock("./hooks/useApproval", () => ({
  useApproval: () => ({ processApproval: vi.fn(), loading: false }),
}));

beforeEach(() => {
  vi.clearAllMocks();
  globalThis.URL.createObjectURL = vi.fn(() => "blob:pdf");
  globalThis.URL.revokeObjectURL = vi.fn();
});

/** Reports and cases number separately. The pages looked the id up as a case
 * first, and showed (and approved) the report of whichever patient had it. */
describe.each([
  ["gyne", GyneApprovalDetailPage, GyneDiagnosisService],
  ["non-gyne", NongyneApprovalDetailPage, NongyneReportService],
])("%s approval page", (_kind, Page, service) => {
  const reports = service as unknown as Record<string, ReturnType<typeof vi.fn>>;

  it("opens the report it was asked for, not the one of the case with that number", async () => {
    reports.getReportById.mockResolvedValue({
      id: 40, status: "pending_approval", accession_no: "ASKED-FOR", patient_name: "Malee",
    });
    reports.getReportsByCase.mockResolvedValue([
      { id: 77, status: "pending_approval", accession_no: "CASE-40", patient_name: "Somchai" },
    ]);
    reports.getReportPdf.mockResolvedValue(new Blob(["pdf"]));

    render(<AntdApp><Page reportId={40} onBack={vi.fn()} /></AntdApp>);

    expect((await screen.findAllByText(/ASKED-FOR/)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/CASE-40/)).not.toBeInTheDocument();
    await waitFor(() => expect(reports.getReportPdf).toHaveBeenCalledExactlyOnceWith(40));
    expect(reports.getReportsByCase).not.toHaveBeenCalled();
  });
});
