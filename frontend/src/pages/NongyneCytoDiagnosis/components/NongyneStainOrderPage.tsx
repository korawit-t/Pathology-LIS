import logger from "../../../utils/logger";
import React, { useEffect, useMemo, useState } from "react";
import ReactDOM from "react-dom";
import { Button, Input, Popconfirm, Space, Table, Tag, Typography, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  AppstoreOutlined,
  ArrowLeftOutlined,
  CheckOutlined,
  DeleteOutlined,
  ExperimentOutlined,
  PlusOutlined,
  SettingOutlined,
} from "@ant-design/icons";
import AnatomicalPathologyTestService, {
  AnatomicalPathologyTest,
} from "../../../services/anatomicalTestService";
import NongyneStainService from "../../../services/nongyneStainService";
import NotificationRuleService from "../../../services/notificationRuleService";
import StainPanelService, { StainPanel } from "../../../services/stainPanelService";
import type { NongyneCytologyStain } from "../../../types/nongyne-stain";
import type { NongyneCytologyCase } from "../../../types/nongyne";
import { catLabel, isRoutineHETest, isSpecialStainCategory } from "../../Stain/stainFilters";
import ManageStainPanelsModal from "../../Pathologist/SurgicalDiagnosisReportForm/components/BlockGridView/ManageStainPanelsModal";

const { Text } = Typography;
const { Search } = Input;

/**
 * The non-gyne counterpart of the surgical Stain Orders page
 * (BlockGridView/StainManagementPage.tsx), opened from the IHC panel of a
 * cell-block case. Same layout: test picker on the left, "To Order" and
 * "Current Orders" on the right. Orders are case-level (a non-gyne case has
 * no blocks).
 *
 * Only IHC and special stains are offered: they are what the IHC panel and
 * the non-gyne sign-off know about (backend crud.nongyne_cyto_stain
 * _SIGNOFF_CATEGORIES). ISH and Molecular stay surgical-only — a Molecular
 * order there opens its own M-case, which the non-gyne stain table doesn't.
 */

export interface NongyneStainOrderCaseInfo {
  accession_no?: string;
  hn?: string;
  name?: string;
  clinician?: string;
}

export const toStainOrderCaseInfo = (c?: NongyneCytologyCase | null): NongyneStainOrderCaseInfo => ({
  accession_no: c?.accession_no,
  hn: c?.hn ?? c?.patient?.hn,
  name: [c?.patient?.title?.title, c?.patient?.name, c?.patient?.ln].filter(Boolean).join(" ") || undefined,
  clinician: c?.clinician_name,
});

interface NongyneStainOrderPageProps {
  open: boolean;
  caseId: number;
  caseInfo?: NongyneStainOrderCaseInfo;
  onClose: () => void;
  /** An order was placed or removed — the IHC panel refetches. */
  onChanged: () => void;
}

interface StagedItem {
  testId: number;
  name: string;
  category: string;
}

type TabKey = "all" | "ihc" | "special" | "panels";

// Non-gyne slide statuses: pending → stained (in-house run) or sent
// (outlab run, crud.surgical_block_stain.create_outlab_run).
const STATUS_COLOR: Record<string, string> = {
  pending: "orange",
  sent: "blue",
  stained: "green",
  completed: "green",
  cancelled: "default",
};

/** What this page can order and lists under Current Orders. */
export const isNongyneOrderableTest = (
  test?: { name?: string | null; category?: string | null; system_code?: string | null } | null,
): boolean =>
  !!test &&
  (test.category === "IHC" || isSpecialStainCategory(test.category)) &&
  !isRoutineHETest(test);

// Height: viewport - page header(56) - tab bar(~52) - search(32) - padding(32)
const LIST_H = "calc(100vh - 56px - 60px - 38px - 32px)";

const NongyneStainOrderPage: React.FC<NongyneStainOrderPageProps> = ({
  open,
  caseId,
  caseInfo,
  onClose,
  onChanged,
}) => {
  const [masterTests, setMasterTests] = useState<AnatomicalPathologyTest[]>([]);
  const [stains, setStains] = useState<NongyneCytologyStain[]>([]);
  const [stainsLoading, setStainsLoading] = useState(false);
  const [staged, setStaged] = useState<StagedItem[]>([]);
  const [activeTab, setActiveTab] = useState<TabKey>("all");
  const [tabSearch, setTabSearch] = useState({ all: "", ihc: "", special: "" });
  const [panels, setPanels] = useState<StainPanel[]>([]);
  const [panelSearch, setPanelSearch] = useState("");
  const [isManagePanelOpen, setIsManagePanelOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [deletingId, setDeletingId] = useState<number | null>(null);

  const fetchStains = async () => {
    setStainsLoading(true);
    try {
      setStains(await NongyneStainService.getByCaseId(caseId));
    } catch (e) {
      logger.error(e);
    } finally {
      setStainsLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    AnatomicalPathologyTestService.getAllTests()
      .then((res) => setMasterTests(res.data || []))
      .catch((e) => logger.error(e));
    StainPanelService.getPanels().then(setPanels).catch(() => {});
    fetchStains();
    setStaged([]);
    setActiveTab("all");
    setTabSearch({ all: "", ihc: "", special: "" });
    setPanelSearch("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, caseId]);

  // Lock body scroll while the page is open
  useEffect(() => {
    document.body.style.overflow = open ? "hidden" : "";
    return () => {
      document.body.style.overflow = "";
    };
  }, [open]);

  const stagedIds = useMemo(() => new Set(staged.map((s) => s.testId)), [staged]);

  const orderableTests = useMemo(() => masterTests.filter(isNongyneOrderableTest), [masterTests]);
  const ihcTests = useMemo(() => orderableTests.filter((t) => t.category === "IHC"), [orderableTests]);
  const specialTests = useMemo(
    () => orderableTests.filter((t) => isSpecialStainCategory(t.category)),
    [orderableTests],
  );
  // The panel editor gets the surgical list: panels are one library shared by
  // both case types, so it must not hide tests a surgical panel holds.
  const panelEditorTests = useMemo(
    () => masterTests.filter((t) => t.category !== "Surgical Pathology"),
    [masterTests],
  );
  const usablePanels = useMemo(
    () => panels.filter((p) => p.items.some((i) => isNongyneOrderableTest(i.test))),
    [panels],
  );

  const matches = (t: AnatomicalPathologyTest, q: string) =>
    t.name.toLowerCase().includes(q.toLowerCase());
  const filteredAll = orderableTests.filter((t) => matches(t, tabSearch.all));
  const filteredIhc = ihcTests.filter((t) => matches(t, tabSearch.ihc));
  const filteredSpecial = specialTests.filter((t) => matches(t, tabSearch.special));
  const filteredPanels = usablePanels.filter((p) =>
    p.name.toLowerCase().includes(panelSearch.toLowerCase()),
  );

  const currentOrders = stains
    .filter((s) => isNongyneOrderableTest(s.test))
    .sort((a, b) => a.slide_no - b.slide_no || a.id - b.id);

  const toggleStaged = (test: AnatomicalPathologyTest) => {
    if (stagedIds.has(test.id)) {
      setStaged((prev) => prev.filter((s) => s.testId !== test.id));
    } else {
      setStaged((prev) => [...prev, { testId: test.id, name: test.name, category: test.category }]);
    }
    const tabKey = test.category === "IHC" ? "ihc" : "special";
    setTabSearch((prev) => ({ ...prev, all: "", [tabKey]: "" }));
  };

  const applyPanel = (panel: StainPanel) => {
    const orderable = panel.items.map((i) => i.test).filter((t) => isNongyneOrderableTest(t));
    const toAdd = orderable.filter((t) => !stagedIds.has(t.id));
    const skipped = panel.items.length - orderable.length;
    if (toAdd.length === 0) {
      message.info("All tests in this panel are already staged.");
      return;
    }
    setStaged((prev) => [
      ...prev,
      ...toAdd.map((t) => ({ testId: t.id, name: t.name, category: t.category })),
    ]);
    message.success(
      `Added ${toAdd.length} test(s) from "${panel.name}"` +
        (skipped > 0 ? ` — skipped ${skipped} that can't be ordered on a non-gyne case` : ""),
    );
  };

  const handleDelete = async (stainId: number) => {
    setDeletingId(stainId);
    try {
      await NongyneStainService.delete(stainId);
      setStains((prev) => prev.filter((s) => s.id !== stainId));
      message.success("Stain order removed.");
      onChanged();
    } catch (err: unknown) {
      // 400 = the backend refused (already stained / sent, or the marker has
      // a result) — show its reason rather than a generic error.
      const axiosErr = err as { response?: { data?: { detail?: string } } };
      message.error(axiosErr?.response?.data?.detail || "Failed to remove stain.");
    } finally {
      setDeletingId(null);
    }
  };

  const handleOrder = async () => {
    if (staged.length === 0) return;
    setSubmitting(true);
    try {
      // Number after every slide the case has — the routine Pap / Diff-Quik
      // slides included — so the new slides don't repeat a number.
      const slideStart = stains.length > 0 ? Math.max(...stains.map((s) => s.slide_no || 0)) + 1 : 1;
      const results = await Promise.all(
        staged.map((item, index) =>
          NongyneStainService.create({ case_id: caseId, test_id: item.testId, slide_no: slideStart + index }),
        ),
      );
      message.success(`Ordered ${results.length} stain(s) successfully.`);
      const ordered = staged;
      setStaged([]);
      onChanged();
      fetchStains();

      const ihcItems = ordered.filter((s) => s.category === "IHC");
      const specialItems = ordered.filter((s) => s.category !== "IHC");
      const baseInfo = {
        hn: caseInfo?.hn ?? "-",
        name: caseInfo?.name ?? "-",
        clinician: caseInfo?.clinician ?? "-",
        id_case: caseInfo?.accession_no ?? "-",
        block: "Cell block",
      };
      const notifyTasks: Promise<unknown>[] = [];
      if (ihcItems.length > 0)
        notifyTasks.push(
          NotificationRuleService.triggerEvent("stain_order_ihc", {
            ...baseInfo,
            tests: ihcItems.map((s) => s.name).join(", "),
            count: String(ihcItems.length),
          }),
        );
      if (specialItems.length > 0)
        notifyTasks.push(
          NotificationRuleService.triggerEvent("stain_order_special", {
            ...baseInfo,
            tests: specialItems.map((s) => s.name).join(", "),
            count: String(specialItems.length),
          }),
        );
      Promise.allSettled(notifyTasks).then((rs) =>
        rs.forEach((r) => {
          if (r.status === "rejected") logger.warn("Notification trigger failed:", r.reason);
        }),
      );
    } catch (err) {
      logger.error("Order Error:", err);
      message.error("Failed to order stains. Please try again.");
      fetchStains();
    } finally {
      setSubmitting(false);
    }
  };

  const columns: ColumnsType<NongyneCytologyStain> = [
    {
      title: "Slide",
      dataIndex: "slide_no",
      key: "slide_no",
      width: 56,
      align: "center",
      render: (v) => <Text style={{ fontSize: 13 }}>{v ?? "—"}</Text>,
    },
    {
      title: "Test Name",
      key: "name",
      render: (_, s) => (
        <Space size={4} wrap>
          <Text style={{ fontSize: 13, fontWeight: 500 }}>{s.test?.name || "—"}</Text>
          {s.test?.is_external && <Tag color="blue" style={{ fontSize: 11, margin: 0 }}>OUTLAB</Tag>}
        </Space>
      ),
    },
    {
      title: "Cat.",
      key: "category",
      width: 64,
      render: (_, s) => (
        <Tag color={s.test?.category === "IHC" ? "purple" : "cyan"} style={{ fontSize: 11, margin: 0 }}>
          {catLabel(s.test?.category)}
        </Tag>
      ),
    },
    {
      title: "Status",
      dataIndex: "status",
      key: "status",
      width: 80,
      render: (status: string) => (
        <Tag color={STATUS_COLOR[status] ?? "default"} style={{ fontSize: 11, margin: 0, textTransform: "capitalize" }}>
          {status}
        </Tag>
      ),
    },
    {
      title: "",
      key: "action",
      width: 36,
      render: (_, s) =>
        s.status === "pending" ? (
          <Popconfirm
            title={`Remove "${s.test?.name}"?`}
            okText="Remove"
            okButtonProps={{ danger: true }}
            cancelText="Cancel"
            onConfirm={() => handleDelete(s.id)}
            // antd puts popovers at 1030 — under this page's 1050 overlay
            zIndex={1100}
          >
            <Button type="text" danger icon={<DeleteOutlined />} size="small" loading={deletingId === s.id} />
          </Popconfirm>
        ) : null,
    },
  ];

  const renderTestItem = (test: AnatomicalPathologyTest) => {
    const isStaged = stagedIds.has(test.id);
    return (
      <div
        key={test.id}
        onClick={() => toggleStaged(test)}
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "6px 10px",
          marginBottom: 2,
          borderRadius: 6,
          cursor: "pointer",
          background: isStaged ? "#bae0ff" : "transparent",
          border: isStaged ? "1px solid #91caff" : "1px solid transparent",
          transition: "background 0.15s",
        }}
      >
        <Space size={6}>
          {isStaged ? (
            <CheckOutlined style={{ color: "#1677ff", fontSize: 12 }} />
          ) : (
            <PlusOutlined style={{ fontSize: 12, color: "#bfbfbf" }} />
          )}
          <Text style={{ fontSize: 13 }}>{test.name}</Text>
          {test.is_external && <Tag color="blue" style={{ fontSize: 10, margin: 0, padding: "0 4px" }}>OUTLAB</Tag>}
        </Space>
        <Text type="secondary" style={{ fontSize: 12 }}>{test.price_tier_1}.-</Text>
      </div>
    );
  };

  const renderTestList = (tests: AnatomicalPathologyTest[], emptyText = "No results.") => (
    <div style={{ flex: 1, overflowY: "auto", border: "1px solid #f0f0f0", borderRadius: 6, padding: 4, height: LIST_H }}>
      {tests.length > 0 ? (
        tests.map(renderTestItem)
      ) : (
        <Text type="secondary" style={{ padding: "12px 8px", display: "block", fontSize: 13 }}>{emptyText}</Text>
      )}
    </div>
  );

  const tabDefs: { key: TabKey; label: string; color: string }[] = [
    { key: "all", label: `All (${orderableTests.length})`, color: "#595959" },
    { key: "ihc", label: `IHC (${ihcTests.length})`, color: "#0958d9" },
    { key: "special", label: `Special Stain (${specialTests.length})`, color: "#08979c" },
    { key: "panels", label: `Panels (${usablePanels.length})`, color: "#1677ff" },
  ];

  if (!open) return null;

  return ReactDOM.createPortal(
    <div style={{ position: "fixed", inset: 0, zIndex: 1050, background: "#fff", display: "flex", flexDirection: "column" }}>
      {/* ── Page Header ── */}
      <div style={{ height: 56, display: "flex", alignItems: "center", padding: "0 24px", borderBottom: "1px solid #f0f0f0", background: "#fff", flexShrink: 0, gap: 16 }}>
        <Button icon={<ArrowLeftOutlined />} onClick={onClose} style={{ fontWeight: 500 }}>
          Back
        </Button>
        <Space size={8}>
          <ExperimentOutlined style={{ color: "#1677ff", fontSize: 16 }} />
          <span style={{ fontSize: 16, fontWeight: 600 }}>
            Stain Orders —{" "}
            {caseInfo?.accession_no && (
              <Tag color="blue" style={{ fontSize: 14, marginRight: 6 }}>{caseInfo.accession_no}</Tag>
            )}
            <span style={{ color: "#1677ff" }}>Cell block</span>
          </span>
        </Space>
        <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 12 }}>
          {caseInfo?.hn && (
            <Space size={6}>
              <Tag>{caseInfo.hn}</Tag>
              {caseInfo.name && <Text type="secondary" style={{ fontSize: 13 }}>{caseInfo.name}</Text>}
            </Space>
          )}
        </div>
      </div>

      {/* ── Page Body ── */}
      <div style={{ flex: 1, display: "flex", overflow: "hidden" }}>
        {/* LEFT: Test selector */}
        <div style={{ width: 340, flexShrink: 0, display: "flex", flexDirection: "column", padding: "16px 20px", borderRight: "1px solid #f0f0f0", overflow: "hidden" }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginBottom: 8, borderBottom: "1px solid #f0f0f0", paddingBottom: 8 }}>
            {tabDefs.map((t) => {
              const active = activeTab === t.key;
              return (
                <button
                  key={t.key}
                  onClick={() => setActiveTab(t.key)}
                  style={{ padding: "2px 10px", borderRadius: 4, border: active ? `1px solid ${t.color}` : "1px solid #d9d9d9", background: active ? t.color : "#fff", color: active ? "#fff" : "#595959", fontSize: 12, fontWeight: active ? 600 : 400, cursor: "pointer", lineHeight: "22px", transition: "all 0.15s", whiteSpace: "nowrap" }}
                >
                  {t.label}
                </button>
              );
            })}
          </div>

          {activeTab === "all" && (
            <>
              <Search placeholder="Search all tests..." value={tabSearch.all} onChange={(e) => setTabSearch((prev) => ({ ...prev, all: e.target.value }))} size="small" allowClear autoFocus style={{ marginBottom: 6 }} />
              {renderTestList(filteredAll)}
            </>
          )}
          {activeTab === "ihc" && (
            <>
              <Search placeholder="Search IHC..." value={tabSearch.ihc} onChange={(e) => setTabSearch((prev) => ({ ...prev, ihc: e.target.value }))} size="small" allowClear style={{ marginBottom: 6 }} />
              {renderTestList(filteredIhc)}
            </>
          )}
          {activeTab === "special" && (
            <>
              <Search placeholder="Search Special Stain..." value={tabSearch.special} onChange={(e) => setTabSearch((prev) => ({ ...prev, special: e.target.value }))} size="small" allowClear style={{ marginBottom: 6 }} />
              {renderTestList(filteredSpecial)}
            </>
          )}
          {activeTab === "panels" && (
            <>
              <Search placeholder="Search panels..." value={panelSearch} onChange={(e) => setPanelSearch(e.target.value)} size="small" allowClear style={{ marginBottom: 6 }} />
              <div style={{ flex: 1, overflowY: "auto", border: "1px solid #f0f0f0", borderRadius: 6, padding: 4, height: LIST_H }}>
                {filteredPanels.length === 0 ? (
                  <Text type="secondary" style={{ padding: "12px 8px", display: "block", fontSize: 13 }}>
                    No panels with IHC or special stains yet. Click "Manage Panels" to create one.
                  </Text>
                ) : (
                  filteredPanels.map((panel) => (
                    <div
                      key={panel.id}
                      onClick={() => applyPanel(panel)}
                      style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 10px", marginBottom: 4, borderRadius: 6, cursor: "pointer", border: "1px solid #f0f0f0", background: "#fafafa", transition: "background 0.15s" }}
                      onMouseEnter={(e) => (e.currentTarget.style.background = "#bae0ff")}
                      onMouseLeave={(e) => (e.currentTarget.style.background = "#fafafa")}
                    >
                      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                        <Space size={6}>
                          <AppstoreOutlined style={{ color: "#1677ff", fontSize: 12 }} />
                          <Text style={{ fontSize: 13, fontWeight: 500 }}>{panel.name}</Text>
                        </Space>
                        <Space size={4}>
                          {panel.category && panel.category !== "General" && (
                            <Tag color="blue" style={{ fontSize: 10, margin: 0, padding: "0 4px" }}>{panel.category}</Tag>
                          )}
                          <Text type="secondary" style={{ fontSize: 11 }}>
                            {panel.items.length} test{panel.items.length !== 1 ? "s" : ""}
                          </Text>
                        </Space>
                        {panel.description && (
                          <Text type="secondary" style={{ fontSize: 11, color: "#8c8c8c" }}>{panel.description}</Text>
                        )}
                      </div>
                      <PlusOutlined style={{ color: "#bfbfbf", fontSize: 12 }} />
                    </div>
                  ))
                )}
              </div>
              <Button size="small" icon={<SettingOutlined />} onClick={() => setIsManagePanelOpen(true)} style={{ marginTop: 6, width: "100%" }}>
                Manage Panels
              </Button>
            </>
          )}
        </div>

        {/* RIGHT: To Order (top) + Current Orders (bottom) */}
        <div style={{ flex: 1, display: "flex", flexDirection: "column", borderLeft: "1px solid #f0f0f0", overflow: "hidden" }}>
          {/* TOP: To Order */}
          <div style={{ flexShrink: 0, borderBottom: "1px solid #f0f0f0", padding: "16px 20px 12px" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 10 }}>
              <Text type="secondary" style={{ fontSize: 11, textTransform: "uppercase", letterSpacing: 1 }}>To Order</Text>
              {staged.length > 0 && (
                <Tag color="blue" style={{ fontWeight: 600 }}>{staged.length} test{staged.length > 1 ? "s" : ""}</Tag>
              )}
            </div>

            {staged.length === 0 ? (
              <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "10px 0", color: "#bfbfbf" }}>
                <ExperimentOutlined style={{ fontSize: 18 }} />
                <Text type="secondary" style={{ fontSize: 13 }}>Click tests on the left to add them here</Text>
              </div>
            ) : (
              <>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, maxHeight: 130, overflowY: "auto", marginBottom: 10 }}>
                  {staged.map((item) => (
                    <div
                      key={item.testId}
                      style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "4px 8px 4px 10px", borderRadius: 20, background: "#e6f4ff", border: "1px solid #91caff" }}
                    >
                      <Text style={{ fontSize: 12, fontWeight: 500 }}>{item.name}</Text>
                      <Tag color={item.category === "IHC" ? "blue" : "cyan"} style={{ fontSize: 10, margin: 0, padding: "0 4px" }}>
                        {catLabel(item.category)}
                      </Tag>
                      <Button
                        type="text"
                        danger
                        size="small"
                        aria-label={`Unstage ${item.name}`}
                        icon={<DeleteOutlined style={{ fontSize: 10 }} />}
                        onClick={() => setStaged((prev) => prev.filter((s) => s.testId !== item.testId))}
                        style={{ width: 18, height: 18, minWidth: 0, padding: 0, flexShrink: 0 }}
                      />
                    </div>
                  ))}
                </div>
                <Button
                  type="primary"
                  block
                  size="large"
                  icon={<PlusOutlined />}
                  onClick={handleOrder}
                  loading={submitting}
                  style={{ background: "#1677ff", border: "none", fontWeight: 600, fontSize: 15, height: 44 }}
                >
                  {`Confirm Order — ${staged.length} Test${staged.length > 1 ? "s" : ""}`}
                </Button>
              </>
            )}
          </div>

          {/* BOTTOM: Current Orders */}
          <div style={{ flex: 1, display: "flex", flexDirection: "column", padding: "16px 20px", overflow: "hidden" }}>
            <Text type="secondary" style={{ fontSize: 11, textTransform: "uppercase", letterSpacing: 1, display: "block", marginBottom: 8 }}>
              Current Orders
            </Text>
            <Table
              dataSource={currentOrders}
              columns={columns}
              rowKey="id"
              size="small"
              loading={stainsLoading}
              pagination={false}
              scroll={{ y: "calc(100vh - 56px - 220px - 48px - 32px)" }}
              locale={{ emptyText: <Text type="secondary" style={{ fontSize: 13 }}>No stains ordered yet.</Text> }}
            />
          </div>
        </div>
      </div>

      <ManageStainPanelsModal
        open={isManagePanelOpen}
        onClose={() => setIsManagePanelOpen(false)}
        panels={panels}
        setPanels={setPanels}
        stainOrderTests={panelEditorTests}
      />
    </div>,
    document.body,
  );
};

export default NongyneStainOrderPage;
