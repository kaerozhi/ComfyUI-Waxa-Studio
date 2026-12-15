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
    head.append(el("h3", "waxa-shell-title", "Create"));
    const closeBtn = el("button", "waxa-shell-close", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => backdrop.remove());
    head.append(closeBtn);
    dialog.append(head);

    const chatLog = el("div", "waxa-ai-chatlog");
    chatLog.hidden = true;
    const history = [];

    const textarea = el("textarea", "waxa-create-textarea");
    textarea.placeholder = "描述你想创作的内容，或拖拽图片 / 视频 / 音频到这里…";
    textarea.value = initialPrompt || "";

    const attachments = [];
    const attsWrap = el("div", "waxa-create-atts");
    attsWrap.hidden = true;

    const renderAtts = () => {
        attsWrap.replaceChildren();
        attsWrap.hidden = attachments.length === 0;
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
            });
            chip.append(rm);
            attsWrap.append(chip);
        });
    };

    const addFiles = (fileList) => {
        for (const f of fileList || []) {
            let kind = "text";
            if (f.type?.startsWith("image/")) kind = "image";
            else if (f.type?.startsWith("video/")) kind = "video";
            else if (f.type?.startsWith("audio/")) kind = "audio";
            attachments.push({ name: f.name, kind, size: f.size });
        }
        renderAtts();
    };

    textarea.addEventListener("dragover", (e) => {
        e.preventDefault();
        textarea.classList.add("is-dragover");
    });
    textarea.addEventListener("dragleave", () => textarea.classList.remove("is-dragover"));
    textarea.addEventListener("drop", (e) => {
        e.preventDefault();
        textarea.classList.remove("is-dragover");
        if (e.dataTransfer?.files?.length) addFiles(e.dataTransfer.files);
    });

    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.multiple = true;
    fileInput.accept = "image/*,video/*,audio/*,.txt,.md";
    fileInput.hidden = true;
    fileInput.addEventListener("change", () => {
        addFiles(fileInput.files);
        fileInput.value = "";
    });

    const foot = el("div", "waxa-create-foot");
    const leftBar = el("div", "waxa-create-bar");
    const attachBtn = el("button", "waxa-create-pill", "+");
    attachBtn.type = "button";
    attachBtn.title = "添加附件";
    attachBtn.addEventListener("click", () => fileInput.click());

    const projSelect = document.createElement("select");
    projSelect.className = "waxa-create-pill";
    projSelect.innerHTML = `<option value="">新项目</option>`;
    fetch("/waxa/projects/list")
        .then((r) => r.json())
        .then((data) => {
            for (const p of data?.projects || []) {
                const opt = document.createElement("option");
                opt.value = p.id;
                opt.textContent = p.title || "未命名项目";
                projSelect.append(opt);
            }
        })
        .catch(() => {});
    leftBar.append(attachBtn, projSelect, fileInput);

    const rightBar = el("div", "waxa-create-bar");
    const modelSelect = document.createElement("select");
    modelSelect.className = "waxa-create-pill";
    modelSelect.title = "选择 AI 模型";
    modelSelect.innerHTML = `<option value="">默认模型</option>`;
    fetch("/waxa/ai/settings")
        .then((r) => r.json())
        .then((s) => {
            const cur = s?.model || "";
            if (cur) {
                modelSelect.innerHTML = `<option value="${cur}">${cur}</option>`;
            }
            for (const preset of Object.values(s?.presets || {})) {
                if (preset?.model && preset.model !== cur) {
                    const opt = document.createElement("option");
                    opt.value = preset.model;
                    opt.textContent = preset.model;
                    modelSelect.append(opt);
                }
            }
        })
        .catch(() => {});

    let thinkingMode = false;
    const thinkBtn = el("button", "waxa-create-pill", "思考");
    thinkBtn.type = "button";
    thinkBtn.title = "切换思考模式";
    thinkBtn.addEventListener("click", () => {
        thinkingMode = !thinkingMode;
        thinkBtn.classList.toggle("is-accent", thinkingMode);
    });

    const sendBtn = el("button", "waxa-shell-btn is-primary", "发送");
    sendBtn.type = "button";

    const sendToAi = async () => {
        const text = textarea.value.trim();
        if (!text && !attachments.length) return;
        chatLog.hidden = false;
        chatLog.append(el("div", "waxa-ai-msg is-user", text || "(附件参考)"));
        chatLog.scrollTop = chatLog.scrollHeight;
        textarea.value = "";
        sendBtn.disabled = true;
        try {
            const res = await apiPost("/waxa/ai/chat", {
                prompt: text,
                attachments,
                history,
                project_id: projSelect.value || "",
                model: modelSelect.value || "",
                thinking: thinkingMode,
                save: true,
            });
            if (res?.ok) {
                history.push({ role: "user", content: text }, { role: "assistant", content: res.reply });
                chatLog.append(el("div", "waxa-ai-msg is-assistant", res.reply));
                chatLog.scrollTop = chatLog.scrollHeight;
            } else {
                chatLog.append(el("div", "waxa-ai-msg is-assistant", res?.message || "请先在 Settings -> API 配置 AI 接口。"));
                chatLog.scrollTop = chatLog.scrollHeight;
            }
        } catch {
            chatLog.append(el("div", "waxa-ai-msg is-assistant", "网络请求失败。"));
        } finally {
            sendBtn.disabled = false;
        }
    };
    sendBtn.addEventListener("click", () => void sendToAi());
    textarea.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
            e.preventDefault();
            void sendToAi();
        }
    });

    rightBar.append(modelSelect, thinkBtn, sendBtn);
    foot.append(leftBar, rightBar);

    dialog.append(chatLog, textarea, attsWrap, foot);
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
        makeLink("home", "Waxa Studio · 首页", "/waxa", FROG_ICONS.logo, "is-logo"),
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

    // Mobile horizontal top bar: hide on scroll down, reveal on scroll up
    const lastScrollByEl = new WeakMap();
    const setHidden = (hide) => {
        rail.classList.toggle("is-mobile-hidden", hide);
        document.body.classList.toggle("waxa-rail-hidden", hide);
    };
    const onScrollCapture = (ev) => {
        if (window.innerWidth > 720) {
            if (rail.classList.contains("is-mobile-hidden")) setHidden(false);
            return;
        }
        const t = ev.target === document ? (document.scrollingElement || document.documentElement) : ev.target;
        if (!t || typeof t.scrollTop !== "number") return;
        const cur = Math.max(0, t.scrollTop || 0);
        const prev = lastScrollByEl.get(t);
        lastScrollByEl.set(t, cur);
        if (prev === undefined) return;
        const delta = cur - prev;
        if (cur <= 12 || delta < -6) {
            setHidden(false);
        } else if (delta > 8 && cur > 40) {
            setHidden(true);
        }
    };
    document.addEventListener("scroll", onScrollCapture, { passive: true, capture: true });
    window.addEventListener("resize", () => {
        if (window.innerWidth > 720) setHidden(false);
    });
}
