import type { SurgicalDiagnosis } from "../../../types/surgicalDiagnosis";

/**
 * True when the server will refuse every image change on this case until a
 * draft diagnosis exists — the frontend twin of the signed-out exception in
 * the backend's `assert_surgical_case_unlocked` (app/utils/case_lock.py).
 *
 * A signed-out case is locked there unless it has a draft row, because that
 * row is the only server-side sign that an addendum is open: addendum mode
 * itself is browser state. While a report awaits approval the case is locked
 * with or without a draft, so no draft is worth saving then.
 */
export const needsAddendumDraft = (
  caseStatus: string | undefined,
  isAwaitingApproval: boolean,
  diagnoses: Pick<SurgicalDiagnosis, "status">[],
): boolean =>
  caseStatus === "signed out" &&
  !isAwaitingApproval &&
  !diagnoses.some((d) => d.status === "draft");
