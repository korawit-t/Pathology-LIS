import React, { useEffect, useRef, useState } from "react";
import {
  App,
  Anchor,
  Button,
  Col,
  Form,
  Modal,
  Row,
  Space,
  Spin,
  Switch,
  Tabs,
  Tag,
  Typography,
} from "antd";
import {
  ArrowLeftOutlined,
  CameraOutlined,
  DatabaseOutlined,
  EditOutlined,
  FileTextOutlined,
  MedicineBoxOutlined,
  RobotOutlined,
  SaveOutlined,
  SettingOutlined,
} from "@ant-design/icons";
import dayjs from "dayjs";
import "dayjs/locale/th";
import buddhistEra from "dayjs/plugin/buddhistEra";

import GrossExaminationService from "../../services/grossExaminationService";
import SurgicalCaseService from "../../services/surgicalCaseService";
import SurgicalSpecimenService from "../../services/surgicalSpecimenService";
import { CASE_STATUS, STATUS_OPTIONS } from "../../constants/lab.constants";
import type {
  SurgicalCase,
  SurgicalSpecimen,
  SurgicalSpecimenUpdatePayload,
} from "../../types/surgical";
import type { SystemSetting } from "../../types/system";
import type { User } from "../../types/user";

import ClinicalInfoSection from "../../components/ClinicalInfoSection";
import { useAuth } from "../../hooks/useAuth";
import GrossImageCaptureModal from "./components/GrossImageCaptureModal";
import type { GrossImage } from "../../types/image";
import GrossImageGallery from "./components/GrossImageGallery";
import PatientInfoCard from "../../components/PatientInfoCard";
import SpecimenManagerSection from "../../components/SpecimenManagerSection/SpecimenManagerSection";
import GrossFinalizeSection from "./components/GrossFinalizeSection";
import GrossDescriptionSection from "../../components/GrossDescription/GrossDescriptionSection";
import GrossingAssistModal from "./components/GrossingAssistModal";
import PageContainer from "../../components/Layout/PageContainer";
import StyledCard from "../../components/Layout/StyledCard";
import styles from "../../styles/LayoutWidget.module.css";

import { useGrossEdits } from "./hooks/useGrossEdits";
import { useGrossImages } from "./hooks/useGrossImages";
import { askAboutNewerGross } from "./utils/newerGrossDialog";
import { useTheme } from "../../contexts/ThemeContext";
import logger from "../../utils/logger";
import { stripHtmlToText } from "../../utils/sanitize";
import { useUnsavedChangesGuard } from "../../contexts/unsavedChanges";

dayjs.extend(buddhistEra);
dayjs.locale("th");

const { Title, Text } = Typography;

const GROSS_STAGE_STATUSES: string[] = [
  CASE_STATUS.REGISTERED,
  CASE_STATUS.FORMALIN_FIXING,
  CASE_STATUS.GROSS_IN_PROGRESS,
  CASE_STATUS.GROSSED,
];

// Statuses that should be bumped to GROSS_IN_PROGRESS on draft save.
// GROSSED is intentionally excluded: re-opening an already-completed case
// (e.g. to fix a typo) must not revert it to "in progress".
const DRAFT_ADVANCE_STATUSES: string[] = [
  CASE_STATUS.REGISTERED,
  CASE_STATUS.FORMALIN_FIXING,
  CASE_STATUS.GROSS_IN_PROGRESS,
];

interface Props {
  activeCase: SurgicalCase;
  onBack: () => void;
  onCaseSaved: () => void;
  users: User[];
  settings: SystemSetting | null;
  isSidebarCollapsed?: boolean;
  isSideLayout?: boolean;
}

const GrossEditView: React.FC<Props> = ({
  activeCase,
  onBack,
  onCaseSaved,
  users,
  settings,
  isSidebarCollapsed,
  isSideLayout,
}) => {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const { isDarkMode } = useTheme();
  const { updateUser } = useAuth();

  const [loading, setLoading] = useState(false);
  const [opening, setOpening] = useState(true);
  const [isCaptureModalOpen, setIsCaptureModalOpen] = useState(false);
  const [editingGrossImage, setEditingGrossImage] = useState<GrossImage | null>(null);
  const [isAssistModalOpen, setIsAssistModalOpen] = useState(false);
  const [currentSpecimens, setCurrentSpecimens] = useState<any[]>([]);

  const [isDirty, setIsDirty] = useState(false);
  const [lastSavedAt, setLastSavedAt] = useState<string | null>(null);
  const autosaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const handleSaveDraftRef = useRef<() => Promise<void>>(async () => {});
  // One save at a time: a second one would be refused as older than the first.
  const savingRef = useRef(false);
  // Off after "Keep Editing" on newer text, or the question would come back
  // every minute.
  const autosaveOffRef = useRef(false);

  const {
    grossImages,
    fetchImagesAllSpecimens,
    handleCaptureAndUpload,
    handleDeleteImage,
  } = useGrossImages(activeCase);

  const currentUser = JSON.parse(localStorage.getItem("user") || "{}");
  const currentUserId = currentUser?.id || null;
  const edits = useGrossEdits(form, currentUserId);

  const [isPatientInfoExpanded, setIsPatientInfoExpanded] = useState<boolean>(
    currentUser?.preferences?.patient_info_expanded ?? true
  );
  const [isNavSettingsOpen, setIsNavSettingsOpen] = useState(false);
  const [isNavigatorVisible, setIsNavigatorVisible] = useState<boolean>(
    (currentUser?.preferences?.gross_navigator_visible as boolean) ?? true
  );

  const showTopAnchor = isSideLayout ? !isSidebarCollapsed : false;
  const showNavigator = (isSideLayout ? isSidebarCollapsed : true) && isNavigatorVisible;

  useEffect(() => {
    const open = (record: SurgicalCase) => {
      const specs = record.specimens || [];
      setCurrentSpecimens(specs);
      edits.load(record);
      if (specs.length > 0) {
        fetchImagesAllSpecimens(specs);
      }
    };
    // The row clicked in the list is as old as the list.
    let left = false;
    SurgicalCaseService.getCaseById(activeCase.id)
      .then((record) => { if (!left) open(record); })
      .catch((err) => {
        logger.error("Failed to read the case again:", err);
        if (left) return;
        message.warning("โหลดข้อมูลล่าสุดของเคสไม่ได้ กำลังแสดงข้อมูลจากรายการ");
        open(activeCase);
      })
      .finally(() => { if (!left) setOpening(false); });
    return () => { left = true; };
  }, []);

  useEffect(() => { handleSaveDraftRef.current = handleSaveDraft; });

  // Closing or reloading the tab, and the dashboard menu, ask before leaving.
  useUnsavedChangesGuard(isDirty);

  useEffect(() => {
    return () => { if (autosaveTimerRef.current) clearTimeout(autosaveTimerRef.current); };
  }, []);

  const scheduleAutosave = () => {
    if (autosaveTimerRef.current) clearTimeout(autosaveTimerRef.current);
    if (autosaveOffRef.current) return;
    autosaveTimerRef.current = setTimeout(() => {
      if (savingRef.current) scheduleAutosave();
      else if (!autosaveOffRef.current) handleSaveDraftRef.current();
    }, 60_000);
  };

  const markDirty = () => {
    setIsDirty(true);
    scheduleAutosave();
  };

  // Text typed while the save was running is still unsaved.
  const markSaved = (record: SurgicalCase) => {
    setLastSavedAt(new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }));
    if (autosaveTimerRef.current) clearTimeout(autosaveTimerRef.current);
    const typedSince =
      edits.editedSpecimens(record.specimens).length > 0 ||
      Object.keys(edits.editedCaseFields()).length > 0;
    setIsDirty(typedSince);
    if (typedSince) scheduleAutosave();
  };

  const handleBackGuarded = () => {
    if (isDirty) {
      Modal.confirm({
        title: "Unsaved changes",
        content: "You have unsaved changes. Leave without saving?",
        okText: "Leave",
        okButtonProps: { danger: true },
        cancelText: "Stay",
        onOk: onBack,
      });
    } else {
      onBack();
    }
  };

  const handleTemplateUpdate = (newText: string, mode: "replace" | "append", specimenId: number) => {
    const currentDescriptions = form.getFieldValue("gross_descriptions") || {};
    const currentText = currentDescriptions[specimenId] || "";
    const finalText =
      mode === "replace" || !currentText
        ? newText
        : `${currentText}\n\n${newText}`;
    form.setFieldsValue({
      gross_descriptions: { ...currentDescriptions, [specimenId]: finalText },
    });
    // setFieldsValue doesn't reach the form's onValuesChange
    markDirty();
  };

  const handleUpdatePatientInfoPreference = async (expanded: boolean) => {
    setIsPatientInfoExpanded(expanded);
    try {
      import("../../services/userService").then(async ({ default: UserService }) => {
        await UserService.updateMyPreferences({ patient_info_expanded: expanded });
        const user = JSON.parse(localStorage.getItem("user") || "{}");
        if (user.preferences) {
          user.preferences.patient_info_expanded = expanded;
        } else {
          user.preferences = { patient_info_expanded: expanded };
        }
        localStorage.setItem("user", JSON.stringify(user));
        updateUser(user);
      });
    } catch (error) {
      logger.error("Failed to update preferences:", error);
    }
  };

  const handleNavVisibleChange = async (visible: boolean) => {
    setIsNavigatorVisible(visible);
    try {
      const { default: UserService } = await import("../../services/userService");
      await UserService.updateMyPreferences({ gross_navigator_visible: visible });
      const user = JSON.parse(localStorage.getItem("user") || "{}");
      user.preferences = { ...(user.preferences || {}), gross_navigator_visible: visible };
      localStorage.setItem("user", JSON.stringify(user));
      updateUser(user);
    } catch (error) {
      logger.error("Failed to update nav preferences:", error);
    }
  };

  /** Only what was changed here, so an open page doesn't undo what a colleague
   * has saved in the other fields. */
  const caseFieldsToSend = (): Partial<SurgicalCase> => {
    const fields = edits.editedCaseFields();
    if (!("gross_at" in fields)) return fields as Partial<SurgicalCase>;
    return {
      ...fields,
      gross_at: (fields.gross_at ? dayjs(fields.gross_at as string) : dayjs()).toISOString(),
    } as Partial<SurgicalCase>;
  };

  /**
   * Save the gross texts edited here, one at a time. Where a colleague has saved
   * one since it was loaded, the user decides whose text stays. Resolves true
   * when everything on the form was saved as typed.
   */
  const saveGrossTexts = async (
    specimens: SurgicalSpecimen[],
    save: (id: string, payload: SurgicalSpecimenUpdatePayload) => Promise<SurgicalSpecimen>,
  ): Promise<boolean> => {
    let allAsTyped = true;
    for (const specimen of edits.editedSpecimens(specimens)) {
      const id = String(specimen.id);
      const text = edits.grossText(id);
      for (;;) {
        try {
          await save(id, { gross_description: text, base_gross_description: edits.savedGrossText(id) });
          edits.grossTextSaved(id, text);
          break;
        } catch (err: any) {
          if (err?.response?.status !== 412) throw err;
          const now = (await SurgicalCaseService.getCaseById(activeCase.id)).specimens?.find(
            (s) => s.id === specimen.id,
          );
          const onRecord = now?.gross_description || "";
          const choice = await askAboutNewerGross({
            specimenLabel: specimen.specimen_label,
            savedText: onRecord,
            savedBy: now?.updated_by_user?.full_name,
          });
          if (choice === "overwrite") {
            edits.grossTextSaved(id, onRecord);
            continue;
          }
          allAsTyped = false;
          if (choice === "load") {
            edits.setGrossText(id, onRecord);
            edits.grossTextSaved(id, onRecord);
          } else {
            autosaveOffRef.current = true;
          }
          break;
        }
      }
    }
    return allAsTyped;
  };

  /** Runs one save, unless another is still going. */
  const runSave = async (save: () => Promise<void>, onError: (err: unknown) => void) => {
    if (savingRef.current) {
      message.info("กำลังบันทึกอยู่ กรุณารอสักครู่");
      return;
    }
    savingRef.current = true;
    autosaveOffRef.current = false;
    setLoading(true);
    try {
      await save();
    } catch (err) {
      onError(err);
    } finally {
      savingRef.current = false;
      setLoading(false);
    }
  };

  const finalize = async () => {
    const freshCase = await SurgicalCaseService.getCaseById(activeCase.id);
    const freshSpecimens = freshCase.specimens ?? [];
    edits.follow(freshCase);

    const specimensWithoutBlocks = freshSpecimens.filter(
      (s) => !s.blocks || s.blocks.length === 0,
    );
    if (specimensWithoutBlocks.length > 0) {
      const labels = specimensWithoutBlocks.map((s) => s.specimen_label).join(", ");
      message.error(`Cannot save: Specimen [${labels}] has no blocks created.`);
      return;
    }

    const specimensWithoutDesc = freshSpecimens.filter(
      (s) => stripHtmlToText(edits.grossText(String(s.id))).trim().length === 0,
    );
    if (specimensWithoutDesc.length > 0) {
      const labels = specimensWithoutDesc.map((s) => s.specimen_label).join(", ");
      message.error(`Cannot save: Specimen [${labels}] is missing a Gross Description.`);
      return;
    }

    const blocksWithoutCount: { blockCode: string }[] = [];
    for (const s of freshSpecimens) {
      for (const b of s.blocks ?? []) {
        if (!b.is_tissue_uncountable && b.tissue_count == null) {
          blocksWithoutCount.push({ blockCode: b.block_code });
        }
      }
    }
    if (blocksWithoutCount.length > 0) {
      Modal.error({
        title: "Tissue Count Required",
        content: (
          <div>
            <p>The following blocks are missing Tissue Count:</p>
            <ul style={{ paddingLeft: 20, margin: 0 }}>
              {blocksWithoutCount.map((b) => (
                <li key={b.blockCode}>Block <b>{b.blockCode}</b></li>
              ))}
            </ul>
          </div>
        ),
        okText: "OK",
      });
      return;
    }

    // Before the case is marked grossed: a text that wasn't saved stops that.
    if (!(await saveGrossTexts(freshSpecimens, SurgicalSpecimenService.updateGrossDescription))) {
      onCaseSaved();
      message.warning("ยังไม่ได้ Finalize กรุณาตรวจข้อความ Gross ล่าสุดก่อน แล้วกด Finalize อีกครั้ง");
      return;
    }

    await GrossExaminationService.updateCase(activeCase.id, {
      ...caseFieldsToSend(),
      is_grossed: true,
      status: GROSS_STAGE_STATUSES.includes(freshCase.status) ? CASE_STATUS.GROSSED : freshCase.status,
    });

    message.success("บันทึกข้อมูลและยืนยันการทำ Gross สำเร็จ");
    setIsDirty(false);
    if (autosaveTimerRef.current) clearTimeout(autosaveTimerRef.current);
    onCaseSaved();
    onBack();
  };

  const saveDraft = async () => {
    const freshCase = await SurgicalCaseService.getCaseById(activeCase.id);
    edits.follow(freshCase);
    const allAsTyped = await saveGrossTexts(
      freshCase.specimens ?? [],
      SurgicalSpecimenService.saveGrossDescriptionDraft,
    );

    const caseFields = edits.editedCaseFields();
    await GrossExaminationService.updateCase(activeCase.id, {
      ...caseFieldsToSend(),
      status: DRAFT_ADVANCE_STATUSES.includes(freshCase.status) ? CASE_STATUS.GROSS_IN_PROGRESS : freshCase.status,
    });
    edits.caseFieldsSaved(caseFields);

    const updatedCase = await SurgicalCaseService.getCaseById(activeCase.id);
    setCurrentSpecimens(updatedCase.specimens ?? []);
    edits.follow(updatedCase);

    markSaved(updatedCase);
    onCaseSaved();
    if (allAsTyped) message.success("บันทึกฉบับร่าง (Save Draft) สำเร็จ");
  };

  const handleSave = () =>
    runSave(finalize, (err) => {
      logger.error("Save Error:", err);
      message.error("เกิดข้อผิดพลาดในการเชื่อมต่อกับเซิร์ฟเวอร์");
    });

  const handleSaveDraft = () =>
    runSave(saveDraft, (err) => {
      logger.error("Save Draft Error:", err);
      message.error("บันทึกฉบับร่างไม่สำเร็จ กรุณาลองใหม่อีกครั้ง");
    });

  const grossingTabsItems = [
    {
      key: "description",
      label: "Gross Description & Blocks",
      icon: <FileTextOutlined />,
      children: (
        <GrossDescriptionSection
          specimens={currentSpecimens}
          onTemplateUpdate={handleTemplateUpdate}
          users={users}
        />
      ),
    },
    {
      key: "images",
      label: "Gross Images",
      icon: <CameraOutlined />,
      children: (
        <GrossImageGallery
          images={grossImages}
          specimens={currentSpecimens}
          onOpenCapture={() => {
            setEditingGrossImage(null);
            setIsCaptureModalOpen(true);
          }}
          onEditImage={(image) => {
            setEditingGrossImage(image);
            setIsCaptureModalOpen(true);
          }}
          onDeleteImage={handleDeleteImage}
          onRefresh={() => fetchImagesAllSpecimens(currentSpecimens)}
        />
      ),
    },
  ];

  return (
    <div>
      {/* Sticky Top Bar */}
      <div
        style={{
          position: "sticky",
          top: 0,
          zIndex: 1000,
          background: isDarkMode ? "rgba(20, 20, 20, 0.85)" : "rgba(255, 255, 255, 0.9)",
          backdropFilter: "blur(12px)",
          borderBottom: isDarkMode ? "1px solid #303030" : "1px solid #f0f0f0",
          boxShadow: isDarkMode ? "0 4px 15px rgba(0, 0, 0, 0.4)" : "0 2px 8px rgba(0, 0, 0, 0.06)",
          padding: "12px 24px",
          transition: "all 0.3s ease",
        }}
      >
        <div
          style={{
            maxWidth: "1400px",
            margin: "0 auto",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
          }}
        >
          <Space size="large">
            <Button
              icon={<ArrowLeftOutlined />}
              onClick={handleBackGuarded}
              type="text"
              style={{ color: isDarkMode ? "rgba(255, 255, 255, 0.65)" : undefined }}
            />
            <Title level={4} style={{ margin: 0, color: isDarkMode ? "#fff" : undefined }}>
              Case:{" "}
              <span style={{ color: isDarkMode ? "#40a9ff" : "#1890ff" }}>
                {activeCase.accession_no}
              </span>
            </Title>
            {isDirty && <Tag color="orange" style={{ margin: 0 }}>● Unsaved</Tag>}
            {!isDirty && lastSavedAt && (
              <Text type="secondary" style={{ fontSize: 12 }}>Saved {lastSavedAt}</Text>
            )}
            {showTopAnchor && (
              <Anchor
                direction="horizontal"
                targetOffset={100}
                style={{ marginLeft: 24, background: "transparent" }}
                items={[
                  { key: "1", href: "#patient-info", title: "Patient" },
                  { key: "2", href: "#clinical-info", title: "Clinical" },
                  { key: "3", href: "#specimen-manager", title: "Specimens" },
                  { key: "4", href: "#gross-findings", title: "Gross" },
                  { key: "5", href: "#finalize-section", title: "Sign-off" },
                ]}
              />
            )}
          </Space>
          <Space>
            <Button
              icon={<SettingOutlined />}
              onClick={() => setIsNavSettingsOpen(true)}
              style={{
                background: isDarkMode ? "transparent" : "#fff",
                color: isDarkMode ? "rgba(255,255,255,0.65)" : "#595959",
                border: isDarkMode ? "1px solid rgba(255,255,255,0.15)" : "1px solid #d9d9d9",
              }}
              title="Navigator settings"
            />
            <Button
              icon={<SaveOutlined />}
              onClick={handleSaveDraft}
              loading={loading}
              disabled={opening}
              style={{
                background: isDarkMode ? "transparent" : "#fff",
                color: "#1890ff",
                border: "1px dashed #1890ff",
              }}
            >
              Save Draft
            </Button>
            <Button
              type="primary"
              icon={<SaveOutlined />}
              loading={loading}
              disabled={opening}
              onClick={() => form.submit()}
              style={{
                background: isDarkMode
                  ? "linear-gradient(135deg, #389e0d 0%, #52c41a 100%)"
                  : "linear-gradient(135deg, #52c41a 0%, #73d13d 100%)",
                border: "none",
                boxShadow: isDarkMode
                  ? "0 4px 12px rgba(82, 196, 26, 0.3)"
                  : "0 4px 10px rgba(82, 196, 26, 0.2)",
              }}
            >
              Finalize
            </Button>
          </Space>
        </div>
      </div>

      <PageContainer>
        <Row gutter={[24, 0]} wrap={false}>
          {showNavigator && (
            <Col flex="180px" className={styles.navigatorContainer}>
              <div style={{ position: "sticky", top: "100px", height: "fit-content", zIndex: 10 }}>
                <StyledCard size="small" bodyStyle={{ padding: "16px 12px" }}>
                  <div style={{ textAlign: "center", marginBottom: "16px" }}>
                    <Text
                      type="secondary"
                      strong
                      style={{
                        fontSize: "10px",
                        letterSpacing: "1.5px",
                        color: isDarkMode ? "rgba(255,255,255,0.45)" : "#8c8c8c",
                        display: "block",
                        borderBottom: isDarkMode ? "1px solid #303030" : "1px solid #f0f0f0",
                        paddingBottom: "8px",
                      }}
                    >
                      NAVIGATOR
                    </Text>
                  </div>
                  <Anchor
                    affix={false}
                    targetOffset={120}
                    className={isDarkMode ? "dark-anchor" : ""}
                    style={{ background: "transparent" }}
                    items={[
                      {
                        key: "1",
                        href: "#patient-info",
                        title: <span><MedicineBoxOutlined style={{ marginRight: 8 }} /> Patient</span>,
                      },
                      {
                        key: "2",
                        href: "#clinical-info",
                        title: <span><DatabaseOutlined style={{ marginRight: 8 }} /> Clinical</span>,
                      },
                      {
                        key: "3",
                        href: "#specimen-manager",
                        title: <span><DatabaseOutlined style={{ marginRight: 8 }} /> Specimens</span>,
                      },
                      {
                        key: "4",
                        href: "#gross-findings",
                        title: <span><EditOutlined style={{ marginRight: 8 }} /> Gross</span>,
                        children: [...currentSpecimens]
                          .sort((a, b) =>
                            a.specimen_label.localeCompare(b.specimen_label, undefined, { numeric: true, sensitivity: "base" })
                          )
                          .map((spec) => ({
                            key: `gross-spec-${spec.id}`,
                            href: `#gross-spec-${spec.id}`,
                            title: (
                              <span style={{ fontSize: 12 }}>
                                {spec.specimen_label}
                                {spec.specimen_name ? ` · ${spec.specimen_name.slice(0, 14)}${spec.specimen_name.length > 14 ? "…" : ""}` : ""}
                              </span>
                            ),
                          })),
                      },
                      {
                        key: "5",
                        href: "#finalize-section",
                        title: <span><FileTextOutlined style={{ marginRight: 8 }} /> Sign-off</span>,
                      },
                    ]}
                  />
                </StyledCard>
              </div>
            </Col>
          )}

          <Col flex="auto" style={{ minWidth: 0 }}>
            <Spin spinning={opening}>
            <Form
              form={form}
              layout="vertical"
              onFinish={handleSave}
              onValuesChange={markDirty}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.target as HTMLElement).tagName !== "TEXTAREA") {
                  e.preventDefault();
                }
              }}
            >
              <Space direction="vertical" size={16} style={{ width: "100%" }}>
                <div id="patient-info">
                  <PatientInfoCard
                    activeCase={activeCase}
                    activeCaseType="surgical"
                    isExpanded={isPatientInfoExpanded}
                    onToggle={handleUpdatePatientInfoPreference}
                    hideMarkRelated
                  />
                </div>

                <div id="clinical-info" style={{ scrollMarginTop: "100px" }}>
                  <ClinicalInfoSection />
                </div>

                <div id="specimen-manager">
                  <SpecimenManagerSection
                    activeCaseId={activeCase?.id}
                    specimens={currentSpecimens}
                    isExtendedFix={activeCase?.is_extended_fix}
                    onSpecimensChange={(newList) => setCurrentSpecimens(newList)}
                    canAddDelete={true}
                    isLocked={false}
                    showSpecimenName={settings?.show_specimen_name}
                  />
                </div>

                <StyledCard
                  id="gross-findings"
                  style={{ scrollMarginTop: "80px" }}
                  bodyStyle={{ padding: "16px 20px" }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      paddingBottom: "12px",
                      marginBottom: 16,
                      borderBottom: "1px solid #f0f0f0",
                    }}
                  >
                    <Space size="middle">
                      <EditOutlined style={{ color: "#1890ff", fontSize: "18px" }} />
                      <Title
                        level={5}
                        style={{ margin: 0, textTransform: "uppercase", letterSpacing: "1.2px", fontWeight: 600 }}
                      >
                        Gross Findings
                      </Title>
                    </Space>
                    <Space size="middle">
                      {settings?.grossing_assist_enabled && (
                        <Button
                          size="small"
                          icon={<RobotOutlined />}
                          onClick={() => setIsAssistModalOpen(true)}
                        >
                          AI Grossing Assistant
                        </Button>
                      )}
                      {(() => {
                        const opt = STATUS_OPTIONS.find((o) => o.value === activeCase?.status);
                        return (
                          <Tag color={opt?.color ?? "default"} style={{ borderRadius: "4px", border: "none" }}>
                            {opt?.label ?? activeCase?.status ?? "—"}
                          </Tag>
                        );
                      })()}
                    </Space>
                  </div>
                  <div style={{ paddingLeft: 0 }}>
                    <Tabs
                      defaultActiveKey="description"
                      items={grossingTabsItems}
                      type="line"
                      tabBarStyle={{
                        background: "#fafafa",
                        padding: "0 20px",
                        margin: 0,
                        borderBottom: "1px solid #f0f0f0",
                      }}
                      renderTabBar={(props, DefaultTabBar) => (
                        <DefaultTabBar {...props} style={{ marginBottom: 0 }} />
                      )}
                    />
                  </div>
                </StyledCard>

                <StyledCard
                  id="finalize-section"
                  style={{ scrollMarginTop: "80px" }}
                  bodyStyle={{ padding: "16px 20px" }}
                >
                  <GrossFinalizeSection users={users} onSaveDraft={handleSaveDraft} />
                </StyledCard>
              </Space>
            </Form>
            </Spin>
          </Col>
        </Row>
      </PageContainer>

      <GrossImageCaptureModal
        open={isCaptureModalOpen}
        editingImage={editingGrossImage}
        onClose={() => {
          setIsCaptureModalOpen(false);
          setEditingGrossImage(null);
        }}
        onSuccess={() => fetchImagesAllSpecimens(currentSpecimens)}
        specimens={currentSpecimens}
        onCaptureAndUpload={(src, id, description) =>
          handleCaptureAndUpload(src, id, currentSpecimens, description)
        }
      />

      <GrossingAssistModal
        open={isAssistModalOpen}
        onClose={() => setIsAssistModalOpen(false)}
        caseId={activeCase.id}
      />

      <Modal
        title={<Space><SettingOutlined /> Navigator</Space>}
        open={isNavSettingsOpen}
        onCancel={() => setIsNavSettingsOpen(false)}
        footer={null}
        width={280}
      >
        <div style={{ padding: "12px 0", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <span>Show Navigator</span>
          <Switch checked={isNavigatorVisible} onChange={handleNavVisibleChange} />
        </div>
      </Modal>
    </div>
  );
};

export default GrossEditView;
