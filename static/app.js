const chat = document.getElementById("chat");
const form = document.getElementById("chatForm");
const input = document.getElementById("messageInput");
const resetBtn = document.getElementById("resetBtn");

let aiChatRunning = false;
let lastSpeaker = null;
let pendingForcedAgent = null;

function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

function addMessage(item) {
    const wrap = document.createElement("div");
    wrap.className = `message ${item.speaker}`;

    const bubble = document.createElement("div");
    bubble.className = "bubble";

    const name = document.createElement("div");
    name.className = "name";
    name.textContent = item.name;

    const text = document.createElement("div");
    text.className = "text";
    text.textContent = item.content;

    bubble.appendChild(name);
    bubble.appendChild(text);
    wrap.appendChild(bubble);
    chat.appendChild(wrap);
    chat.scrollTop = chat.scrollHeight;
}

async function loadHistory() {
    const res = await fetch("/api/history");
    const data = await res.json();
    chat.innerHTML = "";
    data.messages.forEach(addMessage);
}

async function runAIChat() {
    if (aiChatRunning) return;
    aiChatRunning = true;

    const maxTurns = 20;

    for (let i = 0; i < maxTurns; i++) {
        await sleep(800 + Math.random() * 1200);

        const forcedAgent = pendingForcedAgent;
        pendingForcedAgent = null;

        const turnRes = await fetch("/api/next-turn", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                last_speaker: lastSpeaker,
                forced_agent: forcedAgent
            })
        });

        if (!turnRes.ok) {
            console.error("AI 요청 실패");
            break;
        }

        const turnData = await turnRes.json();
        if (turnData.done) break;

        if (turnData.message) {
            addMessage(turnData.message);
            lastSpeaker = turnData.message.agent_id;
        }

        await sleep(700 + Math.random() * 1300);
    }

    aiChatRunning = false;
}

form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const message = input.value.trim();
    if (!message) return;

    addMessage({ speaker: "user", name: "나", content: message });
    input.value = "";
    input.focus();

    try {
        const res = await fetch("/api/send-user", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message })
        });

        const data = await res.json();
        if (!res.ok) {
            console.error(data.error);
            return;
        }

        if (data.mentioned_agent) {
            pendingForcedAgent = data.mentioned_agent;
        }

        runAIChat();
    } catch (error) {
        console.error(error);
    }
});

input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        form.requestSubmit();
    }
});

resetBtn.addEventListener("click", async () => {
    await fetch("/api/reset", { method: "POST" });
    chat.innerHTML = "";
    lastSpeaker = null;
    pendingForcedAgent = null;
});

loadHistory();
