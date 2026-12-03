type Note = { path: string };

const words = (input: string): string[] =>
  input.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim().split(/\s+/u).filter(Boolean);

export async function searchVault<T extends Note>(
  files: readonly T[], read: (file: T) => Promise<string>, query: string, signal: AbortSignal, limit = 30,
): Promise<{ matches: T[]; truncated: boolean; unreadable: number }> {
  const terms = [...new Set(words(query))];
  const matches: T[] = [];
  let unreadable = 0;
  if (!terms.length) return { matches, truncated: false, unreadable };

  const contains = (value: string) => {
    const normalized = value.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
    return terms.every(term => normalized.includes(term));
  };
  for (const file of files) {
    signal.throwIfAborted();
    if (!contains(file.path)) {
      let content: string;
      try { content = await read(file); }
      catch {
        signal.throwIfAborted();
        unreadable++;
        continue;
      }
      signal.throwIfAborted();
      if (!contains(file.path + "\n" + content)) continue;
    }
    if (matches.length >= limit) return { matches, truncated: true, unreadable };
    matches.push(file);
  }
  return { matches, truncated: false, unreadable };
}
