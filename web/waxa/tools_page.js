// Waxa Studio — Tools Page (Unified ComfyUI / External Workflows & Remote APIs).

import { openConfirmModal } from "../studio_dialogs.js";

const FORMAT_LABELS = {
    api_json: "API JSON",
    ui_json: "UI JSON",
    png_embedded: "PNG 工作流",
    remote: "远程 API",
};

const CAP_SHORT = {
    image_gen: "图片生成",
    image_edit: "图片编辑",
    video_gen: "视频生成",
    video_edit: "视频编辑",
    audio_gen: "音频生成",
};

export function createToolsPage(ctx) {
    const {
        call,
        element,
        flash,
        openCornerMenu,
        openAssetPicker,
        openConfirmModal,
        paintAppleHeader,
    } = ctx;

    let cachedData = null;
    let activeCap = "all";
    let activeLoraCat = "all";
    let activeLoraBase = "all";

    function formatSlotsSummary(slots) {
        if (!slots || typeof slots !== "object") return "";
        const parts = [];
        if (slots.prompts?.length) parts.push(`Prompt(${slots.prompts.length})`);
        if (slots.loras?.length) parts.push(`LoRA(${slots.loras.length})`);
        if (slots.waxa_loads?.length) parts.push(`WaxaLoad(${slots.waxa_loads.length})`);
        if (slots.waxa_saves?.length) parts.push(`WaxaSave(${slots.waxa_saves.length})`);
        if (slots.image_loads?.length) parts.push(`Input(${slots.image_loads.length})`);
        return parts.join(" · ");
    }

    function openWorkflowDirModal(settings, onDone) {
        const backdrop = element("div", "waxa-studio-modal-back");
        const modal = element("div", "waxa-studio-modal");
        modal.style.maxWidth = "560px";
        const hd = element("div", "waxa-studio-modal-head");
        hd.append(element("h3", "", "工作流目录与扫描设置"));
        const closeX = element("button", "waxa-studio-btn", "×");
        closeX.type = "button";
        closeX.addEventListener("click", () => backdrop.remove());
        hd.append(closeX);

        const body = element("div", "waxa-studio-modal-body");
        body.style.cssText = "display:flex;flex-direction:column;gap:12px;";
        const rootInp = element("input", "waxa-studio-input");
        rootInp.placeholder = "例如：D:\\AI\\Workflows";
        rootInp.value = settings?.workflow_root || "";
        const fRoot = element("div", "waxa-studio-field");
        fRoot.append(
            element("label", "", "工作流根目录（子目录：图片生成 / 图片编辑 / 视频生成 / 视频编辑 / 音频生成）"),
            rootInp,
        );
        const loraInp = element("textarea", "waxa-studio-input");
        loraInp.rows = 4;
        loraInp.style.cssText = "resize:vertical;min-height:84px;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;";
        loraInp.placeholder = "每行一个 LoRA 根目录路径（支持多盘符/多目录），例如：\nD:\\AI\\ComfyUI\\models\\loras\nE:\\AI\\loras\n留空则自动读取 ComfyUI loras 目录";
        loraInp.value = settings?.lora_root || "";
        const fLora = element("div", "waxa-studio-field");
        fLora.append(
            element("label", "", "LoRA 根目录（支持换行填写多个目录；推荐分类：Action / Art / Characters / Edit / NSFW / Realistic / Semi-Realistic / Turbo）"),
            loraInp,
        );

        const autoCb = document.createElement("input");
        autoCb.type = "checkbox";
        autoCb.checked = settings?.auto_scan_on_start !== false;
        const autoLbl = element("label", "waxa-create-bar");
        autoLbl.append(autoCb, element("span", "", "每次启动自动扫描工作流文件夹"));

        const hint = element(
            "div",
            "waxa-studio-hint",
            `支持 .json 与内含工作流的 .png 图片。${settings?.last_scan_at ? `上次扫描：${settings.last_scan_at}` : ""}`,
        );
        body.append(fRoot, fLora, autoLbl, hint);

        const ft = element("div", "waxa-studio-modal-foot");
        const cancelBtn = element("button", "waxa-studio-btn", "取消");
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => backdrop.remove());
        const saveBtn = element("button", "waxa-studio-btn is-primary", "保存并立即扫描");
        saveBtn.type = "button";
        saveBtn.addEventListener("click", async () => {
            saveBtn.disabled = true;
            try {
                await call("/waxa/tools/settings", {
                    json: {
                        workflow_root: rootInp.value.trim(),
                        lora_root: loraInp.value.trim(),
                        auto_scan_on_start: autoCb.checked,
                    },
                });
                let msg = "设置已保存";
                if (rootInp.value.trim()) {
                    const scan = await call("/waxa/tools/scan", { json: { workflow_root: rootInp.value.trim() } });
                    msg = `工作流 ${scan.scanned || 0} 个`;
                }
                if (loraInp.value.trim()) {
                    const lscan = await call("/waxa/tools/loras/scan", { json: { lora_root: loraInp.value.trim() } });
                    msg += `，LoRA ${lscan.scanned || 0} 个`;
                }
                backdrop.remove();
                flash(`扫描完成：${msg}`, "success");
                await onDone();
            } finally {
                saveBtn.disabled = false;
            }
        });
        ft.append(cancelBtn, saveBtn);
        modal.append(hd, body, ft);
        backdrop.append(modal);
        backdrop.addEventListener("click", (ev) => {
            if (ev.target === backdrop) backdrop.remove();
        });
        document.body.append(backdrop);
    }

    function openToolEditModal(existing, caps, onDone) {
        const isEdit = Boolean(existing?.id);
        const isWorkflowFile = existing?.source_kind === "comfyui";
        const backdrop = element("div", "waxa-studio-modal-back");
        const modal = element("div", "waxa-studio-modal");
        modal.style.maxWidth = "560px";
        const hd = element("div", "waxa-studio-modal-head");
        hd.append(
            element(
                "h3",
                "",
                isWorkflowFile ? `工作流配置 · ${existing.name}` : isEdit ? `编辑接口 · ${existing.name}` : "添加远程 API / 外部应用",
            ),
        );
        const closeX = element("button", "waxa-studio-btn", "×");
        closeX.type = "button";
        closeX.addEventListener("click", () => backdrop.remove());
        hd.append(closeX);

        const body = element("div", "waxa-studio-modal-body");
        body.style.cssText = "display:flex;flex-direction:column;gap:10px;max-height:68vh;overflow:auto;";

        const capSel = element("select", "waxa-studio-select");
        for (const c of caps || []) {
            const opt = element("option", "", c.label);
            opt.value = c.id;
            capSel.append(opt);
        }
        capSel.value = existing?.capability || (activeCap !== "all" ? activeCap : "image_gen");

        const nameInp = element("input", "waxa-studio-input");
        nameInp.placeholder = "例如：Suno v4 / Seedance 1.0 / Moss 文生图";
        nameInp.value = existing?.name || "";

        const baseInp = element("input", "waxa-studio-input");
        baseInp.placeholder = "例如：Moss / Krea2 / Suno / Seedance";
        baseInp.value = existing?.base_model || "";

        const sumInp = element("input", "waxa-studio-input");
        sumInp.placeholder = "用途说明或适用场景";
        sumInp.value = existing?.summary || "";

        const fCap = element("div", "waxa-studio-field");
        fCap.append(element("label", "", "使用范围（分类）"), capSel);
        const fName = element("div", "waxa-studio-field");
        fName.append(element("label", "", "名称"), nameInp);
        const fBase = element("div", "waxa-studio-field");
        fBase.append(element("label", "", "底模 / 模型家族（用于角色 LoRA 匹配）"), baseInp);
        const fSum = element("div", "waxa-studio-field");
        fSum.append(element("label", "", "说明"), sumInp);
        body.append(fCap, fName, fBase, fSum);

        let provInp = null;
        let urlInp = null;
        let modelInp = null;
        let keyInp = null;
        if (!isWorkflowFile) {
            provInp = element("select", "waxa-studio-select");
            for (const [pv, pl] of [["suno", "Suno"], ["seedance", "Seedance"], ["comfyui", "外部 ComfyUI / App"], ["custom", "自定义 REST API"]]) {
                const opt = element("option", "", pl);
                opt.value = pv;
                provInp.append(opt);
            }
            provInp.value = existing?.api_provider || "suno";

            urlInp = element("input", "waxa-studio-input");
            urlInp.placeholder = "https://api.example.com/v1/...";
            urlInp.value = existing?.endpoint_url || "";

            modelInp = element("input", "waxa-studio-input");
            modelInp.placeholder = "例如：chirp-v4 / seedance-1-0-pro";
            modelInp.value = existing?.api_model || "";

            keyInp = element("input", "waxa-studio-input");
            keyInp.type = "password";
            keyInp.autocomplete = "off";
            keyInp.placeholder = existing?.has_key ? `已保存（${existing.key_hint}），留空保持不变` : "输入 API Key / Bearer Token";

            const fProv = element("div", "waxa-studio-field");
            fProv.append(element("label", "", "服务商类型"), provInp);
            const fUrl = element("div", "waxa-studio-field");
            fUrl.append(element("label", "", "Endpoint URL"), urlInp);
            const fModel = element("div", "waxa-studio-field");
            fModel.append(element("label", "", "模型 ID"), modelInp);
            const fKey = element("div", "waxa-studio-field");
            fKey.append(element("label", "", "API Key"), keyInp);
            body.append(fProv, fUrl, fModel, fKey);
        } else if (existing?.file_path) {
            const pathHint = element("div", "waxa-studio-hint", `文件路径：${existing.file_path}`);
            pathHint.style.wordBreak = "break-all";
            body.append(pathHint);
            const slotsText = formatSlotsSummary(existing.slots);
            if (slotsText) {
                body.append(element("div", "waxa-studio-hint", `识别节点槽位：${slotsText}`));
            }
        }

        const ft = element("div", "waxa-studio-modal-foot");
        const cancelBtn = element("button", "waxa-studio-btn", "取消");
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => backdrop.remove());
        const saveBtn = element("button", "waxa-studio-btn is-primary", "保存");
        saveBtn.type = "button";
        saveBtn.addEventListener("click", async () => {
            const payload = {
                id: existing?.id || "",
                source_kind: existing?.source_kind || "remote_api",
                capability: capSel.value,
                name: nameInp.value.trim(),
                base_model: baseInp.value.trim(),
                summary: sumInp.value.trim(),
                enabled: existing ? existing.enabled : true,
            };
            if (!isWorkflowFile) {
                payload.api_provider = provInp.value;
                payload.endpoint_url = urlInp.value.trim();
                payload.api_model = modelInp.value.trim();
                if (keyInp.value.trim()) payload.api_key = keyInp.value.trim();
            }
            if (!payload.name) {
                flash("请输入名称", "error");
                return;
            }
            saveBtn.disabled = true;
            try {
                await call("/waxa/tools/save", { json: payload });
                backdrop.remove();
                flash("已保存接口配置", "success");
                await onDone();
            } finally {
                saveBtn.disabled = false;
            }
        });
        ft.append(cancelBtn, saveBtn);
        modal.append(hd, body, ft);
        backdrop.append(modal);
        backdrop.addEventListener("click", (ev) => {
            if (ev.target === backdrop) backdrop.remove();
        });
        document.body.append(backdrop);
    }

    async function paintToolsPage(host) {
        const scroller = element("div", "waxa-studio-home-scroll");
        const wrap = element("div", "waxa-studio-home-container");

        let cachedLoras = null;
        const refreshData = async () => {
            const [wfRes, loraRes] = await Promise.all([
                call("/waxa/tools/list"),
                call("/waxa/tools/loras"),
            ]);
            cachedData = wfRes;
            cachedLoras = loraRes;
            renderBody();
        };

        const addApiBtn = element("button", "waxa-studio-btn is-accent-outline", "＋ 添加远程 API");
        addApiBtn.type = "button";
        addApiBtn.addEventListener("click", () => {
            openToolEditModal(null, cachedData?.capabilities || [], refreshData);
        });

        const moreBtn = element("button", "waxa-studio-btn", "⋯");
        moreBtn.type = "button";
        moreBtn.title = "更多操作";
        moreBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            const settings = cachedData?.settings || {};
            openCornerMenu(moreBtn, [
                {
                    text: "立即扫描工作流",
                    onClick: async () => {
                        if (!settings.workflow_root) {
                            openWorkflowDirModal(settings, refreshData);
                            return;
                        }
                        const res = await call("/waxa/tools/scan", { json: {} });
                        flash(
                            `扫描完成：共 ${res.scanned || 0} 个，新增 ${res.added || 0}，更新 ${res.updated || 0}`,
                            "success",
                        );
                        await refreshData();
                    },
                },
                {
                    text: "立即扫描 LoRA",
                    onClick: async () => {
                        try {
                            const res = await call("/waxa/tools/loras/scan", { json: {} });
                            flash(`LoRA 扫描完成：共 ${res.scanned || 0} 个，新增 ${res.added || 0}`, "success");
                            await refreshData();
                        } catch {
                            openWorkflowDirModal(settings, refreshData);
                        }
                    },
                },
                {
                    text: "全局默认工作流与 LoRA",
                    onClick: () => void openScopeBindingsModal({
                        scopeType: "global",
                        scopeId: "",
                        title: "全局默认工作流与 LoRA",
                        call,
                        element,
                        flash,
                    }),
                },
                {
                    text: "设置工作流 / LoRA 目录",
                    onClick: () => openWorkflowDirModal(settings, refreshData),
                },
            ]);
        });

        const rightActions = element("div", "");
        rightActions.style.cssText = "display:flex;gap:8px;align-items:center;";
        rightActions.append(addApiBtn, moreBtn);

        paintAppleHeader(
            host,
            "Tools",
            "工作流接口、远程 API 与优先级调度",
            rightActions,
        );

        const filterBar = element("div", "waxa-studio-filter-bar");
        const listHost = element("div", "");
        wrap.append(filterBar, listHost);
        scroller.append(wrap);
        host.append(scroller);

        const movePriority = async (item, delta) => {
            const all = (cachedData?.workflows || []).filter((w) => w.capability === item.capability);
            const idx = all.findIndex((w) => w.id === item.id);
            const targetIdx = idx + delta;
            if (idx < 0 || targetIdx < 0 || targetIdx >= all.length) return;
            const reordered = [...all];
            const [moved] = reordered.splice(idx, 1);
            reordered.splice(targetIdx, 0, moved);
            await call("/waxa/tools/reorder", {
                json: {
                    capability: item.capability,
                    ordered_ids: reordered.map((w) => w.id),
                },
            });
            await refreshData();
        };

        const renderBody = () => {
            filterBar.replaceChildren();
            listHost.replaceChildren();
            const workflows = cachedData?.workflows || [];
            const caps = cachedData?.capabilities || [];
            const settings = cachedData?.settings || {};

            const tabs = [["all", `全部 (${workflows.length})`]];
            for (const c of caps) {
                const cnt = workflows.filter((w) => w.capability === c.id).length;
                tabs.push([c.id, `${c.label} (${cnt})`]);
            }
            const lorasList = cachedLoras?.loras || [];
            tabs.push(["loras", `LoRA 库 (${lorasList.length})`]);
            for (const [key, lbl] of tabs) {
                const pill = element("button", `waxa-create-pill${activeCap === key ? " is-accent" : ""}`, lbl);
                pill.type = "button";
                pill.addEventListener("click", () => {
                    activeCap = key;
                    renderBody();
                });
                filterBar.append(pill);
            }

            if (activeCap === "loras") {
                if (!lorasList.length) {
                    listHost.append(element("div", "waxa-studio-empty-box", "暂无 LoRA 记录，请点击右上角「⋯ → 设置工作流 / LoRA 目录」或「立即扫描 LoRA」。"));
                    return;
                }
                const loraCats = cachedLoras?.categories || [];
                const catMap = new Map(loraCats.map((c) => [c.id, c.label]));
                const lCatBar = element("div", "");
                lCatBar.style.cssText = "display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px;";
                const catTabs = [["all", `全部分类 (${lorasList.length})`]];
                for (const c of loraCats) {
                    const cnt = lorasList.filter((l) => l.category === c.id).length;
                    if (cnt > 0) catTabs.push([c.id, `${c.label.split(" · ")[0]} (${cnt})`]);
                }
                const otherCnt = lorasList.filter((l) => !catMap.has(l.category)).length;
                if (otherCnt > 0) catTabs.push(["other", `未分类 (${otherCnt})`]);
                for (const [cid, clbl] of catTabs) {
                    const cp = element("button", `waxa-create-pill${activeLoraCat === cid ? " is-accent" : ""}`, clbl);
                    cp.type = "button";
                    cp.addEventListener("click", () => {
                        activeLoraCat = cid;
                        renderBody();
                    });
                    lCatBar.append(cp);
                }

                // Base-model filter bar
                const baseCounts = new Map();
                let unbaseCount = 0;
                for (const l of lorasList) {
                    const bm = String(l.base_model || "").trim();
                    if (bm) baseCounts.set(bm, (baseCounts.get(bm) || 0) + 1);
                    else unbaseCount += 1;
                }
                const lBaseBar = element("div", "");
                lBaseBar.style.cssText = "display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:14px;";
                const baseLbl = element("span", "waxa-studio-hint", "底模：");
                baseLbl.style.marginRight = "2px";
                lBaseBar.append(baseLbl);
                const baseTabs = [["all", `全部底模 (${lorasList.length})`]];
                for (const [bm, cnt] of [...baseCounts.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
                    baseTabs.push([bm, `${bm} (${cnt})`]);
                }
                if (unbaseCount > 0) baseTabs.push(["__none__", `未识别 (${unbaseCount})`]);
                for (const [bid, blbl] of baseTabs) {
                    const bp = element("button", `waxa-create-pill${activeLoraBase === bid ? " is-accent" : ""}`, blbl);
                    bp.type = "button";
                    bp.addEventListener("click", () => {
                        activeLoraBase = bid;
                        renderBody();
                    });
                    lBaseBar.append(bp);
                }
                listHost.append(lCatBar, lBaseBar);

                const shownLoras = lorasList.filter((l) => {
                    const catOk = activeLoraCat === "all"
                        ? true
                        : activeLoraCat === "other"
                        ? !catMap.has(l.category)
                        : l.category === activeLoraCat;
                    const bm = String(l.base_model || "").trim();
                    const baseOk = activeLoraBase === "all"
                        ? true
                        : activeLoraBase === "__none__"
                        ? !bm
                        : bm.toLowerCase() === activeLoraBase.toLowerCase();
                    return catOk && baseOk;
                });

                if (!shownLoras.length) {
                    listHost.append(element("div", "waxa-studio-empty-box", "当前分类与底模筛选下暂无匹配的 LoRA。"));
                    return;
                }

                const openLoraDetailModal = (lr) => {
                    const backdrop = element("div", "waxa-studio-modal-back");
                    const modal = element("div", "waxa-studio-modal");
                    modal.style.maxWidth = "600px";
                    const hd = element("div", "waxa-studio-modal-head");
                    hd.append(element("h3", "", lr.meta?.model_name || lr.name));
                    const closeX = element("button", "waxa-studio-btn", "×");
                    closeX.type = "button";
                    closeX.addEventListener("click", () => backdrop.remove());
                    hd.append(closeX);

                    const mBody = element("div", "waxa-studio-modal-body");
                    mBody.style.cssText = "display:flex;flex-direction:column;gap:10px;max-height:70vh;overflow:auto;";
                    if (lr.cover_url) {
                        if (lr.cover_kind === "video") {
                            const vid = document.createElement("video");
                            vid.src = lr.cover_url;
                            vid.controls = true;
                            vid.autoplay = true;
                            vid.loop = true;
                            vid.muted = true;
                            vid.playsInline = true;
                            vid.style.cssText = "width:100%;max-height:320px;object-fit:contain;border-radius:8px;background:rgba(0,0,0,0.2);";
                            mBody.append(vid);
                        } else {
                            const cov = document.createElement("img");
                            cov.src = lr.cover_url;
                            cov.alt = lr.name;
                            cov.style.cssText = "width:100%;max-height:320px;object-fit:contain;border-radius:8px;background:rgba(0,0,0,0.2);";
                            mBody.append(cov);
                        }
                    }
                    const catLbl = catMap.get(lr.category) || lr.category || "未分类";
                    mBody.append(
                        element("div", "waxa-studio-hint", `分类：${catLbl}${lr.base_model ? ` · 底模：${lr.base_model}` : ""}`),
                    );
                    if (lr.trigger_words) {
                        const trigRow = element("div", "");
                        trigRow.style.cssText = "display:flex;align-items:center;gap:8px;flex-wrap:wrap;";
                        const trigTxt = element("span", "waxa-studio-hint", `触发词：${lr.trigger_words}`);
                        const copyTrig = element("button", "waxa-studio-btn is-subtle", "复制触发词");
                        copyTrig.type = "button";
                        copyTrig.addEventListener("click", async () => {
                            try {
                                await navigator.clipboard.writeText(lr.trigger_words);
                                flash("已复制触发词", "success");
                            } catch {
                                flash("复制失败", "error");
                            }
                        });
                        trigRow.append(trigTxt, copyTrig);
                        mBody.append(trigRow);
                    }
                    if (Array.isArray(lr.meta?.tags) && lr.meta.tags.length) {
                        const tRow = element("div", "waxa-ep-tag-row");
                        for (const tg of lr.meta.tags) tRow.append(element("span", "waxa-ep-tag-chip", tg));
                        mBody.append(tRow);
                    }
                    if (lr.meta?.notes) mBody.append(element("div", "waxa-studio-hint", `备注：${lr.meta.notes}`));
                    if (lr.meta?.description) mBody.append(element("div", "waxa-studio-hint", `说明：${lr.meta.description}`));
                    const pathEl = element("div", "waxa-studio-hint", `文件：${lr.file_path}`);
                    pathEl.style.wordBreak = "break-all";
                    mBody.append(pathEl);

                    const ft = element("div", "waxa-studio-modal-foot");
                    const okBtn = element("button", "waxa-studio-btn", "关闭");
                    okBtn.type = "button";
                    okBtn.addEventListener("click", () => backdrop.remove());
                    ft.append(okBtn);
                    modal.append(hd, mBody, ft);
                    backdrop.append(modal);
                    backdrop.addEventListener("click", (ev) => {
                        if (ev.target === backdrop) backdrop.remove();
                    });
                    document.body.append(backdrop);
                };

                const lGrid = element("div", "waxa-studio-proj-grid");
                for (const lr of shownLoras) {
                    const card = element("article", "waxa-studio-proj-card");
                    const cover = element("div", "waxa-studio-proj-cover is-portrait-34 waxa-corner-host");
                    if (lr.cover_url) {
                        if (lr.cover_kind === "video") {
                            const vid = document.createElement("video");
                            vid.src = lr.cover_url;
                            vid.muted = true;
                            vid.loop = true;
                            vid.playsInline = true;
                            vid.preload = "metadata";
                            card.addEventListener("mouseenter", () => { void vid.play().catch(() => {}); });
                            card.addEventListener("mouseleave", () => { vid.pause(); });
                            cover.append(vid);
                        } else {
                            const img = document.createElement("img");
                            img.src = lr.cover_url;
                            img.alt = lr.name || "";
                            img.loading = "lazy";
                            cover.append(img);
                        }
                    } else {
                        cover.append(element("div", "waxa-studio-proj-placeholder", "LORA"));
                    }

                    const catShort = (catMap.get(lr.category) || lr.category || "未分类").split(" · ")[0];
                    const tl = element("div", "waxa-corner-tl");
                    tl.append(element("span", "waxa-corner-title-text", catShort));

                    const bl = element("div", "waxa-corner-bl");
                    if (lr.base_model) bl.append(element("span", "waxa-corner-tag is-accent", lr.base_model));
                    if (lr.trigger_words) bl.append(element("span", "waxa-corner-tag", "触发词"));
                    if (lr.meta?.notes || lr.meta?.description || (lr.meta?.tags && lr.meta.tags.length)) {
                        bl.append(element("span", "waxa-corner-tag", "Meta"));
                    }

                    cover.append(tl, bl);
                    cover.addEventListener("click", () => openLoraDetailModal(lr));

                    const bottom = element("div", "waxa-ep-card-bottom");
                    const info = element("div", "waxa-ep-card-info");
                    const dispName = lr.meta?.model_name || lr.name;
                    info.append(element("div", "waxa-studio-proj-title", dispName));
                    const subText = lr.trigger_words || lr.meta?.notes || lr.meta?.description || lr.rel_path || "";
                    if (subText) {
                        const descEl = element("div", "waxa-ep-card-desc", subText);
                        descEl.title = subText;
                        info.append(descEl);
                    }
                    bottom.append(info);
                    bottom.addEventListener("click", () => openLoraDetailModal(lr));

                    card.append(cover, bottom);
                    lGrid.append(card);
                }
                listHost.append(lGrid);
                return;
            }

            const shown = activeCap === "all"
                ? workflows
                : workflows.filter((w) => w.capability === activeCap);

            if (!shown.length) {
                const empty = element(
                    "div",
                    "waxa-studio-empty-box",
                    settings.workflow_root
                        ? `当前分类暂无接口（工作流目录：${settings.workflow_root}）。点击右上角「⋯ → 立即扫描工作流」或「＋ 添加远程 API」。`
                        : "尚未配置工作流目录，也没有添加远程 API。请点击右上角「⋯ → 设置工作流目录」或「＋ 添加远程 API」。",
                );
                listHost.append(empty);
                return;
            }

            const grid = element("div", "waxa-studio-proj-grid");
            for (const item of shown) {
                const card = element("article", "waxa-studio-proj-card");
                if (!item.enabled) card.style.opacity = "0.55";

                const cover = element("div", "waxa-studio-proj-cover waxa-corner-host");
                if (item.cover_url) {
                    const img = document.createElement("img");
                    img.src = item.cover_url;
                    img.alt = item.name || "";
                    img.loading = "lazy";
                    cover.append(img);
                } else {
                    cover.append(
                        element(
                            "div",
                            "waxa-studio-proj-placeholder",
                            item.source_kind === "remote_api"
                                ? (item.api_provider || "API").toUpperCase()
                                : (FORMAT_LABELS[item.file_format] || "JSON"),
                        ),
                    );
                }

                // Top-Left: API / JSON format badge
                const formatBadge = item.source_kind === "remote_api"
                    ? "API"
                    : (FORMAT_LABELS[item.file_format] || item.file_format || "JSON");
                const tl = element("div", "waxa-corner-tl");
                tl.append(element("span", "waxa-corner-title-text", formatBadge));

                // Top-Right: "..." menu (matching unified card corner style)
                const cardMore = element("button", "waxa-corner-tr waxa-corner-more", "⋯");
                cardMore.type = "button";
                cardMore.title = "更多操作";
                cardMore.addEventListener("click", (e) => {
                    e.stopPropagation();
                    const menuItems = [
                        { text: "编辑 / 参数配置", onClick: () => openToolEditModal(item, caps, refreshData) },
                    ];
                    if (typeof openAssetPicker === "function") {
                        menuItems.push({
                            text: "设置封面",
                            onClick: () => {
                                openAssetPicker({
                                    kind: "all",
                                    multiple: false,
                                    title: `选择「${item.name}」的封面（图片或视频）`,
                                    onPick: async (asset) => {
                                        const picked = Array.isArray(asset) ? asset[0] : asset;
                                        if (!picked?.id) return;
                                        await call("/waxa/tools/save", {
                                            json: { id: item.id, cover_asset_id: picked.id },
                                        });
                                        flash("已更新工作流封面", "success");
                                        await refreshData();
                                    },
                                });
                            },
                        });
                    }
                    if (item.cover_asset_id) {
                        menuItems.push({
                            text: "恢复默认封面",
                            onClick: async () => {
                                await call("/waxa/tools/save", {
                                    json: { id: item.id, cover_asset_id: "" },
                                });
                                flash("已恢复默认封面", "success");
                                await refreshData();
                            },
                        });
                    }
                    menuItems.push(
                        { text: "上移优先级", onClick: () => void movePriority(item, -1) },
                        { text: "下移优先级", onClick: () => void movePriority(item, 1) },
                        {
                            text: item.enabled ? "停用接口" : "启用接口",
                            onClick: async () => {
                                await call("/waxa/tools/save", {
                                    json: { id: item.id, enabled: !item.enabled },
                                });
                                await refreshData();
                            },
                        },
                    );
                    if (item.source_kind !== "comfyui") {
                        menuItems.push({
                            text: "删除接口",
                            danger: true,
                            onClick: async () => {
                                const ok = typeof openConfirmModal === "function"
                                    ? await openConfirmModal({
                                        title: "删除接口",
                                        message: `确认删除「${item.name}」？`,
                                        confirmLabel: "删除",
                                        danger: true,
                                    })
                                    : window.confirm(`确认删除「${item.name}」？`);
                                if (!ok) return;
                                await call("/waxa/tools/delete", { json: { id: item.id } });
                                await refreshData();
                            },
                        });
                    }
                    openCornerMenu(cardMore, menuItems);
                });

                // Bottom-Left: capability / base model / status badges
                const bl = element("div", "waxa-corner-bl");
                bl.append(element("span", "waxa-corner-tag", CAP_SHORT[item.capability] || item.capability));
                if (item.base_model) {
                    bl.append(element("span", "waxa-corner-tag is-accent", item.base_model));
                }
                if (!item.enabled) {
                    bl.append(element("span", "waxa-corner-tag", "已停用"));
                }

                // Bottom-Right: quick priority arrows (rounded-rect bordered buttons)
                const br = element("div", "waxa-corner-br waxa-corner-br-group");
                const upBtn = element("button", "waxa-corner-action-btn", "↑");
                upBtn.type = "button";
                upBtn.title = "提高优先级";
                upBtn.addEventListener("click", (ev) => {
                    ev.stopPropagation();
                    void movePriority(item, -1);
                });
                const dnBtn = element("button", "waxa-corner-action-btn", "↓");
                dnBtn.type = "button";
                dnBtn.title = "降低优先级";
                dnBtn.addEventListener("click", (ev) => {
                    ev.stopPropagation();
                    void movePriority(item, 1);
                });
                br.append(upBtn, dnBtn);

                cover.append(tl, cardMore, bl, br);
                cover.addEventListener("click", (e) => {
                    if (!e.target.closest("button")) openToolEditModal(item, caps, refreshData);
                });

                const bottom = element("div", "waxa-ep-card-bottom");
                const info = element("div", "waxa-ep-card-info");
                info.append(element("div", "waxa-studio-proj-title", item.name));
                const subText =
                    item.summary ||
                    (item.source_kind === "remote_api" ? item.endpoint_url : formatSlotsSummary(item.slots)) ||
                    item.api_model ||
                    "";
                if (subText) {
                    const descEl = element("div", "waxa-ep-card-desc", subText);
                    descEl.title = subText;
                    info.append(descEl);
                }
                bottom.append(info);
                bottom.addEventListener("click", () => openToolEditModal(item, caps, refreshData));

                card.append(cover, bottom);
                grid.append(card);
            }
            listHost.append(grid);
        };

        try {
            await refreshData();
        } catch (err) {
            flash(err.message || "加载 Tools 列表失败", "error");
        }
    }

    return { paintToolsPage };
}


export async function openScopeBindingsModal({ scopeType, scopeId = "", title = "工作流与默认 LoRA", call, element, flash }) {
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.style.maxWidth = "680px";
    const hd = element("div", "waxa-studio-modal-head");
    hd.append(element("h3", "", title));
    const closeX = element("button", "waxa-studio-btn", "×");
    closeX.type = "button";
    closeX.addEventListener("click", () => backdrop.remove());
    hd.append(closeX);

    const body = element("div", "waxa-studio-modal-body");
    body.style.cssText = "display:flex;flex-direction:column;gap:12px;max-height:68vh;overflow:auto;";
    body.append(element("div", "waxa-studio-hint", "加载中…"));

    const ft = element("div", "waxa-studio-modal-foot");
    const closeBtn = element("button", "waxa-studio-btn", "关闭");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => backdrop.remove());
    ft.append(closeBtn);
    modal.append(hd, body, ft);
    backdrop.append(modal);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);

    const [toolsRes, lorasRes, bindRes] = await Promise.all([
        call("/waxa/tools/list"),
        call("/waxa/tools/loras"),
        call(`/waxa/tools/bindings?scope_type=${encodeURIComponent(scopeType)}&scope_id=${encodeURIComponent(scopeId)}`),
    ]);
    const caps = toolsRes?.capabilities || [];
    const workflows = toolsRes?.workflows || [];
    const loras = lorasRes?.loras || [];
    const bindings = bindRes?.bindings || {};

    let curCap = caps[0]?.id || "image_gen";
    const renderCap = () => {
        body.replaceChildren();
        const capTabs = element("div", "waxa-studio-filter-bar");
        for (const c of caps) {
            const p = element("button", `waxa-create-pill${curCap === c.id ? " is-accent" : ""}`, c.label);
            p.type = "button";
            p.addEventListener("click", () => {
                curCap = c.id;
                renderCap();
            });
            capTabs.append(p);
        }
        body.append(capTabs);

        const curB = bindings[curCap] || {};
        const capWfs = workflows.filter((w) => w.capability === curCap && w.enabled);

        const wfSel = element("select", "waxa-studio-select");
        const inhOpt = element("option", "", scopeType === "global" ? "按优先级自动选择（默认）" : "继承上一级配置（默认）");
        inhOpt.value = "";
        wfSel.append(inhOpt);
        for (const w of capWfs) {
            const opt = element("option", "", `${w.name}${w.base_model ? ` [${w.base_model}]` : ""}`);
            opt.value = w.id;
            wfSel.append(opt);
        }
        wfSel.value = curB.workflow_id || "";
        const fWf = element("div", "waxa-studio-field");
        fWf.append(element("label", "", "指定工作流 / 接口（优先级：单集 > 项目 > 全局）"), wfSel);
        body.append(fWf);

        const loraCatLabelMap = new Map((lorasRes?.categories || []).map((c) => [c.id, c.label]));
        const buildLoraPicker = (labelText, catIds, initialList) => {
            const catSet = new Set(Array.isArray(catIds) ? catIds : [catIds]);
            const box = element("div", "waxa-studio-field");
            box.append(element("label", "", labelText));
            const selected = Array.isArray(initialList) ? [...initialList] : [];
            const chips = element("div", "waxa-ep-tag-row");
            const renderChips = () => {
                chips.replaceChildren();
                for (let idx = 0; idx < selected.length; idx++) {
                    const item = selected[idx];
                    const chip = element("span", "waxa-ep-tag-chip", `${item.name} (${item.weight ?? 1.0})`);
                    const rm = element("button", "waxa-studio-btn", "×");
                    rm.type = "button";
                    rm.style.cssText = "padding:0 4px;margin-left:4px;border:none;background:transparent;";
                    rm.addEventListener("click", () => {
                        selected.splice(idx, 1);
                        renderChips();
                    });
                    chip.append(rm);
                    chips.append(chip);
                }
            };
            renderChips();

            const addRow = element("div", "");
            addRow.style.cssText = "display:flex;gap:8px;align-items:center;margin-top:6px;";
            const sel = element("select", "waxa-studio-select");
            sel.style.flex = "1";
            const catLoras = loras.filter((l) => catSet.has(l.category));
            const ph = element("option", "", catLoras.length ? "选择 LoRA 添加…" : "暂无该分类 LoRA（请先在 Tools 扫描 LoRA 目录）");
            ph.value = "";
            sel.append(ph);
            for (const l of catLoras) {
                const catTag = catSet.size > 1 ? `[${(loraCatLabelMap.get(l.category) || l.category).split(" · ")[0]}] ` : "";
                const bm = l.base_model ? ` (${l.base_model})` : "";
                const opt = element("option", "", `${catTag}${l.name}${bm}`);
                opt.value = l.id;
                sel.append(opt);
            }
            const wInp = element("input", "waxa-studio-input");
            wInp.type = "number";
            wInp.step = "0.1";
            wInp.value = "1.0";
            wInp.style.width = "76px";
            const addBtn = element("button", "waxa-studio-btn is-subtle", "添加");
            addBtn.type = "button";
            addBtn.addEventListener("click", () => {
                const found = catLoras.find((l) => l.id === sel.value);
                if (!found) return;
                selected.push({
                    lora_id: found.id,
                    name: found.name,
                    rel_path: found.rel_path,
                    base_model: found.base_model,
                    category: found.category,
                    weight: Number(wInp.value || 1.0),
                });
                renderChips();
            });
            addRow.append(sel, wInp, addBtn);
            box.append(chips, addRow);
            return { box, getValue: () => selected };
        };

        const accelPicker = buildLoraPicker("默认加速 LoRA (Turbo)", ["turbo"], curB.accel_loras);
        const stylePicker = buildLoraPicker("默认风格 LoRA (Realistic / Semi-Realistic / Art)", ["realistic", "semi_realistic", "art"], curB.style_loras);
        const funcPicker = buildLoraPicker("默认功能 LoRA (Action / Edit / NSFW)", ["action", "edit", "nsfw"], curB.func_loras);
        body.append(accelPicker.box, stylePicker.box, funcPicker.box);

        const saveCapBtn = element("button", "waxa-studio-btn is-primary", `保存「${caps.find((c) => c.id === curCap)?.label || curCap}」配置`);
        saveCapBtn.type = "button";
        saveCapBtn.style.alignSelf = "flex-end";
        saveCapBtn.addEventListener("click", async () => {
            const res = await call("/waxa/tools/bindings", {
                json: {
                    scope_type: scopeType,
                    scope_id: scopeId,
                    capability: curCap,
                    workflow_id: wfSel.value,
                    accel_loras: accelPicker.getValue(),
                    style_loras: stylePicker.getValue(),
                    func_loras: funcPicker.getValue(),
                },
            });
            bindings[curCap] = res.binding;
            flash("已保存工作流与 LoRA 配置", "success");
        });
        body.append(saveCapBtn);
    };
    renderCap();
}
