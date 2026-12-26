interface Signer {
  user_id: number;
  signed_at?: string | null;
}

/** People still on the list whose signature was there `before` and is gone
 * `after`. The server takes it off when the text they signed is changed. */
export const clearedSignatures = (
  before: Signer[] | null | undefined,
  after: Signer[] | null | undefined,
): number[] => {
  const signedBefore = new Set(
    (before ?? []).filter((s) => s.signed_at).map((s) => Number(s.user_id)),
  );
  return (after ?? [])
    .filter((s) => !s.signed_at && signedBefore.has(Number(s.user_id)))
    .map((s) => Number(s.user_id));
};

/** Longer than the app's 1-second messages: it names people to go and tell. */
export const SIGN_AGAIN_SECONDS = 8;

export const signAgainNotice = (
  userIds: number[],
  users: { id: number; full_name?: string | null }[],
): string => {
  const names = userIds.map(
    (id) => users.find((u) => Number(u.id) === id)?.full_name || "another signer",
  );
  return `The report text changed after it was signed. Needs to sign again: ${names.join(", ")}.`;
};
