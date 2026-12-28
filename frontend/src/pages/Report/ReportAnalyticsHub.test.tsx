import React from "react";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { App as AntdApp } from "antd";
import ReportAnalyticsHub from "./ReportAnalyticsHub";
import SystemSettingService from "../../services/systemSettingService";

const mockUseAuth = vi.fn();
vi.mock("../../hooks/useAuth", () => ({ useAuth: () => mockUseAuth() }));
vi.mock("../../contexts/ThemeContext", () => ({
  useTheme: () => ({ isDarkMode: false }),
}));
vi.mock("../../services/systemSettingService", () => ({
  default: { getSettings: vi.fn().mockResolvedValue({ enable_cyto_path_qc: true }) },
}));

// Each tab's page has its own tests; here only which tabs are offered matters.
const { stub } = vi.hoisted(() => ({
  stub: (name: string) => ({ default: () => name }),
}));
vi.mock("./WorkloadDashboard", () => stub("workload"));
vi.mock("./StatReviewPage", () => stub("stat-review"));
vi.mock("./CytologyStatPage", () => ({ StatPanel: () => "cyto-stats" }));
vi.mock("./TATDashboard", () => stub("tat"));
vi.mock("./CancerRegistryPage", () => stub("cancer-registry"));
vi.mock("./TumorRegistryPage", () => stub("tumor-registry"));
vi.mock("./LabTechStatPage", () => stub("lab-tech"));
vi.mock("./SlideQualityStatPage", () => stub("slide-quality"));
vi.mock("./CytoHistoCorrelationReport", () => stub("cyto-histo"));
vi.mock("./CytoPathConcordanceReport", () => stub("cyto-path"));
vi.mock("./CytoWorkloadPage", () => stub("cyto-workload"));
vi.mock("./CytoTATDashboard", () => stub("cyto-tat"));
vi.mock("./IHCStatPage", () => stub("ihc-stats"));
vi.mock("./IhcTatDashboard", () => stub("ihc-tat"));
vi.mock("./StaffRegistrationPage", () => stub("staff-registration"));
vi.mock("./StaffGrossPage", () => stub("staff-gross"));
vi.mock("./HistoPage", () => stub("histo"));
vi.mock("./StorageWorkloadPage", () => stub("storage"));
vi.mock("./OutlabWorkloadPage", () => stub("outlab"));
vi.mock("./DiagnosisSearchPage", () => stub("diagnosis-search"));

const asRoles = (roles: string[]) => mockUseAuth.mockReturnValue({ user: { id: 1, roles } });

const qualityTabs = async () => {
  render(
    <AntdApp>
      <ReportAnalyticsHub />
    </AntdApp>,
  );
  // Settings (enable_cyto_path_qc) decide the concordance tab: let them land
  // first, so a missing tab means the role check left it out.
  await act(async () => {
    await (SystemSettingService.getSettings as ReturnType<typeof vi.fn>).mock.results[0].value;
  });
  fireEvent.click(screen.getByText("Quality & Registry"));
  await screen.findByText("Slide Quality");
};

describe("ReportAnalyticsHub quality tabs", () => {
  it("offers the front desk neither correlation tab, since the server refuses both", async () => {
    asRoles(["register"]);
    await qualityTabs();

    expect(screen.queryByText("Cyto-Histo Correlation")).not.toBeInTheDocument();
    expect(screen.queryByText("Cyto–Path Concordance")).not.toBeInTheDocument();
  });

  it("still offers a pathologist both", async () => {
    asRoles(["pathologist"]);
    await qualityTabs();

    expect(screen.getByText("Cyto-Histo Correlation")).toBeInTheDocument();
    expect(screen.getByText("Cyto–Path Concordance")).toBeInTheDocument();
  });

  it("offers both to someone who screens cytology and also registers cases", async () => {
    asRoles(["cytotechnologist", "register"]);
    await qualityTabs();

    expect(screen.getByText("Cyto-Histo Correlation")).toBeInTheDocument();
    expect(screen.getByText("Cyto–Path Concordance")).toBeInTheDocument();
  });

  it("offers histo the correlations but not concordance, as the server does", async () => {
    asRoles(["histo"]);
    await qualityTabs();

    expect(screen.getByText("Cyto-Histo Correlation")).toBeInTheDocument();
    expect(screen.queryByText("Cyto–Path Concordance")).not.toBeInTheDocument();
  });
});
