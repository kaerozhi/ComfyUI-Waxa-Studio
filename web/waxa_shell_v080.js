// Shared Pinterest-style left navigation rail (pure frog-themed icons), Create dialog & Tools (v0.8.0)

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

export function openCreateDialog(initialPrompt = "") {
    document.querySelector(".waxa-shell-backdrop[data-kind='create']")?.remove();
    const backdrop = el("div", "waxa-shell-backdrop");
    backdrop.dataset.kind = "create";

    const dialog = el("div", "waxa-shell-dialog");
    const head = el("div", "waxa-shell-head");
    head.append(el("h3", "waxa-shell-title", "灵感创作 · AI 对话框"));
    const headRight = el("div", "");
    headRight.style.cssText = "display:flex;align-items:center;gap:8px;";
    const aiCfgBtn = el("a", "waxa-create-pill", "⚙ AI 接口");
    aiCfgBtn.href = "/waxa/settings?tab=api";
    aiCfgBtn.style.textDecoration = "none";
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
                chatLog.append(el("div", "waxa-ai-msg is-assistant", res?.message || "AI 暂不可用，请前往 Settings -> API 完成配置。"));
                statusLine.textContent = res?.configured === false ? "尚未配置 AI 接口，可点击右上角「⚙ AI 接口」。" : (res?.message || "请求失败");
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
    head.append(el("h3", "waxa-shell-title", "Tools · 工具与后端状态"));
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

    addTool("AI 模型与 API 接口", "配置 OpenAI / DeepSeek / 通义千问 / Ollama 等大模型接入。", "前往设置", () => {
        window.location.href = "/waxa/settings?tab=api";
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

    addTool("生产后端与 MCP", "查看当前连接的 ComfyUI / 外部推理服务状态。", "检测连通性", async (ev) => {
        const btn = ev.currentTarget;
        try {
            const res = await fetch("/waxa/providers").then((r) => r.json());
            const names = (res?.providers || []).map((p) => `${p.name}(${p.status || "ready"})`).join(" / ");
            btn.textContent = names || "已就绪";
        } catch {
            btn.textContent = "检测失败";
        }
    });

    addTool("文件夹与重复清理", "管理隐藏目录、重复资产合并与同批归组。", "前往设置", () => {
        window.location.href = "/waxa/settings?tab=folders";
    });

    dialog.append(grid);
    backdrop.append(dialog);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);
}

// Custom rounded frog-themed minimalist SVG icons
const FROG_ICONS = {
    // 蛙夏 Logo: 两只圆润青蛙大眼 + 微笑唇线
    logo: `<circle cx="8" cy="9" r="3.4"/><circle cx="16" cy="9" r="3.4"/><circle cx="8.2" cy="8.8" r="1.1" fill="currentColor" stroke="none"/><circle cx="15.8" cy="8.8" r="1.1" fill="currentColor" stroke="none"/><path d="M5.5 15.2c2.2 2.9 10.8 2.9 13 0"/>`,
    // Create: 小蝌蚪（圆润头部 + 灵动小尾巴）
    create: `<circle cx="9.5" cy="9.5" r="4.5" fill="currentColor" fill-opacity="0.16"/><circle cx="9.5" cy="9.5" r="4.5"/><path d="M13 12.6c2.5 1.8 2.2 4.6 4.6 5.8 1.2.6 2.3.3 2.9-.4"/>`,
    // Assets: 若干青蛙卵粘连状态（圆润透明胶质卵群 + 卵核）
    assets: `<circle cx="8.5" cy="9" r="4.4"/><circle cx="15.5" cy="9.5" r="4.1"/><circle cx="12" cy="15.4" r="4.3"/><circle cx="8.5" cy="9" r="1.4" fill="currentColor" stroke="none"/><circle cx="15.5" cy="9.5" r="1.3" fill="currentColor" stroke="none"/><circle cx="12" cy="15.4" r="1.4" fill="currentColor" stroke="none"/>`,
    // Studio: 一片圆形荷叶（带经典圆润缺口 + 柔和叶脉）
    studio: `<path d="M12 12L19.6 7.4A9 9 0 1 1 14.5 3.4L12 12Z"/><path d="M12 12c-2.2-1.8-4.4-2.8-6.4-3.1M12 12c-2.6.6-4.8 1.9-6.3 3.4M12 12c.7 2.4 1.2 4.7 1.2 6.8"/>`,
    // Tools: 青蛙的蹼（三趾圆润扇形蹼足）
    tools: `<path d="M12 20v-4"/><path d="M6.2 14.2c-1.8-2.6-2-6.2-.2-7.3 1.5-.9 3.4 1.3 4.2 3.6.7-2.6 1.2-5.5 2.8-5.5s2.1 2.9 2.8 5.5c.8-2.3 2.7-4.5 4.2-3.6 1.8 1.1 1.6 4.7-.2 7.3-1.4 2-3.8 2.6-7.8 2.6s-6.4-.6-7.8-2.6Z"/>`,
    // Settings: 青蛙圆形大眼 + 弧形睫毛（极简神似齿轮）
    settings: `<circle cx="12" cy="14" r="4.5"/><circle cx="12" cy="14" r="1.6" fill="currentColor" stroke="none"/><path d="M12 6.8v-2M7.6 8.3l-1.3-1.6M16.4 8.3l1.3-1.6M4.8 11.4l-1.8-.8M19.2 11.4l1.8-.8"/>`,
};

export function mountWaxaSidebar(options = {}) {
    shellOptions = { ...shellOptions, ...options };
    if (shellMounted) return;
    shellMounted = true;
    ensureShellCss();
    document.body.classList.add("waxa-has-rail");

    const path = window.location.pathname;
    const active =
        options.active ||
        (path.startsWith("/waxa/settings")
            ? "settings"
            : path.startsWith("/waxa/assets")
              ? "assets"
              : path.startsWith("/waxa/projects")
                ? "studio"
                : "home");

    const rail = el("aside", "waxa-rail");
    rail.setAttribute("aria-label", "Waxa 主导航");

    const top = el("div", "waxa-rail-top");
    const bottom = el("div", "waxa-rail-bottom");

    const makeLink = (key, title, href, svgInner, extraClass = "") => {
        const a = el("a", `waxa-rail-item${active === key ? " is-active" : ""}${extraClass ? " " + extraClass : ""}`);
        a.href = href;
        a.title = title;
        a.setAttribute("aria-label", title);
        a.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${svgInner}</svg>`;
        return a;
    };

    const makeBtn = (key, title, svgInner, onClick, extraClass = "") => {
        const btn = el("button", `waxa-rail-item${active === key ? " is-active" : ""}${extraClass ? " " + extraClass : ""}`);
        btn.type = "button";
        btn.title = title;
        btn.setAttribute("aria-label", title);
        btn.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${svgInner}</svg>`;
        btn.addEventListener("click", onClick);
        return btn;
    };

    top.append(
        makeLink("home", "Waxa · 首页与灵感创作", "/waxa", FROG_ICONS.logo, "is-logo"),
        makeBtn("create", "Create · AI 创作对话", FROG_ICONS.create, () => openCreateDialog()),
        makeLink("assets", "Assets · 资产管理", "/waxa/assets", FROG_ICONS.assets),
        makeLink("studio", "Studio · 项目工作台", "/waxa/projects", FROG_ICONS.studio),
        makeBtn("tools", "Tools · 工具箱", FROG_ICONS.tools, () => void openToolsDialog()),
    );

    bottom.append(
        makeLink("settings", "Settings · 系统设置", "/waxa/settings", FROG_ICONS.settings),
    );

    rail.append(top, bottom);
    document.body.prepend(rail);
}
