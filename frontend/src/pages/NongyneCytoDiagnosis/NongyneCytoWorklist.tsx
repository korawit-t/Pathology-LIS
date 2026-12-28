import React, { useEffect, useRef, useState } from "react";
import { Button, Input, Table, Tag, message, Segmented, Space, Tooltip } from "antd";
import {
  ReloadOutlined,
  ExperimentOutlined,
  FireFilled,
} from "@ant-design/icons";

import PageContainer from "../../components/Layout/PageContainer";
import NongyneCytologyCaseService from "../../services/nongyneCytoCaseService";
import NongyneReportService from "../../services/nongyneReportService";
import UserService from "../../services/userService";
import { NongyneCytologyCase } from "../../types/nongyne";
import type { User } from "../../types/user";
import AccessionTag from "../../components/AccessionTag";
import {
  formatRegisteredAt,
  renderPatientCell,
  renderSpecimenCell,
  renderStatusCell,
} from "./nongyneWorklistCells";
import { fetchAllPages } from "../../utils/fetchAllPages";

const PAGE_SIZE = 50;

// Queues of work, fetched whole so the table can put the oldest first. The
// other tabs hold finished cases too and are paged by the server.
const WHOLE_TABS = ["my_cases", "pending", "co_sign"];

interface NongyneCytoWorklistProps {
  onSelectCase: (id: number, type: "nongyne") => void;
  standAlone?: boolean;
  refreshTrigger?: number;
}

const NongyneCytoWorklist: React.FC<NongyneCytoWorklistProps> = ({
  onSelectCase,
  standAlone = true,
  refreshTrigger,
}) => {
  const [cases, setCases] = useState<NongyneCytologyCase[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const latestLoad = useRef(0);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState("my_cases");
  const [searchText, setSearchText] = useState("");
  const [currentUser, setCurrentUser] = useState<User | null>(null);

  useEffect(() => {
    UserService.getCurrentUser()
      .then(setCurrentUser)
      .catch(() => {});
  }, []);

  // A tab fetched whole turns its pages in the table, without the server.
  const serverPage = WHOLE_TABS.includes(activeTab) ? 1 : page;

  useEffect(() => {
    if (currentUser) loadCases();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentUser, activeTab, searchText, serverPage]);

  useEffect(() => {
    if (refreshTrigger && currentUser) loadCases();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshTrigger]);

  const tabParams = (): Record<string, unknown> => {
    const params: Record<string, unknown> = {};
    if (activeTab === "slide_sent") params.status = "slide sent";
    else if (activeTab === "pending") { params.status = "screened"; params.is_reported = false; }
    else if (activeTab === "my_cases") { params.assigned_to_me = true; params.stain_status = "stained"; params.is_reported = false; params.is_screened = false; }
    // "all" → no extra params
    return params;
  };

  const loadCases = async () => {
    if (!currentUser) return;
    const load = ++latestLoad.current;
    const isLatest = () => load === latestLoad.current;
    const search = searchText.trim();
    const params = search ? { ...tabParams(), search } : tabParams();
    try {
      setLoading(true);

      let items: NongyneCytologyCase[];
      let count: number;
      if (activeTab === "co_sign") {
        items = await fetchAllPages(async (skip, limit) => {
          const data = await NongyneReportService.getPendingCosignWorklist(
            skip / limit + 1,
            limit,
            search || undefined,
          );
          const reports = data.items as Array<NongyneCytologyCase & { case_id: number }>;
          return { items: reports.map((r) => ({ ...r, id: r.case_id })), total: data.total };
        });
        count = items.length;
      } else if (WHOLE_TABS.includes(activeTab)) {
        items = await fetchAllPages((skip, limit) =>
          NongyneCytologyCaseService.getAll({ ...params, skip, limit }),
        );
        count = items.length;
      } else {
        const data = await NongyneCytologyCaseService.getAll({
          ...params,
          skip: (serverPage - 1) * PAGE_SIZE,
          limit: PAGE_SIZE,
        });
        items = data.items;
        count = data.total;
      }
      // Another tab, search or page has been asked for since.
      if (!isLatest()) return;

      // The last case of the last page has moved on: show the page before.
      const lastPage = Math.max(1, Math.ceil(count / PAGE_SIZE));
      if (serverPage > lastPage) {
        setPage(lastPage);
        return;
      }
      setCases(items);
      setTotal(count);
    } catch {
      if (isLatest()) message.error("ไม่สามารถโหลดข้อมูลเคสได้");
    } finally {
      if (isLatest()) setLoading(false);
    }
  };

  const columns = [
    {
      title: "Accession No.",
      dataIndex: "accession_no",
      key: "accession_no",
      sorter: (a: NongyneCytologyCase, b: NongyneCytologyCase) =>
        (a.accession_no || "").localeCompare(b.accession_no || ""),
      defaultSortOrder: "ascend" as const,
      render: (text: string, record: NongyneCytologyCase) => (
        <Space size={4}>
          <AccessionTag value={text} />
          {record.is_express && (
            <Tooltip title="Express / Urgent">
              <FireFilled style={{ color: "#ff4d4f", fontSize: 12 }} />
            </Tooltip>
          )}
          {record.is_rose && (
            <Tooltip title="Rapid On-Site Evaluation">
              <Tag color="purple" style={{ margin: 0, padding: "0 4px", fontSize: "10px", fontWeight: "bold" }}>
                ROSE
              </Tag>
            </Tooltip>
          )}
        </Space>
      ),
    },
    {
      title: "Patient",
      key: "patient",
      render: (_: unknown, record: NongyneCytologyCase) => renderPatientCell(record),
    },
    {
      title: "Specimen",
      dataIndex: "specimen_type",
      key: "specimen_type",
      width: 140,
      render: (_: string, record: NongyneCytologyCase) => renderSpecimenCell(record),
    },
    {
      title: "Registered At",
      dataIndex: "registered_at",
      key: "registered_at",
      sorter: (a: NongyneCytologyCase, b: NongyneCytologyCase) =>
        (a.registered_at || "").localeCompare(b.registered_at || ""),
      width: 150,
      render: (val: string) => formatRegisteredAt(val),
    },
    {
      title: "Status",
      dataIndex: "status",
      key: "status",
      width: 160,
      render: (_: string, record: NongyneCytologyCase) => renderStatusCell(record),
    },
    {
      title: "Action",
      key: "action",
      align: "center" as const,
      render: (_: unknown, record: NongyneCytologyCase) => (
        <Button
          type="primary"
          icon={<ExperimentOutlined />}
          onClick={(e) => { e.stopPropagation(); onSelectCase(record.id, "nongyne"); }}
        >
          Diagnosis
        </Button>
      ),
    },
  ];

  const content = (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16, flexWrap: "wrap", gap: 8 }}>
        <Segmented
          options={[
            { label: "My New Cases", value: "my_cases" },
            { label: "Screened", value: "pending" },
            { label: "Sign Required", value: "co_sign" },
            { label: "All", value: "all" },
          ]}
          value={activeTab}
          onChange={(value) => { setActiveTab(value as string); setSearchText(""); setPage(1); }}
        />
        <Space>
          <Input.Search
            key={activeTab}
            placeholder="Search Accession / Patient"
            style={{ width: 260 }}
            allowClear
            enterButton
            defaultValue={searchText}
            onSearch={(val) => { setSearchText(val); setPage(1); }}
          />
          {!standAlone && (
            <Button icon={<ReloadOutlined />} onClick={loadCases} loading={loading} size="small">
              Refresh
            </Button>
          )}
        </Space>
      </div>

      <Table
        key={activeTab}
        columns={columns}
        dataSource={cases}
        rowKey="id"
        loading={loading}
        onRow={(record) => ({
          onClick: () => onSelectCase(record.id, "nongyne"),
          style: { cursor: "pointer" },
        })}
        pagination={{ current: page, onChange: setPage, total, pageSize: PAGE_SIZE, showSizeChanger: false, hideOnSinglePage: true }}
        size={standAlone ? "large" : "middle"}
      />
    </div>
  );

  if (!standAlone) return content;

  return (
    <PageContainer
      title="Non-Gyne Cytology Worklist (Cytotechnologist)"
      subTitle={`Total Cases: ${total}`}
      withCard
    >
      {content}
    </PageContainer>
  );
};

export default NongyneCytoWorklist;
