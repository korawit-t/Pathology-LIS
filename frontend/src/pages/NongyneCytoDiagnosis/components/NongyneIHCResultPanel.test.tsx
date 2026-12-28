import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { Form } from "antd";
import type { FormInstance } from "antd";
import NongyneIHCResultPanel from "./NongyneIHCResultPanel";
import { IHCService } from "../../../services/ihcService";
import NongyneStainService from "../../../services/nongyneStainService";

vi.mock("../../../services/ihcService", () => ({
  IHCService: { getNongynePanel: vi.fn(), upsertNongyneResult: vi.fn() },
}));
vi.mock("../../../services/nongyneStainService", () => ({
  default: { getByCaseId: vi.fn() },
}));
vi.mock("../../../services/userService", () => ({
  default: { updateMyPreferences: vi.fn() },
}));
vi.mock("../../../hooks/useAuth", () => ({
  useAuth: () => ({ user: { preferences: {} }, updateUser: vi.fn() }),
}));
// Covered in NongyneStainOrderPage.test.tsx; here only whether it opens and
// what it is handed.
vi.mock("./NongyneStainOrderPage", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./NongyneStainOrderPage")>();
  return {
    ...actual,
    default: ({ open, caseInfo, onClose }: { open: boolean; caseInfo?: { accession_no?: string }; onClose: () => void }) =>
      open ? (
        <div data-testid="mock-stain-order-page">
          {caseInfo?.accession_no}
          <button onClick={onClose}>close-order-page</button>
        </div>
      ) : null,
  };
});

const mockGetPanel = IHCService.getNongynePanel as ReturnType<typeof vi.fn>;
const mockGetByCaseId = NongyneStainService.getByCaseId as ReturnType<typeof vi.fn>;

const mockUpsert = IHCService.upsertNongyneResult as ReturnType<typeof vi.fn>;

let formRef: FormInstance;
const Harness = ({ isLocked }: { isLocked: boolean }) => {
  const [form] = Form.useForm();
  formRef = form;
  return (
    <Form form={form}>
      <NongyneIHCResultPanel caseId={7} isLocked={isLocked} caseInfo={{ accession_no: "N26-00123" }} />
    </Form>
  );
};
const renderPanel = (isLocked = false) => render(<Harness isLocked={isLocked} />);

beforeEach(() => {
  vi.clearAllMocks();
  mockGetPanel.mockResolvedValue([
    { ap_test_id: 2, marker_name: "CK7", options: [], result: null },
  ]);
  mockGetByCaseId.mockResolvedValue([
    { id: 1, slide_no: 1, status: "stained", test: { id: 1, name: "Pap", category: "Cytology" } },
    { id: 2, slide_no: 2, status: "pending", test: { id: 2, name: "CK7", category: "IHC" } },
    { id: 3, slide_no: 3, status: "pending", test: { id: 3, name: "PAS", category: "Special Stain" } },
    { id: 4, slide_no: 4, status: "stained", test: { id: 4, name: "GMS", category: "Histochem" } },
  ]);
});

describe("NongyneIHCResultPanel", () => {
  it("opens the Stain Orders page with the case, and refetches when it closes", async () => {
    renderPanel();
    fireEvent.click(await screen.findByText("Order IHC / Stain"));
    expect(screen.getByTestId("mock-stain-order-page")).toHaveTextContent("N26-00123");

    fireEvent.click(screen.getByText("close-order-page"));
    expect(screen.queryByTestId("mock-stain-order-page")).not.toBeInTheDocument();
    await waitFor(() => expect(mockGetPanel).toHaveBeenCalledTimes(2));
  });

  it("lists the special stains on order under the header", async () => {
    renderPanel();
    expect(await screen.findByText("Special Stain:")).toBeInTheDocument();
    expect(screen.getByText("PAS")).toBeInTheDocument();
    expect(screen.getByText("GMS")).toBeInTheDocument();
    expect(screen.queryByText("Pap")).not.toBeInTheDocument();
  });

  it("hides ordering once the report is locked", async () => {
    renderPanel(true);
    await screen.findByText("CK7");
    expect(screen.queryByText("Order IHC / Stain")).not.toBeInTheDocument();
    // The summary stays: it's a read-only record of what was ordered
    expect(await screen.findByText("PAS")).toBeInTheDocument();
  });

  it("drops the number when the result becomes one that takes none", async () => {
    const options = [
      { id: 1, ap_test_id: 2, option_label: "Positive", option_value: "positive", display_order: 0, has_numeric: "%", numeric_unit: "%" },
      { id: 2, ap_test_id: 2, option_label: "Negative", option_value: "negative", display_order: 1 },
    ];
    const result = { id: 1, case_id: 7, ap_test_id: 2, selected_option: "positive", numeric_value: 90, note: null, updated_at: "" };
    mockGetPanel.mockResolvedValue([{ ap_test_id: 2, marker_name: "CK7", options, result }]);
    // An older server keeps the number; the text must still leave it out.
    mockUpsert.mockResolvedValue({ ...result, selected_option: "negative" });
    renderPanel();
    fireEvent.click(await screen.findByText("Negative"));
    await waitFor(() =>
      expect(mockUpsert).toHaveBeenCalledWith(
        expect.objectContaining({ selected_option: "negative", numeric_value: null }),
      ),
    );
    await waitFor(() => expect(screen.queryByRole("spinbutton")).not.toBeInTheDocument());
    fireEvent.click(screen.getByText("Insert → Diagnosis"));
    expect(formRef.getFieldValue("diagnosis")).toContain("CK7: Negative</li>");
  });
});
