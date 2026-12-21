// Non-React auth-session cleanup shared by AuthContext and httpClient's
// refresh-failure path, so both stay in sync without a circular import
// (httpClient can't depend on AuthContext, which depends on httpClient).
const LAST_ACTIVITY_KEY = "last_activity_at";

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
