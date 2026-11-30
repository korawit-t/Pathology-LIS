/**
 * The sign-off stain notices, as the non-gyne page uses them: non-gyne IHC
 * goes out through the same outlab runs as surgical, so an external test
 * reads "(Outlab)" / "not sent yet" / "at outlab" here too, and Mark All goes
 * through the page's own update call. (Surgical use is covered by
 * FinalizeReportPage.test.tsx.)
 */

import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import SignOffStainNotices from "./SignOffStainNotices";
import type { SignOffStain } from "../types/stains";

const stain = (over: Partial<SignOffStain>): SignOffStain => ({
  stain_id: 1,
  block_code: null,
  test_name: "CK7",
  category: "IHC",
  status: "stained",
  is_external: true,
  reported_at: null,
  ...over,
});

it("lists non-gyne stains with their outlab stage and marks them reviewed", async () => {
  const fetchStains = vi.fn().mockResolvedValue([
    stain({ stain_id: 3 }),
    stain({ stain_id: 4, test_name: "TTF-1", status: "pending" }),
    stain({ stain_id: 5, test_name: "CD20", status: "sent" }),
    stain({ stain_id: 6, test_name: "PAS", category: "Histochem", status: "pending", is_external: false }),
  ]);
  const markReviewed = vi.fn().mockResolvedValue({});

  render(
    <SignOffStainNotices
      open
      caseId={9}
      isPending={false}
      fetchStains={fetchStains}
      markReviewed={markReviewed}
    />,
  );

  expect(await screen.findByText("1 stain awaiting review")).toBeInTheDocument();
  expect(fetchStains).toHaveBeenCalledWith(9);
  expect(screen.getByText("CK7 (Outlab)")).toBeInTheDocument();  // no block code on non-gyne
  expect(screen.getByText("TTF-1 (not sent yet)")).toBeInTheDocument();
  expect(screen.getByText("CD20 (at outlab)")).toBeInTheDocument();
  expect(screen.getByText("PAS (not stained yet)")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: /Mark All as Reviewed/ }));

  await waitFor(() => expect(markReviewed).toHaveBeenCalledWith(3));
  expect(markReviewed).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(screen.queryByText(/awaiting review/)).not.toBeInTheDocument());
});

it("loads nothing while closed", () => {
  const fetchStains = vi.fn().mockResolvedValue([]);
  render(
    <SignOffStainNotices open={false} caseId={9} isPending={false} fetchStains={fetchStains} markReviewed={vi.fn()} />,
  );
  expect(fetchStains).not.toHaveBeenCalled();
});
