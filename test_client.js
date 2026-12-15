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
