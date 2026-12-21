import { useState, useEffect } from "react";
import { App } from "antd";
import SpecimenTemplateService, {
  SpecimenTemplate,
} from "../../services/specimenTemplateService";
import SurgicalSpecimenService from "../../services/surgicalSpecimenService";
import SurgicalCaseService from "../../services/surgicalCaseService";
import logger from "../../utils/logger";
import SystemSettingService from "../../services/systemSettingService";
import {
  nextSpecimenLabel,
  type SurgicalLabelScheme,
} from "../../utils/blockLabel";
import type { Specimen } from "./SpecimenManagerSection";

export const useSpecimenManager = (
  activeCaseId: number | undefined,
  specimens: Specimen[],
  onSpecimensChange?: (updatedList: Specimen[]) => void,
) => {
  const { message } = App.useApp();
  const [newName, setNewName] = useState("");
  const [loading, setLoading] = useState(false);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [customSpecimens, setCustomSpecimens] = useState<SpecimenTemplate[]>(
    [],
  );
  const [newCustomName, setNewCustomName] = useState("");

  // How a case's first specimen is labelled (A or 1) — System Settings. A case
  // that already has specimens follows them, so it's only fetched when empty.
  const [labelScheme, setLabelScheme] = useState<SurgicalLabelScheme>("letter_number");
  const needsScheme = !specimens || specimens.length === 0;
  useEffect(() => {
    if (!needsScheme) return;
    let cancelled = false;
    SystemSettingService.getSettings()
      .then((s) => {
        if (!cancelled && s?.surgical_label_scheme) setLabelScheme(s.surgical_label_scheme);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [needsScheme]);

  // --- Template Logic ---
  const fetchTemplates = async () => {
    try {
      const data = await SpecimenTemplateService.getTemplates();
      setCustomSpecimens(data);
    } catch (err) {
      logger.error("Failed to fetch templates", err);
    }
  };

  useEffect(() => {
    fetchTemplates();
  }, []);

  const handleAddCustom = async () => {
    if (!newCustomName.trim()) return;
    try {
      await SpecimenTemplateService.createTemplate({
        name: newCustomName.trim(),
      });
      setNewCustomName("");
      message.success("เพิ่มเข้าลิสต์สำเร็จ");
      fetchTemplates();
    } catch (err: any) {
      message.error(err.response?.data?.detail || "ชื่อนี้อาจมีอยู่แล้วในระบบ");
    }
  };

  const handleEditCustom = async (id: number, updatedName: string) => {
    if (!updatedName.trim()) return;
    try {
      await SpecimenTemplateService.updateTemplate(id, {
        name: updatedName.trim(),
      });
      message.success("แก้ไขชื่อสำเร็จ");
      fetchTemplates();
    } catch (err: any) {
      message.error(err.response?.data?.detail || "ไม่สามารถแก้ไขได้");
    }
  };

  const handleRemoveCustom = async (id: number) => {
    try {
      await SpecimenTemplateService.deleteTemplate(id);
      message.success("ลบออกจากลิสต์สำเร็จ");
      fetchTemplates();
    } catch (err) {
      message.error("ไม่สามารถลบได้");
    }
  };

  // --- Case Specimen Logic ---
  const handleAdd = async (overrideName?: string) => {
    const nameToUse = (overrideName ?? newName).trim();
    if (!nameToUse || !activeCaseId) return;
    setLoading(true);
    try {
      const newSpecimen = await SurgicalSpecimenService.createSpecimen({
        surgical_case_id: activeCaseId,
        specimen_name: nameToUse,
      });
      onSpecimensChange?.([...specimens, newSpecimen]);
      setNewName("");
      message.success("เพิ่มชิ้นเนื้อสำเร็จ");
    } catch (err) {
      message.error("ไม่สามารถเพิ่มชิ้นเนื้อได้");
    } finally {
      setLoading(false);
    }
  };

  // Whether a delete re-labels the specimens after it depends on what has left
  // the gross room, which only the backend knows, so read the labels back
  // instead of guessing them.
  const withServerLabels = async (list: Specimen[]): Promise<Specimen[]> => {
    if (!activeCaseId || list.length === 0) return list;
    try {
      const fresh = await SurgicalCaseService.getCaseById(activeCaseId);
      const labels = new Map((fresh.specimens ?? []).map((s) => [s.id, s.specimen_label]));
      return list.map((spec) => ({
        ...spec,
        specimen_label: (spec.id && labels.get(spec.id)) || spec.specimen_label,
      }));
    } catch (err) {
      logger.error("Failed to read specimen labels back after a delete", err);
      message.warning("ลบแล้ว แต่โหลดป้ายชิ้นเนื้อล่าสุดไม่ได้ กรุณาเปิดเคสใหม่อีกครั้ง");
      return list;
    }
  };

  const handleDelete = async (index: number, record: Specimen) => {
    if (!record.id) return;
    try {
      setLoading(true);
      await SurgicalSpecimenService.deleteSpecimen(record.id);
      const remaining = specimens.filter((_, i) => i !== index);
      onSpecimensChange?.(await withServerLabels(remaining));
      message.success("ลบชิ้นเนื้อสำเร็จ");
    } catch (err: any) {
      message.error(err.response?.data?.detail || "ลบข้อมูลไม่สำเร็จ");
    } finally {
      setLoading(false);
    }
  };

  const handleUpdateName = async (id: number, updatedName: string) => {
    try {
      setLoading(true);
      const updated = await SurgicalSpecimenService.updateSpecimen(id, {
        specimen_name: updatedName,
      });
      const updatedList = specimens.map((s) => (s.id === id ? updated : s));
      onSpecimensChange?.(updatedList);
      message.success("แก้ไขชื่อชิ้นเนื้อสำเร็จ");
    } catch (err: any) {
      message.error(err.response?.data?.detail || "ไม่สามารถแก้ไขชื่อได้");
    } finally {
      setLoading(false);
    }
  };

  const displayNextLabel = () =>
    nextSpecimenLabel((specimens || []).map((s) => s.specimen_label), labelScheme);

  return {
    newName,
    setNewName,
    loading,
    isModalOpen,
    setIsModalOpen,
    customSpecimens,
    newCustomName,
    setNewCustomName,
    handleAddCustom,
    handleEditCustom,
    handleRemoveCustom,
    handleAdd,
    handleDelete,
    handleUpdateName,
    displayNextLabel,
  };
};
