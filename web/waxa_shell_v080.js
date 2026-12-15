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

// Custom rounded frog-themed minimalist SVG icons (inspired by user reference sheets)
const FROG_ICONS = {
    // 蛙夏 Logo (参考图3青蛙头部): 凸起大眼 + 鼻孔小点 + 圆润微笑脸颊
    logo: `<path d="M4.5 14c0-2.6 1.5-4.3 2.5-5.1a3.2 3.2 0 1 1 5-1.2 3.2 3.2 0 1 1 5 1.2c1 .8 2.5 2.5 2.5 5.1 0 3.3-3.4 5.5-7.5 5.5S4.5 17.3 4.5 14Z" fill="currentColor" fill-opacity="0.14"/><circle cx="8.2" cy="7.6" r="1.3" fill="currentColor" stroke="none"/><circle cx="15.8" cy="7.6" r="1.3" fill="currentColor" stroke="none"/><circle cx="10.8" cy="11.2" r="0.6" fill="currentColor" stroke="none"/><circle cx="13.2" cy="11.2" r="0.6" fill="currentColor" stroke="none"/><path d="M7.5 14.5c2.1 2 6.9 2 9 0"/>`,
    // Create (参考图1小蝌蚪): 饱满椭圆头部 + 灵动摆动细尾
    create: `<path d="M6.2 5.4c2.4-1.5 5.4-.5 6.3 1.7.7 1.7-.1 3.7-1.6 4.7 1.4 1.3 1.4 3.4 3.2 4.6 1.6 1.1 3.6.7 5.2 2.2-2.2-.3-4.6.4-6.4-1.1-1.7-1.4-1.7-3.4-3.1-4.5-1.9.7-4.3-.2-5.2-2.1-.9-1.9-.3-4.3 1.6-5.5Z" fill="currentColor" stroke="none"/>`,
    // Assets (参考图3蛙卵群): 紧凑聚团的圆润透明卵泡 + 实心卵核
    assets: `<circle cx="12" cy="12" r="3.1"/><circle cx="12" cy="6.6" r="2.7"/><circle cx="16.8" cy="9.4" r="2.7"/><circle cx="16.8" cy="14.8" r="2.7"/><circle cx="12" cy="17.4" r="2.7"/><circle cx="7.2" cy="14.8" r="2.7"/><circle cx="7.2" cy="9.4" r="2.7"/><circle cx="12" cy="12" r="1.1" fill="currentColor" stroke="none"/><circle cx="12" cy="6.6" r="0.9" fill="currentColor" stroke="none"/><circle cx="16.8" cy="9.4" r="0.9" fill="currentColor" stroke="none"/><circle cx="16.8" cy="14.8" r="0.9" fill="currentColor" stroke="none"/><circle cx="12" cy="17.4" r="0.9" fill="currentColor" stroke="none"/><circle cx="7.2" cy="14.8" r="0.9" fill="currentColor" stroke="none"/><circle cx="7.2" cy="9.4" r="0.9" fill="currentColor" stroke="none"/>`,
    // Studio (参考图5蹲在荷叶上的青蛙): 底部宽荷叶 + 上方蹲坐的圆润青蛙轮廓
    studio: `<ellipse cx="12" cy="18" rx="9.2" ry="3.2" fill="currentColor" fill-opacity="0.14"/><path d="M5.5 18.4l4-1M18.5 18.4l-4-1"/><path d="M8.5 16.5c-1.5-1.5-1.3-4.2.5-5.6-.4-1.2.4-2.5 1.7-2.5.6 0 1 .3 1.3.7.3-.4.7-.7 1.3-.7 1.3 0 2.1 1.3 1.7 2.5 1.8 1.4 2 4.1.5 5.6"/><path d="M10.5 13.5v3M13.5 13.5v3"/><circle cx="10.7" cy="9.6" r="0.7" fill="currentColor" stroke="none"/><circle cx="13.3" cy="9.6" r="0.7" fill="currentColor" stroke="none"/>`,
    // Tools (参考图3青蛙蹼足): 三趾舒展、趾端带圆润吸盘、趾间带弧形蹼膜
    tools: `<path d="M9.5 19.8c-.4-2.3-2.6-4.2-4.6-5.4a1.6 1.6 0 1 1 2-2.4c1.3 1 2.2 2.2 3.1 3.3-.2-2.7-.2-5.6-.3-8.1a1.7 1.7 0 1 1 3.4 0c.2 2.5.5 5.2.9 7.6 1.3-1.9 2.5-3.9 3.6-5.5a1.6 1.6 0 1 1 2.6 1.8c-1.3 2-2.8 4.4-4.2 6.8-.8 1.5-1.4 2.3-2.9 2.6-1.7.3-3.2.2-3.6-.7Z" fill="currentColor" fill-opacity="0.14"/>`,
    // Settings: 青蛙圆形大眼 + 弧形睫毛（极简神似齿轮）
    settings: `<circle cx="12" cy="14" r="4.8"/><circle cx="12" cy="14" r="1.8" fill="currentColor" stroke="none"/><path d="M12 6.5v-2.2M7.4 8l-1.5-1.8M16.6 8l1.5-1.8M4.5 11.2l-2-.8M19.5 11.2l2-.8"/>`,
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
