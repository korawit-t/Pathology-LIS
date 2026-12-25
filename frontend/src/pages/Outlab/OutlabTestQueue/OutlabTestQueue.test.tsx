import { render, screen, within, fireEvent } from "@testing-library/react";
import OutlabTestQueuePage from "./index";
import GyneCytologyCaseService from "../../../services/gyneCytoCaseService";

vi.mock("../../../services/gyneCytoCaseService", () => ({
  default: { getAll: vi.fn(), uploadOutlabTestResult: vi.fn(), downloadOutlabTestResult: vi.fn() },
}));
vi.mock("../../../services/userService", () => ({ default: {} }));
vi.mock("../../../components/ReportPreviewModal", () => ({ default: () => null }));
vi.mock("../../../components/Layout/PageContainer", () => ({
  default: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));
vi.mock("../../../components/PdfPageSelector/usePdfPageSelector", () => ({
  usePdfPageSelector: () => ({ pageCount: 0 }),
}));
const { auth } = vi.hoisted(() => ({ auth: { roles: [] as string[] } }));
vi.mock("../../../hooks/useAuth", () => ({ useAuth: () => ({ user: { id: 1, roles: auth.roles } }) }));

const row = (id: number, approved: string | null) => ({
  id,
  accession_no: `C26-0000${id}`,
  hn: `HN${id}`,
  registered_at: "2026-12-01T09:00:00",
  out_lab_result_uploaded_at: "2026-12-05T09:00:00",
  outlab_result_approved_at: approved,
});

const openUploaded = async (roles: string[]) => {
  auth.roles = roles;
  (GyneCytologyCaseService.getAll as ReturnType<typeof vi.fn>).mockImplementation(
    async ({ has_out_lab_result }: { has_out_lab_result: boolean }) =>
      has_out_lab_result
        ? { items: [row(1, "2026-12-06T09:00:00"), row(2, null)], total: 2 }
        : { items: [], total: 0 },
  );
  render(<OutlabTestQueuePage />);
  fireEvent.click(screen.getByText("Uploaded"));
  // By text: a role query over two whole tables takes seconds in jsdom.
  const button = async (accession: string) =>
    within((await screen.findByText(accession)).closest("tr")!).getByText("Re-upload").closest("button")!;
  return { approved: await button("C26-00001"), waiting: await button("C26-00002") };
};

describe("OutlabTestQueue Re-upload", () => {
  it.each([["cytotechnologist"], ["lab_manager"], ["register"]])(
    "is off for a %s once the result is approved",
    async (role) => {
      const { approved, waiting } = await openUploaded([role]);
      expect(approved).toBeDisabled();
      expect(waiting).toBeEnabled();
    },
  );

  it.each([["pathologist"], ["senior_pathologist"], ["admin"]])(
    "stays on for a %s",
    async (role) => {
      const { approved, waiting } = await openUploaded([role]);
      expect(approved).toBeEnabled();
      expect(waiting).toBeEnabled();
    },
  );
});
