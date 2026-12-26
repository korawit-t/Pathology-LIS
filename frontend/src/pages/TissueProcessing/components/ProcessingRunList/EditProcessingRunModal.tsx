import React, { useEffect, useState } from "react";
import {
  Alert, Modal, Form, Select, DatePicker, Input, message,
  Table, Button, Space, Tag,
} from "antd";
import { DeleteOutlined, UnorderedListOutlined, BarcodeOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import TissueProcessingService from "../../../../services/tissueProcessingService";
import { TissueProcessingRunView, ScannedBlock, PendingDataNode } from "../../../../types/tissueProcessing";
import PendingBlocksModal from "../CreateProcessingRun/PendingBlocksModal";
import { scanPendingBlock } from "../CreateProcessingRun/pendingBlocks";
import { ambiguousBlockMessage } from "../../../../utils/blockScan";
import logger from "../../../../utils/logger";

interface Props {
  open: boolean;
  run: TissueProcessingRunView | null;
  onClose: () => void;
  onSuccess: () => void;
}

const EditProcessingRunModal: React.FC<Props> = ({ open, run, onClose, onSuccess }) => {
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const [machines, setMachines] = useState<{ value: string; label: string }[]>([]);
  const [programs, setPrograms] = useState<{ value: string; label: string }[]>([]);
  const [blocks, setBlocks] = useState<ScannedBlock[]>([]);
  const [barcodeInput, setBarcodeInput] = useState("");
  const [pendingData, setPendingData] = useState<PendingDataNode[]>([]);
  const [isPendingModalOpen, setIsPendingModalOpen] = useState(false);

  // Blocks of a completed run are already embedded, cut or stored; the backend
  // refuses to change the list (crud/tissue_processing.update_run).
  const blocksLocked = run?.status === "completed";

  useEffect(() => {
    TissueProcessingService.getMachines()
      .then((ms) => setMachines(ms.map((m) => ({ value: m.name, label: m.name }))))
      .catch(logger.error);
    TissueProcessingService.getPrograms()
      .then((ps) => setPrograms(ps.map((p) => ({ value: p.name, label: p.name }))))
      .catch(logger.error);
  }, []);

  const loadPending = async (): Promise<boolean> => {
    try {
      setPendingData(await TissueProcessingService.getPendingBlocks());
      return true;
    } catch (err) {
      logger.error(err);
      message.error("Failed to load pending blocks.");
      return false;
    }
  };

  useEffect(() => {
    if (open && run) {
      form.setFieldsValue({
        processor_name: run.processor_name,
        program_name: run.program_name,
        start_at: dayjs(run.start_at),
        remark: run.remark ?? "",
      });
      const current: ScannedBlock[] = (run.items ?? []).map((item) => ({
        id: item.block_id,
        accession_no: item.block?.accession_no,
        code: [item.block?.accession_no, item.block?.block_code ?? item.block_id]
          .filter(Boolean)
          .join(" "),
        is_decal: item.block ? !!item.block.specimen : false,
        scannedAt: dayjs(item.created_at).format("HH:mm:ss"),
      }));
      setBlocks(current);
      setBarcodeInput("");
      // The scan box looks blocks up in this list, so it can't wait for Browse.
      if (run.status !== "completed") loadPending();
    }
  }, [open, run, form]);

  const browsePending = async () => {
    if (await loadPending()) setIsPendingModalOpen(true);
  };

  const handleScan = (e: React.FormEvent) => {
    e.preventDefault();
    const result = scanPendingBlock(pendingData, blocks, barcodeInput);
    if (!result) return;
    setBarcodeInput("");

    switch (result.status) {
      case "not_found":
        message.error("Block not found in pending list.");
        return;
      case "ambiguous":
        message.warning(ambiguousBlockMessage(barcodeInput, result.caseCount));
        return;
      case "already_listed":
        message.warning("Block already added.");
        return;
      case "in_decal":
        message.warning(`Block ${result.code} is still in decalcification.`);
        return;
      default:
        setBlocks((prev) => [result.block, ...prev]);
    }
  };

  const handleAddFromModal = (selected: ScannedBlock[]) => {
    setBlocks((prev) => {
      const existingIds = new Set(prev.map((b) => b.id));
      return [...prev, ...selected.filter((b) => !existingIds.has(b.id))];
    });
    setIsPendingModalOpen(false);
  };

  const removeBlock = (id: number) => setBlocks((prev) => prev.filter((b) => b.id !== id));

  const onFinish = async (values: any) => {
    if (!run) return;
    if (blocks.length === 0) {
      message.error("At least one block is required.");
      return;
    }
    setLoading(true);
    try {
      await TissueProcessingService.updateRun(run.id, {
        processor_name: values.processor_name,
        program_name: values.program_name,
        start_at: values.start_at.toISOString(),
        remark: values.remark || null,
        ...(blocksLocked ? {} : { block_ids: blocks.map((b) => b.id) }),
      });
      message.success("Run updated successfully.");
      onSuccess();
      onClose();
    } catch (err: any) {
      logger.error(err);
      message.error(err.response?.data?.detail || "Failed to update run.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <Modal
        title={`Edit Run: ${run?.run_number}`}
        open={open}
        onCancel={onClose}
        onOk={() => form.submit()}
        okText="Save"
        confirmLoading={loading}
        destroyOnClose
        width={700}
      >
        <Form form={form} layout="vertical" onFinish={onFinish}>
          <Form.Item name="processor_name" label="Machine" rules={[{ required: true }]}>
            <Select options={machines} placeholder="Select Machine" />
          </Form.Item>
          <Form.Item name="program_name" label="Program" rules={[{ required: true }]}>
            <Select options={programs} placeholder="Select Program" />
          </Form.Item>
          <Form.Item name="start_at" label="Start Time" rules={[{ required: true }]}>
            <DatePicker showTime style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="remark" label="Remark">
            <Input.TextArea rows={2} placeholder="Notes (optional)" />
          </Form.Item>
        </Form>

        <div style={{ marginTop: 8 }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>
            Blocks ({blocks.length})
          </div>
          {blocksLocked ? (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 8 }}
              message="This run is completed, so its blocks can't be added or removed."
            />
          ) : (
            <Space style={{ marginBottom: 8 }}>
              <form onSubmit={handleScan} style={{ display: "flex", gap: 8 }}>
                <Input
                  prefix={<BarcodeOutlined />}
                  value={barcodeInput}
                  onChange={(e) => setBarcodeInput(e.target.value)}
                  placeholder="Scan barcode"
                  style={{ width: 200 }}
                />
                <Button htmlType="submit">Add</Button>
              </form>
              <Button icon={<UnorderedListOutlined />} onClick={browsePending}>
                Browse
              </Button>
            </Space>
          )}

          <Table
            dataSource={blocks}
            rowKey="id"
            size="small"
            pagination={false}
            scroll={{ y: 200 }}
            columns={[
              {
                title: "Block",
                dataIndex: "code",
                render: (code: string) => <Tag color="blue">{code}</Tag>,
              },
              {
                title: "Added At",
                dataIndex: "scannedAt",
              },
              ...(blocksLocked ? [] : [{
                title: "",
                width: 40,
                render: (_, record: ScannedBlock) => (
                  <Button
                    type="text"
                    danger
                    size="small"
                    icon={<DeleteOutlined />}
                    onClick={() => removeBlock(record.id)}
                  />
                ),
              }]),
            ]}
          />
        </div>
      </Modal>

      <PendingBlocksModal
        open={isPendingModalOpen}
        dataSource={pendingData}
        onCancel={() => setIsPendingModalOpen(false)}
        onConfirm={handleAddFromModal}
      />
    </>
  );
};

export default EditProcessingRunModal;
