const searchInput = document.querySelector("#book-search");
const searchBox = document.querySelector(".search-box");
const bookGrid = document.querySelector("#book-grid");
const emptyState = document.querySelector("#empty-state");
const toast = document.querySelector("#toast");
const menuToggle = document.querySelector("#menu-toggle");
const mainNav = document.querySelector(".main-nav");
const accountButton = document.querySelector("#account-button");
const authDialog = document.querySelector("#auth-dialog");
const authForm = document.querySelector("#auth-form");
const authNameField = document.querySelector("#auth-name-field");
const authTitle = document.querySelector("#auth-title");
const authSubmit = document.querySelector("#auth-submit");
const emailVerificationDialog = document.querySelector("#email-verification-dialog");
const emailVerificationForm = document.querySelector("#email-verification-form");
const verificationEmailLabel = document.querySelector("#verification-email");
let pendingVerificationEmail = "";

const librarySection = document.querySelector("#my-library");
const libraryNavLink = document.querySelector("#library-nav-link");
const myBooksList = document.querySelector("#my-books-list");
const myBooksEmpty = document.querySelector("#my-books-empty");
const bookForm = document.querySelector("#book-form");
const chapterEditorList = document.querySelector("#chapter-editor-list");
const readerDialog = document.querySelector("#reader-dialog");
const bookDetailsDialog = document.querySelector("#book-details-dialog");
const confirmDialog = document.querySelector("#confirm-dialog");
const chapterEditorDialog = document.querySelector("#chapter-editor-dialog");
const chapterEditorForm = document.querySelector("#chapter-editor-form");

const DEFAULT_READING_SETTINGS = {
  theme: "site",
  font: "serif",
  font_size: 19,
  line_height: 1.8,
  width: "standard",
};
const DEFAULT_SITE_SETTINGS = { theme: "dark", language: "ru" };
const GAME_STAT_FIELDS = [
  { key: "strength", label: "Сила", min: 1, max: 30, value: 10 },
  { key: "dexterity", label: "Ловкость", min: 1, max: 30, value: 10 },
  { key: "constitution", label: "Телосложение", min: 1, max: 30, value: 10 },
  { key: "intelligence", label: "Интеллект", min: 1, max: 30, value: 10 },
  { key: "wisdom", label: "Мудрость", min: 1, max: 30, value: 10 },
  { key: "charisma", label: "Харизма", min: 1, max: 30, value: 10 },
  { key: "hp", label: "HP", min: 0, max: 999, value: 10 },
  { key: "max_hp", label: "Макс. HP", min: 1, max: 999, value: 10 },
  { key: "armor_class", label: "КД", min: 0, max: 99, value: 10 },
];


function beginButtonAction(button) {
  if (!button || button.disabled || button.dataset.actionPending === "true") return null;
  button.dataset.actionPending = "true";
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  return () => {
    if (!button.isConnected) return;
    button.disabled = false;
    button.removeAttribute("aria-busy");
    delete button.dataset.actionPending;
  };
}

function readStoredArray(key) {
  try {
    const stored = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(stored) ? stored.map(String) : [];
  } catch {
    return [];
  }
}

function renderRatingStars(container, rating) {
    container.querySelectorAll("[data-rating]").forEach((button) => {
      const value = Number(button.dataset.rating);
      button.classList.toggle("is-selected", value <= Number(rating || 0));
      button.disabled = !currentUser;
    });
  }

function renderBookDetails(book, updateHash = true) {
    activeDetailsBook = book;
    document.querySelector("#book-details-title").textContent = book.title;
    const authorButton = document.querySelector("#book-details-author");
    authorButton.textContent = `${book.author} · ${book.genre}`;
    authorButton.dataset.author = book.author;
    document.querySelector("#book-details-description").textContent =
      book.description || "Автор пока не добавил описание.";

    const cover = document.querySelector("#book-details-cover");
    const coverColors = {
      Романы: "#b87561",
      Фантастика: "#465f72",
      "Нон-фикшн": "#78836c",
      Детективы: "#55504d",
      Поэзия: "#856b83",
      Другое: "#737a69",
    };
    cover.style.backgroundColor = coverColors[book.genre] || coverColors.Другое;
    cover.replaceChildren();
    if (book.cover_url) {
      const image = document.createElement("img");
      image.className = "book-details-cover__image";
      image.src = book.cover_url;
      image.alt = `Обложка книги «${book.title}»`;
      image.loading = "eager";
      image.decoding = "async";
      cover.classList.add("has-custom-cover");
      cover.append(image);
    } else {
      cover.classList.remove("has-custom-cover");
      cover.append(createElement("span", "", "✳"));
      cover.append(createElement("strong", "", book.title));
      cover.append(createElement("small", "", book.author.toLocaleUpperCase("ru")));
    }

    const meta = document.querySelector("#book-details-meta");
    meta.replaceChildren();
    [
      `${book.age_rating}`,
      `${book.page_count || 0} стр.`,
      book.language || "Русский",
      book.chapters.length === 1 ? "1 глава" : `${book.chapters.length} глав`,
      `★ ${Number(book.rating || 0).toFixed(1)} (${book.rating_count || 0})`,
    ].forEach((item) => meta.append(createElement("span", "", item)));

    const tags = document.querySelector("#book-details-tags");
    tags.replaceChildren();
    (book.tags || []).forEach((tag) => {
      const button = createElement("button", "catalog-tag", `#${tag}`);
      button.type = "button";
      button.addEventListener("click", () => {
        selectedTag = tag;
        renderTagFilters();
        currentPage = 1;
        filterBooks();
        document.querySelector("#book-details-dialog").close();
        document.querySelector("#popular").scrollIntoView({ behavior: "smooth" });
        location.hash = "popular";
      });
      tags.append(button);
    });

    const chapters = document.querySelector("#book-details-chapters");
    chapters.replaceChildren(createElement("h3", "", "Главы"));
    if (!book.chapters.length) {
      chapters.append(createElement("p", "", "Автор пока не добавил главы."));
    } else {
      const chapterList = createElement("ol", "book-chapter-list");
      book.chapters.forEach((chapter, index) => {
        const item = createElement("li");
        const button = createElement("button", "", `${index + 1}. ${chapter.title}`);
        button.type = "button";
        button.addEventListener("click", () => {
          openReader(book, true, `#book/${book.id}`, index);
          closeDialog(bookDetailsDialog);
        });
        item.append(button);
        chapterList.append(item);
      });
      chapters.append(chapterList);
    }

    const ratingMessage = document.querySelector("#rating-message");
    const ratingControl = document.querySelector("#book-rating-control");
    if (currentUser && book.owner_id !== currentUser.id) {
      ratingMessage.textContent = book.user_rating
        ? "Твоя оценка сохранена"
        : "Оцени книгу один раз, оценку можно изменить";
    } else if (currentUser) {
      ratingMessage.textContent = "Авторы не могут оценивать свои книги";
    } else {
      ratingMessage.textContent = "Войди, чтобы оставить оценку";
    }
    ratingControl.querySelectorAll("[data-rating]").forEach((button) => {
      button.disabled = !currentUser || book.owner_id === currentUser.id;
    });
    renderRatingStars(ratingControl, book.user_rating || book.rating);

    const similar = allBooks
      .filter((item) => String(item.id) !== String(book.id))
      .map((item) => ({
        book: item,
        relevance:
          (item.genre === book.genre ? 2 : 0) +
          (item.tags || []).filter((tag) => (book.tags || []).includes(tag)).length,
      }))
      .filter((item) => item.relevance > 0)
      .sort((a, b) => b.relevance - a.relevance || b.book.rating - a.book.rating)
      .slice(0, 4)
      .map((item) => item.book);
    const similarList = document.querySelector("#similar-books-list");
    similarList.replaceChildren();
    similar.forEach((item) => {
      const button = createElement("button", "similar-book", "");
      button.type = "button";
      button.append(createElement("strong", "", item.title));
      button.append(createElement("span", "", `${item.author} · ${item.genre}`));
      button.addEventListener("click", () => {
        showBookDetails(item.id).catch((error) => showToast(error.message));
      });
      similarList.append(button);
    });
    document.querySelector("#details-read-button").disabled = book.chapters.length === 0;
    document.querySelector("#details-read-button").textContent =
      book.chapters.length ? "Читать онлайн ↗" : "Пока нет глав";
    const bookReportButton=document.querySelector("#details-report-button");
    if(bookReportButton){bookReportButton.onclick=()=>openTargetReport("book",book.id,"книге «"+book.title+"»");}
    const favoriteButton = document.querySelector("#details-favorite-button");
    const isFavorite = favoriteIds.has(String(book.id));
    favoriteButton.textContent = isFavorite ? "Убрать из избранного" : "В избранное";
    favoriteButton.setAttribute("aria-pressed", String(isFavorite));
    openDialog(bookDetailsDialog);
    if (updateHash && location.hash !== `#book/${book.id}`) {
      location.hash = `book/${book.id}`;
    }
  }


async function refreshBookReviews(bookId) {
  const section = document.querySelector("#book-reviews");
  const list = document.querySelector("#book-reviews-list");
  const form = document.querySelector("#book-review-form");
  const message = document.querySelector("#book-review-message");
  const textarea = document.querySelector("#book-review-content");
  const submit = document.querySelector("#book-review-submit");
  if (!section || !list || !form || !textarea || !submit) return;
  try {
    const result = await api(`/api/books/${bookId}/reviews`);
    document.querySelector("#book-reviews-count").textContent = String(result.total || 0);
    list.replaceChildren();
    (result.reviews || []).forEach((review) => {
      const article = createElement("article", "book-review");
      const heading = createElement("div", "book-review__heading");
      heading.append(createElement("strong", "", review.author.display_name || "Читатель"));
      const date = review.updated_at || review.created_at;
      if (date) heading.append(createElement("time", "", new Date(date).toLocaleDateString("ru-RU")));
      article.append(heading, createElement("p", "book-review__content", review.content));
      if (result.my_review && result.my_review.id === review.id) {
        article.append(createElement("small", "book-review__own", "Твой отзыв"));
      }
      list.append(article);
    });
    const own = result.my_review;
    const canReview = currentUser && activeDetailsBook && activeDetailsBook.owner_id !== currentUser.id;
    form.hidden = !canReview;
    if (!currentUser) {
      form.hidden = false;
      textarea.disabled = true;
      submit.disabled = true;
      message.textContent = "Войди, чтобы оставить отзыв";
    } else if (!canReview) {
      form.hidden = true;
    } else {
      textarea.disabled = false;
      submit.disabled = false;
      textarea.value = own?.content || "";
      message.textContent = own ? "Ты можешь изменить свой отзыв" : "От 5 до 1500 символов";
      submit.textContent = own ? "Обновить отзыв" : "Опубликовать отзыв";
    }
    if (!result.reviews?.length) list.append(createElement("p", "book-reviews__empty", "Пока отзывов нет. Стань первым читателем, который поделится впечатлениями."));
  } catch (error) {
    list.replaceChildren(createElement("p", "book-reviews__empty", error.message));
  }
}

async function showBookDetails(bookId, updateHash = true) {
  const existingBook = allBooksById.get(String(bookId));
  let book = existingBook;
  if (!book || !Array.isArray(book.chapters) || !book.chapters.length) {
    book = await fetchBookDetails(bookId);
  }
  if (!book) throw new Error("Книга не найдена.");
  renderBookDetails(book, updateHash);
  await refreshBookReviews(book.id);
}

function readStoredObject(key) {
  try {
    const stored = JSON.parse(localStorage.getItem(key) || "{}");
    return stored && typeof stored === "object" && !Array.isArray(stored) ? stored : {};
  } catch {
    return {};
  }
}

function readReadingLibraryState() {
  const storedState = readStoredObject("biblio-reading-state");
  const legacyProgress = readStoredObject("biblio-reading-progress");
  const state = {};
  for (const [bookId, entry] of Object.entries(storedState)) {
    if (!entry || typeof entry !== "object") continue;
    if (!["reading", "completed"].includes(entry.status)) continue;
    const chapter = Number(entry.chapter);
    state[bookId] = {
      chapter: Number.isInteger(chapter) && chapter >= 0 ? chapter : 0,
      status: entry.status,
      updatedAt: typeof entry.updatedAt === "string" ? entry.updatedAt : "",
    };
  }
  for (const [bookId, chapterValue] of Object.entries(legacyProgress)) {
    if (state[bookId]) continue;
    const chapter = Number(chapterValue);
    if (!Number.isInteger(chapter) || chapter < 0) continue;
    state[bookId] = { chapter, status: "reading", updatedAt: "" };
  }
  return state;
}

let activeGenre = "Все";
let selectedGenres = new Set();
let favoritesOnly = new URLSearchParams(location.search).get("favorites") === "1";
let selectedTag = "";
let currentPage = 1;
const pageSize = 8;
let serverPage = 1;
let serverPageCount = 1;
let serverBookTotal = 0;
let serverGenreCounts = {};
let allBooks = [];
let allBooksById = new Map();
let allBooksByAuthor = new Map();
let searchableTextById = new Map();
const bookDetailRequests = new Map();
let activeDetailsBook = null;
let favoriteIds = new Set(readStoredArray("biblio-favorites"));
let libraryMutationVersion = 0;
let readingLibraryState = readReadingLibraryState();
let searchHistory = readStoredArray("biblio-search-history");
let currentUser = null;
let pendingAvatarData = null;
let editingBookId = null;
let selectedBookCoverFile = null;
let removeExistingBookCover = false;
let authMode = "login";
let activeReaderBook = null;
let activeReaderChapter = 0;
let gameCatalogGames = [];
let activeCatalogGameSlug = "";
let activeGameRoomId = "";
let activeGameRoomSnapshot = "";
let gameRoomSyncPending = false;
let catalogPresenceTimer = 0;
let catalogPresenceToken = "";
let catalogPresenceRequestPending = false;
let readerReturnHash = "#popular";
let toastTimeout;
let activeDialog = null;
const switchingDialogs = new WeakSet();
let confirmResolver = null;
let editingChapters = [];
let editingChapterIndex = -1;
let chapterDraftTimeout = 0;
let chapterDraftChanged = false;
let siteSettings = { ...DEFAULT_SITE_SETTINGS };
let readingSettings = { ...DEFAULT_READING_SETTINGS };
let followedAuthors = new Set(readStoredArray("biblio-followed-authors"));
let pendingAuthorName = "";

async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
    },
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || "Не удалось выполнить запрос.");
  const method = String(options.method || "GET").toUpperCase();
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method) && path !== "/api/logout" && currentUser) {
    scheduleAchievementRefresh();
  }
  return result;
}

async function fetchBookDetails(bookId) {
  const key = String(bookId);
  if (!bookDetailRequests.has(key)) {
    const request = api(`/api/books/${encodeURIComponent(key)}`)
      .then((result) => result.book)
      .finally(() => bookDetailRequests.delete(key));
    bookDetailRequests.set(key, request);
  }
  return bookDetailRequests.get(key);
}

function showToast(message) {
  toast.textContent = message;
  toast.classList.add("is-visible");
  window.clearTimeout(toastTimeout);
  toastTimeout = window.setTimeout(() => toast.classList.remove("is-visible"), 2600);
}

function openDialog(dialogOrId, trigger = document.activeElement) {
  const dialog =
    typeof dialogOrId === "string" ? document.getElementById(dialogOrId) : dialogOrId;
  if (!dialog) return;
  const previous = activeDialog?.open
    ? activeDialog
    : document.querySelector("dialog[open]");
  if (previous && previous !== dialog) {
    dialog.dataset.returnDialog = previous.id;
    switchingDialogs.add(previous);
    previous.close();
  } else if (!previous) {
    dialog.dataset.returnDialog = "";
  }
  if (dialog.id === "chapter-editor-dialog") {
    const opener = trigger instanceof HTMLElement ? trigger : null;
    openChapterEditor(Number(opener?.dataset.chapterIndex ?? -1), false);
  }
  activeDialog = dialog;
  if (!dialog.open) dialog.showModal();
  const backButton = dialog.querySelector("[data-back]");
  if (backButton) backButton.hidden = !dialog.dataset.returnDialog;
  if (dialog.id === "library-sort-dialog") syncFilterDialog();
  const firstField = dialog.querySelector("input:not([type=hidden]), select, textarea, button");
  firstField?.focus({ preventScroll: true });
  if (trigger instanceof HTMLElement && trigger !== document.body) {
    dialog.dataset.returnFocus = trigger.id || "";
  }
}

function closeDialog(dialog, restoreParent = false) {
  const parentId = dialog.dataset.returnDialog;
  if (dialog.open) {
    if (restoreParent && parentId) {
      switchingDialogs.add(dialog);
      if (dialog === readerDialog && location.hash.startsWith("#read/")) {
        history.replaceState(null, "", readerReturnHash);
      }
    }
    dialog.close();
  }
  if (restoreParent && parentId) {
    const parent = document.getElementById(parentId);
    if (parent) {
      activeDialog = parent;
      parent.showModal();
    }
  }
  if (activeDialog === dialog) activeDialog = null;
}

function askForConfirmation(message, title = "Вы уверены?", confirmLabel = "Подтвердить") {
  const previous = activeDialog?.open ? activeDialog : null;
  document.querySelector("#confirm-title").textContent = title;
  document.querySelector("#confirm-message").textContent = message;
  document.querySelector("#confirm-accept").textContent = confirmLabel;
  openDialog(confirmDialog);
  return new Promise((resolve) => {
    confirmResolver = (accepted) => {
      confirmResolver = null;
      closeDialog(confirmDialog);
      if (!accepted && previous?.isConnected && !previous.open) {
        activeDialog = previous;
        previous.showModal();
      }
      resolve(accepted);
    };
  });
}

document.addEventListener("click", (event) => {
  const opener = event.target.closest("[data-open]");
  if (opener) {
    event.preventDefault();
    openDialog(opener.dataset.open, opener);
    return;
  }
  const backButton = event.target.closest("[data-back]");
  if (backButton && activeDialog) {
    const parentId = activeDialog.dataset.returnDialog;
    const parent = parentId && document.getElementById(parentId);
    if (parent) {
      closeDialog(activeDialog);
      activeDialog = parent;
      parent.showModal();
    }
    return;
  }
  const closeButton = event.target.closest("[data-close]");
  if (closeButton) {
    const dialog = closeButton.closest("dialog");
    if (dialog) closeDialog(dialog, Boolean(dialog.dataset.returnDialog));
  }
});

document.querySelectorAll("dialog").forEach((dialog) => {
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    if (dialog.id === "confirm-dialog") {
      confirmResolver?.(false);
      return;
    }
    closeDialog(dialog, Boolean(dialog.dataset.returnDialog));
  });
  dialog.addEventListener("cancel", (event) => {
    if (dialog.id !== "confirm-dialog" && dialog.dataset.returnDialog) {
      event.preventDefault();
      closeDialog(dialog, true);
    }
  });
  dialog.addEventListener("close", () => {
    if (activeDialog === dialog) activeDialog = null;
    if (switchingDialogs.has(dialog)) {
      queueMicrotask(() => switchingDialogs.delete(dialog));
    }
  });
});

document.querySelector("#confirm-cancel").addEventListener("click", () => {
  confirmResolver?.(false);
});
document.querySelector("#confirm-accept").addEventListener("click", () => {
  confirmResolver?.(true);
});
confirmDialog.addEventListener("cancel", () => {
  confirmResolver?.(false);
});
confirmDialog.addEventListener("close", () => {
  confirmResolver?.(false);
});
document.addEventListener("visibilitychange", () => {
  if (!activeCatalogGameSlug) return;
  if (document.hidden) stopCatalogPresence();
  else startCatalogPresence(activeCatalogGameSlug);
});
window.addEventListener("pagehide", stopCatalogPresence);

function filterBooks() {
  const query = searchInput.value.trim().toLocaleLowerCase("ru");
  const cards = [...bookGrid.querySelectorAll(".book-card")];
  // Search text is indexed once when the catalog loads, not on every filter keystroke.
  const ageRating = document.querySelector("#catalog-age").value;
  const language = document.querySelector("#catalog-language").value;
  const length = document.querySelector("#catalog-length").value;
  const minRating = Number(document.querySelector("#catalog-rating").value);
  const filtered = cards.filter((card) => {
    const book = allBooksById.get(card.dataset.bookId);
    if (!book) return false;
    const searchableText = searchableTextById.get(String(book.id)) || "";
    const matchesGenre =
      (activeGenre === "Все" || book.genre === activeGenre) &&
      (!selectedGenres.size || selectedGenres.has(book.genre));
    const matchesFavorites = !favoritesOnly || favoriteIds.has(String(book.id));
    const matchesAge = !ageRating || book.age_rating === ageRating;
    const matchesLanguage =
      !language ||
      (language === "Другой" ? book.language !== "Русский" && book.language !== "English" : book.language === language);
    const matchesLength =
      !length ||
      (length === "short" && book.page_count <= 100) ||
      (length === "medium" && book.page_count > 100 && book.page_count <= 300) ||
      (length === "long" && book.page_count > 300);
    const matchesRating = (Number(book.rating) || 0) >= minRating;
    const matchesTag = !selectedTag || (book.tags || []).includes(selectedTag);
    return (
      matchesGenre &&
      matchesFavorites &&
      matchesAge &&
      matchesLanguage &&
      matchesLength &&
      matchesRating &&
      matchesTag &&
      searchableText.includes(query)
    );
  });

  const sortBy = document.querySelector("#catalog-sort").value;
  filtered.sort((leftCard, rightCard) => {
    const left = allBooksById.get(leftCard.dataset.bookId);
    const right = allBooksById.get(rightCard.dataset.bookId);
    if (sortBy === "title") return left.title.localeCompare(right.title, "ru");
    if (sortBy === "rating") return right.rating - left.rating || right.rating_count - left.rating_count;
    if (sortBy === "newest") return String(right.created_at || "").localeCompare(String(left.created_at || ""));
    return right.rating * Math.log10((right.rating_count || 0) + 1) -
      left.rating * Math.log10((left.rating_count || 0) + 1);
  });

  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  currentPage = Math.min(currentPage, pageCount);
  const usingServerPagination = serverPageCount > 1;
  const visibleCards = usingServerPagination
    ? new Set(filtered)
    : new Set(filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize));
  cards.forEach((card) => {
    card.hidden = !visibleCards.has(card);
  });

  emptyState.hidden = filtered.length > 0;
  const catalogTotal = serverBookTotal || filtered.length;
  document.querySelector("#catalog-result-count").textContent =
    `Найдено книг: ${catalogTotal}${favoritesOnly ? " · избранное" : ""}`;
  const effectivePageCount = serverPageCount > 1 ? serverPageCount : pageCount;
  const effectivePage = serverPageCount > 1 ? serverPage : currentPage;
  document.querySelector("#page-indicator").textContent = `${effectivePage} / ${effectivePageCount}`;
  document.querySelector("#page-previous").disabled = effectivePage <= 1;
  document.querySelector("#page-next").disabled = effectivePage >= effectivePageCount;
  document.querySelector("#catalog-pagination").hidden = effectivePageCount <= 1;
  updateGenreCounts(cards);
}

function updateFavoriteButtons() {
  bookGrid.querySelectorAll(".book-card").forEach((card) => {
    const button = card.querySelector(".heart-button");
    if (!button) return;
    const isFavorite = favoriteIds.has(card.dataset.bookId);
    button.setAttribute("aria-pressed", String(isFavorite));
    button.setAttribute(
      "aria-label",
      `${isFavorite ? "Убрать из" : "Добавить в"} избранное: ${card.dataset.title}`,
    );
  });
}

function updateGenreCounts(cards) {
  const byGenre = new Map();
  if (Object.keys(serverGenreCounts).length) {
    Object.entries(serverGenreCounts).forEach(([genre, count]) => {
      byGenre.set(genre, Number(count) || 0);
    });
  } else {
    cards.forEach((card) => {
      const book = allBooksById.get(card.dataset.bookId);
      if (book) byGenre.set(book.genre, (byGenre.get(book.genre) || 0) + 1);
    });
  }
  const genreList = document.querySelector(".genre-list");
  if (genreList) {
    const existing = new Set(
      [...genreList.querySelectorAll(".genre-chip")].map((button) => button.dataset.genre),
    );
    const availableGenres = new Set([
      ...Object.keys(serverGenreCounts),
      ...allBooks.map((book) => book.genre).filter(Boolean),
    ]);
    [...availableGenres]
      .filter((genre) => genre && !existing.has(genre))
      .sort((left, right) => left.localeCompare(right, "ru"))
      .forEach((genre) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "genre-chip";
        button.dataset.genre = genre;
        button.append(document.createTextNode(genre + " "));
        const counter = document.createElement("span");
        counter.dataset.genreCount = genre;
        counter.textContent = "00";
        button.append(counter);
        genreList.append(button);
      });
  }
  if (favoritesOnly) {
    byGenre.clear();
    cards.forEach((card) => {
      const book = allBooksById.get(card.dataset.bookId);
      if (book && favoriteIds.has(String(book.id))) {
        byGenre.set(book.genre, (byGenre.get(book.genre) || 0) + 1);
      }
    });
  }
  document.querySelectorAll("[data-genre-count]").forEach((counter) => {
    const genre = counter.dataset.genreCount;
    const count = genre === "Все"
      ? [...byGenre.values()].reduce((total, value) => total + value, 0)
      : byGenre.get(genre) || 0;
    counter.textContent = String(count).padStart(2, "0");
  });
}

function renderTagFilters() {
  const tags = [...new Set(allBooks.flatMap((book) => book.tags || []))].sort((a, b) =>
    a.localeCompare(b, "ru"),
  );
  const container = document.querySelector("#catalog-tags");
  container.replaceChildren();
  if (!tags.length) return;
  container.append(createElement("span", "catalog-tags__label", "Темы:"));
  tags.slice(0, 12).forEach((tag) => {
    const button = createElement("button", "catalog-tag", tag);
    button.type = "button";
    button.classList.toggle("is-active", tag === selectedTag);
    button.addEventListener("click", () => {
      selectedTag = selectedTag === tag ? "" : tag;
      currentPage = 1;
      renderTagFilters();
      filterBooks();
    });
    container.append(button);
  });
}

function renderSearchSuggestions(query) {
  const normalizedQuery = query.trim().toLocaleLowerCase("ru");
  const suggestions = new Set();
  if (normalizedQuery) {
    allBooks.forEach((book) => {
      for (const candidate of [book.title, book.author, ...(book.tags || [])]) {
        if (candidate.toLocaleLowerCase("ru").includes(normalizedQuery)) suggestions.add(candidate);
      }
    });
  }
  searchHistory.forEach((item) => suggestions.add(item));
  const datalist = document.querySelector("#search-suggestions");
  datalist.replaceChildren();
  [...suggestions].slice(0, 8).forEach((value) => {
    const option = document.createElement("option");
    option.value = value;
    datalist.append(option);
  });
  renderSearchHistory();
}

function renderSearchHistory() {
  const container = document.querySelector("#search-history");
  container.replaceChildren();
  if (!searchHistory.length || document.activeElement !== searchInput) {
    container.hidden = true;
    return;
  }
  container.hidden = false;
  container.append(createElement("span", "search-history__label", "Недавние запросы:"));
  searchHistory.slice(0, 5).forEach((query) => {
    const button = createElement("button", "search-history__item", query);
    button.type = "button";
    button.addEventListener("click", () => {
      searchInput.value = query;
      currentPage = 1;
      filterBooks();
      renderSearchSuggestions(query);
    });
    container.append(button);
  });
  const clear = createElement("button", "search-history__clear", "Очистить");
  clear.type = "button";
  clear.addEventListener("click", () => {
    searchHistory = [];
    localStorage.removeItem("biblio-search-history");
    renderSearchHistory();
    renderSearchSuggestions(searchInput.value);
  });
  container.append(clear);
}

function saveSearchQuery() {
  const query = searchInput.value.trim();
  if (query.length < 2) return;
  searchHistory = [query, ...searchHistory.filter((item) => item.toLocaleLowerCase("ru") !== query.toLocaleLowerCase("ru"))].slice(0, 8);
  localStorage.setItem("biblio-search-history", JSON.stringify(searchHistory));
  renderSearchSuggestions(query);
}

function persistFavorites() {
  try {
    localStorage.setItem("biblio-favorites", JSON.stringify([...favoriteIds]));
  } catch (error) {
    console.warn("Не удалось сохранить избранное:", error);
  }
}

async function persistLibraryItem(bookId) {
  if (!currentUser) return;
  libraryMutationVersion += 1;
  const key = String(bookId);
  const state = readingLibraryState[key];
  const payload = {
    status: state?.status || "none",
    chapter: Number.isInteger(state?.chapter) ? state.chapter : 0,
    is_favorite: favoriteIds.has(key),
  };
  try {
    await api(`/api/library/${encodeURIComponent(key)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  } catch (error) {
    console.warn("Не удалось синхронизировать личную библиотеку:", error);
  }
}


async function persistMissingLibraryItems(localIds, remoteIds, batchSize = 4) {
  const pending = [...localIds].filter((key) => !remoteIds.has(key));
  for (let index = 0; index < pending.length; index += batchSize) {
    await Promise.all(
      pending.slice(index, index + batchSize).map((key) => persistLibraryItem(key)),
    );
  }
}

function shouldLoadReadingInsights(pathname) {
  return String(pathname || "").replace(/\/+$/, "") === "/library";
}

async function refreshReadingInsights() {
  const panel = document.querySelector("#reading-insights");
  if (!panel || !currentUser) {
    if (panel) panel.hidden = true;
    return;
  }
  try {
    const [stats, recommendations] = await Promise.all([
      api("/api/reading/stats"),
      api("/api/reading/recommendations"),
    ]);
    panel.hidden = false;
    document.querySelector("#reading-stat-completed").textContent = stats.completed_books;
    document.querySelector("#reading-stat-reading").textContent = stats.reading_books;
    document.querySelector("#reading-stat-chapters").textContent = stats.chapters_read;
    document.querySelector("#reading-stat-favorites").textContent = stats.favorite_books;
    const list = document.querySelector("#reading-recommendations-list");
    list.replaceChildren();
    (recommendations.books || []).forEach((book) => {
      const card = createElement("button", "reading-recommendation");
      card.type = "button";
      card.append(createElement("strong", "", book.title));
      card.append(createElement("span", "", `${book.author} · ${book.genre}`));
      card.append(createElement("small", "", `★ ${Number(book.rating || 0).toFixed(1)} · ${book.rating_count || 0} оценок`));
      card.addEventListener("click", () => {
        showBookDetails(book.id).catch((error) => showToast(error.message));
      });
      list.append(card);
    });
    if (!list.children.length) list.append(createElement("p", "library-empty", "Добавь книги в избранное или начни читать — подборка станет точнее."));
  } catch (error) {
    console.warn("Не удалось загрузить читательскую статистику:", error);
  }
}

function loadUserLibraryForPage(pagePath) {
  const task = loadLibraryFromServer(pagePath === "/library");
  if (pagePath === "/library") return task;
  task.catch((error) => {
    console.warn("Не удалось синхронизировать личную библиотеку в фоне:", error);
  });
  return Promise.resolve();
}

async function loadLibraryFromServer(syncMissingItems = true) {
  if (!currentUser) return;
  const ownerKey = "biblio-library-owner-id";
  const previousOwner = localStorage.getItem(ownerKey);
  if (previousOwner && previousOwner !== String(currentUser.id)) {
    favoriteIds = new Set();
    readingLibraryState = {};
    localStorage.setItem("biblio-favorites", "[]");
    persistReadingLibraryState({});
  }
  localStorage.setItem(ownerKey, String(currentUser.id));
  const mutationVersionAtStart = libraryMutationVersion;
  const result = await api("/api/library");
  const hasConcurrentMutations = libraryMutationVersion !== mutationVersionAtStart;
  const remoteIds = new Set();
  for (const item of result.items || []) {
    const key = String(item.book_id);
    remoteIds.add(key);
    if (hasConcurrentMutations) continue;
    if (item.status === "reading" || item.status === "completed") {
      readingLibraryState[key] = {
        chapter: Number.isInteger(item.chapter) && item.chapter >= 0 ? item.chapter : 0,
        status: item.status,
        updatedAt: item.updated_at || "",
      };
    } else {
      delete readingLibraryState[key];
    }
    if (item.is_favorite) favoriteIds.add(key);
    else favoriteIds.delete(key);
  }
  const localIds = new Set([
    ...Object.keys(readingLibraryState),
    ...[...favoriteIds],
  ]);
  const progress = {};
  Object.entries(readingLibraryState).forEach(([bookId, state]) => {
    progress[bookId] = state.chapter;
  });
  persistReadingLibraryState(progress);
  persistFavorites();
  if (syncMissingItems) await persistMissingLibraryItems(localIds, remoteIds);
  updateFavoriteButtons();
  renderReadingLibrary();
  filterBooks();
  if (shouldLoadReadingInsights(location.pathname)) {
    await refreshReadingInsights();
  }
}

function createElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function renderReadingLibrary() {
  const booksById = allBooksById;
  const shelves = [
    {
      id: "reading-now",
      books: Object.entries(readingLibraryState)
        .filter(([, state]) => state.status === "reading")
        .map(([bookId]) => booksById.get(bookId))
        .filter(Boolean),
      emptyId: "reading-now-empty",
      countId: "reading-now-count",
    },
    {
      id: "reading-done",
      books: Object.entries(readingLibraryState)
        .filter(([, state]) => state.status === "completed")
        .map(([bookId]) => booksById.get(bookId))
        .filter(Boolean),
      emptyId: "reading-done-empty",
      countId: "reading-done-count",
    },
    {
      id: "favorites",
      books: [...favoriteIds].map((bookId) => booksById.get(bookId)).filter(Boolean),
      emptyId: "favorites-empty",
      countId: "favorites-count",
    },
  ];

  for (const shelf of shelves) {
    const list = document.querySelector(`#${shelf.id}-list`);
    list.replaceChildren();
    document.querySelector(`#${shelf.countId}`).textContent = String(shelf.books.length);
    document.querySelector(`#${shelf.emptyId}`).hidden = shelf.books.length > 0;
    for (const book of shelf.books) {
      const bookId = String(book.id);
      const state = readingLibraryState[bookId];
      const chapterCount = Array.isArray(book.chapters)
        ? book.chapters.length
        : Number(book.chapter_count) || 0;
      const chapter = state ? Math.min(state.chapter, Math.max(chapterCount - 1, 0)) : 0;
      const card = createElement("article", "library-book");
      const copy = createElement("div", "library-book__copy");
      const title = createElement("h3", "", book.title);
      const meta = createElement("p", "library-book__meta", `${book.author} · ${book.genre}`);
      copy.append(title, meta);

      if (shelf.id === "reading-now" || (shelf.id === "favorites" && state?.status === "reading")) {
        const progress = createElement("div", "library-book__progress");
        const label = createElement(
          "span",
          "",
          chapterCount
            ? `Глава ${chapter + 1} из ${chapterCount} · ${Math.round(((chapter + 1) / chapterCount) * 100)}%`
            : "Прогресс чтения сохранён",
        );
        const meter = document.createElement("progress");
        meter.max = 100;
        meter.value = chapterCount ? Math.round(((chapter + 1) / chapterCount) * 100) : 0;
        progress.append(label, meter);
        copy.append(progress);
      } else if (shelf.id === "reading-done") {
        copy.append(createElement("span", "library-book__status", "Прочитано"));
      }

      const actions = createElement("div", "library-book__actions");
      const openButton = createElement(
        "button",
        "button button--primary",
        shelf.id === "reading-now" || (shelf.id === "favorites" && state?.status === "reading")
          ? "Продолжить чтение"
          : shelf.id === "reading-done" || state?.status === "completed"
            ? "Перечитать"
            : "Читать",
      );
      openButton.type = "button";
      openButton.addEventListener("click", () => {
        if (shelf.id === "reading-done" || state?.status === "completed") {
          setBookCompleted(book, false, true);
        }
        openBookById(book.id, true).catch((error) => showToast(error.message));
      });
      actions.append(openButton);

      if (shelf.id === "reading-done") {
        const moveButton = createElement("button", "button button--secondary", "Вернуть в «Читаю сейчас»");
        moveButton.type = "button";
        moveButton.addEventListener("click", () => {
          setBookCompleted(book, false);
          showToast("Книга возвращена в «Читаю сейчас»");
        });
        actions.append(moveButton);
      }
      if (shelf.id === "favorites") {
        const removeButton = createElement("button", "row-button row-button--delete", "Убрать из избранного");
        removeButton.type = "button";
        removeButton.addEventListener("click", () => {
          favoriteIds.delete(bookId);
          libraryMutationVersion += 1;
          persistFavorites();
          persistLibraryItem(bookId);
          updateFavoriteButtons();
          renderReadingLibrary();
          showToast("Книга удалена из избранного");
        });
        actions.append(removeButton);
      }

      card.append(copy, actions);
      list.append(card);
    }
  }
}

function createCatalogCard(book) {
  const card = createElement("article", "book-card user-book-card");
  card.dataset.bookId = String(book.id);
  card.dataset.genre = book.genre;
  card.dataset.title = book.title;
  card.dataset.author = book.author;

  const cover = createElement("div", "book-cover cover--user");
  const colorByGenre = {
    "Романы": "#b87561",
    "Фантастика": "#465f72",
    "Нон-фикшн": "#78836c",
    "Детективы": "#55504d",
    "Поэзия": "#856b83",
    "Другое": "#737a69",
  };
  cover.style.backgroundColor = colorByGenre[book.genre] || colorByGenre.Другое;
  if (book.cover_url) {
    const image = document.createElement("img");
    image.className = "book-cover__image";
    image.src = book.cover_url;
    image.alt = `Обложка книги «${book.title}»`;
    image.loading = "lazy";
    image.decoding = "async";
    cover.classList.add("book-cover--custom");
    cover.append(image);
  } else {
    cover.append(createElement("span", "cover-label cover-label--light", "книга читателя"));
    cover.append(createElement("span", "user-cover-mark", "✳"));
    cover.append(createElement("span", "cover-title", book.title));
    cover.append(createElement("span", "cover-author", book.author.toLocaleUpperCase("ru")));
  }
  const favoriteButton = createElement("button", "heart-button", "♡");
  favoriteButton.type = "button";
  cover.append(favoriteButton);

  const info = createElement("div", "book-info");
  const meta = createElement("div");
  meta.append(createElement("span", "book-category", `${book.genre} · ${book.age_rating}`));
  meta.append(
    createElement(
      "span",
      "book-rating",
      book.rating_count ? `★ ${Number(book.rating).toFixed(1)}` : "Новая книга",
    ),
  );
  const title = createElement("button", "book-title-link", book.title);
  title.type = "button";
  title.dataset.bookId = String(book.id);
  info.append(meta, title, createElement("p", "", book.author));

  const buy = createElement("div", "book-buy");
  buy.append(createElement("strong", "", "Бесплатно"));
  const detailsButton = createElement("button", "book-details-button", "Подробнее");
  detailsButton.type = "button";
  detailsButton.dataset.bookId = String(book.id);
  buy.append(detailsButton);
  info.append(buy);
  card.append(cover, info);
  return card;
}

function persistReadingLibraryState(progress) {
  try {
    localStorage.setItem("biblio-reading-progress", JSON.stringify(progress));
    localStorage.setItem("biblio-reading-state", JSON.stringify(readingLibraryState));
  } catch (error) {
    console.warn("Не удалось сохранить прогресс чтения:", error);
  }
}

function saveReadingPosition(book) {
  const bookId = String(book.id);
  const progress = readStoredObject("biblio-reading-progress");
  progress[bookId] = activeReaderChapter;
  const previous = readingLibraryState[bookId];
  readingLibraryState[bookId] = {
    chapter: activeReaderChapter,
    status: previous?.status === "completed" ? "completed" : "reading",
    updatedAt: new Date().toISOString(),
  };
  persistReadingLibraryState(progress);
  renderReadingLibrary();
  persistLibraryItem(bookId);
}

function setBookCompleted(book, completed, restart = false) {
  const bookId = String(book.id);
  const chapterCount = Array.isArray(book.chapters)
    ? book.chapters.length
    : Number(book.chapter_count) || 0;
  const chapter = completed
    ? Math.max(0, chapterCount - 1)
    : restart
      ? 0
      : Math.min(readingLibraryState[bookId]?.chapter ?? 0, Math.max(0, chapterCount - 1));
  readingLibraryState[bookId] = {
    chapter,
    status: completed ? "completed" : "reading",
    updatedAt: new Date().toISOString(),
  };
  const progress = readStoredObject("biblio-reading-progress");
  progress[bookId] = chapter;
  persistReadingLibraryState(progress);
  persistLibraryItem(bookId);
  if (activeReaderBook && String(activeReaderBook.id) === bookId) {
    activeReaderChapter = chapter;
    renderReaderChapter();
  }
  renderReadingLibrary();
}

function resolveReaderChapterIndex(requestedChapter, chapterCount) {
  const count = Math.max(0, Math.trunc(Number(chapterCount) || 0));
  if (count === 0) return 0;
  const candidate = Number(requestedChapter);
  const index = Number.isFinite(candidate) ? Math.trunc(candidate) : 0;
  return Math.min(Math.max(index, 0), count - 1);
}

function renderReaderChapter() {
  if (!activeReaderBook) return;
  const chapters = activeReaderBook.chapters;
  activeReaderChapter = resolveReaderChapterIndex(activeReaderChapter, chapters.length);
  const chapter = chapters[activeReaderChapter];
  if (!chapter) return;
  const chapterList = document.querySelector("#reader-chapters");
  const section = createElement("section", "reader-chapter");
  const title = createElement("h3", "", chapter.title);
  const content = createElement("p", "", chapter.content);
  content.style.contentVisibility = "auto";
  content.style.containIntrinsicSize = "auto 800px";
  section.append(title, content);
  chapterList.replaceChildren(section);
  chapterList.closest(".reader-chapter-list")?.scrollTo({ top: 0, behavior: "auto" });

  const chapterCount = chapters.length;
  document.querySelector("#reader-progress-label").textContent =
    `Глава ${activeReaderChapter + 1} из ${chapterCount}`;
  document.querySelector("#reader-progress").value =
    Math.round(((activeReaderChapter + 1) / chapterCount) * 100);
  document.querySelector("#reader-chapter-count").textContent =
    `${activeReaderChapter + 1} / ${chapterCount}`;
  document.querySelector("#previous-chapter").disabled = activeReaderChapter === 0;
  document.querySelector("#next-chapter").disabled = activeReaderChapter === chapterCount - 1;
  const isCompleted = readingLibraryState[String(activeReaderBook.id)]?.status === "completed";
  const isLastChapter = activeReaderChapter === chapters.length - 1;
  document.querySelector("#reader-mark-read").hidden = isCompleted || !isLastChapter;
  document.querySelector("#reader-mark-unread").hidden = !isCompleted;
  saveReadingPosition(activeReaderBook);
}


async function refreshReaderBookmarks() {
  const panel = document.querySelector("#reader-bookmarks");
  const list = document.querySelector("#reader-bookmarks-list");
  if (!panel || !list) return;
  if (!currentUser || !activeReaderBook) {
    panel.hidden = true;
    readerDialog.classList.add("reader-dialog--no-bookmarks");
    list.replaceChildren();
    return;
  }
  const bookId = String(activeReaderBook.id);
  panel.hidden = false;
  readerDialog.classList.remove("reader-dialog--no-bookmarks");
  list.setAttribute("aria-busy", "true");
  try {
    const result = await api(`/api/books/${bookId}/bookmarks`);
    if (String(activeReaderBook?.id) !== bookId || !readerDialog.open) return;
    list.replaceChildren();
    result.bookmarks.forEach((bookmark) => {
      const chapterIndex = Number(bookmark.chapter);
      const chapterCount = activeReaderBook?.chapters?.length || 0;
      if (!Number.isInteger(chapterIndex) || chapterIndex < 0 || chapterIndex >= chapterCount) return;
      const row = createElement("div", "reader-bookmark-row");
      const open = createElement("button", "reader-bookmark-open", `Глава ${chapterIndex + 1}`);
      open.type = "button";
      open.addEventListener("click", () => {
        if (String(activeReaderBook?.id) !== bookId) return;
        activeReaderChapter = chapterIndex;
        renderReaderChapter();
        document.querySelector(".reader-chapter-list")?.scrollTo({ top: 0, behavior: "smooth" });
      });
      row.append(open);
      if (bookmark.note) row.append(createElement("span", "reader-bookmark-note", bookmark.note));
      const remove = createElement("button", "reader-bookmark-remove", "Удалить");
      remove.type = "button";
      remove.setAttribute("aria-label", `Удалить закладку на главу ${chapterIndex + 1}`);
      remove.addEventListener("click", async () => {
        if (String(activeReaderBook?.id) !== bookId) return;
        const release = beginButtonAction(remove);
        if (!release) return;
        try {
          await api(`/api/books/${bookId}/bookmarks`, {
            method: "DELETE",
            body: JSON.stringify({ chapter: chapterIndex }),
          });
          if (String(activeReaderBook?.id) === bookId && readerDialog.open) {
            await refreshReaderBookmarks();
            showToast("Закладка удалена");
          }
        } catch (error) {
          showToast(error.message);
        } finally {
          release();
        }
      });
      row.append(remove);
      list.append(row);
    });
    if (!list.children.length) list.append(createElement("p", "reader-bookmarks-empty", "Сохраняй главы, к которым захочешь вернуться."));
  } catch (error) {
    if (String(activeReaderBook?.id) === bookId && readerDialog.open) {
      list.replaceChildren(createElement("p", "reader-bookmarks-empty", error.message));
    }
  } finally {
    if (String(activeReaderBook?.id) === bookId) list.removeAttribute("aria-busy");
  }
}

async function openReader(book, updateHash = true, returnHash = null, chapterIndex = null) {
  if (!book || !Array.isArray(book.chapters) || !book.chapters.length) {
    showToast("В этой книге пока нет глав для чтения.");
    return;
  }
  activeReaderBook = book;
  document.querySelector("#reader-title").textContent = book.title;
  document.querySelector("#reader-author").textContent =
    `${book.author} · ${book.genre} · ${book.age_rating}`;
  document.querySelector("#reader-description").textContent =
    book.description || "Автор пока не добавил описание.";
  const progress = readStoredObject("biblio-reading-progress");
  const savedState = readingLibraryState[String(book.id)];
  const requestedChapter =
    chapterIndex ?? savedState?.chapter ?? progress[String(book.id)] ?? 0;
  activeReaderChapter = resolveReaderChapterIndex(requestedChapter, book.chapters.length);
  readerReturnHash =
    returnHash || (location.hash.startsWith("#book/") ? location.hash : `${location.pathname}${location.search}`);
  renderReaderChapter();
  openDialog(readerDialog);
  if (updateHash && location.hash !== `#read/${book.id}`) {
    location.hash = `read/${book.id}`;
  }
  void refreshReaderBookmarks();
}

async function openBookById(bookId, updateHash = false) {
  if (readerDialog.open && activeReaderBook?.id === bookId) return;
  if (readerDialog.open && activeReaderBook?.id === Number(bookId)) return;
  const book = await fetchBookDetails(bookId);
  await openReader(book, updateHash);
}

function closeReaderRoute() {
  if (switchingDialogs.has(readerDialog)) return;
  if (!location.hash.startsWith("#read/")) return;
  history.replaceState(null, "", readerReturnHash);
  if (readerReturnHash.startsWith("#book/")) {
    showBookDetails(decodeURIComponent(readerReturnHash.slice("#book/".length)), false)
      .catch((error) => showToast(error.message));
  }
}

function resolveReaderTheme(storedTheme, legacyTheme) {
  if (["site", "light", "sepia", "dark"].includes(storedTheme)) return storedTheme;
  if (legacyTheme === "sepia" || legacyTheme === "dark") return legacyTheme;
  return DEFAULT_READING_SETTINGS.theme;
}

function readAppearance() {
  const legacy = readStoredObject("biblio-appearance");
  const storedReading = readStoredObject("biblio-reading-settings");
  readingSettings = {
    theme: resolveReaderTheme(storedReading.theme, legacy.theme),
    font: ["serif", "sans"].includes(storedReading.font) ? storedReading.font : DEFAULT_READING_SETTINGS.font,
    font_size: Math.max(16, Math.min(28, Number(storedReading.font_size ?? legacy.font_size) || 19)),
    line_height: Math.max(1.4, Math.min(2.4, Number(storedReading.line_height ?? legacy.line_height) || 1.8)),
    width: ["narrow", "standard", "wide"].includes(storedReading.width)
      ? storedReading.width
      : DEFAULT_READING_SETTINGS.width,
  };
  const storedSite = readStoredObject("biblio-site-settings");
  siteSettings = {
    theme: ["light", "sepia", "dark"].includes(storedSite.theme)
      ? storedSite.theme
      : ["light", "sepia", "dark"].includes(legacy.theme)
        ? legacy.theme
        : DEFAULT_SITE_SETTINGS.theme,
    language: "ru",
    email_digest: Boolean(storedSite.email_digest),
    push: Boolean(storedSite.push),
    reading_reminders: Boolean(storedSite.reading_reminders),
  };
  applySiteTheme();
  applyReadingSettings();
  fillSiteSettingsForm();
}

function applySiteTheme() {
  document.documentElement.dataset.theme = siteSettings.theme;
  document.querySelector("#site-settings-form").elements.theme.value = siteSettings.theme;
}

function applyReadingSettings() {
  document.documentElement.dataset.readerTheme = readingSettings.theme;
  document.documentElement.dataset.readerFont = readingSettings.font;
  document.documentElement.style.setProperty("--reader-font-size", `${readingSettings.font_size}px`);
  document.documentElement.style.setProperty("--reader-line-height", readingSettings.line_height);
  document.documentElement.style.setProperty(
    "--reader-column-width",
    { narrow: "480px", standard: "600px", wide: "760px" }[readingSettings.width],
  );
  const form = document.querySelector("#reading-settings-form");
  form.elements.theme.value = readingSettings.theme;
  form.elements.font.value = readingSettings.font;
  form.elements.font_size.value = readingSettings.font_size;
  form.elements.line_height.value = String(Math.round(readingSettings.line_height * 10));
  form.elements.width.value = readingSettings.width;
  document.querySelector("#font-size-value").textContent = `${readingSettings.font_size} px`;
  document.querySelector("#line-height-value").textContent =
    Number(readingSettings.line_height).toFixed(1);
  applyReadingPreview(readingSettings);
}

function applyReadingPreview(settings) {
  const preview = document.querySelector("#reading-preview");
  preview.dataset.readerTheme = settings.theme;
  preview.dataset.readerFont = settings.font;
  preview.dataset.readerWidth = settings.width;
  preview.style.setProperty("--preview-font-size", `${settings.font_size}px`);
  preview.style.setProperty("--preview-line-height", settings.line_height);
  preview.style.setProperty(
    "--preview-width",
    { narrow: "75%", standard: "90%", wide: "100%" }[settings.width],
  );
  document.querySelector("#font-size-value").textContent = `${settings.font_size} px`;
  document.querySelector("#line-height-value").textContent = Number(settings.line_height).toFixed(1);
}

function fillSiteSettingsForm() {
  const form = document.querySelector("#site-settings-form");
  form.elements.theme.value = siteSettings.theme;
  form.elements.language.value = siteSettings.language;
  for (const name of ["email_digest", "push", "reading_reminders"]) {
    form.elements[name].checked = Boolean(siteSettings[name]);
  }
}

function syncFilterDialog() {
  const form = document.querySelector("#library-sort-form");
  form.elements.age.value = document.querySelector("#catalog-age").value;
  form.elements.rating.value = document.querySelector("#catalog-rating").value;
  form.elements.length.value = document.querySelector("#catalog-length").value;
  form.elements.sort.value = document.querySelector("#catalog-sort").value;
  const active = selectedGenres.size ? selectedGenres : activeGenre === "Все" ? new Set() : new Set([activeGenre]);
  form.querySelectorAll('input[name="genre"]').forEach((input) => {
    input.checked = active.has(input.value);
  });
}

function showAuthor(authorName) {
  pendingAuthorName = authorName;
  const authorBooks = allBooksByAuthor.get(authorName) || [];
  const avatar = document.querySelector("#author-dialog-avatar");
  avatar.textContent = authorName.trim().charAt(0).toLocaleUpperCase("ru");
  document.querySelector("#author-dialog-name").textContent = authorName;
  document.querySelector("#author-dialog-bio").textContent =
    `Автор опубликованных книг Biblio · ${authorBooks.length} ${authorBooks.length === 1 ? "книга" : authorBooks.length < 5 ? "книги" : "книг"}`;
  const followButton = document.querySelector("#follow-author-button");
  const followed = followedAuthors.has(authorName);
  followButton.textContent = followed ? "Вы подписаны" : "Подписаться на автора";
  followButton.setAttribute("aria-pressed", String(followed));
  const list = document.querySelector("#author-books-list");
  list.replaceChildren();
  authorBooks.forEach((book) => {
    const button = createElement("button", "similar-book", "");
    button.type = "button";
    button.append(createElement("strong", "", book.title));
    button.append(createElement("span", "", `${book.genre} · ${book.age_rating}`));
    button.addEventListener("click", () => {
      showBookDetails(book.id).catch((error) => showToast(error.message));
    });
    list.append(button);
  });
  openDialog("author-dialog");
}

function downloadBook(book) {
  const contents = book.chapters
    .map((chapter, index) => `Глава ${index + 1}. ${chapter.title}\n\n${chapter.content}`)
    .join("\n\n");
  const blob = new Blob(
    [`${book.title}\n${book.author}\n\n${contents}`],
    { type: "text/plain;charset=utf-8" },
  );
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${book.title.replace(/[\\/:*?"<>|]/g, "-")}.txt`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function setGenre(genre) {
  activeGenre = genre;
  selectedGenres.clear();
  currentPage = 1;
  document.querySelectorAll(".genre-chip").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.genre === genre);
  });
  refreshPublishedBooks(1).catch((error) => showToast(error.message));
}

function renderPublishedAuthors(authorRows = null) {
  const container = document.querySelector("#published-author-list");
  if (!container) return;
  let authors;
  if (Array.isArray(authorRows)) {
    authors = authorRows
      .filter((author) => Number.isInteger(Number(author.id)) && author.display_name)
      .sort((a, b) => {
        if (Number.isFinite(Number(a.daily_rank)) && Number.isFinite(Number(b.daily_rank))) {
          return Number(a.daily_rank) - Number(b.daily_rank);
        }
        return Number(b.book_count || 0) - Number(a.book_count || 0)
          || String(a.display_name).localeCompare(String(b.display_name), "ru");
      });
  } else {
    const byOwner = new Map();
    allBooks.forEach((book) => {
      const ownerId = Number(book.owner_id);
      if (!ownerId) return;
      const current = byOwner.get(ownerId) || {
        id: ownerId,
        display_name: book.author || "Автор Biblio",
        book_count: 0,
        author_names: [],
      };
      current.book_count += 1;
      if (book.author && !current.author_names.includes(book.author)) current.author_names.push(book.author);
      byOwner.set(ownerId, current);
    });
    authors = [...byOwner.values()].sort((a, b) => b.book_count - a.book_count
      || a.display_name.localeCompare(b.display_name, "ru"));
  }
  container.replaceChildren();
  if (!authors.length) {
    container.append(createElement(
      "p",
      "author-empty",
      "Пока нет опубликованных книг. Здесь появятся настоящие авторы, когда пользователи поделятся своими историями.",
    ));
    return;
  }
  authors.forEach((author, index) => {
    const card = createElement("a", "author-card");
    card.href = author.id ? `/users/${author.id}` : "#popular";
    const avatar = createElement(
      "span",
      `author-avatar avatar--${["one", "two", "three", "four"][index % 4]}`,
    );
    const fallback = String(author.display_name || "B").trim().charAt(0).toLocaleUpperCase("ru") || "B";
    if (author.avatar_url) {
      const image = document.createElement("img");
      image.alt = "";
      image.loading = "lazy"; image.decoding = "async";
      image.addEventListener("error", () => {
        avatar.replaceChildren();
        avatar.textContent = fallback;
      }, { once: true });
      avatar.append(image);
      image.src = author.avatar_url;
    } else {
      avatar.textContent = fallback;
    }
    const details = createElement("span");
    const count = Number(author.book_count) || 0;
    const label = count === 1 ? "опубликованная книга" : count < 5 ? "опубликованные книги" : "опубликованных книг";
    details.append(createElement("strong", "", author.display_name), createElement("small", "", `${count} ${label}`));
    const aliases = (author.author_names || []).filter((name) => name && name !== author.display_name);
    if (aliases.length) details.append(createElement("small", "author-card__aliases", `Подпись в книгах: ${aliases.slice(0, 2).join(", ")}`));
    card.append(avatar, details, createElement("span", "author-arrow", "↗"));
    container.append(card);
  });
}

async function refreshPublishedAuthors() {
  const container = document.querySelector("#published-author-list");
  if (!container) return;
  try {
    const result = await api("/api/authors?daily=1");
    renderPublishedAuthors(result.authors || []);
  } catch (error) {
    console.warn("Не удалось загрузить список авторов:", error);
    renderPublishedAuthors();
  }
}

async function refreshPublishedBooks(page = serverPage) {
  const params = new URLSearchParams({
    page: String(page),
    limit: String(pageSize),
    q: searchInput.value.trim(),
    genre: activeGenre,
    genres: [...selectedGenres].join(","),
    sort: document.querySelector("#catalog-sort").value,
  });
  const data = await api(`/api/books?${params.toString()}`);
  const books = data.books || [];
  serverPage = Number(data.page) || 1;
  serverPageCount = Number(data.pages) || 1;
  serverBookTotal = Number(data.total) || books.length;
  serverGenreCounts = data.genre_counts || {};
  allBooks = books;
  allBooksById = new Map(books.map((book) => [String(book.id), book]));
  searchableTextById = new Map(
    books.map((book) => [
      String(book.id),
      [book.title, book.author, book.description || "", ...(book.tags || [])]
        .join(" ")
        .toLocaleLowerCase("ru"),
    ]),
  );
  allBooksByAuthor = new Map();
  books.forEach((book) => {
    const author = String(book.author || "").trim();
    if (!author) return;
    const authorBooks = allBooksByAuthor.get(author) || [];
    authorBooks.push(book);
    allBooksByAuthor.set(author, authorBooks);
  });
  renderPublishedAuthors();
  bookGrid.replaceChildren();
  books.forEach((book) => bookGrid.append(createCatalogCard(book)));
  renderTagFilters();
  updateFavoriteButtons();
  renderReadingLibrary();
  filterBooks();
}

function renderChapterEditorList() {
  chapterEditorList.replaceChildren();
  editingChapters.forEach((chapter, index) => {
    const row = createElement("article", "chapter-summary");
    const title = createElement("strong", "", chapter.title || `Глава ${index + 1}`);
    const status = createElement(
      "small",
      "",
      chapter.content.trim() ? "Черновик сохранён в форме" : "Текст пока не добавлен",
    );
    const edit = createElement("button", "row-button", "Редактировать");
    edit.type = "button";
    edit.dataset.open = "chapter-editor-dialog";
    edit.dataset.chapterIndex = String(index);
    edit.setAttribute("aria-controls", "chapter-editor-dialog");
    const remove = createElement("button", "row-button row-button--delete", "Удалить");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      if (!(await askForConfirmation(`Удалить главу «${chapter.title}»?`, "Удалить главу?"))) return;
      editingChapters.splice(index, 1);
      renderChapterEditorList();
    });
    row.append(title, status, edit, remove);
    chapterEditorList.append(row);
  });
}

function openChapterEditor(index = -1, show = true) {
  editingChapterIndex = index;
  const chapter = editingChapters[index] || {
    title: `Глава ${editingChapters.length + 1}`,
    content: "",
  };
  const storedDraft = readStoredObject("biblio-chapter-draft");
  const draftMatches =
    storedDraft.bookId === (editingBookId || `new-${currentUser?.id || "guest"}`) &&
    storedDraft.chapterIndex === index;
  chapterEditorForm.elements.title.value = draftMatches ? storedDraft.title : chapter.title;
  chapterEditorForm.elements.content.value = draftMatches ? storedDraft.content : chapter.content;
  document.querySelector("#chapter-editor-title").textContent =
    index < 0 ? "Новая глава" : "Редактировать главу";
  document.querySelector("#chapter-autosave-status").textContent = draftMatches
    ? "Черновик восстановлен"
    : "";
  chapterDraftChanged = false;
  if (show) openDialog(chapterEditorDialog);
}

function persistChapterDraft() {
  localStorage.setItem(
    "biblio-chapter-draft",
    JSON.stringify({
      bookId: editingBookId || `new-${currentUser?.id || "guest"}`,
      chapterIndex: editingChapterIndex,
      title: chapterEditorForm.elements.title.value,
      content: chapterEditorForm.elements.content.value,
    }),
  );
  chapterDraftChanged = false;
  document.querySelector("#chapter-autosave-status").textContent =
    "Черновик автоматически сохранён на этом устройстве";
}

function hasUnsavedChapterDraft() {
  const draft = readStoredObject("biblio-chapter-draft");
  if (!editingBookId || draft.bookId !== editingBookId) return false;
  const chapter = editingChapters[draft.chapterIndex] || {};
  return chapter.title !== draft.title || chapter.content !== draft.content;
}

async function compressBookCoverImage(file) {
  if (!file || !/^image\/(jpeg|png|webp)$/.test(file.type)) {
    throw new Error("Выбери обложку в формате JPG, PNG или WebP.");
  }
  if (file.size > 12 * 1024 * 1024) {
    throw new Error("Исходная обложка слишком большая (максимум 12 МБ).");
  }
  let bitmap;
  try {
    bitmap = await createImageBitmap(file);
  } catch {
    throw new Error("Не удалось открыть изображение обложки.");
  }
  if (bitmap.width * bitmap.height > 25_000_000) {
    bitmap.close();
    throw new Error("Разрешение обложки слишком большое.");
  }
  const scale = Math.min(1, 1200 / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const context = canvas.getContext("2d");
  context.fillStyle = "#ffffff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  let blob = null;
  for (let quality = 0.86; quality >= 0.46; quality -= 0.1) {
    blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
    if (blob && blob.size <= 400 * 1024) break;
  }
  if (!blob || blob.size > 400 * 1024) {
    throw new Error("Не удалось сжать обложку до 400 КБ. Выбери изображение поменьше.");
  }
  return await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("Не удалось прочитать обложку."));
    reader.readAsDataURL(blob);
  });
}

function resetBookForm() {
  bookForm.elements.custom_genre.value = "";
  bookForm.elements.custom_genre.hidden = true;
  bookForm.elements.custom_genre.required = false;
  editingBookId = null;
  editingChapters = [];
  selectedBookCoverFile = null;
  removeExistingBookCover = false;
  bookForm.reset();
  document.querySelector("#book-cover-preview").hidden = true;
  document.querySelector("#book-cover-preview-image").removeAttribute("src");
  renderChapterEditorList();
  document.querySelector("#editor-title").textContent = "Создать книгу";
  document.querySelector("#cancel-edit").hidden = true;
  bookForm.dataset.initialState = "";
}

function fillBookForm(book) {
  editingBookId = book.id;
  selectedBookCoverFile = null;
  removeExistingBookCover = false;
  bookForm.elements.cover_file.value = "";
  const coverPreview = document.querySelector("#book-cover-preview");
  const coverPreviewImage = document.querySelector("#book-cover-preview-image");
  if (book.cover_url) {
    coverPreviewImage.src = book.cover_url;
    coverPreview.hidden = false;
  } else {
    coverPreviewImage.removeAttribute("src");
    coverPreview.hidden = true;
  }
  for (const [name, value] of Object.entries({
    title: book.title,
    author: book.author,
    genre: book.genre,
    age_rating: book.age_rating,
    language: book.language,
    tags: book.tags.join(", "),
    description: book.description,
  })) {
    bookForm.elements[name].value = value;
  }
  editingChapters = book.chapters.map(({ title, content }) => ({ title, content }));
  renderChapterEditorList();
  bookForm.dataset.initialState = JSON.stringify({
    fields: [...new FormData(bookForm).entries()],
    chapters: editingChapters,
    coverFile: null,
    removeCover: false,
  });
  document.querySelector("#editor-title").textContent = "Редактировать книгу";
  document.querySelector("#cancel-edit").hidden = false;
  document.querySelector("#book-editor").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderMyBooks(books) {
  myBooksList.replaceChildren();
  document.querySelector("#my-books-count").textContent = String(books.length);
  myBooksEmpty.hidden = books.length > 0;
  books.forEach((book) => {
    const row = createElement("article", "my-book-row");
    const title = createElement("div", "my-book-row__title");
    title.append(createElement("strong", "", book.title));
    title.append(
      createElement(
        "small",
        "",
        `${book.author} · ${book.genre} · ${book.chapters.length} ${
          book.chapters.length === 1 ? "глава" : "глав"
        }`,
      ),
    );
    const status = createElement(
      "span",
      `book-status${book.status === "published" ? " book-status--published" : ""}`,
      book.status === "published" ? "Опубликована" : "Черновик",
    );
    const edit = createElement("button", "row-button", "Редактировать");
    edit.type = "button";
    edit.addEventListener("click", () => fillBookForm(book));
    const remove = createElement("button", "row-button row-button--delete", "Удалить");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      if (!(await askForConfirmation(
        `Удалить книгу «${book.title}»? Это действие нельзя отменить.`,
        "Удалить книгу?",
      ))) return;
      try {
        await api(`/api/books/${book.id}`, { method: "DELETE" });
        if (editingBookId === book.id) {
          const draft = readStoredObject("biblio-chapter-draft");
          if (draft.bookId === book.id) localStorage.removeItem("biblio-chapter-draft");
          resetBookForm();
        }
        await refreshMyBooks();
        await refreshPublishedBooks();
        showToast("Книга удалена");
      } catch (error) {
        showToast(error.message);
      }
    });
    row.append(title, status, edit, remove);
    myBooksList.append(row);
  });
}

async function refreshMyBooks() {
  const { books } = await api("/api/my/books");
  renderMyBooks(books);
}

function updateAccountUI() {
  const isLoggedIn = Boolean(currentUser);
  accountButton.textContent = isLoggedIn ? currentUser.display_name : "Войти";
  accountButton.setAttribute(
    "aria-label",
    isLoggedIn ? `Аккаунт: ${currentUser.display_name}` : "Войти в аккаунт",
  );
  accountButton.setAttribute("aria-controls", isLoggedIn ? "profile-dialog" : "auth-dialog");
  accountButton.dataset.open = isLoggedIn ? "profile-dialog" : "auth-dialog";
  librarySection.hidden = !isLoggedIn;
  libraryNavLink.hidden = false;
  document.querySelector("#account-settings-card").hidden = !isLoggedIn;
  applyPageLayout();
  if (!isLoggedIn) return;

  document.querySelector("#profile-name").textContent = currentUser.display_name;
  document.querySelector("#profile-email").textContent = currentUser.email;
  document.querySelector("#profile-bio").textContent = currentUser.bio || "Пока без описания";
  ["#profile-avatar", "#profile-dialog-avatar"].forEach((selector) => {
    const avatar = document.querySelector(selector);
    if (!avatar) return;
    avatar.replaceChildren();
    const fallbackText =
      currentUser.display_name.trim().charAt(0).toLocaleUpperCase("ru") || "B";
    if (currentUser.avatar_url) {
      const image = document.createElement("img");
      image.alt = "Аватар профиля";
      image.decoding = "async";
      image.loading = "lazy"; image.decoding = "async";
      image.addEventListener(
        "error",
        () => {
          avatar.replaceChildren();
          avatar.textContent = fallbackText;
        },
        { once: true },
      );
      avatar.append(image);
      image.src = currentUser.avatar_url;
    } else {
      avatar.textContent = fallbackText;
    }
  });
  const profileForm = document.querySelector("#profile-form");
  profileForm.elements.display_name.value = currentUser.display_name;
  profileForm.elements.email.value = currentUser.email;
  profileForm.elements.bio.value = currentUser.bio || "";
}

function renderGameCatalogCards() {
  const list = document.querySelector("#game-catalog-list");
  if (!list) return;
  list.replaceChildren();
  if (!gameCatalogGames.length) {
    list.append(createElement("p", "empty-state", "В каталоге пока нет игр."));
    return;
  }
  gameCatalogGames.forEach((game) => list.append(createGameCatalogCard(game)));
}

function createGameCatalogCard(game) {
  const card = createElement("button", "game-catalog-card", "");
  card.type = "button";
  card.dataset.slug = game.slug;
  card.setAttribute("aria-label", `Открыть игру: ${game.title}`);
  const cover = createElement("span", "game-catalog-card__cover");
  cover.dataset.theme = game.cover_theme;
  cover.append(
    createElement("span", "game-catalog-card__cover-mark", game.cover_symbol),
    createElement("strong", "game-catalog-card__cover-title", game.title),
  );
  const info = createElement("span", "game-catalog-card__info");
  info.append(createElement("strong", "game-catalog-card__title", game.title));
  info.append(createElement(
    "span",
    "game-catalog-card__rating",
    `★ ${game.rating_count ? Number(game.rating).toFixed(1) : "—"} · ${game.rating_count} оценок`,
  ));
  const players = createElement("span", "game-catalog-card__players");
  players.append(createElement("span", "game-catalog-card__online-dot", ""));
  players.append(createElement("span", "game-catalog-card__online-count", String(game.active_viewers || 0)));
  players.append(document.createTextNode(" сейчас в блоке D&D"));
  info.append(players);
  card.append(cover, info);
  card.addEventListener("click", () => {
    window.location.assign(game.slug === "bunker-online" ? "/games/bunker-online.html" : `/games/${encodeURIComponent(game.slug)}`);
  });
  return card;
}

async function refreshGameCatalog() {
  try {
    const result = await api("/api/catalog/games");
    gameCatalogGames = Array.isArray(result.games) ? result.games : [];
    renderGameCatalogCards();
  } catch (error) {
    showToast(error.message);
  }
}

async function openCatalogGame(slug) {
  if (slug === "chess") {
    try {
      if (window.__biblioChessLoadPromise) await window.__biblioChessLoadPromise;
      window.BiblioChess?.init();
    } catch (error) {
      showToast(error.message || "Не удалось открыть шахматы.");
    }
    return;
  }
  window.BiblioChess?.destroy();
  try {
    const result = await api(`/api/catalog/games/${encodeURIComponent(slug)}`);
    const game = {
      ...result.game,
      rooms: result.rooms || [],
      private_rooms: result.private_rooms || [],
    };
    if (/\/play\/?$/.test(location.pathname)) renderGameRoomsPage(game);
    else renderCatalogGameDetail(game);
  } catch (error) {
    showToast(error.message);
  }
}

function renderCatalogGameDetail(game) {
  const panel = document.querySelector("#game-catalog-detail-panel");
  const catalogLayout = document.querySelector("#game-catalog-layout");
  if (!panel || !catalogLayout) return;
  stopCatalogPresence();
  activeCatalogGameSlug = game.slug;
  const listedGame = gameCatalogGames.find((item) => item.slug === game.slug);
  if (listedGame) Object.assign(listedGame, game);
  catalogLayout.hidden = true;
  document.querySelector("#game-detail-panel").hidden = true;
  panel.replaceChildren();

  const isDnd = game.slug === "dnd";
  if (!isDnd) {
    renderCommunityGameDetail(game, panel);
    return;
  }

  const title = game.title || "Dungeons & Dragons";
  const stories = [
    ["01", "Пепел у ворот", "В пограничном селении гаснут защитные огни. Следы ведут к старому дозорному посту.", "Уровень 1", "Исследование · Первая опасность"],
    ["02", "Шёпот затонувшего храма", "Из высохшего колодца доносится колокольный звон. Под землёй скрыт храм, которого нет ни на одной карте.", "Уровень 2", "Тайны · Древние загадки"],
    ["03", "Бал масок в Серебряном городе", "На королевском балу кто-то продаёт имена живых. У каждого гостя есть маска, но не у каждого — лицо.", "Уровень 3", "Интриги · Социальные сцены"],
    ["04", "Кровь ледяного дракона", "Горный перевал замерзает посреди лета. Дракон просит о помощи, но его кровь уже ищут охотники.", "Уровень 4", "Путешествие · Дилемма"],
    ["05", "Корона из пепла", "Пять следов ведут к трону забытого короля. В последней битве отряд узнает, кто направлял события.", "Уровень 5", "Финал · Судьба королевства"],
  ];

  const shell = createElement("div", "critical-dnd");
  const side = createElement("aside", "critical-dnd__side");
  const brand = createElement("a", "critical-dnd__brand", "КРИТИЧЕСКИЙ УСПЕХ");
  brand.href = "/games/dnd";
  brand.append(createElement("small", "", "REALMS · ADVENTURES · LEGENDS"));
  const profile = createElement("div", "critical-dnd__profile");
  profile.append(
    createElement("span", "critical-dnd__avatar", "✦"),
    createElement("span", "", currentUser ? (currentUser.username || currentUser.name || "Искатель приключений") : "Гость"),
  );
  const navLabel = createElement("span", "critical-dnd__nav-label", "ИГРОВОЙ МИР");
  const nav = createElement("nav", "critical-dnd__nav");
  const navItems = [
    ["overview", "⌂", "Обзор"],
    ["adventures", "▤", "Приключения"],
    ["rooms", "⚔", "Игровые комнаты"],
  ];
  navItems.forEach(([key, icon, label], index) => {
    const button = createElement("button", index === 0 ? "is-active" : "", "");
    button.type = "button";
    button.dataset.dndTab = key;
    button.append(createElement("span", "critical-dnd__nav-icon", icon), createElement("span", "", label));
    nav.append(button);
  });
  const sideNote = createElement("p", "critical-dnd__side-note", "ТВОЯ ИСТОРИЯ. ТВОИ РЕШЕНИЯ. ТВОЯ ЛЕГЕНДА.");
  side.append(brand, profile, navLabel, nav, sideNote);

  const main = createElement("div", "critical-dnd__main");
  const top = createElement("div", "critical-dnd__top");
  const crumb = createElement("div", "critical-dnd__crumb");
  crumb.append(createElement("a", "", "Игры"), createElement("span", "", "／"), createElement("strong", "", title));
  crumb.querySelector("a").href = "/games";
  const topStatus = createElement("span", "critical-dnd__status", "✦ ИГРОВОЙ МИР");
  top.append(crumb, topStatus);

  const content = createElement("div", "critical-dnd__content");
  const overviewPage = createElement("section", "critical-dnd__page is-active");
  overviewPage.dataset.dndPage = "overview";
  const hero = createElement("section", "critical-dnd__hero");
  hero.append(
    createElement("span", "critical-dnd__eyebrow", "ТВОЯ СЛЕДУЮЩАЯ ЛЕГЕНДА НАЧИНАЕТСЯ ЗДЕСЬ"),
    createElement("h1", "", "МИР ЖДЁТ. БРОСАЙ КУБИК."),
    createElement("p", "", "Создай героя, собери отряд и отправляйся навстречу историям, в которых каждое решение оставляет след. Выбирай формат игры — остальное станет легендой."),
  );
  const heroActions = createElement("div", "critical-dnd__actions");
  const startLink = createElement("a", "button button--primary critical-dnd__button", "Начать приключение ↗");
  startLink.href = "/games/dnd/play";
  const createLink = createElement("a", "button button--secondary critical-dnd__button", "Создать персонажа");
  createLink.href = "/games/dnd/play";
  heroActions.append(startLink, createLink);
  hero.append(heroActions);

  const modeHeading = createElement("div", "critical-dnd__section-head");
  modeHeading.append(
    createElement("div", "critical-dnd__eyebrow", "ВЫБЕРИ СВОЙ ПУТЬ"),
    createElement("h2", "", "Как будем играть?"),
    createElement("p", "", "Три формата — одна большая история."),
  );
  const modes = createElement("div", "critical-dnd__mode-grid");
  [
    ["🗡", "Один герой", "Проходи приключения самостоятельно и принимай решения от лица своего персонажа.", "Открыть игру"],
    ["⚔", "Отряд искателей", "Собери команду, создай комнату и проходи кампанию вместе с друзьями.", "Собрать отряд"],
    ["♛", "Игра с ведущим", "Создай комнату для партии, управляй историей и веди игроков через испытания.", "Стать ведущим"],
  ].forEach(([icon, heading, description, action]) => {
    const card = createElement("article", "critical-dnd__mode");
    card.append(createElement("span", "critical-dnd__mode-icon", icon), createElement("h3", "", heading), createElement("p", "", description));
    const link = createElement("a", "critical-dnd__text-link", action + " →");
    link.href = "/games/dnd/play";
    card.append(link);
    modes.append(card);
  });

  const stats = createElement("div", "critical-dnd__stats");
  const statItems = [
    [game.rating_count ? Number(game.rating).toFixed(1) : "—", "РЕЙТИНГ ИГРЫ"],
    [String(Number(game.active_viewers || 0)), "СЕЙЧАС СМОТРЯТ"],
    [String(stories.length), "ГЛАВ В КАМПАНИИ"],
  ];
  statItems.forEach(([value, label]) => {
    const item = createElement("div", "critical-dnd__stat");
    const number = createElement("strong", label === "СЕЙЧАС СМОТРЯТ" ? "game-catalog-active-count" : "", value);
    item.append(number, createElement("small", "", label));
    stats.append(item);
  });
  const ratingPanel = createElement("div", "critical-dnd__rating");
  ratingPanel.append(createElement("strong", "", "Оцени игровую зону"));
  const ratingStars = createElement("div", "game-catalog-rating-stars");
  ratingStars.setAttribute("role", "group");
  ratingStars.setAttribute("aria-label", "Оценка игры");
  for (let value = 1; value <= 5; value += 1) {
    const star = createElement("button", "", "★");
    star.type = "button";
    star.dataset.rating = String(value);
    star.setAttribute("aria-label", `${value} из 5`);
    star.classList.toggle("is-selected", value <= Number(game.user_rating || 0));
    star.addEventListener("click", () => rateCatalogGame(game.slug, value));
    ratingStars.append(star);
  }
  ratingPanel.append(ratingStars);
  const ratingMessage = createElement("small", "game-catalog-detail__rating-message",
    currentUser ? "Оценку можно изменить в любое время." : "Войди в Biblio, чтобы оставить оценку.");
  ratingPanel.append(ratingMessage);
  const section = createElement("section", "critical-dnd__campaign-preview");
  const sectionHead = createElement("div", "critical-dnd__section-head");
  sectionHead.append(
    createElement("div", "critical-dnd__eyebrow", "КАМПАНИЯ ИЗ ПЯТИ ГЛАВ"),
    createElement("h2", "", "Хроники Пепельной Короны"),
    createElement("p", "", "Пять связанных приключений — от первой тревоги у ворот до судьбы целого королевства."),
  );
  const storyList = createElement("div", "critical-dnd__story-list");
  stories.slice(0, 3).forEach(([number, heading, description, level, tags]) => {
    const row = createElement("article", "critical-dnd__story");
    row.append(createElement("span", "critical-dnd__story-number", number));
    const copy = createElement("div");
    copy.append(createElement("h3", "", heading), createElement("p", "", description), createElement("small", "", level + " · " + tags));
    row.append(copy);
    storyList.append(row);
  });
  const allStories = createElement("button", "button button--secondary critical-dnd__button", "Все пять глав →");
  allStories.type = "button";
  allStories.dataset.dndTab = "adventures";
  section.append(sectionHead, storyList, allStories);
  overviewPage.append(hero, modeHeading, modes, stats, ratingPanel, section);

  const adventuresPage = createElement("section", "critical-dnd__page");
  adventuresPage.dataset.dndPage = "adventures";
  adventuresPage.append(
    createElement("span", "critical-dnd__eyebrow", "КАМПАНИЯ · УРОВНИ 1–5"),
    createElement("h1", "critical-dnd__page-title", "Хроники Пепельной Короны"),
    createElement("p", "critical-dnd__lead", "Пять связанных историй. Исследование, социальные сцены, опасности, кульминация и последствия — решения отряда меняют ход кампании."),
  );
  const allStoryCards = createElement("div", "critical-dnd__full-stories");
  stories.forEach(([number, heading, description, level, tags]) => {
    const card = createElement("article", "critical-dnd__full-story");
    card.append(createElement("span", "critical-dnd__story-number", number), createElement("div", "critical-dnd__eyebrow", level), createElement("h2", "", heading), createElement("p", "", description), createElement("small", "", tags));
    const link = createElement("a", "button button--secondary critical-dnd__button", "Играть эту главу →");
    link.href = "/games/dnd/play";
    card.append(link);
    allStoryCards.append(card);
  });
  adventuresPage.append(allStoryCards);

  const roomsPage = createElement("section", "critical-dnd__page");
  roomsPage.dataset.dndPage = "rooms";
  roomsPage.append(
    createElement("span", "critical-dnd__eyebrow", "СОБЕРИ СВОЮ ПАРТИЮ"),
    createElement("h1", "critical-dnd__page-title", "Игровые комнаты"),
    createElement("p", "critical-dnd__lead", "Создавай публичные или закрытые комнаты, приглашай друзей по коду и продолжай кампанию вместе. Твоя партия и прогресс сохраняются на сервере."),
  );
  const roomLink = createElement("a", "button button--primary critical-dnd__button", currentUser ? "Открыть комнаты и создать свою ↗" : "Войти и открыть игровые комнаты ↗");
  roomLink.href = "/games/dnd/play";
  roomsPage.append(roomLink);

  content.append(overviewPage, adventuresPage, roomsPage);
  main.append(top, content);
  shell.append(side, main);
  const exitLink = createElement("a", "critical-dnd__exit", "← Вернуться в Biblio");
  exitLink.href = "/games";
  main.querySelector(".critical-dnd__top").append(exitLink);
  panel.append(shell);
  panel.hidden = false;
  panel.focus();
  document.title = "Критический успех — D&D";

  panel.querySelectorAll("[data-dnd-tab]").forEach((button) => {
    button.addEventListener("click", () => {
      const target = button.dataset.dndTab;
      panel.querySelectorAll("[data-dnd-page]").forEach((page) => page.classList.toggle("is-active", page.dataset.dndPage === target));
      panel.querySelectorAll(".critical-dnd__nav [data-dnd-tab]").forEach((item) => item.classList.toggle("is-active", item.dataset.dndTab === target));
      if (target === "rooms") location.href = "/games/dnd/play";
      else window.scrollTo({ top: panel.getBoundingClientRect().top + window.scrollY, behavior: "smooth" });
    });
  });
  startCatalogPresence(game.slug);
}

function renderCommunityGameDetail(game, panel) {
  const title = game.title || "Игра сообщества";
  const hero = createElement("section", "game-page__hero");
  const copy = createElement("div", "game-page__hero-copy");
  copy.append(
    createElement("span", "game-page__eyebrow", "МИРЫ BIBLIO · ИГРОВАЯ ЗОНА"),
    createElement("h2", "", "Твоё следующее приключение начинается здесь."),
    createElement("p", "", game.description || "Открой игровые комнаты, собери компанию и создай собственную историю вместе с сообществом Biblio."),
  );
  const cta = createElement("a", "button button--primary game-page__primary-action", "Открыть игровые комнаты →");
  cta.href = `/games/${encodeURIComponent(game.slug)}/play`;
  panel.append(hero, cta);
  hero.append(copy);
  panel.hidden = false;
  panel.focus();
  document.title = `${title} — Игры | Biblio`;
  startCatalogPresence(game.slug);
}

function renderGameRoomsPage(game) {
  const panel = document.querySelector("#game-catalog-detail-panel");
  if (!panel) return;
  stopCatalogPresence();
  activeCatalogGameSlug = game.slug;
  const catalogLayout = document.querySelector("#game-catalog-layout");
  catalogLayout.hidden = true;
  document.querySelector("#game-detail-panel").hidden = true;
  panel.replaceChildren();

  const header = createElement("div", "game-detail__header");
  const heading = createElement("div");
  heading.append(
    createElement("span", "eyebrow", "Игровая зона"),
    createElement("h3", "", `${game.title} — игровые комнаты`),
  );
  const backButton = createElement("a", "button button--secondary", "← К игре");
  backButton.href = `/games/${encodeURIComponent(game.slug)}`;
  header.append(heading, backButton);

  const roomsSection = createElement("section", "game-catalog-rooms");
  const roomsHeading = createElement("div", "game-catalog-rooms__heading");
  roomsHeading.append(
    createElement("h4", "", "Публичные комнаты"),
    createElement("span", "", "Закрытые комнаты не отображаются здесь. Чтобы войти, понадобятся код и ник владельца."),
  );
  const roomsList = createElement("div", "game-catalog-rooms__list");
  if (game.rooms.length) {
    game.rooms.forEach((room) => roomsList.append(createCatalogRoomCard(room)));
  } else {
    roomsList.append(createElement("p", "empty-state", "Пока нет комнат. Создай первую для этой игры."));
  }
  roomsSection.append(roomsHeading, roomsList);
  if (currentUser) {
    roomsSection.append(createPrivateGameJoinForm());
    if (game.private_rooms?.length) {
      const privateHeading = createElement("div", "game-catalog-rooms__heading");
      privateHeading.append(
        createElement("h4", "", "Мои закрытые комнаты"),
        createElement("span", "", "Этот список виден только тебе как владельцу."),
      );
      const privateList = createElement("div", "game-catalog-rooms__list");
      game.private_rooms.forEach((room) => privateList.append(createCatalogRoomCard(room)));
      roomsSection.append(privateHeading, privateList);
    }
    roomsSection.append(createGameRoomForm());
  } else {
    const loginButton = createElement("button", "button button--primary", "Войти, чтобы создать комнату или вступить по коду");
    loginButton.type = "button";
    loginButton.addEventListener("click", () => openDialog("auth-dialog"));
    roomsSection.append(loginButton);
  }
  panel.append(header, roomsSection);
  wrapDndWorkspace(panel, "Игровые комнаты", "rooms");
  panel.hidden = false;
  panel.focus();
  document.title = `Игровые комнаты — ${game.title}`;
  startCatalogPresence(game.slug);
}

function createGameRoomForm() {
  const form = createElement("form", "games-form game-room-create");
  form.id = "game-room-create-form";
  form.addEventListener("submit", createGameRoom);

  const heading = createElement("div", "game-room-create__heading");
  heading.append(
    createElement("span", "game-room-create__eyebrow", "НОВАЯ ИГРА"),
    createElement("h4", "", "Создай свою комнату"),
    createElement("p", "", "Собери друзей, выбери формат доступа и начни собственное приключение."),
  );

  const details = createElement("div", "game-room-create__details");
  if (activeCatalogGameSlug === "dnd") {
    const modeLabel = createElement("label", "game-room-create__field", "Формат приключения");
    const modeSelect = createElement("select");
    modeSelect.name = "game_mode";
    [["gm", "С ведущим — игроки и живой ведущий"], ["solo", "Без ведущего — сценарий ведёт система"]].forEach(([value, label]) => {
      const option = createElement("option", "", label); option.value = value; modeSelect.append(option);
    });
    modeLabel.append(modeSelect);
    const scenarioLabel = createElement("label", "game-room-create__field", "Сценарий");
    const scenarioSelect = createElement("select");
    scenarioSelect.name = "scenario_id";
    [["ashfall", "Пепел над Вальдхеймом"], ["sunken-crypt", "Крипта забытого короля"], ["wild-road", "Последний караван"]].forEach(([value, label]) => {
      const option = createElement("option", "", label); option.value = value; scenarioSelect.append(option);
    });
    scenarioLabel.append(scenarioSelect);
    details.append(modeLabel, scenarioLabel);
  }
  const nameLabel = createElement("label", "game-room-create__field", "Название комнаты");
  const nameInput = createElement("input");
  nameInput.name = "name";
  nameInput.maxLength = 80;
  nameInput.required = true;
  nameInput.placeholder = "Например, Кампания «Северный путь»";
  nameInput.autocomplete = "off";
  nameLabel.append(nameInput);

  const descriptionLabel = createElement("label", "game-room-create__field game-room-create__field--wide", "О чём будет приключение?");
  const descriptionInput = createElement("textarea");
  descriptionInput.name = "description";
  descriptionInput.maxLength = 500;
  descriptionInput.rows = 4;
  descriptionInput.placeholder = "Кратко опиши мир, сюжет или правила своей кампании…";
  descriptionLabel.append(descriptionInput);

  const accessLabel = createElement("label", "game-room-create__field", "Кто сможет присоединиться?");
  const accessSelect = createElement("select");
  accessSelect.name = "access";
  [
    ["public", "Публичная — открыта всем"],
    ["private", "По коду — для тех, у кого есть код"],
    ["invite_only", "По приглашениям — только выбранные игроки"],
  ].forEach(([value, label]) => {
    const option = createElement("option", "", label);
    option.value = value;
    accessSelect.append(option);
  });
  accessLabel.append(accessSelect);

  const codeLabel = createElement("label", "game-room-create__field", "Код доступа (необязательно)");
  const codeInput = createElement("input");
  codeInput.name = "join_code";
  codeInput.maxLength = 32;
  codeInput.minLength = 8;
  codeInput.pattern = "[A-Za-z0-9-]{8,32}";
  codeInput.placeholder = "8–32 символа или оставь пустым";
  codeInput.autocomplete = "off";
  codeLabel.append(codeInput);

  details.append(nameLabel, descriptionLabel, accessLabel, codeLabel);

  const footer = createElement("div", "game-room-create__footer");
  const note = createElement("p", "game-room-create__note", "Настройки доступа можно будет сообщить игрокам после создания комнаты.");
  const submit = createElement("button", "button button--primary game-room-create__submit", "✦  Создать комнату");
  submit.type = "submit";
  footer.append(note, submit);

  form.append(heading, details, footer);
  return form;
}

function createPrivateGameJoinForm() {
  const form = createElement("form", "games-form");
  form.id = "game-private-join-form";
  form.addEventListener("submit", joinPrivateGame);
  form.append(
    createElement("h4", "", "Войти в закрытую комнату"),
  );
  const codeLabel = createElement("label", "", "Код комнаты");
  const codeInput = createElement("input");
  codeInput.name = "code";
  codeInput.maxLength = 32;
  codeInput.autocomplete = "off";
  codeInput.required = true;
  codeInput.placeholder = "Например, A1B2C3D4";
  codeLabel.append(codeInput);
  const ownerLabel = createElement("label", "", "Ник владельца");
  const ownerInput = createElement("input");
  ownerInput.name = "owner_name";
  ownerInput.maxLength = 60;
  ownerInput.autocomplete = "off";
  ownerInput.required = true;
  ownerInput.placeholder = "Имя, указанное в профиле владельца";
  ownerLabel.append(ownerInput);
  const submit = createElement("button", "button button--primary", "Найти и войти");
  submit.type = "submit";
  form.append(codeLabel, ownerLabel, submit);
  return form;
}

function createCatalogRoomCard(room) {
  const card = createElement("article", "game-catalog-room");
  const openButton = createElement("button", "game-catalog-room__open");
  openButton.type = "button";
  const roomName = createElement("strong", "", room.title || room.name || "Новая комната");
  openButton.append(
    roomName,
    createElement(
      "span",
      "",
      `${room.access === "public" ? "Публичная" : room.access === "private" ? "По коду" : "По приглашениям"} · ${room.member_count || 0} участников · ${room.hero_count || 0} героев`,
    ),
  );
  openButton.addEventListener("click", () => openGameRoom(room.id));
  card.append(openButton);
  if (room.is_owner) {
    const deleteButton = createElement("button", "game-catalog-room__delete", "Удалить");
    deleteButton.type = "button";
    deleteButton.addEventListener("click", async () => {
      const confirmed = await askForConfirmation(
        `Комната «${room.title || room.name}» и её данные будут удалены без возможности восстановления.`,
        "Удалить комнату?",
        "Удалить",
      );
      if (!confirmed) return;
      try {
        await api(`/api/games/${room.id}`, { method: "DELETE" });
        await openCatalogGame(activeCatalogGameSlug);
        showToast("Комната удалена");
      } catch (error) {
        showToast(error.message);
      }
    });
    card.append(deleteButton);
  }
  return card;
}

function getCatalogPresenceToken() {
  if (catalogPresenceToken) return catalogPresenceToken;
  const storageKey = "biblio-game-catalog-viewer-token";
  const storedToken = localStorage.getItem(storageKey);
  if (
    typeof storedToken === "string" &&
    /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(storedToken)
  ) {
    catalogPresenceToken = storedToken;
    return catalogPresenceToken;
  }
  const bytes = new Uint8Array(16);
  window.crypto.getRandomValues(bytes);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map((value) => value.toString(16).padStart(2, "0")).join("");
  catalogPresenceToken = `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  localStorage.setItem(storageKey, catalogPresenceToken);
  return catalogPresenceToken;
}

async function updateCatalogPresence(slug) {
  if (catalogPresenceRequestPending || document.hidden || activeCatalogGameSlug !== slug) return;
  catalogPresenceRequestPending = true;
  try {
    const result = await api(`/api/catalog/games/${encodeURIComponent(slug)}/presence`, {
      method: "POST",
      body: JSON.stringify({ viewer_token: getCatalogPresenceToken() }),
    });
    const game = gameCatalogGames.find((item) => item.slug === slug);
    if (game && activeCatalogGameSlug === slug) {
      game.active_viewers = result.active_viewers;
      const activeCount = document.querySelector(".game-catalog-active-count");
      if (activeCount) activeCount.textContent = String(result.active_viewers);
      const card = [...document.querySelectorAll(".game-catalog-card")]
        .find((item) => item.dataset.slug === slug)
        ?.querySelector(".game-catalog-card__online-count");
      if (card) card.textContent = String(result.active_viewers);
    }
  } catch (error) {
    window.clearInterval(catalogPresenceTimer);
    catalogPresenceTimer = 0;
    showToast(error.message);
  } finally {
    catalogPresenceRequestPending = false;
  }
}

function startCatalogPresence(slug) {
  stopCatalogPresence();
  activeCatalogGameSlug = slug;
  updateCatalogPresence(slug);
  catalogPresenceTimer = window.setInterval(
    () => updateCatalogPresence(slug),
    Math.floor(GAME_CATALOG_PRESENCE_INTERVAL_MS),
  );
}

function stopCatalogPresence() {
  window.clearInterval(catalogPresenceTimer);
  catalogPresenceTimer = 0;
}

async function rateCatalogGame(slug, rating) {
  if (!currentUser) {
    openDialog("auth-dialog");
    return;
  }
  try {
    const result = await api(`/api/catalog/games/${encodeURIComponent(slug)}/rating`, {
      method: "POST",
      body: JSON.stringify({ rating }),
    });
    const game = gameCatalogGames.find((item) => item.slug === slug);
    if (game) Object.assign(game, result);
    renderGameCatalogCards();
    const currentGame = gameCatalogGames.find((item) => item.slug === slug);
    if (currentGame && activeCatalogGameSlug === slug) {
      const ratingValue = document.querySelector(".critical-dnd__stat strong");
      if (ratingValue) ratingValue.textContent = Number(result.rating).toFixed(1);
      const ratingCaption = [...document.querySelectorAll(".critical-dnd__stat small")]
        .find((item) => item.textContent.startsWith("РЕЙТИНГ"));
      if (ratingCaption) ratingCaption.textContent = `РЕЙТИНГ · ${result.rating_count} ОЦЕНОК`;
      document.querySelectorAll(".game-catalog-rating-stars [data-rating]").forEach((button) => {
        button.classList.toggle("is-selected", Number(button.dataset.rating) <= rating);
      });
      const ratingMessage = document.querySelector(".game-catalog-detail__rating-message");
      if (ratingMessage) ratingMessage.textContent = "Твоя оценка сохранена.";
    }
  } catch (error) {
    showToast(error.message);
  }
}

const GAME_CATALOG_PRESENCE_INTERVAL_MS = 15_000;
if (document.body.dataset.page === "games") {
  window.setInterval(() => {
    const catalogLayout = document.querySelector("#game-catalog-layout");
    if (!document.hidden && catalogLayout && !catalogLayout.hidden) {
      refreshGameCatalog();
    }
  }, GAME_CATALOG_PRESENCE_INTERVAL_MS);

  window.setInterval(async () => {
    const panel = document.querySelector("#game-detail-panel");
    if (!activeGameRoomId || document.hidden || !panel || panel.hidden || gameRoomSyncPending) return;
    const focused = panel.querySelector(":focus");
    if (focused && focused.matches("input, textarea, select, [contenteditable='true']")) return;
    gameRoomSyncPending = true;
    try {
      const result = await api("/api/games/" + encodeURIComponent(activeGameRoomId));
      if (String(result.game?.id) !== activeGameRoomId) return;
      const snapshot = JSON.stringify(result.game);
      if (snapshot !== activeGameRoomSnapshot) {
        const scrollPosition = window.scrollY;
        renderGameDetail(result.game);
        window.scrollTo(0, scrollPosition);
      }
    } catch {
      // A temporary network interruption must not interrupt the game.
    } finally {
      gameRoomSyncPending = false;
    }
  }, 3000);
}

window.addEventListener("pagehide", () => {
  activeGameRoomId = "";
  activeGameRoomSnapshot = "";
});

async function openGameRoom(gameId) {
  try {
    const result = await api(`/api/games/${gameId}`);
    renderGameDetail(result.game);
  } catch (error) {
    showToast(error.message);
  }
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/\"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

function renderGameDetail(game) {
  const panel = document.querySelector("#game-detail-panel");
  if (!panel) return;
  activeGameRoomId = String(game.id);
  activeGameRoomSnapshot = JSON.stringify(game);
  panel._dndSectionObserver?.disconnect();
  panel._dndSectionObserver = null;
  document.querySelector("#game-catalog-layout").hidden = true;
  document.querySelector("#game-catalog-detail-panel").hidden = true;
  panel.hidden = false;
  const title = game.title || game.name || "Новая комната";
  const members = Array.isArray(game.participants) ? game.participants : [];
  const heroes = Array.isArray(game.heroes) ? game.heroes : [];
  const sessions = Array.isArray(game.sessions) ? game.sessions : [];
  const isSoloAdventure = game.game_mode === "solo";
  const isGameMaster = !!currentUser && Number(game.owner_id) === Number(currentUser.id) && !isSoloAdventure;
  const currentHero = currentUser && Array.isArray(heroes)
    ? heroes.find((hero) => Number(hero.user_id) === Number(currentUser.id)) || null
    : null;
  const canJoin = !!currentUser && !game.is_member && Number(game.owner_id) !== Number(currentUser.id);
  const canLeave = !!currentUser && game.is_member && Number(game.owner_id) !== Number(currentUser.id);
  const heroName = currentHero?.name || "";
  const heroClass = currentHero?.class_name || "";
  const heroRace = currentHero?.race || "";
  const rankedHeroes = [...heroes].sort((first, second) => (second.xp || 0) - (first.xp || 0) || (second.level || 0) - (first.level || 0));
  const ownerOptions = heroes.length
    ? heroes.map((hero) => `<option value="${Number(hero.user_id)}">${escapeHtml(hero.name || ("Герой #" + hero.user_id))} · ${Number(hero.level || 1)} ур.</option>`).join("")
    : "<option value=\"\" disabled selected>Нет персонажей</option>";
  const statInputs = (hero = {}) => GAME_STAT_FIELDS.map((field) => `
    <label>${field.label}
      <input type="number" name="${field.key}" min="${field.min}" max="${field.max}" value="${Number(hero[field.key] ?? field.value)}" required />
    </label>
  `).join("");
  const races = ["Человек","Эльф","Высший эльф","Лесной эльф","Дроу","Полуэльф","Дварф","Холмовой дварф","Горный дварф","Дуэргар","Халфлинг","Легконогий халфлинг","Коренастый халфлинг","Гном","Лесной гном","Скальный гном","Глубинный гном","Полуорк","Орк","Тифлинг","Аасимар","Драконорождённый","Гитъянки","Гитцерай","Табакси","Кенку","Ааракокра","Генази воздуха","Генази воды","Генази земли","Генази огня","Голиаф","Фирболг","Сатир","Кентавр","Минотавр","Леонин","Тритон","Локсодон","Ведалкен","Симик-гибрид","Калаштар","Перевёртыш","Шифтер","Варфорджед","Черепаха-тортл","Грунг","Харенгон","Аулин","Фея","Плазмоид","Автогном","Возрождённый","Дампир","Хексблад","Астральный эльф","Арлинг","Хобгоблин","Багбир","Кобольд","Гоблин","Юань-ти","Ящеролюд","Тэнгу","Огненный генази","Морской эльф","Эладрин","Морской полуэльф","Крылатый тифлинг","Сумеречный эльф"];
  const heroStats = (hero) => GAME_STAT_FIELDS.map((field) =>
    `<span>${field.label}: ${Number(hero[field.key] ?? field.value)}</span>`
  ).join("");

  const gmRosterMarkup = members
    .filter((member) => Number(member.user_id) !== Number(game.owner_id))
    .map((member) => {
      const hero = heroes.find((item) => Number(item.user_id) === Number(member.user_id));
      const status = member.status === "active" ? "В комнате" : (member.status || "Участник");
      return `<li class="dnd-gm-roster__item">
        <span class="dnd-gm-roster__avatar">${member.avatar_url ? `<img src="${escapeHtml(member.avatar_url)}" alt="" loading="lazy" />` : escapeHtml((member.display_name || hero?.name || "И").slice(0, 1).toUpperCase())}</span>
        <span class="dnd-gm-roster__identity"><strong>${escapeHtml(hero?.name || member.display_name || "Участник Biblio")}</strong><small>${escapeHtml(hero ? [hero.class_name, hero.race].filter(Boolean).join(" · ") || "Класс не указан" : "Персонаж ещё не создан")} · ${escapeHtml(status)}</small></span>
        ${hero ? `<span class="dnd-gm-roster__vitals">${Number(hero.hp || 0)}/${Number(hero.max_hp || 10)} HP · ур. ${Number(hero.level || 1)}</span>` : "<span class=\"dnd-gm-roster__vitals\">Ожидает героя</span>"}
      </li>`;
    }).join("");
  const gmRewardOptions = heroes.map((hero) => `<option value="${Number(hero.user_id)}">${escapeHtml(hero.name || ("Герой #" + hero.user_id))} · ${Number(hero.level || 1)} ур.</option>`).join("");
  const gmCombatants = game.combat?.active ? (game.combat.combatants || []) : [];
  const gmCurrentFighter = gmCombatants[Number(game.combat?.current_index || 0)];
  const gmNotesKey = "biblio-dnd-gm-notes-" + game.id;
  const gmSceneKey = "biblio-dnd-gm-scene-" + game.id;
  let gmPrivateNotes = "";
  let gmSceneTitle = "";
  try {
    gmPrivateNotes = localStorage.getItem(gmNotesKey) || "";
    gmSceneTitle = localStorage.getItem(gmSceneKey) || "";
  } catch {}
  const gmDashboardMarkup = isGameMaster ? `
    <section class="game-detail__section dnd-gm-dashboard" aria-label="Панель ведущего">
      <div class="dnd-gm-dashboard__heading">
        <div><span class="eyebrow">DUNGEON MASTER</span><strong>Панель ведущего</strong><p>Управляй партией, сценой и ходом приключения из одного места</p></div>
        <span class="dnd-gm-dashboard__role">♛ Ведущий</span>
      </div>
      <div class="dnd-gm-dashboard__stats">
        <div><span>Игроки</span><strong>${Math.max(0, members.length - 1)}</strong><small>в комнате</small></div>
        <div><span>Персонажи</span><strong>${heroes.length}</strong><small>создано героя</small></div>
        <div><span>Сессии</span><strong>${sessions.length}</strong><small>проведено</small></div>
        <div><span>Сражение</span><strong>${game.combat?.active ? "Идёт" : "Не начато"}</strong><small>${game.combat?.active ? "Раунд " + Number(game.combat.round || 1) : "Можно подготовить"}</small></div>
      </div>
      <div class="dnd-gm-dashboard__columns">
        <section class="dnd-gm-box">
          <div class="dnd-gm-box__heading"><strong>Твоя партия</strong><a href="#dnd-area-party">Все персонажи →</a></div>
          ${gmRosterMarkup ? `<ul class="dnd-gm-roster">${gmRosterMarkup}</ul>` : "<p class=\"dnd-gm-empty\">Пока нет игроков. Отправь друзьям ссылку или код комнаты.</p>"}
        </section>
        <section class="dnd-gm-box dnd-gm-encounter">
          <div class="dnd-gm-box__heading"><strong>Контроль игры</strong><a href="#dnd-area-combat">Боевая сцена →</a></div>
          ${game.combat?.active ? `
            <div class="dnd-gm-encounter__current"><span>Сейчас ходит</span><strong>${escapeHtml(gmCurrentFighter?.name || "—")}</strong><small>Раунд ${Number(game.combat.round || 1)} · ${gmCombatants.length} участников боя</small></div>
            <div class="dnd-gm-quick-actions"><button class="button button--primary" type="button" data-combat-action="next">Следующий ход</button><button class="button button--secondary" type="button" data-combat-action="end">Завершить бой</button></div>
          ` : `
            <p class="dnd-gm-empty">Боевая сцена ещё не запущена. Добавь противников и определи инициативу.</p>
            <a class="button button--primary" href="#dnd-area-combat">Подготовить бой</a>
          `}
          <div class="dnd-gm-shortcuts"><a href="#dnd-area-session">Записать сессию и XP</a><a href="#dnd-area-access">Настроить доступ к комнате</a></div>
        </section>
      </div>
      <section class="dnd-gm-box dnd-gm-notes">
        <div class="dnd-gm-box__heading"><strong>Заметки ведущего</strong><span>Личные · только в этом браузере</span></div>
        <label>Текущая сцена<input type="text" maxlength="120" data-gm-scene value="${escapeHtml(gmSceneTitle)}" placeholder="Например: Заброшенная башня у Чёрного леса"></label>
        <label>Сюжет, NPC, секреты и подсказки<textarea rows="4" maxlength="8000" data-gm-notes placeholder="Записывай здесь то, что не должны видеть игроки…">${escapeHtml(gmPrivateNotes)}</textarea></label>
        <small data-gm-save-status>Заметки сохраняются автоматически на этом устройстве и не видны игрокам.</small>
      </section>
      <section class="dnd-gm-box dnd-gm-reward">
        <div class="dnd-gm-box__heading"><strong>Быстрая награда</strong><a href="#dnd-area-session">Журнал сессий →</a></div>
        <form class="games-form dnd-gm-reward__form" id="game-gm-xp-form">
          <label>Кому<select name="user_id">${gmRewardOptions}</select></label>
          <label>Количество XP<input type="number" name="amount" min="1" max="5000" value="25" required></label>
          <label>За что<input type="text" name="reason" maxlength="200" value="Награда за приключение" required></label>
          <button class="button button--primary" type="submit" ${heroes.length ? "" : "disabled"}>Выдать опыт</button>
        </form>
        ${heroes.length ? "" : "<small>Сначала игрокам нужно создать персонажей.</small>"}
      </section>
    </section>
  ` : "";
  
  const soloScenarioTitles = { "ashfall": "Пепел над Вальдхеймом", "sunken-crypt": "Крипта забытого короля", "wild-road": "Последний караван" };
  const soloStoryState = game.story_state || {};
  const soloScene = soloStoryState.current_scene || null;
  const soloStoryMarkup = isSoloAdventure ? `
    <section class="game-detail__section dnd-solo-story" aria-label="Приключение без ведущего">
      <div class="dnd-solo-story__heading"><span class="eyebrow">АВТОМАТИЧЕСКИЙ ВЕДУЩИЙ</span><h4>${escapeHtml(soloScenarioTitles[game.scenario_id] || "Сценарное приключение")}</h4><p>Система описывает сцены, проводит проверки d20 и сохраняет последствия твоих решений.</p></div>
      ${!currentHero ? "<p class='dnd-solo-story__notice'>Сначала создай персонажа в разделе «Мой герой», чтобы начать приключение.</p>" : soloStoryState.completed ? "<div class='dnd-solo-story__ending'><strong>Приключение завершено</strong><p>Все главы пройдены. История и результаты проверок сохранены.</p></div>" : soloScene ? `
        <article class="dnd-solo-story__scene"><span>ГЛАВА ${Number(soloStoryState.scene_index || 0) + 1} / 3</span><h5>${escapeHtml(soloScene.title)}</h5><p>${escapeHtml(soloScene.text)}</p></article>
        <div class="dnd-solo-story__choices">${(soloScene.choices || []).map((choice) => `<button class="button button--secondary" type="button" data-solo-choice="${escapeHtml(choice.id)}">${escapeHtml(choice.label)}</button>`).join("")}</div>
      ` : "<p>Сценарий готов. Создай героя, чтобы начать.</p>"}
      ${soloStoryState.last_outcome ? `<div class="dnd-solo-story__outcome"><strong>${soloStoryState.last_outcome.success ? "Проверка пройдена" : "Проверка не пройдена"}</strong><span>d20: ${Number(soloStoryState.last_outcome.roll)} ${Number(soloStoryState.last_outcome.modifier) >= 0 ? "+" : ""}${Number(soloStoryState.last_outcome.modifier)} = ${Number(soloStoryState.last_outcome.total)} · СЛ ${Number(soloStoryState.last_outcome.dc)}</span><p>${escapeHtml(soloStoryState.last_outcome.narration)}</p></div>` : ""}
      ${(soloStoryState.history || []).length ? `<details class="dnd-solo-story__history"><summary>Журнал приключения · ${soloStoryState.history.length} решений</summary><ol>${soloStoryState.history.map((entry) => `<li><strong>${escapeHtml(entry.scene)}</strong><span>${escapeHtml(entry.choice)} · ${Number(entry.total)}/${Number(entry.dc)}</span><p>${escapeHtml(entry.narration)}</p></li>`).join("")}</ol></details>` : ""}
    </section>` : "";

  panel.innerHTML = `
    <div class="game-detail__header">
      <div><span class="eyebrow">${isSoloAdventure ? "Сценарий без ведущего" : isGameMaster ? "Ведущий" : "Игрок"} · Игровая комната</span><h3>${escapeHtml(title)}</h3></div>
      <div class="game-detail__header-actions">
        ${canJoin && !currentHero ? `<button class="button button--primary" type="button" data-game-action="create-hero">✦ Создать персонажа</button>` : ""}
        ${canJoin && game.access === "public" ? `<button class="button button--primary" type="button" data-game-action="join" ${currentHero ? "" : "disabled title=\"Сначала создай героя\""}>${currentHero ? "Вступить" : "Сначала создай героя"}</button>` : ""}
        ${canLeave ? `<button class="button button--secondary" type="button" data-game-action="leave">Покинуть</button>` : ""}
        <button class="button button--secondary" type="button" data-game-action="back">${/\/play\/?$/.test(location.pathname) ? "← К комнатам" : "← К игре"}</button>
      </div>
    </div>
    ${gmDashboardMarkup}
    ${soloStoryMarkup}
    <p>${escapeHtml(game.description || "Без описания.")}</p>
    <ul class="game-detail-list">
      <li>Доступ: ${game.access === "public" ? "Публичная" : game.access === "private" ? "По коду" : "По приглашениям"}</li>
      <li>Участников: ${game.member_count || members.length || 0}</li>
      <li>Героев: ${game.hero_count || heroes.length || 0}</li>
      <li>Сессий: ${sessions.length}</li>
    </ul>
    <div class="game-detail__section">
      <strong>Лидерборд</strong>
      ${rankedHeroes.length ? `<ol class="game-leaderboard">${rankedHeroes.slice(0, 5).map((hero, index) => `<li><span>#${index + 1}</span><strong>${escapeHtml(hero.name || "Герой")}</strong><em>${hero.level || 1} ур. · ${hero.xp || 0} XP</em></li>`).join("")}</ol>` : "<p>Пока нет лидеров. Стань первым, кто создаст героя.</p>"}
    </div>
    <div class="game-detail__section">
      <strong>Герои</strong>
      ${heroes.length ? `<div class="game-heroes">${heroes.map((hero) => `
        <article class="game-hero-card">
          <div class="game-hero-card__heading">
            <strong>${escapeHtml(hero.name)} · ${hero.level} ур. · ${hero.xp} XP</strong>
            <span>${escapeHtml([hero.class_name, hero.race].filter(Boolean).join(" · ") || "Класс и раса не указаны")}</span>
          </div>
          <div class="game-hero-card__vitals">
            <div class="game-hero-card__vitals-heading"><span>Здоровье</span><strong>${Number(hero.hp || 0)} / ${Number(hero.max_hp || 10)} HP</strong></div>
            <div class="game-hero-card__hp-track" role="progressbar" aria-label="Здоровье персонажа" aria-valuemin="0" aria-valuemax="${Number(hero.max_hp || 10)}" aria-valuenow="${Number(hero.hp || 0)}"><span style="width:${Math.max(0, Math.min(100, Number(hero.hp || 0) / Math.max(1, Number(hero.max_hp || 10)) * 100))}%"></span></div>
            <div class="game-hero-card__stats">${heroStats(hero)}</div>
          </div>
          ${(isGameMaster || Number(hero.user_id) === Number(currentUser?.id)) ? `
            <form class="games-form game-hero-card__loadout" data-hero-user-id="${Number(hero.user_id)}">
              <label>Инвентарь <small>Один предмет на строку</small><textarea name="inventory" rows="3" maxlength="4000" placeholder="Зелье лечения&#10;Верёвка 15 м&#10;Факел">${escapeHtml((hero.inventory || []).join("\n"))}</textarea></label>
              <label>Заклинания <small>Одно заклинание на строку</small><textarea name="spells" rows="3" maxlength="4000" placeholder="Волшебная стрела&#10;Щит&#10;Лечение ран">${escapeHtml((hero.spells || []).join("\n"))}</textarea></label>
              <button class="button button--secondary" type="submit">Сохранить инвентарь и заклинания</button>
            </form>
          ` : `<div class="game-hero-card__loadout-preview">
            <strong>Инвентарь</strong><p>${(hero.inventory || []).length ? (hero.inventory || []).map(escapeHtml).join(" · ") : "Пока пусто"}</p>
            <strong>Заклинания</strong><p>${(hero.spells || []).length ? (hero.spells || []).map(escapeHtml).join(" · ") : "Нет записанных заклинаний"}</p>
          </div>`}
          <section class="game-spellbook">
            <div class="game-spellbook__heading"><strong>Магия и ячейки</strong><span>Уровни заклинаний: 1–9</span></div>
            <div class="game-spellbook__slots">
              ${Array.from({ length: 9 }, (_, index) => `<div class="game-spellbook__slot"><span>${index + 1} ур.</span><strong>${Number((hero.spell_slots || [])[index] || 0)} / ${Number((hero.spell_slots_max || [])[index] || 0)}</strong></div>`).join("")}
            </div>
            ${(isGameMaster || Number(hero.user_id) === Number(currentUser?.id)) && (hero.spells || []).length ? `
              <form class="games-form game-spellbook__cast" data-hero-user-id="${Number(hero.user_id)}">
                <label>Заклинание<select name="spell">${(hero.spells || []).map((spell) => `<option value="${escapeHtml(spell)}">${escapeHtml(spell)}</option>`).join("")}</select></label>
                <label>Уровень ячейки<select name="level"><option value="0">Заговор — без ячейки</option>${Array.from({length:9},(_,i)=>`<option value="${i+1}">${i+1}-й уровень</option>`).join("")}</select></label>
                <button class="button button--primary" type="submit">Использовать заклинание</button>
              </form>` : ""}
            ${isGameMaster ? `
              <form class="games-form game-spellbook__configure" data-hero-user-id="${Number(hero.user_id)}">
                <strong>Максимум и остаток ячеек</strong>
                <div class="game-spellbook__config-grid">
                  ${Array.from({length:9},(_,i)=>`<label>${i+1} ур.<input type="number" min="0" max="20" name="max_${i+1}" value="${Number((hero.spell_slots_max || [])[i] || 0)}"><input type="number" min="0" max="20" name="left_${i+1}" value="${Number((hero.spell_slots || [])[i] || 0)}" aria-label="Остаток ячеек ${i+1}-го уровня"></label>`).join("")}
                </div>
                <button class="button button--secondary" type="submit">Сохранить ячейки</button>
              </form>
              <button class="button button--secondary game-spellbook__rest" type="button" data-spell-rest-user-id="${Number(hero.user_id)}">Продолжительный отдых · восстановить ячейки</button>
            ` : ""}
          </section>
          ${isGameMaster ? `
            <form class="games-form game-hero-card__hp-form" data-hero-user-id="${Number(hero.user_id)}">
              <label>Текущее HP<input type="number" name="hp" min="0" max="${Number(hero.max_hp || 10)}" value="${Number(hero.hp || 0)}" required /></label>
              <button class="button button--secondary" type="submit">Обновить здоровье</button>
            </form>
            <form class="games-form game-hero-card__form" data-hero-user-id="${Number(hero.user_id)}">
              <strong>Изменить параметры</strong>
              <div class="game-stat-grid">${statInputs(hero)}</div>
              <button class="button button--secondary" type="submit">Сохранить параметры</button>
            </form>
          ` : ""}
        </article>
      `).join("")}</div>` : isGameMaster ? "<p>Пока никто не создал персонажа. Игроки могут вступить в комнату и создать героя.</p>" : "<p>Пока нет героев. Создай персонажа, чтобы начать игру.</p>"}
      ${isGameMaster ? "<p class=\"game-host-note\">Ты ведущий: управляй ходом игры и параметрами героев. Ведущий не создаёт персонажа.</p>" : ""}
    </div>
    <div class="game-detail__section">
      <strong>Бросок кубика</strong>
      <div class="game-dice" aria-label="Бросок игрового кубика">
        <div class="game-dice__controls" role="group" aria-label="Выбери кубик">
          ${[4, 6, 8, 10, 12, 20, 100].map((sides) => `
            <button type="button" class="game-dice__type${sides === 20 ? " is-selected" : ""}" data-die-sides="${sides}" aria-pressed="${sides === 20}">d${sides}</button>
          `).join("")}
        </div>
        <div class="game-dice__roll">
          <div class="game-dice__advanced-controls">
            <label>Модификатор
              <input type="number" min="-30" max="30" value="0" data-dice-modifier aria-label="Модификатор броска" />
            </label>
            <div class="game-dice__modes" role="group" aria-label="Режим броска">
              <button type="button" class="is-selected" data-dice-mode="normal" aria-pressed="true">Обычный</button>
              <button type="button" data-dice-mode="advantage" aria-pressed="false">Преимущество</button>
              <button type="button" data-dice-mode="disadvantage" aria-pressed="false">Помеха</button>
            </div>
          </div>
          <div class="game-dice__face" aria-live="polite" aria-atomic="true">—</div>
          <div class="game-dice__result" role="status">Выбери кубик и брось его</div>
          <button type="button" class="button button--primary" data-dice-roll>Бросить d20</button>
          <div class="game-dice__history-wrap"><strong>Последние броски</strong><div class="game-dice__history" data-dice-history></div></div>
        </div>
      </div>
    </div>
    <div class="game-detail__section game-combat">
      <div class="game-combat__heading"><div><strong>Боевая сцена</strong><p>Инициатива и очерёдность ходов в текущем бою</p></div>
        ${game.combat?.active ? `<span class="game-combat__round">Раунд ${Number(game.combat.round || 1)}</span>` : ""}
      </div>
      ${game.combat?.active ? `
        <ol class="game-combat__order">
          ${(game.combat.combatants || []).map((fighter, index) => `
            <li class="${index === Number(game.combat.current_index || 0) ? "is-current" : ""} ${fighter.hp === 0 ? "is-defeated" : ""}">
              <span class="game-combat__initiative">${Number(fighter.initiative)}</span>
              <span class="game-combat__fighter"><strong>${escapeHtml(fighter.name)}</strong><small>${fighter.kind === "hero" ? "Герой" : "Противник"}${fighter.hp !== null && fighter.hp !== undefined ? ` · ${Number(fighter.hp)}/${Number(fighter.max_hp)} HP` : ""}</small></span>
              ${index === Number(game.combat.current_index || 0) ? "<em>Ход сейчас</em>" : ""}
              ${isGameMaster && fighter.hp !== null && fighter.hp !== undefined ? "<span class=\"game-combat__hp-controls\"><input type=\"number\" min=\"1\" max=\"1000\" value=\"1\" aria-label=\"Количество HP\" data-combat-amount=\"" + escapeHtml(fighter.id) + "\"><button type=\"button\" class=\"button button--secondary\" data-combat-adjust=\"damage\" data-combat-target=\"" + escapeHtml(fighter.id) + "\">− Урон</button><button type=\"button\" class=\"button button--secondary\" data-combat-adjust=\"heal\" data-combat-target=\"" + escapeHtml(fighter.id) + "\">+ Лечение</button></span>" : ""}
            </li>
          `).join("")}
        </ol>
        ${(game.combat.events || []).length ? `<div class="game-combat__log"><strong>Журнал боя</strong><ol>${game.combat.events.slice().reverse().map((entry) => `<li><span>${escapeHtml(entry.message)}</span><time>${new Date(entry.created_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}</time></li>`).join("")}</ol></div>` : ""}
        ${isGameMaster ? `<div class="game-combat__actions"><button class="button button--primary" type="button" data-combat-action="next">Следующий ход →</button><button class="button button--secondary" type="button" data-combat-action="end">Завершить бой</button></div>` : ""}
        ${isGameMaster ? `<form class="games-form game-combat__attack" id="game-combat-attack-form">
          <strong>Атака</strong>
          <div class="game-combat__attack-fields">
            <label>Атакующий<select name="attacker_id">${game.combat.combatants.map((fighter) => `<option value="${escapeHtml(fighter.id)}">${escapeHtml(fighter.name)}</option>`).join("")}</select></label>
            <label>Цель<select name="target_id">${game.combat.combatants.map((fighter) => `<option value="${escapeHtml(fighter.id)}">${escapeHtml(fighter.name)}</option>`).join("")}</select></label>
            <label>Бонус атаки<input type="number" name="attack_bonus" min="-20" max="30" value="0" required></label>
            <label>Урон при попадании<input type="number" name="damage" min="1" max="1000" value="1" required></label>
          </div>
          <button class="button button--primary" type="submit">Бросить атаку d20</button>
        </form>` : ""}
      ` : isGameMaster ? `
        <form class="games-form game-combat__start" id="game-combat-form">
          <label>Противники <small>Каждый с новой строки: «Гоблин | 14 | 7 | 15» (имя | инициатива | HP | КБ). Инициативу можно пропустить; HP и КБ необязательны.</small>
            <textarea name="monsters" rows="3" maxlength="1400" placeholder="Гоблин | 14 | 7 | 15&#10;Орк | | 15/18 | 13&#10;Скелет"></textarea>
          </label>
          <button class="button button--primary" type="submit">Начать бой и бросить инициативу</button>
        </form>
      ` : "<p>Ведущий ещё не начал бой.</p>"}
    </div>
    <div class="game-detail__section">
      <strong>Недавние сессии</strong>
      ${sessions.length ? `<ul>${sessions.map((session) => `<li>${escapeHtml(session.title || "Сессия")} · ${session.xp_awarded || 0} XP${session.notes ? ` · ${escapeHtml(session.notes)}` : ""}</li>`).join("")}</ul>` : "<p>Сессий ещё не было.</p>"}
    </div>
    ${(game.access !== "public" && currentUser && (game.is_member || game.is_owner)) ? `
      <div class="game-detail__section">
        <strong>Код доступа</strong>
        <div class="game-access-code">
          <code>${escapeHtml(game.join_code || "Не назначен")}</code>
          ${game.is_owner ? `<button class="button button--secondary" type="button" data-game-action="regenerate-code">Сгенерировать новый</button>` : ""}
        </div>
        ${game.is_owner ? `<p>Чтобы участники нашли комнату, сообщи им также свой ник: ${escapeHtml(currentUser.display_name)}.</p>` : ""}
      </div>
    ` : ""}
    ${currentUser && (game.is_member || canJoin) && !isGameMaster ? `
      <div class="game-detail__section" id="game-hero-section">
        <strong>${currentHero ? "Мой персонаж" : "Создание персонажа"}</strong>
        ${canJoin && !currentHero ? "<p>Чтобы вступить в приключение, сначала создай персонажа. Ведущий комнаты исключение — ему герой не нужен.</p>" : ""}
        <form id="game-hero-form" class="games-form game-hero-create-form">
          <div class="game-hero-account"><span>НИК АККАУНТА BIBLIO</span><strong>${escapeHtml(currentUser.display_name || currentUser.username || "Игрок")}</strong><small>Подставлен автоматически из твоего профиля</small></div>
          <label>Имя героя<input name="hero_name" maxlength="80" value="${escapeHtml(heroName)}" placeholder="Например, Элиан Серебряный Лист" required /></label>
          <label>Раса <small>Выбери одну из 70 рас</small><select name="race" required>${races.map((race) => `<option value="${escapeHtml(race)}" ${heroRace === race ? "selected" : ""}>${escapeHtml(race)}</option>`).join("")}</select></label>
          <p class="game-hero-random-note">✦ Характеристики и очки навыков будут распределены случайно при создании. Повторно они не перебрасываются.</p>
          <button class="button button--primary" type="submit">${currentHero ? "Сохранить имя и расу" : "✦ Создать персонажа"}</button>
        </form>
      </div>
    ` : ""}
    ${canJoin && game.access !== "public" && !currentHero ? `<div class="game-detail__section"><strong>Вступление пока закрыто</strong><p>Сохрани героя выше — после этого появится форма входа.</p></div>` : ""}
    ${canJoin && game.access !== "public" && currentHero ? `
      <div class="game-detail__section">
        <strong>Вступить в комнату</strong>
        <form id="game-join-form" class="games-form">
          <label>Код доступа<input name="join_code" maxlength="32" placeholder="Введите код" required /></label>
          <label>Ник владельца<input name="owner_name" maxlength="60" placeholder="Имя из профиля владельца" required /></label>
          <button class="button button--primary" type="submit">Подтвердить вход</button>
        </form>
      </div>
    ` : ""}
    ${!isSoloAdventure && currentUser && Number(game.owner_id) === Number(currentUser.id) ? `
      <div class="game-detail__section">
        <strong>Провести сессию</strong>
        <form id="game-session-form" class="games-form">
          <label>Игрок
            <select name="user_id" required>${ownerOptions}</select>
          </label>
          <label>Название сессии<input name="title" maxlength="120" value="Сессия" required /></label>
          <label>XP <small>Стандартная награда за завершённую сессию на 3 часа — 100 XP.</small><input name="xp_awarded" type="number" min="0" max="5000" value="100" required /></label>
          <label>Заметки<textarea name="notes" maxlength="500" rows="2" placeholder="Что произошло?"></textarea></label>
          <button class="button button--primary" type="submit" ${heroes.length ? "" : "disabled"}>Записать сессию</button>
        </form>
        ${heroes.length ? "" : "<small>Сначала игрокам нужно создать персонажей.</small>"}
      </div>
    ` : ""}

  `;
  if (isSoloAdventure) {
    panel.querySelector(".game-combat")?.remove();
    panel.querySelector("#game-session-form")?.closest(".game-detail__section")?.remove();
    const sessionsHeading = [...panel.querySelectorAll(".game-detail__section > strong")].find((node) => node.textContent.trim() === "Недавние сессии");
    sessionsHeading?.closest(".game-detail__section")?.remove();
    panel.querySelectorAll("[data-solo-choice]").forEach((button) => button.addEventListener("click", async () => {
      panel.querySelectorAll("[data-solo-choice]").forEach((item) => { item.disabled = true; });
      try {
        await api("/api/games/" + game.id + "/story", { method: "POST", body: JSON.stringify({ choice_id: button.dataset.soloChoice }) });
        const refreshed = await api("/api/games/" + game.id);
        renderGameDetail(refreshed.game);
      } catch (error) {
        showToast(error.message);
        panel.querySelectorAll("[data-solo-choice]").forEach((item) => { item.disabled = false; });
      }
    }));
  }
  const introText = panel.querySelector(":scope > p");
  const detailList = panel.querySelector(":scope > .game-detail-list");
  if (introText || detailList) {
    const summary = createElement("section", "dnd-play-summary");
    summary.setAttribute("aria-label", "Сводка игровой комнаты");
    if (introText) summary.append(introText);
    if (detailList) summary.append(detailList);
    panel.insertBefore(summary, panel.querySelector(":scope > .game-detail__section"));
  }

  const dndAreaSpecs = [
    { key: "gm", label: "Панель ведущего", icon: "♛", match: /панель ведущего/i },
    { key: "progress", label: "Прогресс", icon: "✦", match: /лидерборд|прогресс|уровень/i },
    { key: "party", label: "Персонажи", icon: "♙", match: /герои|персонаж/i },
    { key: "dice", label: "Кубики", icon: "⚄", match: /кубик|бросок/i },
    { key: "combat", label: "Сражение", icon: "⚔", match: /боевая сцена|сражение|бой/i },
    { key: "journal", label: "Журнал", icon: "▤", match: /сессии|журнал/i },
    { key: "access", label: "Доступ", icon: "⌑", match: /код доступа|вступить в комнату/i },
    { key: "hero", label: "Мой герой", icon: "♟", match: /мой персонаж|создать персонажа/i },
    { key: "session", label: "Сессия", icon: "✎", match: /провести сессию/i },
  ];
  const detailSections = [...panel.querySelectorAll(":scope > .game-detail__section")];
  const usedKeys = new Set();
  const sectionEntries = detailSections.map((section, index) => {
    const heading = section.querySelector(":scope > strong, :scope > .game-combat__heading strong, :scope > .dnd-gm-dashboard__heading strong");
    const headingText = (heading?.textContent || "").trim();
    let spec = dndAreaSpecs.find((item) => item.match.test(headingText));
    if (!spec) spec = { key: "extra-" + index, label: headingText || "Дополнительно", icon: "·" };
    let key = spec.key;
    if (usedKeys.has(key)) key = key + "-" + index;
    usedKeys.add(key);
    const entry = { ...spec, key, section };
    section.id = "dnd-area-" + key;
    section.dataset.dndArea = key;
    section.classList.add("dnd-play-card");
    if (["party", "combat", "journal", "session"].includes(spec.key)) section.classList.add("dnd-play-card--wide");
    return entry;
  });
  const playNav = createElement("nav", "dnd-play-nav");
  playNav.setAttribute("aria-label", "Разделы игрового стола");
  const navLinks = [];
  sectionEntries.forEach(({ key, label, icon, section }, index) => {
    const link = createElement("a", index === 0 ? "is-active" : "");
    link.href = "#dnd-area-" + key;
    link.setAttribute("aria-controls", section.id);
    if (index === 0) link.setAttribute("aria-current", "location");
    link.append(createElement("span", "dnd-play-nav__icon", icon), createElement("span", "", label));
    link.addEventListener("click", () => {
      playNav.querySelectorAll("a").forEach((item) => {
        const active = item === link;
        item.classList.toggle("is-active", active);
        if (active) item.setAttribute("aria-current", "location");
        else item.removeAttribute("aria-current");
      });
    });
    navLinks.push(link);
    playNav.append(link);
  });
  const playGrid = createElement("div", "dnd-play-grid");
  detailSections.forEach((section) => playGrid.append(section));
  panel.append(playNav, playGrid);

  if ("IntersectionObserver" in window && sectionEntries.length) {
    panel._dndSectionObserver = new IntersectionObserver((entries) => {
      const visible = entries
        .filter((entry) => entry.isIntersecting)
        .sort((first, second) => second.intersectionRatio - first.intersectionRatio)[0];
      if (!visible) return;
      const activeKey = visible.target.dataset.dndArea;
      navLinks.forEach((link) => {
        const active = link.getAttribute("href") === "#dnd-area-" + activeKey;
        link.classList.toggle("is-active", active);
        if (active) link.setAttribute("aria-current", "location");
        else link.removeAttribute("aria-current");
      });
    }, { rootMargin: "-18% 0px -62% 0px", threshold: [0, 0.15, 0.35, 0.6] });
    sectionEntries.forEach(({ section }) => panel._dndSectionObserver.observe(section));
  }
  wrapDndWorkspace(panel, title, "rooms");

  if (isGameMaster) {
    const sceneInput = panel.querySelector("[data-gm-scene]");
    const notesInput = panel.querySelector("[data-gm-notes]");
    const saveStatus = panel.querySelector("[data-gm-save-status]");
    const savePrivateNotes = () => {
      try {
        localStorage.setItem(gmSceneKey, sceneInput?.value || "");
        localStorage.setItem(gmNotesKey, notesInput?.value || "");
        if (saveStatus) saveStatus.textContent = "Сохранено на этом устройстве · " + new Date().toLocaleTimeString("ru-RU", {hour:"2-digit",minute:"2-digit"});
      } catch {
        if (saveStatus) saveStatus.textContent = "Браузер не разрешил сохранить заметки. Скопируй их отдельно.";
      }
    };
    sceneInput?.addEventListener("input", savePrivateNotes);
    notesInput?.addEventListener("input", savePrivateNotes);
    const xpForm = panel.querySelector("#game-gm-xp-form");
    xpForm?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = new FormData(xpForm);
      const amount = Number(data.get("amount"));
      if (!Number.isInteger(amount) || amount < 1 || amount > 5000) {
        showToast("Количество XP должно быть от 0 до 5000");
        return;
      }
      try {
        await api("/api/games/" + game.id + "/xp", {
          method: "POST",
          body: JSON.stringify({ user_id: Number(data.get("user_id")), amount, reason: String(data.get("reason") || "Награда").trim() }),
        });
        const refreshedGame = await api("/api/games/" + game.id);
        renderGameDetail(refreshedGame.game);
        showToast("Опыт выдан персонажу");
      } catch (error) {
        showToast(error.message);
      }
    });
  }

    panel.querySelector('[data-game-action="back"]')?.addEventListener("click", () => {
    const gamePath = game.catalog_game_slug
      ? `/games/${encodeURIComponent(game.catalog_game_slug)}`
      : "/games";
    const destination = game.catalog_game_slug && /\/play\/?$/.test(location.pathname)
      ? `${gamePath}/play`
      : gamePath;
    window.location.assign(destination);
  });

  const combatForm = panel.querySelector("#game-combat-form");
  combatForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const monsters = String(new FormData(combatForm).get("monsters") || "").split(/\\r?\\n/).map((line) => line.trim()).filter(Boolean);
    if (monsters.length > 12 || monsters.some((line) => line.length > 100)) {
      showToast("Добавь не более 12 противников, до 100 символов каждый");
      return;
    }
    try {
      await api(`/api/games/${game.id}/combat`, { method: "POST", body: JSON.stringify({ action: "start", monsters }) });
      const refreshedGame = await api(`/api/games/${game.id}`);
      renderGameDetail(refreshedGame.game);
      showToast("Бой начался — инициатива определена");
    } catch (error) {
      showToast(error.message);
    }
  });
  panel.querySelectorAll("[data-combat-action]").forEach((button) => {
    button.addEventListener("click", async () => {
      const release = beginButtonAction(button);
      if (!release) return;
      try {
        await api(`/api/games/${game.id}/combat`, { method: "POST", body: JSON.stringify({ action: button.dataset.combatAction }) });
        const refreshedGame = await api(`/api/games/${game.id}`);
        renderGameDetail(refreshedGame.game);
        showToast(button.dataset.combatAction === "next" ? "Ход передан следующему участнику" : "Бой завершён");
      } catch (error) {
        showToast(error.message);
      } finally {
        release();
      }
    });
  });
  panel.querySelectorAll("[data-combat-adjust]").forEach((button) => {
    button.addEventListener("click", async () => {
      const release = beginButtonAction(button);
      if (!release) return;
      const amountInput = panel.querySelector('[data-combat-amount="' + button.dataset.combatTarget + '"]');
      const amount = Number(amountInput?.value || 0);
      if (!Number.isInteger(amount) || amount < 1 || amount > 1000) {
        showToast("Укажи значение от 1 до 1000");
        release();
        return;
      }
      try {
        await api("/api/games/" + game.id + "/combat", {
          method: "POST",
          body: JSON.stringify({ action: button.dataset.combatAdjust, target_id: button.dataset.combatTarget, amount }),
        });
        const refreshedGame = await api("/api/games/" + game.id);
        renderGameDetail(refreshedGame.game);
        showToast(button.dataset.combatAdjust === "damage" ? "Урон применён" : "Здоровье восстановлено");
      } catch (error) {
        showToast(error.message);
      } finally {
        release();
      }
    });
  });

  const combatAttackForm = panel.querySelector("#game-combat-attack-form");
  combatAttackForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const formData = new FormData(combatAttackForm);
    const payload = {
      action: "attack",
      attacker_id: formData.get("attacker_id"),
      target_id: formData.get("target_id"),
      attack_bonus: Number(formData.get("attack_bonus")),
      damage: Number(formData.get("damage")),
    };
    try {
      await api("/api/games/" + game.id + "/combat", { method: "POST", body: JSON.stringify(payload) });
      const refreshedGame = await api("/api/games/" + game.id);
      renderGameDetail(refreshedGame.game);
      showToast("Результат атаки добавлен в журнал боя");
    } catch (error) {
      showToast(error.message);
    }
  });

  const createHeroButton = panel.querySelector('[data-game-action="create-hero"]');
  if (createHeroButton) {
    createHeroButton.addEventListener("click", () => {
      const heroSection = panel.querySelector("#game-hero-section");
      heroSection?.scrollIntoView({ behavior: "smooth", block: "center" });
      heroSection?.querySelector('input[name="hero_name"]')?.focus({ preventScroll: true });
    });
  }

  const joinButton = panel.querySelector('[data-game-action="join"]');
  if (joinButton) {
    joinButton.addEventListener("click", async () => {
      const release = beginButtonAction(joinButton);
      if (!release) return;
      try {
        let payload = {};
        if (game.access !== "public") {
          const code = window.prompt("Введи код доступа к комнате", "");
          if (code === null) return;
          payload = { join_code: code.trim() };
        }
        await api(`/api/games/${game.id}/join`, { method: "POST", body: JSON.stringify(payload) });
        const refreshedGame = await api(`/api/games/${game.id}`);
        renderGameDetail(refreshedGame.game);
        showToast("Ты вступил в комнату");
      } catch (error) {
        showToast(error.message);
      } finally {
        release();
      }
    });
  }

  const joinForm = panel.querySelector("#game-join-form");
  if (joinForm) {
    joinForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        const formData = new FormData(joinForm);
        await api(`/api/games/${game.id}/join`, {
          method: "POST",
          body: JSON.stringify({
            join_code: formData.get("join_code") || "",
            owner_name: formData.get("owner_name") || "",
          }),
        });
        const refreshedGame = await api(`/api/games/${game.id}`);
        renderGameDetail(refreshedGame.game);
        showToast("Ты вступил в комнату");
      } catch (error) {
        showToast(error.message);
      }
    });
  }

  const leaveButton = panel.querySelector('[data-game-action="leave"]');
  if (leaveButton) {
    leaveButton.addEventListener("click", async () => {
      try {
        await api(`/api/games/${game.id}/leave`, { method: "DELETE" });
        const gamePath = game.catalog_game_slug
          ? `/games/${encodeURIComponent(game.catalog_game_slug)}`
          : "/games";
        window.location.assign(game.catalog_game_slug ? `${gamePath}/play` : gamePath);
        showToast("Ты покинул комнату");
      } catch (error) {
        showToast(error.message);
      }
    });
  }

  const regenerateCodeButton = panel.querySelector('[data-game-action="regenerate-code"]');
  if (regenerateCodeButton) {
    regenerateCodeButton.addEventListener("click", async () => {
      const release = beginButtonAction(regenerateCodeButton);
      if (!release) return;
      try {
        const result = await api(`/api/games/${game.id}/join-code`, { method: "POST", body: JSON.stringify({}) });
        const refreshedGame = await api(`/api/games/${game.id}`);
        renderGameDetail(refreshedGame.game);
        showToast(result.game?.join_code ? `Новый код: ${result.game.join_code}` : "Код доступа обновлён");
      } catch (error) {
        showToast(error.message);
      } finally {
        release();
      }
    });
  }

  const heroForm = panel.querySelector("#game-hero-form");
  if (heroForm) {
    heroForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const formData = new FormData(heroForm);
      try {
        const payload = {
          name: formData.get("hero_name") || "",
          race: formData.get("race") || "",
        };
        const result = await api(`/api/games/${game.id}/characters`, { method: "POST", body: JSON.stringify(payload) });
        if (result.character) {
          const refreshedGame = await api(`/api/games/${game.id}`);
          renderGameDetail(refreshedGame.game);
          showToast("Герой сохранён");
        }
      } catch (error) {
        showToast(error.message);
      }
    });
  }

  panel.querySelectorAll(".game-spellbook__configure").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = new FormData(form);
      const spell_slots_max = Array.from({length:9},(_,i)=>Number(data.get("max_"+(i+1))));
      const spell_slots = Array.from({length:9},(_,i)=>Number(data.get("left_"+(i+1))));
      if ([...spell_slots_max, ...spell_slots].some((value) => !Number.isInteger(value) || value < 0 || value > 20) || spell_slots.some((value,index)=>value>spell_slots_max[index])) {
        showToast("Проверь ячейки: остаток не может превышать максимум"); return;
      }
      try {
        await api("/api/games/"+game.id+"/characters/"+form.dataset.heroUserId, {method:"PATCH",body:JSON.stringify({spell_slots_max,spell_slots})});
        const refreshedGame = await api("/api/games/"+game.id); renderGameDetail(refreshedGame.game); showToast("Ячейки заклинаний сохранены");
      } catch (error) { showToast(error.message); }
    });
  });

  panel.querySelectorAll(".game-spellbook__cast").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault(); const data = new FormData(form);
      try {
        const result = await api("/api/games/"+game.id+"/characters/"+form.dataset.heroUserId+"/cast", {method:"POST",body:JSON.stringify({spell:data.get("spell"),level:Number(data.get("level"))})});
        const refreshedGame = await api("/api/games/"+game.id); renderGameDetail(refreshedGame.game);
        showToast(result.cast.effect === "healing" ? "Заклинание восстановило " + result.cast.healing + " HP" : (result.cast.level === 0 ? "Заговор использован" : "Заклинание использовано · ячейка списана"));
      } catch (error) { showToast(error.message); }
    });
  });

  panel.querySelectorAll("[data-spell-rest-user-id]").forEach((button) => {
    button.addEventListener("click", async () => {
      if (!window.confirm("Восстановить все ячейки заклинаний этого персонажа?")) return;
      try {
        await api("/api/games/"+game.id+"/characters/"+button.dataset.spellRestUserId+"/rest", {method:"POST",body:JSON.stringify({type:"long"})});
        const refreshedGame = await api("/api/games/"+game.id); renderGameDetail(refreshedGame.game); showToast("Ячейки восстановлены после продолжительного отдыха");
      } catch (error) { showToast(error.message); }
    });
  });

  panel.querySelectorAll(".game-hero-card__loadout").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const formData = new FormData(form);
      const toList = (value) => String(value || "").split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
      const inventory = toList(formData.get("inventory"));
      const spells = toList(formData.get("spells"));
      if (inventory.length > 40 || spells.length > 40 || [...inventory, ...spells].some((item) => item.length > 100)) {
        showToast("Максимум 40 записей в каждом списке, до 100 символов каждая");
        return;
      }
      try {
        await api(`/api/games/${game.id}/characters/${form.dataset.heroUserId}`, {
          method: "PATCH",
          body: JSON.stringify({ inventory, spells }),
        });
        const refreshedGame = await api(`/api/games/${game.id}`);
        renderGameDetail(refreshedGame.game);
        showToast("Инвентарь и заклинания сохранены");
      } catch (error) {
        showToast(error.message);
      }
    });
  });

  panel.querySelectorAll(".game-hero-card__hp-form").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const hp = Number(new FormData(form).get("hp"));
      const hero = heroes.find((item) => Number(item.user_id) === Number(form.dataset.heroUserId));
      if (!hero || !Number.isInteger(hp) || hp < 0 || hp > Number(hero.max_hp || 10)) {
        showToast("Проверь значение здоровья");
        return;
      }
      try {
        await api(`/api/games/${game.id}/characters/${form.dataset.heroUserId}`, {
          method: "PATCH",
          body: JSON.stringify({ hp }),
        });
        const refreshedGame = await api(`/api/games/${game.id}`);
        renderGameDetail(refreshedGame.game);
        showToast("Здоровье персонажа обновлено");
      } catch (error) {
        showToast(error.message);
      }
    });
  });

  panel.querySelectorAll(".game-hero-card__form").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const formData = new FormData(form);
      const payload = Object.fromEntries(GAME_STAT_FIELDS.map((field) => [
        field.key,
        Number(formData.get(field.key)),
      ]));
      try {
        await api(`/api/games/${game.id}/characters/${form.dataset.heroUserId}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        const refreshedGame = await api(`/api/games/${game.id}`);
        renderGameDetail(refreshedGame.game);
        showToast("Параметры персонажа обновлены");
      } catch (error) {
        showToast(error.message);
      }
    });
  });

  const dicePanel = panel.querySelector(".game-dice");
  if (dicePanel) {
    let selectedSides = 20;
    let selectedMode = "normal";
    let rolling = false;
    const face = dicePanel.querySelector(".game-dice__face");
    const result = dicePanel.querySelector(".game-dice__result");
    const rollButton = dicePanel.querySelector("[data-dice-roll]");
    const modifierInput = dicePanel.querySelector("[data-dice-modifier]");
    const historyNode = dicePanel.querySelector("[data-dice-history]");
    const historyKey = "biblio-dnd-roll-history-" + game.id;
    let history = [];
    try {
      const saved = JSON.parse(localStorage.getItem(historyKey) || "[]");
      if (Array.isArray(saved)) history = saved.slice(0, 12);
    } catch { history = []; }
    const randomDie = (sides) => {
      if (globalThis.crypto?.getRandomValues) {
        const limit = Math.floor(0x100000000 / sides) * sides;
        const randomValue = new Uint32Array(1);
        do { globalThis.crypto.getRandomValues(randomValue); } while (randomValue[0] >= limit);
        return (randomValue[0] % sides) + 1;
      }
      return Math.floor(Math.random() * sides) + 1;
    };
    const renderHistory = () => {
      if (!historyNode) return;
      historyNode.replaceChildren();
      if (!history.length) {
        historyNode.append(createElement("p", "game-dice__history-empty", "Здесь появятся последние броски на этом устройстве."));
        return;
      }
      history.forEach((entry) => {
        const item = createElement("div", "game-dice__history-item");
        item.append(createElement("span", "", entry.label), createElement("strong", "", String(entry.total)), createElement("small", "", entry.time));
        historyNode.append(item);
      });
    };
    renderHistory();
    dicePanel.querySelectorAll("[data-die-sides]").forEach((button) => {
      button.addEventListener("click", () => {
        selectedSides = Number(button.dataset.dieSides);
        dicePanel.querySelectorAll("[data-die-sides]").forEach((option) => {
          const selected = option === button;
          option.classList.toggle("is-selected", selected);
          option.setAttribute("aria-pressed", String(selected));
        });
        rollButton.textContent = "Бросить d" + selectedSides;
      });
    });
    dicePanel.querySelectorAll("[data-dice-mode]").forEach((button) => {
      button.addEventListener("click", () => {
        selectedMode = button.dataset.diceMode;
        dicePanel.querySelectorAll("[data-dice-mode]").forEach((option) => {
          const selected = option === button;
          option.classList.toggle("is-selected", selected);
          option.setAttribute("aria-pressed", String(selected));
        });
      });
    });
    rollButton.addEventListener("click", () => {
      if (rolling) return;
      const modifier = Number(modifierInput?.value || 0);
      if (!Number.isInteger(modifier) || modifier < -30 || modifier > 30) {
        showToast("Модификатор должен быть от −30 до +30");
        return;
      }
      rolling = true;
      rollButton.disabled = true;
      result.textContent = "Кубик катится…";
      face.classList.remove("is-rolling");
      void face.offsetWidth;
      face.classList.add("is-rolling");
      const rolls = selectedMode === "normal" ? [randomDie(selectedSides)] : [randomDie(selectedSides), randomDie(selectedSides)];
      const value = selectedMode === "advantage" ? Math.max(...rolls) : selectedMode === "disadvantage" ? Math.min(...rolls) : rolls[0];
      const total = value + modifier;
      const modifierLabel = modifier > 0 ? " + " + modifier : modifier < 0 ? " − " + Math.abs(modifier) : "";
      const modeLabel = selectedMode === "advantage" ? " · преимущество" : selectedMode === "disadvantage" ? " · помеха" : "";
      const rollLabel = "d" + selectedSides + (rolls.length > 1 ? " [" + rolls.join(", ") + "]" : "") + modifierLabel + modeLabel;
      window.setTimeout(() => {
        face.classList.remove("is-rolling");
        face.textContent = String(total);
        result.textContent = "Бросок " + rollLabel + " = " + total + (selectedSides === 20 && value === 20 ? " · критический успех!" : selectedSides === 20 && value === 1 ? " · критический провал!" : "");
        history.unshift({ label: rollLabel, total, time: new Date().toLocaleTimeString("ru-RU", {hour:"2-digit",minute:"2-digit"}) });
        history = history.slice(0, 12);
        try { localStorage.setItem(historyKey, JSON.stringify(history)); } catch {}
        renderHistory();
        rolling = false;
        rollButton.disabled = false;
      }, 650);
    });
  }

  const sessionForm = panel.querySelector("#game-session-form");
  if (sessionForm) {
    sessionForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const formData = new FormData(sessionForm);
      const userId = formData.get("user_id");
      try {
        const payload = {
          user_id: userId ? Number(userId) : null,
          title: formData.get("title") || "Сессия",
          xp_awarded: Number(formData.get("xp_awarded") || 0),
          notes: formData.get("notes") || "",
        };
        const result = await api(`/api/games/${game.id}/sessions`, { method: "POST", body: JSON.stringify(payload) });
        if (result.session) {
          const refreshedGame = await api(`/api/games/${game.id}`);
          renderGameDetail(refreshedGame.game);
          showToast("Сессия сохранена и XP начислен");
        }
      } catch (error) {
        showToast(error.message);
      }
    });
  }
}

async function createGameRoom(event) {
  event.preventDefault();
  if (!currentUser) {
    openDialog("auth-dialog");
    return;
  }
  const form = event.currentTarget;
  const formData = new FormData(form);
  const payload = {
    name: formData.get("name") || "",
    description: formData.get("description") || "",
    access: formData.get("access") || "public",
    join_code: formData.get("join_code") || "",
    catalog_game_slug: activeCatalogGameSlug,
    game_mode: formData.get("game_mode") || "gm",
    scenario_id: formData.get("scenario_id") || "ashfall",
  };
  const submit = form.querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    await api("/api/games", { method: "POST", body: JSON.stringify(payload) });
    await openCatalogGame(activeCatalogGameSlug);
    showToast("Комната создана");
  } catch (error) {
    showToast(error.message);
  } finally {
    submit.disabled = false;
  }
}

async function joinPrivateGame(event) {
  event.preventDefault();
  if (!currentUser) {
    openDialog("auth-dialog");
    return;
  }
  const form = event.currentTarget;
  const formData = new FormData(form);
  const submit = form.querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    const result = await api("/api/games/enter", {
      method: "POST",
      body: JSON.stringify({
        code: formData.get("code") || "",
        owner_name: formData.get("owner_name") || "",
      }),
    });
    const gameResult = await api(`/api/games/${result.game_id}`);
    renderGameDetail(gameResult.game);
    showToast("Ты вступил в закрытую комнату");
  } catch (error) {
    showToast(error.message);
  } finally {
    submit.disabled = false;
  }
}

let communityPeopleRequestId = 0;
let communityPeopleOffset = 0;
let communityPeopleSearchTerm = "";

function isCurrentCommunityPeopleRequest(requestId, latestRequestId, search, latestSearch) {
  return requestId === latestRequestId && search === latestSearch;
}

let selectedClubTopicId = null;
let clubTopicsCache = [];

function renderClubTopics() {
  const list = document.querySelector("#club-topic-list");
  if (!list) return;
  list.replaceChildren();
  if (!currentUser) {
    const empty = createElement("div", "community-feed-empty");
    empty.append(createElement("p", "", "Войди в аккаунт, чтобы читать обсуждения и участвовать в книжном клубе."));
    const login = createElement("button", "button button--primary", "Войти в Biblio");
    login.type = "button";
    login.addEventListener("click", () => openDialog("auth-dialog", login));
    empty.append(login);
    list.append(empty);
    return;
  }
  if (!clubTopicsCache.length) {
    list.append(createElement("p", "community-empty", "Пока нет обсуждений. Создай первую тему!"));
    return;
  }
  clubTopicsCache.forEach((topic) => {
    const card = createElement("button", "club-topic-card");
    card.type = "button";
    card.dataset.topicId = String(topic.id);
    const top = createElement("div", "club-topic-card__top");
    top.append(createElement("span", "club-topic-card__category", topic.category || "Общее"));
    top.append(createElement("span", "club-topic-card__count", String(topic.message_count || 0) + " ответов"));
    card.append(top);
    card.append(createElement("strong", "club-topic-card__title", topic.title));
    card.append(createElement("p", "club-topic-card__excerpt", topic.body));
    const meta = createElement("div", "club-topic-card__meta");
    meta.append(createElement("span", "", topic.author?.display_name || "Участник"));
    meta.append(createElement("time", "", new Date(topic.updated_at || topic.created_at).toLocaleDateString("ru-RU")));
    card.append(meta);
    card.addEventListener("click", () => openClubTopic(topic.id));
    list.append(card);
  });
}

async function loadClubTopics() {
  const form = document.querySelector("#club-topic-form");
  if (!currentUser) {
    if (form) form.hidden = true;
    clubTopicsCache = [];
    document.querySelector("#club-topic-count").textContent = "";
    renderClubTopics();
    return;
  }
  if (form) form.hidden = false;
  const result = await api("/api/club/topics?limit=50");
  clubTopicsCache = result.topics || [];
  document.querySelector("#club-topic-count").textContent = "Тем: " + (result.total || 0);
  renderClubTopics();
}

async function openClubTopic(topicId) {
  const result = await api("/api/club/topics/" + encodeURIComponent(topicId) + "/messages");
  selectedClubTopicId = Number(topicId);
  const panel = document.querySelector("#club-discussion-panel");
  const detail = document.querySelector("#club-topic-detail");
  const messages = document.querySelector("#club-message-list");
  if (!panel || !detail || !messages) return;
  panel.hidden = false;
  detail.replaceChildren(
    createElement("span", "club-topic-card__category", result.topic.category || "Общее"),
    createElement("h2", "", result.topic.title),
    createElement("p", "", result.topic.body),
  );
  messages.replaceChildren();
  if (!(result.messages || []).length) {
    messages.append(createElement("p", "community-empty", "Пока нет ответов. Начни обсуждение!"));
  } else {
    result.messages.forEach((message) => {
      const card = createElement("article", "club-message-card");
      const meta = createElement("div", "club-message-card__meta");
      meta.append(
        createElement("strong", "", message.author?.display_name || "Участник"),
        createElement("time", "", new Date(message.created_at).toLocaleString("ru-RU")),
      );
      card.append(meta, createElement("p", "", message.body));
      messages.append(card);
    });
  }
  document.querySelector("#club-message-form").hidden = !currentUser;
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function loadClubPage() {
  const panel = document.querySelector("#club-discussion-panel");
  if (panel) panel.hidden = true;
  selectedClubTopicId = null;
  try {
    await loadClubTopics();
    const topicHash = location.hash.match(/^#topic\/(\d+)$/);
    if (topicHash && currentUser) await openClubTopic(Number(topicHash[1]));
  } catch (error) {
    document.querySelector("#club-topic-list")?.replaceChildren(createElement("p", "community-empty", error.message || "Не удалось загрузить обсуждения."));
  }
}

async function renderCommunityPeople(search = "", append = false) {
  const list = document.querySelector("#community-people");
  const empty = document.querySelector("#community-empty");
  const count = document.querySelector("#community-result-count");
  const loadMore = document.querySelector("#community-load-more");
  if (!list) return;

  const normalizedSearch = String(search || "").trim();
  if (!append) {
    communityPeopleSearchTerm = normalizedSearch;
    communityPeopleOffset = 0;
    if (loadMore) {
      loadMore.hidden = true;
      loadMore.disabled = false;
      loadMore.textContent = "Показать ещё участников";
    }
    list.replaceChildren(createElement("p", "community-loading", "Загружаем участников…"));
  } else {
    if (normalizedSearch !== communityPeopleSearchTerm) return;
    if (loadMore) {
      loadMore.disabled = true;
      loadMore.textContent = "Загружаем…";
    }
  }

  const requestId = ++communityPeopleRequestId;
  const offset = append ? communityPeopleOffset : 0;
  try {
    const result = await api(
      `/api/users?limit=36&offset=${offset}&q=${encodeURIComponent(normalizedSearch)}`,
    );
    if (!isCurrentCommunityPeopleRequest(requestId, communityPeopleRequestId, normalizedSearch, communityPeopleSearchTerm)) return;

    const people = Array.isArray(result.users) ? result.users : [];
    if (!append) list.replaceChildren();
    count.textContent = `Участников: ${result.total}`;
    people.forEach((person) => {
      const card = createElement("article", "community-person-card");
      const identity = createElement("a", "community-person-identity");
      identity.href = `/users/${person.id}`;
      const avatar = createElement("span", "community-person-avatar");
      const fallback = person.display_name.trim().charAt(0).toLocaleUpperCase("ru") || "B";
      if (person.avatar_url) {
        const image = document.createElement("img");
        image.alt = "";
        image.loading = "lazy";
        image.decoding = "async";
        image.addEventListener("error", () => {
          avatar.replaceChildren();
          avatar.textContent = fallback;
        }, { once: true });
        avatar.append(image);
        image.src = person.avatar_url;
      } else avatar.textContent = fallback;
      const name = createElement("strong", "", person.display_name);
      const bio = createElement("span", "community-person-bio", person.bio || "Пока без описания");
      identity.append(avatar, createElement("span", "community-person-copy"));
      identity.lastElementChild.append(name, bio);

      const stats = createElement("div", "community-person-stats");
      const followers = createElement("a", "", `Подписчики · ${person.followers_count}`);
      followers.href = `/users/${person.id}#followers`;
      const following = createElement("a", "", `Подписки · ${person.following_count}`);
      following.href = `/users/${person.id}#following`;
      stats.append(followers, following);

      const actions = createElement("div", "community-person-actions");
      if (!person.is_self) {
        const report = createElement("button", "button button--secondary", "Пожаловаться");
        report.type = "button";
        report.addEventListener("click", () => openTargetReport("user", person.id, "аккаунте «" + person.display_name + "»", person));
        actions.append(report);

        const button = createElement(
          "button",
          person.is_following ? "button button--secondary" : "button button--primary",
          person.is_following ? "Отписаться" : "Подписаться",
        );
        button.type = "button";
        button.setAttribute("aria-pressed", String(person.is_following));
        button.addEventListener("click", async () => {
          if (!currentUser) {
            openDialog("auth-dialog", button);
            return;
          }
          button.disabled = true;
          try {
            const next = !person.is_following;
            await api(`/api/users/${person.id}/follow`, {
              method: next ? "POST" : "DELETE",
              body: "{}",
            });
            showToast(next ? "Подписка оформлена" : "Вы отписались");
            await renderCommunityPeople(document.querySelector("#community-search").value.trim());
          } catch (error) {
            showToast(error.message);
            button.disabled = false;
          }
        });
        actions.append(button);
      } else {
        actions.append(createElement("span", "community-you-label", "Это вы"));
      }
      card.append(identity, stats, actions);
      list.append(card);
    });

    communityPeopleOffset = offset + people.length;
    const total = Math.max(0, Number(result.total) || 0);
    empty.hidden = total > 0;
    if (loadMore) {
      loadMore.hidden = communityPeopleOffset >= total;
      loadMore.disabled = false;
      loadMore.textContent = "Показать ещё участников";
    }
  } catch (error) {
    if (!isCurrentCommunityPeopleRequest(requestId, communityPeopleRequestId, normalizedSearch, communityPeopleSearchTerm)) return;
    if (!append) list.replaceChildren(createElement("p", "community-loading", error.message));
    else showToast(error.message);
    empty.hidden = true;
    if (loadMore) {
      loadMore.disabled = false;
      loadMore.textContent = "Показать ещё участников";
    }
  }
}

async function renderCommunityFeed() {
  const panel = document.querySelector("#community-feed");
  const list = document.querySelector("#community-feed-list");
  if (!panel || !list) return;
  if (!currentUser) { panel.hidden = true; return; }
  panel.hidden = false;
  list.replaceChildren(createElement("p", "community-loading", "Загружаем ленту…"));
  try {
    const result = await api("/api/feed?limit=20");
    list.replaceChildren();
    result.items.forEach((item) => {
      const card = createElement("article", "community-feed-card");
      const head = createElement("a", "community-feed-author");
      head.href = `/users/${item.user.id}`;
      const avatar = createElement("span", "community-notification-avatar");
      const fallback = item.user.display_name.trim().charAt(0).toLocaleUpperCase("ru") || "B";
      if (item.user.avatar_url) {
        const image = document.createElement("img");
        image.alt = "";
        image.loading = "lazy"; image.decoding = "async";
        image.addEventListener("error", () => { avatar.replaceChildren(); avatar.textContent = fallback; }, { once: true });
        avatar.append(image);
        image.src = item.user.avatar_url;
      } else avatar.textContent = fallback;
      const isPhoto = item.type === "photo_published" && item.photo;
      const isAchievement = item.type === "achievement_unlocked" && item.achievement;
      const isFollow = item.type === "user_followed" && item.target_user;
      const activityLabel = isPhoto ? "опубликовал(а) новую фотографию" : isAchievement ? "получил(а) достижение" : isFollow ? "подписался(ась) на пользователя" : "опубликовал(а) новую книгу";
      const author = createElement("span", "community-feed-author-copy");
      author.append(createElement("strong", "", item.user.display_name), createElement("small", "", activityLabel));
      head.append(avatar, author);
      const actions = createElement("div", "community-feed-actions");
      if (isAchievement) {
        const achievement = item.achievement;
        const panel = createElement("div", "community-feed-achievement");
        const symbol = createElement("span", "community-feed-achievement-icon", achievement.icon || "✦");
        const copy = createElement("span", "community-feed-achievement-copy");
        copy.append(createElement("strong", "", achievement.title || "Достижение"));
        if (achievement.description) copy.append(createElement("small", "", achievement.description));
        if (achievement.points) copy.append(createElement("small", "", "+" + achievement.points + " очков"));
        panel.append(symbol, copy);
        const open = createElement("a", "button button--secondary", "Профиль автора");
        open.href = "/users/" + item.user.id;
        actions.append(open); card.append(head, panel, actions);
      } else if (isFollow) {
        const sentence = createElement("p", "community-feed-description");
        sentence.append(document.createTextNode("Теперь подписан(а) на "));
        const target = createElement("a", "text-link", item.target_user.display_name);
        target.href = "/users/" + item.target_user.id;
        sentence.append(target, document.createTextNode("."));
        const open = createElement("a", "button button--secondary", "Открыть профиль");
        open.href = "/users/" + item.user.id;
        actions.append(open); card.append(head, sentence, actions);
      } else if (isPhoto) {
        const photo = item.photo;
        const image = document.createElement("img");
        image.className = "community-feed-photo";
        image.src = photo.thumbnail_url || photo.image_url;
        image.alt = photo.title || "Новая фотография";
        image.loading = "lazy"; image.decoding = "async";
        image.addEventListener("error", () => image.remove(), { once: true });
        const title = createElement("h3", "", photo.title || "Новая фотография");
        const description = createElement("p", "community-feed-description", photo.description || "Новая работа фотографа сообщества Biblio.");
        const open = createElement("a", "button button--primary", "Открыть портфолио");
        open.href = `/photographers#photographer/${item.user.id}`;
        actions.append(open);
        card.append(head, image, title, description, actions);
      } else {
        const book = item.book || {};
        const title = createElement("h3", "", book.title || "Новая книга");
        const description = createElement("p", "community-feed-description", book.description || "Автор пока не добавил описание.");
        const meta = createElement("div", "community-feed-meta");
        [book.genre, book.age_rating].filter(Boolean).forEach((value) => meta.append(createElement("span", "", value)));
        const read = createElement("a", "button button--primary", "Открыть книгу");
        read.href = `/catalog#book/${book.id}`;
        actions.append(read);
        card.append(head, title, description, meta, actions);
      }
      list.append(card);
    });
    if (!result.items.length) {
      const empty = createElement("div", "community-feed-empty");
      empty.append(createElement("strong", "", "Твоя лента пока пуста"), createElement("p", "", "Подпишись на авторов и читателей — их новые книги появятся здесь."));
      const link = createElement("a", "text-link", "Найти участников →");
      link.href = "/community";
      empty.append(link);
      list.append(empty);
    }
  } catch (error) { list.replaceChildren(createElement("p", "community-empty", error.message)); }
}

async function renderCommunityNotifications() {
  const panel = document.querySelector("#community-notifications");
  const list = document.querySelector("#community-notification-list");
  const unread = document.querySelector("#community-unread-count");
  if (!panel || !list) return;
  if (!currentUser) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  try {
    const result = await api("/api/notifications?limit=12");
    unread.textContent = result.unread ? `Непрочитанных: ${result.unread}` : "Всё просмотрено";
    const markRead = document.querySelector("#community-mark-read");
    markRead.hidden = result.unread === 0;
    markRead.onclick = async () => {
      markRead.disabled = true;
      try {
        await api("/api/notifications/read", { method: "POST", body: "{}" });
        await renderCommunityNotifications();
      } catch (error) { showToast(error.message); }
      finally { markRead.disabled = false; }
    };
    list.replaceChildren();
    result.notifications.forEach((item) => {
      const row = createElement("a", "community-notification");
      row.href = item.type === "club_message" ? `/club#topic/${item.target_id}` : item.type === "direct_message" ? "/messages?user=" + item.actor.id : item.type === "achievement_unlocked" ? "/achievements" : `/users/${item.actor.id}`;
      const avatar = createElement("span", "community-notification-avatar");
      const fallback = item.actor.display_name.trim().charAt(0).toLocaleUpperCase("ru") || "B";
      if (item.actor.avatar_url) {
        const image = document.createElement("img");
        image.alt = "";
        image.loading = "lazy"; image.decoding = "async";
        image.addEventListener("error", () => { avatar.replaceChildren(); avatar.textContent = fallback; }, { once: true });
        avatar.append(image);
        image.src = item.actor.avatar_url;
      } else avatar.textContent = fallback;
      const message = createElement("span", "community-notification-copy");
      const notificationText = item.type === "club_message" ? " ответил(а) в вашей теме книжного клуба" : item.type === "direct_message" ? " отправил(а) вам сообщение" : item.type === "achievement_unlocked" ? " получил(а) новое достижение" : " подписался на ваш профиль";
      message.append(createElement("strong", "", item.actor.display_name), document.createTextNode(notificationText));
      row.append(avatar, message, createElement("time", "", new Date(item.created_at).toLocaleDateString("ru-RU")));
      if (!item.read_at) row.classList.add("is-unread");
      list.append(row);
    });
    if (!result.notifications.length) list.append(createElement("p", "community-empty", "Пока новых уведомлений нет."));
  } catch (error) {
    list.replaceChildren(createElement("p", "community-empty", error.message));
  }
}

function openPublicPhotoViewer(photos, initialIndex = 0) {
  if (!Array.isArray(photos) || !photos.length) return;

  // Keep exactly one viewer alive. A previous close may still have a queued
  // focus/scroll restoration frame, so that restoration is canceled by state.
  const previousViewer = window.__biblioActivePhotoViewer;
  const previousFocus = previousViewer?.returnFocus?.isConnected
    ? previousViewer.returnFocus
    : (document.activeElement instanceof HTMLElement ? document.activeElement : null);
  const returnScrollY = Number.isFinite(previousViewer?.returnScrollY)
    ? previousViewer.returnScrollY
    : window.scrollY;
  if (previousViewer?.close) previousViewer.close({ restoreFocus: false, restoreScroll: false });
  document.querySelectorAll(".public-photo-viewer").forEach((node) => node.remove());
  document.body.classList.remove("public-photo-viewer-open");

  const overlay = document.createElement("div");
  overlay.className = "public-photo-viewer";
  overlay.setAttribute("aria-label", "Просмотр опубликованных фотографий");
  const panel = document.createElement("section");
  panel.className = "public-photo-viewer__panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-modal", "true");
  panel.setAttribute("aria-label", "Просмотр опубликованных фотографий");
  panel.tabIndex = -1;
  const topbar = createElement("div", "public-photo-viewer__topbar");
  const brand = createElement("span", "public-photo-viewer__brand", "Biblio / Фотографии");
  const close = createElement("button", "public-photo-viewer__close", "×");
  close.type = "button";
  close.setAttribute("aria-label", "Закрыть просмотр");
  topbar.append(brand, close);
  const frame = createElement("div", "public-photo-viewer__frame");
  const previous = createElement("button", "public-photo-viewer__nav public-photo-viewer__nav--previous", "‹");
  previous.type = "button";
  previous.setAttribute("aria-label", "Предыдущая фотография");
  const next = createElement("button", "public-photo-viewer__nav public-photo-viewer__nav--next", "›");
  next.type = "button";
  next.setAttribute("aria-label", "Следующая фотография");
  const image = document.createElement("img");
  image.className = "public-photo-viewer__image";
  image.decoding = "async";
  const loading = createElement("span", "public-photo-viewer__loading", "Загружаем фотографию…");
  frame.append(loading, image, previous, next);
  const caption = createElement("div", "public-photo-viewer__caption");
  const textBlock = createElement("div", "public-photo-viewer__text");
  const title = createElement("strong", "public-photo-viewer__title");
  const description = createElement("p", "public-photo-viewer__description");
  textBlock.append(title, description);
  const counter = createElement("span", "public-photo-viewer__counter");
  caption.append(textBlock, counter);
  const strip = createElement("div", "public-photo-viewer__thumbnails");
  strip.setAttribute("aria-label", "Все фотографии");
  const hint = createElement("span", "public-photo-viewer__hint", "← → для переключения · Esc для выхода");

  let index = Math.max(0, Math.min(initialIndex, photos.length - 1));
  let touchStartX = 0;
  let viewerClosed = false;
  const render = () => {
    const photo = photos[index];
    loading.hidden = false;
    image.classList.remove("is-loaded");
    image.onload = () => { loading.hidden = true; image.classList.add("is-loaded"); };
    image.onerror = () => { loading.textContent = "Не удалось загрузить фотографию"; loading.hidden = false; };
    image.src = photo.image_url || photo.thumbnail_url || "";
    image.alt = photo.title || "Опубликованная фотография";
    title.textContent = photo.title || "Без названия";
    description.textContent = photo.description || photo.category || "";
    description.hidden = !description.textContent;
    counter.textContent = `${String(index + 1).padStart(2, "0")} / ${String(photos.length).padStart(2, "0")}`;
    previous.disabled = photos.length < 2;
    next.disabled = photos.length < 2;
    [...strip.children].forEach((thumb, thumbIndex) => {
      thumb.classList.toggle("is-active", thumbIndex === index);
      thumb.setAttribute("aria-current", thumbIndex === index ? "true" : "false");
    });
    strip.children[index]?.scrollIntoView({ block: "nearest", inline: "center", behavior: "smooth" });
  };

  const closeViewer = (options = {}) => {
    if (viewerClosed) return;
    viewerClosed = true;
    window.removeEventListener("keydown", handleViewerKeydown, true);
    overlay.remove();
    const isCurrentViewer = window.__biblioActivePhotoViewer === viewerState;
    if (isCurrentViewer) window.__biblioActivePhotoViewer = null;
    if (!document.querySelector(".public-photo-viewer")) {
      document.body.classList.remove("public-photo-viewer-open");
    }
    if (options.restoreScroll === false) return;
    window.requestAnimationFrame(() => {
      // A newly opened viewer owns the page now; stale cleanup must not move
      // the page or steal focus from its close/navigation controls.
      if (window.__biblioActivePhotoViewer || document.querySelector(".public-photo-viewer")) return;
      window.scrollTo({ top: returnScrollY, left: 0, behavior: "instant" });
      if (options.restoreFocus !== false && previousFocus?.isConnected) {
        previousFocus.focus({ preventScroll: true });
      }
    });
  };
  const handleViewerKeydown = (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopImmediatePropagation();
      closeViewer();
      return;
    }
    if (event.key === "ArrowLeft") { event.preventDefault(); previous.click(); }
    if (event.key === "ArrowRight") { event.preventDefault(); next.click(); }
    if (event.key === "Tab") {
      const controls = [...panel.querySelectorAll("button:not(:disabled)")];
      if (!controls.length) { event.preventDefault(); panel.focus(); return; }
      const first = controls[0], last = controls[controls.length - 1];
      if (!panel.contains(document.activeElement)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  };
  const viewerState = { close: closeViewer, returnFocus: previousFocus, returnScrollY };
  window.__biblioActivePhotoViewer = viewerState;

  photos.forEach((photo, photoIndex) => {
    const thumb = document.createElement("button");
    thumb.type = "button";
    thumb.className = "public-photo-viewer__thumbnail";
    thumb.setAttribute("aria-label", `Открыть фотографию ${photoIndex + 1}`);
    const thumbImage = document.createElement("img");
    thumbImage.src = photo.thumbnail_url || photo.image_url || "";
    thumbImage.alt = "";
    thumbImage.loading = "lazy"; thumbImage.decoding = "async";
    thumb.append(thumbImage);
    thumb.addEventListener("click", () => { index = photoIndex; render(); });
    strip.append(thumb);
  });

  panel.append(topbar, frame, caption, strip, hint);
  overlay.append(panel);
  document.body.append(overlay);
  document.body.classList.add("public-photo-viewer-open");

  // Stop all viewer clicks at the overlay boundary. Nothing beneath the
  // modal can receive a click while the photo window is open.
  overlay.addEventListener("click", (event) => {
    event.stopPropagation();
    if (event.target === overlay) event.preventDefault();
  });
  close.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    closeViewer();
  });
  previous.addEventListener("click", () => { index = (index - 1 + photos.length) % photos.length; render(); });
  next.addEventListener("click", () => { index = (index + 1) % photos.length; render(); });
  frame.addEventListener("touchstart", (event) => { touchStartX = event.changedTouches[0]?.clientX || 0; }, { passive: true });
  frame.addEventListener("touchend", (event) => {
    const delta = (event.changedTouches[0]?.clientX || 0) - touchStartX;
    if (Math.abs(delta) < 45 || photos.length < 2) return;
    if (delta > 0) previous.click(); else next.click();
  }, { passive: true });
  window.addEventListener("keydown", handleViewerKeydown, true);
  render();
  close.focus();
}


let activeMessageUserId = 0;
let messageSearchTimer = null;
let messagePollTimer = null;
function renderMessageAvatar(person) {
  const avatar = createElement("span", "messages-avatar");
  const fallback = String(person.display_name || "B").trim().charAt(0).toLocaleUpperCase("ru") || "B";
  if (person.avatar_url) {
    const image = document.createElement("img"); image.alt = ""; image.loading = "lazy"; image.decoding = "async";
    image.addEventListener("error", () => { avatar.replaceChildren(); avatar.textContent = fallback; }, { once: true });
    avatar.append(image); image.src = person.avatar_url;
  } else avatar.textContent = fallback;
  return avatar;
}
async function loadMessagesPage() {
  const list = document.querySelector("#messages-conversations");
  if (!list) return;
  if (!currentUser) {
    list.replaceChildren(createElement("p", "messages-hint", "Войди в аккаунт, чтобы пользоваться личными сообщениями."));
    const thread = document.querySelector("#messages-thread");
    if (thread) { thread.replaceChildren(); const empty = createElement("div", "messages-empty"); empty.append(createElement("h2", "", "Войди в Biblio"), createElement("p", "", "После входа здесь появятся твои переписки.")); thread.append(empty); }
    return;
  }
  list.replaceChildren(createElement("p", "community-loading", "Загружаем переписки…"));
  try {
    const result = await api("/api/messages");
    const conversations = Array.isArray(result.conversations) ? result.conversations : [];
    list.replaceChildren(); document.querySelector("#messages-total").textContent = String(conversations.length);
    const unreadTotal = conversations.reduce((sum, item) => sum + Number(item.unread_count || 0), 0);
    const navUnread = document.querySelector("#messages-nav-unread");
    if (navUnread) { navUnread.textContent = unreadTotal > 99 ? "99+" : String(unreadTotal); navUnread.hidden = unreadTotal === 0; }
    if (!conversations.length) list.append(createElement("p", "messages-hint", "Пока нет переписок. Найди участника выше, чтобы написать первым."));
    conversations.forEach((conversation) => {
      const button = createElement("button", "messages-conversation"); button.type = "button";
      button.classList.toggle("is-active", Number(conversation.user.id) === activeMessageUserId);
      button.append(renderMessageAvatar(conversation.user));
      const copy = createElement("span", "messages-conversation-copy");
      const preview = (conversation.last_message.is_mine ? "Вы: " : "") + conversation.last_message.body;
      copy.append(createElement("strong", "", conversation.user.display_name), createElement("small", "", preview)); button.append(copy);
      if (conversation.unread_count) button.append(createElement("span", "messages-unread", String(conversation.unread_count)));
      button.addEventListener("click", () => openMessageThread(conversation.user.id)); list.append(button);
    });
  } catch (error) { list.replaceChildren(createElement("p", "messages-hint", error.message || "Не удалось загрузить переписки.")); }
}
async function openMessageThread(userId, knownPerson = null) {
  if (!currentUser) { openDialog("auth-dialog"); return; }
  const otherId = Number(userId);
  if (!Number.isInteger(otherId) || otherId <= 0 || otherId === Number(currentUser.id)) return;
  activeMessageUserId = otherId;
  const thread = document.querySelector("#messages-thread"); if (!thread) return;
  thread.replaceChildren(createElement("p", "community-loading", "Открываем переписку…"));
  try {
    const result = await api("/api/messages/" + otherId); const person = result.user || knownPerson;
    thread.replaceChildren();
    const header = createElement("div", "messages-thread-header");
    const profile = createElement("a", "messages-thread-person"); profile.href = "/users/" + otherId;
    profile.append(renderMessageAvatar(person), createElement("strong", "", person.display_name)); header.append(profile);
    const back = createElement("button", "button button--secondary messages-mobile-back", "← Переписки"); back.type = "button";
    back.addEventListener("click", () => document.querySelector(".messages-layout")?.classList.remove("has-open-thread")); header.append(back);
    const log = createElement("div", "messages-log"); log.setAttribute("aria-live", "polite");
    if (!result.messages.length) log.append(createElement("p", "messages-hint messages-first-note", "Напиши " + person.display_name + " первое сообщение."));
    result.messages.forEach((message) => {
      const bubble = createElement("article", "messages-bubble" + (message.is_mine ? " is-mine" : ""));
      bubble.dataset.messageId = String(message.id);
      bubble.append(createElement("p", "", message.body));
      const date = new Date(message.created_at);
      const timeText = Number.isNaN(date.getTime()) ? "" : date.toLocaleString("ru", { dateStyle: "short", timeStyle: "short" });
      bubble.append(createElement("time", "", timeText)); log.append(bubble);
    });
    const form = createElement("form", "messages-composer");
    const field = document.createElement("textarea"); field.name = "body"; field.rows = 2; field.maxLength = 2000; field.required = true;
    field.placeholder = "Напиши сообщение…"; field.setAttribute("aria-label", "Текст сообщения");
    const send = createElement("button", "button button--primary", "Отправить"); send.type = "submit"; form.append(field, send);
    form.addEventListener("submit", async (event) => {
      event.preventDefault(); const body = field.value.trim(); if (!body || send.disabled) return; send.disabled = true;
      try { await api("/api/messages/" + otherId, { method: "POST", body: JSON.stringify({ body }) }); await openMessageThread(otherId, person); await loadMessagesPage(); }
      catch (error) { showToast(error.message); } finally { if (send.isConnected) send.disabled = false; }
    });
    thread.append(header, log, form); document.querySelector(".messages-layout")?.classList.add("has-open-thread"); log.scrollTop = log.scrollHeight;
    await loadMessagesPage();
  } catch (error) { thread.replaceChildren(createElement("p", "messages-hint", error.message || "Не удалось открыть переписку.")); }
}

async function refreshActiveMessageThread() {
  const messagesPage = document.querySelector("#messages-page");
  if (!currentUser || !activeMessageUserId || document.visibilityState !== "visible" || !messagesPage || messagesPage.hidden) return;
  const log = document.querySelector(".messages-log");
  if (!log) return;
  try {
    const result = await api("/api/messages/" + activeMessageUserId);
    const known = new Set(Array.from(log.querySelectorAll("[data-message-id]"), (node) => node.dataset.messageId));
    let added = false;
    (result.messages || []).forEach((message) => {
      if (known.has(String(message.id))) return;
      const bubble = createElement("article", "messages-bubble" + (message.is_mine ? " is-mine" : ""));
      bubble.dataset.messageId = String(message.id);
      bubble.append(createElement("p", "", message.body));
      const date = new Date(message.created_at);
      const timeText = Number.isNaN(date.getTime()) ? "" : date.toLocaleString("ru", { dateStyle: "short", timeStyle: "short" });
      bubble.append(createElement("time", "", timeText));
      log.append(bubble);
      added = true;
    });
    if (added) log.scrollTop = log.scrollHeight;
    await loadMessagesPage();
  } catch (error) {
    if (!/401|Войди|Сессия истекла/i.test(error.message || "")) showToast(error.message || "Не удалось обновить переписку.");
  }
}
function startMessagePolling() {
  if (messagePollTimer) window.clearInterval(messagePollTimer);
  messagePollTimer = window.setInterval(refreshActiveMessageThread, 8000);
}

async function searchMessageUsers(term) {
  const panel = document.querySelector("#messages-search-results"); if (!panel) return;
  const value = String(term || "").trim(); if (value.length < 2) { panel.hidden = true; panel.replaceChildren(); return; }
  panel.hidden = false; panel.replaceChildren(createElement("p", "messages-hint", "Ищем участников…"));
  try {
    const result = await api("/api/users?limit=8&offset=0&q=" + encodeURIComponent(value)); panel.replaceChildren();
    const people = (result.users || []).filter((person) => Number(person.id) !== Number(currentUser?.id));
    if (!people.length) panel.append(createElement("p", "messages-hint", "Никого не нашли."));
    people.forEach((person) => {
      const button = createElement("button", "messages-search-person"); button.type = "button";
      button.append(renderMessageAvatar(person), createElement("strong", "", person.display_name));
      button.addEventListener("click", () => { panel.hidden = true; document.querySelector("#messages-user-search").value = ""; openMessageThread(person.id, person); }); panel.append(button);
    });
  } catch (error) { panel.replaceChildren(createElement("p", "messages-hint", error.message)); }
}

async function renderPublicProfile() {
  const match = location.pathname.match(/^\/users\/(\d+)$/);
  const content = document.querySelector("#public-profile-content");
  const socialList = document.querySelector("#public-profile-social-list");
  if (!match || !content) return;
  content.replaceChildren(createElement("p", "community-loading", "Загружаем профиль…"));
  socialList.hidden = true;
  try {
    const [result, photographerResult] = await Promise.all([
      api(`/api/users/${match[1]}`),
      api("/api/photographers/" + match[1]).catch(() => ({ photos: [] })),
    ]);
    const person = result.user;
    const publishedPhotos = Array.isArray(photographerResult.photos) ? photographerResult.photos : [];
    content.replaceChildren();
    const card = createElement("article", "public-profile-card");
    const avatar = createElement("span", "public-profile-avatar");
    const fallback = person.display_name.trim().charAt(0).toLocaleUpperCase("ru") || "B";
    if (person.avatar_url) {
      const image = document.createElement("img");
      image.alt = `Аватар: ${person.display_name}`;
      image.loading = "lazy";
      image.decoding = "async";
      image.addEventListener("error", () => { avatar.replaceChildren(); avatar.textContent = fallback; }, { once: true });
      avatar.append(image);
      image.src = person.avatar_url;
    } else avatar.textContent = fallback;
    const info = createElement("div", "public-profile-info");
    info.append(createElement("span", "eyebrow", "Участник Biblio"), createElement("h1", "", person.display_name), createElement("p", "public-profile-bio", person.bio || "Пользователь пока не добавил описание."));
    const stats = createElement("div", "public-profile-stats");
    [["Книги", person.books_count], ["Подписчики", person.followers_count, "followers"], ["Подписки", person.following_count, "following"]].forEach(([label, value, kind]) => {
      const stat = kind ? createElement("button", "public-profile-stat") : createElement("span", "public-profile-stat");
      stat.append(createElement("strong", "", String(value)), createElement("small", "", label));
      if (kind) {
        stat.type = "button";
        stat.addEventListener("click", () => loadPublicProfileConnections(person.id, kind));
      }
      stats.append(stat);
    });
    info.append(stats);
    if (!person.is_self) {
      const actions = createElement("div", "public-profile-actions");
      const report = createElement("button","button button--secondary","Пожаловаться на аккаунт");report.type="button";
      report.addEventListener("click",()=>openTargetReport("user",person.id,"аккаунте «"+person.display_name+"»",person));
      const follow = createElement("button", person.is_following ? "button button--secondary" : "button button--primary", person.is_following ? "Отписаться" : "Подписаться");
      follow.type = "button";
      follow.addEventListener("click", async () => {
        if (!currentUser) { openDialog("auth-dialog", follow); return; }
        follow.disabled = true;
        try {
          await api(`/api/users/${person.id}/follow`, { method: person.is_following ? "DELETE" : "POST", body: "{}" });
          showToast(person.is_following ? "Вы отписались" : "Подписка оформлена");
          await renderPublicProfile();
        } catch (error) { showToast(error.message); follow.disabled = false; }
      });
      const message = createElement("a", "button button--secondary", "Написать сообщение");
      message.href = "/messages?user=" + person.id;
      actions.append(report, follow, message);
      info.append(actions);
    } else info.append(createElement("span", "community-you-label", "Это ваш профиль"));
    card.append(avatar, info);
    content.append(card);

    const works = createElement("section", "public-profile-works");
    const books = Array.isArray(person.books) ? person.books : [];
    const tabs = createElement("div", "public-profile-tabs");
    tabs.setAttribute("role", "tablist");
    tabs.setAttribute("aria-label", "Публикации пользователя");
    const booksTab = createElement("button", "public-profile-tab is-active", "Опубликованные книги");
    const photosTab = createElement("button", "public-profile-tab", "Опубликованные фотографии");
    [booksTab, photosTab].forEach((tab) => {
      tab.type = "button";
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-selected", tab === booksTab ? "true" : "false");
    });
    const booksPanel = createElement("div", "public-profile-tab-panel");
    booksPanel.setAttribute("role", "tabpanel");
    const photosPanel = createElement("div", "public-profile-tab-panel");
    photosPanel.setAttribute("role", "tabpanel");
    booksTab.append(createElement("span", "public-profile-tab-count", String(books.length)));
    photosTab.append(createElement("span", "public-profile-tab-count", String(publishedPhotos.length)));
    if (books.length) {
      const grid = createElement("div", "public-profile-book-grid");
      books.forEach((book) => {
        const item = createCatalogCard({ ...book, author: book.author || person.display_name });
        item.classList.add("public-profile-catalog-card");
        item.querySelector(".heart-button")?.remove();
        item.addEventListener("click", () => {
          openBookById(book.id, true).catch((error) => showToast(error.message));
        });
        item.addEventListener("keydown", (event) => {
          if (event.target === item && (event.key === "Enter" || event.key === " ")) {
            event.preventDefault();
            openBookById(book.id, true).catch((error) => showToast(error.message));
          }
        });
        item.tabIndex = 0;
        item.setAttribute("aria-label", `Открыть книгу «${book.title || "Без названия"}»`);
        grid.append(item);
      });
      booksPanel.append(grid);
    } else {
      booksPanel.append(createElement("p", "community-empty", "Пока нет опубликованных книг."));
    }
    if (publishedPhotos.length) {
      const grid = createElement("div", "public-profile-photo-grid");
      publishedPhotos.forEach((photo, photoIndex) => {
        const item = createElement("article", "public-profile-photo");
        const button = createElement("button", "public-profile-photo__image");
        button.type = "button";
        button.setAttribute("aria-label", "Открыть фотографию: " + (photo.title || "Без названия"));
        const image = document.createElement("img");
        image.src = photo.thumbnail_url || photo.image_url;
        image.alt = photo.title || "Фотография пользователя";
        image.loading = "lazy";
        image.decoding = "async";
        button.append(image);
        button.addEventListener("click", () => openPublicPhotoViewer(publishedPhotos, photoIndex));
        item.append(button);
        const details = createElement("div", "public-profile-photo__details");
        details.append(
          createElement("h3", "", photo.title || "Без названия"),
          createElement("p", "", photo.description || photo.category || "Опубликованная фотография"),
        );
        item.append(details);
        grid.append(item);
      });
      photosPanel.append(grid);
    } else {
      photosPanel.append(createElement("p", "community-empty", "Пока нет опубликованных фотографий."));
    }
    const activateTab = (showPhotos) => {
      booksTab.classList.toggle("is-active", !showPhotos);
      photosTab.classList.toggle("is-active", showPhotos);
      booksTab.setAttribute("aria-selected", showPhotos ? "false" : "true");
      photosTab.setAttribute("aria-selected", showPhotos ? "true" : "false");
      booksPanel.hidden = showPhotos;
      photosPanel.hidden = !showPhotos;
    };
    booksTab.addEventListener("click", () => activateTab(false));
    photosTab.addEventListener("click", () => activateTab(true));
    tabs.append(booksTab, photosTab);
    works.append(tabs, booksPanel, photosPanel);
    photosPanel.hidden = true;
    content.append(works);

    if (location.hash === "#followers" || location.hash === "#following") {
      await loadPublicProfileConnections(person.id, location.hash.slice(1));
    }
  } catch (error) {
    content.replaceChildren(createElement("p", "community-empty", error.message));
  }
}

async function loadPublicProfileConnections(userId, kind) {
  const target = document.querySelector("#public-profile-social-list");
  if (!target) return;
  target.hidden = false;
  target.replaceChildren(createElement("p", "community-loading", "Загружаем список…"));
  try {
    const result = await api(`/api/users/${userId}/${kind}?limit=50`);
    target.replaceChildren(createElement("h2", "", kind === "followers" ? "Подписчики" : "Подписки"));
    result.users.forEach((person) => {
      const link = createElement("a", "community-person-identity");
      link.href = `/users/${person.id}`;
      const avatar = createElement("span", "community-person-avatar");
      const fallback = person.display_name.trim().charAt(0).toLocaleUpperCase("ru") || "B";
      if (person.avatar_url) {
        const image = document.createElement("img");
        image.alt = "";
        image.loading = "lazy";
        image.decoding = "async";
        image.addEventListener("error", () => { avatar.replaceChildren(); avatar.textContent = fallback; }, { once: true });
        avatar.append(image);
        image.src = person.avatar_url;
      } else avatar.textContent = fallback;
      link.append(avatar, createElement("strong", "", person.display_name));
      target.append(link);
    });
    if (!result.users.length) target.append(createElement("p", "community-empty", "Здесь пока никого нет."));
  } catch (error) { target.replaceChildren(createElement("p", "community-empty", error.message)); }
}


let achievementsData = [], activeAchievementTier = "all";
let achievementUnlockQueue = [];
function showNextAchievementUnlock() {
 const dialog=document.querySelector("#achievement-unlock-dialog");
 if(!dialog||dialog.open||!achievementUnlockQueue.length)return;
 const item=achievementUnlockQueue.shift();
 const tierNames=["Новичок","Читатель","Знаток","Мастер","Легенда Biblio"];
 const title=document.querySelector("#achievement-unlock-title");
 const description=document.querySelector("#achievement-unlock-description");
 const tier=document.querySelector("#achievement-unlock-tier");
 const points=document.querySelector("#achievement-unlock-points");
 if(!title||!description||!tier||!points)return;
 title.textContent=item.title;
 description.textContent=item.description;
 tier.textContent=tierNames[Number(item.tier)-1]||"Достижение Biblio";
 points.textContent="+"+Number(item.points||0).toLocaleString("ru-RU")+" очков";
 dialog.dataset.tier=String(item.tier||1);
 dialog.showModal();
}
function queueAchievementUnlocks(ids) {
 const known=new Set(achievementUnlockQueue.map(item=>item.id));
 (ids||[]).forEach(id=>{
  const item=achievementsData.find(entry=>Number(entry.id)===Number(id));
  if(item&&!known.has(item.id)){achievementUnlockQueue.push(item);known.add(item.id);}
 });
 showNextAchievementUnlock();
}
document.querySelector("#achievement-unlock-dismiss")?.addEventListener("click",()=>{
 const dialog=document.querySelector("#achievement-unlock-dialog");
 if(dialog?.open)dialog.close();
});
document.querySelector("#achievement-unlock-dialog")?.addEventListener("close",()=>{
 window.setTimeout(showNextAchievementUnlock,140);
});
function achievementIconSvg(category,tier){
 const icons={
  "Чтение":'<rect x="4" y="4" width="7" height="16" rx="1.5"/><rect x="13" y="4" width="7" height="16" rx="1.5"/><path d="M7 8h1.5M7 11h1.5M16 8h1.5M16 11h1.5M11 6v13M13 6v13"/>',
  "Сообщество":'<path d="M16 20v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 18.5V20"/><circle cx="10" cy="7.5" r="3.5"/><path d="M17 4.5a3.5 3.5 0 0 1 0 6.8M17 15h1a3 3 0 0 1 3 3v2"/>',
  "Фотография":'<path d="M4 7h3l1.5-2h7L17 7h3v12H4z"/><circle cx="12" cy="13" r="3.5"/><path d="M18 10h.01"/>',
  "Игры":'<path d="M7 9h10a4 4 0 0 1 3.8 5.2l-1 3a2 2 0 0 1-3.2.9L14 16h-4l-2.6 2.1a2 2 0 0 1-3.2-.9l-1-3A4 4 0 0 1 7 9z"/><path d="M7 12v4M5 14h4M16.5 13.5h.01M18.5 15.5h.01"/>',
  "Активность":'<path d="M12 22c4.2-2.1 6.5-5.1 6.5-8.6 0-2.4-1.2-4.4-3.5-6.4-.1 2-1.1 3.2-2.1 3.8C13 7.2 11.2 4.5 8.5 2 9 6.5 5.5 8.7 5.5 13.4 5.5 17.4 8.2 20.5 12 22z"/><path d="M12 22c-1.7-1.1-2.6-2.5-2.6-4.2 0-1.4.7-2.5 2.1-3.8.1 1.3.8 2 1.7 2.6"/>',
  "Коллекция":'<path d="M8 4h8v4a4 4 0 0 1-8 0zM8 6H4v2a4 4 0 0 0 4 4M16 6h4v2a4 4 0 0 1-4 4M12 12v5M8 21h8M10 17h4v4h-4z"/>'
 };
 const fallback='<path d="m12 2.8 2.8 5.7 6.3.9-4.6 4.5 1.1 6.3-5.6-3-5.6 3 1.1-6.3L3 9.4l6.3-.9z"/>';
 const shape=icons[category]||fallback;
 return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" focusable="false" aria-hidden="true">'+shape+'</svg>';
}
function achievementMetaSvg(type,category){
 const paths={
  tier:'<path d="M8 4h8v4a4 4 0 0 1-8 0zM8 6H4v2a4 4 0 0 0 4 4M16 6h4v2a4 4 0 0 1-4 4M12 12v5M8 21h8M10 17h4v4h-4z"/>',
  points:'<path d="m12 2.8 2.8 5.7 6.3.9-4.6 4.5 1.1 6.3-5.6-3-5.6 3 1.1-6.3L3 9.4l6.3-.9z"/>',
  date:'<rect x="3.5" y="5" width="17" height="16" rx="2"/><path d="M7.5 3v4M16.5 3v4M3.5 10h17M8 14h2M14 14h2M8 17h2"/>',
  done:'<path d="M20 11.1V12a8 8 0 1 1-4.7-7.3"/><path d="m8.5 11.5 3 3L21 5"/>'
 };
 const path=type==='category'?null:paths[type]||paths.points;
 return '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+(type==='category'?achievementIconSvg(category):path)+'</svg>';
}
function setAchievementMeta(element,type,label,category){
 const icon=document.createElement("span");icon.className="achievement-card__meta-icon";icon.innerHTML=achievementMetaSvg(type,category);
 const text=document.createElement("span");text.textContent=label;
 element.replaceChildren(icon,text);
}
function renderAchievementCards(){
 const grid=document.querySelector("#achievements-grid");if(!grid)return;
 const search=(document.querySelector("#achievements-search")?.value||"").trim().toLocaleLowerCase("ru"),status=document.querySelector("#achievements-status")?.value||"all",category=document.querySelector("#achievements-category")?.value||"all";
 const items=achievementsData.filter(x=>(activeAchievementTier==="all"||Number(x.tier)===Number(activeAchievementTier))&&(category==="all"||x.category===category)&&(!search||(x.title+" "+x.description).toLocaleLowerCase("ru").includes(search))&&(status==="all"||(status==="locked"&&!x.unlocked)||(status==="unlocked"&&x.unlocked)||(status==="available"&&x.enabled&&!x.unlocked)));
 grid.replaceChildren();if(!items.length){grid.append(createElement("p","achievements-empty","По этому запросу достижений не найдено."));return;}
 const names=["Новичок","Читатель","Знаток","Мастер","Легенда"],fragment=document.createDocumentFragment();
 items.forEach(x=>{const card=createElement("article","achievement-card"+(x.unlocked?" is-unlocked":"")+(!x.enabled?" is-coming":""));card.dataset.tier=String(x.tier);const emblem=createElement("div","achievement-card__emblem");emblem.innerHTML=achievementIconSvg(x.category,x.tier);emblem.setAttribute("aria-hidden","true");
 const copy=createElement("div","achievement-card__copy");copy.append(createElement("h3","",x.title),createElement("p","",x.description));const meta=createElement("div","achievement-card__meta");const tierMeta=createElement("span","achievement-card__tier");setAchievementMeta(tierMeta,"tier",names[x.tier-1]||"Уровень");
 const categoryMeta=createElement("span","achievement-card__category");setAchievementMeta(categoryMeta,"category",x.category||"Biblio",x.category);
 const pointsMeta=createElement("span","achievement-card__points");setAchievementMeta(pointsMeta,"points","+"+x.points+" очков");
 meta.append(tierMeta,categoryMeta,pointsMeta);copy.append(meta);const state=createElement("div","achievement-card__state");
 if(x.unlocked){const done=createElement("span","achievement-card__status is-done");setAchievementMeta(done,"done","Получено");state.append(done);
  if(x.unlocked_at){const d=new Date(x.unlocked_at),date=createElement("small","achievement-card__date");if(!Number.isNaN(d.getTime())){setAchievementMeta(date,"date",d.toLocaleDateString("ru-RU"));state.append(date);}}}
 else if(!x.enabled)state.append(createElement("span","achievement-card__status is-soon","Скоро"),createElement("small","","Функция ещё не подключена"));
 else{const cur=Math.max(0,Number(x.current||0)),target=Math.max(1,Number(x.target||1));state.append(createElement("span","achievement-card__count",cur.toLocaleString("ru-RU")+" / "+target.toLocaleString("ru-RU")));const bar=createElement("div","achievement-card__progress"),fill=createElement("span");fill.style.width=Math.max(0,Math.min(100,Number(x.progress||0)))+"%";bar.append(fill);state.append(bar);}card.append(emblem,copy,state);fragment.append(card);});
 grid.append(fragment);
}
async function loadAchievements(){
 const grid=document.querySelector("#achievements-grid");if(!grid)return;
 if(!currentUser){grid.replaceChildren();const empty=createElement("div","achievements-login");empty.append(createElement("h2","","Твоя коллекция начинается здесь"),createElement("p","","Войди в Biblio, чтобы сохранять прогресс и получать достижения за свои действия."));const button=createElement("button","button button--primary","Войти в аккаунт");button.type="button";button.addEventListener("click",()=>openDialog("auth-dialog",button));empty.append(button);grid.append(empty);document.querySelector("#achievements-total").textContent="0 / 150";document.querySelector("#achievements-points").textContent="0";return;}
 grid.replaceChildren(createElement("p","achievements-empty","Собираем твою коллекцию…"));
 try{const result=await api("/api/achievements");achievementsData=result.achievements||[];const sum=result.summary||{unlocked:0,total:150,points:0},pct=sum.total?Math.round(sum.unlocked*100/sum.total):0;document.querySelector("#achievements-total").textContent=sum.unlocked+" / "+sum.total;document.querySelector("#achievements-points").textContent=Number(sum.points||0).toLocaleString("ru-RU");document.querySelector("#achievements-progress-bar").style.width=pct+"%";document.querySelector("#achievements-progress-caption").textContent="Получено "+pct+"% коллекции";
 const summary=document.querySelector("#achievements-tier-summary");summary.replaceChildren();["Новичок","Читатель","Знаток","Мастер","Легенда"].forEach((name,i)=>{const group=achievementsData.filter(x=>Number(x.tier)===i+1),chip=createElement("button","achievements-tier-chip");chip.type="button";chip.dataset.achievementTier=String(i+1);chip.append(createElement("strong","",group.filter(x=>x.unlocked).length+" / "+group.length),createElement("span","",name));summary.append(chip);});
 if((result.newly_unlocked||[]).length)queueAchievementUnlocks(result.newly_unlocked);renderAchievementCards();
 }catch(e){grid.replaceChildren(createElement("p","achievements-empty",e.message||"Не удалось загрузить достижения."));}
}
document.querySelector("#achievements-filters")?.addEventListener("click",e=>{const b=e.target.closest("[data-achievement-tier]");if(!b)return;activeAchievementTier=b.dataset.achievementTier;document.querySelectorAll("#achievements-filters [data-achievement-tier]").forEach(x=>x.classList.toggle("is-active",x===b));renderAchievementCards();});
document.querySelector("#achievements-tier-summary")?.addEventListener("click",e=>{const b=e.target.closest("[data-achievement-tier]");if(!b)return;activeAchievementTier=b.dataset.achievementTier;document.querySelectorAll("#achievements-filters [data-achievement-tier]").forEach(x=>x.classList.toggle("is-active",x.dataset.achievementTier===activeAchievementTier));renderAchievementCards();});
document.querySelector("#achievements-search")?.addEventListener("input",renderAchievementCards);
document.querySelector("#achievements-status")?.addEventListener("change",renderAchievementCards);
document.querySelector("#achievements-category")?.addEventListener("change",renderAchievementCards);

let achievementRefreshInFlight = false;
let achievementRefreshQueued = false;
let achievementRefreshTimer = 0;
let achievementRefreshThrottleTimer = 0;
let lastAchievementRefreshAt = 0;
function scheduleAchievementRefresh() {
 if (!currentUser) return;
 window.clearTimeout(achievementRefreshTimer);
 achievementRefreshTimer = window.setTimeout(() => {
  const wait = Math.max(0, 12000 - (Date.now() - lastAchievementRefreshAt));
  window.clearTimeout(achievementRefreshThrottleTimer);
  achievementRefreshThrottleTimer = window.setTimeout(() => {
   lastAchievementRefreshAt = Date.now();
   refreshAchievementProgress().catch(() => {});
  }, wait);
 }, 900);
}
async function refreshAchievementProgress() {
 if (!currentUser) return;
 if (achievementRefreshInFlight) {
  achievementRefreshQueued = true;
  return;
 }
 achievementRefreshInFlight = true;
 try {
  do {
   achievementRefreshQueued = false;
   if (location.pathname === "/achievements") {
    await loadAchievements();
   } else {
    const result = await api("/api/achievements");
    achievementsData = result.achievements || [];
    if ((result.newly_unlocked || []).length) queueAchievementUnlocks(result.newly_unlocked);
   }
  } while (achievementRefreshQueued && currentUser);
 } catch {
  // Achievement refresh must never interrupt the action that the user just completed.
 } finally {
  achievementRefreshInFlight = false;
 }
}

function applyPageLayout() {
  const routes = {
    "/community": "community",
    "/messages": "messages",
    "/search": "search",
    "/": "home",
    "/catalog": "catalog",
    "/authors": "authors",
    "/photographers": "photographers",
    "/photographers/create": "photographers-create",
    "/admin": "admin",
    "/club": "club",
    "/games": "games",
    "/achievements": "achievements",
    "/library": "library",
    "/settings": "settings",
  };
  const path = location.pathname.replace(/\/+$/, "") || "/";
  const isPublicProfile = /^\/users\/\d+$/.test(path);
  const page = isPublicProfile ? "profile" : (routes[path] || (/^\/games\/[a-z0-9-]+(?:\/play)?$/.test(path) ? "games" : "home"));
  const visibleSections = {
    home: [".hero", ".benefits", "#genres", "#popular", "#photographers-feed", "#club", "#authors", ".newsletter"],
    catalog: ["#genres", "#popular"],
    authors: ["#authors"],
    photographers: ["#photographers-page"],
    "photographers-create": ["#photographers-create-page"],
    admin: ["#admin-page"],
    club: ["#club-page", ".newsletter"],
    games: ["#games-page"],
    achievements: ["#achievements-page"],
    library: ["#reading-library", "#my-library", "#library-login-page"],
    settings: ["#settings-page"],
    community: ["#community-page"],
    messages: ["#messages-page"],
    profile: ["#public-profile-page"],
    search: ["#global-search-page"],
  };
  const currentUserIsLoggedIn = Boolean(currentUser);

  document.body.dataset.page = page;
  document.body.dataset.gameSite = /^\/games\/dnd(?:\/play)?\/?$/.test(path) ? "true" : "false";
  if (page !== "games" && activeCatalogGameSlug) {
    stopCatalogPresence();
    activeCatalogGameSlug = "";
  }
  document.querySelectorAll("main > section").forEach((section) => {
    const shouldShow = visibleSections[page].some((selector) => section.matches(selector));
    if (section.id === "reading-library") {
      // The reader shelf belongs exclusively to the personal library route.
      section.hidden = page !== "library";
    } else if (section.id === "my-library") {
      section.hidden = page !== "library" || !currentUserIsLoggedIn;
    } else if (section.id === "library-login-page") {
      section.hidden = page !== "library" || currentUserIsLoggedIn;
    } else {
      section.hidden = !shouldShow;
    }
  });
  document.querySelectorAll("[data-page-link]").forEach((link) => {
    if (link.dataset.pageLink === page || (page === "photographers-create" && link.dataset.pageLink === "photographers")) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });

  const pageTitles = {
    home: "Biblio — истории, которые остаются",
    catalog: "Каталог книг — Biblio",
    authors: "Авторы — Biblio",
    photographers: "Фотографы — Biblio",
    "photographers-create": "Создание публикаций — Фотографы Biblio",
    club: "Книжный клуб — Biblio",
    games: "Каталог игр — Biblio",
    achievements: "Достижения — Biblio",
    library: "Моя библиотека — Biblio",
    settings: "Настройки — Biblio",
    community: "Сообщество — Biblio",
    messages: "Сообщения — Biblio",
    profile: "Профиль участника — Biblio",
    search: "Поиск — Biblio",
  };
  document.title = pageTitles[page];

  // All Biblio sections share the same official favicon from index.html.

  if (page === "settings" && location.hash) {
    requestAnimationFrame(() => {
      document.getElementById(location.hash.slice(1))?.scrollIntoView();
    });
  }
}

async function setAuthMode(mode) {
  authMode = mode;
  const isRegister = mode === "register";
  authTitle.textContent = isRegister ? "Создать аккаунт" : "Войти в аккаунт";
  authSubmit.textContent = isRegister ? "Зарегистрироваться" : "Войти";
  authNameField.hidden = !isRegister;
  authForm.elements.display_name.required = isRegister;
  authForm.elements.password.autocomplete = isRegister ? "new-password" : "current-password";
  authForm.querySelectorAll("[data-auth-mode]").forEach((tab) => {
    tab.classList.toggle("is-active", tab.dataset.authMode === mode);
  });
}

document.querySelector(".genre-list")?.addEventListener("click", (event) => {
  const button = event.target.closest(".genre-chip");
  if (button) setGenre(button.dataset.genre);
});

let catalogSearchFrame = 0;
let catalogSearchTimer = 0;
searchInput.addEventListener("input", () => {
  currentPage = 1;
  if (catalogSearchFrame) cancelAnimationFrame(catalogSearchFrame);
  catalogSearchFrame = requestAnimationFrame(() => {
    catalogSearchFrame = 0;
    filterBooks();
    renderSearchSuggestions(searchInput.value);
  });
  window.clearTimeout(catalogSearchTimer);
  catalogSearchTimer = window.setTimeout(() => {
    refreshPublishedBooks(1).catch((error) => showToast(error.message));
  }, 300);
});
searchInput.addEventListener("focus", () => renderSearchSuggestions(searchInput.value));
searchInput.addEventListener("blur", () => {
  window.setTimeout(renderSearchHistory, 120);
});
searchInput.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    searchInput.value = "";
    searchBox.classList.remove("is-open");
    filterBooks();
    searchInput.blur();
  }
  if (event.key === "Enter") {
    saveSearchQuery();
    if (!["/", "/catalog"].includes(location.pathname)) {
      const query = new URLSearchParams({ q: searchInput.value.trim() });
      location.assign(`/catalog?${query}`);
    }
  }
});

[
  "#catalog-age",
  "#catalog-language",
  "#catalog-length",
  "#catalog-rating",
].forEach((selector) => {
  document.querySelector(selector).addEventListener("change", () => {
    currentPage = 1;
    filterBooks();
  });
});

document.querySelector("#catalog-sort").addEventListener("change", () => {
  currentPage = 1;
  refreshPublishedBooks(1).catch((error) => showToast(error.message));
});

document.querySelector("#catalog-reset").addEventListener("click", () => {
  searchInput.value = "";
  document.querySelector("#catalog-age").value = "";
  document.querySelector("#catalog-language").value = "";
  document.querySelector("#catalog-length").value = "";
  document.querySelector("#catalog-rating").value = "0";
  document.querySelector("#catalog-sort").value = "popular";
  selectedTag = "";
  favoritesOnly = false;
  document.querySelector("#favorite-button").setAttribute("aria-pressed", "false");
  setGenre("Все");
  renderTagFilters();
  renderSearchSuggestions("");
});

document.querySelector("#page-previous").addEventListener("click", () => {
  if (serverPage <= 1) return;
  refreshPublishedBooks(serverPage - 1)
    .then(() => document.querySelector("#popular").scrollIntoView({ behavior: "smooth" }))
    .catch((error) => showToast(error.message));
});
document.querySelector("#page-next").addEventListener("click", () => {
  if (serverPage >= serverPageCount) return;
  refreshPublishedBooks(serverPage + 1)
    .then(() => document.querySelector("#popular").scrollIntoView({ behavior: "smooth" }))
    .catch((error) => showToast(error.message));
});

bookGrid.addEventListener("click", (event) => {
  const clickedFavorite = event.target.closest(".heart-button");
  if (!clickedFavorite && event.target.closest(".book-cover")) {
    const coverCard = event.target.closest(".book-card");
    showBookDetails(coverCard.dataset.bookId).catch((error) => showToast(error.message));
    return;
  }
  const detailButton = event.target.closest(".book-details-button, .book-title-link");
  const title = event.target.closest(".book-info h3");
  const catalogCard = detailButton?.closest(".book-card") || title?.closest(".book-card");
  const bookId = detailButton?.dataset.bookId || catalogCard?.dataset.bookId;
  if (bookId) {
    showBookDetails(bookId).catch((error) => showToast(error.message));
    return;
  }

  const button = clickedFavorite;
  if (!button) return;
  const favoriteCard = button.closest(".book-card");
  const favoriteBookId = favoriteCard.dataset.bookId;
  const isFavorite = !favoriteIds.has(favoriteBookId);
  if (isFavorite) favoriteIds.add(favoriteBookId);
  else favoriteIds.delete(favoriteBookId);
  persistFavorites();
  persistLibraryItem(favoriteBookId);
  updateFavoriteButtons();
  renderReadingLibrary();
  filterBooks();
  showToast(isFavorite ? "Книга добавлена в избранное" : "Книга удалена из избранного");
});

document.querySelector("#favorite-button").addEventListener("click", () => {
  if (location.pathname !== "/catalog") {
    location.assign("/library#favorites");
    return;
  }
  favoritesOnly = !favoritesOnly;
  document.querySelector("#favorite-button").setAttribute("aria-pressed", String(favoritesOnly));
  document.querySelector("#favorite-button").setAttribute(
    "aria-label",
    favoritesOnly ? "Показать все книги" : "Показать избранное",
  );
  setGenre("Все");
  document.querySelector("#popular").scrollIntoView({ behavior: "smooth" });
  if (favoritesOnly && favoriteIds.size === 0) showToast("Нажми ♡ на книге, чтобы добавить её в избранное");
});

document.querySelector("#all-books-link").addEventListener("click", () => {
  searchInput.value = "";
  favoritesOnly = false;
  document.querySelector("#favorite-button").setAttribute("aria-pressed", "false");
  selectedTag = "";
  document.querySelector("#catalog-age").value = "";
  document.querySelector("#catalog-language").value = "";
  document.querySelector("#catalog-length").value = "";
  document.querySelector("#catalog-rating").value = "0";
  setGenre("Все");
  renderTagFilters();
});

document.querySelector("#all-genres-link").addEventListener("click", () => setGenre("Все"));

document.querySelector("#all-authors-link").addEventListener("click", () => {
  searchInput.value = "";
  favoritesOnly = false;
  setGenre("Все");
});

document.querySelectorAll(".author-card[data-author]").forEach((link) => {
  link.addEventListener("click", (event) => {
    event.preventDefault();
    showAuthor(link.dataset.author);
  });
});

searchBox.addEventListener("click", () => {
  if (window.matchMedia("(max-width: 760px)").matches) {
    searchBox.classList.add("is-open");
    searchInput.focus();
  }
});

menuToggle.addEventListener("click", () => {
  const isOpen = menuToggle.getAttribute("aria-expanded") !== "true";
  menuToggle.setAttribute("aria-expanded", String(isOpen));
  mainNav.classList.toggle("is-open", isOpen);
});

mainNav.querySelectorAll("a").forEach((link) => {
  link.addEventListener("click", () => {
    mainNav.classList.remove("is-open");
    menuToggle.setAttribute("aria-expanded", "false");
  });
});

readerDialog.addEventListener("close", closeReaderRoute);
bookDetailsDialog.addEventListener("close", () => {
  if (!switchingDialogs.has(bookDetailsDialog) && location.hash.startsWith("#book/")) {
    history.replaceState(null, "", "#popular");
  }
});
document.querySelector("#details-read-button").addEventListener("click", () => {
  if (!activeDetailsBook) return;
  const book = activeDetailsBook;
  openReader(book, true, `#book/${book.id}`);
  closeDialog(bookDetailsDialog);
});
document.querySelector("#details-favorite-button").addEventListener("click", () => {
  if (!activeDetailsBook) return;
  const id = String(activeDetailsBook.id);
  if (favoriteIds.has(id)) favoriteIds.delete(id);
  else favoriteIds.add(id);
  libraryMutationVersion += 1;
  persistFavorites();
  persistLibraryItem(id);
  updateFavoriteButtons();
  renderReadingLibrary();
  renderBookDetails(activeDetailsBook, false);
  showToast(favoriteIds.has(id) ? "Книга добавлена в избранное" : "Книга удалена из избранного");
});
document.querySelector("#details-download-button").addEventListener("click", () => {
  if (activeDetailsBook) downloadBook(activeDetailsBook);
});
document.querySelector("#book-details-author").addEventListener("click", (event) => {
  showAuthor(event.currentTarget.dataset.author);
});
document.querySelector("#follow-author-button").addEventListener("click", (event) => {
  if (followedAuthors.has(pendingAuthorName)) followedAuthors.delete(pendingAuthorName);
  else followedAuthors.add(pendingAuthorName);
  localStorage.setItem("biblio-followed-authors", JSON.stringify([...followedAuthors]));
  const followed = followedAuthors.has(pendingAuthorName);
  event.currentTarget.textContent = followed ? "Вы подписаны" : "Подписаться на автора";
  event.currentTarget.setAttribute("aria-pressed", String(followed));
  showToast(followed ? "Вы подписались на автора" : "Подписка отменена");
});
document.querySelector("#profile-library-button").addEventListener("click", () => {
  closeDialog(document.querySelector("#profile-dialog"));
  location.assign("/library");
});

document.querySelector("#book-review-submit").addEventListener("click", async () => {
  if (!activeDetailsBook) return;
  if (!currentUser) {
    openDialog(authDialog, document.querySelector("#book-review-submit"));
    return;
  }
  const textarea = document.querySelector("#book-review-content");
  const button = document.querySelector("#book-review-submit");
  const content = textarea.value.trim();
  if (content.length < 5 || content.length > 1500) {
    showToast("Отзыв должен содержать от 5 до 1500 символов.");
    return;
  }
  button.disabled = true;
  try {
    await api(`/api/books/${activeDetailsBook.id}/reviews`, {
      method: "POST",
      body: JSON.stringify({ content }),
    });
    await refreshBookReviews(activeDetailsBook.id);
    showToast("Отзыв сохранён");
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
  }
});
document.querySelectorAll(".rating-stars [data-rating]").forEach((button) => {
  button.addEventListener("click", async () => {
    if (!activeDetailsBook || !currentUser) {
      if (!currentUser) openDialog(authDialog, button);
      return;
    }
    const release = beginButtonAction(button);
    if (!release) return;
    try {
      await api(`/api/books/${activeDetailsBook.id}/rating`, {
        method: "POST",
        body: JSON.stringify({ rating: Number(button.dataset.rating) }),
      });
      await refreshPublishedBooks();
      await showBookDetails(activeDetailsBook.id, false);
      showToast("Твоя оценка сохранена");
    } catch (error) {
      showToast(error.message);
    } finally {
      release();
    }
  });
});
document.querySelector("#previous-chapter").addEventListener("click", () => {
  if (activeReaderChapter === 0) return;
  activeReaderChapter -= 1;
  renderReaderChapter();

});
document.querySelector("#next-chapter").addEventListener("click", () => {
  if (!activeReaderBook || activeReaderChapter >= activeReaderBook.chapters.length - 1) return;
  activeReaderChapter += 1;
  renderReaderChapter();

});
document.querySelector("#reader-add-bookmark").addEventListener("click", async () => {
  if (!activeReaderBook) return;
  if (!currentUser) {
    openDialog("auth-dialog", document.querySelector("#reader-add-bookmark"));
    return;
  }
  const button = document.querySelector("#reader-add-bookmark");
  const bookId = activeReaderBook.id;
  const chapter = activeReaderChapter;
  const release = beginButtonAction(button);
  if (!release) return;
  try {
    await api(`/api/books/${bookId}/bookmarks`, {
      method: "POST",
      body: JSON.stringify({ chapter, note: "" }),
    });
    if (String(activeReaderBook?.id) === String(bookId)) {
      await refreshReaderBookmarks();
      showToast(`Закладка сохранена: глава ${chapter + 1}`);
    }
  } catch (error) {
    showToast(error.message);
  } finally {
    release();
  }
});
document.querySelector("#reader-mark-read").addEventListener("click", () => {
  if (!activeReaderBook) return;
  setBookCompleted(activeReaderBook, true);
  showToast("Книга добавлена в «Прочитано»");
});
document.querySelector("#reader-mark-unread").addEventListener("click", () => {
  if (!activeReaderBook) return;
  setBookCompleted(activeReaderBook, false);
  showToast("Книга возвращена в «Читаю сейчас»");
});
function updateReadingPreview(event) {
  const form = event.currentTarget;
  const previewSettings = {
    ...DEFAULT_READING_SETTINGS,
    theme: form.elements.theme.value,
    font: form.elements.font.value,
    font_size: Number(form.elements.font_size.value),
    line_height: Number(form.elements.line_height.value) / 10,
    width: form.elements.width.value,
  };
  applyReadingPreview(previewSettings);
}
document.querySelector("#reading-settings-form").addEventListener("input", updateReadingPreview);
document.querySelector("#reading-settings-form").addEventListener("change", updateReadingPreview);
document.querySelector("#reading-settings-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  readingSettings = {
    theme: form.elements.theme.value,
    font: form.elements.font.value,
    font_size: Number(form.elements.font_size.value),
    line_height: Number(form.elements.line_height.value) / 10,
    width: form.elements.width.value,
  };
  localStorage.setItem("biblio-reading-settings", JSON.stringify(readingSettings));
  applyReadingSettings();
  showToast("Настройки чтения сохранены");
});
document.querySelector("#reset-reading-settings").addEventListener("click", () => {
  const form = document.querySelector("#reading-settings-form");
  for (const [name, value] of Object.entries({
    theme: DEFAULT_READING_SETTINGS.theme,
    font: DEFAULT_READING_SETTINGS.font,
    font_size: DEFAULT_READING_SETTINGS.font_size,
    line_height: DEFAULT_READING_SETTINGS.line_height * 10,
    width: DEFAULT_READING_SETTINGS.width,
  })) form.elements[name].value = String(value);
  applyReadingPreview(DEFAULT_READING_SETTINGS);
  showToast("Настройки по умолчанию применены к предпросмотру. Нажми «Сохранить настройки», чтобы сохранить их.");
});
document.querySelector("#site-settings-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  siteSettings = {
    theme: form.elements.theme.value,
    language: "ru",
    email_digest: form.elements.email_digest.checked,
    push: form.elements.push.checked,
    reading_reminders: form.elements.reading_reminders.checked,
  };
  localStorage.setItem("biblio-site-settings", JSON.stringify(siteSettings));
  applySiteTheme();
  showToast("Настройки сайта сохранены на этом устройстве");
});
document.querySelector("#library-sort-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  selectedGenres = new Set(
    [...form.querySelectorAll('input[name="genre"]:checked')].map((input) => input.value),
  );
  activeGenre = "Все";
  document.querySelectorAll(".genre-chip").forEach((button) => button.classList.toggle("is-active", button.dataset.genre === "Все"));
  document.querySelector("#catalog-age").value = form.elements.age.value;
  document.querySelector("#catalog-rating").value = form.elements.rating.value;
  document.querySelector("#catalog-length").value = form.elements.length.value;
  document.querySelector("#catalog-sort").value = form.elements.sort.value;
  currentPage = 1;
  refreshPublishedBooks(1).catch((error) => showToast(error.message));
  closeDialog(document.querySelector("#library-sort-dialog"));
});
document.querySelector("#reset-library-filters").addEventListener("click", () => {
  const form = document.querySelector("#library-sort-form");
  form.reset();
  document.querySelector("#catalog-reset").click();
  syncFilterDialog();
});
document.querySelector("#author-dialog").addEventListener("close", () => {
  if (!switchingDialogs.has(document.querySelector("#author-dialog")) && location.hash.startsWith("#author/")) {
    history.replaceState(null, "", "#popular");
  }
});
document.querySelectorAll("[data-auth-mode]").forEach((button) => {
  button.addEventListener("click", () => {
    setAuthMode(button.dataset.authMode);
    authForm.reset();
  });
});

authForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const formData = new FormData(authForm);
  const payload = {
    email: formData.get("email"),
    password: formData.get("password"),
  };
  if (authMode === "register") payload.display_name = formData.get("display_name");

  try {
    const result = await api(authMode === "register" ? "/api/register" : "/api/login", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (result.verification_required) {
      pendingVerificationEmail = result.email;
      verificationEmailLabel.textContent = result.email;
      emailVerificationForm.reset();
      openDialog(emailVerificationDialog, authDialog);
      document.querySelector("#email-verification-code").focus();
      showToast("Письмо с кодом отправлено");
      return;
    }
    currentUser = result.user;
    document.body.classList.remove("auth-locked");
    updateAccountUI();
    if (currentUser) {
      try {
        await api("/api/admin/me");
        document.querySelector("#admin-panel-link").hidden = false;
        if (location.pathname === "/admin") await loadAdminPage();
      } catch (adminError) {
        document.querySelector("#admin-panel-link").hidden = true;
        if (location.pathname === "/admin") showAdminAccessDenied(adminError.message);
      }
    } else if (location.pathname === "/admin") {
      showAdminAccessDenied("Войди в аккаунт владельца сайта, чтобы открыть панель администратора.");
    }

    closeDialog(authDialog);
    authForm.reset();
    resetBookForm();
    const gamePageMatch = location.pathname.match(/^\/games\/([a-z0-9-]+)(?:\/play)?\/?$/);
    if (gamePageMatch) await openCatalogGame(decodeURIComponent(gamePageMatch[1]));
    await refreshMyBooks();
    await refreshPublishedBooks();
    if (location.pathname === "/photographers/create") await loadPhotographerUploadWorkspace();
    showToast(`Рады видеть тебя, ${currentUser.display_name}!`);
  } catch (error) {
    showToast(error.message);
  }
});

emailVerificationForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = emailVerificationForm.querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    const code = new FormData(emailVerificationForm).get("code").trim();
    const result = await api("/api/verify-email", {
      method: "POST",
      body: JSON.stringify({ email: pendingVerificationEmail, code }),
    });
    currentUser = result.user;
    document.body.classList.remove("auth-locked");
    pendingVerificationEmail = "";
    closeDialog(emailVerificationDialog);
    updateAccountUI();
    authForm.reset();
    resetBookForm();
    const gamePageMatch = location.pathname.match(/^\/games\/([a-z0-9-]+)(?:\/play)?\/?$/);
    if (gamePageMatch) await openCatalogGame(decodeURIComponent(gamePageMatch[1]));
    await refreshMyBooks();
    await refreshPublishedBooks();
    if (location.pathname === "/photographers/create") await loadPhotographerUploadWorkspace();
    showToast(`Почта подтверждена! Добро пожаловать, ${currentUser.display_name}!`);
  } catch (error) {
    showToast(error.message);
  } finally {
    submit.disabled = false;
  }
});

document.querySelector("#email-verification-code").addEventListener("input", (event) => {
  event.currentTarget.value = event.currentTarget.value.replace(/\D/g, "").slice(0, 6);
});

async function logoutCurrentUser() {
  if (!(await askForConfirmation("Выйти из аккаунта на этом устройстве?", "Выйти из аккаунта?"))) {
    return;
  }
  try {
    await api("/api/logout", { method: "POST", body: "{}" });
    currentUser = null;
    updateAccountUI();
    renderMyBooks([]);
    resetBookForm();
    await refreshPublishedBooks();
    showToast("Ты вышел из аккаунта");
  } catch (error) {
    showToast(error.message);
  }
}

document.querySelector("#logout-button").addEventListener("click", logoutCurrentUser);
document.querySelector("#profile-logout-button").addEventListener("click", logoutCurrentUser);

document.querySelector("#chapter-editor-form").addEventListener("input", () => {
  chapterDraftChanged = true;
  window.clearTimeout(chapterDraftTimeout);
  document.querySelector("#chapter-autosave-status").textContent = "Сохраняем черновик…";
  chapterDraftTimeout = window.setTimeout(persistChapterDraft, 400);
});
chapterEditorDialog.addEventListener("close", () => {
  window.clearTimeout(chapterDraftTimeout);
  if (chapterDraftChanged) persistChapterDraft();
});
document.querySelector("#chapter-editor-cancel").addEventListener("click", () => {
  closeDialog(chapterEditorDialog);
});
chapterEditorForm.addEventListener("submit", (event) => {
  event.preventDefault();
  window.clearTimeout(chapterDraftTimeout);
  const chapter = {
    title: chapterEditorForm.elements.title.value.trim(),
    content: chapterEditorForm.elements.content.value,
  };
  if (editingChapterIndex < 0) editingChapters.push(chapter);
  else editingChapters[editingChapterIndex] = chapter;
  localStorage.removeItem("biblio-chapter-draft");
  chapterDraftChanged = false;
  renderChapterEditorList();
  closeDialog(chapterEditorDialog);
});

document.querySelector("#cancel-edit").addEventListener("click", async () => {
  const currentState = JSON.stringify({
    fields: [...new FormData(bookForm).entries()],
    chapters: editingChapters,
    coverFile: selectedBookCoverFile
      ? { name: selectedBookCoverFile.name, size: selectedBookCoverFile.size, lastModified: selectedBookCoverFile.lastModified }
      : null,
    removeCover: removeExistingBookCover,
  });
  if (
    editingBookId &&
    ((bookForm.dataset.initialState && currentState !== bookForm.dataset.initialState) ||
      hasUnsavedChapterDraft()) &&
    !(await askForConfirmation("Отменить изменения книги? Несохранённые правки будут потеряны."))
  ) {
    return;
  }
  if (editingBookId) {
    const draft = readStoredObject("biblio-chapter-draft");
    if (draft.bookId === editingBookId) localStorage.removeItem("biblio-chapter-draft");
  }
  resetBookForm();
});

const bookCoverInput = bookForm.elements.cover_file;
const bookCoverPreview = document.querySelector("#book-cover-preview");
const bookCoverPreviewImage = document.querySelector("#book-cover-preview-image");
bookCoverInput.addEventListener("change", () => {
  const file = bookCoverInput.files?.[0];
  if (!file) return;
  if (!/^image\/(jpeg|png|webp)$/.test(file.type) || file.size > 12 * 1024 * 1024) {
    showToast("Выбери JPG, PNG или WebP размером до 12 МБ.");
    bookCoverInput.value = "";
    selectedBookCoverFile = null;
    return;
  }
  selectedBookCoverFile = file;
  removeExistingBookCover = false;
  const reader = new FileReader();
  reader.onload = () => {
    if (selectedBookCoverFile !== file) return;
    bookCoverPreviewImage.src = reader.result;
    bookCoverPreview.hidden = false;
  };
  reader.onerror = () => {
    if (selectedBookCoverFile === file) showToast("Не удалось открыть файл обложки.");
  };
  reader.readAsDataURL(file);
});
document.querySelector("#remove-book-cover").addEventListener("click", () => {
  selectedBookCoverFile = null;
  removeExistingBookCover = true;
  bookCoverInput.value = "";
  bookCoverPreview.hidden = true;
  bookCoverPreviewImage.removeAttribute("src");
});

bookForm.elements.genre.addEventListener("change", () => {
  const custom = bookForm.elements.custom_genre;
  const isOther = bookForm.elements.genre.value === "Другое";
  custom.hidden = !isOther;
  custom.required = isOther;
  if (!isOther) custom.value = "";
});

bookForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitter = event.submitter;
  const chapters = editingChapters
    .map(({ title, content }) => ({ title: title.trim(), content }))
    .filter((chapter) => chapter.title || chapter.content);
  const payload = {
    title: bookForm.elements.title.value,
    author: bookForm.elements.author.value,
    genre: bookForm.elements.genre.value === "Другое"
      ? bookForm.elements.custom_genre.value.trim()
      : bookForm.elements.genre.value,
    age_rating: bookForm.elements.age_rating.value,
    language: bookForm.elements.language.value,
    tags: bookForm.elements.tags.value.split(",").map((tag) => tag.trim()).filter(Boolean),
    description: bookForm.elements.description.value,
    status: submitter.value,
    chapters,
  };
  const path = editingBookId ? `/api/books/${editingBookId}` : "/api/books";
  const submitButtons = [...bookForm.querySelectorAll('button[type="submit"]')];
  submitButtons.forEach((button) => { button.disabled = true; });
  bookCoverInput.disabled = true;

  try {
    if (selectedBookCoverFile) {
      payload.cover_data = await compressBookCoverImage(selectedBookCoverFile);
    } else if (removeExistingBookCover) {
      payload.cover_data = "";
    }
    const result = await api(path, {
      method: editingBookId ? "PUT" : "POST",
      body: JSON.stringify(payload),
    });
    const action = payload.status === "published" ? "опубликована" : "сохранена в черновиках";
    const draft = readStoredObject("biblio-chapter-draft");
    if (draft.bookId === (editingBookId || `new-${currentUser?.id || "guest"}`)) {
      localStorage.removeItem("biblio-chapter-draft");
    }
    resetBookForm();
    await refreshMyBooks();
    await refreshPublishedBooks();
    showToast(`Книга «${result.book.title}» ${action}`);
  } catch (error) {
    showToast(error.message);
  } finally {
    submitButtons.forEach((button) => { button.disabled = false; });
    bookCoverInput.disabled = false;
  }
});

document.querySelector("#profile-avatar-file").addEventListener("change", async (event) => {
  const input = event.currentTarget;
  const file = input.files?.[0];
  if (!file) return;
  if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
    showToast("Выбери изображение PNG, JPG или WebP.");
    input.value = "";
    return;
  }
  if (file.size > 8 * 1024 * 1024) {
    showToast("Исходное изображение должно быть не больше 8 МБ.");
    input.value = "";
    return;
  }

  try {
    let avatarData;
    if ("createImageBitmap" in window) {
      const bitmap = await createImageBitmap(file);
      const maxSide = 256;
      const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      const context = canvas.getContext("2d");
      if (!context) throw new Error("Не удалось обработать изображение.");
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close();
      avatarData = canvas.toDataURL("image/webp", 0.82);
      if (!avatarData.startsWith("data:image/webp,")) {
        avatarData = canvas.toDataURL("image/jpeg", 0.82);
      }
    } else {
      if (file.size > 550 * 1024) {
        throw new Error("В этом браузере аватарка должна быть не больше 550 КБ.");
      }
      avatarData = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(new Error("Не удалось прочитать изображение."));
        reader.readAsDataURL(file);
      });
    }
    if (avatarData.length > 760000) {
      throw new Error("Не удалось достаточно сжать изображение. Выбери другое фото.");
    }
    pendingAvatarData = avatarData;
    const avatar = document.querySelector("#profile-avatar");
    avatar.replaceChildren();
    const image = document.createElement("img");
    image.src = pendingAvatarData;
    image.alt = "Предпросмотр аватарки";
    image.decoding = "async";
    avatar.append(image);
  } catch (error) {
    showToast(error.message || "Не удалось обработать аватарку.");
    input.value = "";
  }
});

document.querySelector("#remove-profile-avatar").addEventListener("click", () => {
  pendingAvatarData = "";
  const avatar = document.querySelector("#profile-avatar");
  avatar.textContent = currentUser?.display_name?.trim().charAt(0).toLocaleUpperCase("ru") || "B";
  document.querySelector("#profile-avatar-file").value = "";
});

document.querySelector("#profile-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const formData = new FormData(form);
  const requestedEmail = String(formData.get("email") || "").trim().toLowerCase();
  const changingEmail = requestedEmail !== String(currentUser.email || "").toLowerCase();
  try {
    const result = await api("/api/account", {
      method: "PATCH",
      body: JSON.stringify({
        display_name: formData.get("display_name"),
        email: currentUser.email,
        bio: formData.get("bio"),
        avatar_url: pendingAvatarData === null ? (currentUser.avatar_url || "") : pendingAvatarData,
      }),
    });
    currentUser = result.user;
    pendingAvatarData = null;
    form.elements.avatar_file.value = "";
    updateAccountUI();

    if (changingEmail) {
      await api("/api/account/email-change", {
        method: "POST",
        body: JSON.stringify({
          email: requestedEmail,
          current_password: formData.get("current_password"),
        }),
      });
      const code = window.prompt("Мы отправили код на новый адрес. Введи шестизначный код из письма:");
      if (!code) {
        form.elements.email.value = currentUser.email;
        form.elements.current_password.value = "";
        showToast("Профиль сохранён. Email не изменён: подтверждение отменено.");
        return;
      }
      const verified = await api("/api/account/email-change/verify", {
        method: "POST",
        body: JSON.stringify({ code: String(code).trim() }),
      });
      currentUser = verified.user;
    }

    form.elements.email.value = currentUser.email;
    form.elements.current_password.value = "";
    updateAccountUI();
    showToast(changingEmail ? "Email подтверждён, настройки сохранены" : "Настройки аккаунта сохранены");
  } catch (error) {
    form.elements.email.value = currentUser.email;
    form.elements.current_password.value = "";
    showToast(error.message);
  }
});

document.querySelector("#open-delete-account").addEventListener("click", () => {
  const dialog = document.querySelector("#delete-account-dialog");
  document.querySelector("#delete-account-form").reset();
  dialog.showModal();
});

document.querySelector("#delete-account-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    await api("/api/account", {
      method: "DELETE",
      body: JSON.stringify({ current_password: new FormData(form).get("current_password") }),
    });
    document.querySelector("#delete-account-dialog").close();
    document.querySelector("#profile-dialog").close();
    currentUser = null;
    pendingAvatarData = null;
    form.reset();
    updateAccountUI();
    showToast("Аккаунт и ваши книги удалены");
    await refreshPublishedBooks(1);
  } catch (error) {
    showToast(error.message);
  } finally {
    submit.disabled = false;
  }
});

document.querySelector("#password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const formData = new FormData(form);
  if (formData.get("new_password") !== formData.get("confirm_password")) {
    showToast("Новый пароль и подтверждение не совпадают");
    form.elements.confirm_password.focus();
    return;
  }
  try {
    await api("/api/account/password", {
      method: "POST",
      body: JSON.stringify({
        current_password: formData.get("current_password"),
        new_password: formData.get("new_password"),
      }),
    });
    form.reset();
    closeDialog(document.querySelector("#password-dialog"), true);
    showToast("Пароль обновлён");
  } catch (error) {
    showToast(error.message);
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) {
    event.preventDefault();
    if (location.pathname === "/search") {
      document.querySelector("#global-search-input")?.focus();
    } else {
      location.assign("/search");
    }
  }
});

window.addEventListener("hashchange", () => {
  const readerMatch = location.hash.match(/^#read\/([^/]+)$/);
  if (readerMatch) {
    openBookById(decodeURIComponent(readerMatch[1])).catch((error) => {
      showToast(error.message);
      history.replaceState(null, "", "#popular");
    });
    return;
  }
  const bookMatch = location.hash.match(/^#book\/([^/]+)$/);
  if (bookMatch) {
    showBookDetails(decodeURIComponent(bookMatch[1]), false).catch((error) => {
      showToast(error.message);
      history.replaceState(null, "", "#popular");
    });
    return;
  }
  if (readerDialog.open) closeDialog(readerDialog);
  if (bookDetailsDialog.open) closeDialog(bookDetailsDialog);
});

async function loadRegisteredAccountCount() {
  const counter = document.querySelector("#registered-account-count");
  if (!counter) return;
  try {
    const result = await api("/api/stats");
    const count = Number(result.registered_accounts);
    if (Number.isFinite(count) && count >= 0) {
      counter.textContent = new Intl.NumberFormat("ru-RU").format(count);
    }
  } catch (error) {
    counter.textContent = "—";
  }
}

// Refresh the homepage periodically without interrupting active work.
const HOURLY_PAGE_RELOAD_MS = 60 * 60 * 1000;
const RELOAD_CHECK_INTERVAL_MS = 60 * 1000;
const RELOAD_IDLE_GRACE_MS = 5 * 60 * 1000;
const isHomePage = window.location.pathname === "/" || window.location.pathname === "/index.html";

if (isHomePage) {
  const pageOpenedAt = Date.now();
  let lastUserActivityAt = pageOpenedAt;
  const markUserActivity = () => {
    lastUserActivityAt = Date.now();
  };

  ["pointerdown", "keydown", "input", "touchstart", "wheel", "scroll"].forEach((eventName) => {
    window.addEventListener(eventName, markUserActivity, { passive: true });
  });

  window.setInterval(() => {
    const refreshDue = Date.now() - pageOpenedAt >= HOURLY_PAGE_RELOAD_MS;
    const idleLongEnough = Date.now() - lastUserActivityAt >= RELOAD_IDLE_GRACE_MS;
    if (refreshDue && document.visibilityState === "visible" && idleLongEnough) {
      window.location.reload();
    }
  }, RELOAD_CHECK_INTERVAL_MS);
}
let activePhotographerId = null;
let photographerAlbumsCache = [];

function photographerNode(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value !== undefined) node.textContent = value;
  return node;
}

async function refreshPhotographers() {
  const people = document.querySelector("#photographers-people");
  const workspace = document.querySelector("#photographers-workspace");
  if (!people) return;
  people.replaceChildren(photographerNode("p", "", "Загружаем фотографов…"));
  try {
    const result = await api("/api/photographers");
    const photographers = result.photographers || [];
    document.querySelector("#photographers-count").textContent = photographers.length + " профилей";
    people.replaceChildren();
    if (!photographers.length) {
      people.append(photographerNode("p", "photographers-empty-state", "Пока нет фотографов. Создай первое портфолио и стань первым участником галереи."));
    }
    photographers.forEach((person) => {
      const card = photographerNode("article", "photographer-person");
      const avatar = photographerNode("div", "photographer-person__avatar");
      if (person.avatar_url) {
        const img = document.createElement("img"); img.src = person.avatar_url; img.alt = ""; img.loading = "lazy"; img.decoding = "async"; avatar.append(img);
      } else avatar.textContent = (person.display_name || "Ф").slice(0,1).toUpperCase();
      const info = photographerNode("div", "photographer-person__info");
      info.append(photographerNode("h3", "", person.display_name || "Фотограф"));
      info.append(photographerNode("p", "photographer-person__specialty", person.specialty || "Участник фотосообщества"));
      info.append(photographerNode("p", "photographer-person__bio", person.bio || "Портфолио фотографа Biblio"));
      info.append(photographerNode("small", "", person.photo_count + " фото · " + person.follower_count + " подписчиков"));
      const actions = photographerNode("div", "photographer-person__actions");
      const open = photographerNode("button", "button button--secondary", "Портфолио"); open.type="button";
      open.addEventListener("click", () => openPhotographer(person.user_id));
      actions.append(open);
      if(currentUser && Number(currentUser.id)!==Number(person.user_id)){
        const report=photographerNode("button","button button--secondary","Пожаловаться");report.type="button";
        report.addEventListener("click",()=>openTargetReport("user",person.user_id,"аккаунте «"+(person.display_name||"Фотограф")+"»",{id:person.user_id,display_name:person.display_name||"Фотограф",avatar_url:person.avatar_url||""}));
        actions.append(report);
      }
      if (currentUser && Number(currentUser.id) !== Number(person.user_id)) {
        const follow = photographerNode("button", "button button--primary", person.is_following ? "Вы подписаны" : "Подписаться");
        follow.type="button";
        follow.addEventListener("click", async () => {
          try { const r=await api("/api/photographers/"+person.user_id+"/follow",{method:"POST"}); follow.textContent=r.is_following?"Вы подписаны":"Подписаться"; await refreshPhotographers(); }
          catch(e){showToast(e.message);}
        });
        actions.append(follow);
      }
      card.append(avatar,info,actions); people.append(card);
    });
    if (currentUser && workspace) {
      workspace.hidden = false;
      const mine = await api("/api/photographers/me");
      const form = document.querySelector("#photographers-profile-form");
      ["bio","specialty","location","website"].forEach((key)=>{form.elements[key].value=(mine.profile && mine.profile[key]) || "";});
      renderPhotographerAlbums();
    } else if (workspace) workspace.hidden = true;
  } catch (error) {
    people.replaceChildren(photographerNode("p", "photographers-empty-state", error.message || "Не удалось загрузить фотографов."));
  }
}

async function openPhotographer(userId) {
  try {
    const data = await api("/api/photographers/"+userId);
    activePhotographerId = Number(userId);
    document.querySelector("#photographers-gallery").hidden = false;
    document.querySelector("#photographers-gallery-title").textContent = data.profile.display_name || "Портфолио";
    document.querySelector("#photographers-gallery-meta").textContent = [data.profile.specialty,data.profile.location,data.profile.photo_count+" фотографий",data.profile.follower_count+" подписчиков"].filter(Boolean).join(" · ");
    const grid = document.querySelector("#photographers-photo-grid"); grid.replaceChildren();
    if (!data.photos.length) grid.append(photographerNode("p","photographers-empty-state","В этом портфолио пока нет опубликованных фотографий."));
    data.photos.forEach((photo)=>grid.append(renderPhotographerPhoto(photo, data.profile)));
    document.querySelector("#photographers-gallery").scrollIntoView({behavior:"smooth",block:"start"});
  } catch(error) { showToast(error.message); }
}

function renderPhotographerPhoto(photo, owner) {
  const card=photographerNode("article","photographer-photo-card");
  const img=document.createElement("img"); img.src=photo.thumbnail_url || photo.image_url; img.alt=photo.title || "Фотография"; img.loading="lazy"; img.decoding="async";
  const body=photographerNode("div","photographer-photo-card__body");
  body.append(photographerNode("span","photographer-photo-card__category",photo.category || "Фотография"));
  body.append(photographerNode("h3","",photo.title || "Без названия"));
  if(photo.description) body.append(photographerNode("p","",photo.description));
  if(Array.isArray(photo.tags) && photo.tags.length) body.append(photographerNode("small","",photo.tags.map(x=>"#"+x).join(" ")));
  const actions=photographerNode("div","photographer-photo-card__actions");
  const reportPhoto=photographerNode("button","button button--secondary","Пожаловаться");reportPhoto.type="button";
  reportPhoto.addEventListener("click",()=>openTargetReport("photo",photo.id,"фотографии «"+(photo.title||"Без названия")+"»"));
  actions.append(reportPhoto);
  if(currentUser) {
    [["like","♡ Нравится"],["favorite","☆ В избранное"]].forEach(([kind,label])=>{
      const b=photographerNode("button","button button--secondary",label); b.type="button";
      b.addEventListener("click",async()=>{const release=beginButtonAction(b);if(!release)return;try{const r=await api("/api/photographers/photos/"+photo.id+"/"+kind,{method:"POST",body:"{}"});b.textContent=(r.active?(kind==="like"?"♥ Нравится":"★ В избранном"):(kind==="like"?"♡ Нравится":"☆ В избранное"))+(kind==="like"?" · "+r.count:"");}catch(e){showToast(e.message);}finally{release();}});
      actions.append(b);
    });
    const comments=photographerNode("button","button button--secondary","Комментарии"); comments.type="button";
    comments.addEventListener("click",()=>showPhotographerComments(card,photo.id)); actions.append(comments);
  }
  if(currentUser && Number(currentUser.id)===Number(photo.user_id)) {
    const albumRow=photographerNode("div","photographer-photo-album");
    const select=document.createElement("select");select.setAttribute("aria-label","Альбом фотографии");
    const none=document.createElement("option");none.value="";none.textContent="Без альбома";select.append(none);
    photographerAlbumsCache.forEach(a=>{const option=document.createElement("option");option.value=a.id;option.textContent=a.title;option.selected=Number(photo.album_id)===Number(a.id);select.append(option);});
    const assign=photographerNode("button","button button--secondary","В альбом");assign.type="button";
    assign.addEventListener("click",async()=>{try{await api("/api/photographers/photos/"+photo.id+"/album",{method:"POST",body:JSON.stringify({album_id:select.value?Number(select.value):null})});showToast("Альбом обновлён.");await renderPhotographerAlbums();}catch(e){showToast(e.message);}});
    albumRow.append(select,assign);body.append(albumRow);
    const remove=photographerNode("button","photographer-delete-button","Удалить"); remove.type="button";
    remove.addEventListener("click",async()=>{if(!await askForConfirmation("Удалить эту фотографию?","Удаление публикации","Удалить"))return;try{await api("/api/photographers/photos/"+photo.id,{method:"DELETE"});await openPhotographer(photo.user_id);await refreshPhotographers();}catch(e){showToast(e.message);}});
    actions.append(remove);
  }
  body.append(actions); card.append(img,body); return card;
}

async function showPhotographerComments(card, photoId) {
  let panel=card.querySelector(".photographer-comments");
  if(panel){panel.hidden=!panel.hidden;return;}
  panel=photographerNode("div","photographer-comments");
  const list=photographerNode("div","photographer-comments__list");
  panel.append(list);
  if(currentUser){
    const form=photographerNode("form","photographer-comment-form");
    const input=document.createElement("input");input.name="body";input.maxLength=1000;input.placeholder="Написать комментарий…";input.required=true;
    const submit=photographerNode("button","button button--primary","Отправить");submit.type="submit";
    form.append(input,submit);
    form.addEventListener("submit",async(e)=>{e.preventDefault();try{await api("/api/photographers/photos/"+photoId+"/comments",{method:"POST",body:JSON.stringify({body:input.value})});input.value="";await load();}catch(err){showToast(err.message);}});
    panel.append(form);
  }
  const commentHost = card.matches(".photographers-photo-view__comments")
    ? card
    : card.querySelector(".photographer-photo-card__body, .photographer-feed-card__body");
  if (commentHost) commentHost.append(panel);
  async function load(){const r=await api("/api/photographers/photos/"+photoId+"/comments");list.replaceChildren();if(!r.comments.length)list.append(photographerNode("small","","Пока нет комментариев."));r.comments.forEach(x=>{const item=photographerNode("p","",x.display_name+": "+x.body);list.append(item);});}
  await load();
}

async function loadPhotographerUploadWorkspace() {
  if (!currentUser) return;
  const mine = await api("/api/photographers/me");
  const form = document.querySelector("#photographers-profile-form");
  if (form) {
    ["bio", "specialty", "location", "website"].forEach((key) => {
      form.elements[key].value = (mine.profile && mine.profile[key]) || "";
    });
  }
  await renderPhotographerAlbums();
}

async function renderPhotographerAlbums() {
  const target = document.querySelector("#photographers-albums");
  if (!target || !currentUser) return;
  try {
    const result = await api("/api/photographers/albums");
    photographerAlbumsCache = result.albums || [];
    const select = document.querySelector("#photographers-photo-album");
    if (select) {
      select.replaceChildren();
      const none = photographerNode("option", "", "Без альбома");
      none.value = "";
      select.append(none);
      photographerAlbumsCache.forEach((album) => {
        const option = photographerNode("option", "", album.title);
        option.value = String(album.id);
        select.append(option);
      });
    }
    target.replaceChildren();
    if (!photographerAlbumsCache.length) {
      target.append(photographerNode("small", "", "Альбомов пока нет."));
      return;
    }
    photographerAlbumsCache.forEach((album) => {
      const row = photographerNode("div", "photographers-album-row");
      row.append(photographerNode("span", "", album.title + " · " + album.photo_count));
      const remove = photographerNode("button", "photographer-delete-button", "Удалить");
      remove.type = "button";
      remove.addEventListener("click", async () => {
        if (!await askForConfirmation("Удалить альбом? Фотографии останутся в портфолио.", "Удаление альбома", "Удалить")) return;
        try {
          await api("/api/photographers/albums/" + album.id, { method: "DELETE" });
          await renderPhotographerAlbums();
        } catch (error) {
          showToast(error.message);
        }
      });
      row.append(remove);
      target.append(row);
    });
  } catch (error) {
    target.textContent = error.message;
  }
}

async function compressPhotographerImage(file) {
  if(!file || !/^image\/(jpeg|png|webp)$/.test(file.type)) throw new Error("Выбери изображение JPG, PNG или WebP.");
  if(file.size>12*1024*1024) throw new Error("Исходный файл слишком большой (максимум 12 МБ).");
  const bitmap=await createImageBitmap(file); const scale=Math.min(1,1600/Math.max(bitmap.width,bitmap.height));
  const canvas=document.createElement("canvas");canvas.width=Math.max(1,Math.round(bitmap.width*scale));canvas.height=Math.max(1,Math.round(bitmap.height*scale));
  canvas.getContext("2d").drawImage(bitmap,0,0,canvas.width,canvas.height);bitmap.close();
  let blob=null;
  for(let q=.82;q>=.42;q-=.1){blob=await new Promise(resolve=>canvas.toBlob(resolve,"image/jpeg",q));if(blob&&blob.size<=400*1024)break;}
  if(!blob||blob.size>400*1024)throw new Error("Не удалось сжать фото до 400 КБ. Выбери изображение поменьше.");
  return await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(new Error("Не удалось прочитать файл."));reader.readAsDataURL(blob);});
}

function openPhotographersWorkspace() {
  if(!currentUser){openDialog("auth-dialog");return;}
  window.location.assign("/photographers/create");
}
document.querySelector("#photographers-edit-toggle")?.addEventListener("click",openPhotographersWorkspace);
document.querySelector("#photographers-gallery-back")?.addEventListener("click",()=>{document.querySelector("#photographers-gallery").hidden=true;activePhotographerId=null;});
document.querySelector("#photographers-profile-form")?.addEventListener("submit",async(e)=>{
  e.preventDefault();const form=e.currentTarget;const message=document.querySelector("#photographers-profile-message");const data=Object.fromEntries(new FormData(form));
  try{await api("/api/photographers/profile",{method:"PATCH",body:JSON.stringify(data)});message.textContent="Профиль сохранён.";await refreshPhotographers();}catch(err){message.textContent=err.message;}
});
document.querySelector("#photographers-photo-form")?.addEventListener("submit",async(e)=>{
  e.preventDefault();const form=e.currentTarget;const message=document.querySelector("#photographers-photo-message");const submit=form.querySelector('button[type="submit"]');submit.disabled=true;submit.textContent="Публикуем…";
  try{const image_data=await compressPhotographerImage(form.elements.image.files[0]);const tags=form.elements.tags.value.split(",").map(x=>x.trim()).filter(Boolean);await api("/api/photographers/photos",{method:"POST",body:JSON.stringify({image_data,title:form.elements.title.value,description:form.elements.description.value,category:form.elements.category.value,album_id:form.elements.album_id.value?Number(form.elements.album_id.value):null,tags})});form.reset();message.textContent="Фотография опубликована.";await refreshPhotographers();await openPhotographer(currentUser.id);}catch(err){message.textContent=err.message;}finally{submit.disabled=false;submit.textContent="Опубликовать снимок";}
});
document.querySelector("#photographers-album-form")?.addEventListener("submit",async(e)=>{
  e.preventDefault();const form=e.currentTarget;const data=Object.fromEntries(new FormData(form));try{await api("/api/photographers/albums",{method:"POST",body:JSON.stringify(data)});form.reset();await renderPhotographerAlbums();}catch(err){showToast(err.message);}
});


let photographerFeedCache = [];
let activePhotographerOriginFeed = null;
let activePhotographerReturnTarget = null;
let activePhotographerReturnEditToggle = null;
let activePhotographerPhotoList = photographerFeedCache;
let activePhotographerPageScrollY = null;

async function openPhotographerPhotoView(photo, photos = photographerFeedCache, originFeed = null) {
  const view=document.querySelector("#photographers-photo-view");
  const visual=document.querySelector("#photographers-photo-view-visual");
  const authorHost=document.querySelector("#photographers-photo-view-author");
  const side=document.querySelector("#photographers-photo-view-side");
  const actions=document.querySelector("#photographers-photo-view-actions");
  const similar=document.querySelector("#photographers-similar-grid");
  if(!view||!visual||!authorHost||!side||!actions||!similar)return;
  if(originFeed)activePhotographerOriginFeed=originFeed;
  if(!activePhotographerOriginFeed)activePhotographerOriginFeed=document.querySelector("#photographers-page-feed");
  activePhotographerPhotoList=photos;
  const origin=activePhotographerOriginFeed;
  activePhotographerReturnTarget=origin?.id==="photographers-home-feed"
    ? origin.closest(".photographers-feed-section")
    : origin?.closest(".photographers-page-feed") || origin?.parentElement;
  activePhotographerReturnEditToggle=origin?.id==="photographers-page-feed" ? document.querySelector("#photographers-edit-toggle") : null;
  const main=document.querySelector("main")||document.body;
  if(view.parentElement!==document.body)document.body.append(view);
  if(activePhotographerReturnTarget)activePhotographerReturnTarget.hidden=true;
  if(activePhotographerReturnEditToggle)activePhotographerReturnEditToggle.hidden=true;
  const gallery=document.querySelector("#photographers-gallery");if(gallery)gallery.hidden=true;
  if(!view.open) {
    // A native dialog queues its "close" event. If the user reopens the
    // viewer before that event runs, keep the original scroll lock and
    // scroll position instead of replacing them with the temporary 0px.
    const alreadyScrollLocked =
      document.documentElement.classList.contains("photographers-photo-modal-open") ||
      document.body.classList.contains("photographers-photo-modal-open");
    if(!alreadyScrollLocked) {
      activePhotographerPageScrollY=window.scrollY;
      document.body.style.top="-"+activePhotographerPageScrollY+"px";
    }
    document.documentElement.classList.add("photographers-photo-modal-open");
    document.body.classList.add("photographers-photo-modal-open");
    view.showModal();
  }
  visual.replaceChildren();authorHost.replaceChildren();side.replaceChildren();actions.replaceChildren();similar.replaceChildren();
  const author=photographerNode("h2","",photo.display_name||"Автор фотографии");
  authorHost.append(author);
  const mediaContent=photographerNode("div","photographers-photo-view__media-content");
  const image=document.createElement("img");
  image.src=photo.image_url;
  image.alt=photo.title||"Фотография";
  image.loading="eager";
  image.decoding="async";
  image.fetchPriority="high";
  image.classList.add("is-loading");
  image.addEventListener("load",()=>image.classList.remove("is-loading"),{once:true});
  let thumbnailFallbackUsed=false;
  image.addEventListener("error",()=>{
    if(!thumbnailFallbackUsed&&photo.thumbnail_url){
      thumbnailFallbackUsed=true;
      image.src=photo.thumbnail_url;
    }else{
      image.classList.remove("is-loading");
      image.classList.add("is-unavailable");
    }
  });
  mediaContent.append(image);
  const details=photographerNode("div","photographers-photo-view__details");
  if(photo.title)details.append(photographerNode("h1","photographers-photo-view__title",photo.title));
  if(photo.description)details.append(photographerNode("p","photographers-photo-view__description",photo.description));
  const tags=(photo.tags||[]).filter(Boolean);
  if(photo.category||tags.length) {
    const meta=photographerNode("div","photographers-photo-view__meta");
    if(photo.category)meta.append(photographerNode("span","photographers-photo-view__category",photo.category));
    tags.forEach(tag=>meta.append(photographerNode("span","photographers-photo-view__tag","#"+String(tag).replace(/^#/,""))));
    details.append(meta);
  }
  if(details.childElementCount)mediaContent.append(details);
  visual.append(mediaContent);
  const like=photographerNode("button","button button--primary",(photo.is_liked?"♥":"♡")+" Нравится · "+(photo.like_count||0));like.type="button";
  like.addEventListener("click",async()=>{if(!currentUser){openDialog("auth-dialog");return;}const release=beginButtonAction(like);if(!release)return;try{const r=await api("/api/photographers/photos/"+photo.id+"/like",{method:"POST",body:"{}"});photo.is_liked=r.active;photo.like_count=r.count;like.textContent=(r.active?"♥":"♡")+" Нравится · "+r.count;}catch(e){showToast(e.message);}finally{release();}});
  actions.append(like);
  const favorite=photographerNode("button","button button--secondary",photo.is_favorite?"★ В избранном":"☆ В избранное");favorite.type="button";
  favorite.addEventListener("click",async()=>{if(!currentUser){openDialog("auth-dialog");return;}const release=beginButtonAction(favorite);if(!release)return;try{const r=await api("/api/photographers/photos/"+photo.id+"/favorite",{method:"POST",body:"{}"});photo.is_favorite=r.active;favorite.textContent=r.active?"★ В избранном":"☆ В избранное";}catch(e){showToast(e.message);}finally{release();}});
  actions.append(favorite);

  if(currentUser&&String(currentUser.id)===String(photo.user_id)){
    const editButton=photographerNode("button","button button--secondary","Редактировать");
    editButton.type="button";
    actions.append(editButton);
    const editForm=photographerNode("form","photographers-photo-edit-form");
    editForm.hidden=true;
    const field=(labelText,name,value,type="text")=>{
      const label=photographerNode("label","photographers-photo-edit-field",labelText);
      const input=document.createElement(type==="textarea"?"textarea":"input");
      if(type!=="textarea")input.type=type;
      input.name=name;
      input.value=value||"";
      if(type==="file")input.accept="image/jpeg,image/png,image/webp";
      label.append(input);
      return label;
    };
    editForm.append(
      field("Название","title",photo.title),
      field("Описание","description",photo.description,"textarea"),
      field("Категория","category",photo.category),
      field("Теги через запятую","tags",(photo.tags||[]).join(", ")),
      field("Заменить фотографию (необязательно)","image","", "file")
    );
    const editActions=photographerNode("div","photographers-photo-edit-actions");
    const save=photographerNode("button","button button--primary","Сохранить");
    save.type="submit";
    const cancel=photographerNode("button","button button--secondary","Отмена");
    cancel.type="button";
    cancel.addEventListener("click",()=>{editForm.hidden=true;editButton.hidden=false;});
    editActions.append(save,cancel);
    editForm.append(editActions);
    editForm.addEventListener("submit",async event=>{
      event.preventDefault();
      const submit=editForm.querySelector('button[type="submit"]');
      submit.disabled=true;
      try{
        const file=editForm.querySelector('[name="image"]').files[0];
        const payload={
          title:editForm.querySelector('[name="title"]').value,
          description:editForm.querySelector('[name="description"]').value,
          category:editForm.querySelector('[name="category"]').value,
          tags:editForm.querySelector('[name="tags"]').value.split(",").map(tag=>tag.trim()).filter(Boolean)
        };
        if(file)payload.image_data=await compressPhotographerImage(file);
        const result=await api("/api/photographers/photos/"+photo.id,{method:"PATCH",body:JSON.stringify(payload)});
        Object.assign(photo,result.photo);
        photographerFeedCache=photographerFeedCache.map(item=>String(item.id)===String(photo.id)?photo:item);
        showToast("Изменения фотографии сохранены.");
        await openPhotographerPhotoView(photo,photos,activePhotographerOriginFeed);
      }catch(error){showToast(error.message||"Не удалось сохранить фотографию.");}
      finally{submit.disabled=false;}
    });
    side.append(editForm);
    editButton.addEventListener("click",()=>{editForm.hidden=false;editButton.hidden=true;});
  }

  const commentsCard=photographerNode("div","photographers-photo-view__comments");
  commentsCard.append(photographerNode("h3","","Комментарии"));
  const commentsButton=photographerNode("button","button button--secondary","Показать комментарии");commentsButton.type="button";commentsCard.append(commentsButton);
  commentsButton.addEventListener("click",async()=>{commentsButton.remove();await showPhotographerComments(commentsCard,photo.id);});
  side.append(commentsCard);
  const related=photos.filter(p=>String(p.id)!==String(photo.id)&&(p.category===photo.category||p.user_id===photo.user_id)).slice(0,6);
  related.forEach(p=>{const b=photographerNode("button","photographers-similar__item");b.type="button";const im=document.createElement("img");im.src=p.thumbnail_url||p.image_url;im.alt=p.title||"Похожая фотография";im.loading="lazy";im.decoding="async";b.append(im);b.addEventListener("click",()=>openPhotographerPhotoView(p,photos,activePhotographerOriginFeed));similar.append(b);});
  if(!related.length)document.querySelector(".photographers-similar").hidden=true;else document.querySelector(".photographers-similar").hidden=false;
  view.scrollTop=0;
}

function restorePhotographerPhotoOrigin() {
  // The close event is queued by the browser. Ignore a stale close event if
  // this same dialog has already been reopened in the meantime.
  const view=document.querySelector("#photographers-photo-view");
  if(view?.open)return;
  if(activePhotographerReturnTarget)activePhotographerReturnTarget.hidden=false;
  if(activePhotographerReturnEditToggle)activePhotographerReturnEditToggle.hidden=false;
  activePhotographerOriginFeed=null;
  activePhotographerReturnTarget=null;
  activePhotographerReturnEditToggle=null;
  document.documentElement.classList.remove("photographers-photo-modal-open");
  document.body.classList.remove("photographers-photo-modal-open");
  document.body.style.top="";
  if(activePhotographerPageScrollY!==null) {
    const restoreY=activePhotographerPageScrollY;
    activePhotographerPageScrollY=null;
    window.scrollTo(0,restoreY);
  }
}
document.querySelector("#photographers-photo-view")?.addEventListener("close",restorePhotographerPhotoOrigin);
document.querySelector("#photographers-photo-view-back")?.addEventListener("click",()=>{
  const view=document.querySelector("#photographers-photo-view");
  if(view?.open)view.close();
});

async function refreshPhotographerFeed() {
  const home=document.querySelector("#photographers-home-feed");
  const page=document.querySelector("#photographers-page-feed");
  const feeds=[home,page].filter(Boolean);
  if(!feeds.length)return;

  const renderPhotos=(feed,photos,isPage=false)=>{
    photos.forEach(photo=>{
      const card=photographerNode("button",isPage?"photographer-feed-photo":"photographer-feed-card");
      card.type="button";
      card.setAttribute("aria-label","Открыть фотографию "+(photo.title||""));
      const image=document.createElement("img");
      image.src=photo.thumbnail_url||photo.image_url;
      image.alt=photo.title||"Фотография участника";
      image.loading="lazy";
      image.decoding="async";
      card.append(image);
      card.addEventListener("click",()=>openPhotographerPhotoView(photo,isPage?photographerFeedCache:photos,feed));
      feed.append(card);
    });
  };
  const renderEmpty=(feed)=>{
    const empty=photographerNode("div","photographers-feed-empty");
    empty.append(photographerNode("strong","","Здесь скоро появятся первые фотографии"));
    empty.append(photographerNode("p","","Поделись первым кадром с сообществом Biblio."));
    const link=photographerNode("button","button button--primary","Опубликовать фотографию");
    link.type="button";
    link.addEventListener("click",openPhotographersWorkspace);
    empty.append(link);
    feed.append(empty);
  };

  feeds.forEach(feed=>feed.replaceChildren(photographerNode("p","photographers-feed-loading","Загружаем фотографии сообщества…")));
  const requests=[];
  if(home){
    requests.push(api("/api/photographers/feed?limit=8&random=1")
      .then(result=>result.photos?.length?renderPhotos(home,result.photos):renderEmpty(home))
      .catch(error=>home.replaceChildren(photographerNode("p","photographers-feed-loading",error.message||"Не удалось загрузить фотоленту."))));
  }
  if(page){
    requests.push((async()=>{
      let cursor=null;
      let hasMore=false;
      let loading=false;
      const loadMore=async()=>{
        if(loading||!hasMore||!cursor)return;
        loading=true;
        if(moreButton){moreButton.disabled=true;moreButton.textContent="Загружаем…";}
        try{
          const result=await api("/api/photographers/feed?limit=24&cursor="+encodeURIComponent(cursor));
          const next=result.photos||[];
          photographerFeedCache=photographerFeedCache.concat(next);
          renderPhotos(page,next,true);
          cursor=result.next_cursor||null;
          hasMore=Boolean(result.has_more&&cursor);
          if(moreWrap)moreWrap.hidden=!hasMore;
        }catch(error){
          if(moreButton){moreButton.disabled=false;moreButton.textContent="Повторить загрузку";}
          if(moreError)moreError.textContent=error.message||"Не удалось загрузить фотографии.";
        }finally{
          loading=false;
          if(moreButton&&hasMore){moreButton.disabled=false;moreButton.textContent="Показать ещё фотографии";}
        }
      };
      const moreWrap=photographerNode("div","photographers-feed-more");
      const moreError=photographerNode("p","photographers-feed-more__error");
      const moreButton=photographerNode("button","button button--secondary","Показать ещё фотографии");
      moreButton.type="button";
      moreButton.addEventListener("click",loadMore);
      moreWrap.append(moreError,moreButton);
      try{
        const result=await api("/api/photographers/feed?limit=24");
        photographerFeedCache=result.photos||[];
        if(photographerFeedCache.length)renderPhotos(page,photographerFeedCache,true);
        else renderEmpty(page);
        cursor=result.next_cursor||null;
        hasMore=Boolean(result.has_more&&cursor);
        if(hasMore)page.append(moreWrap);
      }catch(error){
        page.replaceChildren(photographerNode("p","photographers-feed-loading",error.message||"Не удалось загрузить фотоленту."));
      }
    })());
  }
  await Promise.all(requests);
}

function loadPageSpecificAssets(page) {
  const modulePromises = [];
  if (page === "admin" || page === "search") {
    const pageScript = document.createElement("script");
    pageScript.src = page === "admin" ? "/admin.js?v=1" : "/search.js?v=1";
    pageScript.async = true;
    modulePromises.push(new Promise((resolve, reject) => {
      pageScript.addEventListener("load", resolve, { once: true });
      pageScript.addEventListener("error", () => reject(new Error(page === "admin" ? "Не удалось загрузить административный модуль." : "Не удалось загрузить поисковый модуль.")), { once: true });
    }));
    document.head.append(pageScript);
  }
  if (page === "home" || page === "photographers" || page === "photographers-create") {
    const photographerStyles = document.createElement("link");
    photographerStyles.rel = "stylesheet";
    photographerStyles.href = "/photographers-theme.css?v=1";
    document.head.append(photographerStyles);
  }
  if (page !== "games") return Promise.all(modulePromises);
  const path = location.pathname;
  if (/^\/games\/dnd(?:\/play)?\/?$/.test(path)) {
    const theme = document.createElement("link");
    theme.rel = "stylesheet";
    theme.href = "/dnd-theme.css?v=9";
    document.head.append(theme);
  }
  if (/^\/games\/chess(?:\/play)?\/?$/.test(path)) {
    const chessStyles = document.createElement("link");
    chessStyles.rel = "stylesheet";
    chessStyles.href = "/chess-theme.css?v=1";
    document.head.append(chessStyles);
    const chess = document.createElement("script");
    chess.src = "/chess.js?v=13";
    chess.async = true;
    window.__biblioChessLoadPromise = new Promise((resolve, reject) => {
      chess.addEventListener("load", resolve, { once: true });
      chess.addEventListener("error", () => reject(new Error("Не удалось загрузить шахматный модуль.")), { once: true });
    });
    document.head.append(chess);
  }
  return Promise.all(modulePromises);
}

function loadInitialPublicPageData(pagePath, pageNeedsBooks) {
  if (pagePath === "/") {
    return Promise.all([
      refreshPhotographerFeed(),
      refreshPublishedBooks(),
      refreshPublishedAuthors(),
    ]);
  }

  const requests = [];
  if (pageNeedsBooks) requests.push(refreshPublishedBooks());
  if (pagePath === "/authors") requests.push(refreshPublishedAuthors());
  return Promise.all(requests);
}

async function initialize() {
  const pagePath = location.pathname.replace(/\/+$/, "") || "/";
  const pageNeedsBooks = ["/", "/catalog", "/authors", "/library"].includes(pagePath);
  if (pagePath === "/") loadRegisteredAccountCount();
  resetBookForm();
  readAppearance();
  searchInput.value = new URLSearchParams(location.search).get("q") || "";
  document.querySelector("#favorite-button").setAttribute("aria-pressed", String(favoritesOnly));
  applyPageLayout();
  const pageAssetsPromise = loadPageSpecificAssets(document.body.dataset.page || "games");
  const publicPageDataPromise = loadInitialPublicPageData(pagePath, pageNeedsBooks);
  updateFavoriteButtons();
  try {
    const [result] = await Promise.all([
      pageAssetsPromise,
      api("/api/me"),
      publicPageDataPromise,
    ]);
    currentUser = result.user;
    if (currentUser) {
      document.body.classList.remove("auth-locked");
    } else {
      document.body.classList.add("auth-locked");
      setAuthMode("login");
      if (!authDialog.open) openDialog("auth-dialog");
    }
    updateAccountUI();
    const adminNavLink = document.querySelector("#admin-panel-link");
    if (adminNavLink) {
      adminNavLink.hidden = true;
      if (currentUser) {
        // Permission lookup must not block initial page content.
        api("/api/admin/me").then(() => {
          adminNavLink.hidden = false;
        }).catch(() => {
          adminNavLink.hidden = true;
        });
      }
    }
    if (pagePath === "/admin") {
      if (currentUser) {
        try { await loadAdminPage(); }
        catch (adminError) { showAdminAccessDenied(adminError.message); }
      } else {
        showAdminAccessDenied("Войди в аккаунт владельца сайта, чтобы открыть панель администратора.");
      }
    }
    if (pagePath === "/photographers") {
      await Promise.all([refreshPhotographers(), refreshPhotographerFeed()]);
      const profileHash = location.hash.match(/^#photographer\/(\d+)$/);
      if (profileHash) await openPhotographer(Number(profileHash[1]));
    }
    if (pagePath === "/photographers/create") {
      if (currentUser) await loadPhotographerUploadWorkspace();
      else openDialog("auth-dialog");
    }
    if (currentUser && pageNeedsBooks) {
      await loadUserLibraryForPage(pagePath);
    }
    if (pagePath === "/club") await loadClubPage();
    if (pagePath === "/achievements") await loadAchievements();
    if (pagePath === "/games") await refreshGameCatalog();
    const gamePageMatch = location.pathname.match(/^\/games\/([a-z0-9-]+)(?:\/play)?\/?$/);
    if (gamePageMatch) await openCatalogGame(decodeURIComponent(gamePageMatch[1]));
    if (currentUser && pagePath === "/library") await refreshMyBooks();
    if (pagePath === "/messages") {
      await loadMessagesPage();
      const targetUser = Number(new URLSearchParams(location.search).get("user") || 0);
      if (targetUser > 0 && targetUser !== Number(currentUser?.id)) {
        const found = await api("/api/users/" + targetUser).catch(() => null);
        if (found?.user) await openMessageThread(targetUser, found.user);
      }
      if (currentUser) startMessagePolling();
    }
    if (pagePath === "/community") {
      await Promise.all([
        renderCommunityPeople(),
        renderCommunityFeed(),
        renderCommunityNotifications(),
      ]);
    }
    if (/^\/users\/\d+$/.test(location.pathname)) await renderPublicProfile();
    const readerRoute = location.hash.match(/^#read\/([^/]+)$/);
    const bookRoute = location.hash.match(/^#book\/([^/]+)$/);
    if (readerRoute) {
      await openBookById(decodeURIComponent(readerRoute[1]));
    } else if (bookRoute) {
      await showBookDetails(decodeURIComponent(bookRoute[1]), false);
    }
  } catch (error) {
    showToast("Не удалось связаться с сервером. Запусти сайт командой python3 server.py.");
    applyPageLayout();
    renderReadingLibrary();
  }
}


let activeReportTarget = { target_type: "site", target_id: 0, label: "сайте Biblio" };
function openTargetReport(targetType, targetId, label, targetUser = null) {
  if(!currentUser){openDialog("auth-dialog");return;}
  window.clearTimeout(reportUserSearchTimer);
  reportUserSearchRequest += 1;
  activeReportTarget={target_type:targetType,target_id:Number(targetId)||0,label:label||"объекте"};
  const context=document.querySelector("#report-context");
  const heading=document.querySelector("#report-dialog-title");
  if(context)context.textContent="Жалоба на: "+activeReportTarget.label+". Опиши проблему — сообщение попадёт в очередь модерации.";
  if(heading)heading.textContent="Пожаловаться";
  const form=document.querySelector("#report-form");form.reset();
  const userSearch=document.querySelector("#report-user-search");
  const userSelect=document.querySelector("#report-user-select");
  const userResults=document.querySelector("#report-user-results");
  const userSelected=document.querySelector("#report-user-selected");
  const userHint=document.querySelector("#report-user-hint");
  const clearSearch=document.querySelector("#report-user-clear-search");
  if(userSearch){userSearch.value="";userSearch.setAttribute("aria-expanded","false");userSearch.setAttribute("aria-busy","false");}
  if(userSelect)userSelect.replaceChildren(new Option("Не выбирать пользователя",""));
  if(userResults){userResults.replaceChildren();userResults.hidden=true;userSearch?.setAttribute("aria-expanded","false");}
  if(userSelected){userSelected.replaceChildren();userSelected.hidden=true;}
  if(clearSearch)clearSearch.hidden=true;
  if(userHint)userHint.textContent="Начни вводить имя — покажем подходящие аккаунты.";
  if(targetType==="user"&&Number(targetId)>0){
    selectReportUser(targetUser || {id:Number(targetId),display_name:"Пользователь #"+targetId,avatar_url:""});
  }
  const message=document.querySelector("#report-message");if(message)message.textContent="";
  openDialog("report-dialog");
}

const reportUserSearch=document.querySelector("#report-user-search");
const reportUserSelect=document.querySelector("#report-user-select");
const reportUserResults=document.querySelector("#report-user-results");
const reportUserSelected=document.querySelector("#report-user-selected");
const reportUserHint=document.querySelector("#report-user-hint");
const reportUserClearSearch=document.querySelector("#report-user-clear-search");
let reportUserSearchTimer=0;
let reportUserSearchRequest=0;
function reportUserAvatar(person){
  const avatar=document.createElement("span");
  avatar.className="report-user-avatar";
  const fallback=(person.display_name||"B").trim().charAt(0).toLocaleUpperCase("ru")||"B";
  if(person.avatar_url){
    const image=document.createElement("img");
    image.src=person.avatar_url;image.alt="";image.loading="lazy"; image.decoding = "async";
    image.addEventListener("error",()=>{avatar.replaceChildren();avatar.textContent=fallback;},{once:true});
    avatar.append(image);
  }else avatar.textContent=fallback;
  return avatar;
}
function selectReportUser(person){
  if(!reportUserSelect||!person)return;
  reportUserSelect.replaceChildren(new Option(person.display_name||("Пользователь #"+person.id),String(person.id),true,true));
  if(reportUserSelected){
    reportUserSelected.replaceChildren();
    reportUserSelected.append(reportUserAvatar(person));
    const name=document.createElement("span");name.className="report-user-selected-name";
    const title=document.createElement("strong");title.textContent=person.display_name||("Пользователь #"+person.id);
    const id=document.createElement("small");id.textContent="Пользователь выбран";
    name.append(title,id);
    const remove=document.createElement("button");remove.type="button";remove.className="report-user-remove";remove.textContent="Изменить";remove.setAttribute("aria-label","Изменить выбранного пользователя");
    remove.addEventListener("click",()=>{
      reportUserSelect.replaceChildren(new Option("Не выбирать пользователя",""));
      reportUserSelected.hidden=true;reportUserSelected.replaceChildren();
      if(reportUserSearch){reportUserSearch.value="";reportUserSearch.focus();}
      if(reportUserHint)reportUserHint.textContent="Теперь найди нужного пользователя по имени.";
      reportUserResults?.replaceChildren();if(reportUserResults)reportUserResults.hidden=true;
      reportUserSearch?.setAttribute("aria-expanded","false");
    });
    reportUserSelected.append(name,remove);reportUserSelected.hidden=false;
  }
  if(reportUserSearch){reportUserSearch.value="";reportUserSearch.setAttribute("aria-busy","false");}
  if(reportUserResults){reportUserResults.replaceChildren();reportUserResults.hidden=true;}
  reportUserSearch?.setAttribute("aria-expanded","false");
  if(reportUserClearSearch)reportUserClearSearch.hidden=true;
  if(reportUserHint)reportUserHint.textContent="Пользователь выбран. Можно отправить жалобу.";
}
function renderReportUserResults(people){
  if(!reportUserResults)return;
  reportUserResults.replaceChildren();
  const selectable=people.filter(person=>!person.is_self);
  if(!selectable.length){
    const empty=document.createElement("p");empty.className="report-user-empty";empty.textContent=people.length?"Нельзя выбрать собственный аккаунт.":"Ничего не найдено. Проверь имя или попробуй другой вариант.";
    reportUserResults.append(empty);
  }else selectable.forEach(person=>{
    const option=document.createElement("button");option.type="button";option.className="report-user-option";option.setAttribute("role","option");
    option.append(reportUserAvatar(person));
    const name=document.createElement("span");name.className="report-user-option-name";
    const title=document.createElement("strong");title.textContent=person.display_name||("Пользователь #"+person.id);
    const sub=document.createElement("small");sub.textContent="Выбрать этого пользователя";
    name.append(title,sub);option.append(name);
    option.addEventListener("click",()=>selectReportUser(person));
    reportUserResults.append(option);
  });
  reportUserResults.hidden=false;
  reportUserSearch?.setAttribute("aria-expanded","true");
}
reportUserSearch?.addEventListener("input",()=>{
  const term=reportUserSearch.value.trim();
  if(reportUserSelect?.value){reportUserSelect.replaceChildren(new Option("Не выбирать пользователя",""));if(reportUserSelected){reportUserSelected.hidden=true;reportUserSelected.replaceChildren();}}
  if(reportUserClearSearch)reportUserClearSearch.hidden=!term;
  window.clearTimeout(reportUserSearchTimer);
  const request=++reportUserSearchRequest;
  if(reportUserResults){reportUserResults.replaceChildren();reportUserResults.hidden=true;}
  reportUserSearch.setAttribute("aria-expanded","false");
  reportUserSearch.setAttribute("aria-busy",String(Boolean(term)));
  if(!term){
    if(reportUserHint)reportUserHint.textContent="Начни вводить имя — покажем подходящие аккаунты.";
    return;
  }
  if(reportUserHint)reportUserHint.textContent="Ищем пользователей…";
  reportUserSearchTimer=window.setTimeout(async()=>{
    try{
      const result=await api("/api/users?limit=30&q="+encodeURIComponent(term));
      if(request!==reportUserSearchRequest||reportUserSearch.value.trim()!==term)return;
      const people=result.users||[];
      const selectable=people.filter(person=>!person.is_self);
      renderReportUserResults(people);
      reportUserSearch.setAttribute("aria-busy","false");
      if(reportUserHint)reportUserHint.textContent=selectable.length?"Найдено: "+selectable.length+". Нажми на нужный аккаунт.":people.length?"Нельзя выбрать собственный аккаунт.":"По этому запросу никого не нашли.";
    }catch(error){
      if(request!==reportUserSearchRequest)return;
      reportUserSearch.setAttribute("aria-busy","false");
      if(reportUserHint)reportUserHint.textContent=error.message||"Не удалось загрузить пользователей. Попробуй ещё раз.";
      if(reportUserResults){reportUserResults.replaceChildren();reportUserResults.hidden=true;}
      reportUserSearch.setAttribute("aria-expanded","false");
    }
  },250);
});
reportUserClearSearch?.addEventListener("click",()=>{
  if(reportUserSearch){reportUserSearch.value="";reportUserSearch.dispatchEvent(new Event("input"));reportUserSearch.focus();}
});
document.querySelector("#report-dialog")?.addEventListener("close",()=>{
  window.clearTimeout(reportUserSearchTimer);
  reportUserSearchRequest += 1;
  if(reportUserResults){reportUserResults.replaceChildren();reportUserResults.hidden=true;}
  reportUserSearch?.setAttribute("aria-expanded","false");
  reportUserSearch?.setAttribute("aria-busy","false");
});
document.addEventListener("click",event=>{
  if(!event.target.closest(".report-user-picker")&&reportUserResults&&!reportUserResults.hidden){
    reportUserResults.hidden=true;reportUserSearch?.setAttribute("aria-expanded","false");
  }
});
document.querySelector("#report-site-button")?.addEventListener("click",()=>{
  openTargetReport("site",0,"сайте Biblio");
});
document.querySelector("#report-form")?.addEventListener("submit",async event=>{
  event.preventDefault();const form=event.currentTarget,message=document.querySelector("#report-message"),button=form.querySelector('button[type="submit"]');
  button.disabled=true;message.textContent="Отправляем…";
  try{
    const data=Object.fromEntries(new FormData(form));
    const selectedUser=document.querySelector("#report-user-select")?.value;
    const target=selectedUser?{target_type:"user",target_id:Number(selectedUser)}:activeReportTarget;
    await api("/api/reports",{method:"POST",body:JSON.stringify({...data,...target})});
    message.textContent="Жалоба отправлена. Спасибо за обратную связь.";form.reset();
    window.setTimeout(()=>closeDialog(document.querySelector("#report-dialog")),1200);
  }catch(error){message.textContent=error.message;}
  finally{button.disabled=false;}
});

initialize();

const clubTopicForm = document.querySelector("#club-topic-form");
clubTopicForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = clubTopicForm.querySelector('button[type="submit"]');
  const message = document.querySelector("#club-topic-message");
  submit.disabled = true;
  message.textContent = "";
  try {
    const payload = {
      title: clubTopicForm.querySelector('[name="title"]').value,
      body: clubTopicForm.querySelector('[name="body"]').value,
      category: clubTopicForm.querySelector('[name="category"]').value,
    };
    const result = await api("/api/club/topics", { method: "POST", body: JSON.stringify(payload) });
    clubTopicForm.reset();
    await loadClubTopics();
    await openClubTopic(result.topic.id);
    message.textContent = "Тема создана.";
  } catch (error) {
    message.textContent = error.message || "Не удалось создать тему.";
  } finally {
    submit.disabled = false;
  }
});

const clubMessageForm = document.querySelector("#club-message-form");
clubMessageForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedClubTopicId) return;
  const submit = clubMessageForm.querySelector('button[type="submit"]');
  const status = document.querySelector("#club-message-status");
  submit.disabled = true;
  status.textContent = "";
  try {
    const body = clubMessageForm.querySelector('[name="body"]').value;
    await api("/api/club/topics/" + selectedClubTopicId + "/messages", {
      method: "POST", body: JSON.stringify({ body }),
    });
    clubMessageForm.reset();
    await Promise.all([loadClubTopics(), openClubTopic(selectedClubTopicId)]);
    status.textContent = "Ответ опубликован.";
    if (location.pathname === "/community") await renderCommunityNotifications();
  } catch (error) {
    status.textContent = error.message || "Не удалось отправить ответ.";
  } finally {
    submit.disabled = false;
  }
});

document.querySelector("#club-back-to-topics")?.addEventListener("click", () => {
  document.querySelector("#club-discussion-panel").hidden = true;
  selectedClubTopicId = null;
});

const messagesUserSearch = document.querySelector("#messages-user-search");
if (messagesUserSearch) messagesUserSearch.addEventListener("input", () => { window.clearTimeout(messageSearchTimer); messageSearchTimer = window.setTimeout(() => searchMessageUsers(messagesUserSearch.value), 240); });
document.querySelector("#messages-refresh")?.addEventListener("click", async () => { await loadMessagesPage(); if (activeMessageUserId) await openMessageThread(activeMessageUserId); });

const communitySearch = document.querySelector("#community-search");
if (communitySearch) {
  let communitySearchTimer = 0;
  communitySearch.addEventListener("input", () => {
    window.clearTimeout(communitySearchTimer);
    communitySearchTimer = window.setTimeout(() => {
      renderCommunityPeople(communitySearch.value.trim());
    }, 220);
  });
}
document.querySelector("#community-load-more")?.addEventListener("click", () => {
  renderCommunityPeople(communitySearch?.value.trim() || communityPeopleSearchTerm, true);
});
