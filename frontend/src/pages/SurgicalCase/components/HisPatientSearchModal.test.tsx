import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import HisPatientSearchModal from "./HisPatientSearchModal";
import HisService from "../../../services/hisService";
import type { HisInfo } from "../../../services/hisService";
import { resetHisInfoCache } from "../../../hooks/useHisInfo";

vi.mock("../../../services/hisService", () => ({
  default: { getInfo: vi.fn(), searchPatients: vi.fn(), getInboxStatus: vi.fn() },
}));

const mockGetInfo = vi.mocked(HisService.getInfo);

const ssb: HisInfo = {
  configured: true,
  his_type: "custom",
  display_name: "SSB",
  features: { patient_search: true, appointments: false, visits_today: false, admission: false },
};

const fileHis: HisInfo = {
  configured: true,
  his_type: "file",
  display_name: "HIS",
  features: { patient_search: true, appointments: false, visits_today: false, admission: false },
};

beforeEach(() => {
  vi.clearAllMocks();
  resetHisInfoCache();
});

describe("HisPatientSearchModal", () => {
  it("names the HIS it is searching in the title and empty state", async () => {
    mockGetInfo.mockResolvedValue(ssb);
    render(<HisPatientSearchModal open onCancel={() => {}} onSelect={() => {}} />);

    expect(await screen.findByText("ค้นหาข้อมูลผู้ป่วยจากระบบ SSB")).toBeInTheDocument();
    expect(screen.getByText("กรุณากดค้นหาเพื่อดึงข้อมูลจาก SSB")).toBeInTheDocument();
  });

  it("says which HIS had no results", async () => {
    mockGetInfo.mockResolvedValue(ssb);
    vi.mocked(HisService.searchPatients).mockResolvedValue([]);
    render(<HisPatientSearchModal open onCancel={() => {}} onSelect={() => {}} />);
    await screen.findByText("ค้นหาข้อมูลผู้ป่วยจากระบบ SSB");

    fireEvent.click(screen.getByText("ค้นหา").closest("button")!);

    await waitFor(() => expect(HisService.searchPatients).toHaveBeenCalled());
    expect((await screen.findAllByText("ไม่พบข้อมูลในระบบ SSB")).length).toBeGreaterThan(0);
  });

  describe("a HIS that sends files", () => {
    it("shows when the newest order file came in", async () => {
      mockGetInfo.mockResolvedValue(fileHis);
      vi.mocked(HisService.getInboxStatus).mockResolvedValue({
        last_file_at: "2026-12-19T10:42:00",
        last_scan_at: "2026-12-19T10:43:00",
        last_scan_error: null,
      });
      render(<HisPatientSearchModal open onCancel={() => {}} onSelect={() => {}} />);

      expect(await screen.findByText("ไฟล์ล่าสุดจาก HIS: 19/12/2026 10:42")).toBeInTheDocument();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("warns when the folder can't be read", async () => {
      mockGetInfo.mockResolvedValue(fileHis);
      vi.mocked(HisService.getInboxStatus).mockResolvedValue({
        last_file_at: null,
        last_scan_at: "2026-12-19T10:43:00",
        last_scan_error: "อ่านโฟลเดอร์ไฟล์จาก HIS ไม่ได้ (/his_inbox: No such file or directory)",
      });
      render(<HisPatientSearchModal open onCancel={() => {}} onSelect={() => {}} />);

      expect(
        await screen.findByText("ตอนนี้อ่านไฟล์จาก HIS ไม่ได้ ผลค้นหาอาจไม่ครบ กรุณาแจ้งผู้ดูแลระบบ"),
      ).toBeInTheDocument();
      expect(screen.getByText(/No such file or directory/)).toBeInTheDocument();
      expect(screen.getByText("ยังไม่ได้รับไฟล์จาก HIS")).toBeInTheDocument();
    });

    it("is not asked about on a HIS with a database", async () => {
      mockGetInfo.mockResolvedValue(ssb);
      render(<HisPatientSearchModal open onCancel={() => {}} onSelect={() => {}} />);
      await screen.findByText("ค้นหาข้อมูลผู้ป่วยจากระบบ SSB");

      expect(HisService.getInboxStatus).not.toHaveBeenCalled();
    });
  });
});
