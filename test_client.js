const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("script.js", "utf8");
const match = source.match(/function persistFavorites\(\)\s*\{[\s\S]*?\n\}/);
assert.ok(match, "persistFavorites must exist");

const functionBody = match[0]
  .replace(/^function persistFavorites\(\)\s*\{/, "")
  .replace(/\n\}$/, "");
assert.doesNotMatch(functionBody, /\bpersistFavorites\s*\(/, "persistFavorites must not call itself");

const savedValues = new Map();
const favoriteIds = new Set(["book-12", "book-34"]);
vm.runInNewContext(match[0] + String.fromCharCode(10) + "persistFavorites();", {
  favoriteIds,
  localStorage: {
    setItem(key, value) {
      savedValues.set(key, value);
    },
  },
});

assert.deepEqual(JSON.parse(savedValues.get("biblio-favorites")), ["book-12", "book-34"]);
assert.deepEqual([...savedValues.keys()], ["biblio-favorites"]);
process.stdout.write("Favorite persistence test passed.\\n");

const publicLoaderMatch = source.match(/function loadInitialPublicPageData\(pagePath, pageNeedsBooks\) \{[\s\S]*?\n\}/);
assert.ok(publicLoaderMatch, "loadInitialPublicPageData must exist");

const publicLoadCalls = [];
const publicLoaderContext = {
  Promise,
  refreshPhotographerFeed() {
    publicLoadCalls.push("photos");
    return Promise.resolve("photos");
  },
  refreshPublishedBooks() {
    publicLoadCalls.push("books");
    return Promise.resolve("books");
  },
  refreshPublishedAuthors() {
    publicLoadCalls.push("authors");
    return Promise.resolve("authors");
  },
};

(async () => {
  await vm.runInNewContext(
    publicLoaderMatch[0] + String.fromCharCode(10) + "loadInitialPublicPageData('/', true)",
    publicLoaderContext,
  );
  assert.deepEqual(publicLoadCalls, ["photos", "books", "authors"]);

  publicLoadCalls.length = 0;
  await vm.runInNewContext(
    publicLoaderMatch[0] + String.fromCharCode(10) + "loadInitialPublicPageData('/catalog', true)",
    publicLoaderContext,
  );
  assert.deepEqual(publicLoadCalls, ["books"]);

  publicLoadCalls.length = 0;
  await vm.runInNewContext(
    publicLoaderMatch[0] + String.fromCharCode(10) + "loadInitialPublicPageData('/authors', true)",
    publicLoaderContext,
  );
  assert.deepEqual(publicLoadCalls, ["books", "authors"]);
  process.stdout.write("Parallel public page loading tests passed.\\n");
})().catch((error) => {
  process.stderr.write(String(error.stack || error) + "\\n");
  process.exitCode = 1;
});

const readerThemeMatch = source.match(/function resolveReaderTheme\(storedTheme, legacyTheme\) \{[\s\S]*?\n\}/);
assert.ok(readerThemeMatch, "resolveReaderTheme must exist");
const resolveReaderTheme = vm.runInNewContext(
  readerThemeMatch[0] + String.fromCharCode(10) + "resolveReaderTheme",
  { DEFAULT_READING_SETTINGS: { theme: "site" } },
);
assert.equal(resolveReaderTheme("light", "dark"), "light");
assert.equal(resolveReaderTheme("site", "sepia"), "site");
assert.equal(resolveReaderTheme("", "sepia"), "sepia");
assert.equal(resolveReaderTheme("", "light"), "site");
assert.equal(resolveReaderTheme("invalid", "invalid"), "site");

const previousHandler = source.match(/document\.querySelector\("#previous-chapter"\)\.addEventListener\("click", \(\) => \{[\s\S]*?\n\}\);/);
const nextHandler = source.match(/document\.querySelector\("#next-chapter"\)\.addEventListener\("click", \(\) => \{[\s\S]*?\n\}\);/);
assert.ok(previousHandler && nextHandler, "reader chapter navigation handlers must exist");
assert.doesNotMatch(previousHandler[0], /scrollIntoView/, "previous chapter must not scroll the page");
assert.doesNotMatch(nextHandler[0], /scrollIntoView/, "next chapter must not scroll the page");
assert.match(source, /chapterList\.closest\("\.reader-chapter-list"\)\?\.scrollTo/);

const readerCss = fs.readFileSync("reader-refresh.css", "utf8");
assert.equal((readerCss.match(/^\.reader-dialog\s*\{/gm) || []).length, 1, "reader base layout must have one canonical rule");
assert.match(readerCss, /grid-template-columns: minmax\(0, 1fr\) 272px/);
assert.match(readerCss, /@media \(max-width: 560px\)/);
