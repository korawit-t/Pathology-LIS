import { message } from "antd";
import { importHisPatient } from "./hisPatientImport";
import PatientService from "../services/patientService";
import TitleService from "../services/titleService";
import DepartmentService from "../services/departmentService";
import MedicalSchemeService from "../services/medicalSchemeService";
import HisService from "../services/hisService";

vi.mock("../services/patientService", () => ({
  default: { getPatients: vi.fn(), createPatient: vi.fn(), updatePatient: vi.fn() },
}));
vi.mock("../services/titleService", () => ({
  default: { createTitle: vi.fn() },
}));
vi.mock("../services/departmentService", () => ({
  default: { createDepartment: vi.fn() },
}));
vi.mock("../services/medicalSchemeService", () => ({
  default: { createScheme: vi.fn() },
}));
vi.mock("../services/hisService", () => ({
  default: { getInfo: vi.fn() },
}));

const getInfo = HisService.getInfo as ReturnType<typeof vi.fn>;

// The HIS belongs to the second one
const hospitals = [
  { id: 1, name: "Branch Hospital" },
  { id: 2, name: "General Hospital" },
] as import("../types/hospital").Hospital[];

const baseRecord = {
  fname: "Somchai",
  lname: "Jaidee",
  cid: "1234567890123",
  pname: "Mr.",
  gender_code: 1,
  hn: "HN001",
  department: "Surgery",
  pttype: "Gold Card",
  order_date: "2026-01-01 10:00:00",
  birthday: "1990-01-01 00:00:00",
} as unknown as import("../services/hisService").HisPatientResult;

const makeDeps = (overrides: Partial<Parameters<typeof importHisPatient>[1]> = {}) => ({
  titles: [],
  schemes: [],
  departments: [],
  hospitals,
  setTitles: vi.fn(),
  setSchemes: vi.fn(),
  setDepartments: vi.fn(),
  setPatients: vi.fn(),
  backfillExistingPatientTitle: true,
  ...overrides,
});

describe("importHisPatient", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getInfo.mockResolvedValue({ configured: true, hospital_id: 2 });
    (TitleService.createTitle as ReturnType<typeof vi.fn>).mockResolvedValue({ id: 9, title: "Mr." });
    (DepartmentService.createDepartment as ReturnType<typeof vi.fn>).mockResolvedValue({
      id: 8,
      name: "Surgery",
    });
    (MedicalSchemeService.createScheme as ReturnType<typeof vi.fn>).mockResolvedValue({
      id: 7,
      name: "Gold Card",
    });
  });

  describe("while editing a registered case", () => {
    const existing = { id: 5, name: "Somchai", ln: "Jaidee", cid: "1234567890123", title_id: 1 };

    it("refuses another person's record before anything is created", async () => {
      (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([existing]);

      await expect(importHisPatient(baseRecord, makeDeps({ onlyPatientId: 6 }))).rejects.toThrow(
        /not certain to be the patient of this case/,
      );
      expect(TitleService.createTitle).not.toHaveBeenCalled();
      expect(DepartmentService.createDepartment).not.toHaveBeenCalled();
      expect(PatientService.createPatient).not.toHaveBeenCalled();
      expect(PatientService.updatePatient).not.toHaveBeenCalled();
    });

    it("creates no patient for a record nobody in the LIS matches", async () => {
      (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([]);

      await expect(importHisPatient(baseRecord, makeDeps({ onlyPatientId: 5 }))).rejects.toThrow();
      expect(PatientService.createPatient).not.toHaveBeenCalled();
    });

    it("imports the case's own patient", async () => {
      (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([existing]);

      const result = await importHisPatient(
        baseRecord,
        makeDeps({ titles: [{ id: 1, title: "Mr." }] as never, onlyPatientId: 5 }),
      );
      expect(result.patient.id).toBe(5);
    });
  });

  it("matches an existing patient by CID without creating a new one", async () => {
    const existing = { id: 5, name: "Somchai", ln: "Jaidee", cid: "1234567890123", title_id: 1 };
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([existing]);

    const deps = makeDeps({ titles: [{ id: 1, title: "Mr." }] as never });
    const result = await importHisPatient(baseRecord, deps);

    expect(result.patient).toEqual(existing);
    expect(PatientService.createPatient).not.toHaveBeenCalled();
  });

  describe("when no patient in the LIS has that ID number", () => {
    const created = { id: 99, name: "Somchai", ln: "Jaidee" };
    const SAME_HN = "Branch Hospital: 55, General Hospital: HN001";

    /** Import with these namesakes already in the LIS. */
    const importWith = async (
      namesakes: Record<string, unknown>[],
      record: Partial<typeof baseRecord> = {},
    ) => {
      const warning = vi.spyOn(message, "warning").mockImplementation(() => undefined as never);
      (PatientService.createPatient as ReturnType<typeof vi.fn>).mockResolvedValue(created);
      (PatientService.getPatients as ReturnType<typeof vi.fn>).mockImplementation(async (q: string) =>
        q === "Somchai Jaidee"
          ? namesakes.map((n, i) => ({ id: i + 1, name: "Somchai", ln: "Jaidee", title_id: 1, ...n }))
          : [],
      );
      const { patient } = await importHisPatient({ ...baseRecord, ...record }, makeDeps());
      const warned = warning.mock.calls.map(([text]) => String(text));
      warning.mockRestore();
      return { id: patient.id, warned };
    };

    it("takes a namesake with the same HN at the HIS's hospital", async () => {
      expect(await importWith([{ hn: SAME_HN }])).toEqual({ id: 1, warned: [] });
    });

    it("takes a namesake with the same birth date", async () => {
      expect(await importWith([{ birth_date: "1985-05-05" }, { birth_date: "1990-01-01" }])).toEqual({
        id: 2,
        warned: [],
      });
    });

    it.each([
      ["a different ID number", { cid: "9999999999991", hn: SAME_HN, birth_date: "1990-01-01" }],
      ["a different birth date", { hn: SAME_HN, birth_date: "1960-12-31" }],
      ["nothing but the name in common", {}],
      ["the same HN at another hospital", { hn: "Branch Hospital: HN001" }],
      ["an HN that only starts the same", { hn: "General Hospital: HN0012" }],
    ])("creates a new patient next to a namesake with %s", async (_, namesake) => {
      const { id } = await importWith([namesake]);
      expect(id).toBe(99);
    });

    it("says so when that namesake may be the same person", async () => {
      const { warned } = await importWith([{}, { birth_date: "1960-12-31" }]);
      expect(warned).toHaveLength(1);
      expect(warned[0]).toContain("already has 1 patient(s) named Somchai Jaidee");
    });

    it("stays quiet about a namesake who is clearly someone else", async () => {
      expect((await importWith([{ cid: "9999999999991", birth_date: "1960-12-31" }])).warned).toEqual([]);
    });

    it.each(["-", "", "0000000000000", "1111111111111"])(
      "never matches on a filler ID number (%s)",
      async (cid) => {
        const { id } = await importWith([{ cid, birth_date: "1960-12-31" }], { cid });
        expect(id).toBe(99);
        expect(PatientService.getPatients).not.toHaveBeenCalledWith(cid);
        expect(PatientService.createPatient).toHaveBeenCalledWith(expect.objectContaining({ cid: undefined }));
      },
    );
  });

  it("creates a new patient when no match is found by CID or name", async () => {
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([]);
    const created = { id: 10, name: "Somchai", ln: "Jaidee" };
    (PatientService.createPatient as ReturnType<typeof vi.fn>).mockResolvedValue(created);

    const result = await importHisPatient(baseRecord, makeDeps());

    expect(PatientService.createPatient).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Somchai", ln: "Jaidee", cid: baseRecord.cid }),
    );
    expect(result.patient).toEqual(created);
  });

  it("creates a title when the HIS-supplied title isn't in the known list", async () => {
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([]);
    (PatientService.createPatient as ReturnType<typeof vi.fn>).mockResolvedValue({ id: 11 });
    const setTitles = vi.fn();

    await importHisPatient(baseRecord, makeDeps({ setTitles }));

    expect(TitleService.createTitle).toHaveBeenCalledWith({ title: "Mr." });
    expect(setTitles).toHaveBeenCalled();
  });

  it("swallows a title-creation failure (e.g. 403) and continues without a title", async () => {
    (TitleService.createTitle as ReturnType<typeof vi.fn>).mockRejectedValue(new Error("403 Forbidden"));
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([]);
    const createPatient = PatientService.createPatient as ReturnType<typeof vi.fn>;
    createPatient.mockResolvedValue({ id: 12 });

    await importHisPatient(baseRecord, makeDeps());

    expect(createPatient).toHaveBeenCalledWith(
      expect.objectContaining({ title_id: undefined }),
    );
  });

  it("backfills an existing patient's missing title when backfillExistingPatientTitle is true", async () => {
    const existing = { id: 13, name: "Somchai", ln: "Jaidee", cid: "1234567890123", title_id: undefined };
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([existing]);

    const deps = makeDeps({ titles: [{ id: 1, title: "Mr." }] as never, backfillExistingPatientTitle: true });
    const result = await importHisPatient(baseRecord, deps);

    expect(PatientService.updatePatient).toHaveBeenCalledWith(13, { title_id: 1 });
    expect(result.patient.title_id).toBe(1);
  });

  it("does not backfill an existing patient's title when backfillExistingPatientTitle is false", async () => {
    const existing = { id: 14, name: "Somchai", ln: "Jaidee", cid: "1234567890123", title_id: undefined };
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([existing]);

    const deps = makeDeps({ titles: [{ id: 1, title: "Mr." }] as never, backfillExistingPatientTitle: false });
    await importHisPatient(baseRecord, deps);

    expect(PatientService.updatePatient).not.toHaveBeenCalled();
  });

  it("matches an existing department by case-insensitive substring instead of creating one", async () => {
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([]);
    (PatientService.createPatient as ReturnType<typeof vi.fn>).mockResolvedValue({ id: 15 });

    const result = await importHisPatient(
      baseRecord,
      makeDeps({ departments: [{ id: 2, name: "surgery" }] as never }),
    );

    expect(result.matchedDepartmentId).toBe(2);
    expect(DepartmentService.createDepartment).not.toHaveBeenCalled();
  });

  it("creates a department when no match exists", async () => {
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([]);
    (PatientService.createPatient as ReturnType<typeof vi.fn>).mockResolvedValue({ id: 16 });

    const result = await importHisPatient(baseRecord, makeDeps());

    expect(DepartmentService.createDepartment).toHaveBeenCalledWith({
      name: "Surgery",
      is_active: true,
    });
    expect(result.matchedDepartmentId).toBe(8);
  });

  it("matches an existing scheme instead of creating one", async () => {
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([]);
    (PatientService.createPatient as ReturnType<typeof vi.fn>).mockResolvedValue({ id: 17 });

    const result = await importHisPatient(
      baseRecord,
      makeDeps({ schemes: [{ id: 3, name: "gold card" }] as never }),
    );

    expect(result.matchedSchemeId).toBe(3);
    expect(MedicalSchemeService.createScheme).not.toHaveBeenCalled();
  });

  it("fills in the hospital the HIS belongs to", async () => {
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([]);
    (PatientService.createPatient as ReturnType<typeof vi.fn>).mockResolvedValue({ id: 18 });

    const result = await importHisPatient(baseRecord, makeDeps());

    expect(result.matchedHospitalId).toBe(2);
  });

  it.each([
    ["isn't known", () => getInfo.mockResolvedValue({ configured: true, hospital_id: null })],
    ["can't be asked", () => getInfo.mockRejectedValue(new Error("503"))],
  ])("leaves the hospital to the user, and says so, when it %s", async (_, arrange) => {
    arrange();
    const warning = vi.spyOn(message, "warning").mockImplementation(() => undefined as never);
    (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([]);
    (PatientService.createPatient as ReturnType<typeof vi.fn>).mockResolvedValue({ id: 18 });

    const result = await importHisPatient(baseRecord, makeDeps());

    expect(result.matchedHospitalId).toBeUndefined();
    expect(warning).toHaveBeenCalledWith(expect.stringContaining("Check the Hospital field"), 6);
    warning.mockRestore();
  });
});
