/* Dedicated cross-platform search page: books, people and published photos. */
(() => {
  const form = document.querySelector("#global-search-form");
  const input = document.querySelector("#global-search-input");
  const results = document.querySelector("#global-search-results");
  const status = document.querySelector("#global-search-status");
  if (!form || !input || !results || !status) return;
  let selectedType = "all";
  let timer = 0;
  let sequence = 0;
  let lastQuery = "";

  function setStatus(message) { status.textContent = message; }
  function setEmpty(message) {
    results.replaceChildren(createElement("p", "global-search-empty", message));
  }
  function updateFilters(type) {
    selectedType = type;
    document.querySelectorAll("[data-search-type]").forEach((button) => {
      const active = button.dataset.searchType === type;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    if (lastQuery) runSearch(lastQuery);
  }

  function bookCard(book) {
    const card = createElement("button", "global-search-result global-search-result--book");
    card.type = "button";
    const cover = createElement("span", "global-search-result__cover", "✦");
    const body = createElement("span", "global-search-result__body");
    body.append(createElement("strong", "", book.title || "Без названия"));
    body.append(createElement("small", "", book.author || "Автор не указан"));
    card.append(cover, body);
    card.addEventListener("click", async () => {
      try {
        await showBookDetails(book.id);
        openDialog("book-details-dialog");
      } catch (error) { showToast(error.message || "Не удалось открыть книгу"); }
    });
    return card;
  }

  function userCard(person) {
    const card = createElement("a", "global-search-result global-search-result--user");
    card.href = "/users/" + encodeURIComponent(person.id);
    const avatar = createElement("span", "global-search-result__avatar", (person.display_name || "B").trim().slice(0,1).toLocaleUpperCase("ru"));
    if (person.avatar_url) {
      const image = document.createElement("img");
      image.src = person.avatar_url; image.alt = ""; image.loading = "lazy"; image.decoding = "async";
      image.addEventListener("error", () => image.remove(), { once: true });
      avatar.replaceChildren(image);
    }
    const body = createElement("span", "global-search-result__body");
    body.append(createElement("strong", "", person.display_name || "Пользователь"));
    body.append(createElement("small", "", person.bio || "Участник Biblio"));
    card.append(avatar, body);
    return card;
  }

  function photoCard(photo) {
    const card = createElement("a", "global-search-result global-search-result--photo");
    card.href = "/photographers#photographer/" + encodeURIComponent(photo.user_id);
    const image = document.createElement("img");
    image.src = photo.thumbnail_url || photo.image_url;
    image.alt = photo.title || "Фотография";
    image.loading = "lazy";
    image.decoding = "async";
    const body = createElement("span", "global-search-result__body");
    body.append(createElement("strong", "", photo.title || "Без названия"));
    body.append(createElement("small", "", (photo.display_name || "Фотограф") + (photo.category ? " · " + photo.category : "")));
    card.append(image, body);
    return card;
  }

  async function runSearch(query = input.value.trim()) {
    lastQuery = query.trim();
    const current = ++sequence;
    if (!lastQuery) {
      setStatus("Введи запрос и выбери, где искать.");
      setEmpty("Начни с названия книги, имени пользователя или названия фотографии.");
      return;
    }
    if (lastQuery.length < 2) {
      setStatus("Запрос слишком короткий.");
      setEmpty("Введи хотя бы 2 символа.");
      return;
    }
    setStatus("Ищем совпадения…");
    results.replaceChildren();
    const types = selectedType === "all" ? ["books","users","photos"] : [selectedType];
    const tasks = types.map(async (type) => {
      if (type === "books") {
        const data = await api("/api/books?limit=12&q=" + encodeURIComponent(lastQuery));
        return { type, items: data.books || [], total: data.total || 0 };
      }
      if (type === "users") {
        const data = await api("/api/users?limit=12&q=" + encodeURIComponent(lastQuery));
        return { type, items: data.users || [], total: data.total || 0 };
      }
      const data = await api("/api/photographers/feed?limit=24&q=" + encodeURIComponent(lastQuery));
      return { type, items: data.photos || [], total: data.total || (data.photos || []).length };
    });
    const settled = await Promise.allSettled(tasks);
    if (current !== sequence) return;
    let shown = 0;
    let total = 0;
    const labels = { books: "Книги", users: "Пользователи", photos: "Фотографии" };
    settled.forEach((result) => {
      if (result.status !== "fulfilled") return;
      const group = result.value;
      total += Number(group.total) || group.items.length;
      if (!group.items.length) return;
      const section = createElement("section", "global-search-group");
      const heading = createElement("div", "global-search-group__heading");
      heading.append(createElement("h2", "", labels[group.type]));
      heading.append(createElement("span", "", String(group.total || group.items.length)));
      section.append(heading);
      const grid = createElement("div", "global-search-group__grid");
      group.items.forEach((item) => {
        grid.append(group.type === "books" ? bookCard(item) : group.type === "users" ? userCard(item) : photoCard(item));
        shown += 1;
      });
      section.append(grid);
      results.append(section);
    });
    const errors = settled.filter((result) => result.status === "rejected");
    if (!shown) setEmpty(errors.length ? "Не удалось загрузить часть результатов. Попробуй ещё раз." : "Ничего не найдено. Попробуй изменить запрос или фильтр.");
    setStatus(shown ? "Найдено результатов: " + total : "По запросу «" + lastQuery + "» ничего не найдено.");
  }

  form.addEventListener("submit", (event) => { event.preventDefault(); window.clearTimeout(timer); runSearch(); });
  input.addEventListener("input", () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => runSearch(), 320);
  });
  document.querySelectorAll("[data-search-type]").forEach((button) => {
    button.addEventListener("click", () => updateFilters(button.dataset.searchType));
  });
  const params = new URLSearchParams(location.search);
  if (params.get("q")) { input.value = params.get("q"); runSearch(); }
})();
