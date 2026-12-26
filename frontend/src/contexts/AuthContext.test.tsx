import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import axios from "axios";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "./AuthContext";
import { useAuth } from "../hooks/useAuth";
import AuthService from "../services/authService";
import SystemSettingService from "../services/systemSettingService";
import api from "../services/httpClient";
import { pageUser, setPageUser } from "../services/authSession";

vi.mock("../services/authService");
vi.mock("../services/systemSettingService");
// AuthContext calls axios directly for the cookie-only refresh, and imports the
// shared client for everything else. Both need stubbing or the provider cannot
// mount at all.
vi.mock("axios", () => ({
  default: {
    post: vi.fn().mockResolvedValue({ data: {} }),
    create: () => ({
      interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
      get: vi.fn(),
      post: vi.fn().mockResolvedValue({ data: {} }),
    }),
  },
}));
vi.mock("../services/httpClient", () => ({
  default: {
    post: vi.fn().mockResolvedValue({ data: {} }),
    get: vi.fn().mockResolvedValue({ data: {} }),
  },
  API_BASE_URL: "http://test",
}));

const mockedStatus = AuthService.getMfaStatus as unknown as ReturnType<typeof vi.fn>;

const Probe = () => {
  const { user, logout } = useAuth();
  return (
    <div>
      <button onClick={logout}>log out</button>
      <span data-testid="username">{user?.username ?? "nobody"}</span>
      <span data-testid="overdue">{String(user?.mfa_setup_required)}</span>
      <span data-testid="days">{String(user?.mfa_setup_due_in_days)}</span>
    </div>
  );
};

const renderProvider = () =>
  render(
    <MemoryRouter>
      <AuthProvider>
        <Probe />
      </AuthProvider>
    </MemoryRouter>,
  );

describe("AuthContext — enrolment status is not persisted", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    (SystemSettingService.getPublicSettings as unknown as ReturnType<typeof vi.fn>)
      .mockResolvedValue({ idle_timeout_minutes: 10, idle_warning_minutes: 1 });
    mockedStatus.mockResolvedValue({ data: { setup_overdue: false, setup_due_in_days: null } });
  });

  it("keeps the policy flags out of localStorage", async () => {
    // They are server-owned policy state. Cached here they go stale the moment
    // an administrator changes the policy, and a gate that reads them from
    // localStorage is one the user can edit.
    localStorage.setItem(
      "user",
      JSON.stringify({ id: 1, username: "alice", mfa_setup_required: false }),
    );
    localStorage.setItem("roles", JSON.stringify(["admin"]));
    mockedStatus.mockResolvedValue({ data: { setup_overdue: true, setup_due_in_days: 0 } });

    renderProvider();

    // The stored false must not win over the server's true.
    await waitFor(() => expect(screen.getByTestId("overdue")).toHaveTextContent("true"));
  });

  it("re-reads the status from the server on reload", async () => {
    localStorage.setItem("user", JSON.stringify({ id: 1, username: "alice" }));
    localStorage.setItem("roles", JSON.stringify(["admin"]));
    mockedStatus.mockResolvedValue({ data: { setup_overdue: false, setup_due_in_days: 3 } });

    renderProvider();

    await waitFor(() => expect(screen.getByTestId("days")).toHaveTextContent("3"));
    expect(mockedStatus).toHaveBeenCalled();
  });

  it("does not engage the gate when the status cannot be fetched", async () => {
    // The redirect is a nudge; the server refuses the actions that matter
    // regardless. Failing closed here would lock people out over a blip.
    localStorage.setItem("user", JSON.stringify({ id: 1, username: "alice" }));
    localStorage.setItem("roles", JSON.stringify(["admin"]));
    mockedStatus.mockRejectedValue(new Error("offline"));

    renderProvider();

    await waitFor(() =>
      expect(screen.getByTestId("overdue")).toHaveTextContent("undefined"),
    );
  });
});

describe("AuthContext — idle sessions", () => {
  const MINUTE = 60 * 1000;
  const NOW = new Date("2026-12-21T09:00:00+07:00").getTime();
  const signedIn = (minutesAgo?: number) => {
    localStorage.setItem("user", JSON.stringify({ id: 1, username: "alice" }));
    localStorage.setItem("roles", JSON.stringify(["admin"]));
    if (minutesAgo !== undefined)
      localStorage.setItem("last_activity_at", String(NOW - minutesAgo * MINUTE));
  };
  const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
  const username = () => screen.getByTestId("username").textContent;
  const calledAxios = (path: string) =>
    vi.mocked(axios.post).mock.calls.filter(([url]) => String(url).endsWith(path)).length;

  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    (SystemSettingService.getPublicSettings as unknown as ReturnType<typeof vi.fn>)
      .mockResolvedValue({ idle_timeout_minutes: 10, idle_warning_minutes: 1 });
    mockedStatus.mockResolvedValue({ data: { setup_overdue: false, setup_due_in_days: null } });
  });
  afterEach(() => vi.useRealTimers());

  it("does not reopen as the last user once the timeout has passed", async () => {
    signedIn(11);
    renderProvider();
    await advance(0);

    expect(username()).toBe("nobody");
    expect(calledAxios("/auth/logout")).toBe(1);
    expect(calledAxios("/auth/refresh")).toBe(0);
    expect(localStorage.getItem("user")).toBeNull();
  });

  it("reopens within the timeout, and when the last use is not known", async () => {
    signedIn(9);
    const { unmount } = renderProvider();
    await advance(0);
    expect(username()).toBe("alice");
    unmount();

    localStorage.clear();
    signedIn();
    renderProvider();
    await advance(0);
    expect(username()).toBe("alice");
  });

  it("logs out after the timeout, but not while another tab is in use", async () => {
    signedIn(0);
    renderProvider();
    await advance(0);

    await advance(8 * MINUTE);
    localStorage.setItem("last_activity_at", String(Date.now())); // the other tab
    await advance(9 * MINUTE);
    expect(username()).toBe("alice");

    await advance(1 * MINUTE);
    expect(username()).toBe("nobody");
  });

  it("logs out on the first touch after the computer slept past the timeout", async () => {
    signedIn(0);
    renderProvider();
    await advance(0);

    vi.setSystemTime(NOW + 60 * MINUTE); // the clock moved, the timers did not
    await act(async () => { fireEvent.mouseDown(window); });
    expect(username()).toBe("nobody");
  });

  it("tells the server someone is working, once a minute at most", async () => {
    signedIn(0);
    renderProvider();
    await advance(0);

    for (let i = 0; i < 30; i++) {
      await advance(6 * 1000);
      fireEvent.keyDown(window);
    }
    // Three minutes of typing.
    expect(vi.mocked(api.get).mock.calls.map(([url]) => url)).toEqual(Array(3).fill("/users/me"));
    expect(username()).toBe("alice");
  });
});

describe("AuthContext — the browser is shared by its tabs", () => {
  const store = (id: number, username: string) => {
    localStorage.setItem("user", JSON.stringify({ id, username }));
    localStorage.setItem("roles", JSON.stringify(["pathologist"]));
  };
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    setPageUser(null);
    (SystemSettingService.getPublicSettings as unknown as ReturnType<typeof vi.fn>)
      .mockResolvedValue({ idle_timeout_minutes: 10, idle_warning_minutes: 1 });
    mockedStatus.mockResolvedValue({ data: { setup_overdue: false, setup_due_in_days: null } });
  });
  const open = async () => {
    store(1, "alice");
    renderProvider();
    await waitFor(() => expect(screen.getByTestId("username")).toHaveTextContent("alice"));
  };

  it("remembers who the page was loaded for", async () => {
    await open();
    expect(pageUser()).toBe(1);
  });

  it("signs out the session on log out", async () => {
    await open();
    fireEvent.click(screen.getByText("log out"));

    expect(api.post).toHaveBeenCalledWith("/auth/logout");
    expect(localStorage.getItem("user")).toBeNull();
    expect(pageUser()).toBeNull();
  });

  it("does not sign out the person who has signed in in another tab since", async () => {
    await open();
    store(2, "bob");
    fireEvent.click(screen.getByText("log out"));

    expect(screen.getByTestId("username")).toHaveTextContent("nobody");
    expect(api.post).not.toHaveBeenCalledWith("/auth/logout");
    expect(JSON.parse(localStorage.getItem("user")!).username).toBe("bob");
  });
});
