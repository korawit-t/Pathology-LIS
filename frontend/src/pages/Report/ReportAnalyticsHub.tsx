import React, { useState, useEffect } from "react";
import { Tabs } from "antd";
import SystemSettingService from "../../services/systemSettingService";
import { useAuth } from "../../hooks/useAuth";
import { hasAnyRole } from "../../utils/hasRole";
import type { SystemSetting } from "../../types/system";
import {
  BarChartOutlined,
  LineChartOutlined,
  ExperimentOutlined,
  ClockCircleOutlined,
  MedicineBoxOutlined,
  TeamOutlined,
  StarOutlined,
  ScissorOutlined,
  LinkOutlined,
  BgColorsOutlined,
  FormOutlined,
  InboxOutlined,
  SendOutlined,
  FileSearchOutlined,
} from "@ant-design/icons";
import PageContainer from "../../components/Layout/PageContainer";
import WorkloadDashboard from "./WorkloadDashboard";
import StatReviewPage from "./StatReviewPage";
import { StatPanel as CytologyStatPanel } from "./CytologyStatPage";
import TATDashboard from "./TATDashboard";
import CancerRegistryPage from "./CancerRegistryPage";
import TumorRegistryPage from "./TumorRegistryPage";
import LabTechStatPage from "./LabTechStatPage";
import SlideQualityStatPage from "./SlideQualityStatPage";
import CytoHistoCorrelationReport from "./CytoHistoCorrelationReport";
import CytoPathConcordanceReport from "./CytoPathConcordanceReport";
import CytoWorkloadPage from "./CytoWorkloadPage";
import CytoTATDashboard from "./CytoTATDashboard";
import IHCStatPage from "./IHCStatPage";
import IhcTatDashboard from "./IhcTatDashboard";
import StaffRegistrationPage from "./StaffRegistrationPage";
import StaffGrossPage from "./StaffGrossPage";
import HistoPage from "./HistoPage";
import StorageWorkloadPage from "./StorageWorkloadPage";
import OutlabWorkloadPage from "./OutlabWorkloadPage";
import DiagnosisSearchPage from "./DiagnosisSearchPage";

const INNER_STYLE = { paddingTop: 16 };

// Mirrors CAN_READ_DIAGNOSIS_SEARCH in backend app/core/roles.py — the hub page
// itself is open to histo/gross/register, who would only get a 403 from the
// endpoint behind this tab.
const DIAGNOSIS_SEARCH_ROLES = [
  "admin",
  "lab_manager",
  "pathologist",
  "senior_pathologist",
  "cytotechnologist",
] as const;

// Mirrors CAN_READ_UNRELEASED_WORK (CLINICIAN_FACING_ROLES) in the backend:
// the correlation records are pathologists' QA work from before sign-out, so
// an account with none but these roles is refused them.
const RELEASED_ONLY_ROLES = ["register", "clinician", "hospital"] as const;

// Mirrors CAN_READ_CYTO_PATH_QC in backend app/core/roles.py.
const CYTO_PATH_QC_ROLES = [
  "admin",
  "pathologist",
  "senior_pathologist",
  "cytotechnologist",
  "lab_manager",
] as const;

const ReportAnalyticsHub: React.FC = () => {
  const [settings, setSettings] = useState<SystemSetting | null>(null);
  const { user } = useAuth();
  const canSearchDiagnoses = hasAnyRole(user, [...DIAGNOSIS_SEARCH_ROLES]);
  const canReadCorrelations = (user?.roles ?? []).some(
    (role) => !(RELEASED_ONLY_ROLES as readonly string[]).includes(role),
  );
  const canReadCytoPathQc = hasAnyRole(user, [...CYTO_PATH_QC_ROLES]);

  useEffect(() => {
    SystemSettingService.getSettings().then(setSettings).catch(() => {});
  }, []);

  return (
    <PageContainer title="Report Analytics" withCard>
      <Tabs
        size="large"
        defaultActiveKey="surgical"
        items={[
          {
            key: "surgical",
            label: <span><ScissorOutlined style={{ marginRight: 6 }} />Surgical Pathology</span>,
            children: (
              <Tabs
                size="middle"
                defaultActiveKey="workload"
                style={INNER_STYLE}
                items={[
                  {
                    key: "workload",
                    label: <span><BarChartOutlined style={{ marginRight: 6 }} />Workload</span>,
                    children: <WorkloadDashboard />,
                  },
                  {
                    key: "stats",
                    label: <span><LineChartOutlined style={{ marginRight: 6 }} />Stats</span>,
                    children: <StatReviewPage />,
                  },
                  {
                    key: "tat",
                    label: <span><ClockCircleOutlined style={{ marginRight: 6 }} />TAT</span>,
                    children: <TATDashboard />,
                  },
                  {
                    key: "ihc",
                    label: <span><BgColorsOutlined style={{ marginRight: 6 }} />IHC Stats</span>,
                    children: <IHCStatPage />,
                  },
                  {
                    key: "ihc-tat",
                    label: <span><ClockCircleOutlined style={{ marginRight: 6 }} />IHC TAT</span>,
                    children: <IhcTatDashboard />,
                  },
                  ...(canSearchDiagnoses ? [{
                    key: "diagnosis-search",
                    label: <span><FileSearchOutlined style={{ marginRight: 6 }} />Diagnosis Search</span>,
                    children: <DiagnosisSearchPage />,
                  }] : []),
                ]}
              />
            ),
          },
          {
            key: "gyne-cyto",
            label: <span><ExperimentOutlined style={{ marginRight: 6 }} />Gyne Cyto</span>,
            children: (
              <Tabs
                size="middle"
                defaultActiveKey="gyne-stats"
                style={INNER_STYLE}
                items={[
                  {
                    key: "gyne-stats",
                    label: <span><ExperimentOutlined style={{ marginRight: 6 }} />Stats</span>,
                    children: <CytologyStatPanel type="gyne" />,
                  },
                  {
                    key: "cyto-workload",
                    label: <span><TeamOutlined style={{ marginRight: 6 }} />Workload</span>,
                    children: <CytoWorkloadPage />,
                  },
                  {
                    key: "gyne-tat",
                    label: <span><ClockCircleOutlined style={{ marginRight: 6 }} />TAT</span>,
                    children: <CytoTATDashboard type="gyne" />,
                  },
                ]}
              />
            ),
          },
          {
            key: "nongyne-cyto",
            label: <span><ExperimentOutlined style={{ marginRight: 6 }} />Non-Gyne Cyto</span>,
            children: (
              <Tabs
                size="middle"
                defaultActiveKey="nongyne-stats"
                style={INNER_STYLE}
                items={[
                  {
                    key: "nongyne-stats",
                    label: <span><ExperimentOutlined style={{ marginRight: 6 }} />Stats</span>,
                    children: <CytologyStatPanel type="nongyne" />,
                  },
                  {
                    key: "nongyne-tat",
                    label: <span><ClockCircleOutlined style={{ marginRight: 6 }} />TAT</span>,
                    children: <CytoTATDashboard type="nongyne" />,
                  },
                  {
                    key: "nongyne-ihc-tat",
                    label: <span><ClockCircleOutlined style={{ marginRight: 6 }} />IHC TAT</span>,
                    children: <IhcTatDashboard caseType="nongyne" />,
                  },
                ]}
              />
            ),
          },
          {
            key: "quality",
            label: <span><StarOutlined style={{ marginRight: 6 }} />Quality & Registry</span>,
            children: (
              <Tabs
                size="middle"
                defaultActiveKey="slide-quality"
                style={INNER_STYLE}
                items={[
                  {
                    key: "slide-quality",
                    label: <span><StarOutlined style={{ marginRight: 6 }} />Slide Quality</span>,
                    children: <SlideQualityStatPage />,
                  },
                  ...(canReadCorrelations ? [{
                    key: "cyto-histo",
                    label: <span><LinkOutlined style={{ marginRight: 6 }} />Cyto-Histo Correlation</span>,
                    children: <CytoHistoCorrelationReport />,
                  }] : []),
                  ...(settings?.enable_cyto_path_qc && canReadCytoPathQc ? [{
                    key: "cyto-path-concordance",
                    label: <span><TeamOutlined style={{ marginRight: 6 }} />Cyto–Path Concordance</span>,
                    children: <CytoPathConcordanceReport />,
                  }] : []),
                  {
                    key: "cancer-registry",
                    label: <span><MedicineBoxOutlined style={{ marginRight: 6 }} />Cancer Registry</span>,
                    children: <CancerRegistryPage />,
                  },
                  ...(settings?.tumor_registry_enabled ? [{
                    key: "tumor-registry",
                    label: <span><ExperimentOutlined style={{ marginRight: 6 }} />Tumor Registry</span>,
                    children: <TumorRegistryPage />,
                  }] : []),
                ]}
              />
            ),
          },
          {
            key: "staff-productivity",
            label: <span><TeamOutlined style={{ marginRight: 6 }} />Staff Productivity</span>,
            children: (
              <Tabs
                size="middle"
                defaultActiveKey="overview"
                style={INNER_STYLE}
                items={[
                  {
                    key: "overview",
                    label: <span><BarChartOutlined style={{ marginRight: 6 }} />Overview</span>,
                    children: <LabTechStatPage />,
                  },
                  {
                    key: "registration",
                    label: <span><FormOutlined style={{ marginRight: 6 }} />Registration</span>,
                    children: <StaffRegistrationPage />,
                  },
                  {
                    key: "gross",
                    label: <span><ScissorOutlined style={{ marginRight: 6 }} />Grossing</span>,
                    children: <StaffGrossPage />,
                  },
                  {
                    key: "histo",
                    label: <span><ExperimentOutlined style={{ marginRight: 6 }} />Histotechnology</span>,
                    children: <HistoPage />,
                  },
                  {
                    key: "storage",
                    label: <span><InboxOutlined style={{ marginRight: 6 }} />Storage / Filing</span>,
                    children: <StorageWorkloadPage />,
                  },
                  {
                    key: "outlab",
                    label: <span><SendOutlined style={{ marginRight: 6 }} />Outlab Send-out</span>,
                    children: <OutlabWorkloadPage />,
                  },
                ]}
              />
            ),
          },
        ]}
      />
    </PageContainer>
  );
};

export default ReportAnalyticsHub;
