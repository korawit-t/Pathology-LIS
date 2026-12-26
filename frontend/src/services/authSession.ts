// Non-React auth-session cleanup shared by AuthContext and httpClient's
// refresh-failure path, so both stay in sync without a circular import
// (httpClient can't depend on AuthContext, which depends on httpClient).
const LAST_ACTIVITY_KEY = "last_activity_at";

/** The parts of the stored user the session code reads. */
interface StoredUser {
  id: number;
  full_name?: string | null;
}

/** Who last signed in in this browser, in any tab. */
export function storedUser(): StoredUser | null {
  try {
    return JSON.parse(localStorage.getItem("user") ?? "null");
  } catch {
    return null;
  }
}

// Who this tab was loaded for. localStorage and the session cookie belong to
// the whole browser: when someone else signs in in another tab they change
// under a page that still shows the first person's name and work. Held in
// memory so it stays with the page, and sent with every request (X-Page-User)
// so the server can refuse one meant for somebody else.
let pageUserId: number | null = null;

export function setPageUser(id: number | null | undefined) {
  pageUserId = id ?? null;
}

export function pageUser(): number | null {
  return pageUserId;
}

/** True once the browser's session has gone to someone other than this tab's
 * user. A plain sign-out in another tab does not count. */
export function sessionTakenOver(): boolean {
  const stored = storedUser();
  return pageUserId !== null && stored !== null && Number(stored.id) !== Number(pageUserId);
}

let onUserChanged: (() => void) | null = null;

/** SessionUserGate registers here; httpClient calls it when the server says
 * the session is not this page's user's. */
export function registerUserChangedHandler(fn: (() => void) | null) {
  onUserChanged = fn;
}

export function reportUserChanged() {
  onUserChanged?.();
}

export function clearLocalSession() {
  localStorage.removeItem("user");
  localStorage.removeItem("roles");
  localStorage.removeItem(LAST_ACTIVITY_KEY);
}

/** Kept in localStorage so every tab sees it, and so does the next page load. */
export function recordActivity(at: number) {
  localStorage.setItem(LAST_ACTIVITY_KEY, String(at));
}

/** When someone last used the app in this browser, in any tab. 0 = not known. */
export function lastActivityAt(): number {
  return Number(localStorage.getItem(LAST_ACTIVITY_KEY)) || 0;
}
