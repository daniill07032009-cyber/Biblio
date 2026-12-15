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

const communityRequestMatch = source.match(/function isCurrentCommunityPeopleRequest\(requestId, latestRequestId, search, latestSearch\) \{[\s\S]*?\n\}/);
assert.ok(communityRequestMatch, "community search race guard must exist");
const isCurrentCommunityPeopleRequest = vm.runInNewContext(
  communityRequestMatch[0] + String.fromCharCode(10) + "isCurrentCommunityPeopleRequest",
);
assert.equal(isCurrentCommunityPeopleRequest(4, 4, "anna", "anna"), true);
assert.equal(isCurrentCommunityPeopleRequest(3, 4, "anna", "anna"), false);
assert.equal(isCurrentCommunityPeopleRequest(4, 4, "anna", "anna "), false);

const communityPeopleFunction = source.match(/async function renderCommunityPeople\(search = "", append = false\) \{[\s\S]*?\n\}\n\nasync function renderCommunityFeed/);
assert.ok(communityPeopleFunction, "community people renderer must support paginated results");
assert.match(communityPeopleFunction[0], /limit=36&offset=\$\{offset\}/);
assert.match(communityPeopleFunction[0], /communityPeopleOffset = offset \+ people\.length/);
assert.match(communityPeopleFunction[0], /community-load-more/);

const publicProfileFunction = source.match(/async function renderPublicProfile\(\) \{[\s\S]*?\n\}/);
assert.ok(publicProfileFunction, "public profile renderer must exist");
assert.match(publicProfileFunction[0], /Promise\.all\(\[/, "profile and photographer data should load concurrently");

const serverSource = fs.readFileSync("server.py", "utf8");
const uiRacesMatch = source.match(/const races = (\[[^\n]+\]);/);
const serverRacesMatch = serverSource.match(/DND_CHARACTER_RACES = (\[[^\n]+\])/);
assert.ok(uiRacesMatch && serverRacesMatch, "D&D race catalogs must exist in UI and API");
assert.deepEqual(JSON.parse(uiRacesMatch[1]), JSON.parse(serverRacesMatch[1]));
assert.equal(JSON.parse(uiRacesMatch[1]).length, 70);

const dndSessionForm = source.match(/<form id="game-session-form"[\s\S]*?<\/form>/);
assert.ok(dndSessionForm, "D&D GM session form must exist");
assert.match(dndSessionForm[0], /value="100"/);
assert.match(dndSessionForm[0], /завершённую сессию на 3 часа — 100 XP/);
