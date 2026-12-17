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
const buttons = [...document.querySelectorAll(".people [data-id]")];
const people = Object.fromEntries(buttons.map(button => [button.dataset.id, {
    name: button.dataset.name, avatar: button.querySelector("img").src
}]));
const clock = new Intl.DateTimeFormat("ko-KR", {hour: "numeric", minute: "2-digit"});
const drafts = new Map();
let currentRun = null;
let picked = null;
let composing = false;
let retryAgent = null;

function node(tag, text, className) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (className) el.className = className;
    return el;
}

function newRoom() {
    return {id: crypto.randomUUID(), messages: []};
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
                (msg.speaker === "user" || (msg.speaker === "ai" && Object.hasOwn(people, msg.agent_id)))));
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
        storage.setItem(storageKey, JSON.stringify(rooms.filter(r => r.messages.length)));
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

function showMessage(item) {
    const wrap = node("article", undefined, "message " + item.speaker);
    const bubble = node("div", undefined, "bubble");
    if (item.speaker === "ai") {
        const person = people[item.agent_id];
        const img = node("img");
        img.src = person.avatar;
        img.alt = "";
        wrap.append(img);
        bubble.append(node("strong", person.name));
    }
    const date = new Date(item.at);
    const time = node("time", clock.format(date));
    time.dateTime = date.toISOString();
    time.title = date.toLocaleString("ko-KR");
    bubble.append(node("p", item.content, "body"), time);
    wrap.append(bubble);
    $("chat").append(wrap);
}

function append(item) {
    const follow = item.speaker === "user" ||
        timeline.scrollHeight - timeline.clientHeight - timeline.scrollTop < 120;
    const message = {...item, at: Date.now()};
    room.messages.push(message);
    $("welcome").hidden = true;
    showMessage(message);
    save();
    if (follow) timeline.scrollTop = timeline.scrollHeight;
}

function setPicked(agent) {
    picked = agent;
    for (const button of buttons) button.setAttribute("aria-pressed", String(button.dataset.id === picked));
    input.placeholder = picked ? people[picked].name + "에게 먼저 물어봐" : "메시지를 입력해 봐";
}

function resize() {
    input.style.height = "auto";
    input.style.height = input.scrollHeight + "px";
    $("sendBtn").disabled = !input.value.trim();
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
}

function post(endpoint, payload, signal) {
    const headers = {"Content-Type": "application/json", "X-Alone-Client": "web"};
    if (webLogin && endpoint === "turn") headers["X-Alone-Mode"] = mode;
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
    renderRooms();
    $("chat").replaceChildren();
    $("welcome").hidden = !!room.messages.length;
    room.messages.forEach(showMessage);
    timeline.scrollTop = timeline.scrollHeight;
}

async function conversation(first) {
    cancel();
    notice();
    const run = new AbortController();
    currentRun = run;
    $("typing").hidden = $("stopBtn").hidden = false;
    let forced = first;
    try {
        const limit = Number(document.body.dataset.limit);
        for (let i = 0; i < limit; i++) {
            $("typing").querySelector("span").textContent = forced ?
                people[forced].name + " 작성 중" : "답변을 준비하고 있어요";
            if (!live) await new Promise(resolve => setTimeout(resolve, 550));
            if (currentRun !== run) return;
            const recent = room.messages.slice(-30);
            const res = await post("turn", {messages: recent, forced_agent: forced}, run.signal);
            const data = await res.json().catch(() => ({}));
            if (currentRun !== run) return;
            if (webLogin && (res.status === 409 || (live && res.status === 401))) return reloadMode();
            if (!res.ok || (!data.done && !people[data.message?.agent_id])) {
                retryAgent = forced;
                notice(data.error || "응답을 받지 못했어요. 잠시 뒤 다시 시도해 주세요.", true);
                return;
            }
            if (data.done) return;
            append(data.message);
            forced = null;
            if (!live && i === 2) return;
        }
    } catch {
        if (currentRun === run) {
            retryAgent = forced;
            notice("연결이 끊겼어요. 메시지는 남아 있어요.", true);
        }
    } finally {
        if (currentRun === run) cancel();
    }
}

function send(text) {
    text = text.trim();
    if (!text || changingMode) return;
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
buttons.forEach(b => b.onclick = () => {
    setPicked(b.dataset.id === picked ? null : b.dataset.id);
    input.focus();
});
document.querySelectorAll("[data-prompt]").forEach(b => b.onclick = () => send(b.dataset.prompt));
$("stopBtn").onclick = () => {
    cancel();
    notice("대화를 멈췄어요. 새 메시지로 이어 가세요.");
};
$("retry").onclick = () => conversation(retryAgent);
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
        const name = m.speaker === "user" ? "나" : people[m.agent_id].name;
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
