import { useMemo, useState } from "react";
import type { MouseEvent } from "react";
import type { FormInstance } from "antd";
import { message } from "antd";
import debounce from "lodash/debounce";
import PatientService from "../services/patientService";
import type { Patient } from "../types/patient";
import type { Hospital } from "../types/hospital";
import logger from "../utils/logger";

/** Numbers a hospital gives one patient, or one visit of theirs. */
const PATIENT_NUMBER_FIELDS = ["hn", "vn", "an", "lab_number"];

/**
 * Shared patient-search slice of the case-registration form modals
 * (Surgical/Gyne/Nongyne/Molecular): the `patients` list used to populate
 * PatientSearchField, plus the handlers that pick a patient identically
 * across all four modals. `Extra` lets a caller widen the list to include
 * a lighter patient-ref type returned by `loadEditingData` (e.g. Nongyne's
 * `PatientRef`, Molecular's `MolecularCasePatientRef`) without this hook
 * needing to know about those types.
 */
export function usePatientSearch<Extra = never>(
  form: FormInstance,
  hospitals: Hospital[],
) {
  const [patients, setPatients] = useState<(Patient | Extra)[]>([]);
  const [isSearching, setIsSearching] = useState(false);

  const debouncedSearchPatient = useMemo(
    () =>
      debounce(async (value: string) => {
        if (!value || value.trim().length < 3) {
          setPatients([]); // ล้างข้อมูลเมื่อคำค้นหาสั้นเกินไป
          return;
        }
        setIsSearching(true);
        try {
          const results = await PatientService.getPatients(value);
          setPatients(results);
        } catch (err) {
          logger.error("Search Patient Error:", err);
          setPatients([]);
        } finally {
          setIsSearching(false);
        }
      }, 500),
    [],
  );

  /** The number fields to empty when `nextPatientId` replaces another patient:
   * they are that patient's, and the server can't tell. Nothing to empty when
   * no patient was picked yet, so numbers typed first are kept. */
  const numbersToClear = (previousPatientId: number | undefined, nextPatientId: number) => {
    if (previousPatientId == null || previousPatientId === nextPatientId) return {};
    if (PATIENT_NUMBER_FIELDS.some((field) => form.getFieldValue(field))) {
      message.info("HN, VN, AN and lab number were cleared: they belonged to the previous patient");
    }
    return Object.fromEntries(PATIENT_NUMBER_FIELDS.map((field) => [field, undefined]));
  };

  /** A patient picked by name in PatientSearchField. */
  const handlePatientChange = (previousPatientId: number | undefined, nextPatientId: number) => {
    const cleared = numbersToClear(previousPatientId, nextPatientId);
    if (Object.keys(cleared).length > 0) form.setFieldsValue(cleared);
  };

  const handleSelectSpecificHN = (
    e: MouseEvent,
    hnItem: string,
    patientId: number,
  ) => {
    e.stopPropagation();
    if (hnItem.includes(": ")) {
      const [hName, hNumber] = hnItem.split(": ");
      const targetHospital = hospitals.find((h) => h.name === hName);
      form.setFieldsValue({
        ...numbersToClear(form.getFieldValue("patient_id"), patientId),
        patient_id: patientId,
        hn: hNumber,
        hospital_id: targetHospital?.id,
      });
      message.success(`HN: ${hNumber} (${hName}) selected`);
    }
  };

  const handlePatientCreationSuccess = (newPatient: Patient) => {
    setPatients((prev) => [newPatient, ...prev]);
    const cleared = numbersToClear(form.getFieldValue("patient_id"), newPatient.id);
    form.setFieldsValue({
      ...cleared,
      patient_id: newPatient.id,
      hn: newPatient.hn || ("hn" in cleared ? undefined : form.getFieldValue("hn")),
    });
    message.success(
      `Patient ${newPatient.name}${newPatient.ln ? " " + newPatient.ln : ""} selected`,
    );
  };

  return {
    patients,
    setPatients,
    isSearching,
    debouncedSearchPatient,
    handlePatientChange,
    handleSelectSpecificHN,
    handlePatientCreationSuccess,
  };
}
