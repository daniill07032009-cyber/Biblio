async function withAdminButton(button, action) {
  if (!button || button.disabled || button.dataset.actionPending === "true") return;
  button.dataset.actionPending = "true";
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try { return await action(); }
  finally {
    if (button.isConnected) {
      button.disabled = false;
      button.removeAttribute("aria-busy");
      delete button.dataset.actionPending;
    }
  }
}
function showAdminAccessDenied(message) {
  const stats = document.querySelector("#admin-stats");
  const search = document.querySelector("#admin-search-results");
  const reports = document.querySelector("#admin-reports");
  if (stats) stats.replaceChildren();
  if (search) search.replaceChildren(createElement("p","admin-access-denied",message));
  if (reports) reports.replaceChildren();
}
let adminReportsCache = [];
let adminReportFilter = "new";
function renderAdminStats(counts) {
  const target=document.querySelector("#admin-stats"); if(!target)return;
  target.replaceChildren();
  [["Пользователи",counts.users,"аккаунтов"],["Книги",counts.books,"публикаций"],["Фотографии",counts.photos,"работ"],["Новые жалобы",counts.reports,"требуют внимания"],["Рассмотрено",counts.reviewed,"жалоб"],["Отклонено",counts.dismissed,"жалоб"]].forEach(([label,value,note])=>{
    const card=createElement("article","admin-stat-card");
    card.append(createElement("span","",label),createElement("strong","",String(value ?? 0)),createElement("small","",note));
    target.append(card);
  });
}
function renderAdminSearch(results) {
  const target=document.querySelector("#admin-search-results"); if(!target)return;
  target.replaceChildren();
  if(!results.length){target.append(createElement("p","admin-empty","Ничего не найдено."));return;}
  results.forEach(item=>{
    const row=createElement("article","admin-result");
    const info=createElement("div","admin-result-info");
    const kind={user:"Аккаунт",book:"Книга",photo:"Фотография"}[item.type]||item.type;
    info.append(createElement("span","admin-result-kind",kind+" · #"+item.id));
    if(item.type==="user"){
      const avatarLink=createElement("a","admin-user-avatar-link");
      avatarLink.href="/users/"+encodeURIComponent(item.id);
      avatarLink.setAttribute("aria-label","Открыть профиль "+(item.title||"пользователя"));
      const avatar=createElement("span","admin-user-avatar");
      const fallback=(item.title||"B").trim().charAt(0).toLocaleUpperCase("ru")||"B";
      if(item.avatar_url){const image=document.createElement("img");image.src=item.avatar_url;image.alt="";image.loading="lazy"; image.decoding = "async";image.addEventListener("error",()=>{avatar.replaceChildren();avatar.textContent=fallback;},{once:true});avatar.append(image);}else avatar.textContent=fallback;
      avatarLink.append(avatar);info.prepend(avatarLink);
    }
    info.append(createElement("strong","",item.title||"Без названия"));
    info.append(createElement("small","",item.subtitle||""));
    row.append(info);
    if(item.type==="user") { const openProfile=createElement("a","button button--secondary admin-open-profile","Открыть профиль"); openProfile.href="/users/"+encodeURIComponent(item.id); openProfile.setAttribute("aria-label","Открыть профиль пользователя "+(item.title||item.id)); row.append(openProfile); }
    const remove=createElement("button","button button--danger admin-delete",item.type==="user"?"Удалить аккаунт":"Удалить");
    remove.type="button";
    remove.addEventListener("click",async()=>{
      const label=item.type==="user"?"аккаунт пользователя":item.type==="book"?"книгу":"фотографию";
      if(!await askForConfirmation("Удалить "+label+" «"+(item.title||"")+"»? Это действие нельзя отменить.","Подтверждение удаления","Удалить"))return;
      await withAdminButton(remove,async()=>{
      try{
        await api("/api/admin/"+(item.type==="user"?"users":item.type==="book"?"books":"photos")+"/"+item.id,{method:"DELETE"});
        showToast("Объект удалён.");
        await loadAdminPage();
        const q=document.querySelector("#admin-search-input").value.trim();
        if(q.length>=2){const data=await api("/api/admin/search?q="+encodeURIComponent(q));renderAdminSearch(data.results);}
      }catch(error){showToast(error.message);}
      });
    });
    row.append(remove);target.append(row);
  });
}
function renderAdminReports() {
  const target=document.querySelector("#admin-reports");if(!target)return;
  target.replaceChildren();
  const reports=adminReportFilter==="all"?adminReportsCache:adminReportsCache.filter(report=>report.status===adminReportFilter);
  if(!reports.length){target.append(createElement("p","admin-empty",adminReportFilter==="new"?"Новых жалоб нет — очередь чистая.":"В этом разделе пока нет жалоб."));return;}
  reports.forEach(report=>{
    const row=createElement("article","admin-report");
    const details=createElement("div","admin-report-info");
    const reason={spam:"Спам или мошенничество",abuse:"Оскорбления или травля",copyright:"Нарушение авторских прав",inappropriate:"Неприемлемый контент",fraud:"Обман или вредоносные действия",other:"Другая проблема"}[report.reason]||report.reason;
    const kind={book:"Книга",photo:"Фотография",user:"Аккаунт",site:"Сайт"}[report.target_type]||"Объект";
    const statusLabel={new:"Новая",reviewed:"Рассмотрена",dismissed:"Отклонена"}[report.status]||report.status;
    details.append(createElement("span","admin-report-meta",kind+" · #"+(report.target_id||"—")+" · "+statusLabel));
    details.append(createElement("strong","",reason));
    if(report.target_title)details.append(createElement("span","admin-report-target","Объект: "+report.target_title));
    if(report.target_type==="user"&&report.target_id){
      const profileLink=createElement("a","admin-report-user-profile");
      profileLink.href="/users/"+encodeURIComponent(report.target_id);
      profileLink.setAttribute("aria-label","Открыть профиль пользователя "+(report.target_title||report.target_id));
      const avatar=createElement("span","admin-user-avatar");
      const fallback=(report.target_title||"B").trim().charAt(0).toLocaleUpperCase("ru")||"B";
      if(report.target_avatar_url){const image=document.createElement("img");image.src=report.target_avatar_url;image.alt="";image.loading="lazy"; image.decoding = "async";image.addEventListener("error",()=>{avatar.replaceChildren();avatar.textContent=fallback;},{once:true});avatar.append(image);}else avatar.textContent=fallback;
      profileLink.append(avatar,createElement("span","","Открыть профиль"));
      details.append(profileLink);
    }
    details.append(createElement("p","",report.details||"Описание не добавлено."));
    details.append(createElement("small","", "Отправитель: "+(report.reporter||("аккаунт #"+report.reporter_id))+" · "+(report.created_at?new Date(report.created_at).toLocaleString("ru-RU"):"Дата не указана")));
    const controls=createElement("div","admin-report-actions");
    const locate=createElement("button","button button--secondary","Найти объект");locate.type="button";
    locate.disabled=report.target_type==="site";
    locate.addEventListener("click",()=>{
      const input=document.querySelector("#admin-search-input");input.value=String(report.target_id||"");input.dispatchEvent(new Event("input",{bubbles:true}));
      document.querySelector("#admin-search-section").scrollIntoView({behavior:"smooth",block:"start"});
    });
    controls.append(locate);
    if(report.status!=="reviewed"){
      const reviewed=createElement("button","button button--secondary","Рассмотрено");reviewed.type="button";
      reviewed.addEventListener("click",()=>withAdminButton(reviewed,async()=>{try{await api("/api/admin/reports/"+report.id,{method:"PATCH",body:JSON.stringify({status:"reviewed"})});await loadAdminPage();}catch(error){showToast(error.message);}}));
      controls.append(reviewed);
    }
    if(report.status!=="dismissed"){
      const dismiss=createElement("button","button button--secondary","Отклонить");dismiss.type="button";
      dismiss.addEventListener("click",()=>withAdminButton(dismiss,async()=>{try{await api("/api/admin/reports/"+report.id,{method:"PATCH",body:JSON.stringify({status:"dismissed"})});await loadAdminPage();}catch(error){showToast(error.message);}}));
      controls.append(dismiss);
    }
    if(["user","book","photo"].includes(report.target_type)){
      const remove=createElement("button","button button--danger admin-delete","Удалить объект");remove.type="button";
      remove.addEventListener("click",async()=>{
        const route={user:"users",book:"books",photo:"photos"}[report.target_type];
        if(!await askForConfirmation("Удалить объект, на который поступила жалоба? Это действие нельзя отменить.","Удаление по жалобе","Удалить"))return;
        await withAdminButton(remove,async()=>{
          try{await api("/api/admin/"+route+"/"+report.target_id,{method:"DELETE"});await loadAdminPage();showToast("Объект удалён.");}
          catch(error){showToast(error.message);}
        });
      });
      controls.append(remove);
    }
    row.append(details,controls);target.append(row);
  });
}
function renderAdminTopUsers(users, metric) {
  const target=document.querySelector("#admin-top-users");
  const count=document.querySelector("#admin-top-count");
  if(!target)return;
  target.replaceChildren();
  if(count)count.textContent="Показано "+users.length+" из "+(users.length===100?"100+":"всех доступных");
  if(!users.length){target.append(createElement("p","admin-empty","Пока нет аккаунтов для рейтинга."));return;}
  users.forEach((person,index)=>{
    const row=createElement("article","admin-top-user");
    const rank=createElement("span","admin-top-rank",String(index+1).padStart(2,"0"));
    const profile=createElement("a","admin-top-profile");
    profile.href="/users/"+encodeURIComponent(person.id);
    profile.setAttribute("aria-label","Открыть профиль "+person.display_name);
    const avatar=createElement("span","admin-user-avatar");
    const fallback=(person.display_name||"B").trim().charAt(0).toLocaleUpperCase("ru")||"B";
    if(person.avatar_url){
      const image=document.createElement("img");image.src=person.avatar_url;image.alt="";image.loading="lazy"; image.decoding = "async";
      image.addEventListener("error",()=>{avatar.replaceChildren();avatar.textContent=fallback;},{once:true});avatar.append(image);
    }else avatar.textContent=fallback;
    const identity=createElement("span","admin-top-identity");
    identity.append(createElement("strong","",person.display_name||("Аккаунт #"+person.id)),createElement("small","admin-top-email",person.email||"Почта не указана"),createElement("small","","Аккаунт #"+person.id));
    profile.append(avatar,identity);
    const metrics=createElement("div","admin-top-metrics");
    [["Подписчики",person.followers_count],["Книги",person.books_count],["Фото",person.photos_count],["Подписки",person.following_count]].forEach(([label,value])=>{
      const item=createElement("span","admin-top-metric");
      item.append(createElement("strong","",String(value||0)),createElement("small","",label));metrics.append(item);
    });
    const score=createElement("span","admin-top-score",metric==="popularity"?"Очки: "+(person.popularity_score||0):"");
    row.append(rank,profile,metrics,score);
    target.append(row);
  });
}
async function loadAdminTopUsers(){
  const target=document.querySelector("#admin-top-users");if(!target)return;
  target.replaceChildren(createElement("p","admin-empty","Загружаем топ-100 аккаунтов…"));
  const metric=document.querySelector("#admin-top-sort")?.value||"followers";
  try{
    const data=await api("/api/admin/top-users?sort="+encodeURIComponent(metric));
    renderAdminTopUsers(data.users||[],metric);
  }catch(error){target.replaceChildren(createElement("p","admin-access-denied",error.message));}
}
async function loadAdminReports() {
  const target=document.querySelector("#admin-reports");if(!target)return;
  target.replaceChildren(createElement("p","admin-empty","Загрузка жалоб…"));
  try{const {reports}=await api("/api/admin/reports");adminReportsCache=reports||[];renderAdminReports();}
  catch(error){target.replaceChildren(createElement("p","admin-access-denied",error.message));}
}
async function loadAdminPage() {
  try{
    const {counts}=await api("/api/admin/me");renderAdminStats(counts);await Promise.all([loadAdminReports(),loadAdminTopUsers()]);
    const stamp=document.querySelector("#admin-last-updated");if(stamp)stamp.textContent="Последнее обновление: "+new Date().toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit"});
  }catch(error){showAdminAccessDenied(error.message);}
}
document.querySelector("#admin-search-input")?.addEventListener("input",()=>{
  const input=document.querySelector("#admin-search-input"),target=document.querySelector("#admin-search-results");
  if(input.value.trim().length<2){target.replaceChildren(createElement("p","admin-empty","Введи минимум два символа для поиска."));return;}
  window.clearTimeout(window.adminSearchTimer);
  window.adminSearchTimer=window.setTimeout(async()=>{try{const data=await api("/api/admin/search?q="+encodeURIComponent(input.value.trim()));renderAdminSearch(data.results);}catch(error){target.replaceChildren(createElement("p","admin-access-denied",error.message));}},250);
});
document.querySelector("#admin-refresh-reports")?.addEventListener("click",loadAdminPage);
document.querySelector("#admin-top-refresh")?.addEventListener("click",loadAdminTopUsers);
document.querySelector("#admin-top-sort")?.addEventListener("change",loadAdminTopUsers);
document.querySelector("#admin-refresh-all")?.addEventListener("click",loadAdminPage);
document.querySelectorAll("[data-admin-report-filter]").forEach(button=>button.addEventListener("click",()=>{
  adminReportFilter=button.dataset.adminReportFilter;
  document.querySelectorAll("[data-admin-report-filter]").forEach(item=>{const active=item===button;item.classList.toggle("is-active",active);item.setAttribute("aria-pressed",String(active));});
  renderAdminReports();
}));
