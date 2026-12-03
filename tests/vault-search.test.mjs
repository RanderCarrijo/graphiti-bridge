import assert from "node:assert/strict";
import test from "node:test";
import { searchVault } from "../src/vault-search.ts";

const files = [
  { path: "Projects/Agenda.md", content: "Lighthouse de São Paulo" },
  { path: "Archive/Notes.md", content: "This unindexed note mentions a lighthouse in São Paulo." },
  { path: "Plans/São Paulo.md", content: "Lighthouse" },
  { path: "Projects/Unrelated.md", content: "Lighthouse in another city." },
];
const signal = () => new AbortController().signal;

test("searches paths and local Markdown across folders with accent and case folding", async () => {
  const outside = { path: "OtherVault/Private.md", content: "São Paulo lighthouse" };
  const names = await searchVault(files, async f => {
    assert.notEqual(f, outside);
    return f.content;
  }, "SAO PAULO Lighthouse", signal());
  assert.deepEqual(names.matches.map(f => f.path), files.slice(0, 3).map(f => f.path));
});

test("caps results, reports unreadable files, and skips I/O for path matches", async () => {
  const list = [{ path: "broken.md" }, { path: "medglee.md" }, { path: "Archive/medglee.md" }];
  const result = await searchVault(list, async f => {
    assert.equal(f.path, "broken.md");
    throw new Error("not readable");
  }, "medglee", signal(), 1);
  assert.deepEqual(result, { matches: [list[1]], truncated: true, unreadable: 1 });
});

test("a newer search can cancel a scan during an awaited read", async () => {
  const run = new AbortController();
  await assert.rejects(searchVault(files, async () => {
    run.abort();
    return "late result";
  }, "absent", run.signal), { name: "AbortError" });
});
