import { clearedSignatures, signAgainNotice } from "./clearedSignatures";

const at = "2026-12-26T09:00:00";

describe("clearedSignatures", () => {
  it("lists only people still named whose signature is gone", () => {
    const before = [
      { user_id: 1, signed_at: at },
      { user_id: 2, signed_at: at },
      { user_id: 3, signed_at: null },
      { user_id: 4, signed_at: at },
    ];
    const after = [
      { user_id: 1, signed_at: at },
      { user_id: 2, signed_at: null },
      { user_id: 3, signed_at: null },
      { user_id: 5, signed_at: null },
    ];
    expect(clearedSignatures(before, after)).toEqual([2]);
  });

  it("copes with no signers at all", () => {
    expect(clearedSignatures(undefined, null)).toEqual([]);
  });

  it("still says something for a user the page has not loaded", () => {
    expect(signAgainNotice([1, 2], [{ id: 1, full_name: "Dr. A" }])).toContain("Dr. A, another signer.");
  });
});
