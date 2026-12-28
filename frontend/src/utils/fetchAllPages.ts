const PAGE = 100;

/**
 * Every row of a list the server hands out in pages, for a queue of work that
 * has to be sorted or counted as a whole. Not for a list that keeps growing
 * (finished cases): page through that one.
 */
export async function fetchAllPages<T extends { id: number }>(
  getPage: (skip: number, limit: number) => Promise<{ items: T[]; total: number }>,
): Promise<T[]> {
  // By id: a case that moves between two requests can come back twice.
  const rows = new Map<number, T>();
  for (let skip = 0; ; skip += PAGE) {
    const { items, total } = await getPage(skip, PAGE);
    items.forEach((row) => rows.set(row.id, row));
    if (items.length === 0 || skip + PAGE >= total) return [...rows.values()];
  }
}
