import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { App } from "antd";
import { useSpecimenManager } from "./useSpecimenManager";
import SurgicalSpecimenService from "../../services/surgicalSpecimenService";
import SurgicalCaseService from "../../services/surgicalCaseService";

vi.mock("../../services/surgicalSpecimenService", () => ({
  default: { deleteSpecimen: vi.fn(), createSpecimen: vi.fn(), updateSpecimen: vi.fn() },
}));
vi.mock("../../services/surgicalCaseService", () => ({
  default: { getCaseById: vi.fn() },
}));
vi.mock("../../services/specimenTemplateService", () => ({
  default: { getTemplates: vi.fn().mockResolvedValue([]) },
}));
vi.mock("../../services/systemSettingService", () => ({
  default: { getSettings: vi.fn().mockResolvedValue({}) },
}));

const specimens = [
  { id: 1, specimen_label: "A", specimen_name: "Skin" },
  { id: 2, specimen_label: "B", specimen_name: "Left breast" },
  { id: 3, specimen_label: "C", specimen_name: "Right breast" },
];

const setup = async () => {
  const onChange = vi.fn();
  const { result } = renderHook(() => useSpecimenManager(7, specimens, onChange), {
    wrapper: ({ children }) => <App>{children}</App>,
  });
  await act(async () => {
    await result.current.handleDelete(0, specimens[0]);
  });
  return onChange.mock.calls.at(-1)?.[0].map((s: any) => [s.specimen_label, s.specimen_name]);
};

describe("useSpecimenManager — labels after a delete", () => {
  beforeEach(() => {
    vi.mocked(SurgicalSpecimenService.deleteSpecimen).mockResolvedValue(undefined);
  });

  it("keeps the labels the backend kept once slides exist", async () => {
    vi.mocked(SurgicalCaseService.getCaseById).mockResolvedValue({ specimens: specimens.slice(1) } as any);

    expect(await setup()).toEqual([["B", "Left breast"], ["C", "Right breast"]]);
  });

  it("shows the new labels the backend gave in the gross room", async () => {
    vi.mocked(SurgicalCaseService.getCaseById).mockResolvedValue({
      specimens: [
        { ...specimens[1], specimen_label: "A" },
        { ...specimens[2], specimen_label: "B" },
      ],
    } as any);

    expect(await setup()).toEqual([["A", "Left breast"], ["B", "Right breast"]]);
  });

  it("still removes the specimen when the labels can't be read back", async () => {
    vi.mocked(SurgicalCaseService.getCaseById).mockRejectedValue(new Error("offline"));

    expect(await setup()).toEqual([["B", "Left breast"], ["C", "Right breast"]]);
  });
});
