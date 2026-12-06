/** Açık tutulacak terminaller: etkin olan en başta, sonra son kullanılanlar; en çok `cap`, artık olmayanlar atılır. */
export function pickMounted(ids: readonly string[], activeId: string | null, recent: readonly string[], cap: number): string[] {
  if (!activeId || !ids.includes(activeId)) return [];
  return [activeId, ...recent.filter((id) => id !== activeId && ids.includes(id))].slice(0, cap);
}
