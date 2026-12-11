import React, { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Divider,
  Input,
  Modal,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from "antd";
import {
  BarcodeOutlined,
  DeleteOutlined,
  EditOutlined,
  EnvironmentOutlined,
  RollbackOutlined,
  SaveOutlined,
  ThunderboltOutlined,
  UnorderedListOutlined,
} from "@ant-design/icons";
import dayjs from "dayjs";
import SlideStorageService from "../../../../services/slideStorageService";
import type {
  PendingStorageSlideNode,
  SlideStorageRunResponse,
  SlideStorageRunUpdatePayload,
  StainCategory,
} from "../../../../types/slideStorage";
import {
  CATEGORY_LABEL,
  PendingSlideMatch,
  detailAccessionNo,
  detailSlideLabel,
  detailStainId,
  matchScannedSlide,
} from "../../slideStorageUtils";
import PendingSlidePickerModal from "../PendingSlidePickerModal";
import { useUnsavedChangesGuard } from "../../../../contexts/unsavedChanges";

const { Text } = Typography;

/** One slide on the edit list: either a row already stored in this batch
 * (`detailId` set) or a pending slide being added to it. */
interface EditRow {
  key: string;
  detailId?: number;
  stainId?: number;
  accessionNo: string;
  label: string;
  storage_location: string;
  remark: string;
  disposed: boolean;
  removed: boolean;
}

const rowsFromRun = (run: SlideStorageRunResponse): EditRow[] =>
  (run.details ?? []).map((d) => ({
    key: `d-${d.id}`,
    detailId: d.id,
    stainId: detailStainId(d),
    accessionNo: detailAccessionNo(d),
    label: detailSlideLabel(d),
    storage_location: d.storage_location ?? "",
    remark: d.remark ?? "",
    disposed: !!d.discard_status,
    removed: false,
  }));

const sameText = (a?: string | null, b?: string | null) =>
  (a ?? "").trim() === (b ?? "").trim();

interface EditSlideStorageBatchProps {
  run: SlideStorageRunResponse;
  stainCategory: StainCategory;
  onBack: () => void;
  onSaved: (run: SlideStorageRunResponse) => void;
}

const EditSlideStorageBatch: React.FC<EditSlideStorageBatchProps> = ({
  run,
  stainCategory,
  onBack,
  onSaved,
}) => {
  const [rows, setRows] = useState<EditRow[]>(() => rowsFromRun(run));
  const [remark, setRemark] = useState<string>(run.remark ?? "");
  const [pendingData, setPendingData] = useState<PendingStorageSlideNode[]>([]);
  const [barcodeInput, setBarcodeInput] = useState<string>("");
  const [batchLocation, setBatchLocation] = useState<string>("");
  const [isModalOpen, setIsModalOpen] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);

  const disposedRun = !!run.discard_status;

  useEffect(() => {
    if (disposedRun) return;
    SlideStorageService.getPendingSlidesTree(stainCategory)
      .then((res) => setPendingData(Array.isArray(res) ? res : []))
      .catch(() => message.error("Failed to load pending slide queue"));
  }, [stainCategory, disposedRun]);

  const originalById = useMemo(
    () => new Map((run.details ?? []).map((d) => [d.id, d])),
    [run],
  );

  /** Only what changed, so a field nobody touched is never written back. */
  const payload = useMemo<SlideStorageRunUpdatePayload>(() => {
    const p: SlideStorageRunUpdatePayload = {};
    if (!sameText(remark, run.remark)) p.remark = remark;

    const details = rows
      .filter((r) => r.detailId !== undefined && !r.removed && !r.disposed)
      .filter((r) => {
        const before = originalById.get(r.detailId as number);
        return (
          !sameText(r.storage_location, before?.storage_location) ||
          !sameText(r.remark, before?.remark)
        );
      })
      .map((r) => ({
        id: r.detailId as number,
        storage_location: r.storage_location,
        remark: r.remark,
      }));
    if (details.length) p.details = details;

    const added = rows
      .filter((r) => r.detailId === undefined)
      .map((r) => ({
        stain_id: r.stainId as number,
        storage_location: r.storage_location,
        remark: r.remark,
      }));
    if (added.length) p.add_items = added;

    const removed = rows.filter((r) => r.removed).map((r) => r.detailId as number);
    if (removed.length) p.remove_detail_ids = removed;

    return p;
  }, [rows, remark, run, originalById]);

  const isDirty = Object.keys(payload).length > 0;
  useUnsavedChangesGuard(isDirty);

  const keptCount = rows.filter((r) => !r.removed).length;
  const addedCount = payload.add_items?.length ?? 0;
  const removedCount = payload.remove_detail_ids?.length ?? 0;

  const updateRow = (key: string, patch: Partial<EditRow>) =>
    setRows((prev) => prev.map((r) => (r.key === key ? { ...r, ...patch } : r)));

  const addSlides = (picked: PendingSlideMatch[]) => {
    const listed = new Set(
      rows.filter((r) => r.detailId === undefined).map((r) => r.stainId),
    );
    const fresh = picked.filter(({ slide }) => !listed.has(slide.id));
    if (fresh.length < picked.length) {
      message.info("Some items were skipped as they are already in the list");
    }
    setRows((prev) => [
      ...fresh.map(({ slide, accessionNo }) => ({
        key: `n-${slide.id}`,
        stainId: slide.id,
        accessionNo,
        label: slide.code,
        storage_location: batchLocation,
        remark: "",
        disposed: false,
        removed: false,
      })),
      ...prev,
    ]);
  };

  const handleScan = (e: React.FormEvent) => {
    e.preventDefault();
    const listed = new Set(
      rows
        .filter((r) => r.detailId === undefined && r.stainId !== undefined)
        .map((r) => r.stainId as number),
    );
    const result = matchScannedSlide(pendingData, barcodeInput, listed);
    if (!result) return;
    setBarcodeInput("");

    if (result.status === "not_found") {
      message.error("Slide not found in pending storage queue");
      return;
    }
    if (result.status === "ambiguous") {
      message.warning(
        `"${barcodeInput.trim()}" matches ${result.caseCount} cases — scan the full barcode or use Manual Select`,
      );
      return;
    }
    if (result.status === "already_listed") {
      message.warning("This slide is already in the list");
      return;
    }
    addSlides([result.match]);
  };

  const handleModalAdd = (picked: PendingSlideMatch[]) => {
    addSlides(picked);
    setIsModalOpen(false);
  };

  const handleApplyLocationToAll = () => {
    if (!batchLocation) return message.warning("Please enter a location first");
    const editable = rows.filter((r) => !r.disposed && !r.removed).length;
    setRows((prev) =>
      prev.map((r) =>
        r.disposed || r.removed ? r : { ...r, storage_location: batchLocation },
      ),
    );
    message.success(`Location "${batchLocation}" applied to ${editable} slides`);
  };

  const handleRemove = (row: EditRow) => {
    if (row.detailId === undefined) {
      setRows((prev) => prev.filter((r) => r.key !== row.key));
    } else {
      updateRow(row.key, { removed: true });
    }
  };

  const doSave = async () => {
    setSaving(true);
    try {
      const updated = await SlideStorageService.updateRun(run.id, payload);
      onSaved(updated);
    } catch (err: any) {
      message.error("Save failed: " + (err.response?.data?.detail || err.message));
    } finally {
      setSaving(false);
    }
  };

  const handleSave = () => {
    if (!isDirty) return;
    if (keptCount === 0) {
      message.warning("A storage batch must keep at least one slide");
      return;
    }
    if (removedCount > 0) {
      Modal.confirm({
        title: `Take ${removedCount} slide(s) out of this batch?`,
        content:
          "They go back to the pending storage queue and can be stored in another batch.",
        okText: "Save Changes",
        onOk: doSave,
      });
      return;
    }
    doSave();
  };

  const handleBack = () => {
    if (!isDirty) return onBack();
    Modal.confirm({
      title: "Discard changes?",
      content: "Your edits to this storage batch will not be saved.",
      okText: "Discard",
      okType: "danger",
      onOk: () => onBack(),
    });
  };

  const statusTag = (r: EditRow) => {
    if (r.disposed) return <Tag color="red">Disposed</Tag>;
    if (r.removed) return <Tag color="orange">Will be removed</Tag>;
    if (r.detailId === undefined) return <Tag color="green">New</Tag>;
    return <Tag>Stored</Tag>;
  };

  return (
    <Card
      variant="borderless"
      title={
        <Space>
          <EditOutlined />
          <span>Edit Storage Batch: {run.run_no}</span>
        </Space>
      }
      extra={<Button onClick={handleBack}>Cancel</Button>}
    >
      {disposedRun && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message="This storage batch has been disposed and can no longer be edited."
        />
      )}

      <Descriptions bordered size="small" column={2} style={{ marginBottom: 16 }}>
        <Descriptions.Item label="Batch No.">{run.run_no}</Descriptions.Item>
        <Descriptions.Item label="Category">
          {CATEGORY_LABEL[stainCategory]}
        </Descriptions.Item>
        <Descriptions.Item label="Stored At">
          {dayjs(run.started_at).format("DD/MM/YYYY HH:mm")}
        </Descriptions.Item>
        <Descriptions.Item label="Staff">
          {run.operator?.full_name || `Staff ID: ${run.user_id}`}
        </Descriptions.Item>
        <Descriptions.Item label="Remark" span={2}>
          <Input.TextArea
            aria-label="Batch remark"
            placeholder="Remark (optional)"
            value={remark}
            onChange={(e) => setRemark(e.target.value)}
            autoSize={{ minRows: 1, maxRows: 4 }}
            disabled={disposedRun}
          />
        </Descriptions.Item>
      </Descriptions>

      {!disposedRun && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <Space.Compact style={{ width: "100%" }}>
            <Input
              placeholder="Scan a slide barcode to add it to this batch..."
              prefix={<BarcodeOutlined />}
              value={barcodeInput}
              onChange={(e) => setBarcodeInput(e.target.value)}
              onPressEnter={handleScan}
              allowClear
            />
            <Button icon={<UnorderedListOutlined />} onClick={() => setIsModalOpen(true)}>
              Manual Select
            </Button>
          </Space.Compact>
          <Space.Compact style={{ width: "100%" }}>
            <Input
              placeholder="Location — used for slides added, or applied to all"
              prefix={<EnvironmentOutlined style={{ color: "#1677ff" }} />}
              value={batchLocation}
              onChange={(e) => setBatchLocation(e.target.value)}
              allowClear
            />
            <Tooltip title="Apply this location to every slide in the list (except disposed)">
              <Button
                icon={<ThunderboltOutlined />}
                onClick={handleApplyLocationToAll}
                disabled={!batchLocation}
              >
                Apply to All
              </Button>
            </Tooltip>
          </Space.Compact>
        </div>
      )}

      <Divider style={{ margin: "16px 0" }} />

      <Space style={{ marginBottom: 8 }} size={12}>
        <Text strong>Slides ({keptCount})</Text>
        {addedCount > 0 && <Text type="success">+{addedCount} new</Text>}
        {removedCount > 0 && <Text type="warning">−{removedCount} to remove</Text>}
      </Space>

      <Table<EditRow>
        dataSource={rows}
        rowKey="key"
        size="small"
        pagination={{ pageSize: 20 }}
        onRow={(r) => ({ style: r.removed ? { opacity: 0.55 } : undefined })}
        columns={[
          { title: "Accession No.", dataIndex: "accessionNo" },
          { title: "Slide", dataIndex: "label" },
          {
            title: "Location",
            dataIndex: "storage_location",
            render: (val: string, r: EditRow) => (
              <Input
                aria-label={`Location for ${r.accessionNo} ${r.label}`}
                placeholder="Location (optional)"
                value={val}
                disabled={disposedRun || r.disposed || r.removed}
                onChange={(e) => updateRow(r.key, { storage_location: e.target.value })}
              />
            ),
          },
          {
            title: "Remark",
            dataIndex: "remark",
            render: (val: string, r: EditRow) => (
              <Input
                aria-label={`Remark for ${r.accessionNo} ${r.label}`}
                placeholder="Remark (optional)"
                value={val}
                disabled={disposedRun || r.disposed || r.removed}
                onChange={(e) => updateRow(r.key, { remark: e.target.value })}
              />
            ),
          },
          { title: "Status", key: "status", render: (_: unknown, r: EditRow) => statusTag(r) },
          {
            title: "",
            key: "action",
            width: 110,
            render: (_: unknown, r: EditRow) => {
              if (disposedRun || r.disposed) return null;
              if (r.removed) {
                return (
                  <Button
                    type="link"
                    icon={<RollbackOutlined />}
                    onClick={() => updateRow(r.key, { removed: false })}
                  >
                    Undo
                  </Button>
                );
              }
              return (
                <Tooltip
                  title={
                    r.detailId === undefined
                      ? "Remove from the list"
                      : "Take out of this batch (back to the pending queue)"
                  }
                >
                  <Button
                    type="text"
                    danger
                    aria-label={`Remove ${r.accessionNo} ${r.label}`}
                    icon={<DeleteOutlined />}
                    onClick={() => handleRemove(r)}
                  />
                </Tooltip>
              );
            },
          },
        ]}
      />

      {!disposedRun && (
        <Button
          type="primary"
          size="large"
          icon={<SaveOutlined />}
          onClick={handleSave}
          disabled={!isDirty}
          loading={saving}
          block
          style={{ marginTop: 16 }}
        >
          Save Changes
        </Button>
      )}

      <PendingSlidePickerModal
        open={isModalOpen}
        pendingData={pendingData}
        categoryLabel={CATEGORY_LABEL[stainCategory]}
        onCancel={() => setIsModalOpen(false)}
        onAdd={handleModalAdd}
      />
    </Card>
  );
};

export default EditSlideStorageBatch;
