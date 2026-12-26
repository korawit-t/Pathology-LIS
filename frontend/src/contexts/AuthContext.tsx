import React, {
  createContext,
  useContext,
  useState,
  useEffect,
  useRef,
  useCallback,
} from "react";
import { useNavigate } from "react-router-dom";
import { User } from "../types/user";
import { LoginResponse } from "../types/auth";
import { UserRole } from "../constants/roles.constants";
import api, { API_BASE_URL } from "../services/httpClient";
import {
  clearLocalSession,
  lastActivityAt,
  recordActivity,
  sessionTakenOver,
  setPageUser,
} from "../services/authSession";
import axios from "axios";
import { getHomeRoute } from "../utils/hasRole";
import SystemSettingService from "../services/systemSettingService";
import AuthService from "../services/authService";

const DEFAULT_TIMEOUT_MS = 10 * 60 * 1000;
const DEFAULT_WARN_DURATION_MS = 1 * 60 * 1000;
const IDLE_EVENTS = ["mousedown", "keydown", "touchstart", "scroll"] as const;
// The server ends a session it has not heard from for the idle timeout, and
// writing a long report sends nothing. While someone is using the page it calls
// the server at least this often (SESSION_IDLE_SLACK_MINUTES in routers/auth.py
// allows for it).
const KEEP_ALIVE_MS = 60 * 1000;

interface AuthContextType {
  user: User | null;
  loading: boolean;
  handleLoginSuccess: (data: LoginResponse) => { status: "force_change" | "success" };
  logout: () => void;
  updateUser: (user: User) => void;
  idleWarning: boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [idleWarning, setIdleWarning] = useState(false);
  const idleTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const warnTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const idleTimeoutMs = useRef(DEFAULT_TIMEOUT_MS);
  const warnDurationMs = useRef(DEFAULT_WARN_DURATION_MS);
  const ownActivityAt = useRef(0);
  const keptAliveAt = useRef(0);
  const navigate = useNavigate();

  useEffect(() => {
    const initAuth = async () => {
      try {
        const settings = await SystemSettingService.getPublicSettings();
        const minutes = settings.idle_timeout_minutes ?? 10;
        idleTimeoutMs.current = Math.max(1, minutes) * 60 * 1000;
        const warnMinutes = settings.idle_warning_minutes ?? 1;
        warnDurationMs.current = Math.max(1, warnMinutes) * 60 * 1000;
      } catch {
        // keep default
      }

      const savedUser = localStorage.getItem("user");
      const savedRoles = localStorage.getItem("roles");

      // The window was closed, or the computer slept, past the idle timeout
      // without a logout. Whoever opens the app now need not be the same person.
      const lastUsed = lastActivityAt();
      if (savedUser && lastUsed && Date.now() - lastUsed >= idleTimeoutMs.current) {
        await axios
          .post(`${API_BASE_URL}/auth/logout`, {}, { withCredentials: true })
          .catch(() => {});
        clearLocalSession();
        setLoading(false);
        return;
      }

      if (savedUser) {
        try {
          // No token to send — the refresh cookie (if any) travels automatically.
          await axios.post(`${API_BASE_URL}/auth/refresh`, {}, { withCredentials: true });

          const parsedUser = JSON.parse(savedUser);
          const parsedRoles = savedRoles ? JSON.parse(savedRoles) : [];
          setPageUser(parsedUser.id);

          // Re-read enrolment status rather than trusting anything stored
          // locally. If it cannot be fetched the gate simply does not engage —
          // the frontend redirect is a nudge, and the server refuses the
          // actions that matter regardless.
          let mfaSetupRequired: boolean | undefined;
          let mfaSetupDueInDays: number | null | undefined;
          try {
            const { data: status } = await AuthService.getMfaStatus();
            mfaSetupRequired = status.setup_overdue;
            mfaSetupDueInDays = status.setup_due_in_days;
          } catch {
            // Not fatal — see above.
          }

          setUser({
            ...parsedUser,
            roles: parsedRoles as UserRole[],
            mfa_setup_required: mfaSetupRequired,
            mfa_setup_due_in_days: mfaSetupDueInDays,
          });
        } catch {
          setPageUser(null);
          clearLocalSession();
        }
      }
      setLoading(false);
    };
    initAuth();
  }, []);

  const handleLoginSuccess = useCallback(
    (data: LoginResponse) => {
      setPageUser(data.user?.id);
      localStorage.setItem("roles", JSON.stringify(data.roles));

      const userWithRoles: User = {
        ...data.user,
        roles: data.roles as UserRole[],
      };

      // Enrolment status is deliberately NOT persisted. It is policy state the
      // server owns: cached in localStorage it goes stale the moment an
      // administrator changes the policy, and a value the gate reads from
      // there is one the user can edit. Held in memory and re-read from the
      // server on reload instead.
      localStorage.setItem("user", JSON.stringify(userWithRoles));

      setUser({
        ...userWithRoles,
        mfa_setup_required: data.mfa_setup_required,
        mfa_setup_due_in_days: data.mfa_setup_due_in_days,
      });

      const loginStatus: "force_change" | "success" = data.user
        ?.is_temporary_password
        ? "force_change"
        : "success";

      if (loginStatus === "force_change") {
        navigate("/force-change-password", { replace: true });
      } else {
        navigate(getHomeRoute(data.roles, data.user?.position_name), { replace: true });
      }

      return { status: loginStatus };
    },
    [navigate],
  );

  const logout = useCallback(() => {
    const lastSlug = localStorage.getItem("last_hospital_slug") || "master";
    // Somebody else has signed in in another tab since: the session is theirs,
    // and only this page is closed.
    if (!sessionTakenOver()) {
      api.post("/auth/logout").catch(() => {});
      clearLocalSession();
    }
    setPageUser(null);
    localStorage.setItem("last_hospital_slug", lastSlug);
    setUser(null);
    setIdleWarning(false);
    navigate(lastSlug === "master" ? "/login" : `/${lastSlug}`, { replace: true });
  }, [navigate]);

  const idleForMs = useCallback(
    // Any tab counts: working in one must not log the others out.
    () => Date.now() - Math.max(ownActivityAt.current, lastActivityAt()),
    [],
  );

  // Idle-logout. Both timers look at the clock again when they fire, because
  // another tab may have been used since they were set.
  const startIdleTimers = useCallback(() => {
    if (idleTimer.current) clearTimeout(idleTimer.current);
    if (warnTimer.current) clearTimeout(warnTimer.current);
    const timeoutMs = idleTimeoutMs.current;
    const warnAt = Math.max(0, timeoutMs - warnDurationMs.current);
    const idleMs = idleForMs();
    setIdleWarning(idleMs >= warnAt);
    if (idleMs < warnAt)
      warnTimer.current = setTimeout(startIdleTimers, warnAt - idleMs);
    idleTimer.current = setTimeout(() => {
      if (idleForMs() >= idleTimeoutMs.current) logout();
      else startIdleTimers();
    }, Math.max(0, timeoutMs - idleMs));
  }, [idleForMs, logout]);

  const markActive = useCallback(() => {
    ownActivityAt.current = Date.now();
    recordActivity(ownActivityAt.current);
    startIdleTimers();
  }, [startIdleTimers]);

  const handleActivity = useCallback(() => {
    // Scrolling fires this many times a second.
    if (Date.now() - ownActivityAt.current < 1000) return;
    // A computer waking from sleep: its timers stood still, the clock did not.
    if (idleForMs() >= idleTimeoutMs.current) {
      logout();
      return;
    }
    markActive();
    if (Date.now() - keptAliveAt.current >= KEEP_ALIVE_MS) {
      keptAliveAt.current = Date.now();
      // Any signed-in call will do. If the access token has run out, the shared
      // client renews the session on the way.
      api.get("/users/me").catch(() => {});
    }
  }, [idleForMs, logout, markActive]);

  useEffect(() => {
    if (!user) return; // Only run when logged in.

    markActive();
    keptAliveAt.current = Date.now();
    IDLE_EVENTS.forEach((e) =>
      window.addEventListener(e, handleActivity, { passive: true })
    );
    return () => {
      if (idleTimer.current) clearTimeout(idleTimer.current);
      if (warnTimer.current) clearTimeout(warnTimer.current);
      IDLE_EVENTS.forEach((e) => window.removeEventListener(e, handleActivity));
    };
  }, [user, markActive, handleActivity]);

  const value = {
    user,
    loading,
    handleLoginSuccess,
    logout,
    updateUser: setUser,
    idleWarning,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
};

export default AuthContext;
