import type { ComponentType } from "react";
import { render, screen } from "@testing-library/react";
import { App as AntdApp } from "antd";
import SurgicalReportHistory from "./SurgicalReportHistory";
import GyneReportHistory from "./GyneReportHistory";
import NonGyneReportHistory from "./NonGyneReportHistory";
import SurgicalReportService from "../../../services/surgicalReportService";
import GyneDiagnosisService from "../../../services/gyneDiagnosisService";
import NongyneDiagnosisService from "../../../services/nongyneDiagnosisService";

vi.mock("../../../services/surgicalReportService", () => ({ default: { getArchive: vi.fn() } }));
vi.mock("../../../services/gyneDiagnosisService", () => ({ default: { getArchive: vi.fn() } }));
vi.mock("../../../services/nongyneDiagnosisService", () => ({ default: { getArchive: vi.fn() } }));

const TABLES: [string, ComponentType, unknown][] = [
  ["surgical", SurgicalReportHistory as ComponentType, SurgicalReportService.getArchive],
  ["gyne", GyneReportHistory as ComponentType, GyneDiagnosisService.getArchive],
  ["non-gyne", NonGyneReportHistory as ComponentType, NongyneDiagnosisService.getArchive],
];

const archive = (status: string) => ({
  items: [{ source: "current", id: 1, case_id: 1, accession_no: "X26-00001", status }],
  total: 1,
});

describe.each(TABLES)("%s report history", (_name, History, getArchive) => {
  const renderWith = async (status: string) => {
    (getArchive as ReturnType<typeof vi.fn>).mockResolvedValue(archive(status));
    render(
      <AntdApp>
        <History />
      </AntdApp>,
    );
    await screen.findByText("X26-00001");
  };

  it("shows a cancelled case as cancelled, with no PDF and not as in progress", async () => {
    await renderWith("cancelled");

    expect(screen.getByText("CANCELLED")).toBeInTheDocument();
    expect(screen.queryByText("In Progress")).toBeNull();
    expect(screen.queryByRole("button", { name: /View PDF/ })).toBeNull();
  });

  it("still offers the PDF of a published one", async () => {
    await renderWith("published");

    expect(screen.getByRole("button", { name: /View PDF/ })).toBeInTheDocument();
  });
});
