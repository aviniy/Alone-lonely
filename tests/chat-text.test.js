"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

class Element {
    constructor(tag) {
        this.tag = tag;
        this.children = [];
        this.dataset = {};
    }
    append(child) { this.children.push(child); }
    replaceChildren(child) { this.children = [child]; }
    get textContent() { return this.children.map(c => c.textContent ?? c).join(""); }
    set textContent(value) { this.children = [value]; }
    find(tag) {
        return [this, ...this.children.flatMap(c => c.find?.(tag) ?? [])].filter(c => c.tag === tag);
    }
}

global.document = {
    createElement: tag => new Element(tag),
    createDocumentFragment: () => new Element("fragment"),
};
global.window = {markdownit: require("../static/vendor/markdown-it/markdown-it.umd.min.js")};
require("../static/chat-text.js");
const {render, recent} = window.chatText;

test("Korean emphasis, headings, code, lists, quotes and tables", () => {
    const body = new Element("div");
    render(body, [
        "## 알고리즘", "", "“**시간을 줄일 수 있을까?**", "+ **복잡도(예시)**를 비교하자",
        "- `O(N log N)`과 `O(N^2)`", "", "> 먼저 측정하자.", "",
        "| 이름 | 값 |", "| --- | --- |", "| 예 | 1 |", "",
        "```python", "if x < 2:", "    print('**')", "```",
    ].join("\n"));
    assert.equal(body.find("h2")[0].textContent, "알고리즘");
    assert.deepEqual(body.find("strong").map(x => x.textContent), ["시간을 줄일 수 있을까?", "복잡도(예시)"]);
    assert.equal(body.find("li").length, 2);
    assert.equal(body.find("code")[0].textContent, "O(N log N)");
    assert.equal(body.find("blockquote").length, 1);
    assert.equal(body.find("td").length, 2);
    assert.equal(body.find("pre")[0].dataset.language, "python");
    assert.equal(body.find("pre")[0].textContent, "if x < 2:\n    print('**')\n");
});

test("HTML and images stay text and only web links can open", () => {
    const body = new Element("div");
    render(body, "<b>태그</b> ![사진](https://example.org/img) [안내](https://example.org) [기타](file:///x)");
    assert.match(body.textContent, /<b>태그<\/b> 사진/);
    assert.equal(body.find("b").length, 0);
    assert.equal(body.find("img").length, 0);
    const links = body.find("a");
    assert.equal(links.length, 1);
    assert.equal(links[0].href, "https://example.org");
    assert.match(links[0].rel, /noreferrer/);
});

test("a continuation completes a fenced block without losing the original reply", () => {
    const body = new Element("div");
    const start = "긴 답변 ".repeat(700) + "\n\n```python\nx = ";
    render(body, start);
    render(body, start + "42\n```\n\n**끝**");
    assert.equal(body.find("pre").length, 1);
    assert.equal(body.find("code")[0].textContent, "x = 42\n");
    assert.equal(body.find("strong")[0].textContent, "끝");
    assert.ok(body.textContent.startsWith("긴 답변 ".repeat(699)));
});

const topic = {speaker: "user", content: "주제".repeat(4000)};
const answer = (text, i) => ({speaker: "ai", agent_id: i % 2 ? "gpt" : "claude", content: text});

test("thirty large replies fit the proxy budget without trimming stored text", () => {
    for (const char of ["가", "🌻", "\u0001", "\\"]) {
        const long = char.repeat(40000) + "끝";
        const all = [topic, ...Array.from({length: 40}, (_, i) => answer(long, i))];
        const wire = recent(all);
        assert.equal(wire.length, 30);
        assert.deepEqual(wire[0], topic);
        assert.deepEqual(wire.slice(1).map(r => r.agent_id), all.slice(-29).map(r => r.agent_id));
        assert.ok(wire.slice(1).every(r => r.content.endsWith("끝") && [...r.content].length <= 32768));
        assert.ok(Buffer.byteLength(JSON.stringify({messages: wire})) < 224 * 1024);
        assert.ok(all.slice(1).every(r => r.content === long));
    }
});

test("retain the last moderator turn and recent speakers when older history is too large", () => {
    const old = Array.from({length: 20}, (_, i) => answer("예".repeat(31000), i));
    const latest = [topic, answer("첫째", 1), answer("둘째", 2)];
    const wire = recent([...old, ...latest]);
    assert.deepEqual(wire.slice(-3), latest);
    assert.ok(wire.length < old.length + latest.length);
    assert.deepEqual(recent(latest), latest);
    assert.deepEqual(recent([]), []);
});
