import { render, screen } from "@testing-library/react";
import StainingRunDetails from "./StainingRunDetails";
import SurgicalStainRunService from "../../../services/surgicalStainRunService";

vi.mock("../../../services/surgicalStainRunService", () => ({
  default: { getRunDetail: vi.fn(), updateRunStatus: vi.fn() },
}));

// The shape of GET /stain-runs/{id} (StainingRunWithStainsResponse).
const run = {
  run_info: {
    id: 7,
    run_no: "RUN-20261226-001",
    status: "running",
    started_at: "2026-12-26T09:00:00",
    completed_at: null,
    operator: { id: 3, full_name: "Somsri Jaidee", username: "somsri" },
    details: [
      {
        id: 70,
        stain_id: 700,
        stain_order: {
          id: 700,
          accession_no: "S26-00042",
          block_code: "B3",
          slide_no: 1,
          status: "pending",
          is_printed: false,
          test: { id: 1, name: "H&E", category: "ROUTINE" },
          block: { id: 5, block_no: 3, block_code: "B3", accession_no: "S26-00042", status: "sectioned" },
        },
      },
    ],
  },
  stains: [],
};

it("shows each slide's accession number, block and test", async () => {
  (SurgicalStainRunService.getRunDetail as ReturnType<typeof vi.fn>).mockResolvedValue(run);

  render(<StainingRunDetails runId={7} onBack={vi.fn()} />);

  expect(await screen.findByText("S26-00042")).toBeInTheDocument();
  expect(screen.getByText("B3")).toBeInTheDocument();
  expect(screen.getByText("H&E")).toBeInTheDocument();
  expect(screen.getByText("Somsri Jaidee", { exact: false })).toBeInTheDocument();
});
