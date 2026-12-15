// Shared Pinterest-style left navigation rail, AI Create dialog, Tools & AI Settings (v0.8.0)

let shellMounted = false;
let shellOptions = {};

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
}

function ensureShellCss() {
    if (document.querySelector('link[data-waxa-shell-css]')) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = "/waxa/static/waxa_shell_v080.css?v=0.8.0-dev";
    link.dataset.waxaShellCss = "1";
    document.head.append(link);
}

async function apiPost(url, data) {
    const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data || {}),
    });
    return await res.json();
}

export async function openAiSettingsDialog() {
    document.querySelector(".waxa-shell-backdrop[data-kind='ai-settings']")?.remove();
    const backdrop = el("div", "waxa-shell-backdrop");
    backdrop.dataset.kind = "ai-settings";

    const dialog = el("div", "waxa-shell-dialog");
    const head = el("div", "waxa-shell-head");
    head.append(el("h3", "waxa-shell-title", "AI 模型与接口设置"));
    const closeBtn = el("button", "waxa-shell-close", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => backdrop.remove());
    head.append(closeBtn);
    dialog.append(head);

    let current = {};
    try {
        current = await fetch("/waxa/ai/settings").then((r) => r.json());
    } catch {}
    const presets = current.presets || {
        openai: { label: "OpenAI", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
        deepseek: { label: "DeepSeek", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
        qwen: { label: "通义千问 (DashScope)", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-plus" },
        ollama: { label: "Ollama (本地)", base_url: "http://127.0.0.1:11434/v1", model: "qwen2.5:7b" },
        custom: { label: "自定义 OpenAI 兼容", base_url: "", model: "" },
    };

    const providerField = el("div", "waxa-ai-field");
    providerField.append(el("label", "", "服务商预设（OpenAI 兼容协议）"));
    const providerSel = document.createElement("select");
    providerSel.className = "waxa-ai-input";
    for (const [k, v] of Object.entries(presets)) {
        const opt = document.createElement("option");
        opt.value = k;
        opt.textContent = v.label || k;
        providerSel.append(opt);
    }
    providerSel.value = current.provider || "openai";
    providerField.append(providerSel);

    const baseField = el("div", "waxa-ai-field");
    baseField.append(el("label", "", "Base URL"));
    const baseInput = el("input", "waxa-ai-input");
    baseInput.value = current.base_url || "";
    baseInput.placeholder = "https://api.openai.com/v1";
    baseField.append(baseInput);

    const modelField = el("div", "waxa-ai-field");
    modelField.append(el("label", "", "Model 名称"));
    const modelInput = el("input", "waxa-ai-input");
    modelInput.value = current.model || "";
    modelInput.placeholder = "gpt-4o-mini / deepseek-chat / qwen-plus";
    modelField.append(modelInput);

    const keyField = el("div", "waxa-ai-field");
    keyField.append(el("label", "", `API Key${current.has_key ? `（已保存：${current.key_hint}，留空则保持不变）` : "（本地 Ollama 可留空）"}`));
    const keyInput = el("input", "waxa-ai-input");
    keyInput.type = "password";
    keyInput.placeholder = current.has_key ? "输入新 Key 以覆盖，或留空保持不变" : "sk-...";
    keyField.append(keyInput);

    providerSel.addEventListener("change", () => {
        const p = presets[providerSel.value];
        if (p && p.base_url) baseInput.value = p.base_url;
        if (p && p.model) modelInput.value = p.model;
    });

    const status = el("div", "", "");
    status.style.fontSize = "12px";
    status.style.color = "var(--waxa-modal-muted)";

    const foot = el("div", "waxa-create-foot");
    const testBtn = el("button", "waxa-shell-btn", "保存并测试连通性");
    testBtn.type = "button";
    const saveBtn = el("button", "waxa-shell-btn is-primary", "保存设置");
    saveBtn.type = "button";

    const doSave = async () => {
        const payload = {
            provider: providerSel.value,
            base_url: baseInput.value.trim(),
            model: modelInput.value.trim(),
        };
        if (keyInput.value.trim()) payload.api_key = keyInput.value.trim();
        return await apiPost("/waxa/ai/settings", payload);
    };

    saveBtn.addEventListener("click", async () => {
        saveBtn.disabled = true;
        try {
            const res = await doSave();
            status.textContent = res?.ok ? "已保存 AI 接口配置。" : "保存失败。";
        } finally {
            saveBtn.disabled = false;
        }
    });

    testBtn.addEventListener("click", async () => {
        testBtn.disabled = true;
        status.textContent = "正在测试模型连通性…";
        try {
            await doSave();
            const res = await apiPost("/waxa/ai/test", {});
            status.textContent = res?.ok ? `连通成功（${res.model}）：${res.reply}` : (res?.message || "测试失败");
        } catch {
            status.textContent = "请求失败，请检查网络或接口地址。";
        } finally {
            testBtn.disabled = false;
        }
    });

    foot.append(testBtn, saveBtn);
    dialog.append(providerField, baseField, modelField, keyField, status, foot);
    backdrop.append(dialog);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);
}

export function openCreateDialog(initialPrompt = "") {
    document.querySelector(".waxa-shell-backdrop[data-kind='create']")?.remove();
    const backdrop = el("div", "waxa-shell-backdrop");
    backdrop.dataset.kind = "create";

    const dialog = el("div", "waxa-shell-dialog");
    const head = el("div", "waxa-shell-head");
    head.append(el("h3", "waxa-shell-title", "灵感创作 · AI 对话框"));
    const headRight = el("div", "");
    headRight.style.cssText = "display:flex;align-items:center;gap:8px;";
    const aiCfgBtn = el("button", "waxa-create-pill", "⚙ AI 接口");
    aiCfgBtn.type = "button";
    aiCfgBtn.addEventListener("click", () => void openAiSettingsDialog());
    const closeBtn = el("button", "waxa-shell-close", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => backdrop.remove());
    headRight.append(aiCfgBtn, closeBtn);
    head.append(headRight);
    dialog.append(head);

    const chatLog = el("div", "waxa-ai-chatlog");
    chatLog.hidden = true;
    const history = [];

    const textarea = el("textarea", "waxa-create-textarea");
    textarea.placeholder = "写下任何灵感或指令，例如：\n• 画一张雨夜古寺山门的概念图\n• 把刚才的图做成 5 秒推镜头视频\n• 写一个三幕短剧分镜脚本\n点击「发送给 AI」直接对话创作，或「仅记录灵感」稍后处理…";
    textarea.value = initialPrompt || "";

    const attachments = [];
    const attsWrap = el("div", "waxa-create-atts");
    const intentPill = el("span", "waxa-create-pill is-accent", "智能识别：灵感记录");
    let detectedIntent = "note";

    const renderAtts = () => {
        attsWrap.replaceChildren();
        attachments.forEach((att, idx) => {
            const chip = el("span", "waxa-create-att-chip", `${att.kind.toUpperCase()} · ${att.name}`);
            const rm = el("button", "waxa-shell-close", "×");
            rm.type = "button";
            rm.style.width = "18px";
            rm.style.height = "18px";
            rm.style.fontSize = "12px";
            rm.addEventListener("click", () => {
                attachments.splice(idx, 1);
                renderAtts();
                void refreshIntent();
            });
            chip.append(rm);
            attsWrap.append(chip);
        });
    };

    let timer = null;
    const refreshIntent = async () => {
        const text = textarea.value.trim();
        if (!text && !attachments.length) {
            detectedIntent = "note";
            intentPill.textContent = "智能识别：灵感记录";
            return;
        }
        try {
            const res = await apiPost("/waxa/create/interpret", { prompt: text, attachments, save: false });
            if (res?.ok) {
                detectedIntent = res.intent || "note";
                intentPill.textContent = `智能识别：${res.label || detectedIntent}`;
            }
        } catch {}
    };

    textarea.addEventListener("input", () => {
        clearTimeout(timer);
        timer = setTimeout(() => void refreshIntent(), 260);
    });

    const bar = el("div", "waxa-create-bar");
    bar.append(intentPill);

    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.multiple = true;
    fileInput.accept = "image/*,video/*,audio/*,.txt,.md";
    fileInput.hidden = true;
    fileInput.addEventListener("change", () => {
        for (const f of fileInput.files || []) {
            let kind = "text";
            if (f.type.startsWith("image/")) kind = "image";
            else if (f.type.startsWith("video/")) kind = "video";
            else if (f.type.startsWith("audio/")) kind = "audio";
            attachments.push({ name: f.name, kind, size: f.size });
        }
        fileInput.value = "";
        renderAtts();
        void refreshIntent();
    });

    const attachBtn = el("button", "waxa-create-pill", "＋ 添加参考（图 / 音 / 视 / 文）");
    attachBtn.type = "button";
    attachBtn.addEventListener("click", () => fileInput.click());
    bar.append(attachBtn, fileInput);

    const projSelect = document.createElement("select");
    projSelect.className = "waxa-create-pill";
    projSelect.innerHTML = `<option value="">不绑定项目（全局灵感）</option>`;
    fetch("/waxa/projects/list")
        .then((r) => r.json())
        .then((data) => {
            for (const p of data?.projects || []) {
                const opt = document.createElement("option");
                opt.value = p.id;
                opt.textContent = `关联：${p.title || "未命名项目"}`;
                projSelect.append(opt);
            }
        })
        .catch(() => {});

    const statusLine = el("div", "", "");
    statusLine.style.fontSize = "12px";
    statusLine.style.color = "var(--waxa-modal-muted)";

    const foot = el("div", "waxa-create-foot");
    foot.append(projSelect);

    const actions = el("div", "");
    actions.style.display = "flex";
    actions.style.gap = "8px";

    const saveBtn = el("button", "waxa-shell-btn", "仅记录灵感");
    saveBtn.type = "button";
    saveBtn.addEventListener("click", async () => {
        const text = textarea.value.trim();
        if (!text && !attachments.length) {
            statusLine.textContent = "请先输入灵感内容或添加附件。";
            return;
        }
        saveBtn.disabled = true;
        try {
            const res = await apiPost("/waxa/create/interpret", {
                prompt: text,
                attachments,
                project_id: projSelect.value || "",
                save: true,
            });
            if (res?.ok) {
                statusLine.textContent = `已保存至灵感库（${res.label}）。`;
                window.dispatchEvent(new CustomEvent("waxa:inspiration-created", { detail: res.inspiration }));
                setTimeout(() => backdrop.remove(), 450);
            }
        } finally {
            saveBtn.disabled = false;
        }
    });

    const aiSendBtn = el("button", "waxa-shell-btn is-primary", "发送给 AI");
    aiSendBtn.type = "button";
    const sendToAi = async () => {
        const text = textarea.value.trim();
        if (!text && !attachments.length) {
            statusLine.textContent = "请先输入创作想法。";
            return;
        }
        chatLog.hidden = false;
        chatLog.append(el("div", "waxa-ai-msg is-user", text || "(附件参考)"));
        chatLog.scrollTop = chatLog.scrollHeight;
        textarea.value = "";
        aiSendBtn.disabled = true;
        statusLine.textContent = "AI 思考中…";
        try {
            const res = await apiPost("/waxa/ai/chat", {
                prompt: text,
                attachments,
                history,
                project_id: projSelect.value || "",
                save: true,
            });
            if (res?.ok) {
                history.push({ role: "user", content: text }, { role: "assistant", content: res.reply });
                chatLog.append(el("div", "waxa-ai-msg is-assistant", res.reply));
                chatLog.scrollTop = chatLog.scrollHeight;
                statusLine.textContent = `已完成并自动存入灵感库（${res.model || ""} · ${res.label || ""}）。`;
                window.dispatchEvent(new CustomEvent("waxa:inspiration-created", { detail: res.inspiration }));
            } else {
                chatLog.append(el("div", "waxa-ai-msg is-assistant", res?.message || "AI 暂不可用，请点击右上角「⚙ AI 接口」完成配置。"));
                statusLine.textContent = res?.configured === false ? "尚未配置 AI 接口，可点击右上角「⚙ AI 接口」填写。" : (res?.message || "请求失败");
            }
        } catch {
            statusLine.textContent = "网络请求失败。";
        } finally {
            aiSendBtn.disabled = false;
        }
    };
    aiSendBtn.addEventListener("click", () => void sendToAi());

    actions.append(saveBtn, aiSendBtn);
    foot.append(actions);

    dialog.append(chatLog, textarea, bar, attsWrap, statusLine, foot);
    backdrop.append(dialog);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);
    textarea.focus();
}

export async function openToolsDialog() {
    document.querySelector(".waxa-shell-backdrop[data-kind='tools']")?.remove();
    const backdrop = el("div", "waxa-shell-backdrop");
    backdrop.dataset.kind = "tools";

    const dialog = el("div", "waxa-shell-dialog");
    const head = el("div", "waxa-shell-head");
    head.append(el("h3", "waxa-shell-title", "Waxa Tools · 工具与 AI 接口"));
    const closeBtn = el("button", "waxa-shell-close", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => backdrop.remove());
    head.append(closeBtn);
    dialog.append(head);

    const grid = el("div", "waxa-tools-grid");

    const addTool = (title, desc, btnText, onClick) => {
        const card = el("div", "waxa-tool-card");
        card.append(el("h4", "", title), el("p", "", desc));
        if (btnText) {
            const btn = el("button", "waxa-shell-btn", btnText);
            btn.type = "button";
            btn.style.alignSelf = "flex-start";
            btn.style.marginTop = "4px";
            btn.addEventListener("click", onClick);
            card.append(btn);
        }
        grid.append(card);
    };

    addTool("AI 模型与接口配置", "配置 OpenAI / DeepSeek / 通义千问 / Ollama 等大模型 API，驱动「Create」对话创作。", "配置 AI 接口", () => {
        backdrop.remove();
        void openAiSettingsDialog();
    });

    addTool("目录扫描刷新", "立即扫描本地输出目录并同步最新生成的文件。", "立即扫描", async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        btn.textContent = "扫描中…";
        try {
            await apiPost("/waxa/assets/scan", {});
            btn.textContent = "扫描完成";
        } catch {
            btn.textContent = "扫描失败";
        }
    });

    addTool("生产后端与 MCP", "查看当前连接的 ComfyUI / 外部推理服务与 MCP 协议状态。", "检测连通性", async (ev) => {
        const btn = ev.currentTarget;
        try {
            const res = await fetch("/waxa/providers").then((r) => r.json());
            const names = (res?.providers || []).map((p) => `${p.name}(${p.status || "ready"})`).join(" / ");
            btn.textContent = names || "已就绪";
        } catch {
            btn.textContent = "检测失败";
        }
    });

    addTool("资产管理与重复合并", "前往 Assets 视图处理重复记录、批次归组与多版本合并。", "打开 Assets", () => {
        window.location.href = "/waxa/assets";
    });

    dialog.append(grid);
    backdrop.append(dialog);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);
}

export function mountWaxaSidebar(options = {}) {
    shellOptions = { ...shellOptions, ...options };
    if (shellMounted) return;
    shellMounted = true;
    ensureShellCss();
    document.body.classList.add("waxa-has-rail");

    const path = window.location.pathname;
    const active =
        options.active ||
        (path.startsWith("/waxa/assets")
            ? "assets"
            : path.startsWith("/waxa/projects")
              ? "studio"
              : "home");

    const rail = el("aside", "waxa-rail");
    rail.setAttribute("aria-label", "Waxa 主导航");

    const top = el("div", "waxa-rail-top");
    const bottom = el("div", "waxa-rail-bottom");

    const makeLink = (key, label, href, svgPath, extraClass = "") => {
        const a = el("a", `waxa-rail-item${active === key ? " is-active" : ""}${extraClass ? " " + extraClass : ""}`);
        a.href = href;
        a.title = label;
        a.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${svgPath}</svg>`;
        a.append(el("span", "waxa-rail-label", label));
        return a;
    };

    const makeBtn = (key, label, svgPath, onClick, extraClass = "") => {
        const btn = el("button", `waxa-rail-item${active === key ? " is-active" : ""}${extraClass ? " " + extraClass : ""}`);
        btn.type = "button";
        btn.title = label;
        btn.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${svgPath}</svg>`;
        btn.append(el("span", "waxa-rail-label", label));
        btn.addEventListener("click", onClick);
        return btn;
    };

    top.append(
        makeLink("home", "Waxa", "/waxa", `<path d="M3 10.5L12 3l9 7.5"/><path d="M5 9.5V20h14V9.5"/>`),
        makeBtn("create", "Create", `<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>`, () => openCreateDialog(), "is-create"),
        makeLink("assets", "Assets", "/waxa/assets", `<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>`),
        makeLink("studio", "Studio", "/waxa/projects", `<rect x="2.5" y="4" width="19" height="16" rx="2"/><path d="M2.5 9h19M8 4v16M16 4v16"/>`),
        makeBtn("tools", "Tools", `<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>`, () => void openToolsDialog()),
    );

    bottom.append(
        makeBtn(
            "settings",
            "Settings",
            `<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.09a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.09a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>`,
            () => {
                if (typeof shellOptions.onSettings === "function") {
                    shellOptions.onSettings();
                } else {
                    void openAiSettingsDialog();
                }
            },
        ),
    );

    rail.append(top, bottom);
    document.body.prepend(rail);
}
