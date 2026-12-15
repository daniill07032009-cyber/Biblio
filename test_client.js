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
assert.match(readerCss, /\.reader-dialog #reader-title\s*\{\s*color:\s*var\(--reader-text\)/);
assert.match(readerCss, /\.reader-dialog #reader-description\s*\{\s*color:\s*var\(--reader-muted\)/);
const readerIndexMatch = source.match(/function resolveReaderChapterIndex\(requestedChapter, chapterCount\) \{[\s\S]*?\n\}/);
assert.ok(readerIndexMatch, "reader chapter index clamp must exist");
const resolveReaderChapterIndex = vm.runInNewContext(
  readerIndexMatch[0] + String.fromCharCode(10) + "resolveReaderChapterIndex",
);
assert.equal(resolveReaderChapterIndex(-5, 5), 0);
assert.equal(resolveReaderChapterIndex(99, 5), 4);
assert.equal(resolveReaderChapterIndex("2.9", 5), 2);
assert.equal(resolveReaderChapterIndex("invalid", 5), 0);
assert.equal(resolveReaderChapterIndex(null, 5), 0);
assert.equal(resolveReaderChapterIndex(3, 0), 0);

const renderReaderMatch = source.match(/function renderReaderChapter\(\) \{[\s\S]*?\n\}/);
const openReaderMatch = source.match(/async function openReader\(book, updateHash = true, returnHash = null, chapterIndex = null\) \{[\s\S]*?\n\}/);
assert.ok(renderReaderMatch && openReaderMatch, "reader rendering and opening handlers must exist");
assert.match(renderReaderMatch[0], /resolveReaderChapterIndex/);
assert.match(openReaderMatch[0], /resolveReaderChapterIndex/);

const readerBookmarksMatch = source.match(/async function refreshReaderBookmarks\(\) \{[\s\S]*?\n\}/);
assert.ok(readerBookmarksMatch, "reader bookmarks renderer must exist");
assert.match(readerBookmarksMatch[0], /panel\.hidden = true;[\s\S]*readerDialog\.classList\.add\("reader-dialog--no-bookmarks"\)/);
assert.match(readerBookmarksMatch[0], /panel\.hidden = false;[\s\S]*readerDialog\.classList\.remove\("reader-dialog--no-bookmarks"\)/);
assert.match(readerCss, /\.reader-dialog\.reader-dialog--no-bookmarks\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/);
assert.match(readerCss, /@media \(max-height: 650px\) and \(min-width: 561px\)\s*\{[\s\S]*?min-height: 0;/);

const indexSource = fs.readFileSync("index.html", "utf8");
assert.ok(
  indexSource.indexOf('href="/reader-refresh.css') > indexSource.indexOf('href="/styles.css'),
  "reader stylesheet must load after global styles",
);
assert.match(indexSource, /id="reader-dialog" aria-labelledby="reader-title" aria-describedby="reader-description"/);
assert.match(indexSource, /id="reader-progress-label" aria-live="polite" aria-atomic="true"/);
assert.match(indexSource, /id="reader-progress" max="100" value="0" aria-label="Прогресс чтения книги"/);
assert.match(indexSource, /id="reader-chapters" role="region" aria-label="Текст главы"/);
assert.match(indexSource, /id="reader-bookmarks" aria-labelledby="reader-bookmarks-title"/);
assert.match(indexSource, /class="reader-navigation" role="navigation" aria-label="Навигация по главам"/);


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


const librarySyncMatch = source.match(/async function persistMissingLibraryItems\(localIds, remoteIds, batchSize = 4\) \{[\s\S]*?\n\}/);
assert.ok(librarySyncMatch, "library migration sync helper must exist");
const libraryLoaderMatch = source.match(/async function loadLibraryFromServer\(syncMissingItems = true\) \{[\s\S]*?\n\}/);
assert.ok(libraryLoaderMatch, "server library loader must exist");
assert.match(libraryLoaderMatch[0], /if \(syncMissingItems\) await persistMissingLibraryItems\(localIds, remoteIds\)/);
assert.match(libraryLoaderMatch[0], /shouldLoadReadingInsights\(location\.pathname\)/);

const syncedLibraryKeys = [];
let activeLibraryWrites = 0;
let maximumLibraryWrites = 0;
const persistMissingLibraryItems = vm.runInNewContext(
  librarySyncMatch[0] + String.fromCharCode(10) + "persistMissingLibraryItems",
  {
    Promise,
    persistLibraryItem: async (key) => {
      activeLibraryWrites += 1;
      maximumLibraryWrites = Math.max(maximumLibraryWrites, activeLibraryWrites);
      await new Promise((resolve) => setTimeout(resolve, 2));
      syncedLibraryKeys.push(key);
      activeLibraryWrites -= 1;
    },
  },
);

(async () => {
  await persistMissingLibraryItems(
    ["book-1", "book-2", "book-3", "book-4", "book-5", "book-6", "book-7"],
    new Set(["book-2"]),
  );
  assert.deepEqual(syncedLibraryKeys.sort(), ["book-1", "book-3", "book-4", "book-5", "book-6", "book-7"]);
  assert.equal(maximumLibraryWrites, 4, "library migration must use bounded parallel writes");

  const insightGateMatch = source.match(/function shouldLoadReadingInsights\(pathname\) \{[\s\S]*?\n\}/);
  assert.ok(insightGateMatch, "reading insights route gate must exist");
  const shouldLoadReadingInsights = vm.runInNewContext(
    insightGateMatch[0] + String.fromCharCode(10) + "shouldLoadReadingInsights",
  );
  assert.equal(shouldLoadReadingInsights("/"), false);
  assert.equal(shouldLoadReadingInsights("/catalog"), false);
  assert.equal(shouldLoadReadingInsights("/authors"), false);
  assert.equal(shouldLoadReadingInsights("/library"), true);
  assert.equal(shouldLoadReadingInsights("/library/"), true);
  process.stdout.write("Bounded library sync and route-scoped reading insights tests passed.\\n");
})().catch((error) => {
  process.stderr.write(String(error.stack || error) + "\\n");
  process.exitCode = 1;
});


assert.match(source, /photographers\/photos\/"\+photo\.id/);
assert.match(source, /method:"PATCH"/);
assert.match(source, /photographers-photo-edit-form/);
assert.match(source, /compressPhotographerImage\(file\)/);
assert.match(source, /document\.querySelector\("\.genre-list"\)\?\.addEventListener\("click"/);
assert.match(source, /const availableGenres = new Set\(\[/);
assert.match(source, /document\.querySelectorAll\("\.genre-chip"\)\.forEach/);
assert.match(indexSource, /id="club-page"/);
assert.match(indexSource, /id="club-topic-form"/);
assert.match(indexSource, /id="club-message-form"/);
assert.match(source, /api\("\/api\/club\/topics"/);
assert.match(source, /api\("\/api\/club\/topics\/" \+ encodeURIComponent\(topicId\) \+ "\/messages"/);
assert.match(indexSource, /id="club-page"/);
assert.match(indexSource, /id="club-topic-form"/);
assert.match(indexSource, /id="club-message-form"/);
assert.match(source, /api\("\/api\/club\/topics"/);
assert.match(source, /api\("\/api\/club\/topics\/" \+ encodeURIComponent\(topicId\) \+ "\/messages"/);
assert.match(source, /club_message/);
assert.match(indexSource, /id="photographers-photo-album"/);
assert.match(source, /album_id:form\.elements\.album_id\.value\?Number\(form\.elements\.album_id\.value\):null/);
assert.match(source, /select\.replaceChildren\(\)[\s\S]*photographerAlbumsCache\.forEach/);


assert.match(indexSource, /id="book-cover-file" name="cover_file" type="file"/);
assert.match(indexSource, /id="book-cover-preview"/);
assert.match(indexSource, /id="remove-book-cover"/);
assert.match(source, /async function compressBookCoverImage\(file\)/);
assert.match(source, /payload\.cover_data = await compressBookCoverImage\(selectedBookCoverFile\)/);
assert.match(source, /payload\.cover_data = ""/);
assert.match(source, /book-cover--custom/);
assert.match(source, /book-details-cover__image/);

assert.match(source, /pagePath === "\/photographers\/create"[\s\S]*?await loadPhotographerUploadWorkspace\(\)/);
assert.match(source, /location\.pathname === "\/photographers\/create"\) await loadPhotographerUploadWorkspace\(\)/);
assert.match(source, /async function loadPhotographerUploadWorkspace\(\)[\s\S]*?await renderPhotographerAlbums\(\)/);


assert.match(indexSource, /id="report-user-search"/);
assert.match(indexSource, /id="report-user-results"[^>]*role="listbox"/);
assert.match(source, /function openTargetReport\(targetType, targetId, label, targetUser = null\)/);
assert.match(source, /selectReportUser\(targetUser \|\|/);
assert.match(source, /api\("\/api\/users\?limit=30&q="/);
assert.match(source, /reportUserResults\.hidden=true/);
assert.match(source, /reportUserSearchRequest \+= 1/);
assert.match(source, /reportUserSearch\.setAttribute\("aria-busy",String\(Boolean\(term\)\)\)/);
assert.match(source, /person\.is_following \? "Отписаться" : "Подписаться"/);

assert.match(source, /reportUserResults\.hidden=false/);
assert.match(source, /reportUserSearch\?\.setAttribute\("aria-expanded","true"\)/);
assert.match(source, /button\.setAttribute\("aria-pressed", String\(person\.is_following\)\)/);


const libraryPageLoaderMatch = source.match(/function loadUserLibraryForPage\(pagePath\) \{[\s\S]*?\n\}/);
assert.ok(libraryPageLoaderMatch, "page-aware library loading helper must exist");
let releaseLibrarySync;
const pendingLibrarySync = new Promise((resolve) => {
  releaseLibrarySync = resolve;
});
const libraryPageLoader = vm.runInNewContext(
  libraryPageLoaderMatch[0] + String.fromCharCode(10) + "loadUserLibraryForPage",
  {
    Promise,
    loadLibraryFromServer: () => pendingLibrarySync,
    console: { warn() {} },
  },
);
(async () => {
  await libraryPageLoader("/catalog");
  let libraryPageFinished = false;
  const libraryPageTask = libraryPageLoader("/library").then(() => {
    libraryPageFinished = true;
  });
  await Promise.resolve();
  assert.equal(libraryPageFinished, false, "the personal library page must wait for server sync");
  releaseLibrarySync();
  await libraryPageTask;
  assert.equal(libraryPageFinished, true);
  process.stdout.write("Public-page background library sync tests passed.\\n");
})().catch((error) => {
  process.stderr.write(String(error.stack || error) + "\\n");
  process.exitCode = 1;
});

assert.match(source, /let libraryMutationVersion = 0;/);
const persistLibraryItemMatch = source.match(/async function persistLibraryItem\(bookId\) \{[\s\S]*?\n\}/);
assert.ok(persistLibraryItemMatch, "library item persistence must exist");
assert.match(persistLibraryItemMatch[0], /libraryMutationVersion \+= 1/);
const librarySyncFunctionMatch = source.match(/async function loadLibraryFromServer\(syncMissingItems = true\) \{[\s\S]*?\n\}/);
assert.ok(librarySyncFunctionMatch, "library synchronization must support background read-only mode");
assert.match(librarySyncFunctionMatch[0], /const mutationVersionAtStart = libraryMutationVersion/);
assert.match(librarySyncFunctionMatch[0], /const hasConcurrentMutations = libraryMutationVersion !== mutationVersionAtStart/);
assert.match(librarySyncFunctionMatch[0], /if \(hasConcurrentMutations\) continue/);
assert.match(librarySyncFunctionMatch[0], /if \(syncMissingItems\) await persistMissingLibraryItems/);
assert.match(libraryPageLoaderMatch[0], /loadLibraryFromServer\(pagePath === "\/library"\)/);

const detailFavoriteHandlerMatch = source.match(/document\.querySelector\("#details-favorite-button"\)\.addEventListener\("click", \(\) => \{[\s\S]*?\n\}\);/);
assert.ok(detailFavoriteHandlerMatch, "book details favorite handler must exist");
assert.match(detailFavoriteHandlerMatch[0], /libraryMutationVersion \+= 1/);
assert.match(detailFavoriteHandlerMatch[0], /persistLibraryItem\(id\)/);

const openReaderFunctionMatch = source.match(/async function openReader\(book, updateHash = true, returnHash = null, chapterIndex = null\) \{[\s\S]*?\n\}/);
assert.ok(openReaderFunctionMatch, "reader open handler must exist");
const readerModalOpenIndex = openReaderFunctionMatch[0].indexOf("openDialog(readerDialog)");
const readerRouteUpdateIndex = openReaderFunctionMatch[0].indexOf("location.hash = `read/${book.id}`");
const readerBookmarksLoadIndex = openReaderFunctionMatch[0].indexOf("void refreshReaderBookmarks()");
assert.ok(readerModalOpenIndex >= 0 && readerRouteUpdateIndex > readerModalOpenIndex && readerBookmarksLoadIndex > readerRouteUpdateIndex,
  "reader must open and update its route before loading bookmarks in the background");
assert.doesNotMatch(openReaderFunctionMatch[0], /await refreshReaderBookmarks\(\)/,
  "bookmark loading must not delay reader navigation");
