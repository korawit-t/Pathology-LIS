import { act, fireEvent, render, screen } from "@testing-library/react";

import SessionUserGate from "./SessionUserGate";
import { reportUserChanged, setPageUser } from "../../services/authSession";

const mockUser = vi.hoisted(() => ({
  current: null as { id: number; full_name: string } | null,
}));
vi.mock("../../hooks/useAuth", () => ({ useAuth: () => ({ user: mockUser.current }) }));

const alpha = { id: 1, full_name: "Dr. Alpha" };
const beta = { id: 2, full_name: "Dr. Beta" };
const TITLE = "มีผู้ใช้คนอื่นเข้าระบบในเบราว์เซอร์นี้";
const reload = vi.fn();

/** What a sign-in in another tab does to this one. */
const signInElsewhere = (user: object | null) =>
  act(() => {
    const newValue = user && JSON.stringify(user);
    if (newValue) localStorage.setItem("user", newValue);
    else localStorage.removeItem("user");
    window.dispatchEvent(new StorageEvent("storage", { key: "user", newValue }));
  });

describe("SessionUserGate", () => {
  beforeEach(() => {
    reload.mockReset();
    vi.stubGlobal("location", { ...window.location, reload });
    localStorage.setItem("user", JSON.stringify(alpha));
    mockUser.current = alpha;
    setPageUser(alpha.id);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
    setPageUser(null);
  });

  it("says who is signed in now, and reloads as them", () => {
    render(<SessionUserGate />);
    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();

    signInElsewhere(beta);
    expect(screen.getByText(TITLE)).toBeInTheDocument();
    expect(screen.getByText("Dr. Alpha")).toBeInTheDocument();
    expect(screen.getByText("Dr. Beta")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "โหลดหน้าใหม่" }));
    expect(reload).toHaveBeenCalled();
    // Dr. Beta's sign-in is what the page loads with.
    expect(JSON.parse(localStorage.getItem("user")!)).toEqual(beta);
  });

  it("lets the page be read, with a standing notice instead of the dialog", () => {
    render(<SessionUserGate />);
    signInElsewhere(beta);
    fireEvent.click(screen.getByRole("button", { name: /คัดลอกข้อความ/ }));

    // A later refusal does not cover the text again.
    act(() => reportUserChanged());

    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();
    expect(screen.getByText(/บันทึกจากหน้านี้ไม่ได้/)).toBeInTheDocument();
  });

  it("ignores a sign-out, the same user, and other keys", () => {
    render(<SessionUserGate />);
    signInElsewhere({ ...alpha, preferences: { auto_save: false } });
    signInElsewhere(null);
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: "roles", newValue: "[]" }));
    });
    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();
  });

  it("goes away when the page's own user is back", () => {
    render(<SessionUserGate />);
    signInElsewhere(beta);
    signInElsewhere(alpha);
    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();
  });

  it("asks for a sign-in when only the server knows about the change", () => {
    render(<SessionUserGate />);
    act(() => reportUserChanged());
    expect(screen.getByText("ผู้ใช้คนอื่น")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "โหลดหน้าใหม่" }));
    // Kept, it would load as Dr. Alpha again and end up here again.
    expect(localStorage.getItem("user")).toBeNull();
    expect(reload).toHaveBeenCalled();
  });

  it("says nothing on the login page", () => {
    mockUser.current = null;
    render(<SessionUserGate />);
    signInElsewhere(beta);
    act(() => reportUserChanged());
    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();
  });
});
