(() => {
"use strict";
const st={dnd:[],dg:null,dm:[],after:0,uid:null,bunker:[],br:null,chess:[],cr:null,sel:null,timer:null};
const $=s=>document.querySelector(s), esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const api=async(p,m="GET",b=null)=>{const r=await fetch(p,{method:m,credentials:"same-origin",headers:b?{"Content-Type":"application/json"}:{},body:b?JSON.stringify(b):undefined});const d=await r.json().catch(()=>({}));if(!r.ok)throw Error(d.error||"Ошибка запроса");return d};
const say=m=>window.toast?window.toast(m):alert(m);
const races=["Человек","Эльф","Высший эльф","Лесной эльф","Дроу","Полуэльф","Дварф","Холмовой дварф","Горный дварф","Дуэргар","Халфлинг","Легконогий халфлинг","Коренастый халфлинг","Гном","Лесной гном","Скальный гном","Глубинный гном","Полуорк","Орк","Тифлинг","Аасимар","Драконорождённый","Гитъянки","Гитцерай","Табакси","Кенку","Ааракокра","Генази воздуха","Генази воды","Генази земли","Генази огня","Голиаф","Фирболг","Сатир","Кентавр","Минотавр","Леонин","Тритон","Локсодон","Ведалкен","Симик-гибрид","Калаштар","Перевёртыш","Шифтер","Варфорджед","Черепаха-тортл","Грунг","Харенгон","Аулин","Фея","Плазмоид","Автогном","Возрождённый","Дампир","Хексблад","Астральный эльф","Арлинг","Хобгоблин","Багбир","Кобольд","Гоблин","Юань-ти","Ящеролюд","Тэнгу","Огненный генази","Морской эльф","Эладрин","Морской полуэльф","Крылатый тифлинг","Сумеречный эльф"];
const box=(h,b)=>`<section class="card" style="cursor:default;margin:12px 0"><h2 style="margin-top:0">`+h+`</h2>`+b+`</section>`;
const tabs=()=>`<div class="tabs"><button data-on-tab="dnd">D&D</button><button data-on-tab="bunker">BunkerOnline</button><button data-on-tab="chess">Шахматы</button></div>`;
function poll(fn,ms){clearInterval(st.timer);if(fn)st.timer=setInterval(()=>{if(S.view==="games")fn().catch(()=>{})},ms||2500)}
async function loadD(){const z=await Promise.all([api("/api/games"),api("/api/my/games"),api("/api/me")]);st.uid=z[2].user?Number(z[2].user.id):null;const map=new Map();[...(z[0].games||[]),...(z[1].games||[])].filter(x=>x.catalog_game_slug==="dnd").forEach(x=>map.set(x.id,x));st.dnd=[...map.values()]}
async function openD(id){const x=await api("/api/games/"+id),m=await api("/api/games/"+id+"/messages");st.dg=x.game;st.dm=m.messages||[];st.after=st.dm.reduce((a,x)=>Math.max(a,x.id),0);draw()}
async function syncD(){if(!st.dg)return;const [x,m]=await Promise.all([api("/api/games/"+st.dg.id),api("/api/games/"+st.dg.id+"/messages?after="+st.after)]);st.dg=x.game;if(m.messages?.length){st.dm.push(...m.messages);st.after=st.dm.reduce((a,x)=>Math.max(a,x.id),st.after)}draw()}
async function loadB(){st.bunker=(await api("/api/bunker/rooms")).rooms||[]}
async function openB(code,join){if(join)await api("/api/bunker/rooms/"+code+"/join","POST",{});st.br=(await api("/api/bunker/rooms/"+code)).room;draw()}
async function syncB(){if(st.br){st.br=(await api("/api/bunker/rooms/"+st.br.code)).room;draw()}}
async function bAction(type,extra){st.br=(await api("/api/bunker/rooms/"+st.br.code+"/action","POST",Object.assign({type},extra||{}))).room;draw()}
async function loadC(){st.chess=(await api("/api/chess/rooms")).rooms||[]}
async function openC(code,join){if(join)await api("/api/chess/rooms/"+code+"/join","POST",{});st.cr=(await api("/api/chess/rooms/"+code)).room;st.sel=null;draw()}
async function syncC(){if(st.cr){st.cr=(await api("/api/chess/rooms/"+st.cr.code)).room;draw()}}
function dnd(){
 const g=st.dg;
 const rooms=st.dnd.map(x=>`<div class="card"><b>`+esc(x.name)+`</b><p class="mu">`+esc(x.description||"")+` · игроков: `+x.member_count+` · героев: `+x.hero_count+`</p><button class="btn sm" data-on="d-open" data-id="`+x.id+`">`+(x.is_member||x.is_owner?"Открыть":"Вступить")+`</button></div>`).join("")||`<p class="mu">Пока нет публичных кампаний.</p>`;
 const create=box("Создать кампанию",`<div class="row"><input id="d-name" placeholder="Название приключения"><input id="d-desc" placeholder="Описание"></div><div class="row"><select id="d-access"><option value="public">Публичная</option><option value="private">По коду</option></select><button class="btn" data-on="d-create">Создать — я Game Master</button></div>`);
 if(!g)return create+box("Кампании",`<div class="grid">`+rooms+`</div><div class="row"><input id="d-code" placeholder="Код приватной комнаты"><button class="btn o" data-on="d-code">Войти по коду</button></div>`);
 const gm=!!g.is_owner, heroes=g.heroes||[];
 const hero=heroes.find(x=>Number(x.user_id)===Number(st.uid));
 const heroUi=gm?`<p class="mu">Ведущий не создаёт персонажа. Игроки создают героев после вступления.</p>`:hero?`<div class="card"><b>`+esc(hero.name)+`</b> · `+esc(hero.race)+` · ур. `+hero.level+` · `+hero.xp+` XP<p class="mu">HP `+hero.hp+`/`+hero.max_hp+` · AC `+hero.armor_class+`</p></div>`:`<div class="row"><input id="d-hero" placeholder="Имя героя"><select id="d-race">`+races.map(x=>`<option>`+esc(x)+`</option>`).join("")+`</select><button class="btn" data-on="d-hero-create">Создать персонажа</button></div>`;
 const msgs=st.dm.map(x=>`<p><b>`+esc(x.display_name)+ (x.role==="gm"?" · GM":"")+`:</b> `+esc(x.message)+`</p>`).join("")||`<p class="mu">Журнал пуст.</p>`;
 const sessions=g.sessions||[];
 const activeSessions=sessions.filter(x=>Number(x.xp_awarded||0)===0&&heroes.some(h=>Number(h.user_id)===Number(x.user_id)));
 const remainingMs=activeSessions.length?Math.max(0,...activeSessions.map(x=>10800000-(Date.now()-Date.parse(x.created_at)))):0;
 const allStarted=heroes.length>0&&activeSessions.length===heroes.length;
 const readyToComplete=allStarted&&remainingMs<=0;
 const timeLabel=(()=>{const sec=Math.ceil(remainingMs/1000);return String(Math.floor(sec/3600)).padStart(2,"0")+":"+String(Math.floor(sec%3600/60)).padStart(2,"0")+":"+String(sec%60).padStart(2,"0")})();
 const sessionLabel=!activeSessions.length?"Начать трёхчасовую сессию":!allStarted?"Запустить для остальных героев":readyToComplete?"Завершить сессию · +100 XP героям":"До завершения "+timeLabel;
 const session=gm?(heroes.length?'<div class="row"><input id="d-session" placeholder="Название сессии"><button class="btn sm" data-on="d-session" '+(allStarted&&!readyToComplete?"disabled":"")+'>'+sessionLabel+'</button></div><p class="mu">Награда начисляется только после трёх часов реального времени. Активных сессий: '+activeSessions.length+' из '+heroes.length+'.</p>':'<p class="mu">Сначала игроки должны создать персонажей.</p>'):"";
 return `<div class="row"><h2>`+esc(g.name)+`</h2><button class="btn o sm" data-on="d-back">К комнатам</button></div>`+(gm&&g.access!=="public"?`<p class="mu">Код приглашения: <b>`+esc(g.join_code)+`</b> · сообщи его участникам вместе со своим ником</p>`:"")+box("Персонажи и участники",heroes.map(h=>`<div class="card"><b>`+esc(h.name)+`</b> · `+esc(h.race)+` · `+h.level+` ур. · `+h.xp+` XP</div>`).join("")+heroUi+session)+box("Журнал кампании",`<div style="max-height:260px;overflow:auto">`+msgs+`</div><div class="row"><input id="d-msg" placeholder="Сообщение мастера или действие героя" style="flex:1"><button class="btn sm" data-on="d-send">Отправить</button></div>`);
}
function bunker(){
 const r=st.br;
 const create=box("Создать лобби",`<div class="row"><select id="b-max">`+[4,5,6,8,10,12,16].map(x=>`<option>`+x+`</option>`).join("")+`</select><button class="btn" data-on="b-create">Создать</button></div><div class="row"><input id="b-code" placeholder="Код комнаты"><button class="btn o" data-on="b-join">Войти</button></div>`);
 const rooms=st.bunker.map(x=>`<div class="card"><b>`+x.code+`</b><p class="mu">`+esc(x.host_name)+` · `+x.member_count+`/`+x.max_players+`</p><button class="btn sm" data-on="b-open" data-code="`+x.code+`">Открыть</button></div>`).join("")||`<p class="mu">Открытых лобби нет.</p>`;
 if(!r)return create+box("Открытые лобби",`<div class="grid">`+rooms+`</div>`);
 const members=(r.members||[]).map(x=>`<p>`+esc(x.name)+` · `+(x.role==="host"?"Ведущий":x.ready?"Готов":"Ожидает")+` · `+(x.online?"В сети":"Не в сети")+`</p>`).join("");
 const cats=(r.my_cards||[]).map(x=>`<div class="card"><b>`+esc(x.category)+`</b><p>`+esc(x.label)+`: `+esc(x.value)+`</p><button class="btn sm" data-on="b-reveal" data-cat="`+esc(x.category)+`">Раскрыть</button></div>`).join("");
 const players=(r.players||[]).map(x=>`<div class="card"><b>`+esc(x.name)+`</b> · `+(x.alive===false?"Выбыл":"В игре")+`<p class="mu">`+(r.revealed_cards||[]).filter(c=>c.user_id===x.user_id).map(c=>esc(c.category)+": "+esc(c.value)).join("<br>")+`</p>`+(r.voting?.open&&x.alive!==false&&x.user_id!==r.my_user_id?`<button class="btn sm" data-on="b-vote" data-id="`+x.user_id+`">Голосовать против</button>`:"")+(r.is_host&&(r.voting?.tied_targets||[]).includes(x.user_id)?`<button class="btn sm" data-on="b-tiebreak" data-id="`+x.user_id+`">Решающий голос</button>`:"")+`</div>`).join("");
 const chat=(r.chat||[]).map(x=>`<p><b>`+esc(x.name)+`:</b> `+esc(x.text)+`</p>`).join("");
 const host=r.is_host, lobby=r.status==="lobby";
 const setup=lobby?`<div class="row"><button class="btn o" data-on="b-ready">`+(r.my_ready?"Не готов":"Готов")+`</button>`+(host?`<select id="b-scenario"><option value="classic">Классическая катастрофа</option><option value="nuclear">Ядерная зима</option><option value="zombie">Зомби-апокалипсис</option><option value="pandemic">Пандемия</option><option value="ice">Вечная мерзлота</option><option value="aliens">Вторжение извне</option><option value="eco">Экологический коллапс</option><option value="volcano">Супервулкан</option></select><select id="b-diff"><option value="easy">Лёгкая</option><option value="normal" selected>Обычная</option><option value="hard">Высокая</option><option value="extreme">Экстремальная</option></select><button class="btn" data-on="b-start">Начать игру</button>`:"")+`</div>`:"";
 return `<div class="row"><h2>Бункер · `+r.code+`</h2><button class="btn o sm" data-on="b-back">К лобби</button></div>`+box("Участники",members+setup)+(!lobby?box("Ваши секретные карты",cats)+box("Участники и голосование",players+(r.voting?.open?`<p>Голосов: `+Object.keys(r.voting.votes||{}).length+`</p>`+(host?`<button class="btn" data-on="b-resolve">Подвести итоги</button>`:""):host&&r.status==="started"?`<button class="btn" data-on="b-event">Событие</button><button class="btn" data-on="b-vote-start">Начать голосование</button>`:"")+esc(r.result||"")):"")+box("Чат",`<div style="max-height:180px;overflow:auto">`+chat+`</div><div class="row"><input id="b-msg" placeholder="Сообщение" style="flex:1"><button class="btn sm" data-on="b-chat">Отправить</button></div>`)+`<button class="btn o sm" data-on="b-leave">Покинуть комнату</button>`;
}
const piece={K:"♔",Q:"♕",R:"♖",B:"♗",N:"♘",P:"♙",k:"♚",q:"♛",r:"♜",b:"♝",n:"♞",p:"♟"};
function boardFen(f){return f.split(" ")[0].split("/").flatMap(row=>{let a=[];for(const c of row)if(/[1-8]/.test(c))for(let n=0;n<+c;n++)a.push("");else a.push(c);return a})}
function chess(){
 const r=st.cr;
 const rooms=st.chess.map(x=>`<div class="card"><b>`+esc(x.name)+`</b><p class="mu">`+esc(x.white_name)+` · `+x.code+`</p><button class="btn sm" data-on="c-join" data-code="`+x.code+`" `+(x.is_owner?"disabled":"")+`>Вступить</button></div>`).join("")||`<p class="mu">Нет ожидающих партий.</p>`;
 if(!r)return box("Создать партию",`<div class="row"><input id="c-name" placeholder="Название" value="Партия Biblio"><select id="c-time"><option>3+2</option><option>5+0</option><option selected>10+0</option><option>15+10</option></select><button class="btn" data-on="c-create">Создать комнату</button></div>`)+box("Ожидают соперника",`<div class="grid">`+rooms+`</div><div class="row"><input id="c-code" placeholder="Код комнаты"><button class="btn o" data-on="c-code">Войти по коду</button></div>`);
 const b=boardFen(r.fen),moves=r.legal_moves||[],cells=b.map((p,i)=>{const row=Math.floor(i/8),col=i%8,sq=String.fromCharCode(97+col)+(8-row),target=st.sel&&moves.some(m=>m.slice(0,2)===st.sel&&m.slice(2,4)===sq);return `<button class="ch-online-sq `+((row+col)%2?"dark":"light")+` `+(st.sel===sq?"sel ":"")+``+(target?"target":"")+`" data-sq="`+sq+`">`+(piece[p]||"")+`</button>`}).join("");
 const clock=x=>Math.floor((x||0)/60000)+":"+String(Math.floor((x||0)/1000)%60).padStart(2,"0");
 return `<div class="row"><h2>`+esc(r.name)+` · `+r.code+`</h2><button class="btn o sm" data-on="c-back">К списку</button></div>`+box("Партия",`<div class="row"><b>♔ `+esc(r.white.name)+`</b><span class="tag">`+clock(r.clock?.white_ms)+`</span><b>♚ `+esc(r.black.name||"Ожидание соперника")+`</b><span class="tag">`+clock(r.clock?.black_ms)+`</span></div><p class="mu">`+(r.status==="waiting"?"Ожидаем соперника":r.status==="finished"?esc(r.result):r.is_my_turn?"Ваш ход":"Ход соперника")+(r.check?" · Шах!":"")+`</p><div class="ch-online-board">`+cells+`</div><p class="mu">`+(r.moves||[]).map(x=>esc(x.san)).join(" · ")+`</p>`)+box("Действия",r.status==="active"?`<button class="btn o" data-on="c-draw">Предложить ничью</button><button class="btn o" data-on="c-resign">Сдаться</button>`+(r.draw_offer_by?`<button class="btn" data-on="c-accept">Принять ничью</button><button class="btn o" data-on="c-decline">Отклонить</button>`:""):esc(r.result||"Партия ожидает соперника или завершена."));
}
function draw(){
 if(S.view!=="games")return;
 const focused=document.activeElement, focusId=focused&&focused.id, focusValue=focused&&("value" in focused)?focused.value:null;
 let selection=null;try{if(focused&&typeof focused.selectionStart==="number")selection=[focused.selectionStart,focused.selectionEnd]}catch(_){}
 clearInterval(st.timer);
 $("#main").innerHTML=`<h1>Игры</h1><p class="sub">Комнаты и действия синхронизируются через сервер Biblio</p>`+tabs()+(tab.g==="dnd"?dnd():tab.g==="bunker"?bunker():chess());
 document.querySelectorAll("[data-on-tab]").forEach(x=>x.classList.toggle("on",x.dataset.onTab===tab.g));
 if(focusId){const next=$("#"+focusId);if(next){if(focusValue!==null)next.value=focusValue;next.focus();try{if(selection)next.setSelectionRange(selection[0],selection[1])}catch(_){}}}
 if(tab.g==="dnd")poll(st.dg?syncD:()=>loadD().then(draw),st.dg?2500:5000);if(tab.g==="bunker")poll(st.br?syncB:()=>loadB().then(draw),st.br?2200:5000);if(tab.g==="chess")poll(st.cr?syncC:()=>loadC().then(draw),st.cr?1600:5000);
}
V.games=()=>`<h1>Игры</h1><p class="sub">Загрузка комнат…</p>`;
document.addEventListener("click",e=>{
 const go=e.target.closest('[data-go="games"]');
 if(!go)return;
 setTimeout(async()=>{try{tab.g="dnd";st.dg=st.br=st.cr=null;await loadD();draw()}catch(x){say(x.message)}},0);
},true);
document.addEventListener("click",async e=>{
 const tb=e.target.closest("[data-on-tab]");
 if(tb){e.preventDefault();e.stopImmediatePropagation();tab.g=tb.dataset.onTab;st.dg=st.br=st.cr=null;clearInterval(st.timer);try{if(tab.g==="dnd")await loadD();if(tab.g==="bunker")await loadB();if(tab.g==="chess")await loadC();draw()}catch(x){say(x.message)}return}
 const sq=e.target.closest("[data-sq]");
 if(sq){e.preventDefault();e.stopImmediatePropagation();const r=st.cr;if(!r||!r.is_my_turn||r.status!=="active")return;const v=sq.dataset.sq;if(!st.sel){if((r.legal_moves||[]).some(m=>m.slice(0,2)===v)){st.sel=v;draw()}return}const m=(r.legal_moves||[]).find(m=>m.slice(0,2)===st.sel&&m.slice(2,4)===v);if(m){try{st.cr=(await api("/api/chess/rooms/"+r.code+"/move","POST",{move:m.length===4?m+"q":m})).room;st.sel=null;draw()}catch(x){st.sel=null;say(x.message);await syncC()}}else{st.sel=(r.legal_moves||[]).some(m=>m.slice(0,2)===v)?v:null;draw()}return}
 const b=e.target.closest("[data-on]");if(!b)return;e.preventDefault();e.stopImmediatePropagation();
 const a=b.dataset.on;
 try{
 if(a==="d-create"){const name=$("#d-name").value.trim();if(!name)throw Error("Введите название кампании");const z=await api("/api/games","POST",{name,description:$("#d-desc").value,catalog_game_slug:"dnd",game_mode:"gm",access:$("#d-access").value});await loadD();await openD(z.game.id)}
 if(a==="d-open"){const id=+b.dataset.id,g=st.dnd.find(x=>x.id===id);if(g&&!g.is_member&&!g.is_owner){if(g.access==="public")await api("/api/games/"+id+"/join","POST",{});else{const code=prompt("Код комнаты");if(!code)return;const owner=prompt("Ник ведущего");if(!owner)return;await api("/api/games/"+id+"/join","POST",{code,owner_name:owner})}}await openD(id)}
 if(a==="d-code"){const code=$("#d-code").value.trim().toUpperCase(),owner=prompt("Ник ведущего");if(!code||!owner)return;const z=await api("/api/games/enter","POST",{code,owner_name:owner});await openD(z.game_id)}
 if(a==="d-hero-create"){const name=$("#d-hero").value.trim();if(!name)throw Error("Введите имя героя");await api("/api/games/"+st.dg.id+"/characters","POST",{name,race:$("#d-race").value});await openD(st.dg.id)}
 if(a==="d-send"){const message=$("#d-msg").value.trim();if(message){await api("/api/games/"+st.dg.id+"/messages","POST",{message});await syncD()}}
 if(a==="d-session"){const heroes=st.dg.heroes||[],sessions=st.dg.sessions||[];if(!heroes.length)throw Error("В комнате ещё нет героев");const active=sessions.filter(x=>Number(x.xp_awarded||0)===0&&heroes.some(h=>Number(h.user_id)===Number(x.user_id)));const title=$("#d-session").value.trim()||"Трёхчасовая сессия";if(active.length<heroes.length){for(const h of heroes){if(active.some(x=>Number(x.user_id)===Number(h.user_id)))continue;await api("/api/games/"+st.dg.id+"/sessions","POST",{title,user_id:h.user_id,notes:"Трёхчасовая сессия запущена"});}say("Трёхчасовая сессия начата. Награда будет доступна через три часа.");}else{const ready=active.every(x=>Date.now()-Date.parse(x.created_at)>=10800000);if(!ready)throw Error("Три часа ещё не прошли. Завершить сессию пока нельзя.");for(const session of active)await api("/api/games/"+st.dg.id+"/sessions","POST",{action:"complete",session_id:session.id});say("Сессия завершена. Героям начислено по 100 XP.");}await openD(st.dg.id)}
 if(a==="d-back"){st.dg=null;await loadD();draw()}
 if(a==="b-create"){st.br=(await api("/api/bunker/rooms","POST",{max_players:+$("#b-max").value})).room;await loadB();draw()}
 if(a==="b-join"){const c=$("#b-code").value.trim().toUpperCase();if(!c)throw Error("Введите код");await openB(c,true)}
 if(a==="b-open")await openB(b.dataset.code,true)
 if(a==="b-ready")st.br=(await api("/api/bunker/rooms/"+st.br.code+"/ready","POST",{ready:!st.br.my_ready})).room,draw()
 if(a==="b-start")await bAction("start",{scenario:$("#b-scenario").value,difficulty:$("#b-diff").value})
 if(a==="b-reveal")await bAction("reveal",{category:b.dataset.cat})
 if(a==="b-chat"){const message=$("#b-msg").value.trim();if(message)await bAction("chat",{message})}
 if(a==="b-event")await bAction("event")
 if(a==="b-vote-start")await bAction("vote_start")
 if(a==="b-vote")await bAction("vote",{target_user_id:+b.dataset.id})
 if(a==="b-resolve")await bAction("resolve_vote")
 if(a==="b-tiebreak")await bAction("tie_break",{target_user_id:+b.dataset.id})
 if(a==="b-back"){st.br=null;await loadB();draw()}
 if(a==="b-leave"){await api("/api/bunker/rooms/"+st.br.code+"/leave","POST",{});st.br=null;await loadB();draw()}
 if(a==="c-create"){const z=await api("/api/chess/rooms","POST",{name:$("#c-name").value.trim()||"Партия Biblio",time_control:$("#c-time").value});st.cr=z.room;await loadC();draw()}
 if(a==="c-join")await openC(b.dataset.code,true)
 if(a==="c-code"){const c=$("#c-code").value.trim().toUpperCase();if(!c)throw Error("Введите код");await openC(c,true)}
 if(a==="c-back"){st.cr=null;await loadC();draw()}
 if(a==="c-resign"){if(confirm("Сдаться?"))st.cr=(await api("/api/chess/rooms/"+st.cr.code+"/resign","POST",{})).room,draw()}
 if(a==="c-draw"){await api("/api/chess/rooms/"+st.cr.code+"/draw","POST",{action:"offer"});await syncC()}
 if(a==="c-accept"){st.cr=(await api("/api/chess/rooms/"+st.cr.code+"/draw","POST",{action:"accept"})).room;draw()}
 if(a==="c-decline"){st.cr=(await api("/api/chess/rooms/"+st.cr.code+"/draw","POST",{action:"decline"})).room;draw()}
 }catch(x){say(x.message||"Ошибка игрового действия")}
},true);
const css=document.createElement("style");css.textContent=".ch-online-board{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));width:min(100%,520px);margin:12px auto;border:4px solid var(--bd);border-radius:10px;overflow:hidden}.ch-online-sq{border:0;border-radius:0;aspect-ratio:1;font-size:clamp(22px,5vw,42px);padding:0;color:#19151f}.ch-online-sq.light{background:#e8dfcf}.ch-online-sq.dark{background:#786b61}.ch-online-sq.sel{box-shadow:inset 0 0 0 4px #a78bfa}.ch-online-sq.target{box-shadow:inset 0 0 0 4px #75c89a}";document.head.appendChild(css);
if(S.view==="games"){tab.g="dnd";loadD().then(draw).catch(()=>draw())}
})();