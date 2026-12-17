"use strict";

const $ = id => document.getElementById(id);
const {mode, historyId} = document.body.dataset;
const live = mode === "owner";
const webLogin = document.body.dataset.webLogin === "true";
const privateTab = webLogin && live;
const ownerPrefix = "alone:v2:owner:" + location.pathname + ":";
const storageKey = privateTab ? ownerPrefix + historyId : "alone:v2:" + mode;
const timeline = $("timeline");
const input = $("messageInput");
const maxText = Number(input.dataset.maxText);
const seedModels = [...document.querySelectorAll(".people [data-id]")].map(button => ({
    id: button.dataset.id, name: button.dataset.name,
    avatar: button.querySelector("img").src.split("/").pop().split(".")[0],
    label: button.title, model: button.title, provider: "기본 모델",
}));
const people = new Map(seedModels.map(model => [model.id, model]));
const defaultIds = seedModels.map(model => model.id);
let catalog = seedModels;
let warning = "";
let modelsReady = !live;
let catalogFetched = 0;

function portrait(person) {
    if (["luna", "haiku", "gemini"].includes(person.avatar)) {
        const img = node("img");
        img.src = "./static/" + person.avatar + ".svg";
        img.alt = "";
        return img;
    }
    const icon = node("span", [...person.name][0]?.toUpperCase() || "?", "monogram");
    icon.dataset.tone = window.modelTone(person.id);
    icon.setAttribute("aria-hidden", "true");
    return icon;
}

function who(item) {
    return people.get(item.agent_id) || {
        id: item.agent_id, name: item.name || item.agent_id, avatar: null,
    };
}

function settings(r) {
    if (!Array.isArray(r.selected) || !r.selected.length) r.selected = [...defaultIds];
    r.selected = [...new Set(r.selected.filter(id => typeof id === "string"))].slice(0, 8);
    if (r.mode !== "chat") r.mode = "debate";
    if (!Number.isInteger(r.limit) || r.limit < 2 || r.limit > 20) r.limit = 0;
    return r;
}

function readyToSend() {
    return modelsReady && (!live || room.selected.every(id => catalog.some(model => model.id === id)));
}

function runStatus() {
    if (!live) return;
    const debate = room.mode === "debate";
    const count = currentRun?.count || 0;
    const label = debate ? "토론" : "대화";
    $("talkStatus").textContent = currentRun ?
        label + " 중 · " + count + (currentRun.limit ? "/" + currentRun.limit : "") + "회" :
        (debate ? "자유 토론 · " + (room.limit ? room.limit + "회" : "직접 중지") : "한 번씩 답하기");
    $("resumeBtn").hidden = !debate || !!currentRun || !room.messages.length;
    $("resumeBtn").disabled = !readyToSend();
    const last = room.messages.at(-1);
    $("resumeBtn").lastChild.textContent = last?.truncated ? "다음 발언" : "계속";
    const more = $("chat").lastElementChild?.querySelector(".inline-continue");
    if (more) more.disabled = !!currentRun || !readyToSend() || !room.selected.includes(last?.agent_id);
}

function renderParticipants() {
    if (!live) return;
    const members = room.selected.map(id => people.get(id) || {id, name: id});
    const list = $("speakerList");
    list.replaceChildren();
    $("memberCount").textContent = members.length;
    $("memberNames").textContent = "나 · " + members.map(x => x.name).join(" · ");
    $("memberNames").title = $("memberNames").textContent;
    document.querySelector(".trio").replaceChildren(...members.slice(0, 3).map(portrait));
    for (const person of members) {
        const button = node("button");
        button.type = "button";
        button.dataset.id = person.id;
        button.title = person.label || person.name;
        button.setAttribute("aria-pressed", String(person.id === picked));
        button.append(portrait(person), node("span", person.name));
        list.append(button);
    }
    $("openMembers").disabled = !modelsReady;
    if (modelsReady && !readyToSend()) {
        notice("이 방에 지금 사용할 수 없는 모델이 있어요. 참여 모델을 다시 골라 주세요.");
    }
    runStatus();
}

async function fetchModels() {
    if (!live) return;
    try {
        const res = await fetch("./api/models", {cache: "no-store", signal: AbortSignal.timeout(16000)});
        if (webLogin && res.status === 401) return reloadMode();
        const data = await res.json();
        if (!res.ok || !data.models?.length) throw new Error();
        catalog = data.models;
        warning = data.warning || "";
        catalogFetched = Date.now();
        for (const model of catalog) people.set(model.id, model);
    } catch {
        warning = "모델 목록을 갱신하지 못했어요. 잠시 후 다시 열어 주세요.";
    }
    modelsReady = true;
    renderParticipants();
    resize();
}

function editMembers() {
    if (currentRun) pause();
    const source = room;
    window.openParticipantPicker({
        models: catalog, selected: room.selected, mode: room.mode, limit: room.limit,
        maxLimit: 20, warning,
        onApply: options => {
            if (room !== source || changingMode) return;
            cancel();
            Object.assign(room, options);
            setPicked(null);
            notice();
            renderParticipants();
            resize();
            save();
        }
    });
}

const clock = new Intl.DateTimeFormat("ko-KR", {hour: "numeric", minute: "2-digit"});
const drafts = new Map();
let currentRun = null;
let picked = null;
let composing = false;
let retryAgent = null;
let retryContinuation = false;

function node(tag, text, className) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (className) el.className = className;
    return el;
}

function newRoom() {
    return settings({id: crypto.randomUUID(), messages: []});
}

function warnStorage() {
    $("storageNotice").hidden = false;
    $("storageNotice").textContent = "이 브라우저에 기록을 저장하지 못했어요. 필요한 대화는 텍스트로 저장해 주세요.";
}

function loadRooms() {
    try {
        if (webLogin) {
            // Drop expired conversations on a fresh navigation in this tab.
            for (let i = sessionStorage.length - 1; i >= 0; i--) {
                const key = sessionStorage.key(i);
                if (key?.startsWith(ownerPrefix) && key !== storageKey) sessionStorage.removeItem(key);
            }
        }
        const storage = privateTab ? sessionStorage : localStorage;
        const payload = JSON.parse(storage.getItem(storageKey) || "[]");
        if (Array.isArray(payload)) return payload.filter(item => item && typeof item.id === "string" &&
            Array.isArray(item.messages) && item.messages.every(msg =>
                msg && typeof msg.content === "string" && Number.isFinite(msg.at) &&
                (msg.speaker === "user" || (msg.speaker === "ai" && typeof msg.agent_id === "string" && (live || people.has(msg.agent_id)))))).map(settings);
    } catch {
        warnStorage();
    }
    return [];
}

const rooms = loadRooms();
if (!rooms.length) rooms.push(newRoom());
let room = rooms[0];

function save() {
    try {
        const storage = privateTab ? sessionStorage : localStorage;
        storage.setItem(storageKey, JSON.stringify(rooms.filter(r => r.messages.length || (live && r === room))));
        $("storageNotice").hidden = true;
    } catch {
        warnStorage();
    }
}

function title(r) {
    return r.messages[0]?.content.replace(/\s+/g, " ").slice(0, 55) || "새 대화";
}

function renderRooms() {
    $("roomTitle").textContent = title(room);
    $("rooms").replaceChildren();
    $("exportBtn").disabled = !room.messages.length;
    for (const r of rooms) {
        const button = node("button");
        if (r === room) button.setAttribute("aria-current", "true");
        const icon = document.querySelector("#newRoom svg").cloneNode(true);
        icon.querySelector("use").setAttribute("href", "#room");
        button.append(icon, node("span", title(r)));
        button.title = title(r);
        button.onclick = () => switchRoom(r);
        $("rooms").append(button);
    }
}

function showMessage(item, replace = false) {
    const wrap = node("article", undefined, "message " + item.speaker);
    const bubble = node("div", undefined, "bubble");
    if (item.speaker === "ai") {
        const person = who(item);
        wrap.append(portrait(person));
        bubble.append(node("strong", person.name));
        const body = node("div", undefined, "body markdown");
        window.chatText.render(body, item.content);
        bubble.append(body);
        if (item.truncated) {
            const note = node("div", "답변 길이 한도에 도달했어요.", "partial-note");
            if (live && item === room.messages.at(-1)) {
                const more = node("button", "이어서 받기", "inline-continue");
                more.type = "button";
                more.title = "같은 모델에 한 번 더 요청합니다";
                more.onclick = () => conversation(null, true);
                note.append(more);
            }
            bubble.append(note);
        }
    } else {
        bubble.append(node("p", item.content, "body"));
    }
    const date = new Date(item.at);
    const time = node("time", clock.format(date));
    time.dateTime = date.toISOString();
    time.title = date.toLocaleString("ko-KR");
    bubble.append(time);
    wrap.append(bubble);
    if (replace) $("chat").lastElementChild.replaceWith(wrap);
    else $("chat").append(wrap);
    return wrap;
}

function nearLatest() {
    return timeline.scrollHeight - timeline.clientHeight - timeline.scrollTop < 60;
}

function updateJump() {
    $("jumpLatest").hidden = !room.messages.length || nearLatest();
}

timeline.addEventListener("scroll", updateJump, {passive: true});
const chatObserver = new ResizeObserver(updateJump);
chatObserver.observe(timeline);
chatObserver.observe($("chat"));
$("jumpLatest").onclick = () => { timeline.scrollTop = timeline.scrollHeight; };

function append(item) {
    const follow = nearLatest();
    const message = {...item, at: Date.now()};
    room.messages.push(message);
    $("welcome").hidden = true;
    $("chat").lastElementChild?.querySelector(".inline-continue")?.remove();
    const article = showMessage(message);
    save();
    if (item.speaker === "user") {
        timeline.scrollTop = timeline.scrollHeight;
    } else if (follow) {
        // Don't scroll the opening paragraphs of a long reply out of view.
        const offset = article.getBoundingClientRect().top - timeline.getBoundingClientRect().top;
        timeline.scrollTop += Math.max(0, offset - 12);
    }
}

function setPicked(agent) {
    picked = agent;
    for (const button of document.querySelectorAll(".people [data-id]")) {
        button.setAttribute("aria-pressed", String(button.dataset.id === picked));
    }
    input.placeholder = picked ? people.get(picked).name + "에게 먼저 물어봐" : "메시지를 입력해 봐";
}

function resize() {
    input.style.height = "auto";
    input.style.height = input.scrollHeight + "px";
    const length = [...input.value.trim()].length;
    const over = length > maxText;
    const hint = $("lengthHint");
    hint.hidden = length < maxText * 0.9;
    hint.classList.toggle("over", over);
    hint.textContent = length + " / " + maxText + "자" + (over ? " · 나눠서 보내 주세요." : "");
    input.setAttribute("aria-invalid", String(over));
    $("sendBtn").disabled = over || !length || !readyToSend();
}

function notice(text = "", retry = false) {
    $("notice").hidden = !text;
    $("notice").querySelector("span").textContent = text;
    $("retry").hidden = !retry;
}

function cancel() {
    currentRun?.abort();
    currentRun = null;
    $("typing").hidden = $("stopBtn").hidden = true;
    runStatus();
}

function post(endpoint, payload, signal) {
    const headers = {"Content-Type": "application/json", "X-Alone-Client": "web"};
    if (webLogin && endpoint === "turn") {
        headers["X-Alone-Mode"] = mode;
        if (live) headers["X-Alone-History"] = historyId;
    }
    return fetch("./api/" + endpoint, {
        method: "POST", headers, body: JSON.stringify(payload), signal, redirect: "error",
    });
}

let changingMode = false;
let sessionCheck = 0;
const authChanges = webLogin && typeof BroadcastChannel !== "undefined" ?
    new BroadcastChannel("alone:login:" + location.pathname) : null;

function reloadMode() {
    changingMode = true;
    cancel();
    if (privateTab) {
        try { sessionStorage.removeItem(storageKey); } catch { /* Storage unavailable. */ }
        drafts.clear();
        input.value = "";
        $("chat").replaceChildren();
        $("rooms").replaceChildren();
        $("roomTitle").textContent = "";
    }
    document.body.hidden = true;
    location.reload();
}

function concealHistory() {
    if (!privateTab) return;
    $("confirmDelete").close();
    $("participantPicker")?.close();
    document.body.classList.add("checking-session");
    $("sessionGuard").querySelector("p").textContent = "로그인 상태를 확인하고 있어요.";
    $("checkAgain").hidden = true;
}

async function verifySession() {
    if (changingMode || document.hidden) return;
    const check = ++sessionCheck;
    try {
        const res = await fetch("./api/session", {cache: "no-store", signal: AbortSignal.timeout(10000)});
        if (!res.ok) throw new Error();
        const data = await res.json();
        if (check !== sessionCheck || changingMode || document.hidden) return;
        if (typeof data.history_id !== "string") throw new Error();
        if (data.history_id !== historyId) return reloadMode();
        document.body.classList.remove("checking-session");
    } catch {
        if (!privateTab || check !== sessionCheck || changingMode) return;
        cancel();
        concealHistory();
        $("sessionGuard").querySelector("p").textContent = "로그인 상태를 확인할 수 없어요. 연결을 확인해 주세요.";
        $("checkAgain").hidden = false;
    }
}

async function changeLogin() {
    if (changingMode) return;
    changingMode = true;
    sessionCheck++;
    cancel();
    notice();
    const submit = live ? $("authBtn") : $("loginSubmit");
    const label = submit.textContent;
    submit.textContent = live ? "로그아웃 중" : "로그인 중";
    submit.disabled = true;
    const password = $("password");
    if (!live) {
        $("loginError").textContent = "";
        password.removeAttribute("aria-invalid");
        password.disabled = $("loginCancel").disabled = true;
    }
    let error;
    try {
        const pending = post(live ? "logout" : "login", live ? {} : {password: password.value},
            AbortSignal.timeout(15000));
        if (password) password.value = "";
        const res = await pending;
        const data = await res.json().catch(() => ({}));
        if ((res.ok && data.ok === true) || (live && res.status === 401)) {
            authChanges?.postMessage({signedOut: live ? historyId : null});
            return reloadMode();
        }
        error = data.error || (live ? "로그아웃하지 못했어요." : "로그인하지 못했어요.");
    } catch {
        error = "연결을 확인하고 다시 시도해 주세요.";
    }
    changingMode = false;
    submit.textContent = label;
    submit.disabled = false;
    if (live) {
        notice(error);
        verifySession();
    } else {
        password.value = "";
        password.disabled = $("loginCancel").disabled = false;
        password.setAttribute("aria-invalid", "true");
        $("loginError").textContent = error;
        password.focus();
    }
}

if (webLogin) {
    if (live) {
        $("authBtn").onclick = changeLogin;
        $("checkAgain").onclick = () => { concealHistory(); verifySession(); };
        setInterval(verifySession, 60000);
    } else {
        const dialog = $("loginDialog");
        $("authBtn").onclick = () => {
            $("loginError").textContent = "";
            $("password").removeAttribute("aria-invalid");
            dialog.showModal();
        };
        $("loginForm").onsubmit = e => { e.preventDefault(); changeLogin(); };
        $("loginCancel").onclick = () => dialog.close();
        dialog.oncancel = e => { if (changingMode) e.preventDefault(); };
        dialog.onclose = () => { $("password").value = ""; };
    }
    if (authChanges) authChanges.onmessage = event => {
        if (privateTab && event.data?.signedOut === historyId) return reloadMode();
        concealHistory();
        verifySession();
    };
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) concealHistory();
        else verifySession();
    });
    window.addEventListener("pagehide", () => {
        cancel();
        if (live) concealHistory();
        else $("password").value = "";
    });
    window.addEventListener("pageshow", e => { if (e.persisted) verifySession(); });
}

function switchRoom(next) {
    sidebar(false);
    menu(false);
    if (next !== room) {
        cancel();
        notice();
        drafts.set(room.id, input.value);
        room = next;
        input.value = drafts.get(room.id) || "";
        setPicked(null);
        resize();
    }
    renderParticipants();
    renderRooms();
    $("chat").replaceChildren();
    $("welcome").hidden = !!room.messages.length;
    room.messages.forEach(item => showMessage(item));
    runStatus();
    timeline.scrollTop = timeline.scrollHeight;
}

function command(text) {
    const word = text.replace(/[\s,.!?~。！？…]+/gu, "");
    if (/^(?:다들|얘들아|모두|이제|잠깐|잠시|좀|토론|대화|진짜|제발)*(?:\/?stop|\/?pause|\/멈춤|멈춤|스톱|정지|일시정지|잠깐만?|잠시만|(?:그만|중단|중지)(?:해|하자|해줘|하세요|해라|해주세요)?|멈(?:춰|추자|추세요|추라고(?:했잖아)?|춰라|춰줘|춰주세요|춰요|춰봐|춰주라|추기))$/i.test(word)) return "pause";
    if (/^(?:\/?resume|\/?continue|계속|계속해|계속해줘|이어가|다시시작|토론재개|재개)$/i.test(word)) return "resume";
    return "";
}

function pause() {
    cancel();
    notice(live && room.mode === "debate" && room.messages.length ?
        "토론을 멈췄어요. 계속을 누르거나 새 의견을 보내세요." : "대화를 멈췄어요.");
}

function resume() {
    if (currentRun || changingMode || !room.messages.length || !readyToSend()) return;
    const first = picked;
    setPicked(null);
    conversation(first);
}

async function conversation(first, extending = false) {
    if (changingMode || !readyToSend()) return;
    const last = room.messages.at(-1);
    if (extending && (!live || currentRun || !last?.truncated || !room.selected.includes(last.agent_id))) return;
    cancel();
    notice();
    const run = new AbortController();
    const debate = live && room.mode === "debate";
    run.count = 0;
    run.limit = extending ? 1 : debate ? room.limit : (live ? room.selected.length : 3);
    currentRun = run;
    $("typing").hidden = $("stopBtn").hidden = false;
    runStatus();
    let forced = first;
    try {
        while (!run.limit || run.count < run.limit) {
            const previous = room.messages.at(-1);
            const followup = previous.speaker === "ai";
            const hint = followup ? (forced || previous.next_agent) : null;
            $("typing").querySelector("span").textContent = forced && !followup ?
                people.get(forced).name + " 작성 중" : "답변을 준비하고 있어요";
            if (!live || run.count) await new Promise(resolve => setTimeout(resolve, live ? 1600 : 550));
            if (currentRun !== run) return;
            const body = {messages: window.chatText.recent(room.messages), forced_agent: followup ? null : forced};
            if (live) Object.assign(body, {participants: room.selected, style: room.mode, next_agent: hint});
            if (extending) body.continue_reply = true;
            const res = await post("turn", body, run.signal);
            const data = await res.json().catch(() => ({}));
            if (currentRun !== run) return;
            if (webLogin && (res.status === 409 || (live && res.status === 401))) return reloadMode();
            if (!res.ok || (!data.done && (!room.selected.includes(data.message?.agent_id) ||
                    (extending && data.message.agent_id !== previous.agent_id)))) {
                retryAgent = forced;
                retryContinuation = extending;
                notice(data.error || "응답을 받지 못했어요. 잠시 뒤 다시 시도해 주세요.", true);
                return;
            }
            if (data.done) return;
            const message = data.message;
            message.name = who(message).name;
            if (room.selected.includes(data.next_agent)) message.next_agent = data.next_agent;
            if (extending) {
                previous.content += message.content;
                previous.truncated = !!message.truncated;
                previous.next_agent = message.next_agent;
                showMessage(previous, true);
                save();
                return;
            }
            append(message);
            if (message.truncated) return;
            run.count++;
            runStatus();
            forced = null;
        }
        if (debate) notice(run.limit + "번 발언하고 멈췄어요. 계속을 누르면 이어집니다.");
    } catch {
        if (currentRun === run) {
            retryAgent = forced;
            retryContinuation = extending;
            notice("연결이 끊겼어요. 메시지는 남아 있어요.", true);
        }
    } finally {
        if (currentRun === run) cancel();
    }
}

function send(text) {
    text = text.trim();
    if (!text || changingMode || [...text].length > maxText) return;
    const action = command(text);
    if (action === "pause" || (action === "resume" && live && room.mode === "debate" && room.messages.length)) {
        input.value = "";
        drafts.delete(room.id);
        resize();
        if (action === "pause") pause();
        else resume();
        return;
    }
    if (!readyToSend()) {
        notice(modelsReady ? "참여 모델을 먼저 확인해 주세요." : "참여 모델을 불러오는 중이에요.");
        return;
    }
    cancel();
    const first = picked;
    setPicked(null);
    input.value = "";
    drafts.delete(room.id);
    resize();
    rooms.splice(rooms.indexOf(room), 1);
    rooms.unshift(room);
    append({speaker: "user", content: text});
    renderRooms();
    conversation(first);
}

function sidebar(open) {
    $("sidebar").classList.toggle("open", open);
    $("scrim").hidden = !open;
    $("openSidebar").setAttribute("aria-expanded", String(open));
    if (open) $("closeSidebar").focus();
}

function menu(open) {
    $("actions").hidden = !open;
    $("moreBtn").setAttribute("aria-expanded", String(open));
}

$("chatForm").onsubmit = e => {
    e.preventDefault();
    if (composing) return;
    send(input.value);
    input.focus();
};
input.oninput = resize;
input.oncompositionstart = () => { composing = true; };
input.oncompositionend = () => { composing = false; resize(); };
input.onkeydown = e => {
    if (e.key === "Enter" && !e.shiftKey && !composing && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        $("chatForm").requestSubmit();
    }
};
document.querySelector(".people").addEventListener("click", e => {
    const b = e.target.closest("button[data-id]");
    if (b) {
        setPicked(b.dataset.id === picked ? null : b.dataset.id);
        input.focus();
    }
});
document.querySelectorAll("[data-prompt]").forEach(b => b.onclick = () => send(b.dataset.prompt));
$("stopBtn").onclick = pause;
if (live) {
    $("resumeBtn").onclick = resume;
    $("openMembers").onclick = async () => {
        if (currentRun) pause();
        if (Date.now() - catalogFetched > (warning ? 30000 : 600000)) {
            $("openMembers").disabled = true;
            await fetchModels();
        }
        if (!changingMode && !document.hidden) editMembers();
    };
}
$("retry").onclick = () => conversation(retryAgent, retryContinuation);
$("openSidebar").onclick = () => sidebar(true);
$("closeSidebar").onclick = $("scrim").onclick = () => sidebar(false);
$("moreBtn").onclick = () => menu($("actions").hidden);
document.addEventListener("click", e => {
    if (!e.target.closest("#moreBtn, #actions")) menu(false);
});
document.addEventListener("keydown", e => {
    if (e.key === "Escape") { menu(false); sidebar(false); }
});
$("newRoom").onclick = () => {
    if (!rooms.some(r => !r.messages.length)) rooms.unshift(newRoom());
    switchRoom(rooms.find(r => !r.messages.length));
    input.focus();
};
$("deleteBtn").onclick = () => {
    menu(false);
    $("confirmDelete").returnValue = "";
    $("confirmDelete").showModal();
};
$("confirmDelete").onclose = () => {
    if ($("confirmDelete").returnValue !== "delete") return;
    cancel();
    const deleted = room.id;
    rooms.splice(rooms.indexOf(room), 1);
    if (!rooms.length) rooms.push(newRoom());
    save();
    switchRoom(rooms[0]);
    drafts.delete(deleted);
};
$("exportBtn").onclick = () => {
    menu(false);
    const text = room.messages.map(m => {
        const name = m.speaker === "user" ? "나" : who(m).name;
        return "[" + new Date(m.at).toLocaleString("ko-KR") + "] " + name + "\n" + m.content;
    }).join("\n\n");
    const file = URL.createObjectURL(new Blob(["\uFEFF", text], {type: "text/plain;charset=utf-8"}));
    const link = node("a");
    link.href = file;
    link.download = "alone-" + room.id.slice(0, 8) + ".txt";
    link.click();
    setTimeout(() => URL.revokeObjectURL(file), 1000);
};
switchRoom(room);
resize();
if (live) fetchModels();
