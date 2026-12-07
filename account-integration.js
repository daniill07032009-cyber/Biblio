(() => {
  "use strict";
  let currentUser = null;
  let accountReady = false;
  let stateSyncTimer = 0;
  let serverAchievements = [];
  let serverGames = [];
  let serverLibrary = new Map();
  let pendingVerifyEmail = "";
  const pendingLocalBooks = (S.publishedBooks || []).slice();
  const pendingLocalPhotos = (S.photos || []).filter(photo => photo.own && typeof photo.img === "string" && photo.img.startsWith("data:image/"));

  async function biblioApi(path, options = {}) {
    const response = await fetch(path, {
      credentials: "same-origin",
      ...options,
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {})
      }
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || "Не удалось выполнить запрос.");
    return result;
  }

  const jsonBody = value => JSON.stringify(value);
  const escText = value => String(value ?? "").replace(/[&<>"']/g, c => ({
    "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"
  }[c]));

  function gameProgressSnapshot() {
    return {
      xp: Number(S.xp || 0),
      character: S.chr || null,
      rooms: Array.isArray(S.rooms) ? S.rooms : [],
      dnd: S.gs || {},
      bunker: S.bn || null,
      chess: { board: S.cb || null, white: S.cw || 0, selected: S.sel ?? null }
    };
  }

  async function syncPlatformState() {
    if (!currentUser || !accountReady) return;
    const payload = {
      game_progress: gameProgressSnapshot(),
      achievement_ids: Array.isArray(S.ach) ? S.ach.filter(Number.isInteger) : [],
      reading_progress: S.prog || {},
      bookmarks: S.bm || {},
      library_ids: S.lib || [],
      favorite_ids: S.fav || [],
      following_ids: S.follow || []
    };
    try {
      await biblioApi("/api/platform/state", { method: "PUT", body: jsonBody(payload) });
    } catch (error) {
      console.warn("Biblio progress sync:", error.message);
    }
  }

  window.schedulePlatformSync = function () {
    if (!currentUser || !accountReady) return;
    clearTimeout(stateSyncTimer);
    stateSyncTimer = setTimeout(syncPlatformState, 500);
  };

  function mapBook(book) {
    return {
      id: Number(book.id),
      t: book.title,
      a: 0,
      authorName: book.author || "Автор Biblio",
      g: book.genre || "Другое",
      d: book.description || "",
      pages: Array.isArray(book.chapters) ? book.chapters.map(ch => ch.content || "") : [],
      chapters: book.chapters || [],
      own: !!currentUser && Number(book.owner_id) === Number(currentUser.id),
      status: book.status || "published",
      page_count: book.page_count || 0,
      rating: Number(book.rating || 0),
      rating_count: Number(book.rating_count || 0),
      user_rating: Number(book.user_rating || 0),
      cover: book.cover_url || ""
    };
  }

  function mapPhoto(photo) {
    return {
      id: photo.id,
      t: photo.title || "Фотография",
      a: 0,
      authorName: photo.display_name || currentUser?.display_name || "Участник Biblio",
      d: photo.description || "",
      c: photo.category || "Другое",
      likes: Number(photo.like_count || 0),
      cm: [],
      h: 190,
      img: photo.image_url || photo.thumbnail_url || "",
      user_id: Number(photo.user_id),
      is_liked: !!photo.is_liked,
      is_favorite: !!photo.is_favorite,
      favorite_count: Number(photo.favorite_count || 0),
      own: !!currentUser && Number(photo.user_id) === Number(currentUser.id),
      publishedAt: photo.created_at || ""
    };
  }

  async function loadPublicContent() {
    const results = await Promise.allSettled([
      biblioApi("/api/books?limit=50&sort=newest"),
      biblioApi("/api/photographers/feed?limit=60")
    ]);
    if (results[0].status === "fulfilled") {
      const remoteBooks = results[0].value.books || [];
      BOOKS = remoteBooks.map(mapBook);
    }
    if (results[1].status === "fulfilled") {
      S.photos = (results[1].value.photos || []).map(mapPhoto);
    }
  }

  async function migrateLocalUploads() {
    const marker = "biblio-migrated-" + currentUser.id;
    if (localStorage.getItem(marker) === "1") return;
    const itemKey = "biblio-migration-items-" + currentUser.id;
    let completed = new Set();
    try { completed = new Set(JSON.parse(localStorage.getItem(itemKey) || "[]")); } catch (_) {}
    const fingerprint = (kind, value) => {
      const source = kind + "|" + value;
      let hash = 2166136261;
      for (let i = 0; i < source.length; i++) {
        hash ^= source.charCodeAt(i);
        hash = Math.imul(hash, 16777619);
      }
      return kind + ":" + (hash >>> 0).toString(36) + ":" + source.length;
    };
    const localBooks = pendingLocalBooks.filter(book => Array.isArray(book.pages) && book.pages.join("").trim().length >= 80);
    const localPhotos = pendingLocalPhotos;
    let migrated = 0;
    let failed = 0;
    for (const book of localBooks) {
      const content = book.pages.join("\n\n").trim();
      const key = fingerprint("book", [book.t, book.g, content].join("|"));
      if (completed.has(key)) continue;
      try {
        await biblioApi("/api/books", {
          method: "POST",
          body: jsonBody({
            title: book.t || "Без названия",
            author: currentUser.display_name,
            genre: book.g || "Другое",
            age_rating: "12+",
            description: book.d || "",
            cover_data: book.cover || "",
            language: "Русский",
            tags: [],
            status: "published",
            chapters
          })
        });
        completed.add(key);
        localStorage.setItem(itemKey, JSON.stringify([...completed]));
        migrated++;
      } catch (error) {
        failed++;
        console.warn("Не удалось перенести книгу:", error.message);
      }
    }
    for (const photo of localPhotos) {
      const key = fingerprint("photo", [photo.t, photo.c, photo.img].join("|"));
      if (completed.has(key)) continue;
      if (photo.img.length > 560000) {
        failed++;
        console.warn("Фото не перенесено: превышен лимит размера.");
        continue;
      }
      try {
        await biblioApi("/api/photographers/photos", {
          method: "POST",
          body: jsonBody({
            title: photo.t || "Фотография",
            description: photo.d || "",
            category: photo.c || "Другое",
            tags: [],
            image_data: photo.img
          })
        });
        completed.add(key);
        localStorage.setItem(itemKey, JSON.stringify([...completed]));
        migrated++;
      } catch (error) {
        failed++;
        console.warn("Не удалось перенести фото:", error.message);
      }
    }
    if (failed === 0) {
      localStorage.setItem(marker, "1");
      localStorage.removeItem(itemKey);
      pendingLocalBooks.length = 0;
      pendingLocalPhotos.length = 0;
    }
    if (migrated) toast("Перенесено в аккаунт Biblio: " + migrated);
    if (failed) toast("Не удалось перенести часть материалов (" + failed + "). Повторим при следующем входе.");
  }

  async function loadAccountData() {
    if (!currentUser) return;
    accountReady = false;
    await loadPublicContent();
    const results = await Promise.allSettled([
      biblioApi("/api/my/books"),
      biblioApi("/api/photographers/me"),
      biblioApi("/api/library"),
      biblioApi("/api/platform/state"),
      biblioApi("/api/achievements"),
      biblioApi("/api/my/games"),
      biblioApi("/api/users/" + encodeURIComponent(currentUser.id) + "/following?limit=50")
    ]);
    if (results[0].status === "fulfilled") {
      S.publishedBooks = (results[0].value.books || []).map(mapBook);
      for (const book of S.publishedBooks) {
        if (book.status !== "published") continue;
        const index = BOOKS.findIndex(item => Number(item.id) === Number(book.id));
        if (index >= 0) BOOKS[index] = book;
        else BOOKS.unshift(book);
      }
    }
    if (results[1].status === "fulfilled") {
      const ownPhotos = (results[1].value.photos || []).map(mapPhoto);
      const ownIds = new Set(ownPhotos.map(photo => String(photo.id)));
      S.photos = S.photos.filter(photo => !photo.own && !ownIds.has(String(photo.id))).concat(ownPhotos);
    }
    if (results[2].status === "fulfilled") {
      const items = results[2].value.items || [];
      serverLibrary = new Map(items.map(item => [Number(item.book_id), item]));
      S.lib = items.filter(item => item.status !== "none").map(item => Number(item.book_id));
      S.fav = items.filter(item => item.is_favorite).map(item => Number(item.book_id));
      S.prog = Object.fromEntries(items.filter(item => item.status === "reading" || item.status === "completed").map(item => [item.book_id, Number(item.chapter || 0)]));
    }
    if (results[3].status === "fulfilled") {
      const state = results[3].value.state || {};
      // The dedicated /api/library collection is canonical for saved books,
      // favorites and reading progress. platform_user_state only owns bookmarks
      // and cross-module game/account progress.
      if (state.bookmarks && Object.keys(state.bookmarks).length) S.bm = state.bookmarks;
      if (Array.isArray(state.following_ids) && state.following_ids.length) S.follow = state.following_ids;
      if (Array.isArray(state.achievement_ids)) S.ach = state.achievement_ids;
      const game = state.game_progress || {};
      if (Number.isFinite(Number(game.xp))) S.xp = Number(game.xp);
      if (game.character) S.chr = game.character;
      if (Array.isArray(game.rooms)) S.rooms = game.rooms;
      if (game.dnd) S.gs = game.dnd;
      if (game.bunker) S.bn = game.bunker;
      if (game.chess) {
        if (game.chess.board) S.cb = game.chess.board;
        S.cw = game.chess.white || 0;
        S.sel = game.chess.selected ?? null;
      }
    }
    if (results[4].status === "fulfilled") {
      serverAchievements = results[4].value.achievements || [];
    }
    if (results[5].status === "fulfilled") {
      serverGames = results[5].value.games || [];
    }
    if (results[6].status === "fulfilled") {
      S.follow = (results[6].value.users || []).map(item => Number(item.id)).filter(Number.isFinite);
    }
    await migrateLocalUploads();
    await loadPublicContent();
    accountReady = true;
    save();
    render();
  }

  function openAuth(mode = "login") {
    const register = mode === "register";
    $("#mb").innerHTML =
      '<button class="x" data-close aria-label="Закрыть">×</button>' +
      '<h2>' + (register ? "Создать аккаунт Biblio" : "Войти в Biblio") + '</h2>' +
      '<p class="mu">Аккаунт сохранит ваши публикации, профиль, достижения и игровой прогресс.</p>' +
      '<div class="tabs"><button type="button" data-auth-mode="login" class="' + (!register ? "on" : "") + '">Войти</button><button type="button" data-auth-mode="register" class="' + (register ? "on" : "") + '">Регистрация</button></div>' +
      '<form id="biblio-auth-form">' +
      (register ? '<label>Имя пользователя<input name="display_name" maxlength="60" required autocomplete="nickname" placeholder="Как вас будут видеть"></label>' : '') +
      '<label>Электронная почта<input name="email" type="email" required autocomplete="email" placeholder="name@example.com"></label>' +
      '<label>Пароль<input name="password" type="password" minlength="8" maxlength="256" required autocomplete="' + (register ? "new-password" : "current-password") + '" placeholder="Не менее 8 символов"></label>' +
      '<div class="row"><button class="btn" type="submit">' + (register ? "Зарегистрироваться" : "Войти") + '</button><button class="btn o" type="button" data-close>Отмена</button></div></form>' +
      '<p class="mu">Пароль хранится в виде защищённого хеша. Сессия работает через защищённую cookie.</p>';
    $("#modal").classList.add("on");
    document.body.style.overflow = "hidden";
  }

  function showVerification(email) {
    pendingVerifyEmail = email;
    $("#mb").innerHTML =
      '<button class="x" data-close>×</button><h2>Подтверждение почты</h2>' +
      '<p class="mu">Мы отправили шестизначный код на ' + escText(email) + '.</p>' +
      '<form id="biblio-verify-form"><label>Код подтверждения<input name="code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required placeholder="000000"></label>' +
      '<div class="row"><button class="btn" type="submit">Подтвердить и войти</button></div></form>';
  }

  async function finishLogin(user) {
    currentUser = user;
    S.admin = String(user.email || "").trim().toLowerCase() === "daniill07032009@gmail.com";
    S.me = user.display_name || "Участник";
    S.bio = user.bio || "";
    await loadAccountData();
    installPrivateViews();
    await loadCommunityUsers();
    await loadCommunityFeed();
    await loadNotificationBadge();
    toast("Вы вошли в Biblio");
  }

  async function logout() {
    try { await biblioApi("/api/logout", { method: "POST", body: "{}" }); } catch (_) {}
    currentUser = null;
    S.admin = false;
    accountReady = false;
    serverAchievements = [];
    serverGames = [];
    S.me = "Гость";
    S.bio = "";
    S.lib = []; S.fav = []; S.bm = {}; S.prog = {}; S.follow = []; S.ach = [];
    S.xp = 0; S.chr = null; S.rooms = []; S.gs = {}; S.bn = null; S.cb = null; S.cw = 0; S.sel = null;
    S.publishedBooks = [];
    await loadPublicContent();
    installPrivateViews();
    activeMessagePeerId = null;
    communityFeedItems = [];
    await loadCommunityUsers();
    installCommunityFeedView();
    updateNotificationBadge(0);
    render();
    toast("Вы вышли из аккаунта");
  }

  IC.profile = "👤";
  VIEWS.push(["profile", "Профиль"]);
  V.profile = () => {
    if (!currentUser) return '<h1>Профиль</h1><div class="card"><p>Войдите или зарегистрируйтесь, чтобы открыть личный кабинет Biblio.</p><button class="btn" data-auth-open="login">Войти / Регистрация</button></div>';
    const avatar = currentUser.avatar_url
      ? '<img src="' + currentUser.avatar_url + '" alt="" style="width:92px;height:92px;object-fit:cover;border-radius:50%">'
      : '<div class="ava" style="width:92px;height:92px;margin:0">' + escText((currentUser.display_name || "B").slice(0,1).toUpperCase()) + '</div>';
    const points = serverAchievements.reduce((sum, item) => sum + (item.unlocked ? Number(item.points || 0) : 0), 0);
    const progress = S.xp || 0;
    return '<h1>Мой профиль</h1><p class="sub">Личный кабинет Biblio</p>' +
      '<div class="card" style="display:flex;gap:18px;align-items:center;flex-wrap:wrap;cursor:default">' + avatar +
      '<div style="flex:1;min-width:220px"><h2 style="margin:0">' + escText(currentUser.display_name) + '</h2><div class="mu">' + escText(currentUser.email) + '</div><p>' + escText(currentUser.bio || "Добавьте короткое описание в настройках.") + '</p></div>' +
      '<button class="btn" data-go="settings">Настроить профиль</button><button class="btn o" data-logout>Выйти</button></div>' +
      '<div class="stats" style="margin-top:14px"><div class="stat"><b>' + S.publishedBooks.length + '</b>ваших книг</div><div class="stat"><b>' + S.photos.filter(p => p.own).length + '</b>ваших фото</div><div class="stat"><b>' + serverAchievements.filter(a => a.unlocked).length + '</b>достижений</div><div class="stat"><b>' + serverGames.length + '</b>игровых комнат</div></div>' +
      '<h2>Игровой прогресс</h2><div class="grid"><div class="card"><b>Dungeons & Dragons</b><p class="mu">Опыт: ' + progress + ' XP · комнат: ' + (S.rooms || []).length + ' · ' + (S.chr ? "Персонаж: " + escText(S.chr.nick || "Герой") : "Персонаж ещё не создан") + '</p></div><div class="card"><b>BunkerOnline</b><p class="mu">' + (S.bn ? "Сохранён игровой сеанс" : "Пока нет сохранённого сеанса") + '</p></div><div class="card"><b>Шахматы</b><p class="mu">' + (S.cb ? "Сохранена текущая позиция" : "Нет сохранённой партии в демо-режиме") + '</p></div></div>' +
      '<h2>Мои игровые комнаты</h2><div class="grid">' + (serverGames.slice(0,6).map(game => '<div class="card"><b>' + escText(game.title || game.name || "Игровая комната") + '</b><div class="mu">' + escText(game.catalog_game_slug || "Biblio Games") + '</div></div>').join("") || '<p class="mu">Сохранённых комнат пока нет.</p>') + '</div>' +
      '<h2>Мои публикации</h2><div class="tabs"><button data-go="create">Управление книгами и фото</button><button data-go="photos">Фотолента</button></div>' +
      '<h2>Последние достижения</h2><div class="grid">' + serverAchievements.filter(a => a.unlocked).slice(0,6).map(a => '<div class="card"><b>' + escText(a.title) + '</b><div class="mu">' + escText(a.description) + '</div></div>').join("") + '</div>';
  };

  V.ach = () => {
    if (!currentUser) return '<h1>Достижения</h1><p class="sub">Войдите, чтобы сохранять достижения в своём аккаунте.</p><button class="btn" data-auth-open="login">Войти / Регистрация</button>';
    const unlocked = serverAchievements.filter(a => a.unlocked).length;
    const summary = serverAchievements.reduce((sum, a) => sum + (a.unlocked ? Number(a.points || 0) : 0), 0);
    const localRewards = ACH.filter(item => S.ach.includes(item.id));
    return '<h1>Достижения</h1><p class="sub">Получено ' + unlocked + ' из ' + serverAchievements.length + ' · очков: ' + summary + '</p>' +
      '<div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(250px,1fr))">' +
      serverAchievements.map(a => '<div class="card ach ' + (a.unlocked ? '' : 'lock') + '" style="cursor:default"><span class="ico">' + (a.unlocked ? "🏆" : "◇") + '</span><div><b>' + escText(a.title) + '</b><div class="mu">' + escText(a.description) + '</div><span class="tag">ур. ' + Number(a.tier || 1) + '</span> <span class="tag">+' + Number(a.points || 0) + '</span><div class="bar" style="margin-top:8px"><i style="width:' + Math.max(0, Math.min(100, Number(a.progress || 0))) + '%"></i></div><div class="mu">' + (a.unlocked ? "Получено" : (a.enabled ? Number(a.current || 0) + " / " + Number(a.target || 0) : "Условие пока недоступно")) + '</div></div></div>').join("") +
      '</div>' + (localRewards.length ? '<h2>Награды игрового интерфейса</h2><div class="grid">' + localRewards.map(a => '<div class="card"><b>' + escText(a.n) + '</b><div class="mu">' + escText(a.d) + '</div><span class="tag">+' + Number(a.r || 0) + ' очков</span></div>').join("") + '</div>' : '');
  };

  V.settings = () => {
    if (!currentUser) return '<h1>Настройки аккаунта</h1><button class="btn" data-auth-open="login">Войти / Регистрация</button>';
    return '<h1>Настройки профиля</h1><div class="card" style="cursor:default;max-width:620px">' +
      '<p><b>Имя пользователя</b><br><input id="nm" maxlength="60" value="' + escText(currentUser.display_name) + '"></p>' +
      '<p><b>Электронная почта</b><br><input id="accountEmail" type="email" value="' + escText(currentUser.email) + '"></p>' +
      '<p><b>О себе</b><br><textarea id="bio" rows="3" maxlength="300" style="width:100%">' + escText(currentUser.bio || "") + '</textarea></p>' +
      '<p><b>Аватар профиля</b><br><input id="accountAvatar" type="file" accept="image/png,image/jpeg,image/webp"></p>' +
      '<p class="mu">Для смены адреса почты потребуется текущий пароль. Аватар: PNG, JPG или WebP, до 550 КБ.</p>' +
      '<p><b>Текущий пароль</b><br><input id="accountCurrentPassword" type="password" autocomplete="current-password" placeholder="Для смены почты, пароля или удаления аккаунта"></p>' +
      '<p><b>Новый пароль</b><br><input id="accountNewPassword" type="password" minlength="8" maxlength="256" autocomplete="new-password" placeholder="Не менее 8 символов"></p>' +
      '<div class="row"><button class="btn" data-save-account>Сохранить профиль</button><button class="btn o" data-change-password>Изменить пароль</button><button class="btn o" data-delete-account>Удалить аккаунт</button><button class="btn o" data-logout>Выйти</button></div></div>';
  };

  const originalNav = nav;
  nav = function () {
    originalNav();
    const accountButton = document.querySelector('#nav [data-auth-open]');
    if (!accountButton) return;
    accountButton.textContent = currentUser ? (currentUser.display_name || "Мой профиль") : "Войти / Регистрация";
    accountButton.title = currentUser ? "Открыть профиль" : "Войти или создать аккаунт";
    accountButton.style.overflow = "hidden";
    accountButton.style.textOverflow = "ellipsis";
    accountButton.style.whiteSpace = "nowrap";
  };

  const originalOpenPhoto = openPhoto;
  openPhoto = async function (id) {
    const photo = S.photos.find(item => String(item.id) === String(id));
    if (photo && currentUser) {
      try {
        const result = await biblioApi("/api/photographers/photos/" + encodeURIComponent(id) + "/comments");
        photo.cm = result.comments || [];
      } catch (error) {
        console.warn("Photo comments:", error.message);
      }
    }
    return originalOpenPhoto(id);
  };

  let bookAutosaveTimer = null;
  function bookAutosaveKey(form) {
    return "biblio_book_autosave_" + (form.dataset.bookId || "new");
  }
  function saveBookAutosave(form) {
    try {
      const read = name => form.querySelector('[name="' + name + '"]')?.value || "";
      const saved = {title:read("title"),description:read("description"),genre:read("genre"),content:read("content"),status:form.dataset.bookStatus||"published",updatedAt:Date.now()};
      localStorage.setItem(bookAutosaveKey(form), JSON.stringify(saved));
      const label=$("#book-autosave-status"); if(label) label.textContent="Автосохранено в этом браузере · "+new Date(saved.updatedAt).toLocaleTimeString("ru-RU");
    } catch(error) {
      const label=$("#book-autosave-status"); if(label) label.textContent="Автосохранение недоступно в этом браузере.";
    }
  }
  function restoreBookAutosave(form, serverBook) {
    try {
      const raw=localStorage.getItem(bookAutosaveKey(form)); if(!raw)return;
      const saved=JSON.parse(raw);
      const serverUpdated=serverBook&&serverBook.updated_at?Date.parse(serverBook.updated_at):0;
      if(Number(saved.updatedAt||0)<=serverUpdated)return;
      ["title","description","genre","content"].forEach(name=>{const field=form.querySelector('[name="'+name+'"]');if(field&&typeof saved[name]==="string")field.value=saved[name];});
      form.dataset.bookStatus=saved.status||form.dataset.bookStatus||"published";
      const label=$("#book-autosave-status"); if(label) label.textContent="Восстановлена локальная копия · "+new Date(saved.updatedAt).toLocaleString("ru-RU");
    } catch(error) {}
  }
  document.addEventListener("input", event => {
    const form=event.target&&event.target.closest?event.target.closest("#publishForm"):null;
    if(!form)return;
    clearTimeout(bookAutosaveTimer);
    bookAutosaveTimer=setTimeout(()=>saveBookAutosave(form),700);
  }, true);

  const originalOpenComposer = openComposer;
  openComposer = function(kind) {
    originalOpenComposer(kind);
    const form=$("#publishForm");
    if (form && kind==="book") { form.dataset.bookStatus="published"; form.dataset.bookId=""; form.dataset.existingCover=""; restoreBookAutosave(form, null); }
  };
  async function openBookEditor(rawId) {
    const id=Number(rawId);
    if(!currentUser||!Number.isSafeInteger(id)||id<=0)return;
    try {
      const data=await biblioApi("/api/my/books");
      const book=(data.books||[]).find(item=>Number(item.id)===id);
      if(!book) throw new Error("Черновик или книга не найдены.");
      originalOpenComposer("book");
      const form=$("#publishForm");
      if(!form) return;
      form.dataset.bookId=String(id); form.dataset.bookStatus=book.status||"draft"; form.dataset.existingCover=book.cover_url||"";
      form.querySelector('[name="title"]').value=book.title||"";
      form.querySelector('[name="description"]').value=book.description||"";
      form.querySelector('[name="genre"]').value=book.genre||"Другое";
      form.querySelector('[name="content"]').value=(book.chapters||[]).map(chapter=>(chapter.title||"Глава")+"\n\n"+(chapter.content||"")).join("\n\n");
      restoreBookAutosave(form, book);
      const heading=$("#mb h2"); if(heading) heading.textContent="Редактировать книгу";
      const publish=form.querySelector("[data-book-publish]"); if(publish) publish.textContent=book.status==="draft"?"Опубликовать":"Сохранить изменения";
      const preview=$("#bookCoverPreview"); if(preview) preview.textContent=book.cover_url?"Текущая обложка сохранена. Выберите новый файл, чтобы заменить её.":"Обложка не загружена.";
    } catch(error) { toast(error.message||"Не удалось открыть редактор книги."); }
  }

  const originalOpenBook = openBook;
  async function loadBookSocial(id) {
    const book = BOOKS.find(item => String(item.id) === String(id));
    const host = $("#mb");
    if (!book || !host) return;
    let reviews = [];
    try {
      const data = await biblioApi("/api/books/" + encodeURIComponent(id) + "/reviews");
      reviews = data.reviews || [];
      const section = document.createElement("section"); section.style.marginTop = "18px";
      const title = document.createElement("h3"); title.textContent = "Оценки и отзывы"; section.append(title);
      const rating = document.createElement("div"); rating.className = "row"; rating.style.alignItems = "center";
      const summary = document.createElement("span"); summary.className = "mu"; summary.textContent = "Средняя оценка: " + Number(book.rating || 0).toFixed(1) + " / 5 · " + Number(book.rating_count || 0) + " оценок"; rating.append(summary);
      if (currentUser && !book.own) {
        for (let value=1; value<=5; value++) {
          const star=document.createElement("button"); star.type="button"; star.className="btn sm o"; star.textContent=(value<=Number(book.user_rating||0)?"★":"☆")+" "+value; star.setAttribute("data-book-rating",String(value)); star.setAttribute("data-book-rating-id",String(id)); rating.append(star);
        }
      }
      section.append(rating);
      const list=document.createElement("div"); list.style.display="grid"; list.style.gap="8px"; list.style.marginTop="10px";
      if (!reviews.length) list.append(adminText("p","Отзывов пока нет.","mu"));
      reviews.forEach(review=>{
        const card=document.createElement("article"); card.className="card"; card.style.padding="10px"; card.style.cursor="default";
        card.append(adminText("strong",review.author?.display_name||"Читатель"));
        card.append(adminText("p",review.content||""));
        card.append(adminText("small",review.created_at?new Date(review.created_at).toLocaleString("ru-RU"):"","mu"));
        if (currentUser && Number(review.author?.id)===Number(currentUser.id)) {
          const remove=adminText("button","Удалить мой отзыв","btn sm o"); remove.type="button"; remove.setAttribute("data-book-review-delete",String(id)); card.append(remove);
        }
        list.append(card);
      });
      section.append(list);
      if (currentUser && !book.own) {
        const form=document.createElement("form"); form.id="book-review-form"; form.setAttribute("data-book-review-id",String(id)); form.style.marginTop="12px";
        const textarea=document.createElement("textarea"); textarea.name="content"; textarea.rows=3; textarea.maxLength=1500; textarea.minLength=5; textarea.required=true; textarea.placeholder="Напишите отзыв (от 5 до 1500 символов)…";
        const send=adminText("button","Опубликовать отзыв","btn"); send.type="submit";
        form.append(textarea,send); section.append(form);
      } else if (!currentUser) {
        section.append(adminText("p","Войдите, чтобы оценить книгу и оставить отзыв.","mu"));
      }
      host.append(section);
    } catch(error) {
      const section=document.createElement("section"); section.style.marginTop="16px";
      section.append(adminText("p","Отзывы временно недоступны: "+(error.message||"ошибка загрузки"),"mu")); host.append(section);
    }
  }

  openBook = async function (id) {
    try {
      const result = await biblioApi("/api/books/" + encodeURIComponent(id));
      const detail = result.book || result;
      const mapped = mapBook(detail);
      const at = BOOKS.findIndex(item => String(item.id) === String(id));
      if (at >= 0) BOOKS[at] = mapped;
      if (mapped.own) {
        const mine = S.publishedBooks.findIndex(item => String(item.id) === String(id));
        if (mine >= 0) S.publishedBooks[mine] = mapped;
      }
    } catch (error) {
      console.warn("Book details:", error.message);
    }
    const result = originalOpenBook(id);
    await loadBookSocial(id);
    return result;
  };

  const originalReadBook = readBook;
  readBook = async function (id, page) {
    const book = BOOKS.find(item => String(item.id) === String(id));
    if (book && currentUser && book.status === "published") {
      try {
        const saved = await biblioApi("/api/library/" + encodeURIComponent(id), {
          method: "PUT",
          body: jsonBody({ status: "reading", chapter: Math.max(0, Number(page || 0)), is_favorite: S.fav.includes(Number(id)) })
        });
        serverLibrary.set(Number(id), saved.item || { book_id: Number(id), status: "reading", chapter: Math.max(0, Number(page || 0)), is_favorite: S.fav.includes(Number(id)) });
        if (!S.lib.includes(Number(id))) S.lib.push(Number(id));
      } catch (error) {
        console.warn("Reading progress:", error.message);
      }
    }
    const result = originalReadBook(id, page);
    window.schedulePlatformSync();
    return result;
  };

  // Capture the navigation action before the prototype's generic click handler.
  document.addEventListener("click", event => {
    const target = event.target instanceof Element ? event.target : event.target?.parentElement;
    const authButton = target?.closest('#nav [data-auth-open]');
    if (!authButton) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (currentUser) {
      S.view = "profile";
      render();
      return;
    }
    openAuth(authButton.getAttribute("data-auth-open") || "login");
  }, true);

  // Persist moderation reports and real account follows instead of the prototype's local-only actions.
  document.addEventListener("click", async event => {
    const reportButton = event.target.closest("[data-report-type][data-report-id]");
    if (reportButton) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!currentUser) { openAuth("login"); toast("Войди, чтобы отправить жалобу."); return; }
      const type = reportButton.getAttribute("data-report-type");
      const targetId = Number(reportButton.getAttribute("data-report-id"));
      if (!["book", "photo", "user"].includes(type) || !Number.isInteger(targetId) || targetId <= 0) return;
      $("#mb").innerHTML =
        '<button class="x" data-close>×</button><h2>Пожаловаться</h2>' +
        '<p class="mu">Жалоба будет отправлена модераторам Biblio.</p>' +
        '<form id="biblio-report-form" data-report-type="' + type + '" data-report-id="' + targetId + '">' +
        '<label>Причина<select name="reason" required><option value="">Выберите причину</option>' +
        '<option value="spam">Спам</option><option value="abuse">Оскорбления или травля</option>' +
        '<option value="copyright">Нарушение авторских прав</option><option value="inappropriate">Неприемлемый контент</option>' +
        '<option value="fraud">Мошенничество</option><option value="other">Другое</option></select></label>' +
        '<label>Подробности<textarea name="details" maxlength="1200" rows="4" placeholder="Опишите проблему (необязательно)"></textarea></label>' +
        '<div class="row"><button class="btn" type="submit">Отправить жалобу</button><button class="btn o" type="button" data-close>Отмена</button></div></form>';
      $("#modal").classList.add("on");
      document.body.style.overflow = "hidden";
      return;
    }
    const followButton = event.target.closest("[data-follow-user]");
    if (followButton) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!currentUser) { openAuth("login"); toast("Войди, чтобы подписываться на авторов."); return; }
      const id = Number(followButton.getAttribute("data-follow-user"));
      if (!Number.isInteger(id) || id <= 0 || id === Number(currentUser.id)) return;
      followButton.disabled = true;
      try {
        const result = await biblioApi("/api/users/" + id + "/follow", {
          method: followButton.dataset.following === "true" ? "DELETE" : "POST",
          body: "{}"
        });
        const active = !!result.following;
        S.follow = (S.follow || []).filter(value => Number(value) !== id);
        if (active) S.follow.push(id);
        save();
        const photo = S.photos.find(item => Number(item.user_id) === id);
        if (photo) photo.is_following = active;
        const photoId = followButton.getAttribute("data-photo-id");
        if (photoId) openPhoto(photoId);
        else {
          communityUsers = communityUsers.map(user => Number(user.id) === id ? {...user, is_following: active, followers_count: Math.max(0, Number(user.followers_count || 0) + (active ? 1 : -1))} : user);
          installCommunityAuthorsView();
          if (S.view === "authors") render();
        }
        toast(active ? "Вы подписались на автора." : "Подписка отменена.");
      } catch (error) {
        toast(error.message || "Не удалось изменить подписку.");
        followButton.disabled = false;
      }
      return;
    }
  }, true);

  document.addEventListener("submit", async event => {
    const form = event.target;
    if (form.id !== "biblio-report-form") return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (!currentUser) { openAuth("login"); return; }
    const data = new FormData(form);
    const type = form.getAttribute("data-report-type");
    const targetId = Number(form.getAttribute("data-report-id"));
    try {
      await biblioApi("/api/reports", {
        method: "POST",
        body: jsonBody({
          target_type: type,
          target_id: targetId,
          reason: String(data.get("reason") || ""),
          details: String(data.get("details") || "")
        })
      });
      closeAll();
      toast("Жалоба отправлена модераторам.");
    } catch (error) {
      toast(error.message || "Не удалось отправить жалобу.");
    }
  }, true);

  document.addEventListener("click", async event => {
    const libraryButton = event.target.closest("[data-lib]");
    const favoriteBookButton = event.target.closest("[data-fav]");
    const photoFavoriteButton = event.target.closest("[data-photo-favorite]");
    if (libraryButton || favoriteBookButton) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!currentUser) { openAuth("login"); toast("Войди, чтобы сохранять книги в своей библиотеке."); return; }
      const id = Number((libraryButton || favoriteBookButton).getAttribute(libraryButton ? "data-lib" : "data-fav"));
      const old = serverLibrary.get(id) || { status: "none", chapter: 0, is_favorite: false };
      const next = { status: old.status || "none", chapter: Number(old.chapter || 0), is_favorite: !!old.is_favorite };
      if (libraryButton) next.status = S.lib.includes(id) ? "none" : "reading";
      else next.is_favorite = !S.fav.includes(id);
      try {
        if (next.status === "none" && !next.is_favorite) {
          await biblioApi("/api/library/" + id, { method: "DELETE" });
          serverLibrary.delete(id);
        } else {
          const result = await biblioApi("/api/library/" + id, { method: "PUT", body: jsonBody(next) });
          serverLibrary.set(id, result.item || { book_id: id, ...next });
        }
        const saved = serverLibrary.get(id);
        S.lib = [...serverLibrary.values()].filter(item => item.status !== "none").map(item => Number(item.book_id));
        S.fav = [...serverLibrary.values()].filter(item => item.is_favorite).map(item => Number(item.book_id));
        save();
        openBook(id);
        render();
      } catch (error) { toast(error.message); }
      return;
    }
    if (photoFavoriteButton) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!currentUser) { openAuth("login"); toast("Войди, чтобы сохранять фотографии."); return; }
      const id = photoFavoriteButton.getAttribute("data-photo-favorite");
      try {
        const result = await biblioApi("/api/photographers/photos/" + encodeURIComponent(id) + "/favorite", { method: "POST", body: "{}" });
        const photo = S.photos.find(item => String(item.id) === String(id));
        if (photo) { photo.is_favorite = !!result.active; photo.favorite_count = Number(result.count || 0); }
        await openPhoto(id);
      } catch (error) { toast(error.message); }
      return;
    }
    const likeButton = event.target.closest("[data-like]");
    if (likeButton) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!currentUser) { openAuth("login"); toast("Войди, чтобы поставить отметку «Нравится»."); return; }
      const id = likeButton.getAttribute("data-like");
      try {
        const result = await biblioApi("/api/photographers/photos/" + encodeURIComponent(id) + "/like", { method: "POST", body: "{}" });
        const photo = S.photos.find(item => String(item.id) === String(id));
        if (photo) { photo.is_liked = !!result.active; photo.likes = Number(result.count || 0); }
        await openPhoto(id);
      } catch (error) { toast(error.message); }
      return;
    }
    const replyButton = event.target.closest("[data-cm-reply]");
    if (replyButton) {
      const parent = $("#cm-parent"), label = $("#cm-replying"), input = $("#cm");
      if (parent) parent.value = replyButton.getAttribute("data-cm-reply");
      if (label) { label.hidden = false; label.replaceChildren(document.createTextNode("Ответ пользователю " + (replyButton.getAttribute("data-cm-reply-name") || "Участник") + " "), (() => { const cancel=document.createElement("button"); cancel.type="button"; cancel.className="btn sm o"; cancel.textContent="Отмена"; cancel.setAttribute("data-cm-reply-cancel","1"); return cancel; })()); }
      if (input) { input.placeholder = "Напишите ответ…"; input.focus(); }
      return;
    }
    if (event.target.closest("[data-cm-reply-cancel]")) {
      const parent=$("#cm-parent"), label=$("#cm-replying"), input=$("#cm");
      if(parent) parent.value="";
      if(label){label.hidden=true;label.textContent="";}
      if(input) input.placeholder="Комментарий…";
      return;
    }
    const commentButton = event.target.closest("[data-cm]");
    if (commentButton) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!currentUser) { openAuth("login"); toast("Войди, чтобы комментировать фотографии."); return; }
      const id = commentButton.getAttribute("data-cm");
      const body = $("#cm")?.value.trim() || "";
      const parentValue = $("#cm-parent")?.value || "";
      if (!body) return toast("Напиши комментарий.");
      try {
        await biblioApi("/api/photographers/photos/" + encodeURIComponent(id) + "/comments", { method: "POST", body: jsonBody({ body, parent_id: parentValue ? Number(parentValue) : null }) });
        await openPhoto(id);
        toast("Комментарий сохранён");
      } catch (error) { toast(error.message); }
      return;
    }
  }, true);

  document.addEventListener("click", async event => {
    const authButton = event.target.closest("[data-auth-open]");
    if (authButton) {
      event.preventDefault();
      openAuth(authButton.getAttribute("data-auth-open") || "login");
      return;
    }
    const modeButton = event.target.closest("[data-auth-mode]");
    if (modeButton) {
      event.preventDefault();
      openAuth(modeButton.getAttribute("data-auth-mode"));
      return;
    }
    const logoutButton = event.target.closest("[data-logout]");
    if (logoutButton) {
      event.preventDefault();
      await logout();
      return;
    }
    const saveAccount = event.target.closest("[data-save-account]");
    if (saveAccount) {
      event.preventDefault();
      if (!currentUser) return openAuth("login");
      try {
        let avatar = currentUser.avatar_url || "";
        const file = $("#accountAvatar")?.files?.[0];
        if (file) {
          if (!["image/png","image/jpeg","image/webp"].includes(file.type) || file.size > 563200) throw new Error("Аватар должен быть PNG, JPG или WebP размером до 550 КБ.");
          avatar = await new Promise((resolve,reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result);
            reader.onerror = () => reject(new Error("Не удалось прочитать аватар."));
            reader.readAsDataURL(file);
          });
        }
        const email = $("#accountEmail").value.trim();
        const payload = {
          display_name: $("#nm").value.trim(),
          email,
          bio: $("#bio").value.trim(),
          avatar_url: avatar
        };
        if (email.toLowerCase() !== currentUser.email.toLowerCase()) {
          payload.current_password = $("#accountCurrentPassword").value;
        }
        const result = await biblioApi("/api/account", { method: "PATCH", body: jsonBody(payload) });
        currentUser = result.user;
        S.me = currentUser.display_name;
        S.bio = currentUser.bio || "";
        accountReady = true;
        await loadRemoteDataAfterProfileChange();
        render();
        toast("Профиль сохранён");
      } catch (error) { toast(error.message); }
      return;
    }
    const changePassword = event.target.closest("[data-change-password]");
    if (changePassword) {
      event.preventDefault();
      const current = $("#accountCurrentPassword")?.value || "";
      const next = $("#accountNewPassword")?.value || "";
      if (!current || next.length < 8) return toast("Введи текущий пароль и новый пароль от 8 символов.");
      try {
        await biblioApi("/api/account/password", { method: "POST", body: jsonBody({ current_password: current, new_password: next }) });
        $("#accountCurrentPassword").value = "";
        $("#accountNewPassword").value = "";
        toast("Пароль изменён");
      } catch (error) { toast(error.message); }
      return;
    }
    const deleteAccount = event.target.closest("[data-delete-account]");
    if (deleteAccount) {
      event.preventDefault();
      const password = $("#accountCurrentPassword")?.value || "";
      if (!password) return toast("Введи текущий пароль для подтверждения.");
      if (!confirm("Удалить аккаунт и связанные с ним данные? Это действие нельзя отменить.")) return;
      try {
        await biblioApi("/api/account", { method: "DELETE", body: jsonBody({ current_password: password }) });
        currentUser = null;
        accountReady = false;
        localStorage.removeItem("biblio");
        location.reload();
      } catch (error) { toast(error.message); }
    }
  });

  let adminUsersOffset = 0;
  const ADMIN_USERS_PAGE_SIZE = 50;
  async function loadAdminUsers(offset = 0) {
    const list = $("#admin-users-list"), count = $("#admin-users-count"), pager = $("#admin-users-pagination");
    if (!list || !S.admin) return;
    adminUsersOffset = Math.max(0, offset);
    list.textContent = "Загружаем аккаунты из MongoDB…";
    if (pager) pager.replaceChildren();
    try {
      const data = await biblioApi("/api/admin/users?limit=" + ADMIN_USERS_PAGE_SIZE + "&offset=" + adminUsersOffset);
      const users = data.users || [];
      if (count) count.textContent = "Всего аккаунтов: " + Number(data.total || 0);
      if (!users.length) list.textContent = "Пользователей пока нет.";
      else {
        const table = document.createElement("table"); table.style.width = "100%"; table.style.borderCollapse = "collapse";
        const head = document.createElement("tr");
        ["Пользователь", "Дата регистрации", "ID", "Действия"].forEach(label => { const th = document.createElement("th"); th.textContent = label; th.style.textAlign = "left"; th.style.padding = "10px"; head.append(th); });
        const thead = document.createElement("thead"); thead.append(head); table.append(thead);
        const tbody = document.createElement("tbody");
        users.forEach(user => {
          const row = document.createElement("tr");
          const identity = document.createElement("td"); identity.style.padding = "10px";
          const avatar = document.createElement("button"); avatar.type = "button"; avatar.className = "ava"; avatar.style.width = "38px"; avatar.style.height = "38px"; avatar.style.margin = "0 0 7px"; avatar.textContent = String(user.display_name || "U").slice(0,1).toUpperCase(); avatar.setAttribute("data-admin-user-profile", String(user.id)); avatar.setAttribute("aria-label", "Открыть профиль пользователя");
          if (user.avatar_url) { const image = document.createElement("img"); image.src = user.avatar_url; image.alt = ""; image.style.width = "100%"; image.style.height = "100%"; image.style.objectFit = "cover"; image.style.borderRadius = "50%"; avatar.replaceChildren(image); }
          const name = document.createElement("strong"); name.textContent = user.display_name || "Без имени";
          const email = document.createElement("div"); email.className = "mu"; email.textContent = user.email || "Почта не указана";
          identity.append(avatar, document.createElement("br"), name, email);
          const created = document.createElement("td"); created.style.padding = "10px"; created.textContent = user.created_at ? new Date(user.created_at).toLocaleDateString("ru-RU") : "—";
          const id = document.createElement("td"); id.style.padding = "10px"; id.textContent = "#" + Number(user.id);
          const actions = document.createElement("td"); actions.style.padding = "10px";
          const remove = document.createElement("button"); remove.type = "button"; remove.className = "btn o"; remove.textContent = "Удалить";
          remove.setAttribute("data-admin-delete-type", "users"); remove.setAttribute("data-admin-delete-id", String(user.id));
          if (String(user.email || "").trim().toLowerCase() === "daniill07032009@gmail.com") { remove.disabled = true; remove.title = "Нельзя удалить аккаунт владельца"; }
          const profile = document.createElement("button"); profile.type = "button"; profile.className = "btn o"; profile.textContent = "Профиль"; profile.style.marginRight = "6px"; profile.setAttribute("data-admin-user-profile", String(user.id));
          actions.append(profile, remove);
          row.append(identity, created, id, actions); tbody.append(row);
        });
        table.append(tbody); list.replaceChildren(table);
      }
      if (pager) {
        const prev = document.createElement("button"); prev.className = "btn o"; prev.type = "button"; prev.textContent = "Назад"; prev.disabled = adminUsersOffset <= 0;
        prev.addEventListener("click", () => loadAdminUsers(Math.max(0, adminUsersOffset - ADMIN_USERS_PAGE_SIZE)));
        const next = document.createElement("button"); next.className = "btn o"; next.type = "button"; next.textContent = "Далее"; next.disabled = adminUsersOffset + users.length >= Number(data.total || 0);
        next.addEventListener("click", () => loadAdminUsers(adminUsersOffset + ADMIN_USERS_PAGE_SIZE));
        const page = document.createElement("span"); page.className = "mu"; page.textContent = (data.total ? Math.floor(adminUsersOffset / ADMIN_USERS_PAGE_SIZE) + 1 : 0) + " / " + Math.max(1, Math.ceil(Number(data.total || 0) / ADMIN_USERS_PAGE_SIZE));
        pager.append(prev, page, next);
      }
    } catch (error) { list.textContent = error.message || "Не удалось загрузить список аккаунтов."; if (count) count.textContent = "Нет доступа или ошибка загрузки"; }
  }

  let communityUsers = [];
  function installCommunityAuthorsView() {
    if (typeof V === "undefined") return;
    V.authors = () => `<h1>Авторы</h1><p class="sub">Знакомьтесь с участниками сообщества и подписывайтесь на них</p><div class="grid">${communityUsers.map(user => `<div class="card" style="cursor:default"><div class="row" style="align-items:center;gap:10px"><div class="ava">${user.avatar_url ? `<img src="${esc(user.avatar_url)}" alt="" style="width:100%;height:100%;object-fit:cover;border-radius:50%">` : esc((user.display_name||"U").slice(0,1).toUpperCase())}</div><div><b>${esc(user.display_name||"Участник")}</b><div class="mu">${Number(user.followers_count||0)} подписчиков</div></div></div><p class="mu">${esc(user.bio||"")}</p><div class="row"><button class="btn o" type="button" data-follow-user="${Number(user.id)}" data-following="${user.is_following?"true":"false"}" ${user.is_self?"disabled":""}>${user.is_self?"Это вы":user.is_following?"Вы подписаны":"Подписаться"}</button><button class="btn o" type="button" data-message-start="${Number(user.id)}" ${user.is_self?"disabled":""}>Написать</button></div></div>`).join("") || `<p class="mu">Пока нет участников для отображения.</p>`}</div>`;
  }
  async function loadCommunityUsers() {
    try { const data = await biblioApi("/api/users?limit=50"); communityUsers = data.users || []; installCommunityAuthorsView(); if (S.view === "authors") render(); }
    catch (error) { console.warn("Community users:", error.message); }
  }
  async function loadReadingDashboard() {
    const statsHost=$("#reading-stats"), recommendationsHost=$("#reading-recommendations");
    if(!currentUser||!statsHost)return;
    try {
      const [statsResult,recommendationsResult]=await Promise.all([
        biblioApi("/api/reading/stats"),
        biblioApi("/api/reading/recommendations")
      ]);
      const stats=statsResult||{};
      const values=[
        ["В библиотеке",Number(stats.books_in_library||0)],
        ["Прочитано",Number(stats.completed_books||0)],
        ["В процессе",Number(stats.reading_books||0)],
        ["В избранном",Number(stats.favorite_books||0)],
        ["Глав прочитано",Number(stats.chapters_read||0)]
      ];
      const grid=document.createElement("div");grid.className="stats";
      values.forEach(([label,value])=>{const card=document.createElement("div");card.className="stat";const number=document.createElement("b");number.textContent=String(value);card.append(number,document.createTextNode(label));grid.append(card);});
      statsHost.replaceWith(grid);grid.id="reading-stats";
      if(recommendationsHost){
        const books=recommendationsResult.books||[];
        const section=document.createElement("section");section.style.margin="18px 0";
        section.append(adminText("h2","Рекомендации для вас"));
        if(books.length){
          const list=document.createElement("div");list.className="grid";
          books.forEach(book=>{
            const card=document.createElement("article");card.className="card";card.style.cursor="pointer";card.setAttribute("data-book",String(book.id));
            card.append(adminText("strong",book.title||"Без названия"));
            card.append(adminText("div",(book.author||"Автор Biblio")+" · "+(book.genre||"Другое"),"mu"));
            if(Number(book.rating_count||0)>0)card.append(adminText("small","★ "+Number(book.rating||0).toFixed(1)+" · "+Number(book.rating_count)+" оценок","mu"));
            list.append(card);
          });
          section.append(list);
        } else section.append(adminText("p","Пока нет персональных рекомендаций. Сохраняйте книги и отмечайте прочитанное — подборка станет точнее.","mu"));
        recommendationsHost.replaceChildren(section);
      }
    } catch(error) {
      if(recommendationsHost)recommendationsHost.textContent=error.message||"Не удалось загрузить рекомендации.";
    }
  }

  let communityFeedItems = [];
  function installCommunityFeedView() {
    if (typeof V === "undefined") return;
    V.club = () => {
      if (!currentUser) return `<h1>Книжный клуб</h1><p class="sub">Лента публикаций авторов, на которых вы подписаны</p><div class="card" style="cursor:default"><p>Войдите в аккаунт, чтобы видеть ленту подписок.</p><button class="btn" data-auth-open="login">Войти</button></div>`;
      const cards = communityFeedItems.map(item => {
        const who = esc(item.user?.display_name || "Участник");
        if (item.type === "book_published") return `<article class="card" data-book="${Number(item.book.id)}"><div class="mu">${who} опубликовал(а) книгу</div><h3>${esc(item.book.title || "Без названия")}</h3><p class="mu">${esc(item.book.genre || "")}</p><p>${esc(item.book.description || "")}</p><button class="btn o" type="button">Открыть книгу</button></article>`;
        if (item.type === "photo_published") return `<article class="card" data-photo="${Number(item.photo.id)}"><div class="mu">${who} опубликовал(а) фотографию</div><h3>${esc(item.photo.title || "Фотография")}</h3><p class="mu">${esc(item.photo.category || "")}</p><p>${esc(item.photo.description || "")}</p><button class="btn o" type="button">Открыть фото</button></article>`;
        return "";
      }).join("");
      return `<h1>Книжный клуб</h1><p class="sub">Публикации авторов, на которых вы подписаны</p><div class="row" style="justify-content:flex-end"><button class="btn o" type="button" data-community-feed-refresh>Обновить ленту</button></div><div class="grid" style="grid-template-columns:1fr">${cards || `<div class="card" style="cursor:default"><p>В ленте пока пусто.</p><p class="mu">Подпишитесь на авторов и фотографов — их новые книги и фотографии появятся здесь.</p><button class="btn o" data-go="authors">Найти авторов</button></div>`}</div>`;
    };
  }
  async function loadCommunityFeed() {
    if (!currentUser) { installCommunityFeedView(); if (S.view === "club") render(); return; }
    try { const data = await biblioApi("/api/feed?limit=50"); communityFeedItems = data.items || []; installCommunityFeedView(); if (S.view === "club") render(); }
    catch (error) { console.warn("Community feed:", error.message); }
  }
  function installPrivateViews() {
    if (typeof V === "undefined") return;
    if (!V._biblioNotificationsView) { V._biblioNotificationsView = V.notifications; V._biblioMessagesView = V.messages; }
    V.notifications = () => currentUser ? V._biblioNotificationsView() : `<h1>Уведомления</h1><div class="card" style="cursor:default"><p>Войдите в аккаунт, чтобы просматривать уведомления.</p><button class="btn" data-auth-open="login">Войти / Регистрация</button></div>`;
    V.messages = () => currentUser ? V._biblioMessagesView() : `<h1>Сообщения</h1><div class="card" style="cursor:default"><p>Войдите в аккаунт, чтобы отправлять и получать личные сообщения.</p><button class="btn" data-auth-open="login">Войти / Регистрация</button></div>`;
  }
  let activeMessagePeerId = null;
  async function loadMessageConversations() {
    const target = $("#biblio-message-conversations"); if (!target) return;
    target.textContent = "Загружаем переписки…";
    try {
      const data = await biblioApi("/api/messages"); const items = data.conversations || [];
      if (!items.length) { target.textContent = "Переписок пока нет. Начните диалог по ID пользователя."; return; }
      const list = document.createElement("div"); list.style.display = "grid"; list.style.gap = "8px";
      items.forEach(item => {
        const button = document.createElement("button"); button.type = "button"; button.className = "btn o"; button.style.width = "100%"; button.style.textAlign = "left"; button.style.whiteSpace = "normal";
        button.setAttribute("data-message-peer", String(item.user.id));
        const name = item.user.display_name || "Пользователь #" + item.user.id;
        const preview = item.last_message && item.last_message.content ? item.last_message.content : "";
        button.textContent = name + (item.unread ? " · " + item.unread + " новых" : "") + "\n" + preview.slice(0,90);
        list.append(button);
      });
      target.replaceChildren(list);
    } catch(error) { target.textContent = error.message || "Не удалось загрузить переписки."; }
  }
  async function loadMessageThread(peerId) {
    const id = Number(peerId); if (!Number.isSafeInteger(id) || id <= 0) return;
    activeMessagePeerId = id;
    const peerInput = $("#biblio-message-peer"); if (peerInput) peerInput.value = String(id);
    const target = $("#biblio-message-thread"), heading = $("#biblio-message-heading");
    if (target) target.textContent = "Загружаем сообщения…";
    try {
      const data = await biblioApi("/api/messages/" + id + "?limit=100");
      if (heading) { heading.replaceChildren(); const h=document.createElement("h2"); h.textContent=data.peer.display_name || "Пользователь #"+id; heading.append(h); }
      if (!target) return;
      const items=data.messages||[];
      if (!items.length) { target.textContent = "Сообщений пока нет. Напишите первым."; }
      else {
        const list=document.createElement("div"); list.style.display="grid"; list.style.gap="8px";
        items.forEach(item=>{
          const bubble=document.createElement("div"); bubble.style.padding="10px 12px"; bubble.style.borderRadius="12px"; bubble.style.maxWidth="90%"; bubble.style.justifySelf=item.is_mine?"end":"start"; bubble.style.background=item.is_mine?"var(--ac)":"var(--sf)"; bubble.style.color=item.is_mine?"#fff":"var(--tx)";
          const body=document.createElement("div"); body.textContent=item.content; bubble.append(body);
          const date=document.createElement("small"); date.textContent=item.created_at?new Date(item.created_at).toLocaleString("ru-RU"):""; date.style.display="block"; date.style.opacity=".7"; date.style.marginTop="5px"; bubble.append(date);
          list.append(bubble);
        });
        target.replaceChildren(list); target.scrollTop=target.scrollHeight;
      }
      await loadMessageConversations(); await loadNotificationBadge();
    } catch(error) { if(target) target.textContent=error.message||"Не удалось загрузить переписку."; }
  }
  async function sendDirectMessage(event) {
    event.preventDefault();
    const peerInput=$("#biblio-message-peer"), body=$("#biblio-message-content");
    const peerId=Number(activeMessagePeerId || (peerInput && peerInput.value)); const content=body ? body.value.trim() : "";
    if(!Number.isSafeInteger(peerId)||peerId<=0){toast("Укажите ID собеседника.");return;}
    if(!content){toast("Введите текст сообщения.");return;}
    const submit=event.target.querySelector('button[type="submit"]'); if(submit) submit.disabled=true;
    try { await biblioApi("/api/messages/"+peerId,{method:"POST",body:jsonBody({content})}); if(body) body.value=""; await loadMessageThread(peerId); toast("Сообщение отправлено."); }
    catch(error){toast(error.message||"Не удалось отправить сообщение.");}
    finally {if(submit) submit.disabled=false;}
  }
  function updateNotificationBadge(count) {
    const unread = Math.max(0, Number(count) || 0);
    const link = document.querySelector('#nav a[data-go="notifications"]');
    if (!link) return;
    let badge = link.querySelector("[data-notification-badge]");
    if (!badge) { badge = document.createElement("span"); badge.setAttribute("data-notification-badge", "1"); badge.style.marginLeft = "auto"; badge.style.fontSize = "12px"; badge.style.fontWeight = "700"; link.append(badge); }
    badge.textContent = unread ? String(unread > 99 ? "99+" : unread) : ""; badge.hidden = !unread;
  }
  async function loadNotificationBadge() {
    try { const data = await biblioApi("/api/notifications?limit=1"); updateNotificationBadge(data.unread || 0); } catch (_) { updateNotificationBadge(0); }
  }
  async function loadNotifications() {
    const target = $("#biblio-notifications-list"); if (!target) return;
    target.textContent = "Загружаем уведомления…";
    try {
      const data = await biblioApi("/api/notifications?limit=50"); updateNotificationBadge(data.unread || 0);
      const items = data.notifications || [];
      if (!items.length) { target.textContent = "Пока нет уведомлений."; return; }
      const list = document.createElement("div"); list.style.display = "grid"; list.style.gap = "10px";
      items.forEach(item => {
        const card = document.createElement("article"); card.className = "card"; card.style.cursor = "default"; card.style.padding = "14px";
        const actor = item.actor && item.actor.display_name ? item.actor.display_name : "Пользователь";
        const notificationText = {new_follower:"подписался на вас.",new_message:"отправил вам сообщение.",new_photo_like:"поставил отметку «Нравится» вашей фотографии.",new_photo_comment:"оставил комментарий к вашей фотографии.",new_book_review:"оставил отзыв на вашу книгу.",new_book_rating:"оценил вашу книгу.",mention:"упомянул вас в комментарии."};
        const title = document.createElement("strong"); title.textContent = actor + " " + (notificationText[item.type] || "· новое уведомление"); card.append(title);
        const date = document.createElement("div"); date.className = "mu"; date.style.marginTop = "6px"; date.textContent = item.created_at ? new Date(item.created_at).toLocaleString("ru-RU") : ""; card.append(date);
        if (!item.read_at) card.style.borderLeft = "3px solid var(--ac)";
        list.append(card);
      });
      target.replaceChildren(list);
    } catch (error) { target.textContent = error.message || "Не удалось загрузить уведомления."; }
  }
  async function markNotificationsRead() {
    try { await biblioApi("/api/notifications/read", {method:"POST"}); updateNotificationBadge(0); await loadNotifications(); toast("Уведомления отмечены прочитанными."); }
    catch (error) { toast(error.message || "Не удалось обновить уведомления."); }
  }
  async function loadAdminUserDetail(rawId) {
    const target=$("#admin-user-detail"), id=Number(rawId);
    if(!target||!S.admin||!Number.isSafeInteger(id)||id<=0)return;
    target.textContent="Загружаем профиль…";
    try {
      const data=await biblioApi("/api/users/"+id); const user=data.user;
      if(!user) { target.textContent="Профиль не найден."; return; }
      const card=document.createElement("section"); card.className="card"; card.style.cursor="default";
      const title=adminText("h3",user.display_name||"Участник"); card.append(title);
      if(user.avatar_url){const image=document.createElement("img");image.src=user.avatar_url;image.alt="";image.style.width="72px";image.style.height="72px";image.style.objectFit="cover";image.style.borderRadius="50%";card.append(image);}
      card.append(adminText("p",user.bio||"Биография не указана."));
      card.append(adminText("p","ID #"+user.id+" · Подписчики: "+Number(user.followers_count||0)+" · Подписки: "+Number(user.following_count||0)+" · Книги: "+Number(user.books_count||0)));
      const books=user.books||[];
      if(books.length){card.append(adminText("strong","Опубликованные книги"));const list=document.createElement("ul");books.forEach(book=>{const li=adminText("li",book.title||"Без названия");list.append(li);});card.append(list);}
      target.replaceChildren(card);
    } catch(error){target.textContent=error.message||"Не удалось загрузить профиль.";}
  }

  function adminText(tag, value, className) {
    const node = document.createElement(tag);
    node.textContent = value == null ? "" : String(value);
    if (className) node.className = className;
    return node;
  }

  async function loadAdminSearch(term) {
    const target = $("#admin-search-results");
    if (!target || !S.admin) return;
    const q = String(term || "").trim();
    if (q.length < 2) { target.textContent = "Введите минимум 2 символа для поиска."; return; }
    target.textContent = "Ищем…";
    try {
      const data = await biblioApi("/api/admin/search?q=" + encodeURIComponent(q));
      const results = data.results || [];
      if (!results.length) { target.textContent = "Совпадений не найдено."; return; }
      const list = document.createElement("div"); list.style.display = "grid"; list.style.gap = "8px";
      results.forEach(item => {
        const row = document.createElement("div"); row.className = "card"; row.style.padding = "12px"; row.style.cursor = "default";
        const type = item.type === "user" ? "Пользователь" : item.type === "book" ? "Книга" : "Фотография";
        row.append(adminText("strong", type + " · " + (item.title || "Без названия")));
        row.append(adminText("div", item.subtitle || ""));
        row.append(adminText("small", "ID #" + Number(item.id) + (item.status ? " · " + item.status : ""), "mu"));
        if (["user","book","photo"].includes(item.type)) {
          const actions = document.createElement("div"); actions.className = "row"; actions.style.gap = "8px"; actions.style.marginTop = "8px";
          if (item.type === "user") { const profile=adminText("button","Открыть профиль","btn o"); profile.type="button"; profile.setAttribute("data-admin-user-profile",String(item.id)); actions.append(profile); }
          const remove = adminText("button", item.type === "user" ? "Удалить аккаунт" : item.type === "book" ? "Удалить книгу" : "Удалить фото", "btn o");
          remove.type = "button"; remove.setAttribute("data-admin-delete-type", item.type === "user" ? "users" : item.type === "book" ? "books" : "photos");
          remove.setAttribute("data-admin-delete-id", String(item.id));
          if (item.type === "user" && String(item.subtitle || "").trim().toLowerCase() === "daniill07032009@gmail.com") { remove.disabled = true; remove.title = "Нельзя удалить аккаунт владельца"; }
          actions.append(remove); row.append(actions);
        }
        list.append(row);
      });
      target.replaceChildren(list);
    } catch (error) { target.textContent = error.message || "Не удалось выполнить поиск."; }
  }

  async function loadAdminTopUsers() {
    const target = $("#admin-top-users");
    if (!target || !S.admin) return;
    target.textContent = "Загружаем рейтинг…";
    try {
      const sort = $("#admin-top-sort") ? $("#admin-top-sort").value : "followers";
      const data = await biblioApi("/api/admin/top-users?sort=" + encodeURIComponent(sort));
      const users = data.users || [];
      if (!users.length) { target.textContent = "Пока нет данных для рейтинга."; return; }
      const table = document.createElement("table"); table.style.width = "100%"; table.style.borderCollapse = "collapse";
      const head = document.createElement("tr");
      ["#", "Пользователь", "Подписчики", "Книги", "Фото"].forEach(label => { const th=adminText("th",label); th.style.textAlign="left"; th.style.padding="8px"; head.append(th); });
      const thead=document.createElement("thead"); thead.append(head); table.append(thead);
      const tbody=document.createElement("tbody");
      users.forEach((user,index)=>{
        const tr=document.createElement("tr");
        [String(index+1),user.display_name||"Без имени",String(Number(user.followers_count||0)),String(Number(user.books_count||0)),String(Number(user.photos_count||0))].forEach(value=>{const td=adminText("td",value);td.style.padding="8px";tr.append(td);});
        tbody.append(tr);
      });
      table.append(tbody); target.replaceChildren(table);
    } catch(error) { target.textContent = error.message || "Не удалось загрузить рейтинг."; }
  }

  async function loadAdminReports() {
    const target = $("#admin-reports-list"), count = $("#admin-reports-count");
    if (!target || !S.admin) return;
    target.textContent = "Загружаем жалобы…";
    try {
      const data = await biblioApi("/api/admin/reports");
      const reports = data.reports || [];
      if (count) count.textContent = "Всего обращений: " + reports.length + " · отображаются последние 100";
      if (!reports.length) { target.textContent = "Новых жалоб пока нет."; return; }
      const list=document.createElement("div"); list.style.display="grid"; list.style.gap="10px";
      reports.forEach(report=>{
        const card=document.createElement("article"); card.className="card"; card.style.padding="12px"; card.style.cursor="default";
        const kind=report.target_type==="user"?"Аккаунт":report.target_type==="book"?"Книга":report.target_type==="photo"?"Фотография":"Объект";
        card.append(adminText("strong",kind+" · "+(report.target_title||"Объект удалён")));
        card.append(adminText("div","Причина: "+(report.reason||"Не указана")));
        if(report.details) card.append(adminText("p",report.details));
        card.append(adminText("small","Отправитель: "+(report.reporter||"Неизвестен")+" · "+(report.created_at?new Date(report.created_at).toLocaleString("ru-RU"):"Дата неизвестна"),"mu"));
        card.append(adminText("small","Статус: "+(report.status||"new"),"mu"));
        const actions=document.createElement("div"); actions.className="row"; actions.style.gap="8px"; actions.style.marginTop="10px";
        [["reviewed","Отметить рассмотренной"],["dismissed","Отклонить"]].forEach(([status,label])=>{
          const button=adminText("button",label,"btn o"); button.type="button"; button.setAttribute("data-admin-report-status",status); button.setAttribute("data-admin-report-id",String(report.id)); actions.append(button);
        });
        card.append(actions); list.append(card);
      });
      target.replaceChildren(list);
    } catch(error) { target.textContent = error.message || "Не удалось загрузить жалобы."; }
  }

  async function deleteAdminItem(kind, rawId) {
    const id = Number(rawId);
    if (!S.admin || !Number.isSafeInteger(id) || id <= 0 || !["users","books","photos"].includes(kind)) return;
    const labels = {users:"аккаунт пользователя вместе с его опубликованными книгами и фотографиями",books:"книгу",photos:"фотографию"};
    if (!confirm("Удалить " + labels[kind] + " #" + id + "? Это действие нельзя отменить.")) return;
    try {
      await biblioApi("/api/admin/" + kind + "/" + id, {method:"DELETE"});
      toast("Объект удалён.");
      if (kind === "users") await loadAdminUsers(adminUsersOffset);
      if ($("#admin-search-query") && $("#admin-search-query").value.trim().length >= 2) await loadAdminSearch($("#admin-search-query").value);
      await loadAdminTopUsers();
      await loadAdminReports();
    } catch(error) { toast(error.message || "Не удалось удалить объект."); }
  }
  async function updateAdminReport(reportId, status) {
    try {
      await biblioApi("/api/admin/reports/" + encodeURIComponent(reportId), {method:"PATCH",body:JSON.stringify({status})});
      toast("Статус жалобы обновлён.");
      await loadAdminReports();
    } catch(error) { toast(error.message || "Не удалось обновить жалобу."); }
  }

  function loadAdminDashboard() { loadAdminUsers(0); loadAdminTopUsers(); loadAdminReports(); }

  document.addEventListener("change", event => {
    if (event.target && event.target.id === "admin-top-sort") loadAdminTopUsers();
  });

  document.addEventListener("submit", event => {
    if (event.target && event.target.id === "book-review-form") {
      event.preventDefault();
      const form=event.target, bookId=form.getAttribute("data-book-review-id"), content=new FormData(form).get("content");
      if (!currentUser) { openAuth("login"); return; }
      biblioApi("/api/books/"+encodeURIComponent(bookId)+"/reviews",{method:"POST",body:jsonBody({content:String(content||"").trim()})})
        .then(async()=>{toast("Отзыв опубликован.");await openBook(bookId);})
        .catch(error=>toast(error.message||"Не удалось опубликовать отзыв."));
      return;
    }
    if (event.target && event.target.id === "biblio-message-form") { sendDirectMessage(event); return; }
    if (!event.target || event.target.id !== "admin-search-form") return;
    event.preventDefault();
    loadAdminSearch($("#admin-search-query") ? $("#admin-search-query").value : "");
  });
  async function loadRemoteDataAfterProfileChange() {
    const result = await biblioApi("/api/achievements");
    serverAchievements = result.achievements || [];
  }

  document.addEventListener("submit", async event => {
    const form = event.target;
    if (form.id === "photo-page-form") {
      event.preventDefault();
      if (!currentUser) { openAuth("login"); toast("Войдите, чтобы публиковать фотографии."); return; }
      const data=new FormData(form), input=$("#photoPageFile"), image=input?.dataset.data||"";
      if(!image){toast("Выберите фотографию.");return;}
      if(image.length>560000){toast("Фотография должна быть до 400 КБ.");return;}
      try {
        await biblioApi("/api/photographers/photos",{method:"POST",body:jsonBody({title:String(data.get("title")||"").trim(),description:String(data.get("description")||""),category:String(data.get("category")||"Другое"),tags:[],image_data:image})});
        await loadAccountData(); S.view="photos"; render(); toast("Фотография опубликована в фотоленте.");
      } catch(error) { toast(error.message||"Не удалось опубликовать фотографию."); }
      return;
    }
    if (form.id === "biblio-auth-form") {
      event.preventDefault();
      const data = new FormData(form);
      const isRegister = !!data.get("display_name");
      const payload = {
        email: String(data.get("email") || "").trim(),
        password: String(data.get("password") || "")
      };
      if (isRegister) payload.display_name = String(data.get("display_name") || "").trim();
      try {
        const result = await biblioApi(isRegister ? "/api/register" : "/api/login", { method: "POST", body: jsonBody(payload) });
        if (result.verification_required) {
          showVerification(result.email || payload.email);
          return;
        }
        closeAll();
        await finishLogin(result.user);
      } catch (error) { toast(error.message); }
      return;
    }
    if (form.id === "biblio-verify-form") {
      event.preventDefault();
      const code = new FormData(form).get("code");
      try {
        const result = await biblioApi("/api/verify-email", { method: "POST", body: jsonBody({ email: pendingVerifyEmail, code: String(code || "").trim() }) });
        closeAll();
        await finishLogin(result.user);
      } catch (error) { toast(error.message); }
    }
  });

  document.addEventListener("submit", async event => {
    if (event.target.id !== "publishForm") return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (!currentUser) {
      closeAll();
      openAuth("login");
      toast("Войди в аккаунт, чтобы публиковать материалы.");
      return;
    }
    const form = event.target;
    const data = new FormData(form);
    const title = String(data.get("title") || "").trim();
    try {
      if (data.has("content")) {
        const content = String(data.get("content") || "").trim();
        const bookStatus = form.dataset.bookStatus || "published";
        if (bookStatus === "published" && content.length < 80) throw new Error("Добавьте текст книги (не менее 80 символов).");
        const chunks = content ? content.split(/\r?\n\s*(?=Глава\s+\d+\b)/i).map(part => part.trim()).filter(Boolean) : [];
        const chapters = chunks.map((part, index) => {
          const lines = part.split(/\r?\n/);
          const heading = lines[0].match(/^Глава\s+\d+\s*[:—-]?\s*(.*)$/i);
          const chapterTitle = heading ? lines.shift().trim() : "Глава " + (index + 1);
          const chapterContent = lines.join("\n").trim() || (heading ? "" : part);
          return {title: chapterTitle, content: chapterContent};
        }).filter(chapter => chapter.content.length > 0);
        if (bookStatus === "published" && !chapters.length) throw new Error("Добавьте текст хотя бы одной главы.");
        if (bookStatus === "published" && chapters.some(chapter => !chapter.content.trim())) throw new Error("Заполните все главы перед публикацией.");
        const bookId = form.dataset.bookId || "";
        const result = await biblioApi(bookId ? "/api/books/" + encodeURIComponent(bookId) : "/api/books", {
          method: bookId ? "PUT" : "POST",
          body: jsonBody({
            title,
            author: currentUser.display_name,
            genre: String(data.get("genre") || "Другое"),
            age_rating: "12+",
            description: String(data.get("description") || ""),
            cover_data: $("#bookCoverFile")?.dataset.data || form.dataset.existingCover || "",
            language: "Русский",
            tags: [],
            status: bookStatus,
            chapters
          })
        });
        closeAll();
        await loadAccountData();
        installPrivateViews();
        await loadCommunityUsers();
        await loadCommunityFeed();
        await loadNotificationBadge();
        S.view = "create";
        render();
        try { localStorage.removeItem("biblio_book_autosave_" + (bookId || "new")); } catch(error) {}
        toast(bookStatus === "draft" ? "Черновик сохранён." : "Книга опубликована в каталоге.");
      } else {
        const input = $("#photoFile");
        const image = input?.dataset.data || "";
        if (!image) throw new Error("Выберите фотографию.");
        if (image.length > 560000) throw new Error("Фото должно быть не больше 400 КБ. Уменьшите размер файла.");
        await biblioApi("/api/photographers/photos", {
          method: "POST",
          body: jsonBody({
            title,
            description: String(data.get("description") || ""),
            category: String(data.get("category") || "Другое"),
            tags: [],
            image_data: image
          })
        });
        closeAll();
        await loadAccountData();
        S.view = "photos";
        render();
        toast("Фотография сохранена в MongoDB и опубликована.");
      }
    } catch (error) { toast(error.message); }
  }, true);

  document.addEventListener("change", event => {
    if (event.target && event.target.id === "photoPageFile") {
      const input=event.target, file=input.files && input.files[0], preview=$("#photo-page-preview");
      if(!file)return;
      if(!["image/jpeg","image/png","image/webp"].includes(file.type)){input.value="";delete input.dataset.data;toast("Поддерживаются JPG, PNG и WebP.");return;}
      if(file.size>410000){input.value="";delete input.dataset.data;toast("Фотография должна быть до 400 КБ.");return;}
      const reader=new FileReader();
      reader.onload=()=>{input.dataset.data=reader.result;if(preview){preview.replaceChildren();const image=document.createElement("img");image.src=reader.result;image.alt="Предпросмотр фотографии";image.style.maxWidth="100%";image.style.maxHeight="320px";image.style.objectFit="contain";image.style.borderRadius="12px";preview.append(image);}};
      reader.readAsDataURL(file);
      return;
    }
    if (event.target.id === "photoFile") {
      const file = event.target.files?.[0];
      if (file && file.size > 410000) {
        event.target.value = "";
        delete event.target.dataset.data;
        toast("Фотография должна быть до 400 КБ.");
      }
    }
  }, true);

  document.addEventListener("click", async event => {
    const saveProfile = event.target.closest("[data-saveprof]");
    if (saveProfile) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!currentUser) return openAuth("login");
      try {
        const result = await biblioApi("/api/account", {
          method: "PATCH",
          body: jsonBody({
            display_name: $("#nm").value.trim(),
            email: currentUser.email,
            bio: $("#bio").value.trim(),
            avatar_url: currentUser.avatar_url || ""
          })
        });
        currentUser = result.user;
        S.me = currentUser.display_name;
        S.bio = currentUser.bio || "";
        await loadRemoteDataAfterProfileChange();
        render();
        toast("Профиль обновлён");
      } catch (error) { toast(error.message); }
      return;
    }
  }, true);

  document.addEventListener("click", event => {
    const compose = event.target.closest("[data-compose]");
    if (compose && !currentUser) {
      event.preventDefault();
      event.stopImmediatePropagation();
      openAuth("login");
      toast("Сначала войди в аккаунт.");
    }
  }, true);

  const originalSaveText = save;
  // The existing save() persists the prototype's local cache. Its wrapper is intentionally
  // installed through the global event pipeline; all state-changing UI actions schedule sync.

  document.addEventListener("click", event => {
    const link = event.target.closest("[data-go]");
    if (!link || !currentUser) return;
    const target = link.getAttribute("data-go");
    if (target !== "ach" && target !== "profile") return;
    setTimeout(async () => {
      try {
        const [ach, games] = await Promise.all([
          biblioApi("/api/achievements"),
          biblioApi("/api/my/games")
        ]);
        serverAchievements = ach.achievements || [];
        serverGames = games.games || [];
        if (S.view === target) render();
      } catch (error) { console.warn("Profile refresh:", error.message); }
    }, 0);
  });

  document.addEventListener("click", async event => {
    if (event.target.closest("[data-admin-users-refresh]")) { loadAdminUsers(0); return; }
    if (event.target.closest("[data-notifications-read]")) { markNotificationsRead(); return; }
    const startMessage = event.target.closest("[data-message-start]");
    if (startMessage) { const peerId = startMessage.getAttribute("data-message-start"); S.view = "messages"; render(); setTimeout(() => loadMessageThread(peerId), 0); return; }
    const messagePeer = event.target.closest("[data-message-peer]");
    if (messagePeer) { loadMessageThread(messagePeer.getAttribute("data-message-peer")); return; }
    if (event.target.closest("[data-message-open]")) { const peer = $("#biblio-message-peer"); loadMessageThread(peer ? peer.value : ""); return; }
    if (event.target.closest('[data-go="messages"]')) setTimeout(loadMessageConversations, 0);
    if (event.target.closest("[data-photo-upload-page]")) { S.view="photo-upload"; render(); return; }
    if (event.target.closest('[data-go="authors"]')) setTimeout(loadCommunityUsers, 0);
    if (event.target.closest('[data-go="club"]')) setTimeout(loadCommunityFeed, 0);
    if (event.target.closest('[data-go="lib"]')) setTimeout(loadReadingDashboard, 0);
    if (event.target.closest("[data-community-feed-refresh]")) { loadCommunityFeed(); return; }
    if (event.target.closest('[data-go="notifications"]')) setTimeout(loadNotifications, 0);
    if (event.target.closest("[data-go]")) setTimeout(loadNotificationBadge, 0);
    if (event.target.closest("[data-admin-top-refresh]")) { loadAdminTopUsers(); return; }
    if (event.target.closest("[data-book-publish]")) { const form=$("#publishForm"); if(form) form.dataset.bookStatus="published"; return; }
    if (event.target.closest("[data-book-draft]")) {
      const form=$("#publishForm");
      if(form){form.dataset.bookStatus="draft";form.requestSubmit();}
      return;
    }
    const openOwnedBook=event.target.closest("[data-book-open]");
    if(openOwnedBook){openBook(openOwnedBook.getAttribute("data-book-open"));return;}
    const editBook=event.target.closest("[data-edit-book]");
    if(editBook){openBookEditor(editBook.getAttribute("data-edit-book"));return;}
    const deleteDraft=event.target.closest("[data-delete-draft]");
    if(deleteDraft){
      const id=deleteDraft.getAttribute("data-delete-draft");
      if(!confirm("Удалить этот черновик?"))return;
      try{await biblioApi("/api/books/"+encodeURIComponent(id),{method:"DELETE"});await loadAccountData();S.view="create";render();toast("Черновик удалён.");}
      catch(error){toast(error.message||"Не удалось удалить черновик.");}
      return;
    }
    const ratingButton = event.target.closest("[data-book-rating]");
    if (ratingButton) {
      const bookId=ratingButton.getAttribute("data-book-rating-id"), rating=Number(ratingButton.getAttribute("data-book-rating"));
      if (!currentUser) { openAuth("login"); return; }
      try { await biblioApi("/api/books/"+encodeURIComponent(bookId)+"/rating",{method:"POST",body:jsonBody({rating})}); toast("Оценка сохранена."); await openBook(bookId); }
      catch(error) { toast(error.message||"Не удалось сохранить оценку."); }
      return;
    }
    const reviewDelete = event.target.closest("[data-book-review-delete]");
    if (reviewDelete) {
      const bookId=reviewDelete.getAttribute("data-book-review-delete");
      if (!confirm("Удалить ваш отзыв?")) return;
      try { await biblioApi("/api/books/"+encodeURIComponent(bookId)+"/reviews",{method:"DELETE"}); toast("Отзыв удалён."); await openBook(bookId); }
      catch(error) { toast(error.message||"Не удалось удалить отзыв."); }
      return;
    }
    const profileButton = event.target.closest("[data-admin-user-profile]");
    if (profileButton) { loadAdminUserDetail(profileButton.getAttribute("data-admin-user-profile")); return; }
    const deleteButton = event.target.closest("[data-admin-delete-type]");
    if (deleteButton) { deleteAdminItem(deleteButton.getAttribute("data-admin-delete-type"), deleteButton.getAttribute("data-admin-delete-id")); return; }
    if (event.target.closest("[data-admin-reports-refresh]")) { loadAdminReports(); return; }
    const reportButton = event.target.closest("[data-admin-report-status]");
    if (reportButton) { updateAdminReport(reportButton.getAttribute("data-admin-report-id"), reportButton.getAttribute("data-admin-report-status")); return; }
    const adminLink = event.target.closest('[data-go="admin"]');
    if (adminLink && S.admin) setTimeout(loadAdminDashboard, 0);
  });

  async function initAccountIntegration() {
    try {
      const me = await biblioApi("/api/me");
      currentUser = me.user || null;
      if (currentUser) {
        S.me = currentUser.display_name || "Участник";
        S.bio = currentUser.bio || "";
        S.admin = String(currentUser.email || "").trim().toLowerCase() === "daniill07032009@gmail.com";
        await loadAccountData();
        await loadCommunityUsers();
        await loadCommunityFeed();
        await loadNotificationBadge();
      } else {
        await loadPublicContent();
        installPrivateViews();
        await loadCommunityUsers();
        installCommunityFeedView();
        render();
      }
    } catch (error) {
      console.warn("Biblio account init:", error.message);
      await loadPublicContent().catch(() => {});
      render();
    }
  }

  initAccountIntegration();
})();