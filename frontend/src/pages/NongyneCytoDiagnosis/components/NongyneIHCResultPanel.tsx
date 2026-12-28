import React, { useCallback, useEffect, useRef, useState } from "react";
import { sanitizeHtml } from "../../../utils/sanitize";
import {
  Button,
  Form,
  Input,
  InputNumber,
  Popover,
  Radio,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
  message,
} from "antd";
import {
  ExperimentOutlined,
  HolderOutlined,
  InsertRowBelowOutlined,
  PlusOutlined,
  SettingOutlined,
} from "@ant-design/icons";
import {
  DndContext,
  DragEndEvent,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import {
  NongyneIHCMarkerWithResult,
  NongyneIHCResultUpsert,
  IHCService,
} from "../../../services/ihcService";
import { useAuth } from "../../../hooks/useAuth";
import UserService from "../../../services/userService";
import NongyneStainService from "../../../services/nongyneStainService";
import type { NongyneCytologyStain } from "../../../types/nongyne-stain";
import { isSpecialStainCategory } from "../../Stain/stainFilters";
import NongyneStainOrderPage, {
  NongyneStainOrderCaseInfo,
  isNongyneOrderableTest,
} from "./NongyneStainOrderPage";
import { getErrorDetail } from "../../../utils/errorHandler";
import { numberText, takesNumber, useTypedNumbers } from "../../../utils/ihcNumber";

const { Text } = Typography;

const DEFAULT_PREFIX = "Immunohistochemical staining reveals:";

interface NongyneIHCResultPanelProps {
  caseId: number;
  isLocked: boolean;
  /** Header of the Stain Orders page and the stain-order notification. */
  caseInfo?: NongyneStainOrderCaseInfo;
}

const ORDER_STATUS_COLOR: Record<string, string> = { pending: "orange", sent: "blue" };

function generateIHCHtml(
  panel: NongyneIHCMarkerWithResult[],
  prefix: string,
  lineFormat: "bullet" | "plain"
): string {
  const items = panel
    .filter((item) => item.result)
    .map((item) => {
      const result = item.result!;
      const parts: string[] = [];
      if (result.selected_option) {
        const opt = item.options.find((o) => o.option_value === result.selected_option);
        parts.push(opt ? opt.option_label : result.selected_option);
      }
      const number = numberText(item.options, result);
      if (number) parts.push(number);
      if (result.note) parts.push(`(${result.note})`);
      return parts.length ? { marker: item.marker_name, value: parts.join(", ") } : null;
    })
    .filter(Boolean) as { marker: string; value: string }[];

  if (!items.length) return "";

  const prefixHtml = prefix ? `<p>${prefix}</p>` : "";

  if (lineFormat === "bullet") {
    const lis = items.map((i) => `<li>${i.marker}: ${i.value}</li>`).join("");
    return `${prefixHtml}<ul>${lis}</ul>`;
  }
  const line = items.map((i) => `${i.marker}: ${i.value}`).join(", ");
  return `${prefixHtml}<p>${line}</p>`;
}

const PREVIEW_SAMPLE = [
  { marker: "ER", value: "Positive (90%)" },
  { marker: "PR", value: "Negative" },
];

function buildPreviewHtml(prefix: string, lineFormat: "bullet" | "plain"): string {
  const prefixHtml = prefix ? `<p>${prefix}</p>` : "";
  if (lineFormat === "bullet") {
    const lis = PREVIEW_SAMPLE
      .map((i) => `<li>${i.marker}: ${i.value}</li>`)
      .join("");
    return `${prefixHtml}<ul>${lis}</ul>`;
  }
  const line = PREVIEW_SAMPLE
    .map((i) => `${i.marker}: ${i.value}`)
    .join(", ");
  return `${prefixHtml}<p>${line}</p>`;
}

// ── Sortable row ──────────────────────────────────────────────────────────────

interface SortableMarkerRowProps {
  item: NongyneIHCMarkerWithResult;
  isLocked: boolean;
  saving: boolean;
  onOptionClick: (apTestId: number, value: string) => void;
  onNumericChange: (apTestId: number, value: number | null) => void;
}

const SortableMarkerRow: React.FC<SortableMarkerRowProps> = ({
  item,
  isLocked,
  saving,
  onOptionClick,
  onNumericChange,
}) => {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } =
    useSortable({ id: item.ap_test_id });

  const style: React.CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : 1,
    display: "flex",
    alignItems: "center",
    gap: 8,
    flexWrap: "wrap",
    padding: "6px 10px",
    background: item.result?.selected_option ? "#f9f0ff" : "#fafafa",
    borderRadius: 6,
    border: `1px solid ${item.result?.selected_option ? "#d3adf7" : "#f0f0f0"}`,
    cursor: "default",
  };

  const selectedValue = item.result?.selected_option ?? null;
  const numericValue = item.result?.numeric_value ?? null;
  const selectedOpt = item.options.find((o) => o.option_value === selectedValue);
  const showNumeric = !!selectedOpt && takesNumber(item.options, selectedValue) && !isLocked;

  return (
    <div ref={setNodeRef} style={style}>
      {!isLocked && (
        <span
          {...attributes}
          {...listeners}
          style={{ cursor: "grab", color: "#bfbfbf", flexShrink: 0, lineHeight: 1 }}
        >
          <HolderOutlined />
        </span>
      )}

      <Text style={{ minWidth: 120, fontWeight: 600, fontSize: 13, flexShrink: 0 }}>
        {item.marker_name}
      </Text>

      <Space size={4} wrap>
        {item.options.map((opt) => {
          const isSelected = selectedValue === opt.option_value;
          return (
            <Tag
              key={opt.option_value}
              color={isSelected ? "purple" : "default"}
              style={{
                cursor: isLocked ? "default" : "pointer",
                fontWeight: isSelected ? 600 : 400,
                borderStyle: isSelected ? "solid" : "dashed",
                userSelect: "none",
              }}
              onClick={() => {
                if (!isLocked) onOptionClick(item.ap_test_id, opt.option_value);
              }}
            >
              {opt.option_label}
            </Tag>
          );
        })}
      </Space>

      {showNumeric && (
        <InputNumber
          size="small"
          defaultValue={numericValue ?? undefined}
          placeholder={selectedOpt?.numeric_unit ?? "value"}
          suffix={selectedOpt?.numeric_unit ?? ""}
          style={{ width: 130 }}
          onChange={(v) => onNumericChange(item.ap_test_id, v)}
          disabled={isLocked}
        />
      )}

      {saving && <Spin size="small" />}
    </div>
  );
};

// ── Main panel ────────────────────────────────────────────────────────────────

const NongyneIHCResultPanel: React.FC<NongyneIHCResultPanelProps> = ({
  caseId,
  isLocked,
  caseInfo,
}) => {
  const form = Form.useFormInstance();
  const { user, updateUser } = useAuth();
  const [panel, setPanel] = useState<NongyneIHCMarkerWithResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState<Record<number, boolean>>({});
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsForm] = Form.useForm();
  const watchedPrefix = Form.useWatch("prefix", settingsForm);
  const watchedLineFormat = Form.useWatch("line_format", settingsForm) as
    | "bullet"
    | "plain"
    | undefined;
  const saveOrderTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [orderPageOpen, setOrderPageOpen] = useState(false);
  // Special stains ordered from the Stain Orders page — they have no result
  // row here, so they're listed under the header like the surgical block grid's
  // "Special Stain / IHC" summary.
  const [specialOrders, setSpecialOrders] = useState<NongyneCytologyStain[]>([]);

  const currentPrefix = user?.preferences?.ihc_text_prefix ?? DEFAULT_PREFIX;
  const currentLineFormat =
    (user?.preferences?.ihc_line_format as "bullet" | "plain") ?? "bullet";
  const savedOrder: number[] = user?.preferences?.ihc_marker_order ?? [];

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } })
  );

  const applyOrder = useCallback(
    (items: NongyneIHCMarkerWithResult[], order: number[]): NongyneIHCMarkerWithResult[] => {
      if (!order.length) return items;
      const ordered = order
        .map((id) => items.find((i) => i.ap_test_id === id))
        .filter(Boolean) as NongyneIHCMarkerWithResult[];
      const rest = items.filter((i) => !order.includes(i.ap_test_id));
      return [...ordered, ...rest];
    },
    []
  );

  const fetchPanel = useCallback(async () => {
    try {
      const data = await IHCService.getNongynePanel(caseId);
      setPanel(applyOrder(data, savedOrder));
    } catch {
      // Silently ignore
    } finally {
      setLoading(false);
    }
    NongyneStainService.getByCaseId(caseId)
      .then((stains) =>
        setSpecialOrders(
          stains
            .filter((s) => isNongyneOrderableTest(s.test) && isSpecialStainCategory(s.test?.category))
            .sort((a, b) => a.slide_no - b.slide_no),
        ),
      )
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId]);

  useEffect(() => {
    fetchPanel();
  }, [fetchPanel]);

  const persistOrder = (newOrder: number[]) => {
    if (saveOrderTimer.current) clearTimeout(saveOrderTimer.current);
    saveOrderTimer.current = setTimeout(async () => {
      try {
        await UserService.updateMyPreferences({ ihc_marker_order: newOrder });
        if (user) {
          const updatedUser = {
            ...user,
            preferences: { ...user.preferences, ihc_marker_order: newOrder },
          };
          updateUser(updatedUser);
          localStorage.setItem("user", JSON.stringify(updatedUser));
        }
      } catch {
        // non-critical
      }
    }, 800);
  };

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    setPanel((prev) => {
      const oldIndex = prev.findIndex((i) => i.ap_test_id === active.id);
      const newIndex = prev.findIndex((i) => i.ap_test_id === over.id);
      const reordered = arrayMove(prev, oldIndex, newIndex);
      persistOrder(reordered.map((i) => i.ap_test_id));
      return reordered;
    });
  };

  // One save at a time for each marker, built on what the one before it saved:
  // a slow earlier answer can't put back the option just changed.
  const latestPanel = useRef(panel);
  latestPanel.current = panel;
  const saveQueue = useRef(new Map<number, Promise<void>>());
  const save = (apTestId: number, patch: Partial<NongyneIHCResultUpsert>) => {
    const turn = (saveQueue.current.get(apTestId) ?? Promise.resolve()).then(() =>
      saveNow(apTestId, patch),
    );
    saveQueue.current.set(apTestId, turn);
    return turn;
  };

  const saveNow = async (apTestId: number, patch: Partial<NongyneIHCResultUpsert>) => {
    setSaving((s) => ({ ...s, [apTestId]: true }));
    try {
      const current = latestPanel.current.find((p) => p.ap_test_id === apTestId);
      const payload: NongyneIHCResultUpsert = {
        case_id: caseId,
        ap_test_id: apTestId,
        selected_option: current?.result?.selected_option ?? null,
        numeric_value: current?.result?.numeric_value ?? null,
        note: current?.result?.note ?? null,
        ...patch,
      };
      const saved = await IHCService.upsertNongyneResult(payload);
      const withSaved = (items: typeof panel) =>
        items.map((item) => (item.ap_test_id === apTestId ? { ...item, result: saved } : item));
      latestPanel.current = withSaved(latestPanel.current);
      setPanel(withSaved);
    } catch (err) {
      message.error(getErrorDetail(err) || "Failed to save IHC result");
    } finally {
      setSaving((s) => ({ ...s, [apTestId]: false }));
    }
  };

  const typedNumbers = useTypedNumbers<number>((apTestId, value) =>
    save(apTestId, { numeric_value: value }),
  );

  const handleOptionClick = (apTestId: number, value: string) => {
    const current = panel.find((p) => p.ap_test_id === apTestId);
    const selected = current?.result?.selected_option;
    const newValue = selected === value ? null : value;
    // The number goes with the option it was typed for, or on to one that takes
    // a number too: its box stays on screen.
    const options = current?.options ?? [];
    const keepNumber = takesNumber(options, selected) && takesNumber(options, newValue);
    const number = typedNumbers.current(apTestId, current?.result?.numeric_value);
    typedNumbers.cancel(apTestId);
    save(apTestId, { selected_option: newValue, numeric_value: keepNumber ? number : null });
  };

  const insertText = (target: "microscopic_description" | "diagnosis") => {
    const typed = panel.map((item) =>
      item.result
        ? {
            ...item,
            result: {
              ...item.result,
              numeric_value: typedNumbers.current(item.ap_test_id, item.result.numeric_value),
            },
          }
        : item,
    );
    const html = generateIHCHtml(typed, currentPrefix, currentLineFormat);
    if (!html) {
      message.warning("No IHC results to insert");
      return;
    }
    const current = form.getFieldValue(target) || "";
    form.setFieldValue(target, current ? `${current}${html}` : html);
    message.success(
      `IHC text inserted into ${
        target === "microscopic_description" ? "Microscopic Description" : "Diagnosis"
      }`
    );
  };

  const handleSaveSettings = async () => {
    const values = settingsForm.getFieldsValue();
    try {
      await UserService.updateMyPreferences({
        ihc_text_prefix: values.prefix,
        ihc_line_format: values.line_format,
      });
      if (user) {
        const updatedUser = {
          ...user,
          preferences: {
            ...user.preferences,
            ihc_text_prefix: values.prefix,
            ihc_line_format: values.line_format,
          },
        };
        updateUser(updatedUser);
        localStorage.setItem("user", JSON.stringify(updatedUser));
      }
      setSettingsOpen(false);
      message.success("IHC text settings saved");
    } catch {
      message.error("Failed to save settings");
    }
  };

  const settingsContent = (
    <div style={{ width: 320 }}>
      <Form
        form={settingsForm}
        layout="vertical"
        initialValues={{ prefix: currentPrefix, line_format: currentLineFormat }}
        size="small"
      >
        <Form.Item name="prefix" label="Intro line (shown before marker list)" extra="Leave blank to omit.">
          <Input placeholder={DEFAULT_PREFIX} />
        </Form.Item>
        <Form.Item name="line_format" label="List format">
          <Radio.Group>
            <Radio value="bullet">Bullet list</Radio>
            <Radio value="plain">Inline paragraph</Radio>
          </Radio.Group>
        </Form.Item>
        <div
          style={{
            marginBottom: 12,
            padding: "8px 10px",
            background: "#fafafa",
            border: "1px dashed #d9d9d9",
            borderRadius: 6,
          }}
        >
          <Text type="secondary" style={{ fontSize: 11, display: "block", marginBottom: 4 }}>
            ตัวอย่างข้อความที่จะแทรก / Preview:
          </Text>
          <div
            style={{ fontSize: 13 }}
            dangerouslySetInnerHTML={{
              __html: sanitizeHtml(buildPreviewHtml(
                watchedPrefix ?? currentPrefix,
                (watchedLineFormat ?? currentLineFormat) as "bullet" | "plain"
              )),
            }}
          />
        </div>
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
          <Button size="small" onClick={() => setSettingsOpen(false)}>Cancel</Button>
          <Button size="small" type="primary" onClick={handleSaveSettings}>Save</Button>
        </div>
      </Form>
    </div>
  );

  if (loading) return <Spin size="small" style={{ display: "block", marginTop: 8 }} />;

  return (
    <section>

      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginBottom: 12,
        }}
      >
        <Space>
          <ExperimentOutlined style={{ color: "#722ed1" }} />
          <Text strong style={{ textTransform: "uppercase", color: "#262626" }}>
            IHC Panel
          </Text>
          <Popover
            content={settingsContent}
            title="IHC Text Insertion Settings"
            trigger="click"
            open={settingsOpen}
            onOpenChange={(v) => {
              setSettingsOpen(v);
              if (v) settingsForm.setFieldsValue({ prefix: currentPrefix, line_format: currentLineFormat });
            }}
            placement="bottomLeft"
          >
            <Tooltip title="Customize text insertion format">
              <Button type="text" size="small" icon={<SettingOutlined />} style={{ color: "#8c8c8c" }} />
            </Tooltip>
          </Popover>
          {!isLocked && (
            <Text type="secondary" style={{ fontSize: 11 }}>
              drag <HolderOutlined /> to reorder
            </Text>
          )}
        </Space>

        {!isLocked && (
          <Space>
            <Button
              size="small"
              icon={<PlusOutlined />}
              onClick={() => setOrderPageOpen(true)}
            >
              Order IHC / Stain
            </Button>
            <Tooltip title="Insert IHC results into Microscopic Description">
              <Button
                size="small"
                icon={<InsertRowBelowOutlined />}
                onClick={() => insertText("microscopic_description")}
              >
                Insert → Microscopic
              </Button>
            </Tooltip>
            <Tooltip title="Insert IHC results into Diagnosis">
              <Button
                size="small"
                icon={<InsertRowBelowOutlined />}
                onClick={() => insertText("diagnosis")}
              >
                Insert → Diagnosis
              </Button>
            </Tooltip>
          </Space>
        )}
      </div>

      {specialOrders.length > 0 && (
        <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 4, marginBottom: 12 }}>
          <Text type="secondary" style={{ fontSize: 13, marginRight: 4 }}>Special Stain:</Text>
          {specialOrders.map((s) => (
            <Tooltip key={s.id} title={`Slide ${s.slide_no} | Status: ${s.status}`}>
              <Tag
                color={ORDER_STATUS_COLOR[s.status] ?? "green"}
                style={{ fontSize: 13, margin: 0, borderRadius: 10, padding: "0 8px" }}
              >
                {s.test?.name}
              </Tag>
            </Tooltip>
          ))}
        </div>
      )}

      {panel.length > 0 ? (
        <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
          <SortableContext items={panel.map((i) => i.ap_test_id)} strategy={verticalListSortingStrategy}>
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {panel.map((item) => (
                <SortableMarkerRow
                  key={item.ap_test_id}
                  item={item}
                  isLocked={isLocked}
                  saving={!!saving[item.ap_test_id]}
                  onOptionClick={handleOptionClick}
                  onNumericChange={typedNumbers.onType}
                />
              ))}
            </div>
          </SortableContext>
        </DndContext>
      ) : (
        !isLocked && (
          <Text type="secondary" style={{ fontSize: 13 }}>
            ยังไม่มี IHC marker — กด Order IHC / Stain เพื่อสั่ง
          </Text>
        )
      )}

      <NongyneStainOrderPage
        open={orderPageOpen}
        caseId={caseId}
        caseInfo={caseInfo}
        onClose={() => {
          setOrderPageOpen(false);
          fetchPanel();
        }}
        onChanged={fetchPanel}
      />
    </section>
  );
};

export default NongyneIHCResultPanel;
