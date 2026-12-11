import React, { useState } from "react";
import { Modal, Space, Table, Tag } from "antd";
import type { PendingStorageSlideNode } from "../../../../types/slideStorage";
import { PendingSlideMatch, selectedPendingSlides } from "../../slideStorageUtils";

interface PendingSlidePickerModalProps {
  open: boolean;
  pendingData: PendingStorageSlideNode[];
  categoryLabel: string;
  onCancel: () => void;
  onAdd: (picked: PendingSlideMatch[]) => void;
}

/** "Manual Select": tick slides out of the pending storage queue. */
const PendingSlidePickerModal: React.FC<PendingSlidePickerModalProps> = ({
  open,
  pendingData,
  categoryLabel,
  onCancel,
  onAdd,
}) => {
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);

  const handleOk = () => {
    onAdd(selectedPendingSlides(pendingData, selectedRowKeys));
    setSelectedRowKeys([]);
  };

  return (
    <Modal
      title="Select Slides to Store"
      open={open}
      onOk={handleOk}
      onCancel={onCancel}
      width={800}
      okText="Add Selected"
    >
      {pendingData.length === 0 ? (
        <div style={{ textAlign: "center", padding: "32px 0", color: "#8c8c8c" }}>
          No pending slides in category: {categoryLabel}
        </div>
      ) : (
        <Table<PendingStorageSlideNode>
          rowSelection={{
            selectedRowKeys,
            onChange: (keys) => setSelectedRowKeys(keys),
            checkStrictly: false,
          }}
          columns={[
            {
              title: "Code",
              dataIndex: "code",
              render: (text: string, record: PendingStorageSlideNode) => (
                <Space>
                  {record.isCase ? <Tag color="purple">Case</Tag> : <Tag color="green">Slide</Tag>}
                  <span style={{ fontWeight: record.isCase ? "bold" : "normal" }}>{text}</span>
                </Space>
              ),
            },
          ]}
          dataSource={pendingData}
          rowKey="key"
          pagination={false}
          scroll={{ y: 400 }}
          expandable={{ defaultExpandAllRows: true }}
        />
      )}
    </Modal>
  );
};

export default PendingSlidePickerModal;
