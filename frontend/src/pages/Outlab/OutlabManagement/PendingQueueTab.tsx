import React, { useEffect, useMemo, useState } from "react";
import {
  Table,
  Tag,
  Button,
  Space,
  Typography,
  message,
  Modal,
  Select,
  Divider,
  Input,
} from "antd";
import {
  SendOutlined,
  ClockCircleOutlined,
  ReloadOutlined,
  HistoryOutlined,
} from "@ant-design/icons";
import type { ColumnsType } from "antd/es/table";
import dayjs from "dayjs";
import api from "../../../services/httpClient";
import SurgicalBlockService from "../../../services/surgicalBlockService";
import SurgicalBlockStainService from "../../../services/surgicalBlockStainService";
import NongyneStainService from "../../../services/nongyneStainService";
import { useAuth } from "../../../hooks/useAuth";
import { useCaseInfoByAccession } from "../../../hooks/useCaseInfoByAccession";
import BlockHistoryDrawer from "../../SurgicalBlock/components/BlockHistoryDrawer";
import { formatPatientName } from "../../../utils/patientName";
import { formatBlockCode } from "../../../utils/blockLabel";
import type { NongynePendingOutlabStain } from "../../../types/nongyne-stain";
import type { OutlabBlock, CaseInfo, ExternalLab, OutlabQueueRow } from "./types";
import { NongyneTag } from "./components/OutlabCellRenderers";

const { Text } = Typography;

interface PendingQueueTabProps {
  onSent?: () => void;
}

const ageFrom = (birthDate?: string | null) =>
  birthDate ? dayjs().diff(dayjs(birthDate), "year") : null;

/** A surgical block's outlab stains that haven't gone out yet. */
const pendingOutlabStains = (block: OutlabBlock) =>
  (block.stains || []).filter((s) => s.test?.is_external === true && s.status === "pending");

/**
 * The Send to Outlab queue: surgical blocks and non-gyne cases with outlab
 * stains not sent yet. Both kinds go out in the same run — a run is one
 * shipment to one lab — so they share one table and one dispatch modal.
 */
export const PendingQueueTab: React.FC<PendingQueueTabProps> = ({ onSent }) => {
  const { user } = useAuth();
  const { resolveCaseInfo } = useCaseInfoByAccession();
  const [blocks, setBlocks] = useState<OutlabBlock[]>([]);
  const [nongyneStains, setNongyneStains] = useState<NongynePendingOutlabStain[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);
  const [isModalVisible, setIsModalVisible] = useState(false);
  const [destinationLab, setDestinationLab] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [externalLabs, setExternalLabs] = useState<ExternalLab[]>([]);
  const [historyBlock, setHistoryBlock] = useState<{ id: number; block_code?: string; accession_no?: string } | null>(null);
  const [trackingNumber, setTrackingNumber] = useState("");
  const [caseMap, setCaseMap] = useState<Record<string, CaseInfo>>({});

  const fetchSurgical = async () => {
    // Filtered server-side (has_pending_outlab) rather than "most recent 200
    // blocks, then filter client-side" — that older approach silently
    // dropped cases where an outlab IHC was ordered on a block created long
    // before the 200 newest blocks in the system (e.g. additional immuno
    // ordered after initial workup).
    const res = await SurgicalBlockService.getBlocks({ has_pending_outlab: true });
    const data: OutlabBlock[] = res.items || (Array.isArray(res) ? res : []);
    const outlabBlocks = data.filter((block) => pendingOutlabStains(block).length > 0);
    setBlocks(outlabBlocks);

    const caseByAcc = await resolveCaseInfo(outlabBlocks.map((b) => b.accession_no));
    const map: Record<string, CaseInfo> = {};
    Object.entries(caseByAcc).forEach(([acc, c]) => {
      map[acc] = {
        hn: c.hn || "-",
        patient_name: formatPatientName(c.patient),
        age: ageFrom(c.patient?.birth_date),
        scheme: c.medical_scheme?.name || "-",
        hospital: c.hospital?.name || "-",
      };
    });
    setCaseMap(map);
  };

  const fetchData = async () => {
    setLoading(true);
    // Either half failing leaves the other on screen.
    const [surgical, nongyne] = await Promise.allSettled([
      fetchSurgical(),
      NongyneStainService.getPendingOutlab().then(setNongyneStains),
    ]);
    if (surgical.status === "rejected") message.error("Failed to load block data");
    if (nongyne.status === "rejected") message.error("Failed to load non-gyne outlab stains");
    setLoading(false);
  };

  const fetchExternalLabs = async () => {
    try {
      const res = await api.get("/external-labs", { params: { active_only: true } });
      setExternalLabs(res.data);
    } catch {
      // Intentionally silent — the destination-lab dropdown just stays empty;
      // not critical enough to interrupt the dispatch flow with an error toast.
    }
  };

  useEffect(() => {
    fetchData();
    fetchExternalLabs();
  }, []);

  const rows: OutlabQueueRow[] = useMemo(() => {
    const surgicalRows: OutlabQueueRow[] = blocks.map((b) => ({
      key: `s-${b.id}`,
      caseType: "surgical",
      accessionNo: b.accession_no || b.specimen?.accession_no,
      blockId: b.id,
      blockLabel: formatBlockCode(b),
      blockCode: b.block_code,
      isDecal: b.is_decal,
      specimenName: b.specimen_name,
      info: caseMap[b.accession_no || ""] || {},
      stains: pendingOutlabStains(b).map((s) => ({
        id: s.id,
        name: s.test?.name || "Unknown",
        category: s.test?.category,
        createdAt: s.created_at,
      })),
    }));

    // One row per non-gyne case: it has no blocks, its slides hang off the case.
    const byCase = new Map<number, OutlabQueueRow>();
    for (const s of nongyneStains) {
      let row = byCase.get(s.case_id);
      if (!row) {
        row = {
          key: `n-${s.case_id}`,
          caseType: "nongyne",
          accessionNo: s.accession_no ?? undefined,
          isCellBlock: s.is_cell_block,
          info: {
            hn: s.hn || "-",
            patient_name: s.patient_name || "-",
            age: ageFrom(s.birth_date),
            scheme: s.scheme || "-",
            hospital: s.hospital || "-",
          },
          stains: [],
        };
        byCase.set(s.case_id, row);
      }
      row.stains.push({
        id: s.id,
        name: s.test?.name || "Unknown",
        category: s.test?.category,
        createdAt: s.created_at ?? undefined,
      });
    }
    return [...surgicalRows, ...byCase.values()];
  }, [blocks, caseMap, nongyneStains]);

  const selectedRows = rows.filter((r) => selectedRowKeys.includes(r.key));
  const selectedStainItems = selectedRows.flatMap((r) =>
    r.stains.map((s) => ({
      caseType: r.caseType,
      blockLabel: r.blockLabel,
      accessionNo: r.accessionNo,
      stainName: s.name,
      stainId: s.id,
    })),
  );

  const handleCreateRun = async () => {
    if (!destinationLab) {
      message.warning("Please select a destination lab");
      return;
    }
    if (selectedStainItems.length === 0) {
      message.warning("No stain items selected");
      return;
    }
    const idsOf = (caseType: OutlabQueueRow["caseType"]) =>
      selectedStainItems.filter((i) => i.caseType === caseType).map((i) => i.stainId);
    setSubmitting(true);
    try {
      await SurgicalBlockStainService.createOutlabRun({
        destination_lab: destinationLab,
        stain_ids: idsOf("surgical"),
        nongyne_stain_ids: idsOf("nongyne"),
        tracking_number: trackingNumber || undefined,
      });
      message.success("Outlab run created successfully");
      setIsModalVisible(false);
      setDestinationLab(null);
      setTrackingNumber("");
      setSelectedRowKeys([]);
      fetchData();
      onSent?.();
    } catch {
      message.error("Failed to create outlab run");
    } finally {
      setSubmitting(false);
    }
  };

  const columns: ColumnsType<OutlabQueueRow> = [
    {
      title: "Case / Block",
      key: "block_info",
      width: 180,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Text strong style={{ fontSize: 15 }}>
            {record.accessionNo}
          </Text>
          {record.caseType === "nongyne" ? (
            <NongyneTag />
          ) : (
            <Tag color="cyan">{record.blockLabel}</Tag>
          )}
          {record.isDecal && <Tag color="volcano">Decal</Tag>}
        </Space>
      ),
    },
    {
      title: "Patient",
      key: "patient_info",
      width: 180,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Text strong style={{ fontSize: 13 }}>{record.info.patient_name || "-"}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>HN: {record.info.hn || "-"}</Text>
          {record.info.age != null && <Text type="secondary" style={{ fontSize: 12 }}>Age {record.info.age} yrs</Text>}
        </Space>
      ),
    },
    {
      title: "Scheme / Hospital",
      key: "scheme_hospital",
      width: 150,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Text style={{ fontSize: 12 }}>{record.info.scheme || "-"}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{record.info.hospital || "-"}</Text>
        </Space>
      ),
    },
    {
      title: "Order Date",
      key: "order_date",
      width: 120,
      render: (_, record) => {
        const date = record.stains.map((s) => s.createdAt).filter(Boolean).sort()[0];
        return date ? (
          <Text type="secondary" style={{ fontSize: 13 }}>
            {dayjs(date).format("DD/MM/YYYY")}
          </Text>
        ) : (
          <Text type="secondary">-</Text>
        );
      },
    },
    {
      title: "Specimen",
      key: "specimen_name",
      render: (_, record) => (
        <Text type="secondary">
          {record.specimenName || (record.isCellBlock ? "Cell block" : "-")}
        </Text>
      ),
    },
    {
      title: "Outlab Stains (pending)",
      key: "outlab_items",
      render: (_, record) => (
        <Space wrap size={4}>
          {record.stains.map((s) => (
            <Tag key={s.id} color="purple">
              {s.name}
              {s.category ? ` (${s.category})` : ""}
            </Tag>
          ))}
        </Space>
      ),
    },
    {
      title: "",
      key: "history",
      width: 48,
      render: (_, record) =>
        record.blockId != null ? (
          <Button
            type="text"
            icon={<HistoryOutlined style={{ color: "#8c8c8c" }} />}
            size="small"
            title="Block Timeline"
            onClick={(e) => {
              e.stopPropagation();
              setHistoryBlock({
                id: record.blockId as number,
                block_code: record.blockCode || record.blockLabel,
                accession_no: record.accessionNo,
              });
            }}
          />
        ) : null,
    },
  ];

  return (
    <>
      <div style={{ marginBottom: 16, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={fetchData} loading={loading}>
            Refresh
          </Button>
          {selectedRowKeys.length > 0 && (
            <Text type="secondary">{selectedRowKeys.length} block(s) / case(s) selected / {selectedStainItems.length} stain(s)</Text>
          )}
        </Space>
        <Button
          type="primary"
          icon={<SendOutlined />}
          disabled={selectedRowKeys.length === 0}
          onClick={() => setIsModalVisible(true)}
        >
          Send Outlab ({selectedRowKeys.length})
        </Button>
      </div>

      <Table
        rowSelection={{ selectedRowKeys, onChange: setSelectedRowKeys }}
        columns={columns}
        dataSource={rows}
        rowKey="key"
        loading={loading}
        pagination={{ pageSize: 15 }}
        locale={{ emptyText: "No items pending outlab dispatch" }}
      />

      <BlockHistoryDrawer
        open={!!historyBlock}
        onClose={() => setHistoryBlock(null)}
        blockId={historyBlock?.id ?? null}
        blockCode={historyBlock?.block_code}
        accessionNo={historyBlock?.accession_no}
      />

      <Modal
        title="Confirm Outlab Dispatch"
        open={isModalVisible}
        onOk={handleCreateRun}
        confirmLoading={submitting}
        onCancel={() => { setIsModalVisible(false); setDestinationLab(null); setTrackingNumber(""); }}
        okText="Confirm Send"
        cancelText="Cancel"
        width={560}
      >
        <Space direction="vertical" style={{ width: "100%", marginBottom: 16, padding: 12, background: "#e6f7ff", borderRadius: 8, border: "1px solid #91d5ff" }}>
          <Text><strong>Operator:</strong> {user?.full_name}</Text>
          <Text><strong>Date / Time:</strong> {dayjs().format("DD/MM/YYYY HH:mm")}</Text>
        </Space>

        <div style={{ marginBottom: 16 }}>
          <Text strong>Destination Lab:</Text>
          <Select
            placeholder="Select destination lab"
            value={destinationLab}
            onChange={setDestinationLab}
            style={{ width: "100%", marginTop: 8 }}
            showSearch
            options={externalLabs.map((lab) => ({ value: lab.name, label: lab.name }))}
          />
        </div>

        <div style={{ marginBottom: 16 }}>
          <Text strong>Tracking No.:</Text>
          <Input
            placeholder="Courier tracking number (optional)"
            value={trackingNumber}
            onChange={(e) => setTrackingNumber(e.target.value)}
            style={{ marginTop: 8 }}
            prefix={<ClockCircleOutlined style={{ color: "#8c8c8c" }} />}
          />
        </div>

        <Divider style={{ margin: "12px 0" }} />
        <Text strong>Stains to dispatch ({selectedStainItems.length} item(s)):</Text>
        <div style={{ maxHeight: 220, overflowY: "auto", marginTop: 8, padding: "8px 12px", background: "#fafafa", borderRadius: 6, border: "1px solid #f0f0f0" }}>
          {selectedStainItems.map((item, idx) => (
            <div key={`${item.caseType}-${item.stainId}`} style={{ display: "flex", justifyContent: "space-between", padding: "4px 0", borderBottom: idx < selectedStainItems.length - 1 ? "1px dashed #e8e8e8" : "none" }}>
              <Text>
                {item.accessionNo} —{" "}
                {item.caseType === "nongyne" ? <NongyneTag /> : <Text type="secondary">{item.blockLabel}</Text>}
              </Text>
              <Tag color="purple" style={{ margin: 0 }}>{item.stainName}</Tag>
            </div>
          ))}
        </div>
      </Modal>
    </>
  );
};
