"use strict";

(() => {
    const dialog = document.getElementById("participantPicker");
    const field = id => dialog.querySelector("#" + id);
    const maxMembers = 8;

    function element(tag, text, className) {
        const item = document.createElement(tag);
        if (text !== undefined) item.textContent = text;
        if (className) item.className = className;
        return item;
    }

    window.modelTone = id => {
        let hash = 0;
        for (const letter of id) hash = (hash * 31 + letter.codePointAt(0)) >>> 0;
        return hash % 6;
    };

    function portrait(model) {
        if (["luna", "haiku", "gemini"].includes(model.avatar)) {
            const image = element("img");
            image.src = "./static/" + model.avatar + ".svg";
            image.alt = "";
            return image;
        }
        const initial = element("span", [...model.name.trim()][0]?.toUpperCase() || "?", "monogram");
        initial.dataset.tone = window.modelTone(model.id);
        initial.setAttribute("aria-hidden", "true");
        return initial;
    }

    window.openParticipantPicker = ({
        models, selected, mode = "debate", limit = 0, maxLimit = 20, warning = "", onApply,
    }) => {
        const catalog = new Map(models.map(model => [model.id, model]));
        const chosen = new Set(selected.filter(id => catalog.has(id)).slice(0, maxMembers));
        const search = field("memberSearch");
        const groups = field("modelGroups");
        const selection = field("memberSelection");
        const debate = field("debateMode");
        const range = field("turnLimit");
        const capped = field("capped");
        const apply = field("applyMembers");
        const providers = new Map();
        const options = new Map();

        search.value = "";
        groups.replaceChildren();
        const unavailable = selected.some(id => !catalog.has(id)) ?
            "지금 사용할 수 없는 모델을 선택 목록에서 뺐어요. 적용하기 전에 확인해 주세요." : "";
        field("modelWarning").textContent = [warning, unavailable].filter(Boolean).join(" ");
        field("modelWarning").hidden = !warning && !unavailable;
        range.max = Math.min(20, Math.max(2, Math.trunc(maxLimit) || 20));
        range.value = limit > 0 ? limit : Math.min(8, Number(range.max));
        capped.checked = limit > 0;
        field("unlimited").checked = !capped.checked;
        let preferredMode = mode;

        function updateRules() {
            const count = chosen.size;
            debate.disabled = count < 2;
            debate.checked = !debate.disabled && preferredMode === "debate";
            field("chatMode").checked = !debate.checked;
            field("modeHelp").textContent = debate.checked ?
                "서로의 답변을 읽고 차례로 의견을 주고받아요." :
                "선택한 모델이 한 번씩 답해요." + (count < 2 ? " 토론하려면 둘 이상을 선택해 주세요." : "");
            field("runOptions").hidden = !debate.checked;
            range.hidden = !capped.checked;
            field("limitValue").textContent = range.value;
            range.setAttribute("aria-valuetext", range.value + "회");

            const unbounded = debate.checked && !capped.checked;
            const calls = debate.checked ? range.value : count;
            field("callEstimate").textContent = unbounded ?
                "API 호출 제한 없음 · 답변당 1회" : "한 번에 API 최대 " + calls + "회 · 답변당 1회";
            field("costHint").textContent = unbounded ?
                "직접 멈출 때까지 요금이 계속 발생할 수 있어요." : "사용량에 따라 요금이 발생할 수 있어요.";
        }

        function updateSelection() {
            const count = chosen.size;
            apply.disabled = count === 0;
            field("selectionCount").textContent = count + " / " + maxMembers;
            field("selectionHint").textContent = !count ? "모델을 하나 이상 선택해 주세요." :
                count === maxMembers ? "최대 8개까지 참여할 수 있어요. 바꾸려면 하나를 빼 주세요." : "";
            for (const [id, option] of options) {
                option.checkbox.checked = chosen.has(id);
                option.checkbox.disabled = count === maxMembers && !option.checkbox.checked;
            }
            selection.replaceChildren();
            for (const id of chosen) {
                const model = catalog.get(id);
                const chip = element("button");
                chip.type = "button";
                chip.title = model.model;
                chip.setAttribute("aria-label", model.name + " 제외");
                chip.append(portrait(model), element("span", model.name), element("span", "×"));
                chip.onclick = () => {
                    const index = [...chosen].indexOf(id);
                    chosen.delete(id);
                    updateSelection();
                    (selection.children[index] || selection.lastElementChild || search).focus();
                };
                selection.append(chip);
            }
            updateRules();
        }

        function filterModels() {
            const terms = search.value.toLowerCase().trim().split(/\s+/);
            let matches = 0;
            for (const {row, keywords} of options.values()) {
                row.hidden = !terms.every(term => keywords.includes(term));
                if (!row.hidden) matches++;
            }
            for (const group of providers.values()) {
                group.hidden = !group.querySelector("label:not([hidden])");
            }
            field("noModels").hidden = matches !== 0;
            field("noModels").textContent = catalog.size ?
                "검색 결과가 없어요. 다른 이름으로 찾아보세요." : "지금 선택할 수 있는 모델이 없어요.";
            field("modelResults").scrollTop = 0;
        }

        for (const model of catalog.values()) {
            const provider = model.provider || "기타";
            if (!providers.has(provider)) {
                const group = element("section");
                group.append(element("h3", provider));
                providers.set(provider, group);
                groups.append(group);
            }
            const row = element("label", undefined, "model-option");
            const details = element("span", undefined, "model-details");
            details.append(element("strong", model.name), element("small", model.model));
            const checkbox = element("input");
            checkbox.type = "checkbox";
            checkbox.onchange = () => {
                if (checkbox.checked) chosen.add(model.id);
                else chosen.delete(model.id);
                updateSelection();
            };
            row.append(portrait(model), details, checkbox);
            providers.get(provider).append(row);
            const keywords = [model.name, model.model, model.id, provider].join(" ").toLowerCase();
            options.set(model.id, {row, checkbox, keywords});
        }

        search.oninput = filterModels;
        field("chatMode").onchange = debate.onchange = event => {
            preferredMode = event.target.value;
            updateRules();
        };
        capped.onchange = field("unlimited").onchange = range.oninput = updateRules;
        field("closeMembers").onclick = field("cancelMembers").onclick = () => dialog.close();
        apply.onclick = () => {
            if (!chosen.size || chosen.size > maxMembers) return;
            dialog.close();
            onApply({
                selected: [...chosen],
                mode: debate.checked ? "debate" : "chat",
                limit: debate.checked && capped.checked ? Number(range.value) : 0,
            });
        };
        updateSelection();
        filterModels();
        dialog.showModal();
        field("modelResults").scrollTop = selection.scrollTop = 0;
        dialog.querySelector(".picker-layout").scrollTop = 0;
        dialog.querySelector(".picker-options").scrollTop = 0;
    };
})();
