import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import CriticalNotificationSection from "./index";
import CriticalNotificationService, {
  CriticalNotificationRecord,
} from "../../services/criticalNotificationService";
import NotificationChannelService, {
  NotificationChannel,
} from "../../services/notificationChannelService";

vi.mock("../../services/criticalNotificationService", () => ({
  default: {
    getByCaseId: vi.fn(),
    create: vi.fn(),
  },
}));
vi.mock("../../services/notificationChannelService", () => ({
  default: {
    getChannels: vi.fn(),
  },
}));

const mockGetByCaseId = CriticalNotificationService.getByCaseId as ReturnType<typeof vi.fn>;
const mockCreate = CriticalNotificationService.create as ReturnType<typeof vi.fn>;
const mockGetChannels = NotificationChannelService.getChannels as ReturnType<typeof vi.fn>;

const emptyList = { total: 0, items: [] };

const makeRecord = (overrides: Partial<CriticalNotificationRecord> = {}): CriticalNotificationRecord => ({
  id: 1,
  case_id: 10,
  case_type: "SURGICAL",
  notification_type: "malignancy",
  notified_at: "2026-01-01T10:00:00.000Z",
  recipient_name: "Dr. Smith",
  created_at: "2026-01-01T10:00:00.000Z",
  ...overrides,
});

const makeChannel = (overrides: Partial<NotificationChannel> = {}): NotificationChannel => ({
  id: 1,
  platform: "line",
  name: "LINE OA",
  credentials: {},
  is_active: true,
  created_at: "2026-01-01T00:00:00.000Z",
  ...overrides,
});

describe("CriticalNotificationSection", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetByCaseId.mockResolvedValue(emptyList);
    mockGetChannels.mockResolvedValue([]);
  });

  it("renders the section header", async () => {
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() => expect(mockGetByCaseId).toHaveBeenCalled());
    expect(screen.getByText("Critical & Malignancy Notifications")).toBeInTheDocument();
  });

  it("calls getByCaseId with correct caseId and caseType on mount", async () => {
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() =>
      expect(mockGetByCaseId).toHaveBeenCalledWith(10, "SURGICAL"),
    );
  });

  it("does not call getByCaseId when caseId is 0", async () => {
    render(<CriticalNotificationSection caseId={0} caseType="SURGICAL" />);
    await waitFor(() => expect(mockGetChannels).toHaveBeenCalled());
    expect(mockGetByCaseId).not.toHaveBeenCalled();
  });

  it("shows Add Notification Record button after loading", async () => {
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Add Notification Record/i })).toBeInTheDocument(),
    );
  });

  it("shows form when Add Notification Record button is clicked", async () => {
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Add Notification Record/i })).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /Add Notification Record/i }));
    expect(screen.getByText("Type")).toBeInTheDocument();
    expect(screen.getByText("Notified Date/Time")).toBeInTheDocument();
  });

  it("hides form and resets when Cancel is clicked", async () => {
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Add Notification Record/i })).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /Add Notification Record/i }));
    fireEvent.click(screen.getByRole("button", { name: /Cancel/i }));
    expect(screen.queryByText("Type")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add Notification Record/i })).toBeInTheDocument();
  });

  it("renders existing records in the table", async () => {
    mockGetByCaseId.mockResolvedValue({ total: 1, items: [makeRecord()] });
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() => expect(screen.getByText("Dr. Smith")).toBeInTheDocument());
    expect(screen.getByText("Malignancy")).toBeInTheDocument();
  });

  it("shows notified_by full_name in table", async () => {
    const record = makeRecord({
      notified_by: { id: 5, full_name: "Dr. Jones", username: "drjones" },
    });
    mockGetByCaseId.mockResolvedValue({ total: 1, items: [record] });
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() => expect(screen.getByText("Dr. Jones")).toBeInTheDocument());
  });

  it("falls back to username when full_name is missing", async () => {
    const record = makeRecord({
      notified_by: { id: 5, full_name: undefined, username: "drjones" },
    });
    mockGetByCaseId.mockResolvedValue({ total: 1, items: [record] });
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() => expect(screen.getByText("drjones")).toBeInTheDocument());
  });

  it("hides channel field when no active channels", async () => {
    mockGetChannels.mockResolvedValue([]);
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Add Notification Record/i })).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /Add Notification Record/i }));
    expect(
      screen.queryByText("Notify via Channels (Notification Channels)"),
    ).not.toBeInTheDocument();
  });

  it("shows channel field when active channels exist", async () => {
    mockGetChannels.mockResolvedValue([makeChannel()]);
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Add Notification Record/i })).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /Add Notification Record/i }));
    await waitFor(() =>
      expect(
        screen.getByText("Notify via Channels (Notification Channels)"),
      ).toBeInTheDocument(),
    );
  });

  it("handles getByCaseId error silently (no crash)", async () => {
    mockGetByCaseId.mockRejectedValue(new Error("Network error"));
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Add Notification Record/i })).toBeInTheDocument(),
    );
  });

  it("shows note column with em dash when note is empty", async () => {
    mockGetByCaseId.mockResolvedValue({ total: 1, items: [makeRecord({ note: undefined })] });
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() => expect(screen.getByText("Dr. Smith")).toBeInTheDocument());
    // Multiple "—" are expected (note column + notified_by column when user absent)
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
  });

  it("appends recipient_role in parentheses when present", async () => {
    const record = makeRecord({ recipient_name: "Dr. Smith", recipient_role: "แพทย์" });
    mockGetByCaseId.mockResolvedValue({ total: 1, items: [record] });
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
    await waitFor(() =>
      expect(screen.getByText("Dr. Smith (แพทย์)")).toBeInTheDocument(),
    );
  });

  describe("after saving", () => {
    const saveRecord = async () => {
      mockGetChannels.mockResolvedValue([makeChannel()]);
      render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);
      fireEvent.click(await screen.findByRole("button", { name: /Add Notification Record/i }));
      fireEvent.mouseDown(screen.getByRole("combobox", { name: "Type" }));
      fireEvent.click(await screen.findByTitle("Critical Value"));
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(mockCreate).toHaveBeenCalled());
    };

    it("names the channels the message did not reach instead of reporting success", async () => {
      mockCreate.mockResolvedValue(
        makeRecord({ notified_channel_names: null, failed_channel_names: ["Doctors (LINE)"] }),
      );
      await saveRecord();

      expect(await screen.findByText(/NOT sent to: Doctors \(LINE\)/)).toBeInTheDocument();
      expect(screen.queryByText("Notification saved successfully")).not.toBeInTheDocument();
    });

    it("reports success when every channel was reached", async () => {
      mockCreate.mockResolvedValue(
        makeRecord({ notified_channel_names: ["Doctors (LINE)"], failed_channel_names: null }),
      );
      await saveRecord();

      expect(await screen.findByText("Notification saved successfully")).toBeInTheDocument();
    });
  });

  it("keeps a failed send visible on the case's records", async () => {
    mockGetByCaseId.mockResolvedValue({
      total: 1,
      items: [makeRecord({ failed_channel_names: ["Doctors (LINE)"] })],
    });
    render(<CriticalNotificationSection caseId={10} caseType="SURGICAL" />);

    expect(await screen.findByText("Not Sent To")).toBeInTheDocument();
    expect(screen.getByText("Doctors (LINE)")).toBeInTheDocument();
  });
});
