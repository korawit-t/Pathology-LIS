import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import PendingMigrationsAlert from "./PendingMigrationsAlert";
import VersionService from "../../services/versionService";

vi.mock("../../services/versionService", () => ({ default: { getDatabaseStatus: vi.fn() } }));

const answer = (pending_migrations: string[]) =>
  vi.mocked(VersionService.getDatabaseStatus).mockResolvedValue({ pending_migrations });

beforeEach(() => {
  vi.resetAllMocks();
});

describe("PendingMigrationsAlert", () => {
  it("tells an admin what is missing and what to run", async () => {
    answer(["9c41e7b05da2 add failed_channel_names", "df36c9ff35f5 freeze case fields"]);
    render(<PendingMigrationsAlert isAdmin />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("ขาด migration 2 รายการ");
    expect(alert).toHaveTextContent("alembic upgrade head");
    expect(alert).toHaveTextContent("df36c9ff35f5 freeze case fields");
  });

  it("shows nothing when the database is up to date", async () => {
    answer([]);
    render(<PendingMigrationsAlert isAdmin />);
    await waitFor(() => expect(VersionService.getDatabaseStatus).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows nothing when it can't be checked", async () => {
    vi.mocked(VersionService.getDatabaseStatus).mockRejectedValue(new Error("404"));
    render(<PendingMigrationsAlert isAdmin />);
    await waitFor(() => expect(VersionService.getDatabaseStatus).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("doesn't ask the admin-only endpoint for anyone else", () => {
    render(<PendingMigrationsAlert isAdmin={false} />);
    expect(VersionService.getDatabaseStatus).not.toHaveBeenCalled();
  });
});
