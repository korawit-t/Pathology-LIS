import { needsAddendumDraft } from "./addendumDraft";

const signed = [{ status: "signed" as const }];

describe("needsAddendumDraft", () => {
  it("signed out with no draft: the server will refuse images until one is saved", () => {
    expect(needsAddendumDraft("signed out", false, signed)).toBe(true);
    expect(needsAddendumDraft("signed out", false, [])).toBe(true);
  });

  it("signed out with a draft open: the addendum is already visible to the server", () => {
    expect(needsAddendumDraft("signed out", false, [...signed, { status: "draft" as const }])).toBe(false);
  });

  it("awaiting approval: locked with or without a draft, so none is saved", () => {
    expect(needsAddendumDraft("signed out", true, signed)).toBe(false);
  });

  it("any case not signed out is not an addendum", () => {
    for (const status of ["pending diagnosis", "pending peer review", "cancelled", undefined]) {
      expect(needsAddendumDraft(status, false, [])).toBe(false);
    }
  });
});
