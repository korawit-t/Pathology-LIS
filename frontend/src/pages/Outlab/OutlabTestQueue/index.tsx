import React, { useState, useEffect, useCallback, useRef } from "react";
import {
  Table,
  Tag,
  Button,
  Space,
  Typography,
  Input,
  Tabs,
  Badge,
  Modal,
  Upload,
  Select,
  Alert,
  Tooltip,
  message,
} from "antd";
import type { UploadFile } from "antd/es/upload/interface";
import {
  CloudUploadOutlined,
  ExperimentOutlined,
  FilePdfOutlined,
  InboxOutlined,
  ReloadOutlined,
  UserSwitchOutlined,
  CheckCircleOutlined,
  ClockCircleOutlined,
} from "@ant-design/icons";
import PageContainer from "../../../components/Layout/PageContainer";
import ReportPreviewModal from "../../../components/ReportPreviewModal";
import { usePdfPageSelector } from "../../../components/PdfPageSelector/usePdfPageSelector";
import PdfPageThumbnailStrip from "../../../components/PdfPageSelector/PdfPageThumbnailStrip";
import PdfPagePreviewPane from "../../../components/PdfPageSelector/PdfPagePreviewPane";
import GyneCytologyCaseService from "../../../services/gyneCytoCaseService";
import UserService from "../../../services/userService";
import type { GyneCytologyCase } from "../../../types/gyne-cytology";
import dayjs from "dayjs";
import logger from "../../../utils/logger";
import { getErrorDetail } from "../../../utils/errorHandler";
import { useAuth } from "../../../hooks/useAuth";
import { canApproveOutlabResult } from "../../../constants/roles.constants";

const { Text, Title } = Typography;
const { Dragger } = Upload;
const PAGE_SIZE = 15;

// ── Upload Modal ──────────────────────────────────────────────────────────────

interface UploadModalProps {
  open: boolean;
  caseData: GyneCytologyCase | null;
  onClose: () => void;
  onSuccess: (updatedCase: GyneCytologyCase) => void;
}

const UploadResultModal: React.FC<UploadModalProps> = ({ open, caseData, onClose, onSuccess }) => {
  const [sourceFile, setSourceFile] = useState<File | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const pdfPage = usePdfPageSelector(sourceFile, setFile);
  const showPicker = !!sourceFile && !!pdfPage.pageCount && pdfPage.pageCount > 1;

  useEffect(() => {
    if (!open) {
      setSourceFile(null);
      setFile(null);
    }
  }, [open]);

  const handleConfirm = async () => {
    if (!file || !caseData) return;
    setUploading(true);
    try {
      const updated = await GyneCytologyCaseService.uploadOutlabTestResult(caseData.id, file);
      message.success("อัปโหลดผลตรวจสำเร็จ");
      onSuccess(updated);
      onClose();
    } catch (err) {
      logger.error("Upload outlab test result error", err);
      message.error(getErrorDetail(err) ?? "อัปโหลดล้มเหลว กรุณาลองใหม่");
    } finally {
      setUploading(false);
    }
  };

  return (
    <Modal
      title={
        <Space>
          <CloudUploadOutlined style={{ color: "#1677ff" }} />
          <span>Upload Result — {caseData?.accession_no}</span>
        </Space>
      }
      open={open}
      onCancel={onClose}
      onOk={handleConfirm}
      okText="Confirm Upload"
      cancelText="Cancel"
      okButtonProps={{ disabled: !file, loading: uploading }}
      width={showPicker ? 860 : 480}
    >
      <div style={{ display: "flex", gap: 16, alignItems: "flex-start" }}>
        <div style={{ flex: showPicker ? "0 0 380px" : "1 1 auto", minWidth: 0 }}>
          <div style={{ marginBottom: 12 }}>
            <Text type="secondary">
              Patient: <Text strong>{caseData?.patient?.name}</Text> | HN: <Text strong>{caseData?.hn}</Text>
            </Text>
          </div>
          <Dragger
            accept=".pdf"
            maxCount={1}
            showUploadList={!!sourceFile}
            beforeUpload={(f: UploadFile) => {
              setSourceFile(f as unknown as File);
              return false;
            }}
            onRemove={() => { setSourceFile(null); setFile(null); }}
            fileList={sourceFile ? [{ uid: "1", name: sourceFile.name, status: "done" }] : []}
          >
            <p className="ant-upload-drag-icon">
              <InboxOutlined style={{ color: "#1677ff", fontSize: 40 }} />
            </p>
            <p className="ant-upload-text">Click or drag PDF to upload</p>
            <p className="ant-upload-hint">Only PDF files accepted (max 20 MB)</p>
          </Dragger>
          {showPicker && pdfPage.pageCount && (
            <div style={{ marginTop: 12 }}>
              <PdfPageThumbnailStrip
                pageCount={pdfPage.pageCount}
                selectedPages={pdfPage.selectedPages}
                thumbnails={pdfPage.thumbnails}
                loadingThumbnails={pdfPage.loadingThumbnails}
                previewPageNo={pdfPage.previewPageNo}
                onHoverPage={pdfPage.ensurePreview}
                onTogglePage={pdfPage.togglePage}
                onSelectAll={pdfPage.selectAll}
                onClearAll={pdfPage.clearAll}
                extractFailed={pdfPage.extractFailed}
                maxHeight={340}
              />
            </div>
          )}
        </div>
        {showPicker && (
          <div style={{ flex: 1, minWidth: 0 }}>
            <PdfPagePreviewPane
              previewPageNo={pdfPage.previewPageNo}
              previewSrc={pdfPage.previewSrc}
              previewLoading={pdfPage.previewLoading}
              minHeight={420}
            />
          </div>
        )}
      </div>
    </Modal>
  );
};

// ── Assign Pathologist Modal ───────────────────────────────────────────────────
// Shown right after an upload if the case has no pathologist assigned yet —
// a pathologist must sign off before the result becomes visible to clinicians,
// so someone needs to own that review.

interface AssignPathologistModalProps {
  open: boolean;
  caseId?: number;
  accessionNo?: string;
  onDone: () => void;
}

const AssignPathologistModal: React.FC<AssignPathologistModalProps> = ({ open, caseId, accessionNo, onDone }) => {
  const [pathologists, setPathologists] = useState<{ value: number; label: string }[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setSelected(null);
    UserService.getUsers({ role: "pathologist" })
      .then((users) => setPathologists(users.map((u) => ({ value: u.id, label: u.full_name || u.username }))))
      .catch(() => message.error("Failed to load pathologist list"));
  }, [open]);

  const handleConfirm = async () => {
    if (!selected || !caseId) return;
    setSaving(true);
    try {
      await GyneCytologyCaseService.update(caseId, { pathologist_id: selected });
      message.success("Pathologist assigned — case is now in their sign-off worklist");
      onDone();
    } catch {
      message.error("Failed to assign pathologist");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      title={
        <Space>
          <UserSwitchOutlined style={{ color: "#1677ff" }} />
          <span>Assign Pathologist — {accessionNo}</span>
        </Space>
      }
      open={open}
      closable={false}
      maskClosable={false}
      onOk={handleConfirm}
      okText="Assign"
      okButtonProps={{ disabled: !selected, loading: saving }}
      cancelButtonProps={{ style: { display: "none" } }}
      width={420}
    >
      <Alert
        type="info"
        showIcon
        message="This case has no pathologist assigned yet. Pick one to route this result for sign-off before it becomes visible to clinicians."
        style={{ marginBottom: 16 }}
      />
      <Select
        style={{ width: "100%" }}
        placeholder="Select pathologist"
        value={selected ?? undefined}
        onChange={setSelected}
        showSearch
        optionFilterProp="label"
        options={pathologists}
      />
    </Modal>
  );
};

// ── Main Page ─────────────────────────────────────────────────────────────────

const OutlabTestQueuePage: React.FC = () => {
  const { user } = useAuth();
  const canReplaceApproved = canApproveOutlabResult(user?.roles);
  const [pendingCases, setPendingCases] = useState<GyneCytologyCase[]>([]);
  const [uploadedCases, setUploadedCases] = useState<GyneCytologyCase[]>([]);
  const [pendingTotal, setPendingTotal] = useState(0);
  const [uploadedTotal, setUploadedTotal] = useState(0);
  const [loadingPending, setLoadingPending] = useState(false);
  const [loadingUploaded, setLoadingUploaded] = useState(false);
  const [pendingPage, setPendingPage] = useState(1);
  const [uploadedPage, setUploadedPage] = useState(1);
  const [search, setSearch] = useState("");

  const [uploadModal, setUploadModal] = useState<{ open: boolean; case: GyneCytologyCase | null }>({ open: false, case: null });
  const [assignPathologistFor, setAssignPathologistFor] = useState<GyneCytologyCase | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [previewFilename, setPreviewFilename] = useState<string | undefined>();
  const [viewLoadingId, setViewLoadingId] = useState<number | null>(null);
  const pdfUrlRef = useRef<string | null>(null);

  useEffect(() => () => { if (pdfUrlRef.current) URL.revokeObjectURL(pdfUrlRef.current); }, []);

  const fetchPending = useCallback(async (p = 1, s = "") => {
    setLoadingPending(true);
    try {
      const res = await GyneCytologyCaseService.getAll({
        is_out_lab: true,
        has_out_lab_result: false,
        skip: (p - 1) * PAGE_SIZE,
        limit: PAGE_SIZE,
        search: s || undefined,
      });
      setPendingCases(res.items);
      setPendingTotal(res.total);
      setPendingPage(p);
    } catch (err) { logger.error(err); }
    finally { setLoadingPending(false); }
  }, []);

  const fetchUploaded = useCallback(async (p = 1, s = "") => {
    setLoadingUploaded(true);
    try {
      const res = await GyneCytologyCaseService.getAll({
        is_out_lab: true,
        has_out_lab_result: true,
        skip: (p - 1) * PAGE_SIZE,
        limit: PAGE_SIZE,
        search: s || undefined,
      });
      setUploadedCases(res.items);
      setUploadedTotal(res.total);
      setUploadedPage(p);
    } catch (err) { logger.error(err); }
    finally { setLoadingUploaded(false); }
  }, []);

  useEffect(() => { fetchPending(1, search); fetchUploaded(1, search); }, [fetchPending, fetchUploaded]);

  const refresh = () => { fetchPending(pendingPage, search); fetchUploaded(uploadedPage, search); };

  const handleUploadSuccess = (updatedCase: GyneCytologyCase) => {
    refresh();
    if (!updatedCase.pathologist_id) setAssignPathologistFor(updatedCase);
  };

  const handleViewPDF = async (c: GyneCytologyCase) => {
    setViewLoadingId(c.id);
    try {
      const blob = await GyneCytologyCaseService.downloadOutlabTestResult(c.id);
      if (pdfUrlRef.current) URL.revokeObjectURL(pdfUrlRef.current);
      const url = URL.createObjectURL(blob);
      pdfUrlRef.current = url;
      setPdfUrl(url);
      setPreviewFilename(`${c.accession_no}_outlab_test.pdf`);
      setPreviewOpen(true);
    } catch (err) { logger.error(err); message.error("ไม่สามารถโหลด PDF ได้"); }
    finally { setViewLoadingId(null); }
  };

  const baseColumns = [
    {
      title: "Accession No.",
      dataIndex: "accession_no",
      key: "accession_no",
      width: 140,
      render: (v: string) => <Text strong copyable>{v}</Text>,
    },
    {
      title: "Patient",
      key: "patient",
      render: (c: GyneCytologyCase) => (
        <div>
          <Text strong>
            {[c.patient?.title?.title, c.patient?.name, c.patient?.ln].filter(Boolean).join(" ") || "-"}
          </Text>
          <div><Text type="secondary" style={{ fontSize: 11 }}>HN: {c.hn}</Text></div>
        </div>
      ),
    },
    {
      title: "Specimen",
      dataIndex: "specimen_type",
      key: "specimen_type",
      render: (v: string) => <Tag color="blue">{v}</Tag>,
    },
    {
      title: "Registered",
      dataIndex: "registered_at",
      key: "registered_at",
      width: 120,
      render: (v: string) => dayjs(v).format("DD/MM/YYYY"),
    },
    {
      title: "Days",
      dataIndex: "registered_at",
      key: "days_elapsed",
      width: 80,
      align: "center" as const,
      render: (v: string) => {
        const days = dayjs().diff(dayjs(v), "day");
        const color = days >= 14 ? "red" : days >= 7 ? "orange" : "green";
        return <Tag color={color}>{days}d</Tag>;
      },
    },
  ];

  const pendingColumns = [
    ...baseColumns,
    {
      title: "Action",
      key: "action",
      width: 160,
      render: (c: GyneCytologyCase) => (
        <Button type="primary" icon={<CloudUploadOutlined />} onClick={() => setUploadModal({ open: true, case: c })}>
          Upload Result
        </Button>
      ),
    },
  ];

  const uploadedColumns = [
    ...baseColumns,
    {
      title: "Uploaded",
      key: "out_lab_result_uploaded_at",
      width: 120,
      render: (c: GyneCytologyCase) =>
        c.out_lab_result_uploaded_at ? dayjs(c.out_lab_result_uploaded_at).format("DD/MM/YYYY") : "—",
    },
    {
      title: "Sign-off Status",
      key: "outlab_result_approved",
      width: 160,
      render: (c: GyneCytologyCase) =>
        c.outlab_result_approved_at ? (
          <Tag color="success" icon={<CheckCircleOutlined />}>Approved</Tag>
        ) : (
          <Tag color="warning" icon={<ClockCircleOutlined />}>Awaiting Sign-off</Tag>
        ),
    },
    {
      title: "Action",
      key: "action",
      width: 200,
      render: (c: GyneCytologyCase) => {
        // Re-uploading deletes the approved PDF and takes its approval away.
        const locked = !!c.outlab_result_approved_at && !canReplaceApproved;
        return (
          <Space>
            <Button type="primary" ghost icon={<FilePdfOutlined />} loading={viewLoadingId === c.id} onClick={() => handleViewPDF(c)}>
              View PDF
            </Button>
            <Tooltip title={locked ? "Approved. Only a pathologist can replace this PDF now" : undefined}>
              <Button
                icon={<CloudUploadOutlined />}
                size="small"
                disabled={locked}
                onClick={() => setUploadModal({ open: true, case: c })}
              >
                Re-upload
              </Button>
            </Tooltip>
          </Space>
        );
      },
    },
  ];

  const searchBar = (
    <Space style={{ marginBottom: 12, display: "flex", justifyContent: "space-between" }}>
      <Button icon={<ReloadOutlined />} onClick={refresh}>Refresh</Button>
      <Input.Search
        placeholder="Search HN, Accession No., Name..."
        allowClear
        enterButton
        style={{ width: 300 }}
        onSearch={(v) => { setSearch(v); fetchPending(1, v); fetchUploaded(1, v); }}
      />
    </Space>
  );

  return (
    <PageContainer
      withCard
      title={
        <Title level={3} style={{ margin: 0, display: "flex", alignItems: "center" }}>
          <ExperimentOutlined style={{ marginRight: 12, color: "#595959" }} />
          Outlab Test Queue
        </Title>
      }
    >
      {searchBar}
      <Tabs
        size="large"
        items={[
          {
            key: "pending",
            label: <span>Pending <Badge count={pendingTotal} style={{ marginLeft: 6 }} /></span>,
            children: (
              <Table
                dataSource={pendingCases}
                columns={pendingColumns}
                rowKey="id"
                loading={loadingPending}
                bordered
                size="middle"
                pagination={{
                  current: pendingPage,
                  pageSize: PAGE_SIZE,
                  total: pendingTotal,
                  showTotal: (t) => `Total ${t}`,
                  onChange: (p) => fetchPending(p, search),
                }}
              />
            ),
          },
          {
            key: "uploaded",
            label: <span>Uploaded <Badge count={uploadedTotal} color="green" style={{ marginLeft: 6 }} /></span>,
            children: (
              <Table
                dataSource={uploadedCases}
                columns={uploadedColumns}
                rowKey="id"
                loading={loadingUploaded}
                bordered
                size="middle"
                pagination={{
                  current: uploadedPage,
                  pageSize: PAGE_SIZE,
                  total: uploadedTotal,
                  showTotal: (t) => `Total ${t}`,
                  onChange: (p) => fetchUploaded(p, search),
                }}
              />
            ),
          },
        ]}
      />

      <UploadResultModal
        open={uploadModal.open}
        caseData={uploadModal.case}
        onClose={() => setUploadModal({ open: false, case: null })}
        onSuccess={handleUploadSuccess}
      />
      <AssignPathologistModal
        open={!!assignPathologistFor}
        caseId={assignPathologistFor?.id}
        accessionNo={assignPathologistFor?.accession_no}
        onDone={() => { setAssignPathologistFor(null); refresh(); }}
      />
      <ReportPreviewModal open={previewOpen} pdfUrl={pdfUrl} onCancel={() => setPreviewOpen(false)} filename={previewFilename} />
    </PageContainer>
  );
};

export default OutlabTestQueuePage;
