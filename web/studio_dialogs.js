// Shared themed modal dialogs for Waxa Studio (replaces native window.prompt / window.confirm).

function el(tag, className = "", text = "") {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
}

export function openConfirmModal({
    title = "确认操作",
    message = "",
    confirmLabel = "确认",
    cancelLabel = "取消",
    danger = false,
} = {}) {
    return new Promise((resolve) => {
        const backdrop = el("div", "waxa-studio-modal-back");
        const modal = el("div", "waxa-studio-modal");
        modal.style.maxWidth = "420px";
        modal.setAttribute("role", "dialog");

        let settled = false;
        const finish = (val) => {
            if (settled) return;
            settled = true;
            window.removeEventListener("keydown", onKey);
            backdrop.remove();
            resolve(val);
        };
        const onKey = (ev) => {
            if (ev.key === "Escape") finish(false);
            else if (ev.key === "Enter") finish(true);
        };

        const head = el("div", "waxa-studio-modal-head");
        head.append(el("h3", "", title));
        const xBtn = el("button", "waxa-studio-iconbtn", "×");
        xBtn.type = "button";
        xBtn.addEventListener("click", () => finish(false));
        head.append(xBtn);

        const body = el("div", "waxa-studio-modal-body");
        const msgEl = el("div", "", message);
        msgEl.style.cssText = "font-size:13px;line-height:1.6;white-space:pre-wrap;";
        body.append(msgEl);

        const foot = el("div", "waxa-studio-modal-foot");
        const cancelBtn = el("button", "waxa-studio-btn", cancelLabel);
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => finish(false));
        const okBtn = el("button", `waxa-studio-btn ${danger ? "is-danger" : "is-primary"}`, confirmLabel);
        okBtn.type = "button";
        okBtn.addEventListener("click", () => finish(true));
        foot.append(cancelBtn, okBtn);

        modal.append(head, body, foot);
        backdrop.append(modal);
        backdrop.addEventListener("click", (ev) => {
            if (ev.target === backdrop) finish(false);
        });
        window.addEventListener("keydown", onKey);
        document.body.append(backdrop);
        okBtn.focus();
    });
}

export function openPromptModal({
    title = "输入内容",
    label = "",
    placeholder = "",
    defaultValue = "",
    confirmLabel = "确认",
    cancelLabel = "取消",
    allowEmpty = false,
} = {}) {
    return new Promise((resolve) => {
        const backdrop = el("div", "waxa-studio-modal-back");
        const modal = el("div", "waxa-studio-modal");
        modal.style.maxWidth = "440px";
        modal.setAttribute("role", "dialog");

        let settled = false;
        const finish = (val) => {
            if (settled) return;
            settled = true;
            window.removeEventListener("keydown", onKey);
            backdrop.remove();
            resolve(val);
        };

        const head = el("div", "waxa-studio-modal-head");
        head.append(el("h3", "", title));
        const xBtn = el("button", "waxa-studio-iconbtn", "×");
        xBtn.type = "button";
        xBtn.addEventListener("click", () => finish(null));
        head.append(xBtn);

        const body = el("div", "waxa-studio-modal-body");
        const field = el("div", "waxa-studio-field");
        if (label) field.append(el("label", "waxa-studio-label", label));
        const input = el("input", "waxa-studio-input");
        input.value = defaultValue ?? "";
        input.placeholder = placeholder;
        field.append(input);
        body.append(field);

        const submit = () => {
            const v = input.value.trim();
            if (!allowEmpty && !v) {
                input.focus();
                return;
            }
            finish(v);
        };
        const onKey = (ev) => {
            if (ev.key === "Escape") finish(null);
            else if (ev.key === "Enter") submit();
        };

        const foot = el("div", "waxa-studio-modal-foot");
        const cancelBtn = el("button", "waxa-studio-btn", cancelLabel);
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => finish(null));
        const okBtn = el("button", "waxa-studio-btn is-primary", confirmLabel);
        okBtn.type = "button";
        okBtn.addEventListener("click", submit);
        foot.append(cancelBtn, okBtn);

        modal.append(head, body, foot);
        backdrop.append(modal);
        backdrop.addEventListener("click", (ev) => {
            if (ev.target === backdrop) finish(null);
        });
        window.addEventListener("keydown", onKey);
        document.body.append(backdrop);
        input.focus();
        input.select();
    });
}

export function openAssetChoiceModal({ title = "选择项目资产", items = [], onPick } = {}) {
    const backdrop = el("div", "waxa-studio-modal-back");
    const modal = el("div", "waxa-studio-modal");
    modal.style.maxWidth = "580px";
    modal.setAttribute("role", "dialog");
    const close = () => backdrop.remove();

    const head = el("div", "waxa-studio-modal-head");
    head.append(el("h3", "", title));
    const xBtn = el("button", "waxa-studio-iconbtn", "×");
    xBtn.type = "button";
    xBtn.addEventListener("click", close);
    head.append(xBtn);

    const body = el("div", "waxa-studio-modal-body");
    const grid = el("div");
    grid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:10px;";
    for (const it of items) {
        const tile = el("button", "waxa-studio-btn");
        tile.type = "button";
        tile.style.cssText = "display:flex;flex-direction:column;align-items:center;gap:6px;padding:8px;height:auto;";
        if (it.thumbUrl) {
            const img = document.createElement("img");
            img.src = it.thumbUrl;
            img.style.cssText = "width:100%;height:82px;object-fit:contain;background:#0d0d11;border-radius:6px;";
            tile.append(img);
        }
        tile.append(el("span", "", it.label));
        tile.addEventListener("click", async () => {
            close();
            if (onPick) await onPick(it.value);
        });
        grid.append(tile);
    }
    body.append(grid);
    modal.append(head, body);
    backdrop.append(modal);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) close();
    });
    document.body.append(backdrop);
}
