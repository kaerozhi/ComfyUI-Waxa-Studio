// Shared Pinterest-style left navigation rail, AI Create dialog, and Tools drawer (v0.8.0)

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
    const closeBtn = el("button", "waxa-shell-close", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => backdrop.remove());
    head.append(closeBtn);
    dialog.append(head);

    const textarea = el("textarea", "waxa-create-textarea");
    textarea.placeholder = "写下任何灵感或指令，例如：\n• 画一张雨夜古寺山门的概念图\n• 把刚才的图做成 5 秒推镜头视频\n• 写一个三幕短剧分镜脚本\n也可点击下方按钮添加图片 / 视频 / 音频附件…";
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

    const copyBtn = el("button", "waxa-shell-btn", "复制给 Agent");
    copyBtn.type = "button";
    copyBtn.addEventListener("click", async () => {
        const payload = {
            intent: detectedIntent,
            prompt: textarea.value.trim(),
            project_id: projSelect.value || "",
            attachments,
        };
        try {
            await navigator.clipboard.writeText(JSON.stringify(payload, null, 2));
            statusLine.textContent = "已复制结构化创作指令，可直接粘贴给 Agent 执行。";
        } catch {
            statusLine.textContent = "复制失败，请手动复制文本。";
        }
    });

    const saveBtn = el("button", "waxa-shell-btn is-primary", "记录灵感并解析");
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
                statusLine.textContent = `已保存至灵感库（识别类型：${res.label}）。`;
                window.dispatchEvent(new CustomEvent("waxa:inspiration-created", { detail: res.inspiration }));
                setTimeout(() => backdrop.remove(), 450);
            } else {
                statusLine.textContent = "保存失败，请重试。";
            }
        } catch {
            statusLine.textContent = "网络请求失败。";
        } finally {
            saveBtn.disabled = false;
        }
    });

    actions.append(copyBtn, saveBtn);
    foot.append(actions);

    dialog.append(textarea, bar, attsWrap, statusLine, foot);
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
    head.append(el("h3", "waxa-shell-title", "Waxa Tools · 工具与后端状态"));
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

    addTool("资产管理与重复合并", "前往 Assets 视图处理重复记录、批次归组与多版本合并。", "打开 Assets", () => {
        window.location.href = "/waxa/assets";
    });

    addTool("生产后端与 MCP", "查看当前连接的 ComfyUI / 外部推理服务与 MCP 协议地址。", "检测连通性", async (ev) => {
        const btn = ev.currentTarget;
        try {
            const res = await fetch("/waxa/providers").then((r) => r.json());
            const names = (res?.providers || []).map((p) => `${p.name}(${p.status || "ready"})`).join(" / ");
            btn.textContent = names || "已就绪";
        } catch {
            btn.textContent = "检测失败";
        }
    });

    addTool("项目分镜工作台", "管理多集剧本、分镜时间轴、角色/场景/音频设定与成片导出。", "打开 Studio", () => {
        window.location.href = "/waxa/projects";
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

    // 1. Waxa (整合首页)
    top.append(
        makeLink(
            "home",
            "Waxa",
            "/waxa",
            `<path d="M3 10.5L12 3l9 7.5"/><path d="M5 9.5V20h14V9.5"/>`,
        ),
    );

    // 2. Create (弹出 AI 创作对话框)
    top.append(
        makeBtn(
            "create",
            "Create",
            `<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>`,
            () => openCreateDialog(),
            "is-create",
        ),
    );

    // 3. Assets (资产视图)
    top.append(
        makeLink(
            "assets",
            "Assets",
            "/waxa/assets",
            `<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>`,
        ),
    );

    // 4. Studio (项目视图)
    top.append(
        makeLink(
            "studio",
            "Studio",
            "/waxa/projects",
            `<rect x="2.5" y="4" width="19" height="16" rx="2"/><path d="M2.5 9h19M8 4v16M16 4v16"/>`,
        ),
    );

    // 5. Tools (工具管理)
    top.append(
        makeBtn(
            "tools",
            "Tools",
            `<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>`,
            () => void openToolsDialog(),
        ),
    );

    // Bottom: Settings
    bottom.append(
        makeBtn(
            "settings",
            "Settings",
            `<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.09a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.09a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>`,
            () => {
                if (typeof shellOptions.onSettings === "function") {
                    shellOptions.onSettings();
                } else {
                    window.location.href = "/waxa/assets";
                }
            },
        ),
    );

    rail.append(top, bottom);
    document.body.prepend(rail);
}
