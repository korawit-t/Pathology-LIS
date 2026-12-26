import type { Dispatch, SetStateAction } from "react";
import { message } from "antd";
import dayjs from "dayjs";
import type { Dayjs } from "dayjs";
import PatientService from "../services/patientService";
import TitleService from "../services/titleService";
import DepartmentService from "../services/departmentService";
import MedicalSchemeService from "../services/medicalSchemeService";
import HisService from "../services/hisService";
import type { HisPatientResult } from "../services/hisService";
import type { Patient } from "../types/patient";
import type { Title } from "../types/title";
import type { Hospital } from "../types/hospital";
import type { Department } from "../types/department";
import type { MedicalScheme } from "../types/medicalScheme";

export interface HisPatientImportDeps<Extra extends { id: number } = never> {
  titles: Title[];
  schemes: MedicalScheme[];
  departments: Department[];
  hospitals: Hospital[];
  setTitles: Dispatch<SetStateAction<Title[]>>;
  setSchemes: Dispatch<SetStateAction<MedicalScheme[]>>;
  setDepartments: Dispatch<SetStateAction<Department[]>>;
  setPatients: Dispatch<SetStateAction<(Patient | Extra)[]>>;
  /** Surgical/Gyne backfill an existing patient's missing title from the HIS
   * record; Molecular doesn't attempt this today. Not a bug either way —
   * kept explicit per caller rather than picked one way. */
  backfillExistingPatientTitle: boolean;
  /** Set while editing a registered case, whose patient can't change: the HIS
   * record has to be about this one, or nothing is imported or created. */
  onlyPatientId?: number;
}

export interface HisPatientImportResult {
  patient: Patient;
  /** The hospital the HIS belongs to; undefined when the server doesn't know,
   * and the form then keeps whatever hospital the user picks. */
  matchedHospitalId: number | undefined;
  matchedDepartmentId: number | undefined;
  matchedSchemeId: number | undefined;
  collectAt: Dayjs | undefined;
}

/** An ID number that can tell two people apart. The HIS fills a missing one
 * with "-" or a run of one digit ("0000000000000"), which many patients share. */
function usableCid(cid: string | null | undefined): string | undefined {
  const value = (cid || "").replace(/[\s-]/g, "");
  return value && !/^(.)\1*$/.test(value) ? value : undefined;
}

const dateOnly = (value: string | null | undefined) => (value || "").trim().slice(0, 10) || undefined;

/** The hospital this HIS belongs to, asked fresh: useHisInfo caches its answer
 * for the whole page load, and this one changes when a hospital is added. */
async function findHisHospital(hospitals: Hospital[]): Promise<Hospital | undefined> {
  try {
    const info = await HisService.getInfo();
    return hospitals.find((h) => h.id === info.hospital_id);
  } catch {
    return undefined;
  }
}

/**
 * The LIS patient this HIS record is about, or null when nobody in the LIS is
 * certain to be the same person. A name alone never decides: names repeat, and
 * a case filed under a namesake shows that person's age, ID and history.
 *  1. same ID number
 *  2. same name and the same HN at the HIS's own hospital
 *  3. same name and birth date
 * 2 and 3 are refused when an ID number or birth date on both sides differs.
 * `unsure` is how many patients of that name could not be told apart.
 */
async function findLisPatient(
  record: HisPatientResult,
  hisHospital: Hospital | undefined,
): Promise<{ patient: Patient | null; unsure: number }> {
  const cid = usableCid(record.cid);
  if (cid) {
    const found = (await PatientService.getPatients(cid)).find((p) => usableCid(p.cid) === cid);
    if (found) return { patient: found, unsure: 0 };
  }

  const firstName = record.fname?.trim() || "";
  const lastName = record.lname?.trim() || "";
  if (!firstName) return { patient: null, unsure: 0 };

  const birthDate = dateOnly(record.birthday);
  const namesakes = (
    await PatientService.getPatients([firstName, lastName].filter(Boolean).join(" "))
  ).filter((p) => p.name?.trim() === firstName && (p.ln || "").trim() === lastName);

  const hn = record.hn?.trim();
  const hnLabel = hisHospital && hn ? `${hisHospital.name}: ${hn}` : undefined;
  // PatientService labels a patient's HNs "Hospital A: 123, Hospital B: 456"
  const hasSameHn = (p: Patient) => !!hnLabel && (p.hn || "").split(", ").includes(hnLabel);
  const isSomeoneElse = (p: Patient) => {
    const otherCid = usableCid(p.cid);
    const otherBirthDate = dateOnly(p.birth_date);
    return (
      (!!cid && !!otherCid && cid !== otherCid) ||
      (!!birthDate && !!otherBirthDate && birthDate !== otherBirthDate)
    );
  };

  const possible = namesakes.filter((p) => !isSomeoneElse(p));
  const patient =
    possible.find(hasSameHn) ||
    possible.find((p) => !!birthDate && dateOnly(p.birth_date) === birthDate) ||
    null;
  if (patient) return { patient, unsure: 0 };
  // Same HN and name but another ID/birth date is worth a look too: one of
  // the two records was typed wrong, or an old case is under the wrong person.
  return { patient: null, unsure: namesakes.filter((p) => !isSomeoneElse(p) || hasSameHn(p)).length };
}

/** The patient/title/department/scheme resolution shared by all 4
 * case-registration modals' HIS-import flow (~80% of the original
 * handler). Field-mapping into the form and the outer try/catch's
 * success/error message text stay at each call site — those genuinely
 * differ per case type and per file's existing copy. */
export async function importHisPatient<Extra extends { id: number } = never>(
  record: HisPatientResult,
  deps: HisPatientImportDeps<Extra>,
): Promise<HisPatientImportResult> {
  const {
    titles,
    schemes,
    departments,
    hospitals,
    setTitles,
    setSchemes,
    setDepartments,
    setPatients,
    backfillExistingPatientTitle,
    onlyPatientId,
  } = deps;

  // Map HOSxP gender code: 1=male, 2=female
  let gender: string | undefined;
  if (record.gender_code === 1) gender = "Male";
  else if (record.gender_code === 2) gender = "Female";

  // HIS sends fname (first name) and lname (last name) separately
  const firstName = record.fname?.trim() || "";
  const lastName = record.lname?.trim() || "";

  const hisHospital = await findHisHospital(hospitals);
  const found = await findLisPatient(record, hisHospital);
  let patient = found.patient;
  if (onlyPatientId != null && patient?.id !== onlyPatientId) {
    throw new Error("this HIS record is not certain to be the patient of this case");
  }

  const pnameClean = (record.pname || "").trim();
  let matchedTitle = pnameClean
    ? titles.find((t) => (t.title || "").trim() === pnameClean)
    : undefined;

  if (pnameClean && !matchedTitle) {
    try {
      const created = await TitleService.createTitle({ title: pnameClean });
      matchedTitle = created;
      setTitles((prev) => [...prev, created]);
      message.info(`New title added: ${created.title}`);
    } catch {
      /* No permission to create — leave blank */
    }
  }

  // Nobody certain: create a new patient with split name fields
  if (!patient) {
    patient = await PatientService.createPatient({
      title_id: matchedTitle?.id || undefined,
      name: firstName,
      ln: lastName || undefined,
      gender,
      cid: usableCid(record.cid),
      birth_date: dateOnly(record.birthday),
    });
    message.success(`New patient created: ${firstName} ${lastName}`.trim());
    if (found.unsure > 0) {
      message.warning(
        `The LIS already has ${found.unsure} patient(s) named ${firstName} ${lastName}, but their ID number ` +
          "or birth date is missing or different, so a new patient was created. " +
          "If it is the same person, search for and pick the existing patient instead.",
        10,
      );
    }
  } else if (backfillExistingPatientTitle && !patient.title_id && matchedTitle) {
    // Backfill title for an existing patient registered without one
    await PatientService.updatePatient(patient.id, {
      title_id: matchedTitle.id,
    });
    patient = { ...patient, title_id: matchedTitle.id };
  }

  const resolvedPatient = patient;
  setPatients((prev) => {
    const exists = prev.find((p) => p.id === resolvedPatient.id);
    return exists ? prev : [resolvedPatient, ...prev];
  });

  const matchedHospitalId = hisHospital?.id;
  if (!matchedHospitalId) {
    message.warning("Check the Hospital field: the LIS is not set up to know which hospital the HIS belongs to", 6);
  }

  // Match department by name (bidirectional substring + trim to handle
  // whitespace from HIS), creating one if no match exists.
  let matchedDepartmentId: number | undefined;
  if (record.department?.trim()) {
    const existing = departments.find((d) => {
      const dn = d.name?.toLowerCase().trim() ?? "";
      const rn = record.department!.toLowerCase().trim();
      return dn === rn || dn.includes(rn) || rn.includes(dn);
    });
    if (existing) {
      matchedDepartmentId = existing.id;
    } else {
      try {
        const created = await DepartmentService.createDepartment({
          name: record.department.trim(),
          is_active: true,
        });
        matchedDepartmentId = created.id;
        setDepartments((prev) => [...prev, created]);
        message.info(`New department added: ${created.name}`);
      } catch {
        // No permission to create department — leave field blank
      }
    }
  }

  // Auto-match or create medical scheme from HIS pttype text
  let matchedSchemeId: number | undefined;
  if (record.pttype?.trim()) {
    const pt = record.pttype.trim().toLowerCase();
    const existing = schemes.find(
      (s) =>
        s.name?.toLowerCase() === pt ||
        s.name?.toLowerCase().includes(pt) ||
        pt.includes(s.name?.toLowerCase() ?? ""),
    );
    if (existing) {
      matchedSchemeId = existing.id;
    } else {
      try {
        const created = await MedicalSchemeService.createScheme({
          name: record.pttype.trim(),
        });
        matchedSchemeId = created.id;
        setSchemes((prev) => [...prev, created]);
        message.info(`New medical scheme added: ${created.name}`);
      } catch {
        /* No permission to create */
      }
    }
  }

  const collectAt = record.order_date ? dayjs(record.order_date) : undefined;

  return {
    patient: resolvedPatient,
    matchedHospitalId,
    matchedDepartmentId,
    matchedSchemeId,
    collectAt,
  };
}
