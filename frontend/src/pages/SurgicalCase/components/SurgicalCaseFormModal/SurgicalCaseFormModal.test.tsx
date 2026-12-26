import React from "react";
import { act, render, screen, fireEvent, waitFor } from "@testing-library/react";
import { App as AntdApp } from "antd";
import SurgicalCaseFormModal from "./index";
import SurgicalCaseService from "../../../../services/surgicalCaseService";
import PatientService from "../../../../services/patientService";
import HospitalService from "../../../../services/hospitalService";
import DepartmentService from "../../../../services/departmentService";
import MedicalSchemeService from "../../../../services/medicalSchemeService";
import UserService from "../../../../services/userService";
import TitleService from "../../../../services/titleService";
import type { Patient } from "../../../../types/patient";

vi.mock("../../../../services/surgicalCaseService", () => ({
  default: {
    getCaseById: vi.fn(),
    createCase: vi.fn(),
    updateCase: vi.fn(),
    deleteCase: vi.fn(),
    cancelCase: vi.fn(),
    uploadRequestFile: vi.fn(),
    deleteRequestFile: vi.fn(),
    downloadRequestFile: vi.fn(),
    downloadRequestFileBlob: vi.fn(),
  },
}));
vi.mock("../../../../services/patientService", () => ({
  default: {
    getPatients: vi.fn().mockResolvedValue([]),
    createPatient: vi.fn(),
    updatePatient: vi.fn(),
  },
}));
vi.mock("../../../../services/hospitalService", () => ({
  default: { getHospitals: vi.fn().mockResolvedValue([]) },
}));
vi.mock("../../../../services/departmentService", () => ({
  default: { getDepartments: vi.fn().mockResolvedValue([]), createDepartment: vi.fn() },
}));
vi.mock("../../../../services/medicalSchemeService", () => ({
  default: { getSchemes: vi.fn().mockResolvedValue([]), createScheme: vi.fn() },
}));
vi.mock("../../../../services/userService", () => ({
  default: { getUsers: vi.fn().mockResolvedValue([]) },
}));
vi.mock("../../../../services/titleService", () => ({
  default: { getTitles: vi.fn().mockResolvedValue([]), createTitle: vi.fn() },
}));

const mockPatient = { id: 1, name: "Somchai", ln: "Deejai", hn: "HN001" } as Patient;

const renderModal = (props: Partial<React.ComponentProps<typeof SurgicalCaseFormModal>> = {}) =>
  render(
    <AntdApp>
      <SurgicalCaseFormModal
        open
        editingId={null}
        onCancel={vi.fn()}
        onSuccess={vi.fn()}
        {...props}
      />
    </AntdApp>,
  );

beforeEach(() => {
  vi.clearAllMocks();
  (HospitalService.getHospitals as ReturnType<typeof vi.fn>).mockResolvedValue([
    { id: 1, name: "General Hospital" },
  ]);
  (DepartmentService.getDepartments as ReturnType<typeof vi.fn>).mockResolvedValue([]);
  (MedicalSchemeService.getSchemes as ReturnType<typeof vi.fn>).mockResolvedValue([]);
  (UserService.getUsers as ReturnType<typeof vi.fn>).mockResolvedValue([]);
  (TitleService.getTitles as ReturnType<typeof vi.fn>).mockResolvedValue([]);
  (PatientService.getPatients as ReturnType<typeof vi.fn>).mockResolvedValue([mockPatient]);
});

describe("SurgicalCaseFormModal", () => {
  it("renders the registration form", async () => {
    renderModal();
    expect(await screen.findByText("Register New Specimen")).toBeInTheDocument();
    expect(screen.getByLabelText("HN")).toBeInTheDocument();
  });

  it("submits a new case with the selected patient, hospital, and HN", async () => {
    (SurgicalCaseService.createCase as ReturnType<typeof vi.fn>).mockResolvedValue({
      id: 99,
      accession_no: "S26-00099",
    });
    renderModal();
    await screen.findByText("Register New Specimen");

    fireEvent.mouseDown(screen.getByText("Search patient..."));
    const patientSearchInput = screen
      .getByText("Search patient...")
      .closest(".ant-select")
      ?.querySelector('input[role="combobox"]');
    expect(patientSearchInput).toBeTruthy();
    fireEvent.change(patientSearchInput as Element, { target: { value: "Somchai" } });
    await waitFor(() => expect(PatientService.getPatients).toHaveBeenCalledWith("Somchai"), {
      timeout: 2000,
    });
    fireEvent.click(await screen.findByText("Somchai Deejai"));

    fireEvent.mouseDown(screen.getByText("Select Hospital"));
    fireEvent.click(await screen.findByText("General Hospital"));

    fireEvent.change(screen.getByLabelText("HN"), { target: { value: "HN001" } });

    fireEvent.click(screen.getByRole("button", { name: "Save & Close" }));

    await waitFor(() => expect(SurgicalCaseService.createCase).toHaveBeenCalled());
    const [payload] = (SurgicalCaseService.createCase as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(payload).toEqual(
      expect.objectContaining({ patient_id: 1, hospital_id: 1, hn: "HN001" }),
    );
  });

  describe("editing a case whose clinical diagnosis was saved as HTML by gross/pathologist", () => {
    const html = "<p>Breast mass</p><p>R/O <strong>CA</strong></p>";

    beforeEach(() => {
      (SurgicalCaseService.getCaseById as ReturnType<typeof vi.fn>).mockResolvedValue({
        id: 7,
        accession_no: "S26-00007",
        patient: mockPatient,
        patient_id: 1,
        hospital_id: 1,
        hn: "HN001",
        clinical_diagnosis: html,
      });
      (SurgicalCaseService.updateCase as ReturnType<typeof vi.fn>).mockResolvedValue({ id: 7 });
    });

    const clinicalField = () =>
      screen.getByLabelText("Clinical History / Diagnosis") as HTMLTextAreaElement;

    // Save Changes shares `loading` with the case load, and antd Button only
    // drops its loading state one passive effect after the form is filled —
    // so the field can already show the text while a click on the button is
    // still swallowed. That flaked on a loaded CI runner (PR #368: updateCase
    // never called). Wait for the button to be clickable first.
    const clickSaveChanges = async () => {
      const btn = await screen.findByRole("button", { name: /Save Changes/ });
      await waitFor(() => expect(btn).not.toHaveClass("ant-btn-loading"));
      fireEvent.click(btn);
    };

    it("shows the text without HTML tags", async () => {
      renderModal({ editingId: 7 });
      await waitFor(() => expect(clinicalField().value).toBe("Breast mass\nR/O CA"));
    });

    it("saves the original HTML when the field wasn't edited", async () => {
      renderModal({ editingId: 7 });
      await waitFor(() => expect(clinicalField().value).toBe("Breast mass\nR/O CA"));

      await clickSaveChanges();

      await waitFor(() => expect(SurgicalCaseService.updateCase).toHaveBeenCalled());
      const [, payload] = (SurgicalCaseService.updateCase as ReturnType<typeof vi.fn>).mock.calls[0];
      expect(payload.clinical_diagnosis).toBe(html);
    });

    it("leaves the case's place in the workflow alone", async () => {
      // It used to send is_reported etc. as false, un-reporting a signed case.
      (SurgicalCaseService.getCaseById as ReturnType<typeof vi.fn>).mockResolvedValue({
        id: 7, patient: mockPatient, patient_id: 1, hospital_id: 1, hn: "HN001",
        clinical_diagnosis: html, status: "signed out", registrar_id: 3,
        is_grossed: true, is_processed: true, is_slide_prepped: true, is_reported: true,
      });
      renderModal({ editingId: 7 });
      await waitFor(() => expect(clinicalField().value).toBe("Breast mass\nR/O CA"));

      await clickSaveChanges();

      await waitFor(() => expect(SurgicalCaseService.updateCase).toHaveBeenCalled());
      const [, payload] = (SurgicalCaseService.updateCase as ReturnType<typeof vi.fn>).mock.calls[0];
      const sent = JSON.parse(JSON.stringify(payload));
      for (const key of [
        "status", "registrar_id", "is_grossed", "is_processed", "is_slide_prepped", "is_reported",
      ]) {
        expect(sent).not.toHaveProperty(key);
      }
      expect(sent.hn).toBe("HN001");
    });

    it("saves edited text as paragraphs", async () => {
      renderModal({ editingId: 7 });
      await waitFor(() => expect(clinicalField().value).toBe("Breast mass\nR/O CA"));

      fireEvent.change(clinicalField(), { target: { value: "Breast mass, left\nR/O CA" } });
      await clickSaveChanges();

      await waitFor(() => expect(SurgicalCaseService.updateCase).toHaveBeenCalled());
      const [, payload] = (SurgicalCaseService.updateCase as ReturnType<typeof vi.fn>).mock.calls[0];
      expect(payload.clinical_diagnosis).toBe("<p>Breast mass, left</p><p>R/O CA</p>");
    });
  });

  describe("one case after another in the same form", () => {
    const getCase = SurgicalCaseService.getCaseById as ReturnType<typeof vi.fn>;
    const caseOf = (id: number) => ({
      id,
      accession_no: `S26-0000${id}`,
      patient: { id, name: `Patient${id}`, ln: "Test" },
      patient_id: id,
      hospital_id: 1,
      hn: `HN-${id}`,
      request_files: [{ id: id * 10, file_name: `request-${id}.pdf`, file_path: "x" }],
    });
    const hn = () => screen.getByLabelText("HN") as HTMLInputElement;
    const deferred = () => {
      let resolve!: (v: unknown) => void;
      let reject!: (e: unknown) => void;
      const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
      return { promise, resolve, reject };
    };
    const modal = (props: Partial<React.ComponentProps<typeof SurgicalCaseFormModal>>) => (
      <AntdApp>
        <SurgicalCaseFormModal open editingId={null} onCancel={vi.fn()} onSuccess={vi.fn()} {...props} />
      </AntdApp>
    );

    it("does not bring a file chosen for the last case into the next one", async () => {
      const view = render(modal({}));
      await screen.findByText("Register New Specimen");
      const file = new File(["x"], "patient-a.pdf", { type: "application/pdf" });
      fireEvent.change(document.querySelector('input[type="file"]') as Element, {
        target: { files: [file] },
      });
      expect(await screen.findByText("patient-a.pdf")).toBeInTheDocument();
      fireEvent.change(hn(), { target: { value: "HN-A" } });

      view.rerender(modal({ open: false }));
      view.rerender(modal({ open: true }));

      await waitFor(() => expect(screen.queryByText("patient-a.pdf")).not.toBeInTheDocument());
      expect(hn().value).toBe("");
    });

    it("ignores the first case when its answer comes after the second is opened", async () => {
      const slow = deferred();
      getCase.mockImplementation((id: number) => (id === 7 ? slow.promise : Promise.resolve(caseOf(id))));
      const view = render(modal({ editingId: 7 }));
      view.rerender(modal({ editingId: 8 }));
      await waitFor(() => expect(hn().value).toBe("HN-8"));

      await act(async () => slow.resolve(caseOf(7)));

      expect(hn().value).toBe("HN-8");
      expect(screen.getByText("request-8.pdf")).toBeInTheDocument();
      expect(screen.queryByText("request-7.pdf")).not.toBeInTheDocument();
    });

    it("closes when the case can't be loaded, with nothing of the last one left", async () => {
      getCase.mockResolvedValueOnce(caseOf(7));
      const onCancel = vi.fn();
      const view = render(modal({ editingId: 7, onCancel }));
      await waitFor(() => expect(hn().value).toBe("HN-7"));

      getCase.mockRejectedValueOnce(new Error("offline"));
      view.rerender(modal({ editingId: 8, onCancel }));

      await waitFor(() => expect(onCancel).toHaveBeenCalled());
      expect(hn().value).toBe("");
      expect(SurgicalCaseService.updateCase).not.toHaveBeenCalled();
    });

    it("does not let the patient of a registered case be changed", async () => {
      getCase.mockResolvedValue(caseOf(7));
      render(modal({ editingId: 7 }));
      await waitFor(() => expect(hn().value).toBe("HN-7"));

      expect(document.getElementById("patient_id")).toBeDisabled();
    });
  });
});
