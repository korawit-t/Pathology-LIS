import { fetchAllPages } from "./fetchAllPages";

const server = (ids: number[]) =>
  vi.fn(async (skip: number, limit: number) => ({
    items: ids.slice(skip, skip + limit).map((id) => ({ id })),
    total: ids.length,
  }));

describe("fetchAllPages", () => {
  it.each([0, 1, 100, 101, 240])("gets all %i rows", async (n) => {
    const ids = Array.from({ length: n }, (_, i) => i + 1);
    const rows = await fetchAllPages(server(ids));
    expect(rows.map((r) => r.id)).toEqual(ids);
  });

  it("lists a row that came back twice once", async () => {
    const ids = Array.from({ length: 150 }, (_, i) => i + 1);
    ids[120] = 100;
    expect(await fetchAllPages(server(ids))).toHaveLength(149);
  });

  it("stops on an empty page whatever the total says", async () => {
    const getPage = vi.fn(async () => ({ items: [], total: 500 }));
    expect(await fetchAllPages(getPage)).toEqual([]);
    expect(getPage).toHaveBeenCalledTimes(1);
  });
});
