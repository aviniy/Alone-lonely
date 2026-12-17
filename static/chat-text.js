"use strict";

(() => {
    const md = window.markdownit && new window.markdownit({html: false, linkify: true, maxNesting: 32});
    const tags = new Set(["p", "strong", "em", "s", "h1", "h2", "h3", "h4", "h5", "h6",
        "ul", "ol", "li", "blockquote", "table", "thead", "tbody", "tr", "th", "td", "a"]);

    if (md) {
        md.validateLink = href => /^https?:\/\//i.test(href);
        // Korean particles can directly follow bold phrases ending in punctuation.
        md.inline.ruler2.before("balance_pairs", "korean_suffix", state => {
            for (let i = 1; i < state.delimiters.length; i++) {
                const left = state.delimiters[i - 1];
                const right = state.delimiters[i];
                if (left.marker !== 42 || right.marker !== 42 || left.length !== 2 ||
                    right.length !== 2 || right.token !== left.token + 1) continue;
                const before = state.tokens[left.token - 1]?.content || "";
                const after = state.tokens[right.token + 1]?.content || "";
                if (/[\p{P}\p{S}]$/u.test(before) && /^[가-힣]/.test(after)) {
                    left.close = right.close = true;
                }
            }
        });
    }

    function appendTokens(root, tokens) {
        const parents = [];
        let parent = root;
        for (const token of tokens) {
            if (token.hidden) continue;
            const {type, content, tag} = token;
            if (type === "inline") {
                appendTokens(parent, token.children);
            } else if (type === "softbreak" || type === "hardbreak" || type === "hr") {
                parent.append(document.createElement(type === "hr" ? "hr" : "br"));
            } else if (type === "fence" || type === "code_block" || type === "code_inline") {
                const code = document.createElement("code");
                code.textContent = content;
                if (type === "code_inline") {
                    parent.append(code);
                } else {
                    const pre = document.createElement("pre");
                    const language = token.info.trim().split(/\s+/)[0];
                    if (/^[\w.+#-]{1,24}$/.test(language)) pre.dataset.language = language;
                    pre.append(code);
                    parent.append(pre);
                }
            } else if (token.nesting === 1 && tags.has(tag)) {
                parents.push(parent);
                const element = document.createElement(tag);
                if (tag === "a") {
                    const href = token.attrGet("href");
                    if (md.validateLink(href)) {
                        element.href = href;
                        element.target = "_blank";
                        element.rel = "noopener noreferrer nofollow";
                    }
                } else if (tag === "ol" && token.attrGet("start")) {
                    element.start = Number(token.attrGet("start"));
                } else if (tag === "table") {
                    const wrap = document.createElement("div");
                    wrap.className = "table-wrap";
                    parent.append(wrap);
                    parent = wrap;
                }
                parent.append(element);
                parent = element;
            } else if (token.nesting === -1 && tags.has(tag)) {
                parent = parents.pop();
            } else {
                // Text, image descriptions and unsupported syntax stay inert.
                parent.append(content);
            }
        }
    }

    function render(body, source) {
        try {
            if (md) {
                const fragment = document.createDocumentFragment();
                appendTokens(fragment, md.parse(source, {}));
                body.replaceChildren(fragment);
                return;
            }
        } catch {
            // A parsing failure should never hide a reply.
        }
        const p = document.createElement("p");
        p.textContent = source;
        body.replaceChildren(p);
    }

    const encoder = new TextEncoder();
    const size = item => encoder.encode(JSON.stringify(item)).length;

    function recent(messages) {
        const items = messages.slice(-30);
        if (!items.some(item => item.speaker === "user")) {
            const topic = messages.findLast(item => item.speaker === "user");
            if (!topic) return [];
            items[0] = topic;
        }
        const anchor = items.findLastIndex(item => item.speaker === "user");
        const topic = {speaker: "user", content: items[anchor].content};
        // Keep the moderator's last instruction and all subsequent speaker IDs.
        // Only compact the outgoing copy. Leave room for request fields and JSON escaping.
        let remaining = 220 * 1024 - size(topic);
        const result = [];
        for (let i = items.length - 1; i >= 0; i--) {
            if (i === anchor) {
                result.push(topic);
                continue;
            }
            const {speaker, agent_id, content} = items[i];
            const item = {speaker, agent_id, content};
            if (content.length > 32768) item.content = [...content].slice(-32768).join("");
            const budget = remaining - Math.max(0, i - anchor - 1) * 768;
            if (size(item) > budget) {
                if (i < anchor) break;
                const count = Math.floor((budget - 200) / 6);
                item.content = "… " + [...item.content].slice(-count).join("");
            }
            remaining -= size(item);
            result.push(item);
        }
        return result.reverse();
    }

    window.chatText = {render, recent};
})();
