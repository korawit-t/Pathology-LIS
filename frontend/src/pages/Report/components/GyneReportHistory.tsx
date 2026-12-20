import React, { useEffect, useState, useCallback, forwardRef, useImperativeHandle } from "react";
import { Table, Tag, Button, Space, Typography, message, Divider } from "antd";
import { FileSearchOutlined } from "@ant-design/icons";
import GyneDiagnosisService from "../../../services/gyneDiagnosisService";
import GyneCytologyCaseService from "../../../services/gyneCytoCaseService";
import legacyReportService from "../../../services/legacyReportService";
import { ArchiveItem } from "../../../services/archiveService";
import dayjs from "dayjs";
import AccessionTag from "../../../components/AccessionTag";
import ReportPreviewModal from "../../../components/ReportPreviewModal";
import logger from "../../../utils/logger";

const { Text, Title } = Typography;

const PAGE_SIZE = 20;

interface Props {
  hospital_id?: number;
}

export interface ReportHistoryHandle {
  search: (value: string) => void;
}

const GyneReportHistory = forwardRef<ReportHistoryHandle, Props>(({ hospital_id }, ref) => {
  const [rows, setRows] = useState<ArchiveItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [searchText, setSearchText] = useState<string | undefined>(undefined);

  const [previewLoadingId, setPreviewLoadingId] = useState<string | null>(null);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);

  const fetchData = useCallback(async (p: number, search?: string) => {
    setLoading(true);
    try {
      const data = await GyneDiagnosisService.getArchive(p, PAGE_SIZE, search, hospital_id);
      setRows(data.items);
      setTotal(data.total);
    } catch (error) {
      logger.error("Fetch Error:", error);
      message.error("ไม่สามารถดึงข้อมูลรายงานได้");
    } finally {
      setLoading(false);
    }
  }, [hospital_id]);

  useEffect(() => { fetchData(1, undefined); }, [fetchData]);

  const onSearch = useCallback((value: string) => {
    const s = value.trim() || undefined;
    setSearchText(s);
    setPage(1);
    fetchData(1, s);
  }, [fetchData]);

  useImperativeHandle(ref, () => ({ search: onSearch }), [onSearch]);

  const isOutlabOnly = (row: ArchiveItem) =>
    row.source !== "legacy" &&
    row.status?.toLowerCase() !== "published" &&
    !!row.has_outlab_result;

  const handleViewPDF = async (row: ArchiveItem) => {
    const key = `${row.source}-${row.id}`;
    try {
      setPreviewLoadingId(key);
      const blob =
        row.source === "legacy"
          ? await legacyReportService.getPdf("gyne", row.id)
          : isOutlabOnly(row)
            ? await GyneCytologyCaseService.downloadOutlabTestResult(row.case_id!)
            : await GyneDiagnosisService.getReportPdf(row.id);
      const url = URL.createObjectURL(blob);
      if (pdfUrl) URL.revokeObjectURL(pdfUrl);
      setPdfUrl(url);
      setIsModalOpen(true);
      if (row.source === "legacy") legacyReportService.markRead("gyne", row.id).catch(() => {});
    } catch (error) {
      logger.error("View PDF Error:", error);
      message.error("ไม่สามารถโหลดรายงานได้");
    } finally {
      setPreviewLoadingId(null);
    }
  };

  useEffect(() => {
    return () => { if (pdfUrl) URL.revokeObjectURL(pdfUrl); };
  }, [pdfUrl]);

  const columns = [
    {
      title: "Accession No.",
      dataIndex: "accession_no",
      key: "accession_no",
      width: 140,
      render: (text: string) => <AccessionTag value={text} copyable />,
    },
    {
      title: "Patient",
      key: "patient",
      render: (_: unknown, r: ArchiveItem) => (
        <Space direction="vertical" size={0}>
          <Text strong>
            {[r.patient_title, r.patient_name, r.patient_ln].filter(Boolean).join(" ") || "-"}
          </Text>
          <Text type="secondary" style={{ fontSize: 12 }}>
            HN: {r.patient_hn || "-"}
            {r.patient_gender ? ` | ${r.patient_gender}` : ""}
            {r.patient_age ? ` (${r.patient_age}y)` : ""}
          </Text>
        </Space>
      ),
    },
    {
      title: "Department",
      dataIndex: "department_name",
      key: "department_name",
      render: (v: string) => v ? <Tag color="purple">{v}</Tag> : <Text type="secondary">-</Text>,
    },
    {
      title: "Specimen",
      dataIndex: "specimen",
      key: "specimen",
      width: 180,
      render: (v: string) => v
        ? <span style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{v}</span>
        : <Text type="secondary">-</Text>,
    },
    {
      title: "Clinician",
      dataIndex: "clinician_name",
      key: "clinician_name",
      render: (v: string) => v || <Text type="secondary">-</Text>,
    },
    {
      title: "Pathologist",
      dataIndex: "pathologist_name",
      key: "pathologist_name",
      render: (text: string) => <Tag color="geekblue">{text || "-"}</Tag>,
    },
    {
      title: "Interpretation",
      key: "interp",
      render: (_: unknown, r: ArchiveItem) => {
        const text = r.interpretation || r.adequacy_text || r.category_1_text;
        return (
          <div style={{ maxWidth: 200, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
            {text || "-"}
          </div>
        );
      },
    },
    {
      title: "Date",
      dataIndex: "date",
      key: "date",
      width: 120,
      render: (d: string) => (d ? dayjs(d).format("DD/MM/YYYY") : "-"),
    },
    {
      title: "Status",
      dataIndex: "status",
      key: "status",
      width: 110,
      render: (s: string, r: ArchiveItem) => {
        if (isOutlabOnly(r)) return <Tag color="cyan">OUT-LAB RESULT</Tag>;
        return <Tag color={s?.toLowerCase() === "published" ? "green" : s?.toLowerCase() === "cancelled" ? "red" : "orange"}>{s?.toUpperCase() || "-"}</Tag>;
      },
    },
    {
      title: "PDF",
      key: "pdf",
      width: 110,
      fixed: "right" as const,
      render: (_: unknown, r: ArchiveItem) => {
        const canView = r.source === "legacy" || r.status?.toLowerCase() === "published" || isOutlabOnly(r);
        if (r.status?.toLowerCase() === "cancelled") return <Text type="secondary">-</Text>;
        if (!canView) return <Text type="secondary" style={{ fontSize: 12 }}>In Progress</Text>;
        return (
          <Button
            type="primary"
            ghost
            size="small"
            icon={<FileSearchOutlined />}
            loading={previewLoadingId === `${r.source}-${r.id}`}
            onClick={() => handleViewPDF(r)}
          >
            View PDF
          </Button>
        );
      },
    },
  ];

  return (
    <>
      <div style={{ marginBottom: 16 }}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          Total {total} records (current + legacy)
        </Text>
      </div>
      <Table
        dataSource={rows}
        columns={columns}
        rowKey={(r) => `${r.source}-${r.id}`}
        loading={loading}
        scroll={{ x: 1390, y: "calc(100vh - 360px)" }}
        sticky
        size="middle"
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total,
          showSizeChanger: false,
          onChange: (p) => {
            setPage(p);
            fetchData(p, searchText);
          },
          showTotal: (t) => `Total ${t} records`,
        }}
        expandable={{
          rowExpandable: (r) => r.source === "current",
          expandedRowRender: (r) => (
            <div style={{ background: "#fafafa", padding: 24, borderRadius: 8, border: "1px solid #f0f0f0" }}>
              <Title level={5}>
                <FileSearchOutlined /> Report Details (ID: {r.id})
              </Title>
              <Divider style={{ margin: "12px 0" }} />
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 20 }}>
                <Space direction="vertical">
                  <div><Text type="secondary"><b>Clinician:</b></Text><p>{r.clinician_name || "-"}</p></div>
                </Space>
              </div>
              <Divider plain>Diagnostic Result</Divider>
              <div style={{ background: "#fff", padding: 16, borderRadius: 8, border: "1px solid #f0f0f0" }}>
                <p><b>Adequacy:</b> {r.adequacy_text || "-"}</p>
                <Divider style={{ margin: "12px 0" }} />
                <p><b>Interpretation/Result:</b></p>
                <div style={{ background: "#f9f0ff", padding: 10, borderRadius: 4, border: "1px solid #d3adf7", color: "#391085" }}>
                  {r.interpretation || "-"}
                </div>
                <div style={{ marginTop: 12 }}>
                  <p><b>Bethesda Category:</b></p>
                  {r.category_1_text && <Tag color="magenta">{r.category_1_text}</Tag>}
                </div>
              </div>
            </div>
          ),
        }}
      />
      <ReportPreviewModal open={isModalOpen} pdfUrl={pdfUrl} onCancel={() => setIsModalOpen(false)} />
    </>
  );
});

export default GyneReportHistory;
