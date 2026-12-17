// Waxa Studio — ComfyUI Asset Library Picker Modal.

export function createAssetPicker(ctx) {
    const { T, call, element, flash } = ctx;

function openAssetPicker({
    kind = "all",
    title = T.pickerTitle,
    multiple = false,
    excludeIds = null,
    showDateRange = false,
    showStoryboardImport = false,
    importProjectId = "",
    importEpisodeId = "",
    defaultAct = 1,
    defaultScene = 1,
    defaultClip = 1,
    categoryOptions = null,
    defaultCategory = "",
    onPick,
}) {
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
    let catSelect = null;
    let afterInput = null;
    let beforeInput = null;
    let excludeOtherProjectsCb = null;
    let excludeOtherEpisodesCb = null;
    let importActInput = null;
    let importScnInput = null;
    let importClipInput = null;
    let storyOpts = null;
    if (Array.isArray(categoryOptions) && categoryOptions.length) {
        catSelect = element("select", "waxa-studio-select");
        for (const [v, l] of categoryOptions) {
            const o = element("option", "", `分类：${l}`);
            o.value = v;
            catSelect.append(o);
        }
        if (defaultCategory) catSelect.value = defaultCategory;
    }
    bar.append(search, sourceSelect, kindSelect);
    if (catSelect) bar.append(catSelect);
    if (showDateRange) {
        const dates = element("div", "waxa-studio-picker-dates");
        dates.title = "按文件修改时间筛选，包含起止日期当天";
        afterInput = element("input", "waxa-studio-input waxa-studio-picker-date");
        afterInput.type = "date";
        afterInput.setAttribute("aria-label", "起始日期（含当天）");
        afterInput.title = "起始日期（含当天）";
        beforeInput = element("input", "waxa-studio-input waxa-studio-picker-date");
        beforeInput.type = "date";
        beforeInput.setAttribute("aria-label", "结束日期（含当天）");
        beforeInput.title = "结束日期（含当天）";
        dates.append(
            afterInput,
            element("span", "waxa-studio-picker-date-sep", "–"),
            beforeInput,
        );
        bar.append(dates);
    }
    if (showStoryboardImport) {
        storyOpts = element("div", "waxa-studio-picker-story-opts");
        const filterRow = element("div", "waxa-studio-picker-opts-row");
        filterRow.append(element("span", "waxa-studio-label", "排除"));
        const mkCheck = (label, hint) => {
            const wrap = element("label", "waxa-studio-picker-check");
            wrap.title = hint;
            const cb = document.createElement("input");
            cb.type = "checkbox";
            wrap.append(cb, element("span", "", label));
            return cb;
        };
        excludeOtherProjectsCb = mkCheck(
            "其他项目资产",
            "已入选其他项目（所有单集）的资产",
        );
        filterRow.append(excludeOtherProjectsCb.parentElement);
        if (importEpisodeId) {
            excludeOtherEpisodesCb = mkCheck(
                "其他单集资产",
                "已入选本项目其他单集的资产",
            );
            filterRow.append(excludeOtherEpisodesCb.parentElement);
        }
        const posRow = element("div", "waxa-studio-picker-opts-row");
        posRow.append(element("span", "waxa-studio-label", "定位到"));
        const mkNum = (label, value, min, hint) => {
            const wrap = element("label", "waxa-studio-picker-pos");
            wrap.append(element("span", "waxa-studio-label", label));
            const inp = element("input", "waxa-studio-input waxa-studio-picker-num");
            inp.type = "number";
            inp.min = String(min);
            inp.step = "1";
            inp.inputMode = "numeric";
            inp.value = String(value);
            inp.title = hint;
            wrap.append(inp);
            return inp;
        };
        importActInput = mkNum("ACT", defaultAct, 0, "幕次；填 0 将导入到已归档");
        importScnInput = mkNum("SCN", defaultScene, 1, "场景序号");
        importClipInput = mkNum("CLIP", defaultClip, 1, "场景内的片段位置");
        posRow.append(
            importActInput.parentElement,
            importScnInput.parentElement,
            importClipInput.parentElement,
            element("span", "waxa-studio-picker-hint", "ACT 填 0 即导入到已归档"),
        );
        storyOpts.append(filterRow, posRow);
    }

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
            let extra = null;
            if (showStoryboardImport) {
                const readInt = (inp, min, fallback) => {
                    const raw = String(inp?.value ?? "").trim();
                    if (!raw) return fallback;
                    const parsed = Number.parseInt(raw, 10);
                    return Number.isFinite(parsed) ? Math.max(min, parsed) : fallback;
                };
                extra = {
                    act: readInt(importActInput, 0, 1),
                    scene: readInt(importScnInput, 1, 1),
                    clip: readInt(importClipInput, 1, 1),
                };
            }
            confirmBtn.disabled = true;
            confirmBtn.textContent = "导入中…";
            try {
                await Promise.resolve(
                    onPick(list, catSelect ? catSelect.value : "", extra),
                );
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
                if (showStoryboardImport && excludeOtherProjectsCb?.checked && importProjectId) {
                    params.set("exclude_project_id", String(importProjectId));
                }
                if (
                    showStoryboardImport &&
                    excludeOtherEpisodesCb?.checked &&
                    importProjectId &&
                    importEpisodeId
                ) {
                    params.set("exclude_episode_project_id", String(importProjectId));
                    params.set("exclude_episode_id", String(importEpisodeId));
                }
                // The episode being edited always excludes its own assets
                // (including archived shots, versions and cuts) server-side.
                if (importProjectId && importEpisodeId) {
                    params.set("exclude_self_episode_project_id", String(importProjectId));
                    params.set("exclude_self_episode_id", String(importEpisodeId));
                }
                if (afterInput?.value) params.set("after", afterInput.value);
                if (beforeInput?.value) params.set("before", beforeInput.value);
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
                const hasFilters = Boolean(
                    (excludeIds && excludeIds.size) ||
                    excludeOtherProjectsCb?.checked ||
                    excludeOtherEpisodesCb?.checked ||
                    (importProjectId && importEpisodeId) ||
                    afterInput?.value ||
                    beforeInput?.value,
                );
                grid.append(
                    element(
                        "div",
                        "waxa-studio-empty",
                        hasFilters ? "当前筛选下没有可导入的新素材" : T.pickerEmpty,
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
    if (afterInput) afterInput.addEventListener("change", () => void load(true));
    if (beforeInput) beforeInput.addEventListener("change", () => void load(true));
    if (excludeOtherProjectsCb) {
        excludeOtherProjectsCb.addEventListener("change", () => void load(true));
    }
    if (excludeOtherEpisodesCb) {
        excludeOtherEpisodesCb.addEventListener("change", () => void load(true));
    }
    moreBtn.addEventListener("click", () => void load(false));
    backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) closePicker();
    });

    modal.append(head, bar);
    if (storyOpts) modal.append(storyOpts);
    modal.append(grid, foot);
    backdrop.append(modal);
    document.body.append(backdrop);
    void load(true);
}



    return { openAssetPicker };
}
