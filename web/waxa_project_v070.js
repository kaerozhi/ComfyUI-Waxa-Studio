// Waxa Studio — Project Workspace (powered by ComfyUI Asset Library)
// Three focused views: Project List -> Project Workspace (Storyboard Timeline / Studio Assets / Cuts).

const PLUGIN_VERSION = "0.7.0";

const T = {
    title: "Waxa Studio",
    viewAssets: "资产视图",
    viewProjects: "项目视图",
    viewTimeline: "时间线视图",
    viewTimelineHint: "时间线视图将在后续版本加入",
    newProject: "新建项目",
    backList: "返回项目列表",
    emptyList: "还没有项目",
    emptyHint: "点击「新建项目」开始。所有素材直接引用 ComfyUI 资产库，也可通过「Save Image/Video to Waxa Project」节点在生图/生视频后自动导入。",
    tabEpisodes: "分集列表",
    tabTimeline: "分镜时间轴",
    tabAssets: "角色与设定",
    tabCuts: "导出与成片",
    newEpisode: "＋ 新建剧集",
    newShot: "＋ 新建分镜",
    pickFromLib: "从资产库选入…",
    addVersion: "追加新版本",
    exportXml: "导出 Resolve / Premiere XML",
    exportEdl: "导出 EDL",
    exportJianying: "导出剪映草稿",
    newAsset: "＋ 新建设定",
    save: "保存",
    cancel: "取消",
    del: "删除",
    remove: "移除",
    confirmDelProject: "确认删除这个项目？资产库里的原图和视频不会被删除。",
    confirmDelShot: "确认从当前剧集移除这个分镜？资产库及磁盘文件保留。",
    confirmDelShots: "确认从当前剧集移除选中的 {n} 个分镜？资产库及磁盘文件保留。",
    confirmDelAsset: "确认从当前项目移除这个设定？资产库及磁盘文件保留。",
    pickerTitle: "从资产库选择素材",
    pickerSearch: "搜索文件名或标签…",
    pickerEmpty: "资产库中没有匹配的素材",
    pickerMore: "加载更多",
    untitled: "未命名项目",
    noShots: "当前剧集还没有分镜。点击「＋ 新建分镜」或「从资产库选入…」，或在 ComfyUI 工作流中使用「Save to Waxa Project」节点自动导入。",
    noAssets: "还没有角色、场景或道具设定。",
    noCuts: "暂无导出或成片记录。可在分镜时间轴上方点击导出。",
};

const root = document.getElementById("waxa-project-root");

const state = {
    projects: [],
    project: null,
    episodeId: null,
    tab: "episodes",
    selectedShotId: null,
    selectedShotIds: new Set(),
    multiSelectMode: false,
    lastShotIdx: -1,
    playingSeq: false,
    playScopeIds: null,
    mobileDetailOpen: false,
    previewVer: null,
    showAllShotFields: false,
    loading: false,
};

function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
}

function flash(message, kind = "info") {
    let box = document.querySelector(".waxa-studio-flash");
    if (!box) {
        box = element("div", "waxa-studio-flash");
        document.body.append(box);
    }
    box.textContent = message;
    box.dataset.kind = kind;
    box.classList.add("is-on");
    window.clearTimeout(flash._t);
    flash._t = window.setTimeout(() => box.classList.remove("is-on"), 3200);
}

async function call(url, options = {}) {
    const init = { headers: {} };
    if (options.method) init.method = options.method;
    if (options.json !== undefined) {
        init.method = init.method || "POST";
        init.headers["Content-Type"] = "application/json";
        init.body = JSON.stringify(options.json);
    }
    const resp = await fetch(url, init);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
        throw new Error(data.error || data.message || `HTTP ${resp.status}`);
    }
    return data;
}

function currentEpisode() {
    const eps = state.project?.episodes || [];
    return eps.find((e) => e.id === state.episodeId) || eps[0] || null;
}

function currentShots() {
    const ep = currentEpisode();
    if (!ep) return [];
    return (state.project?.shots || [])
        .filter((s) => s.episode_id === ep.id && s.lifecycle !== "archived")
        .sort((a, b) => (a.timeline_order || 0) - (b.timeline_order || 0));
}

function archivedShots() {
    const ep = currentEpisode();
    if (!ep) return [];
    return (state.project?.shots || [])
        .filter((s) => s.episode_id === ep.id && s.lifecycle === "archived")
        .sort((a, b) => (a.timeline_order || 0) - (b.timeline_order || 0));
}

const CN_DIGITS = "零一二三四五六七八九";

function toCnNum(n) {
    if (n <= 0) return "一";
    if (n < 10) return CN_DIGITS[n];
    if (n === 10) return "十";
    if (n < 20) return `十${CN_DIGITS[n - 10]}`;
    if (n < 100) {
        const t = Math.floor(n / 10);
        const o = n % 10;
        return `${CN_DIGITS[t]}十${o ? CN_DIGITS[o] : ""}`;
    }
    return String(n);
}

function parseActNum(raw) {
    const vals = { 零: 0, 一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 };
    const text = String(raw || "").trim();
    const mCn = text.match(/^第([零一二三四五六七八九十\d]+)幕$/);
    if (mCn) {
        const tok = mCn[1];
        if (/^\d+$/.test(tok)) return Number(tok) || 1;
        if (tok === "十") return 10;
        if (tok.includes("十")) {
            const [l, r] = tok.split("十");
            return (l ? (vals[l] || 1) : 1) * 10 + (r ? (vals[r] || 0) : 0);
        }
        if (tok.length === 1 && tok in vals) return vals[tok] || 1;
    }
    const mEn = text.match(/(\d+)/);
    return mEn ? (Number(mEn[1]) || 1) : 1;
}

function nextActLabel(existingActs) {
    let maxN = 0;
    for (const raw of existingActs) {
        if (String(raw || "").trim()) {
            maxN = Math.max(maxN, parseActNum(raw));
        }
    }
    return `第${toCnNum(Math.max(1, maxN + 1))}幕`;
}

function openPlaceModal({ projectId, episodeId, shotIds, mode = "move", defaultAct = "第一幕", defaultScene = "SCN 1", defaultClip = 1 }) {
    const isCopy = mode === "copy";
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal waxa-studio-modal-sm");
    modal.setAttribute("role", "dialog");
    const close = () => backdrop.remove();

    const head = element("div", "waxa-studio-modal-head");
    head.append(element("h3", "", `${isCopy ? "复制到" : "移动到"}指定位置（共 ${shotIds.length} 个片段）`));
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", close);
    head.append(closeBtn);

    const body = element("div", "waxa-studio-place-body");
    const mkRow = (label, value, placeholder) => {
        const row = element("label", "waxa-studio-field");
        row.append(element("span", "waxa-studio-label", label));
        const inp = element("input", "waxa-studio-input");
        inp.type = "number";
        inp.min = "1";
        inp.step = "1";
        inp.inputMode = "numeric";
        inp.value = String(value);
        inp.placeholder = placeholder;
        row.append(inp);
        return { row, inp };
    };

    const defActNum = parseActNum(defaultAct);
    const scnMatch = String(defaultScene || "").match(/(\d+)/);
    const defScnNum = scnMatch ? (Number(scnMatch[1]) || 1) : 1;

    const actF = mkRow("幕次 (ACT)", defActNum, "1");
    const scnF = mkRow("场景 (SCN)", defScnNum, "1");
    const clipF = mkRow("片段位置 (CLIP)", Math.max(1, Number(defaultClip) || 1), "1");
    body.append(actF.row, scnF.row, clipF.row);

    const foot = element("div", "waxa-studio-modal-foot");
    const cancelBtn = element("button", "waxa-studio-btn", T.cancel);
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", close);
    const okBtn = element("button", "waxa-studio-btn is-primary", isCopy ? "确认复制" : "确认移动");
    okBtn.type = "button";
    okBtn.addEventListener("click", async () => {
        okBtn.disabled = true;
        try {
            await call("/waxa/projects/shots", {
                json: {
                    action: isCopy ? "copy" : "move",
                    project_id: projectId,
                    episode_id: episodeId,
                    shot_ids: shotIds,
                    act: String(Math.max(1, Number(actF.inp.value) || 1)),
                    scene: String(Math.max(1, Number(scnF.inp.value) || 1)),
                    clip: Math.max(1, Number(clipF.inp.value) || 1),
                },
            });
            close();
            if (!isCopy) {
                state.selectedShotIds.clear();
                state.lastShotIdx = -1;
            }
            flash(isCopy ? `已复制 ${shotIds.length} 个片段` : `已移动 ${shotIds.length} 个片段`, "success");
            await reloadProject();
        } catch (err) {
            okBtn.disabled = false;
            flash(err.message || "操作失败", "error");
        }
    });
    foot.append(cancelBtn, okBtn);
    modal.append(head, body, foot);
    backdrop.append(modal);
    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
    document.body.append(backdrop);
    actF.inp.focus();
}

function createDropdownMenu(label, items, btnClass = "waxa-studio-btn") {
    const wrap = element("div", "waxa-studio-export-wrap");
    const btn = element("button", btnClass, `${label} ▾`);
    btn.type = "button";
    const menu = element("div", "waxa-studio-export-menu");
    menu.hidden = true;
    for (const { text, onClick } of items) {
        const item = element("button", "waxa-studio-cardmenu-item", text);
        item.type = "button";
        item.addEventListener("click", (e) => {
            e.stopPropagation();
            menu.hidden = true;
            Promise.resolve(onClick()).catch((err) => flash(err?.message || "操作失败", "error"));
        });
        menu.append(item);
    }
    btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const willOpen = menu.hidden;
        for (const el of document.querySelectorAll(".waxa-studio-export-menu")) {
            el.hidden = true;
        }
        menu.hidden = !willOpen;
        if (willOpen) {
            const rect = btn.getBoundingClientRect();
            menu.style.position = "fixed";
            menu.style.top = `${Math.round(rect.bottom + 6)}px`;
            if (rect.left + 200 > window.innerWidth) {
                menu.style.right = `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`;
                menu.style.left = "auto";
            } else {
                menu.style.left = `${Math.max(8, Math.round(rect.left))}px`;
                menu.style.right = "auto";
            }
        }
    });
    document.addEventListener("click", () => {
        menu.hidden = true;
    });
    wrap.append(btn, menu);
    return wrap;
}

async function deleteShotsSafe(projectId, shotIds) {
    try {
        return await call("/waxa/projects/shots", {
            json: { action: "delete_batch", project_id: projectId, shot_ids: shotIds },
        });
    } catch (err) {
        if (!String(err?.message || "").includes("unknown_action")) throw err;
        for (const sid of shotIds) {
            await call("/waxa/projects/shots", {
                json: { action: "delete", project_id: projectId, shot_id: sid },
            });
        }
        return { ok: true, removed: shotIds.length };
    }
}

function mediaThumbUrl(media) {
    if (!media || media.missing) return "";
    if (media.kind === "video") return media.thumb_url || "";
    return media.url || "";
}

// ------------------------------------------------------------------ navigation

function parseHash() {
    const m = window.location.hash.match(/^#\/p\/([^/]+)(?:\/e\/([^/]+))?/);
    return m ? { projectId: decodeURIComponent(m[1]), episodeId: m[2] ? decodeURIComponent(m[2]) : null } : { projectId: null, episodeId: null };
}

function go(projectId, episodeId = null) {
    if (!projectId) {
        window.location.hash = "#/";
        return;
    }
    const h = episodeId
        ? `#/p/${encodeURIComponent(projectId)}/e/${encodeURIComponent(episodeId)}`
        : `#/p/${encodeURIComponent(projectId)}`;
    if (window.location.hash === h) void applyRoute();
    else window.location.hash = h;
}

let routeToken = 0;

async function applyRoute() {
    const token = ++routeToken;
    const route = parseHash();
    if (!route.projectId) {
        state.project = null;
        state.episodeId = null;
        state.selectedShotId = null;
        await loadList();
        if (token !== routeToken) return;
        paint();
        return;
    }
    try {
        const proj = await call(`/waxa/projects/get?id=${encodeURIComponent(route.projectId)}`);
        if (token !== routeToken) return;
        state.project = proj;
        const eps = proj.episodes || [];
        state.episodeId =
            (route.episodeId && eps.some((e) => e.id === route.episodeId) && route.episodeId) ||
            eps[0]?.id ||
            null;
        state.tab = route.episodeId ? "timeline" : "episodes";
        const shots = currentShots();
        if (!shots.some((s) => s.id === state.selectedShotId)) {
            state.selectedShotId = shots[0]?.id || null;
        }
        paint();
    } catch (err) {
        if (token !== routeToken) return;
        flash(err.message, "error");
        window.location.hash = "#/";
    }
}

async function loadList() {
    const data = await call("/waxa/projects/list");
    state.projects = data.projects || [];
}

async function reloadProject() {
    if (!state.project?.id) return;
    const proj = await call(`/waxa/projects/get?id=${encodeURIComponent(state.project.id)}`);
    state.project = proj;
    const eps = proj.episodes || [];
    if (!eps.some((e) => e.id === state.episodeId)) {
        state.episodeId = eps[0]?.id || null;
    }
    const shots = currentShots();
    if (!shots.some((s) => s.id === state.selectedShotId)) {
        state.selectedShotId = shots[0]?.id || null;
    }
    paint();
}

// ------------------------------------------------------------------ asset picker (from ComfyUI library)

function openAssetPicker({ kind = "all", title = T.pickerTitle, multiple = false, excludeIds = null, onPick }) {
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.setAttribute("role", "dialog");
    const ac = new AbortController();
    const closePicker = () => {
        ac.abort();
        backdrop.remove();
    };

    const head = element("div", "waxa-studio-modal-head");
    head.append(element("h3", "", title));
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", closePicker);
    head.append(closeBtn);

    const bar = element("div", "waxa-studio-picker-bar");
    const search = element("input", "waxa-studio-input");
    search.placeholder = T.pickerSearch;
    const sourceSelect = element("select", "waxa-studio-select");
    for (const [v, l] of [["output", "仅 Output 目录"], ["media", "全部媒体 (含 Input/Temp)"]]) {
        const o = element("option", "", l);
        o.value = v;
        sourceSelect.append(o);
    }
    sourceSelect.value = "output";
    const kindSelect = element("select", "waxa-studio-select");
    for (const [v, l] of [["all", "全部类型"], ["video", "仅视频"], ["image", "仅图片"]]) {
        const o = element("option", "", l);
        o.value = v;
        kindSelect.append(o);
    }
    kindSelect.value = kind;
    bar.append(search, sourceSelect, kindSelect);

    const grid = element("div", "waxa-studio-picker-grid");
    const foot = element("div", "waxa-studio-modal-foot");
    const moreBtn = element("button", "waxa-studio-btn", T.pickerMore);
    moreBtn.type = "button";
    moreBtn.hidden = true;

    const loadedItems = [];
    const cardEls = new Map();
    const picked = new Map();
    let lastIndex = -1;
    let suppressClick = false;

    const footLeft = element("div", "waxa-studio-picker-foot-left");
    const footRight = element("div", "waxa-studio-picker-foot-right");
    const countLabel = element("span", "waxa-studio-label", "");
    const selectAllBtn = element("button", "waxa-studio-btn", "全选当前");
    selectAllBtn.type = "button";
    const clearSelBtn = element("button", "waxa-studio-btn", "清空");
    clearSelBtn.type = "button";
    const confirmBtn = element("button", "waxa-studio-btn is-primary", "确认导入");
    confirmBtn.type = "button";

    const syncSelectionUI = () => {
        for (const [id, el] of cardEls.entries()) {
            const on = picked.has(id);
            el.classList.toggle("is-picked", on);
            const chk = el.querySelector(".waxa-studio-pick-check");
            if (chk) chk.textContent = on ? "✓" : "";
        }
        if (multiple) {
            const n = picked.size;
            countLabel.textContent = n ? `已选 ${n} 个（支持点击、Shift连选、鼠标框选）` : "点击、Shift连选或拖动鼠标框选素材";
            confirmBtn.textContent = n ? `确认导入 (${n})` : "确认导入";
            confirmBtn.disabled = n === 0;
            clearSelBtn.disabled = n === 0;
        }
    };

    if (multiple) {
        selectAllBtn.addEventListener("click", () => {
            for (const item of loadedItems) picked.set(item.id, item);
            syncSelectionUI();
        });
        clearSelBtn.addEventListener("click", () => {
            picked.clear();
            lastIndex = -1;
            syncSelectionUI();
        });
        confirmBtn.addEventListener("click", async () => {
            if (!picked.size) return;
            const list = [...picked.values()];
            confirmBtn.disabled = true;
            confirmBtn.textContent = "导入中…";
            try {
                await Promise.resolve(onPick(list));
                closePicker();
            } catch (err) {
                confirmBtn.disabled = false;
                syncSelectionUI();
                flash(err?.message || "导入失败", "error");
            }
        });
        footLeft.append(moreBtn, countLabel);
        footRight.append(selectAllBtn, clearSelBtn, confirmBtn);
        foot.append(footLeft, footRight);
        syncSelectionUI();
    } else {
        foot.append(moreBtn);
    }

    // Marquee (rubber-band) selection for multi-select mode
    if (multiple) {
        grid.addEventListener("pointerdown", (e) => {
            if (e.pointerType !== "mouse" || e.button !== 0) return;
            const startX = e.clientX;
            const startY = e.clientY;
            let active = false;
            let box = null;
            const basePicked = new Map(picked);
            const additive = e.shiftKey;
            const toggle = e.ctrlKey || e.metaKey;

            const onMove = (me) => {
                const dx = me.clientX - startX;
                const dy = me.clientY - startY;
                if (!active) {
                    if (Math.hypot(dx, dy) < 5) return;
                    active = true;
                    suppressClick = true;
                    box = element("div", "waxa-studio-marquee");
                    document.body.append(box);
                }
                const left = Math.min(startX, me.clientX);
                const top = Math.min(startY, me.clientY);
                const right = Math.max(startX, me.clientX);
                const bottom = Math.max(startY, me.clientY);
                box.style.left = `${left}px`;
                box.style.top = `${top}px`;
                box.style.width = `${right - left}px`;
                box.style.height = `${bottom - top}px`;

                if (!additive && !toggle) picked.clear();
                else {
                    picked.clear();
                    for (const [k, v] of basePicked.entries()) picked.set(k, v);
                }

                for (const item of loadedItems) {
                    const el = cardEls.get(item.id);
                    if (!el) continue;
                    const r = el.getBoundingClientRect();
                    const hit = !(r.right < left || r.left > right || r.bottom < top || r.top > bottom);
                    if (!hit) continue;
                    if (toggle) {
                        if (basePicked.has(item.id)) picked.delete(item.id);
                        else picked.set(item.id, item);
                    } else {
                        picked.set(item.id, item);
                    }
                }
                syncSelectionUI();
            };

            const onUp = () => {
                window.removeEventListener("pointermove", onMove);
                window.removeEventListener("pointerup", onUp);
                window.removeEventListener("pointercancel", onUp);
                if (box) box.remove();
                if (active) {
                    window.setTimeout(() => {
                        suppressClick = false;
                    }, 0);
                }
            };

            window.addEventListener("pointermove", onMove, { signal: ac.signal });
            window.addEventListener("pointerup", onUp, { signal: ac.signal });
            window.addEventListener("pointercancel", onUp, { signal: ac.signal });
        });
    }

    let offset = 0;
    let queryToken = 0;

    async function load(reset = true) {
        const t = ++queryToken;
        if (reset) {
            offset = 0;
            loadedItems.length = 0;
            cardEls.clear();
            lastIndex = -1;
            grid.replaceChildren(element("div", "waxa-studio-empty", "加载中…"));
        }
        try {
            let addedOnCall = 0;
            let hasMore = false;
            let sawRaw = false;
            for (let page = 0; page < 5; page += 1) {
                const params = new URLSearchParams({
                    source: sourceSelect.value,
                    media_type: kindSelect.value,
                    sort: "generated",
                    order: "desc",
                    limit: "36",
                    offset: String(offset),
                });
                if (search.value.trim()) params.set("q", search.value.trim());
                const res = await call(`/waxa/assets/query?${params.toString()}`);
                if (t !== queryToken) return;
                if (reset && page === 0) grid.replaceChildren();
                const rawItems = res.assets || [];
                if (rawItems.length) sawRaw = true;
                offset += rawItems.length;
                hasMore = Boolean(res.has_more);
                const items = excludeIds ? rawItems.filter((it) => !excludeIds.has(it.id)) : rawItems;
                for (const item of items) {
                    addedOnCall += 1;
                    const idx = loadedItems.length;
                    loadedItems.push(item);
                    const card = element("button", "waxa-studio-pick-card");
                    card.type = "button";
                    const thumb = element("div", "waxa-studio-pick-thumb");
                    const img = element("img");
                    img.loading = "lazy";
                    img.draggable = false;
                    img.src =
                        item.kind === "video"
                            ? `/waxa/media/thumb?id=${encodeURIComponent(item.id)}&w=320`
                            : item.preview_url ||
                              `/view?filename=${encodeURIComponent(item.filename || item.name)}&subfolder=${encodeURIComponent(item.subfolder || "")}&type=${encodeURIComponent(item.source || "output")}`;
                    thumb.append(img);
                    if (multiple) {
                        thumb.append(element("span", "waxa-studio-pick-check", ""));
                    }
                    if (item.kind === "video") thumb.append(element("span", "waxa-studio-badge", "视频"));
                    card.append(thumb, element("div", "waxa-studio-pick-name", item.title || item.name || item.id));
                    card.addEventListener("click", (e) => {
                        if (suppressClick) return;
                        if (!multiple) {
                            closePicker();
                            Promise.resolve(onPick(item)).catch((err) => flash(err?.message || "操作失败", "error"));
                            return;
                        }
                        if (e.shiftKey && lastIndex >= 0) {
                            const lo = Math.min(lastIndex, idx);
                            const hi = Math.max(lastIndex, idx);
                            for (let i = lo; i <= hi; i += 1) {
                                const target = loadedItems[i];
                                if (target) picked.set(target.id, target);
                            }
                        } else if (picked.has(item.id)) {
                            picked.delete(item.id);
                        } else {
                            picked.set(item.id, item);
                        }
                        lastIndex = idx;
                        syncSelectionUI();
                    });
                    cardEls.set(item.id, card);
                    grid.append(card);
                }
                if (addedOnCall > 0 || !hasMore || !rawItems.length) break;
            }
            if (!loadedItems.length) {
                grid.append(
                    element(
                        "div",
                        "waxa-studio-empty",
                        excludeIds && sawRaw ? "当前筛选下没有未导入的新素材" : T.pickerEmpty,
                    ),
                );
            }
            moreBtn.hidden = !hasMore;
            syncSelectionUI();
        } catch (err) {
            grid.replaceChildren(element("div", "waxa-studio-empty", err.message));
        }
    }

    let timer = 0;
    search.addEventListener("input", () => {
        window.clearTimeout(timer);
        timer = window.setTimeout(() => void load(true), 220);
    });
    sourceSelect.addEventListener("change", () => void load(true));
    kindSelect.addEventListener("change", () => void load(true));
    moreBtn.addEventListener("click", () => void load(false));
    backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) closePicker();
    });

    modal.append(head, bar, grid, foot);
    backdrop.append(modal);
    document.body.append(backdrop);
    void load(true);
}

// ------------------------------------------------------------------ shell & views

function paintShell() {
    root.replaceChildren();
    const isEmbed = new URLSearchParams(window.location.search).get("embed") === "1";
    if (!isEmbed) {
        const header = element("header", "waxa-prj-top");
        const heading = element("div", "waxa-prj-heading");
        const kicker = element("span", "waxa-prj-kicker", `Waxa · v${PLUGIN_VERSION}`);
        const titleBar = element("div", "waxa-prj-titlebar");
        const homeWrap = element("h2", "waxa-prj-h2");
        const home = element("a", "waxa-prj-brand-link", T.title);
        home.href = "#/";
        home.addEventListener("click", (e) => {
            e.preventDefault();
            go(null);
        });
        homeWrap.append(home);
        const sep = element("span", "waxa-view-sep", "|");
        const viewSelect = element("select", "waxa-view-select");
        for (const [val, label] of [
            ["assets", T.viewAssets],
            ["projects", T.viewProjects],
        ]) {
            const opt = element("option", "", label);
            opt.value = val;
            viewSelect.append(opt);
        }
        viewSelect.value = "projects";
        viewSelect.addEventListener("change", () => {
            if (viewSelect.value === "assets") {
                window.location.href = "/waxa/assets";
                return;
            }
        });
        titleBar.append(homeWrap, sep, viewSelect);
        const subtitle = element("p", "waxa-prj-subtitle", "基于 ComfyUI 资产库的项目空间与分镜时间轴");
        heading.append(kicker, titleBar, subtitle);
        const headerActions = element("div", "waxa-prj-header-actions");
        const settingsBtn = element("button", "waxa-prj-settings-btn", "⚙");
        settingsBtn.type = "button";
        settingsBtn.title = "设置";
        settingsBtn.setAttribute("aria-label", "设置");
        settingsBtn.addEventListener("click", () => {
            window.location.href = "/waxa/assets?settings=1";
        });
        headerActions.append(settingsBtn);
        header.append(heading, headerActions);
        root.append(header);
    }
    root.append(element("main", "waxa-studio-main"));
}

function paint() {
    const main = root.querySelector(".waxa-studio-main");
    if (!main) return;
    const prevKey = state._scrollKey || "";
    const curKey = state.project ? `${state.project.id}:${state.episodeId || ""}:${state.tab}` : "";
    const prevStripTop = prevKey === curKey ? (main.querySelector(".waxa-studio-strip")?.scrollTop || 0) : 0;
    const prevDetailTop = prevKey === curKey ? (main.querySelector(".waxa-studio-detail")?.scrollTop || 0) : 0;
    state._scrollKey = curKey;

    if (!state.project || state.tab !== "timeline" || state.mobileDetailOpen) {
        root.classList.remove("is-chrome-collapsed");
    }
    main.replaceChildren();
    if (!state.project) {
        paintProjectList(main);
        return;
    }
    paintProjectWorkspace(main);
    if (prevStripTop > 0) {
        const s = main.querySelector(".waxa-studio-strip");
        if (s) s.scrollTop = prevStripTop;
    }
    if (prevDetailTop > 0) {
        const d = main.querySelector(".waxa-studio-detail");
        if (d) d.scrollTop = prevDetailTop;
    }
}

function attachChromeScroll(scrollEl) {
    if (!scrollEl) return;
    let lastTop = scrollEl.scrollTop || 0;
    scrollEl.addEventListener("scroll", () => {
        if (!state.project || state.tab !== "timeline") {
            root.classList.remove("is-chrome-collapsed");
            return;
        }
        const cur = scrollEl.scrollTop || 0;
        if (cur > lastTop + 6 && cur > 24) {
            root.classList.add("is-chrome-collapsed");
        } else if (cur < lastTop - 6 || cur <= 8) {
            root.classList.remove("is-chrome-collapsed");
        }
        lastTop = cur;
    }, { passive: true });
}

function paintProjectList(host) {
    const bar = element("div", "waxa-studio-subbar");
    bar.append(element("h2", "waxa-studio-h2", "项目空间"));
    const newBtn = element("button", "waxa-studio-btn is-primary", T.newProject);
    newBtn.type = "button";
    newBtn.addEventListener("click", async () => {
        const title = window.prompt("输入新项目名称", "未命名短片");
        if (title === null) return;
        const created = await call("/waxa/projects/create", { json: { title: title.trim() || "未命名短片" } });
        go(created.id);
    });
    bar.append(newBtn);
    host.append(bar);

    if (!state.projects.length) {
        const empty = element("div", "waxa-studio-empty-box");
        empty.append(element("div", "waxa-studio-empty-title", T.emptyList));
        empty.append(element("p", "waxa-studio-empty-desc", T.emptyHint));
        host.append(empty);
        return;
    }

    const grid = element("div", "waxa-studio-proj-grid");
    for (const p of state.projects) {
        const card = element("article", "waxa-studio-proj-card");
        const cover = element("div", "waxa-studio-proj-cover");
        const url = mediaThumbUrl(p.cover);
        if (url) {
            const img = element("img");
            img.src = url;
            img.loading = "lazy";
            cover.append(img);
        } else {
            cover.append(element("div", "waxa-studio-proj-placeholder", (p.title || "W")[0].toUpperCase()));
        }
        const info = element("div", "waxa-studio-proj-info");
        info.append(element("div", "waxa-studio-proj-title", p.title || T.untitled));
        info.append(
            element(
                "div",
                "waxa-studio-proj-meta",
                `${p.category || "短片"} · ${p.episode_count || 0} 集 · ${p.shot_count || 0} 分镜 · ${p.asset_count || 0} 设定`,
            ),
        );
        const actions = element("div", "waxa-studio-proj-actions");
        const openBtn = element("button", "waxa-studio-btn is-primary", "进入项目");
        openBtn.type = "button";
        openBtn.addEventListener("click", () => go(p.id));
        const delBtn = element("button", "waxa-studio-btn is-danger", T.remove);
        delBtn.type = "button";
        delBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            if (!window.confirm(T.confirmDelProject)) return;
            await call(`/waxa/projects/delete?id=${encodeURIComponent(p.id)}`, { method: "DELETE" });
            await loadList();
            paint();
        });
        actions.append(openBtn, delBtn);
        info.append(actions);
        card.append(cover, info);
        card.addEventListener("click", (e) => {
            if (!e.target.closest("button")) go(p.id);
        });
        grid.append(card);
    }
    host.append(grid);
}

function paintProjectWorkspace(host) {
    const proj = state.project;
    const ep = currentEpisode();
    const inTimeline = state.tab === "timeline";

    const top = element("div", "waxa-studio-subbar waxa-studio-breadcrumb-bar");
    const crumbs = element("nav", "waxa-studio-breadcrumbs");
    crumbs.setAttribute("aria-label", "面包屑导航");

    const listIconBtn = element("button", "waxa-studio-crumb-icon", "");
    listIconBtn.type = "button";
    listIconBtn.title = "返回项目列表";
    listIconBtn.innerHTML = `<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="2" y="2" width="5" height="5" rx="1"/><rect x="9" y="2" width="5" height="5" rx="1"/><rect x="2" y="9" width="5" height="5" rx="1"/><rect x="9" y="9" width="5" height="5" rx="1"/></svg>`;
    listIconBtn.addEventListener("click", () => go(null));
    crumbs.append(listIconBtn);

    const addSep = () => crumbs.append(element("span", "waxa-studio-crumb-sep", "›"));

    addSep();
    if (inTimeline) {
        const projBtn = element("button", "waxa-studio-crumb-btn", proj.title || T.untitled);
        projBtn.type = "button";
        projBtn.addEventListener("click", () => {
            state.tab = "episodes";
            state.mobileDetailOpen = false;
            state.playingSeq = false;
            state.playScopeIds = null;
            paint();
        });
        crumbs.append(projBtn);

        addSep();
        const epListBtn = element("button", "waxa-studio-crumb-btn", "单集");
        epListBtn.type = "button";
        epListBtn.addEventListener("click", () => {
            state.tab = "episodes";
            state.mobileDetailOpen = false;
            state.playingSeq = false;
            state.playScopeIds = null;
            paint();
        });
        crumbs.append(epListBtn);

        if (ep) {
            addSep();
            if (state.mobileDetailOpen) {
                const epBackBtn = element("button", "waxa-studio-crumb-btn is-current", `${ep.code} · ${ep.title}`);
                epBackBtn.type = "button";
                epBackBtn.title = "返回分镜时间轴";
                epBackBtn.addEventListener("click", () => {
                    state.mobileDetailOpen = false;
                    state.playingSeq = false;
                    state.playScopeIds = null;
                    paint();
                });
                crumbs.append(epBackBtn);
            } else {
                crumbs.append(
                    element("span", "waxa-studio-crumb-current", `${ep.code} · ${ep.title}`),
                );
            }
        }
    } else {
        const titleInput = element("input", "waxa-studio-title-input waxa-studio-crumb-title");
        titleInput.value = proj.title || "";
        titleInput.addEventListener("change", async () => {
            await call("/waxa/projects/update", { json: { id: proj.id, title: titleInput.value.trim() } });
            proj.title = titleInput.value.trim();
            flash("项目名称已保存");
        });
        crumbs.append(titleInput);
    }

    top.append(crumbs);
    host.append(top);

    const body = element("div", `waxa-studio-workspace${inTimeline ? "" : " is-home-scroll"}`);
    if (inTimeline) paintTimelineTab(body);
    else paintEpisodesTab(body);
    host.append(body);
}

function paintEpisodesTab(host) {
    const proj = state.project;
    const eps = proj.episodes || [];
    const allShots = proj.shots || [];

    const epSection = element("section", "waxa-studio-home-section");
    const epHead = element("div", "waxa-studio-home-head");
    epHead.append(
        element("h3", "waxa-studio-home-title", "单集"),
        element("span", "waxa-studio-label", `共 ${eps.length} 集`),
    );
    epSection.append(epHead);

    const grid = element("div", "waxa-studio-proj-grid");

    // First card: "+ 新建单集" empty card
    const addCard = element("article", "waxa-studio-proj-card waxa-studio-add-card");
    const addInner = element("div", "waxa-studio-add-card-inner");
    addInner.append(
        element("span", "waxa-studio-add-plus", "+"),
        element("span", "waxa-studio-add-text", "新建单集"),
    );
    addCard.append(addInner);
    addCard.addEventListener("click", async () => {
        const title = window.prompt("单集名称", `第${eps.length + 1}集`);
        if (title === null) return;
        const res = await call("/waxa/projects/episodes", {
            json: { action: "create", project_id: proj.id, title: title.trim() },
        });
        state.episodeId = res.episode.id;
        await reloadProject();
    });
    grid.append(addCard);

    for (const ep of eps) {
        const epShots = allShots
            .filter((s) => s.episode_id === ep.id && s.lifecycle !== "archived")
            .sort((a, b) => (a.timeline_order || 0) - (b.timeline_order || 0));
        const totalSec = epShots.reduce((sum, s) => sum + (Number(s.seconds) || 0), 0);
        const firstThumb = epShots.map((s) => mediaThumbUrl(s.media)).find(Boolean) || "";

        const card = element("article", "waxa-studio-proj-card");
        const cover = element("div", "waxa-studio-proj-cover");
        if (firstThumb) {
            const img = element("img");
            img.src = firstThumb;
            img.loading = "lazy";
            cover.append(img);
        } else {
            cover.append(element("div", "waxa-studio-proj-placeholder", ep.code || "EP"));
        }
        const info = element("div", "waxa-studio-proj-info");
        info.append(element("div", "waxa-studio-proj-title", `${ep.code} · ${ep.title}`));
        info.append(
            element(
                "div",
                "waxa-studio-proj-meta",
                `${epShots.length} 个分镜 · 约 ${totalSec.toFixed(1)}s`,
            ),
        );
        const actions = element("div", "waxa-studio-proj-actions");
        const openBtn = element("button", "waxa-studio-btn is-primary", "编辑分镜");
        openBtn.type = "button";
        openBtn.addEventListener("click", () => {
            state.episodeId = ep.id;
            state.tab = "timeline";
            state.mobileDetailOpen = false;
            state.selectedShotId = epShots[0]?.id || null;
            go(proj.id, ep.id);
        });
        const renameBtn = element("button", "waxa-studio-btn", "重命名");
        renameBtn.type = "button";
        renameBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            const nextTitle = window.prompt("修改单集名称", ep.title);
            if (!nextTitle || !nextTitle.trim()) return;
            await call("/waxa/projects/episodes", {
                json: { action: "update", project_id: proj.id, episode_id: ep.id, title: nextTitle.trim() },
            });
            await reloadProject();
        });
        const delBtn = element("button", "waxa-studio-btn is-danger", T.remove);
        delBtn.type = "button";
        delBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            if (!window.confirm(`确认${T.remove}单集「${ep.code} · ${ep.title}」？`)) return;
            await call("/waxa/projects/episodes", {
                json: { action: "delete", project_id: proj.id, episode_id: ep.id },
            });
            await reloadProject();
        });
        actions.append(openBtn, renameBtn, delBtn);
        info.append(actions);
        card.append(cover, info);
        card.addEventListener("click", (e) => {
            if (!e.target.closest("button")) {
                state.episodeId = ep.id;
                state.tab = "timeline";
                state.mobileDetailOpen = false;
                state.selectedShotId = epShots[0]?.id || null;
                go(proj.id, ep.id);
            }
        });
        grid.append(card);
    }
    epSection.append(grid);
    host.append(epSection);

    // 角色与设定区直接显示在项目主页
    const assetSection = element("section", "waxa-studio-home-section");
    const assetHead = element("div", "waxa-studio-home-head");
    assetHead.append(element("h3", "waxa-studio-home-title", "角色与设定"));
    const addAssetBtn = element("button", "waxa-studio-btn", T.newAsset);
    addAssetBtn.type = "button";
    addAssetBtn.addEventListener("click", () => {
        const name = window.prompt("设定名称（如：角色-小吴 / 场景-竹林）");
        if (!name || !name.trim()) return;
        openAssetPicker({
            kind: "image",
            title: `为「${name.trim()}」选择参考图`,
            onPick: async (asset) => {
                await call("/waxa/projects/assets", {
                    json: { action: "create", project_id: proj.id, type: "character", name: name.trim(), active_asset_id: asset.id },
                });
                await reloadProject();
            },
        });
    });
    assetHead.append(addAssetBtn);
    assetSection.append(assetHead);

    const list = proj.assets || [];
    if (!list.length) {
        assetSection.append(element("div", "waxa-studio-empty-box", T.noAssets));
    } else {
        const assetGrid = element("div", "waxa-studio-proj-grid");
        for (const item of list) {
            const card = element("article", "waxa-studio-proj-card");
            const cover = element("div", "waxa-studio-proj-cover");
            const url = mediaThumbUrl(item.media);
            if (url) {
                const img = element("img");
                img.src = url;
                cover.append(img);
            } else {
                cover.append(element("div", "waxa-studio-proj-placeholder", item.type || "A"));
            }
            const info = element("div", "waxa-studio-proj-info");
            info.append(element("div", "waxa-studio-proj-title", item.name));
            info.append(element("div", "waxa-studio-proj-meta", `${item.type} · ${(item.versions || []).length} 版本`));
            const actions = element("div", "waxa-studio-proj-actions");
            const verBtn = element("button", "waxa-studio-btn", T.addVersion);
            verBtn.type = "button";
            verBtn.addEventListener("click", () => {
                openAssetPicker({
                    kind: "image",
                    title: `为「${item.name}」追加设定图`,
                    onPick: async (asset) => {
                        await call("/waxa/projects/assets", {
                            json: { action: "add_version", project_id: proj.id, studio_asset_id: item.id, asset_id: asset.id },
                        });
                        await reloadProject();
                    },
                });
            });
            const delBtn = element("button", "waxa-studio-btn is-danger", T.remove);
            delBtn.type = "button";
            delBtn.addEventListener("click", async () => {
                if (!window.confirm(T.confirmDelAsset)) return;
                await call("/waxa/projects/assets", {
                    json: { action: "delete", project_id: proj.id, studio_asset_id: item.id },
                });
                await reloadProject();
            });
            actions.append(verBtn, delBtn);
            info.append(actions);
            card.append(cover, info);
            assetGrid.append(card);
        }
        assetSection.append(assetGrid);
    }
    host.append(assetSection);
}

let openShotMenuEl = null;

function closeShotCardMenu() {
    if (openShotMenuEl) {
        openShotMenuEl.remove();
        openShotMenuEl = null;
    }
    for (const el of document.querySelectorAll(".waxa-studio-cardmenu")) el.remove();
}

function openShotCardMenu(anchorBtn, proj, ep, shot, clipNum) {
    const wasSame = openShotMenuEl && openShotMenuEl.dataset.shotId === shot.id && openShotMenuEl.dataset.anchor === (anchorBtn.dataset.menuAnchor || "card");
    closeShotCardMenu();
    if (wasSame) return;

    const menu = element("div", "waxa-studio-cardmenu");
    menu.dataset.shotId = shot.id;
    menu.dataset.anchor = anchorBtn.dataset.menuAnchor || "card";
    const addMenuItem = (label, cls, handler) => {
        const item = element("button", `waxa-studio-cardmenu-item${cls ? ` ${cls}` : ""}`, label);
        item.type = "button";
        item.addEventListener("click", async (ev) => {
            ev.stopPropagation();
            closeShotCardMenu();
            try {
                await handler();
            } catch (err) {
                flash(err?.message || "操作失败", "error");
            }
        });
        menu.append(item);
    };

    addMenuItem("移动到…", "", () => {
        openPlaceModal({
            projectId: proj.id,
            episodeId: ep.id,
            shotIds: [shot.id],
            mode: "move",
            defaultAct: shot.act || "第一幕",
            defaultScene: shot.scene || "SCN 1",
            defaultClip: clipNum,
        });
    });
    addMenuItem("复制到…", "", () => {
        openPlaceModal({
            projectId: proj.id,
            episodeId: ep.id,
            shotIds: [shot.id],
            mode: "copy",
            defaultAct: shot.act || "第一幕",
            defaultScene: shot.scene || "SCN 1",
            defaultClip: clipNum + 1,
        });
    });
    addMenuItem("替换为…", "", () => {
        openAssetPicker({
            kind: "all",
            multiple: false,
            title: `替换「${shot.title || shot.code || `Clip ${clipNum}`}」的资产`,
            onPick: async (asset) => {
                await call("/waxa/projects/shots", {
                    json: {
                        action: "replace_asset",
                        project_id: proj.id,
                        shot_id: shot.id,
                        asset_id: asset.id,
                    },
                });
                flash("已替换片段资产", "success");
                await reloadProject();
            },
        });
    });
    if (shot.asset_id) {
        addMenuItem("归档（隐藏不启用）", "", async () => {
            await call("/waxa/projects/shots", {
                json: {
                    action: "archive_batch",
                    project_id: proj.id,
                    shot_ids: [shot.id],
                    archived: true,
                },
            });
            state.mobileDetailOpen = false;
            flash("已归档片段", "success");
            await reloadProject();
        });
    }
    addMenuItem(T.remove, "is-danger", async () => {
        if (!window.confirm(`确定从剧集中${T.remove}片段「${shot.title || shot.code}」？`)) return;
        await call("/waxa/projects/shots", {
            json: { action: "delete_batch", project_id: proj.id, shot_ids: [shot.id] },
        });
        state.mobileDetailOpen = false;
        flash(`已${T.remove}片段`, "success");
        await reloadProject();
    });

    const rect = anchorBtn.getBoundingClientRect();
    menu.style.position = "fixed";
    menu.style.right = `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`;
    menu.style.left = "auto";
    menu.style.zIndex = "120";
    document.body.append(menu);
    const mh = menu.offsetHeight || 190;
    const top = rect.bottom + 6 + mh > window.innerHeight
        ? Math.max(8, Math.round(rect.top - mh - 6))
        : Math.round(rect.bottom + 6);
    menu.style.top = `${top}px`;
    openShotMenuEl = menu;
}

function paintTimelineTab(host) {
    const proj = state.project;
    const ep = currentEpisode();
    const shots = currentShots();

    const epBar = element(
        "div",
        `waxa-studio-epbar waxa-studio-timeline-bar${state.mobileDetailOpen ? " is-mobile-hidden" : ""}`,
    );
    const menuGroup = element("div", "waxa-studio-ep-actions");

    const nextNumLabel = (prefix, existing) => {
        let maxN = 0;
        const rx = new RegExp(`^${prefix}\\s*(\\d+)$`, "i");
        for (const v of existing) {
            const m = String(v || "").trim().match(rx);
            if (m) maxN = Math.max(maxN, Number(m[1]) || 0);
        }
        return `${prefix} ${Math.max(1, maxN + 1)}`;
    };

    const createClipIn = async (actName, sceneName) => {
        if (!ep) return;
        const res = await call("/waxa/projects/shots", {
            json: {
                action: "create",
                project_id: proj.id,
                episode_id: ep.id,
                title: `分镜 ${shots.length + 1}`,
                act: actName,
                scene: sceneName,
            },
        });
        state.selectedShotId = res.shot.id;
        await reloadProject();
    };

    const lastShot = shots[shots.length - 1] || null;
    const curAct = (shots.find((s) => s.id === state.selectedShotId)?.act || lastShot?.act || "第一幕").trim() || "第一幕";
    const curScene = (shots.find((s) => s.id === state.selectedShotId)?.scene || lastShot?.scene || "SCN 1").trim() || "SCN 1";

    const newMenu = createDropdownMenu("新建", [
        {
            text: "新建分镜 (Clip)",
            onClick: () => createClipIn(curAct, curScene),
        },
        {
            text: "新建幕 (Act)",
            onClick: () => createClipIn(nextActLabel(shots.map((s) => s.act)), "SCN 1"),
        },
        {
            text: "新建场景 (Scene)",
            onClick: () => createClipIn(
                curAct,
                nextNumLabel("SCN", shots.filter((s) => (s.act || "第一幕") === curAct).map((s) => s.scene)),
            ),
        },
    ]);

function openSequencePlayerModal({ title = "连播预览", shotsList = [], startShotId = null }) {
    const playable = (shotsList || []).filter((s) => s.media && !s.media.missing && s.media.url);
    if (!playable.length) {
        flash("当前范围没有可播放的素材", "error");
        return;
    }

    let curIdx = Math.max(0, startShotId ? playable.findIndex((s) => s.id === startShotId) : 0);
    let imgTimer = 0;

    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal waxa-studio-player-modal");
    modal.setAttribute("role", "dialog");

    const closeModal = () => {
        window.clearTimeout(imgTimer);
        const v = stage.querySelector("video");
        if (v) {
            try { v.pause(); } catch {}
        }
        backdrop.remove();
    };

    const head = element("div", "waxa-studio-modal-head");
    const titleEl = element("h3", "", title);
    const counterEl = element("span", "waxa-studio-label", "");
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", closeModal);
    const headRight = element("div", "waxa-studio-ep-actions");
    headRight.append(counterEl, closeBtn);
    head.append(titleEl, headRight);

    const body = element("div", "waxa-studio-player-body");
    const leftCol = element("div", "waxa-studio-player-left");
    const stage = element("div", "waxa-studio-player-stage");
    const controls = element("div", "waxa-studio-player-controls");
    const prevBtn = element("button", "waxa-studio-btn", "⏮ 上一镜");
    prevBtn.type = "button";
    const playPauseBtn = element("button", "waxa-studio-btn is-primary", "⏸ 暂停");
    playPauseBtn.type = "button";
    const nextBtn = element("button", "waxa-studio-btn", "⏭ 下一镜");
    nextBtn.type = "button";
    const infoLabel = element("span", "waxa-studio-label", "");
    controls.append(prevBtn, playPauseBtn, nextBtn, infoLabel);
    leftCol.append(stage, controls);

    const playlist = element("aside", "waxa-studio-player-playlist");
    const itemEls = [];

    const playAt = (idx) => {
        window.clearTimeout(imgTimer);
        if (idx < 0 || idx >= playable.length) return;
        curIdx = idx;
        const shot = playable[curIdx];
        counterEl.textContent = `${curIdx + 1} / ${playable.length}`;
        prevBtn.disabled = curIdx <= 0;
        nextBtn.disabled = curIdx >= playable.length - 1;

        for (let i = 0; i < itemEls.length; i += 1) {
            itemEls[i].classList.toggle("is-playing", i === curIdx);
        }
        itemEls[curIdx]?.scrollIntoView({ block: "nearest", behavior: "smooth" });

        stage.replaceChildren();
        const tin = Math.max(0, Number(shot.trim_in_sec || 0));
        const rawOut = Number(shot.trim_out_sec || 0);
        const fullDur = Math.max(0.5, Number(shot.seconds || 5));
        const effOut = rawOut > tin ? Math.min(rawOut, fullDur) : fullDur;
        infoLabel.textContent = `${shot.title || shot.code || ""} · ${Math.max(0.1, effOut - tin).toFixed(1)}s`;

        const advance = () => {
            if (curIdx + 1 < playable.length) playAt(curIdx + 1);
            else playPauseBtn.textContent = "▶ 重播";
        };

        if (shot.media.kind === "video") {
            const video = element("video");
            video.src = shot.media.url;
            video.controls = true;
            video.playsInline = true;
            video.autoplay = true;
            let boundOut = effOut;

            video.addEventListener("loadedmetadata", () => {
                if (video.duration && Number.isFinite(video.duration)) {
                    boundOut = rawOut > tin ? Math.min(rawOut, video.duration) : video.duration;
                }
                if (tin > 0) {
                    try { video.currentTime = tin; } catch {}
                }
            });
            video.addEventListener("timeupdate", () => {
                if ((video.currentTime || 0) >= boundOut - 0.04) {
                    video.pause();
                    advance();
                }
            });
            video.addEventListener("ended", advance);
            video.addEventListener("play", () => { playPauseBtn.textContent = "⏸ 暂停"; });
            video.addEventListener("pause", () => { playPauseBtn.textContent = "▶ 继续"; });
            stage.append(video);
            playPauseBtn.onclick = () => {
                if (curIdx === playable.length - 1 && (video.ended || (video.currentTime || 0) >= boundOut - 0.06)) {
                    playAt(0);
                    return;
                }
                if (video.paused) void video.play();
                else video.pause();
            };
        } else if (shot.media.kind === "audio") {
            const audioBox = element("div", "waxa-studio-player-audio");
            audioBox.append(element("div", "waxa-studio-player-audio-title", shot.title || shot.media.name || "音频分镜"));
            if (shot.prompt) audioBox.append(element("div", "waxa-studio-player-audio-desc", shot.prompt));
            const audio = element("audio");
            audio.src = shot.media.url;
            audio.controls = true;
            audio.autoplay = true;
            audio.addEventListener("ended", advance);
            audio.addEventListener("play", () => { playPauseBtn.textContent = "⏸ 暂停"; });
            audio.addEventListener("pause", () => { playPauseBtn.textContent = "▶ 继续"; });
            audioBox.append(audio);
            stage.append(audioBox);
            playPauseBtn.onclick = () => {
                if (audio.paused) void audio.play();
                else audio.pause();
            };
        } else {
            const imgDur = shot.seconds && Number(shot.seconds) !== 5 ? Number(shot.seconds) : 3;
            infoLabel.textContent = `${shot.title || shot.code || ""} · ${imgDur.toFixed(1)}s`;
            const img = element("img");
            img.src = shot.media.url;
            stage.append(img);
            if (shot.prompt || shot.title) {
                const cap = element("div", "waxa-studio-player-caption", shot.prompt || shot.title);
                stage.append(cap);
            }
            playPauseBtn.textContent = "▶ 下一镜";
            playPauseBtn.onclick = advance;
            imgTimer = window.setTimeout(advance, Math.max(1000, Math.round(imgDur * 1000)));
        }
    };

    playable.forEach((shot, idx) => {
        const row = element("button", "waxa-studio-playlist-item");
        row.type = "button";
        const thumb = element("div", "waxa-studio-playlist-thumb");
        const tUrl = mediaThumbUrl(shot.media);
        if (tUrl) {
            const img = element("img");
            img.src = tUrl;
            img.loading = "lazy";
            thumb.append(img);
        }
        const meta = element("div", "waxa-studio-playlist-meta");
        const tin = Math.max(0, Number(shot.trim_in_sec || 0));
        const rawOut = Number(shot.trim_out_sec || 0);
        const fullDur = Math.max(0.5, Number(shot.seconds || 5));
        const effOut = rawOut > tin ? Math.min(rawOut, fullDur) : fullDur;
        meta.append(
            element("div", "waxa-studio-playlist-title", `${idx + 1}. ${shot.title || shot.code || "片段"}`),
            element("div", "waxa-studio-playlist-sub", `${shot.act || "第一幕"} · ${shot.scene || "SCN 1"} · ${Math.max(0.1, effOut - tin).toFixed(1)}s`),
        );
        row.append(thumb, meta);
        row.addEventListener("click", () => playAt(idx));
        itemEls.push(row);
        playlist.append(row);
    });

    prevBtn.addEventListener("click", () => playAt(curIdx - 1));
    nextBtn.addEventListener("click", () => playAt(curIdx + 1));

    body.append(leftCol, playlist);
    modal.append(head, body);
    backdrop.append(modal);
    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) closeModal(); });
    document.body.append(backdrop);
    playAt(curIdx);
}

    const startPlay = (scopeShots, scopeTitle) => {
        openSequencePlayerModal({
            title: scopeTitle,
            shotsList: scopeShots,
            startShotId: null,
        });
    };

    const currentSceneShots = () =>
        shots.filter((s) => (s.act || "第一幕") === curAct && (s.scene || "SCN 1") === curScene);

    const splitWrap = element("div", "waxa-studio-export-wrap waxa-studio-splitbtn waxa-studio-play-pin");
    const playMain = element("button", "waxa-studio-btn is-primary waxa-studio-split-main", "▶ 播放");
    playMain.type = "button";
    playMain.title = `播放当前场景 (${curAct} · ${curScene})`;
    playMain.addEventListener("click", () => startPlay(currentSceneShots(), `连播 · ${curAct} · ${curScene}`));

    const playArrow = element("button", "waxa-studio-btn is-primary waxa-studio-split-arrow", "▾");
    playArrow.type = "button";
    playArrow.title = "选择播放范围";
    const playMenu = element("div", "waxa-studio-export-menu");
    playMenu.hidden = true;
    for (const [label, scopeTitle, getList] of [
        [`播放当前场景 (${curAct} · ${curScene})`, `连播 · ${curAct} · ${curScene}`, currentSceneShots],
        [`播放当前幕 (${curAct})`, `连播 · ${curAct}`, () => shots.filter((s) => (s.act || "第一幕") === curAct)],
        ["播放完整时间轴 (整集)", `连播 · ${ep?.code || ""} ${ep?.title || "整集"}`, () => shots],
    ]) {
        const item = element("button", "waxa-studio-cardmenu-item", label);
        item.type = "button";
        item.addEventListener("click", (e) => {
            e.stopPropagation();
            playMenu.hidden = true;
            startPlay(getList(), scopeTitle);
        });
        playMenu.append(item);
    }
    playArrow.addEventListener("click", (e) => {
        e.stopPropagation();
        const willOpen = playMenu.hidden;
        for (const el of document.querySelectorAll(".waxa-studio-export-menu")) el.hidden = true;
        playMenu.hidden = !willOpen;
        if (willOpen) {
            const rect = splitWrap.getBoundingClientRect();
            playMenu.style.position = "fixed";
            playMenu.style.top = `${Math.round(rect.bottom + 6)}px`;
            playMenu.style.right = `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`;
            playMenu.style.left = "auto";
        }
    });
    document.addEventListener("click", () => { playMenu.hidden = true; });
    splitWrap.append(playMain, playArrow, playMenu);
    const playControl = splitWrap;

    const importMenu = createDropdownMenu("导入", [
        {
            text: "从资产库导入分镜 (Clip)",
            onClick: () => {
                if (!ep) return;
                const excludeIds = new Set(shots.map((s) => s.asset_id).filter(Boolean));
                openAssetPicker({
                    kind: "all",
                    title: "选择素材新建分镜（已过滤时间轴现有资产）",
                    multiple: true,
                    excludeIds,
                    onPick: async (assets) => {
                        const list = Array.isArray(assets) ? assets : [assets];
                        if (!list.length) return;
                        await call("/waxa/projects/clips", {
                            json: {
                                project_id: proj.id,
                                episode_id: ep.id,
                                target_kind: "shot",
                                asset_ids: list.map((a) => a.id),
                            },
                        });
                        flash(`已导入 ${list.length} 个分镜`, "success");
                        await reloadProject();
                    },
                });
            },
        },
        {
            text: "一键清理重复分镜",
            onClick: async () => {
                if (!ep) return;
                const seen = new Set();
                const dupIds = [];
                for (const s of shots) {
                    if (!s.asset_id) continue;
                    if (seen.has(s.asset_id)) dupIds.push(s.id);
                    else seen.add(s.asset_id);
                }
                if (!dupIds.length) {
                    flash("当前时间轴没有重复导入的分镜", "info");
                    return;
                }
                if (!window.confirm(`检测到 ${dupIds.length} 个重复导入的分镜（保留首次出现的分镜），确认一键移除？`)) return;
                await deleteShotsSafe(proj.id, dupIds);
                state.selectedShotIds.clear();
                state.lastShotIdx = -1;
                flash(`已清理 ${dupIds.length} 个重复分镜`, "success");
                await reloadProject();
            },
        },
    ]);

    const doExport = async (format) => {
        if (!ep) return;
        try {
            const res = await call("/waxa/projects/export", {
                json: { project_id: proj.id, episode_id: ep.id, format },
            });
            flash(res.hint || "导出成功", "success");
            if (res.url) {
                const a = document.createElement("a");
                a.href = res.url;
                a.download = res.filename || "export";
                a.click();
            }
        } catch (err) {
            flash(err.message, "error");
        }
    };

    const doExportFinalVideo = async () => {
        if (!ep) return;
        const videoClips = shots
            .filter((s) => s.asset_id && s.media && !s.media.missing && s.media.kind === "video")
            .map((s) => ({
                id: s.asset_id,
                in: Number(s.trim_in_sec) || 0,
                out: Number(s.trim_out_sec) || 0,
            }));
        if (videoClips.length < 2) {
            flash("导出成片至少需要 2 段可用视频片段（当前时间轴可用视频不足 2 段）", "error");
            return;
        }
        try {
            flash(`正在提交成片渲染（共 ${videoClips.length} 段）…`, "info");
            const started = await call("/waxa/video/stitch", {
                json: { clips: videoClips, fit: "contain", audio: true },
            });
            const jobId = started.job;
            if (!jobId) throw new Error("未获取到渲染任务 ID");
            while (true) {
                await new Promise((r) => window.setTimeout(r, 900));
                const prog = await call(`/waxa/video/progress?job=${encodeURIComponent(jobId)}`);
                if (prog.state === "done") {
                    flash("成片导出完成！", "success");
                    if (prog.url) {
                        const a = document.createElement("a");
                        a.href = prog.url;
                        a.download = prog.result?.filename || `${ep.code || "episode"}.mp4`;
                        a.click();
                    }
                    break;
                }
                if (prog.state === "error" || prog.state === "failed") {
                    throw new Error(prog.message || "成片渲染失败");
                }
            }
        } catch (err) {
            flash(err.message || "导出成片失败", "error");
        }
    };

    const sortShotsBy = async (mode, desc = false) => {
        if (!ep || shots.length < 2) return;
        const toTime = (val) => {
            if (val === null || val === undefined || val === "") return 0;
            if (typeof val === "number") return val < 1e12 ? val * 1000 : val;
            const n = Number(val);
            if (Number.isFinite(n) && n > 0) return n < 1e12 ? n * 1000 : n;
            const t = Date.parse(String(val));
            return Number.isFinite(t) ? t : 0;
        };
        const sorted = [...shots].sort((a, b) => {
            let cmp = 0;
            if (mode === "name") {
                const na = String(a.media?.name || a.title || a.code || "");
                const nb = String(b.media?.name || b.title || b.code || "");
                cmp = na.localeCompare(nb, undefined, { numeric: true, sensitivity: "base" });
            } else if (mode === "created") {
                const ta = toTime(a.media?.created_at ?? a.created_at);
                const tb = toTime(b.media?.created_at ?? b.created_at);
                cmp = ta - tb;
            } else {
                const ta = toTime(a.created_at);
                const tb = toTime(b.created_at);
                cmp = ta - tb;
            }
            if (cmp === 0) cmp = (a.timeline_order || 0) - (b.timeline_order || 0);
            return desc ? -cmp : cmp;
        });
        await call("/waxa/projects/shots", {
            json: {
                action: "reorder",
                project_id: proj.id,
                episode_id: ep.id,
                shot_ids: sorted.map((s) => s.id),
            },
        });
        flash("已完成分镜排序", "success");
        await reloadProject();
    };

    const sortMenu = createDropdownMenu("排序", [
        { text: "按文件名 (正序 A→Z)", onClick: () => sortShotsBy("name", false) },
        { text: "按文件名 (倒序 Z→A)", onClick: () => sortShotsBy("name", true) },
        { text: "按创建时间 (正序 旧→新)", onClick: () => sortShotsBy("created", false) },
        { text: "按创建时间 (倒序 新→旧)", onClick: () => sortShotsBy("created", true) },
        { text: "按导入时间 (正序 早→晚)", onClick: () => sortShotsBy("imported", false) },
        { text: "按导入时间 (倒序 晚→早)", onClick: () => sortShotsBy("imported", true) },
    ]);

    const exportMenu = createDropdownMenu("导出", [
        { text: "导出成片 (MP4)", onClick: doExportFinalVideo },
        { text: "导出 Resolve / Premiere XML", onClick: () => doExport("fcp7_xml") },
        { text: "导出剪映草稿", onClick: () => doExport("jianying") },
    ]);

    const curAspect = String(proj.aspect_ratio || "16:9");
    host.style.setProperty("--waxa-shot-aspect", curAspect.replace(":", " / "));
    const ASPECT_OPTIONS = [
        ["16:9", "16:9 横屏"],
        ["9:16", "9:16 竖屏"],
        ["4:3", "4:3 经典"],
        ["3:4", "3:4 竖版"],
        ["1:1", "1:1 方形"],
    ];
    const aspectMenu = createDropdownMenu(
        "画幅",
        ASPECT_OPTIONS.map(([val, label]) => ({
            text: `${val === curAspect ? "✓ " : ""}${label}`,
            onClick: async () => {
                await call("/waxa/projects/update", {
                    json: { id: proj.id, aspect_ratio: val },
                });
                proj.aspect_ratio = val;
                paint();
            },
        })),
    );

    const multiBtn = element(
        "button",
        `waxa-studio-btn${state.multiSelectMode || state.selectedShotIds.size > 0 ? " is-primary" : ""}`,
        state.multiSelectMode || state.selectedShotIds.size > 0 ? "完成选择" : "多选",
    );
    multiBtn.type = "button";
    multiBtn.addEventListener("click", () => {
        if (state.multiSelectMode || state.selectedShotIds.size > 0) {
            state.multiSelectMode = false;
            state.selectedShotIds.clear();
            state.lastShotIdx = -1;
        } else {
            state.multiSelectMode = true;
        }
        paint();
    });

    menuGroup.append(newMenu, importMenu, sortMenu, aspectMenu, exportMenu, multiBtn);
    epBar.append(menuGroup, playControl);
    host.append(epBar);

    const archived = archivedShots();
    const validIds = new Set(shots.map((s) => s.id));
    for (const id of [...state.selectedShotIds]) {
        if (!validIds.has(id)) state.selectedShotIds.delete(id);
    }

    if (!shots.length && !archived.length) {
        host.append(element("div", "waxa-studio-empty-box", T.noShots));
        return;
    }

    const batchBar = element("div", "waxa-studio-batchbar");
    const batchText = element("span", "waxa-studio-batch-label", "");
    const batchActions = element("div", "waxa-studio-ep-actions");
    const selectAllShotsBtn = element("button", "waxa-studio-btn", "全选");
    selectAllShotsBtn.type = "button";
    const clearShotsBtn = element("button", "waxa-studio-btn", "取消选择");
    clearShotsBtn.type = "button";
    const moveBatchBtn = element("button", "waxa-studio-btn", "移动到…");
    moveBatchBtn.type = "button";
    const copyBatchBtn = element("button", "waxa-studio-btn", "复制到…");
    copyBatchBtn.type = "button";
    const mergeVerBtn = element("button", "waxa-studio-btn is-primary", "合并为多版本");
    mergeVerBtn.type = "button";
    const archiveBatchBtn = element("button", "waxa-studio-btn", "归档");
    archiveBatchBtn.type = "button";
    const removeBatchBtn = element("button", "waxa-studio-btn is-danger", "");
    removeBatchBtn.type = "button";
    batchActions.append(selectAllShotsBtn, clearShotsBtn, mergeVerBtn, moveBatchBtn, copyBatchBtn, archiveBatchBtn, removeBatchBtn);
    batchBar.append(batchText, batchActions);
    host.append(batchBar);

    const shotCardMap = new Map();
    const shotTargetMap = new Map();
    const syncShotBatchBar = () => {
        const count = state.selectedShotIds.size;
        const activeMulti = state.multiSelectMode || count > 0;
        batchBar.hidden = !activeMulti;
        mergeVerBtn.hidden = count < 2;
        moveBatchBtn.disabled = count === 0;
        copyBatchBtn.disabled = count === 0;
        archiveBatchBtn.disabled = count === 0;
        removeBatchBtn.disabled = count === 0;
        batchText.textContent = count > 0 ? `已选中：${count}` : "点击分镜卡片进行多选";
        removeBatchBtn.textContent = count > 0 ? `批量${T.remove} (${count})` : `批量${T.remove}`;
        multiBtn.textContent = activeMulti ? "完成选择" : "多选";
        multiBtn.classList.toggle("is-primary", activeMulti);
        for (const [id, el] of shotCardMap.entries()) {
            const checked = state.selectedShotIds.has(id);
            el.classList.toggle("is-multi", checked);
            const chk = el.querySelector(".waxa-studio-shot-check");
            if (chk) {
                chk.classList.toggle("is-on", checked);
                chk.textContent = checked ? "✓" : "";
            }
        }
        strip.classList.toggle("has-selection", activeMulti);
    };

    selectAllShotsBtn.addEventListener("click", () => {
        state.multiSelectMode = true;
        for (const s of shots) state.selectedShotIds.add(s.id);
        syncShotBatchBar();
    });
    clearShotsBtn.addEventListener("click", () => {
        state.multiSelectMode = false;
        state.selectedShotIds.clear();
        state.lastShotIdx = -1;
        syncShotBatchBar();
    });
    moveBatchBtn.addEventListener("click", () => {
        const ids = [...state.selectedShotIds];
        if (!ids.length) return;
        const first = shots.find((s) => s.id === ids[0]) || shots[0];
        openPlaceModal({
            projectId: proj.id,
            episodeId: ep.id,
            shotIds: ids,
            mode: "move",
            defaultAct: first?.act || "第一幕",
            defaultScene: first?.scene || "SCN 1",
            defaultClip: 1,
        });
    });
    copyBatchBtn.addEventListener("click", () => {
        const ids = [...state.selectedShotIds];
        if (!ids.length) return;
        const first = shots.find((s) => s.id === ids[0]) || shots[0];
        openPlaceModal({
            projectId: proj.id,
            episodeId: ep.id,
            shotIds: ids,
            mode: "copy",
            defaultAct: first?.act || "第一幕",
            defaultScene: first?.scene || "SCN 1",
            defaultClip: 1,
        });
    });
    mergeVerBtn.addEventListener("click", async () => {
        const ids = [...state.selectedShotIds];
        if (ids.length < 2) return;
        if (!window.confirm(`确定将选中的 ${ids.length} 个分镜合并为 1 个多版本分镜？（原资产文件保留）`)) return;
        const res = await call("/waxa/projects/shots", {
            json: { action: "merge_versions", project_id: proj.id, shot_ids: ids },
        });
        state.selectedShotIds.clear();
        state.lastShotIdx = -1;
        if (res.shot_id) state.selectedShotId = res.shot_id;
        flash(`已合并为多版本分镜（共 ${res.versions || ids.length} 个版本）`, "success");
        await reloadProject();
    });
    archiveBatchBtn.addEventListener("click", async () => {
        const ids = [...state.selectedShotIds].filter((id) => Boolean(shots.find((s) => s.id === id)?.asset_id));
        if (!ids.length) {
            flash("空占位分镜无法归档，如需删除请直接移除", "error");
            return;
        }
        await call("/waxa/projects/shots", {
            json: { action: "archive_batch", project_id: proj.id, shot_ids: ids, archived: true },
        });
        state.selectedShotIds.clear();
        state.lastShotIdx = -1;
        flash(`已归档 ${ids.length} 个片段（保留在项目中但隐藏不启用）`, "success");
        await reloadProject();
    });
    removeBatchBtn.addEventListener("click", async () => {
        const ids = [...state.selectedShotIds];
        if (!ids.length) return;
        if (!window.confirm(T.confirmDelShots.replace("{n}", String(ids.length)))) return;
        await deleteShotsSafe(proj.id, ids);
        state.selectedShotIds.clear();
        state.lastShotIdx = -1;
        flash(`已从当前剧集${T.remove} ${ids.length} 个片段`, "success");
        await reloadProject();
    });

    const split = element(
        "div",
        `waxa-studio-split${state.mobileDetailOpen ? " is-mobile-detail" : ""}`,
    );
    const strip = element("div", "waxa-studio-strip waxa-studio-strip-hierarchy");
    let suppressShotClick = false;
    let draggedShotId = null;

    // Use shared module-level shot card menu helper
    const closeCardMenu = closeShotCardMenu;

    // Group shots hierarchically: ACT -> SCN -> CLIP
    const actGroups = [];
    for (let i = 0; i < shots.length; i += 1) {
        const shot = shots[i];
        const actName = (shot.act || "第一幕").trim() || "第一幕";
        const sceneName = (shot.scene || "SCN 1").trim() || "SCN 1";
        let actGroup = actGroups[actGroups.length - 1];
        if (!actGroup || actGroup.name !== actName) {
            actGroup = { name: actName, scenes: [], totalSec: 0, count: 0 };
            actGroups.push(actGroup);
        }
        let sceneGroup = actGroup.scenes[actGroup.scenes.length - 1];
        if (!sceneGroup || sceneGroup.name !== sceneName) {
            sceneGroup = { name: sceneName, items: [], totalSec: 0 };
            actGroup.scenes.push(sceneGroup);
        }
        const sec = Number(shot.seconds) || 0;
        sceneGroup.items.push({ shot, globalIdx: i, clipNum: sceneGroup.items.length + 1 });
        sceneGroup.totalSec += sec;
        actGroup.totalSec += sec;
        actGroup.count += 1;
    }

    const doSplit = async (afterShotId, level) => {
        await call("/waxa/projects/shots", {
            json: {
                action: "split",
                project_id: proj.id,
                episode_id: ep.id,
                after_shot_id: afterShotId,
                level,
            },
        });
        flash(level === "act" ? "已在此处划分新一幕" : "已在此处划分新场景", "success");
        await reloadProject();
    };

function confirmDragMergeModal(dragLabel, targetLabel, onConfirm) {
    if (window.localStorage?.getItem("waxa_skip_drag_merge_confirm") === "1") {
        void onConfirm();
        return;
    }
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal waxa-studio-modal-sm");
    modal.setAttribute("role", "dialog");
    const close = () => backdrop.remove();

    const head = element("div", "waxa-studio-modal-head");
    head.append(element("h3", "", "合并为多版本"));
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", close);
    head.append(closeBtn);

    const body = element("div", "waxa-studio-place-body");
    body.append(
        element("p", "waxa-studio-confirm-desc", `确定将「${dragLabel}」与「${targetLabel}」合并为同一个多版本分镜？（可在详情页或资产视图中移出）`),
    );
    const skipRow = element("label", "waxa-studio-skip-row");
    const skipChk = element("input");
    skipChk.type = "checkbox";
    skipRow.append(skipChk, element("span", "", "以后不再提醒"));
    body.append(skipRow);

    const foot = element("div", "waxa-studio-modal-foot");
    const cancelBtn = element("button", "waxa-studio-btn", T.cancel);
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", close);
    const okBtn = element("button", "waxa-studio-btn is-primary", "确认合并");
    okBtn.type = "button";
    okBtn.addEventListener("click", async () => {
        if (skipChk.checked) {
            try { window.localStorage?.setItem("waxa_skip_drag_merge_confirm", "1"); } catch {}
        }
        close();
        await onConfirm();
    });
    foot.append(cancelBtn, okBtn);
    modal.append(head, body, foot);
    backdrop.append(modal);
    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
    document.body.append(backdrop);
}

    const resolveDropZone = (cardEl, clientX, clientY) => {
        const r = cardEl.getBoundingClientRect();
        const isVert = window.innerWidth <= 820;
        const ratio = isVert
            ? (clientY - r.top) / Math.max(1, r.height)
            : (clientX - r.left) / Math.max(1, r.width);
        if (ratio < 0.28) return "before";
        if (ratio > 0.72) return "after";
        return "merge";
    };

    const clearDropVisuals = () => {
        for (const el of shotCardMap.values()) {
            el.classList.remove("is-drop-target", "is-drop-before", "is-drop-after", "is-drop-merge");
        }
        for (const el of document.querySelectorAll(".waxa-studio-act.is-drop-archive")) {
            el.classList.remove("is-drop-archive");
        }
    };

    const applyDropVisual = (cardEl, zone) => {
        clearDropVisuals();
        cardEl.classList.add(`is-drop-${zone}`);
    };

    const doDropToTarget = async (targetShot, targetClipNum, zone = "before") => {
        if (!draggedShotId || draggedShotId === targetShot.id) return;
        const movingIds = state.selectedShotIds.has(draggedShotId) && state.selectedShotIds.size > 1
            ? shots.filter((s) => state.selectedShotIds.has(s.id)).map((s) => s.id)
            : [draggedShotId];
        const dragShot = shots.find((s) => s.id === draggedShotId);
        draggedShotId = null;

        if (zone === "merge") {
            const mergeIds = [targetShot.id, ...movingIds.filter((id) => id !== targetShot.id)];
            if (mergeIds.length < 2) return;
            const dragLabel = movingIds.length > 1 ? `${movingIds.length} 个选中分镜` : (dragShot?.title || dragShot?.code || "拖入分镜");
            const targetLabel = targetShot.title || targetShot.code || `Clip ${targetClipNum}`;
            confirmDragMergeModal(dragLabel, targetLabel, async () => {
                const res = await call("/waxa/projects/shots", {
                    json: { action: "merge_versions", project_id: proj.id, shot_ids: mergeIds },
                });
                state.selectedShotIds.clear();
                state.multiSelectMode = false;
                state.lastShotIdx = -1;
                if (res.shot_id) state.selectedShotId = res.shot_id;
                flash(`已合并为多版本分镜（共 ${res.versions || mergeIds.length} 个版本）`, "success");
                await reloadProject();
            });
            return;
        }

        const targetClip = zone === "after" ? targetClipNum + 1 : targetClipNum;
        await call("/waxa/projects/shots", {
            json: {
                action: "move",
                project_id: proj.id,
                episode_id: ep.id,
                shot_ids: movingIds,
                act: targetShot.act || "第一幕",
                scene: targetShot.scene || "SCN 1",
                clip: targetClip,
            },
        });
        flash(`已移动 ${movingIds.length} 个片段`, "success");
        await reloadProject();
    };

    for (const actGroup of actGroups) {
        const actBox = element("section", "waxa-studio-act");
        const actHead = element("div", "waxa-studio-act-head");
        actHead.append(
            element("span", "waxa-studio-act-badge", actGroup.name),
            element("span", "waxa-studio-act-stats", `${actGroup.scenes.length} 场景 · ${actGroup.count} 片段 · ${actGroup.totalSec.toFixed(1)}s`),
        );
        actBox.append(actHead);

        for (const sceneGroup of actGroup.scenes) {
            const sceneBox = element("div", "waxa-studio-scene");
            const sceneHead = element("div", "waxa-studio-scene-head");
            sceneHead.append(
                element("span", "waxa-studio-scene-badge", sceneGroup.name),
                element("span", "waxa-studio-scene-stats", `${sceneGroup.items.length} 片段 · ${sceneGroup.totalSec.toFixed(1)}s`),
            );
            sceneBox.append(sceneHead);

            const grid = element("div", "waxa-studio-scene-grid");
            sceneGroup.items.forEach(({ shot, globalIdx: idx, clipNum }, itemPos) => {
                const card = element(
                    "article",
                    `waxa-studio-shot-card${shot.id === state.selectedShotId ? " is-selected" : ""}`,
                );
                card.dataset.shotId = shot.id;
                shotTargetMap.set(shot.id, { shot, clipNum });
                card.draggable = true;
                card.addEventListener("dragstart", (e) => {
                    draggedShotId = shot.id;
                    card.classList.add("is-dragging");
                    if (e.dataTransfer) {
                        e.dataTransfer.effectAllowed = "move";
                        e.dataTransfer.setData("text/plain", shot.id);
                    }
                });
                card.addEventListener("dragend", () => {
                    draggedShotId = null;
                    card.classList.remove("is-dragging");
                    clearDropVisuals();
                });
                card.addEventListener("dragover", (e) => {
                    if (!draggedShotId || draggedShotId === shot.id) return;
                    e.preventDefault();
                    if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
                    applyDropVisual(card, resolveDropZone(card, e.clientX, e.clientY));
                });
                card.addEventListener("dragleave", () => {
                    card.classList.remove("is-drop-before", "is-drop-after", "is-drop-merge");
                });
                card.addEventListener("drop", (e) => {
                    e.preventDefault();
                    const zone = resolveDropZone(card, e.clientX, e.clientY);
                    clearDropVisuals();
                    void doDropToTarget(shot, clipNum, zone);
                });

                const mediaBox = element("div", "waxa-studio-shot-thumb");
                const url = mediaThumbUrl(shot.media);
                if (url) {
                    const img = element("img");
                    img.src = url;
                    img.loading = "lazy";
                    img.draggable = false;
                    mediaBox.append(img);
                } else {
                    mediaBox.append(element("span", "waxa-studio-shot-empty", "无素材"));
                }

                const chk = element("button", "waxa-studio-shot-check", "");
                chk.type = "button";
                chk.title = "多选 / Shift连选";
                chk.addEventListener("pointerdown", (e) => e.stopPropagation());
                chk.addEventListener("click", (e) => {
                    e.stopPropagation();
                    if (e.shiftKey && state.lastShotIdx >= 0) {
                        const lo = Math.min(state.lastShotIdx, idx);
                        const hi = Math.max(state.lastShotIdx, idx);
                        for (let i = lo; i <= hi; i += 1) {
                            if (shots[i]) state.selectedShotIds.add(shots[i].id);
                        }
                    } else if (state.selectedShotIds.has(shot.id)) {
                        state.selectedShotIds.delete(shot.id);
                    } else {
                        state.selectedShotIds.add(shot.id);
                    }
                    state.lastShotIdx = idx;
                    syncShotBatchBar();
                });

                const moreBtn = element("button", "waxa-studio-more-btn", "⋯");
                moreBtn.type = "button";
                moreBtn.dataset.menuAnchor = "card";
                moreBtn.title = "片段操作";
                moreBtn.addEventListener("pointerdown", (e) => e.stopPropagation());
                moreBtn.addEventListener("click", (e) => {
                    e.stopPropagation();
                    openShotCardMenu(moreBtn, proj, ep, shot, clipNum);
                });

                const dragHandle = element("button", "waxa-studio-drag-handle", "⋮⋮");
                dragHandle.type = "button";
                dragHandle.title = "按住拖动排序";
                dragHandle.addEventListener("click", (e) => e.stopPropagation());
                dragHandle.addEventListener("pointerdown", (downEvent) => {
                    downEvent.stopPropagation();
                    downEvent.preventDefault();
                    draggedShotId = shot.id;
                    card.classList.add("is-dragging");
                    try {
                        dragHandle.setPointerCapture?.(downEvent.pointerId);
                    } catch {}
                    let hoverTarget = null;
                    let hoverZone = "before";

                    const onMove = (me) => {
                        const els = document.elementsFromPoint(me.clientX, me.clientY);
                        const hit = els.find((el) => el.classList?.contains("waxa-studio-shot-card") && el.dataset.shotId !== shot.id && !el.classList.contains("is-archived-card"));
                        const hitArch = !hit && !shot.lifecycle?.includes("archived") && els.find((el) => el.classList?.contains("is-archived-act"));
                        if (hit) {
                            hoverTarget = hit.dataset.shotId || null;
                            hoverZone = resolveDropZone(hit, me.clientX, me.clientY);
                            applyDropVisual(hit, hoverZone);
                        } else if (hitArch) {
                            hoverTarget = "__ARCHIVE__";
                            hoverZone = "archive";
                            clearDropVisuals();
                            hitArch.classList.add("is-drop-archive");
                        } else {
                            hoverTarget = null;
                            clearDropVisuals();
                        }
                    };
                    const onUp = () => {
                        clearDropVisuals();
                        card.classList.remove("is-dragging");
                        try {
                            dragHandle.releasePointerCapture?.(downEvent.pointerId);
                        } catch {}
                        dragHandle.removeEventListener("pointermove", onMove);
                        dragHandle.removeEventListener("pointerup", onUp);
                        dragHandle.removeEventListener("pointercancel", onUp);
                        window.removeEventListener("pointermove", onMove);
                        window.removeEventListener("pointerup", onUp);
                        window.removeEventListener("pointercancel", onUp);
                        const tid = hoverTarget;
                        if (tid === "__ARCHIVE__") {
                            const movingIds = state.selectedShotIds.has(shot.id) && state.selectedShotIds.size > 1
                                ? shots.filter((s) => state.selectedShotIds.has(s.id)).map((s) => s.id)
                                : [shot.id];
                            draggedShotId = null;
                            void call("/waxa/projects/shots", {
                                json: { action: "archive_batch", project_id: proj.id, shot_ids: movingIds, archived: true },
                            }).then(() => {
                                state.selectedShotIds.clear();
                                flash(`已归档 ${movingIds.length} 个片段`, "success");
                                return reloadProject();
                            });
                            return;
                        }
                        if (tid && tid !== shot.id) {
                            const info = shotTargetMap.get(tid);
                            if (info) {
                                void doDropToTarget(info.shot, info.clipNum, hoverZone);
                                return;
                            }
                        }
                        draggedShotId = null;
                    };
                    dragHandle.addEventListener("pointermove", onMove);
                    dragHandle.addEventListener("pointerup", onUp);
                    dragHandle.addEventListener("pointercancel", onUp);
                    window.addEventListener("pointermove", onMove);
                    window.addEventListener("pointerup", onUp);
                    window.addEventListener("pointercancel", onUp);
                });

                mediaBox.append(chk, moreBtn);
                mediaBox.append(element("span", "waxa-studio-shot-code", `Clip ${clipNum}`));
                mediaBox.append(element("span", "waxa-studio-shot-dur", `${shot.seconds || 5}s`));

                const verCount = Math.max((shot.versions || []).length, (shot.library_versions || []).length);
                const body = element("div", "waxa-studio-shot-body");
                body.append(element("div", "waxa-studio-shot-title", shot.title || `镜头 ${idx + 1}`));
                body.append(
                    element(
                        "div",
                        "waxa-studio-shot-meta",
                        `${shot.shot_size || "中景"} · ${verCount} 版本`,
                    ),
                );
                card.append(mediaBox, body, dragHandle);
                card.addEventListener("click", (e) => {
                    closeCardMenu();
                    if (suppressShotClick) return;
                    if (e.shiftKey && state.lastShotIdx >= 0) {
                        const lo = Math.min(state.lastShotIdx, idx);
                        const hi = Math.max(state.lastShotIdx, idx);
                        for (let i = lo; i <= hi; i += 1) {
                            if (shots[i]) state.selectedShotIds.add(shots[i].id);
                        }
                        state.lastShotIdx = idx;
                        syncShotBatchBar();
                        return;
                    }
                    if (e.ctrlKey || e.metaKey || state.multiSelectMode) {
                        if (state.selectedShotIds.has(shot.id)) state.selectedShotIds.delete(shot.id);
                        else state.selectedShotIds.add(shot.id);
                        state.lastShotIdx = idx;
                        syncShotBatchBar();
                        return;
                    }
                    state.selectedShotId = shot.id;
                    state.lastShotIdx = idx;
                    state.mobileDetailOpen = true;
                    paint();
                });
                shotCardMap.set(shot.id, card);
                grid.append(card);

                // Hover splitter (desktop) & rail "+" button (mobile) between consecutive clips
                if (itemPos < sceneGroup.items.length - 1) {
                    const doInsertAfter = () => {
                        const excludeIds = new Set(shots.map((s) => s.asset_id).filter(Boolean));
                        openAssetPicker({
                            kind: "all",
                            multiple: true,
                            excludeIds,
                            title: `在「${actGroup.name} / ${sceneGroup.name}」Clip ${clipNum} 后插入分镜`,
                            onPick: async (assets) => {
                                const list = Array.isArray(assets) ? assets : [assets];
                                if (!list.length) return;
                                const res = await call("/waxa/projects/clips", {
                                    json: {
                                        project_id: proj.id,
                                        episode_id: ep.id,
                                        target_kind: "shot",
                                        asset_ids: list.map((a) => a.id),
                                    },
                                });
                                if (res.shot_ids && res.shot_ids.length) {
                                    await call("/waxa/projects/shots", {
                                        json: {
                                            action: "move",
                                            project_id: proj.id,
                                            episode_id: ep.id,
                                            shot_ids: res.shot_ids,
                                            act: actGroup.name,
                                            scene: sceneGroup.name,
                                            clip: clipNum + 1,
                                        },
                                    });
                                }
                                flash(`已在此处插入 ${list.length} 个分镜`, "success");
                                await reloadProject();
                            },
                        });
                    };

                    const doInsertEmptyAfter = async () => {
                        const res = await call("/waxa/projects/shots", {
                            json: {
                                action: "create",
                                project_id: proj.id,
                                episode_id: ep.id,
                                title: `空镜 ${shots.length + 1}`,
                                act: actGroup.name,
                                scene: sceneGroup.name,
                            },
                        });
                        if (res.shot?.id) {
                            await call("/waxa/projects/shots", {
                                json: {
                                    action: "move",
                                    project_id: proj.id,
                                    episode_id: ep.id,
                                    shot_ids: [res.shot.id],
                                    act: actGroup.name,
                                    scene: sceneGroup.name,
                                    clip: clipNum + 1,
                                },
                            });
                            state.selectedShotId = res.shot.id;
                        }
                        flash("已插入空镜", "success");
                        await reloadProject();
                    };

                    const openSplitSheet = () => {
                        const back = element("div", "waxa-studio-sheet-back");
                        const sheet = element("div", "waxa-studio-sheet");
                        sheet.append(
                            element("div", "waxa-studio-sheet-title", `在「${actGroup.name} / ${sceneGroup.name}」Clip ${clipNum} 之后`),
                        );
                        const addOpt = (label, fn) => {
                            const b = element("button", "waxa-studio-sheet-btn", label);
                            b.type = "button";
                            b.addEventListener("click", () => {
                                back.remove();
                                void fn();
                            });
                            sheet.append(b);
                        };
                        addOpt("+ 插入空镜", doInsertEmptyAfter);
                        addOpt("+ 插入分镜 (Clip)", doInsertAfter);
                        addOpt("+ 划分场景 (SCN)", () => doSplit(shot.id, "scene"));
                        addOpt("+ 划分幕次 (ACT)", () => doSplit(shot.id, "act"));
                        const cancelB = element("button", "waxa-studio-sheet-btn is-cancel", T.cancel);
                        cancelB.type = "button";
                        cancelB.addEventListener("click", () => back.remove());
                        sheet.append(cancelB);
                        back.append(sheet);
                        back.addEventListener("click", (ev) => {
                            if (ev.target === back) back.remove();
                        });
                        document.body.append(back);
                    };

                    const splitter = element("div", "waxa-studio-splitter");
                    const railPlus = element("button", "waxa-studio-rail-plus", "+");
                    railPlus.type = "button";
                    railPlus.title = "在此处插入分镜或划分场景/幕次";
                    railPlus.addEventListener("click", (e) => {
                        e.stopPropagation();
                        openSplitSheet();
                    });

                    const bar = element("div", "waxa-studio-splitter-bar");
                    const insertEmptyBtn = element("button", "waxa-studio-splitter-btn", "+ 插入空镜");
                    insertEmptyBtn.type = "button";
                    insertEmptyBtn.title = "直接在此处插入一个空白占位分镜";
                    insertEmptyBtn.addEventListener("click", (e) => {
                        e.stopPropagation();
                        void doInsertEmptyAfter();
                    });
                    const insertBtn = element("button", "waxa-studio-splitter-btn", "+ 插入分镜");
                    insertBtn.type = "button";
                    insertBtn.title = "在此处从资产库导入并插入分镜";
                    insertBtn.addEventListener("click", (e) => {
                        e.stopPropagation();
                        doInsertAfter();
                    });
                    const splitScnBtn = element("button", "waxa-studio-splitter-btn", "+ 划分场景");
                    splitScnBtn.type = "button";
                    splitScnBtn.title = "从此处起划分为新场景 (SCN)";
                    splitScnBtn.addEventListener("click", (e) => {
                        e.stopPropagation();
                        void doSplit(shot.id, "scene");
                    });
                    const splitActBtn = element("button", "waxa-studio-splitter-btn", "+ 划分幕次");
                    splitActBtn.type = "button";
                    splitActBtn.title = "从此处起划分为新一幕 (ACT)";
                    splitActBtn.addEventListener("click", (e) => {
                        e.stopPropagation();
                        void doSplit(shot.id, "act");
                    });
                    bar.append(insertEmptyBtn, insertBtn, splitScnBtn, splitActBtn);
                    splitter.append(railPlus, bar);
                    card.append(splitter);
                }
            });
            sceneBox.append(grid);
            actBox.append(sceneBox);
        }
        strip.append(actBox);
    }

    // "已归档" section right after the last Act (same card layout, dimmed, supports drag-in / drag-out)
    const archBox = element("section", "waxa-studio-act is-archived-act");
    const archHead = element("div", "waxa-studio-act-head");
    archHead.append(
        element("span", "waxa-studio-act-badge is-archived-badge", "已归档"),
        element(
            "span",
            "waxa-studio-act-stats",
            archived.length ? `${archived.length} 片段 · 拖回上方场景即启用` : "拖入片段至此即可归档（保留项目内不启用）",
        ),
    );
    archBox.append(archHead);
    archBox.addEventListener("dragover", (e) => {
        if (!draggedShotId) return;
        if (archived.some((a) => a.id === draggedShotId)) return;
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
        archBox.classList.add("is-drop-archive");
    });
    archBox.addEventListener("dragleave", (e) => {
        if (!archBox.contains(e.relatedTarget)) archBox.classList.remove("is-drop-archive");
    });
    archBox.addEventListener("drop", async (e) => {
        e.preventDefault();
        archBox.classList.remove("is-drop-archive");
        if (!draggedShotId || archived.some((a) => a.id === draggedShotId)) return;
        const rawIds = state.selectedShotIds.has(draggedShotId) && state.selectedShotIds.size > 1
            ? shots.filter((s) => state.selectedShotIds.has(s.id)).map((s) => s.id)
            : [draggedShotId];
        const movingIds = rawIds.filter((id) => Boolean(shots.find((s) => s.id === id)?.asset_id));
        draggedShotId = null;
        if (!movingIds.length) {
            flash("空占位分镜无法归档，请直接移除", "error");
            return;
        }
        await call("/waxa/projects/shots", {
            json: { action: "archive_batch", project_id: proj.id, shot_ids: movingIds, archived: true },
        });
        state.selectedShotIds.clear();
        state.multiSelectMode = false;
        flash(`已归档 ${movingIds.length} 个片段`, "success");
        await reloadProject();
    });

    if (archived.length) {
        const archGrid = element("div", "waxa-studio-scene-grid");
        archived.forEach((shot, aIdx) => {
            const card = element(
                "article",
                `waxa-studio-shot-card is-archived-card${shot.id === state.selectedShotId ? " is-selected" : ""}`,
            );
            card.dataset.shotId = shot.id;
            card.draggable = true;
            card.addEventListener("dragstart", (e) => {
                draggedShotId = shot.id;
                card.classList.add("is-dragging");
                if (e.dataTransfer) {
                    e.dataTransfer.effectAllowed = "move";
                    e.dataTransfer.setData("text/plain", shot.id);
                }
            });
            card.addEventListener("dragend", () => {
                draggedShotId = null;
                card.classList.remove("is-dragging");
                clearDropVisuals();
            });

            const mediaBox = element("div", "waxa-studio-shot-thumb");
            const url = mediaThumbUrl(shot.media);
            if (url) {
                const img = element("img");
                img.src = url;
                img.loading = "lazy";
                img.draggable = false;
                mediaBox.append(img);
            } else {
                mediaBox.append(element("span", "waxa-studio-shot-empty", "无素材"));
            }

            const moreBtn = element("button", "waxa-studio-more-btn", "⋯");
            moreBtn.type = "button";
            moreBtn.title = "已归档片段操作";
            moreBtn.addEventListener("pointerdown", (e) => e.stopPropagation());
            moreBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                closeCardMenu();
                const menu = element("div", "waxa-studio-cardmenu");
                menu.dataset.shotId = shot.id;
                const addItem = (label, cls, fn) => {
                    const it = element("button", `waxa-studio-cardmenu-item${cls ? ` ${cls}` : ""}`, label);
                    it.type = "button";
                    it.addEventListener("click", async (ev) => {
                        ev.stopPropagation();
                        closeCardMenu();
                        await fn();
                    });
                    menu.append(it);
                };
                addItem("恢复启用", "", async () => {
                    await call("/waxa/projects/shots", {
                        json: { action: "archive_batch", project_id: proj.id, shot_ids: [shot.id], archived: false },
                    });
                    flash("已恢复到时间轴", "success");
                    await reloadProject();
                });
                addItem("移动到（并启用）…", "", () => {
                    openPlaceModal({
                        projectId: proj.id,
                        episodeId: ep.id,
                        shotIds: [shot.id],
                        mode: "move",
                        defaultAct: shot.act || "第一幕",
                        defaultScene: shot.scene || "SCN 1",
                        defaultClip: 1,
                    });
                });
                addItem(T.remove, "is-danger", async () => {
                    if (!window.confirm(`确定从剧集中${T.remove}已归档片段「${shot.title || shot.code}」？`)) return;
                    await deleteShotsSafe(proj.id, [shot.id]);
                    flash(`已${T.remove}片段`, "success");
                    await reloadProject();
                });
                const rect = moreBtn.getBoundingClientRect();
                menu.style.position = "fixed";
                menu.style.right = `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`;
                menu.style.left = "auto";
                menu.style.zIndex = "120";
                document.body.append(menu);
                const mh = menu.offsetHeight || 130;
                menu.style.top = `${rect.bottom + 6 + mh > window.innerHeight ? Math.max(8, Math.round(rect.top - mh - 6)) : Math.round(rect.bottom + 6)}px`;
                openShotMenuEl = menu;
            });

            const dragHandle = element("button", "waxa-studio-drag-handle", "⋮⋮");
            dragHandle.type = "button";
            dragHandle.title = "按住拖回上方场景以启用";
            dragHandle.addEventListener("click", (e) => e.stopPropagation());
            dragHandle.addEventListener("pointerdown", (downEvent) => {
                downEvent.stopPropagation();
                downEvent.preventDefault();
                draggedShotId = shot.id;
                card.classList.add("is-dragging");
                try { dragHandle.setPointerCapture?.(downEvent.pointerId); } catch {}
                let hoverTarget = null;
                let hoverZone = "before";
                const onMove = (me) => {
                    const hit = document
                        .elementsFromPoint(me.clientX, me.clientY)
                        .find((el) => el.classList?.contains("waxa-studio-shot-card") && !el.classList.contains("is-archived-card"));
                    if (hit) {
                        hoverTarget = hit.dataset.shotId || null;
                        hoverZone = resolveDropZone(hit, me.clientX, me.clientY);
                        applyDropVisual(hit, hoverZone);
                    } else {
                        hoverTarget = null;
                        clearDropVisuals();
                    }
                };
                const onUp = () => {
                    clearDropVisuals();
                    card.classList.remove("is-dragging");
                    try { dragHandle.releasePointerCapture?.(downEvent.pointerId); } catch {}
                    dragHandle.removeEventListener("pointermove", onMove);
                    dragHandle.removeEventListener("pointerup", onUp);
                    dragHandle.removeEventListener("pointercancel", onUp);
                    window.removeEventListener("pointermove", onMove);
                    window.removeEventListener("pointerup", onUp);
                    window.removeEventListener("pointercancel", onUp);
                    if (hoverTarget) {
                        const info = shotTargetMap.get(hoverTarget);
                        if (info) {
                            void doDropToTarget(info.shot, info.clipNum, hoverZone);
                            return;
                        }
                    }
                    draggedShotId = null;
                };
                dragHandle.addEventListener("pointermove", onMove);
                dragHandle.addEventListener("pointerup", onUp);
                dragHandle.addEventListener("pointercancel", onUp);
                window.addEventListener("pointermove", onMove);
                window.addEventListener("pointerup", onUp);
                window.addEventListener("pointercancel", onUp);
            });

            mediaBox.append(moreBtn);
            mediaBox.append(element("span", "waxa-studio-shot-code", "已归档"));
            mediaBox.append(element("span", "waxa-studio-shot-dur", `${shot.seconds || 5}s`));

            const body = element("div", "waxa-studio-shot-body");
            body.append(element("div", "waxa-studio-shot-title", shot.title || `归档 ${aIdx + 1}`));
            body.append(element("div", "waxa-studio-shot-meta", `${shot.act || "第一幕"} · ${shot.scene || "SCN 1"}`));
            card.append(mediaBox, body, dragHandle);
            card.addEventListener("click", () => {
                closeCardMenu();
                state.selectedShotId = shot.id;
                state.mobileDetailOpen = true;
                paint();
            });
            archGrid.append(card);
        });
        archBox.append(archGrid);
    }
    strip.append(archBox);

    strip.addEventListener("click", () => closeCardMenu());
    strip.addEventListener("scroll", () => closeCardMenu(), { passive: true });
    document.addEventListener("click", () => closeCardMenu());

    strip.addEventListener("pointerdown", (e) => {
        if (e.pointerType !== "mouse" || e.button !== 0) return;
        if (e.target.closest(".waxa-studio-shot-card") || e.target.closest("button")) return;
        const startX = e.clientX;
        const startY = e.clientY;
        let active = false;
        let box = null;
        const base = new Set(state.selectedShotIds);
        const additive = e.shiftKey;
        const toggle = e.ctrlKey || e.metaKey;

        const onMove = (me) => {
            const dx = me.clientX - startX;
            const dy = me.clientY - startY;
            if (!active) {
                if (Math.hypot(dx, dy) < 5) return;
                active = true;
                suppressShotClick = true;
                box = element("div", "waxa-studio-marquee");
                document.body.append(box);
            }
            const left = Math.min(startX, me.clientX);
            const top = Math.min(startY, me.clientY);
            const right = Math.max(startX, me.clientX);
            const bottom = Math.max(startY, me.clientY);
            box.style.left = `${left}px`;
            box.style.top = `${top}px`;
            box.style.width = `${right - left}px`;
            box.style.height = `${bottom - top}px`;

            state.selectedShotIds.clear();
            if (additive || toggle) {
                for (const id of base) state.selectedShotIds.add(id);
            }
            for (const s of shots) {
                const el = shotCardMap.get(s.id);
                if (!el) continue;
                const r = el.getBoundingClientRect();
                const hit = !(r.right < left || r.left > right || r.bottom < top || r.top > bottom);
                if (!hit) continue;
                if (toggle) {
                    if (base.has(s.id)) state.selectedShotIds.delete(s.id);
                    else state.selectedShotIds.add(s.id);
                } else {
                    state.selectedShotIds.add(s.id);
                }
            }
            syncShotBatchBar();
        };
        const onUp = () => {
            window.removeEventListener("pointermove", onMove);
            window.removeEventListener("pointerup", onUp);
            window.removeEventListener("pointercancel", onUp);
            if (box) box.remove();
            if (active) {
                window.setTimeout(() => {
                    suppressShotClick = false;
                }, 0);
            }
        };
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
        window.addEventListener("pointercancel", onUp);
    });

    syncShotBatchBar();

    const detail = element("aside", "waxa-studio-detail");
    const activeShot = shots.find((s) => s.id === state.selectedShotId)
        || archived.find((s) => s.id === state.selectedShotId)
        || shots[0]
        || archived[0];
    if (activeShot) paintShotDetail(detail, proj, ep, activeShot, shots);

    attachChromeScroll(strip);

    // Show left rail "+" nodes after 400ms of scroll idle (and on initial open)
    let railTimer = window.setTimeout(() => strip.classList.add("is-rail-idle"), 400);
    strip.addEventListener("scroll", () => {
        strip.classList.remove("is-rail-idle");
        window.clearTimeout(railTimer);
        railTimer = window.setTimeout(() => strip.classList.add("is-rail-idle"), 400);
    }, { passive: true });

    split.append(strip, detail);
    host.append(split);
}

const filmstripCache = new Map();
let filmstripToken = 0;

async function buildFilmstripUrl(url, cacheKey) {
    if (filmstripCache.has(cacheKey)) return filmstripCache.get(cacheKey);
    const token = ++filmstripToken;
    const probe = document.createElement("video");
    probe.src = url;
    probe.muted = true;
    probe.preload = "auto";
    probe.playsInline = true;
    try {
        await new Promise((resolve) => {
            let timer = 0;
            const done = () => {
                window.clearTimeout(timer);
                resolve();
            };
            probe.addEventListener("loadeddata", done, { once: true });
            probe.addEventListener("error", done, { once: true });
            timer = window.setTimeout(done, 4000);
        });
        const dur = Number(probe.duration) || 0;
        if (!dur || token !== filmstripToken) return "";

        const count = 10;
        const fw = 80;
        const fh = 45;
        const canvas = document.createElement("canvas");
        canvas.width = fw * count;
        canvas.height = fh;
        const ctx = canvas.getContext("2d");
        ctx.fillStyle = "#111";
        ctx.fillRect(0, 0, canvas.width, canvas.height);

        for (let i = 0; i < count; i += 1) {
            if (token !== filmstripToken) return "";
            const at = dur * ((i + 0.5) / count);
            await new Promise((resolve) => {
                let timer = 0;
                const done = () => {
                    window.clearTimeout(timer);
                    resolve();
                };
                probe.addEventListener("seeked", done, { once: true });
                timer = window.setTimeout(done, 1000);
                try {
                    probe.currentTime = at;
                } catch {
                    done();
                }
            });
            try {
                ctx.drawImage(probe, i * fw, 0, fw, fh);
            } catch {
                // Skip unreadable frame.
            }
        }
        const dataUrl = canvas.toDataURL("image/jpeg", 0.7);
        filmstripCache.set(cacheKey, dataUrl);
        return dataUrl;
    } catch {
        return "";
    } finally {
        probe.pause();
        probe.removeAttribute("src");
        probe.load();
    }
}

const assetMetaCache = new Map();

function paintShotDetail(host, proj, ep, shot, shots) {
    host.replaceChildren();
    const curAct = (shot.act || "第一幕").trim() || "第一幕";
    const curScene = (shot.scene || "SCN 1").trim() || "SCN 1";
    const sameScene = shots.filter(
        (s) => ((s.act || "第一幕").trim() || "第一幕") === curAct && ((s.scene || "SCN 1").trim() || "SCN 1") === curScene,
    );
    const clipNum = Math.max(1, sameScene.findIndex((s) => s.id === shot.id) + 1);

    const activeVer = (shot.versions || []).find((v) => v.id === shot.active_version_id) || null;
    const activeAssetId = shot.asset_id || activeVer?.asset_id || "";
    const curPreview = state.previewVer && state.previewVer.shotId === shot.id
        ? state.previewVer
        : { shotId: shot.id, versionId: shot.active_version_id || null, assetId: activeAssetId, media: activeVer?.media || shot.media };
    const previewMedia = curPreview.media || shot.media;
    const isAlreadyActive = curPreview.versionId
        ? curPreview.versionId === shot.active_version_id
        : curPreview.assetId === activeAssetId;

    const detailHead = element("div", "waxa-studio-detail-head");
    detailHead.append(
        element("span", "waxa-studio-detail-kicker", `${curAct} / ${curScene} / Clip ${clipNum}`),
    );
    const detailMoreBtn = element("button", "waxa-studio-btn waxa-studio-detail-more", "⋯");
    detailMoreBtn.type = "button";
    detailMoreBtn.dataset.menuAnchor = "detail";
    detailMoreBtn.title = "片段操作";
    detailMoreBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openShotCardMenu(detailMoreBtn, proj, ep, shot, clipNum);
    });
    detailHead.append(detailMoreBtn);
    host.append(detailHead);

    // Version pills directly below title, above video preview (single-row scrollable)
    const verBar = element("div", "waxa-studio-verbar");
    const existingByAsset = new Map();
    for (const v of shot.versions || []) {
        if (v.asset_id) existingByAsset.set(v.asset_id, v);
        const isSelected = curPreview.versionId ? curPreview.versionId === v.id : curPreview.assetId === v.asset_id;
        const isActiveVer = v.id === shot.active_version_id;
        const vb = element(
            "button",
            `waxa-studio-pill${isActiveVer ? " is-active" : ""}${isSelected && !isActiveVer ? " is-previewing" : ""}`,
            v.version,
        );
        vb.type = "button";
        vb.addEventListener("click", () => {
            state.previewVer = { shotId: shot.id, versionId: v.id, assetId: v.asset_id, media: v.media || shot.media };
            paint();
        });
        verBar.append(vb);
    }

    const libVers = (shot.library_versions || []).filter((lv) => !existingByAsset.has(lv.asset_id));
    for (const lv of libVers) {
        const label = lv.index != null ? `资产v${lv.index}` : (lv.name || "版本");
        const isActiveLib = lv.asset_id === activeAssetId;
        const isSelected = curPreview.assetId === lv.asset_id;
        const lb = element(
            "button",
            `waxa-studio-pill is-lib${isActiveLib ? " is-active" : ""}${isSelected && !isActiveLib ? " is-previewing" : ""}`,
            label,
        );
        lb.type = "button";
        lb.title = `资产库版本：${lv.name || lv.asset_id}（点击预览）`;
        lb.addEventListener("click", () => {
            state.previewVer = { shotId: shot.id, versionId: null, assetId: lv.asset_id, media: lv.media || shot.media };
            paint();
        });
        verBar.append(lb);
    }

    const addVerBtn = element("button", "waxa-studio-btn", `+ ${T.addVersion}`);
    addVerBtn.type = "button";
    addVerBtn.addEventListener("click", () => {
        openAssetPicker({
            kind: "all",
            title: `为「${shot.title}」追加版本`,
            onPick: async (asset) => {
                await call("/waxa/projects/shots", {
                    json: { action: "add_version", project_id: proj.id, shot_id: shot.id, asset_id: asset.id },
                });
                state.previewVer = null;
                await reloadProject();
            },
        });
    });
    verBar.append(addVerBtn);
    host.append(verBar);

    const preview = element("div", "waxa-studio-preview");
    let videoEl = null;
    const isVideo = Boolean(previewMedia && !previewMedia.missing && previewMedia.kind === "video" && previewMedia.url);

    if (previewMedia && !previewMedia.missing) {
        if (isVideo) {
            videoEl = element("video");
            videoEl.src = previewMedia.url;
            videoEl.controls = true;
            videoEl.playsInline = true;
            if (state.playingSeq) videoEl.autoplay = true;
            preview.append(videoEl);
        } else if (previewMedia.kind === "audio" && previewMedia.url) {
            const audioEl = element("audio");
            audioEl.src = previewMedia.url;
            audioEl.controls = true;
            preview.append(audioEl);
        } else if (previewMedia.url) {
            const img = element("img");
            img.src = previewMedia.url;
            preview.append(img);
        }
    } else {
        preview.append(element("div", "waxa-studio-empty", "未关联资产库素材"));
    }
    host.append(preview);

    // Visual Filmstrip Trimmer (core Waxa Studio feature)
    let tin = Math.max(0, Number(shot.trim_in_sec || 0));
    let fullDur = Math.max(0.5, Number(shot.seconds || 5));
    let rawOut = Number(shot.trim_out_sec || 0);
    let effOut = rawOut > tin ? Math.min(rawOut, fullDur) : fullDur;
    let previewTrimOnly = Boolean(state.playingSeq);

    const saveTrimQuiet = async (nextIn, nextOut) => {
        shot.trim_in_sec = Number(nextIn.toFixed(2));
        shot.trim_out_sec = nextOut >= fullDur - 0.05 ? 0 : Number(nextOut.toFixed(2));
        inIn.value = String(shot.trim_in_sec);
        outIn.value = String(shot.trim_out_sec);
        await call("/waxa/projects/shots", {
            json: {
                action: "update",
                project_id: proj.id,
                shot_id: shot.id,
                seconds: Number(fullDur.toFixed(2)),
                trim_in_sec: shot.trim_in_sec,
                trim_out_sec: shot.trim_out_sec,
            },
        });
    };

    if (isVideo && videoEl) {
        const trimWrap = element("div", "waxa-trim-wrap");
        const stripImg = element("img", "waxa-trim-bg");
        stripImg.alt = "视频帧轨道";
        const maskL = element("div", "waxa-trim-mask-left");
        const maskR = element("div", "waxa-trim-mask-right");
        const box = element("div", "waxa-trim-box");
        const handleL = element("div", "waxa-trim-handle is-left", "‹");
        handleL.title = "拖动调整入点";
        const handleR = element("div", "waxa-trim-handle is-right", "›");
        handleR.title = "拖动调整出点";
        box.append(handleL, handleR);
        const playhead = element("div", "waxa-trim-playhead");
        trimWrap.append(stripImg, maskL, maskR, box, playhead);

        const trimInfo = element("div", "waxa-trim-summary", "");
        const syncTrimVisual = () => {
            const d = Math.max(0.1, fullDur);
            const inPct = Math.max(0, Math.min(98, (tin / d) * 100));
            const outPct = Math.max(inPct + 1, Math.min(100, (effOut / d) * 100));
            maskL.style.width = `${inPct}%`;
            maskR.style.width = `${100 - outPct}%`;
            box.style.left = `${inPct}%`;
            box.style.width = `${outPct - inPct}%`;
            const eff = Math.max(0.05, effOut - tin);
            trimInfo.textContent = `✂ 入点 ${tin.toFixed(2)}s → 出点 ${effOut.toFixed(2)}s（有效 ${eff.toFixed(2)}s / 原长 ${fullDur.toFixed(2)}s）`;
        };
        syncTrimVisual();

        void buildFilmstripUrl(previewMedia.url, curPreview.assetId || shot.id).then((dataUrl) => {
            if (dataUrl && stripImg.isConnected) stripImg.src = dataUrl;
        });

        videoEl.addEventListener("loadedmetadata", () => {
            if (videoEl.duration && Number.isFinite(videoEl.duration)) {
                fullDur = videoEl.duration;
                effOut = rawOut > tin ? Math.min(rawOut, fullDur) : fullDur;
                syncTrimVisual();
                if (state.playingSeq && tin > 0) {
                    try {
                        videoEl.currentTime = tin;
                    } catch {}
                }
            }
        });

        videoEl.addEventListener("timeupdate", () => {
            const cur = videoEl.currentTime || 0;
            const pct = Math.max(0, Math.min(100, (cur / Math.max(0.1, fullDur)) * 100));
            playhead.style.left = `${pct}%`;
            if (previewTrimOnly && cur >= effOut - 0.03) {
                if (state.playingSeq) {
                    const seq = state.playScopeIds ? shots.filter((s) => state.playScopeIds.has(s.id)) : shots;
                    const nextIdx = seq.findIndex((s) => s.id === shot.id) + 1;
                    if (nextIdx > 0 && nextIdx < seq.length) {
                        state.selectedShotId = seq[nextIdx].id;
                        paint();
                    } else {
                        state.playingSeq = false;
                        state.playScopeIds = null;
                        videoEl.pause();
                        paint();
                    }
                } else {
                    videoEl.pause();
                    previewTrimOnly = false;
                }
            }
        });

        videoEl.addEventListener("ended", () => {
            if (state.playingSeq) {
                const seq = state.playScopeIds ? shots.filter((s) => state.playScopeIds.has(s.id)) : shots;
                const nextIdx = seq.findIndex((s) => s.id === shot.id) + 1;
                if (nextIdx > 0 && nextIdx < seq.length) {
                    state.selectedShotId = seq[nextIdx].id;
                    paint();
                } else {
                    state.playingSeq = false;
                    state.playScopeIds = null;
                    paint();
                }
            }
        });

        const startDrag = (side, downEvent) => {
            downEvent.preventDefault();
            downEvent.stopPropagation();
            const handleEl = downEvent.currentTarget;
            const rect = trimWrap.getBoundingClientRect();
            if (!rect.width) return;
            try {
                handleEl.setPointerCapture?.(downEvent.pointerId);
            } catch {}
            let rafId = 0;
            let lastSeekAt = 0;
            let pendingTargetSec = null;

            const flushVisual = () => {
                rafId = 0;
                syncTrimVisual();
                if (pendingTargetSec !== null) {
                    const now = performance.now();
                    if (now - lastSeekAt >= 80 && !videoEl.seeking) {
                        lastSeekAt = now;
                        try { videoEl.currentTime = pendingTargetSec; } catch {}
                    }
                }
            };

            const move = (me) => {
                const ratio = Math.max(0, Math.min(1, (me.clientX - rect.left) / rect.width));
                const sec = ratio * fullDur;
                if (side === "in") {
                    tin = Math.max(0, Math.min(effOut - 0.1, sec));
                    pendingTargetSec = tin;
                } else {
                    effOut = Math.min(fullDur, Math.max(tin + 0.1, sec));
                    pendingTargetSec = effOut;
                }
                rawOut = effOut;
                if (!rafId) rafId = window.requestAnimationFrame(flushVisual);
            };

            const up = () => {
                if (rafId) {
                    window.cancelAnimationFrame(rafId);
                    rafId = 0;
                }
                syncTrimVisual();
                if (pendingTargetSec !== null) {
                    try { videoEl.currentTime = pendingTargetSec; } catch {}
                }
                try {
                    handleEl.releasePointerCapture?.(downEvent.pointerId);
                } catch {}
                handleEl.removeEventListener("pointermove", move);
                handleEl.removeEventListener("pointerup", up);
                handleEl.removeEventListener("pointercancel", up);
                window.removeEventListener("pointermove", move);
                window.removeEventListener("pointerup", up);
                window.removeEventListener("pointercancel", up);
                void saveTrimQuiet(tin, effOut).then(() => flash("出入点已保存", "success"));
            };

            handleEl.addEventListener("pointermove", move);
            handleEl.addEventListener("pointerup", up);
            handleEl.addEventListener("pointercancel", up);
            window.addEventListener("pointermove", move);
            window.addEventListener("pointerup", up);
            window.addEventListener("pointercancel", up);
        };
        handleL.addEventListener("pointerdown", (e) => startDrag("in", e));
        handleR.addEventListener("pointerdown", (e) => startDrag("out", e));

        // Click on strip to scrub playhead
        trimWrap.addEventListener("click", (e) => {
            if (e.target === handleL || e.target === handleR) return;
            const rect = trimWrap.getBoundingClientRect();
            const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
            try { videoEl.currentTime = ratio * fullDur; } catch {}
        });

        const trimBar = element("div", "waxa-trim-actions");
        const playTrimBtn = element("button", "waxa-studio-btn is-primary", "▶ 播放出入点");
        playTrimBtn.type = "button";
        playTrimBtn.addEventListener("click", () => {
            previewTrimOnly = true;
            try { videoEl.currentTime = tin; } catch {}
            void videoEl.play();
        });
        const clearTrimBtn = element("button", "waxa-studio-btn", "↺ 复位出入点");
        clearTrimBtn.type = "button";
        clearTrimBtn.addEventListener("click", () => {
            tin = 0;
            effOut = fullDur;
            rawOut = 0;
            syncTrimVisual();
            void saveTrimQuiet(0, fullDur).then(() => flash("已复位出入点", "success"));
        });
        trimBar.append(playTrimBtn, clearTrimBtn);
        host.append(trimWrap, trimInfo);
        host.append(trimBar);
    }

    // Ensure "激活版本" sits on the same single action row (with trimmer buttons if video, or standalone row if image)
    const actionRow = host.querySelector(".waxa-trim-actions") || element("div", "waxa-trim-actions");
    const activateBtn = element(
        "button",
        `waxa-studio-btn${isAlreadyActive ? "" : " is-primary"}`,
        isAlreadyActive ? "已激活" : "激活版本",
    );
    activateBtn.type = "button";
    activateBtn.disabled = isAlreadyActive;
    activateBtn.addEventListener("click", async () => {
        if (isAlreadyActive) return;
        activateBtn.disabled = true;
        try {
            if (curPreview.versionId) {
                await call("/waxa/projects/shots", {
                    json: { action: "update", project_id: proj.id, shot_id: shot.id, active_version_id: curPreview.versionId },
                });
            } else if (curPreview.assetId) {
                await call("/waxa/projects/shots", {
                    json: { action: "add_version", project_id: proj.id, shot_id: shot.id, asset_id: curPreview.assetId },
                });
            }
            state.previewVer = null;
            flash("已激活该版本", "success");
            await reloadProject();
        } catch (err) {
            activateBtn.disabled = false;
            flash(err?.message || "激活失败", "error");
        }
    });
    actionRow.append(activateBtn);
    if (!actionRow.isConnected) host.append(actionRow);

    const form = element("div", "waxa-studio-form");
    const field = (label, input) => {
        const row = element("label", "waxa-studio-field");
        row.append(element("span", "waxa-studio-label", label), input);
        return row;
    };

    const titleIn = element("input", "waxa-studio-input");
    titleIn.value = shot.title || "";
    const actIn = element("input", "waxa-studio-input");
    actIn.value = shot.act || "第一幕";
    const sceneIn = element("input", "waxa-studio-input");
    sceneIn.value = shot.scene || "SCN 1";
    const sizeIn = element("input", "waxa-studio-input");
    sizeIn.value = shot.shot_size || "中景";
    const inIn = element("input", "waxa-studio-input");
    inIn.type = "number";
    inIn.step = "0.1";
    inIn.value = String(shot.trim_in_sec || 0);
    const outIn = element("input", "waxa-studio-input");
    outIn.type = "number";
    outIn.step = "0.1";
    outIn.value = String(shot.trim_out_sec || 0);
    const promptIn = element("textarea", "waxa-studio-textarea");
    promptIn.value = shot.prompt || "";

    const saveFieldsQuiet = async (silent = false) => {
        await call("/waxa/projects/shots", {
            json: {
                action: "update",
                project_id: proj.id,
                shot_id: shot.id,
                title: titleIn.value.trim(),
                act: actIn.value.trim() || "第一幕",
                scene: sceneIn.value.trim() || "SCN 1",
                shot_size: sizeIn.value.trim(),
                seconds: Number(fullDur.toFixed(2)) || Number(shot.seconds) || 5,
                trim_in_sec: Number(inIn.value) || 0,
                trim_out_sec: Number(outIn.value) || 0,
                prompt: promptIn.value,
            },
        });
        shot.title = titleIn.value.trim();
        shot.act = actIn.value.trim() || "第一幕";
        shot.scene = sceneIn.value.trim() || "SCN 1";
        shot.shot_size = sizeIn.value.trim();
        shot.prompt = promptIn.value;
        if (!silent) flash("已自动保存", "success");
    };

    for (const inp of [titleIn, promptIn, actIn, sceneIn, sizeIn, inIn, outIn]) {
        inp.addEventListener("change", () => void saveFieldsQuiet(false));
    }

    form.append(
        field("镜头标题", titleIn),
        field("画面提示词 / 备注", promptIn),
        field("幕次 (ACT)", actIn),
        field("场景 (SCN)", sceneIn),
        field("景别", sizeIn),
        field("入点 (秒)", inIn),
        field("出点 (0=全长)", outIn),
    );
    host.append(form);

    // Asset & generation metadata section (scroll down to inspect)
    const genBox = element("div", "waxa-studio-genmeta");
    const targetAssetId = curPreview.assetId || shot.asset_id;
    const renderGenMeta = (meta) => {
        genBox.replaceChildren();
        genBox.append(element("div", "waxa-studio-genmeta-title", "资产与生成信息"));
        if (!meta) {
            genBox.append(element("div", "waxa-studio-genmeta-empty", "暂无生成元数据"));
            return;
        }
        const chips = element("div", "waxa-studio-genmeta-chips");
        const p = meta.params || {};
        if (meta.gen_duration != null) chips.append(element("span", "waxa-studio-genmeta-chip", `耗时 ${meta.gen_duration}s`));
        if (p.width && p.height) chips.append(element("span", "waxa-studio-genmeta-chip", `${p.width}×${p.height}`));
        if (p.sampler_name) chips.append(element("span", "waxa-studio-genmeta-chip", `${p.sampler_name}${p.scheduler ? ` / ${p.scheduler}` : ""}`));
        if (p.steps != null) chips.append(element("span", "waxa-studio-genmeta-chip", `${p.steps} 步`));
        if (p.cfg != null) chips.append(element("span", "waxa-studio-genmeta-chip", `CFG ${p.cfg}`));
        if (p.seed != null) chips.append(element("span", "waxa-studio-genmeta-chip", `Seed ${p.seed}`));
        if (chips.childNodes.length) genBox.append(chips);

        const resList = meta.resources || [];
        if (resList.length) {
            const resEl = element("div", "waxa-studio-genmeta-block");
            resEl.append(element("div", "waxa-studio-label", "模型 / LoRA"));
            for (const r of resList) {
                const text = `${r.type === "checkpoint" ? "底模" : r.type}: ${r.name}${r.weight != null ? ` (${r.weight})` : ""}`;
                resEl.append(element("div", "waxa-studio-genmeta-line", text));
            }
            genBox.append(resEl);
        }
        if (meta.prompt) {
            const pEl = element("div", "waxa-studio-genmeta-block");
            pEl.append(
                element("div", "waxa-studio-label", "生成提示词"),
                element("div", "waxa-studio-genmeta-prompt", meta.prompt),
            );
            genBox.append(pEl);
        }
    };
    host.append(genBox);
    if (targetAssetId) {
        if (assetMetaCache.has(targetAssetId)) {
            renderGenMeta(assetMetaCache.get(targetAssetId));
        } else {
            genBox.append(element("div", "waxa-studio-genmeta-empty", "加载生成信息…"));
            void call(`/waxa/assets/meta?id=${encodeURIComponent(targetAssetId)}`)
                .then((meta) => {
                    assetMetaCache.set(targetAssetId, meta);
                    if (genBox.isConnected) renderGenMeta(meta);
                })
                .catch(() => {
                    if (genBox.isConnected) renderGenMeta(null);
                });
        }
    } else {
        renderGenMeta(null);
    }
}

function paintAssetsTab(host) {
    const proj = state.project;
    const bar = element("div", "waxa-studio-epbar");
    const addBtn = element("button", "waxa-studio-btn is-primary", T.newAsset);
    addBtn.type = "button";
    addBtn.addEventListener("click", () => {
        const name = window.prompt("设定名称（如：角色-小吴 / 场景-竹林）");
        if (!name || !name.trim()) return;
        openAssetPicker({
            kind: "image",
            title: `为「${name.trim()}」选择参考图`,
            onPick: async (asset) => {
                await call("/waxa/projects/assets", {
                    json: { action: "create", project_id: proj.id, type: "character", name: name.trim(), active_asset_id: asset.id },
                });
                await reloadProject();
            },
        });
    });
    bar.append(addBtn);
    host.append(bar);

    const list = proj.assets || [];
    if (!list.length) {
        host.append(element("div", "waxa-studio-empty-box", T.noAssets));
        return;
    }
    const grid = element("div", "waxa-studio-proj-grid");
    for (const item of list) {
        const card = element("article", "waxa-studio-proj-card");
        const cover = element("div", "waxa-studio-proj-cover");
        const url = mediaThumbUrl(item.media);
        if (url) {
            const img = element("img");
            img.src = url;
            cover.append(img);
        } else {
            cover.append(element("div", "waxa-studio-proj-placeholder", item.type || "A"));
        }
        const info = element("div", "waxa-studio-proj-info");
        info.append(element("div", "waxa-studio-proj-title", item.name));
        info.append(element("div", "waxa-studio-proj-meta", `${item.type} · ${(item.versions || []).length} 版本`));
        const actions = element("div", "waxa-studio-proj-actions");
        const verBtn = element("button", "waxa-studio-btn", T.addVersion);
        verBtn.type = "button";
        verBtn.addEventListener("click", () => {
            openAssetPicker({
                kind: "image",
                title: `为「${item.name}」追加设定图`,
                onPick: async (asset) => {
                    await call("/waxa/projects/assets", {
                        json: { action: "add_version", project_id: proj.id, studio_asset_id: item.id, asset_id: asset.id },
                    });
                    await reloadProject();
                },
            });
        });
        const delBtn = element("button", "waxa-studio-btn is-danger", T.remove);
        delBtn.type = "button";
        delBtn.addEventListener("click", async () => {
            if (!window.confirm(T.confirmDelAsset)) return;
            await call("/waxa/projects/assets", {
                json: { action: "delete", project_id: proj.id, studio_asset_id: item.id },
            });
            await reloadProject();
        });
        actions.append(verBtn, delBtn);
        info.append(actions);
        card.append(cover, info);
        grid.append(card);
    }
    host.append(grid);
}

function paintCutsTab(host) {
    const ep = currentEpisode();
    const proj = state.project;
    const bar = element("div", "waxa-studio-epbar");
    const expRow = element("div", "waxa-studio-ep-actions");
    for (const [fmt, label] of [
        ["fcp7_xml", T.exportXml],
        ["edl", T.exportEdl],
        ["jianying", T.exportJianying],
    ]) {
        const b = element("button", "waxa-studio-btn is-primary", label);
        b.type = "button";
        b.addEventListener("click", async () => {
            if (!ep) return;
            try {
                const res = await call("/waxa/projects/export", {
                    json: { project_id: proj.id, episode_id: ep.id, format: fmt },
                });
                flash(res.hint || "导出成功", "success");
                if (res.url) {
                    const a = document.createElement("a");
                    a.href = res.url;
                    a.download = res.filename || "export";
                    a.click();
                }
            } catch (err) {
                flash(err.message, "error");
            }
        });
        expRow.append(b);
    }
    bar.append(expRow);
    host.append(bar);
    host.append(
        element(
            "div",
            "waxa-studio-empty-box",
            "点击上方按钮即可将当前剧集的分镜时间轴（含入出点裁剪与资产库真实本地路径）一键导出为 DaVinci Resolve / Premiere XML、CMX3600 EDL 或本机剪映草稿。",
        ),
    );
}

function installLiveSync() {
    let timer = 0;
    let inFlight = false;

    const isUserBusy = () => {
        if (document.querySelector(".waxa-studio-modal-back, .waxa-studio-sheet-back")) return true;
        if (state.playingSeq) return true;
        const active = document.activeElement;
        if (active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA")) return true;
        const vid = document.querySelector(".waxa-studio-preview video");
        if (vid && !vid.paused) return true;
        return false;
    };

    const runSync = async () => {
        if (document.hidden || inFlight) return;
        if (isUserBusy()) {
            scheduleSync(1500);
            return;
        }
        inFlight = true;
        try {
            if (state.project?.id) {
                const nextProj = await call(`/waxa/projects/get?id=${encodeURIComponent(state.project.id)}`);
                const prevSig = `${state.project.updated_at || ""}:${(state.project.shots || []).length}:${(state.project.episodes || []).length}:${(state.project.assets || []).length}`;
                const nextSig = `${nextProj.updated_at || ""}:${(nextProj.shots || []).length}:${(nextProj.episodes || []).length}:${(nextProj.assets || []).length}`;
                if (prevSig !== nextSig && !isUserBusy()) {
                    state.project = nextProj;
                    const eps = nextProj.episodes || [];
                    if (!eps.some((e) => e.id === state.episodeId)) {
                        state.episodeId = eps[0]?.id || null;
                    }
                    const shots = currentShots();
                    if (!shots.some((s) => s.id === state.selectedShotId)) {
                        state.selectedShotId = shots[0]?.id || null;
                    }
                    paint();
                }
            } else {
                const prevCount = state.projects.length;
                const prevTop = state.projects[0]?.updated_at || "";
                await loadList();
                const nextTop = state.projects[0]?.updated_at || "";
                if ((state.projects.length !== prevCount || nextTop !== prevTop) && !isUserBusy()) {
                    paint();
                }
            }
        } catch {
            // Silent background sync; ignore transient errors.
        } finally {
            inFlight = false;
        }
    };

    const scheduleSync = (delayMs = 600) => {
        window.clearTimeout(timer);
        timer = window.setTimeout(() => void runSync(), delayMs);
    };

    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) scheduleSync(350);
    });
    window.addEventListener("focus", () => scheduleSync(350));

    const connect = () => {
        let socket = null;
        try {
            const scheme = window.location.protocol === "https:" ? "wss" : "ws";
            const clientId = `waxa-studio-${Math.random().toString(16).slice(2)}`;
            socket = new WebSocket(`${scheme}://${window.location.host}/ws?clientId=${clientId}`);
        } catch {
            return;
        }
        let busy = false;
        socket.addEventListener("message", (event) => {
            if (typeof event.data !== "string") return;
            let payload = null;
            try {
                payload = JSON.parse(event.data);
            } catch {
                return;
            }
            if (payload?.type === "status") {
                const remaining = Number(payload?.data?.status?.exec_info?.queue_remaining || 0);
                if (remaining > 0) {
                    busy = true;
                } else if (busy) {
                    busy = false;
                    scheduleSync(600);
                }
            } else if (payload?.type === "executed" || payload?.type === "execution_success") {
                scheduleSync(600);
            }
        });
        socket.addEventListener("close", () => {
            window.setTimeout(() => {
                if (!document.hidden) {
                    connect();
                    return;
                }
                document.addEventListener("visibilitychange", () => {
                    if (!document.hidden) connect();
                }, { once: true });
            }, 4000);
        });
    };
    connect();
}

paintShell();
window.addEventListener("hashchange", () => void applyRoute());
void applyRoute();
installLiveSync();
