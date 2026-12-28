import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import HospitalBillingPage from "./HospitalBillingPage";
import SurgicalCaseService from "../../../services/surgicalCaseService";

vi.mock("../../../contexts/ThemeContext", () => ({
  useTheme: () => ({ isDarkMode: false }),
}));
vi.mock("../../../services/surgicalCaseService", () => ({
  default: { getHospitalBillingSummary: vi.fn(), downloadHospitalBillingSummaryPdf: vi.fn() },
}));
vi.mock("../../../services/hospitalService", () => ({
  default: { getHospitals: vi.fn().mockResolvedValue([]) },
}));

const pickDays = async (first: string, last: string) => {
  const [from, to] = Array.from(document.querySelectorAll<HTMLInputElement>(".ant-picker input"));
  fireEvent.mouseDown(from);
  fireEvent.click(from);
  const cell = async (day: string) =>
    waitFor(() => {
      const found = document.querySelector(`.ant-picker-cell-in-view[title="${day}"]`);
      expect(found).not.toBeNull();
      return found!;
    });
  fireEvent.change(from, { target: { value: first } });
  fireEvent.click(await cell(first));
  fireEvent.change(to, { target: { value: last } });
  fireEvent.click(await cell(last));
};

it("asks for whole days, the last one included", async () => {
  vi.mocked(SurgicalCaseService.getHospitalBillingSummary).mockResolvedValue({
    items: [], total_cases: 0, all_cases_grand_total: 0,
  } as never);
  render(<HospitalBillingPage />);

  await pickDays("2026-12-03", "2026-12-09");
  fireEvent.click(screen.getByRole("button", { name: /search|calculate|view/i }));

  await waitFor(() =>
    expect(SurgicalCaseService.getHospitalBillingSummary).toHaveBeenCalledWith(
      "2026-12-03T00:00:00", "2026-12-09T23:59:59", undefined,
    ),
  );
});
