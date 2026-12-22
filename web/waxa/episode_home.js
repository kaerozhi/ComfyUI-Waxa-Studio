// Waxa Studio — Episode Home (Apple Minimal Header, Cuts, Episode Assets & Publication Stats).

import { openConfirmModal } from "../studio_dialogs.js";
import { mediaThumbUrl, safeExternalHttpUrl } from "./project_utils.js";
import { openTransferStudioAssetModal } from "./studio_assets.js";
import { openScopeBindingsModal } from "./tools_page.js";

function extractHashTags(text) {
    const out = [];
    const seen = new Set();
    const src = String(text || "");
    const re = /#([\p{L}\p{N}_\-]+)/gu;
    let m;
    while ((m = re.exec(src)) !== null) {
        const tag = String(m[1] || "").trim();
        if (tag && !seen.has(tag.toLowerCase())) {
            seen.add(tag.toLowerCase());
            out.push(tag);
        }
    }
    return out;
}

export function createEpisodeHome(ctx) {
    const {
        AUDIO_ROLE_LABELS,
        T,
        call,
        currentEpisode,
        currentShots,
        element,
        flash,
        go,
        openAssetPicker,
        openAudioCueModal,
        openCornerMenu,
        openCreateStudioAssetModal,
        openCutPlayerModal,
        openStudioAssetDetailModal,
        paint,
        reloadProject,
        state,
        studioTypeLabel,
    } = ctx;

function paintEpisodeHome(host) {
    const proj = state.project;
    const ep = currentEpisode();
    if (!proj || !ep) {
        host.append(element("div", "waxa-studio-empty-box", "未找到当前单集"));
        return;
    }
    const epShots = currentShots();
    const epCuts = (proj.cuts || []).filter((c) => c.episode_id === ep.id);
    const epAssets = (proj.assets || []).filter((a) => a.episode_id === ep.id && !a.parent_id);
    const epAudioCues = (proj.audio_cues || []).filter(
        (c) => c.episode_id === ep.id && c.scope_type === "episode",
    );
    const extractedTags = extractHashTags(ep.synopsis || "");
    const wrap = element("div", "waxa-ep-home");

    const openEditEpisodeModal = () => {
        const backdrop = element("div", "waxa-studio-modal-back");
        const modal = element("div", "waxa-studio-modal");
        modal.style.maxWidth = "540px";
        const hd = element("div", "waxa-studio-modal-head");
        hd.append(element("h3", "", "编辑单集信息"));
        const closeX = element("button", "waxa-studio-btn", "×");
        closeX.type = "button";
        closeX.addEventListener("click", () => backdrop.remove());
        hd.append(closeX);

        const body = element("div", "waxa-studio-modal-body");
        body.style.cssText = "display:flex;flex-direction:column;gap:10px;";

        const codeInp = element("input", "waxa-studio-input");
        codeInp.value = ep.code || "";
        const titleInp = element("input", "waxa-studio-input");
        titleInp.value = ep.title || "";
        const kindSel = element("select", "waxa-studio-select");
        for (const [val, lbl] of [["episode", "剧集"], ["movie", "电影"], ["mv", "MV"], ["trailer", "预告片"]]) {
            const opt = element("option", "", lbl);
            opt.value = val;
            kindSel.append(opt);
        }
        kindSel.value = ep.kind || "episode";
        const synInp = element("textarea", "waxa-studio-textarea");
        synInp.rows = 4;
        synInp.value = ep.synopsis || "";
        synInp.placeholder = "输入单集简介，可直接包含 #标签1 #标签2（将自动提取用于发布）";

        const fCode = element("div", "waxa-studio-field");
        fCode.append(element("label", "", "编号（如 EP01）"), codeInp);
        const fTitle = element("div", "waxa-studio-field");
        fTitle.append(element("label", "", "单集标题（同步作为发布标题）"), titleInp);
        const fKind = element("div", "waxa-studio-field");
        fKind.append(element("label", "", "类型"), kindSel);
        const fSyn = element("div", "waxa-studio-field");
        fSyn.append(element("label", "", "简介（支持 #tag1 #tag2 自动提取标签）"), synInp);
        body.append(fCode, fTitle, fKind, fSyn);

        const ft = element("div", "waxa-studio-modal-foot");
        const cancelBtn = element("button", "waxa-studio-btn", "取消");
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => backdrop.remove());
        const saveBtn = element("button", "waxa-studio-btn is-primary", "保存");
        saveBtn.type = "button";
        saveBtn.addEventListener("click", async () => {
            const newTitle = titleInp.value.trim() || ep.title;
            const newSyn = synInp.value.trim();
            const tags = extractHashTags(newSyn);
            saveBtn.disabled = true;
            try {
                await call("/waxa/projects/episodes", {
                    json: {
                        action: "update",
                        project_id: proj.id,
                        episode_id: ep.id,
                        code: codeInp.value.trim() || ep.code,
                        title: newTitle,
                        kind: kindSel.value,
                        synopsis: newSyn,
                    },
                });
                await call("/waxa/projects/episodes", {
                    json: {
                        action: "update_publish",
                        project_id: proj.id,
                        episode_id: ep.id,
                        publish_title: newTitle,
                        publish_desc: newSyn,
                        publish_tags: tags,
                    },
                });
                backdrop.remove();
                flash("已更新单集信息", "success");
                await reloadProject();
            } finally {
                saveBtn.disabled = false;
            }
        });
        ft.append(cancelBtn, saveBtn);
        modal.append(hd, body, ft);
        backdrop.append(modal);
        backdrop.addEventListener("click", (ev) => { if (ev.target === backdrop) backdrop.remove(); });
        document.body.append(backdrop);
    };

    const openEpisodeCoversModal = () => {
        const backdrop = element("div", "waxa-studio-modal-back");
        const modal = element("div", "waxa-studio-modal");
        modal.style.maxWidth = "720px";
        const hd = element("div", "waxa-studio-modal-head");
        hd.append(element("h3", "", "设置多比例平台封面"));
        const closeX = element("button", "waxa-studio-btn", "×");
        closeX.type = "button";
        closeX.addEventListener("click", () => backdrop.remove());
        hd.append(closeX);

        const body = element("div", "waxa-studio-modal-body");
        const covGrid = element("div", "waxa-ep-cover-grid");
        const COVER_RATIOS = [
            ["3:4", "3:4 竖版海报（小红书/B站竖屏）", "3 / 4"],
            ["16:9", "16:9 横版封面（B站/YouTube）", "16 / 9"],
            ["4:3", "4:3 传统封面", "4 / 3"],
            ["9:16", "9:16 短视频封面（抖音/快手）", "9 / 16"],
        ];
        const coversMap = { ...(ep.covers || {}) };
        for (const [ratioKey, ratioLabel, cssRatio] of COVER_RATIOS) {
            const cInfo = coversMap[ratioKey] || null;
            const covCard = element("div", "waxa-ep-cover-card");
            covCard.append(element("div", "waxa-ep-cover-label", ratioLabel));
            const frame = element("div", "waxa-ep-cover-frame");
            frame.style.aspectRatio = cssRatio;
            const cThumb = cInfo?.media ? mediaThumbUrl(cInfo.media) : "";
            if (cThumb) {
                const img = document.createElement("img");
                img.src = cThumb;
                img.alt = ratioLabel;
                frame.append(img);
            } else {
                frame.append(element("span", "waxa-studio-hint", ratioKey));
            }
            const covBtns = element("div", "waxa-ep-cover-btns");
            const pickCovBtn = element("button", "waxa-studio-btn is-subtle", cInfo ? "更换" : "选择封面");
            pickCovBtn.type = "button";
            pickCovBtn.addEventListener("click", () => {
                openAssetPicker({
                    kind: "image",
                    title: `选择 ${ratioKey} 封面`,
                    onPick: async (asset) => {
                        const nextCovers = {};
                        for (const [rk, rv] of Object.entries(coversMap)) {
                            if (rv?.asset_id) nextCovers[rk] = { asset_id: rv.asset_id };
                        }
                        nextCovers[ratioKey] = { asset_id: asset.id };
                        await call("/waxa/projects/episodes", {
                            json: {
                                action: "update_publish",
                                project_id: proj.id,
                                episode_id: ep.id,
                                covers: nextCovers,
                            },
                        });
                        backdrop.remove();
                        flash(`已设置 ${ratioKey} 封面`, "success");
                        await reloadProject();
                    },
                });
            });
            covBtns.append(pickCovBtn);
            if (cInfo) {
                const clrBtn = element("button", "waxa-studio-btn is-danger", "清除");
                clrBtn.type = "button";
                clrBtn.addEventListener("click", async () => {
                    const nextCovers = {};
                    for (const [rk, rv] of Object.entries(coversMap)) {
                        if (rk !== ratioKey && rv?.asset_id) nextCovers[rk] = { asset_id: rv.asset_id };
                    }
                    await call("/waxa/projects/episodes", {
                        json: {
                            action: "update_publish",
                            project_id: proj.id,
                            episode_id: ep.id,
                            covers: nextCovers,
                        },
                    });
                    backdrop.remove();
                    flash(`已清除 ${ratioKey} 封面`, "info");
                    await reloadProject();
                });
                covBtns.append(clrBtn);
            }
            covCard.append(frame, covBtns);
            covGrid.append(covCard);
        }
        body.append(covGrid);
        modal.append(hd, body);
        backdrop.append(modal);
        backdrop.addEventListener("click", (ev) => { if (ev.target === backdrop) backdrop.remove(); });
        document.body.append(backdrop);
    };

    // Apple-style minimal header (no border, no background)
    const hero = element("div", "waxa-ep-apple-hero");
    const heroLeft = element("div", "waxa-ep-apple-hero-left");
    heroLeft.append(
        element("div", "waxa-ep-apple-code", ep.code || "EP01"),
        element("h1", "waxa-ep-apple-title", ep.title || "未命名单集"),
        element(
            "p",
            "waxa-ep-apple-synopsis",
            (ep.synopsis || "").trim() || `${epShots.length} 个分镜 · ${epCuts.length} 个成片（可在「⋯ → 编辑单集信息」中添加简介与 #标签）`,
        ),
    );
    if (extractedTags.length) {
        const tagRow = element("div", "waxa-ep-tag-row");
        for (const tg of extractedTags) {
            tagRow.append(element("span", "waxa-ep-tag-chip", `#${tg}`));
        }
        const copyTagsBtn = element("button", "waxa-studio-btn is-subtle", "复制标签");
        copyTagsBtn.type = "button";
        copyTagsBtn.title = "复制逗号分隔标签用于 B站 发布粘贴";
        copyTagsBtn.style.cssText = "padding:2px 8px;font-size:11px;height:24px;";
        copyTagsBtn.addEventListener("click", async () => {
            const text = extractedTags.join(", ");
            try {
                await navigator.clipboard.writeText(text);
                flash(`已复制标签：${text}`, "success");
            } catch {
                flash(text, "info");
            }
        });
        tagRow.append(copyTagsBtn);
        heroLeft.append(tagRow);
    }

    const heroBtns = element("div");
    heroBtns.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;align-items:center;";
    const goTimelineBtn = element("button", "waxa-studio-btn is-accent-outline", "分镜时间轴");
    goTimelineBtn.type = "button";
    goTimelineBtn.addEventListener("click", () => {
        state.tab = "timeline";
        state.mobileDetailOpen = false;
        state.selectedShotId = epShots[0]?.id || null;
        go(proj.id, ep.id);
    });
    const epMoreBtn = element("button", "waxa-studio-btn", "⋯");
    epMoreBtn.type = "button";
    epMoreBtn.title = "单集操作";
    epMoreBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const isArchived = ep.lifecycle === "archived";
        openCornerMenu(epMoreBtn, [
            { text: "编辑单集信息", onClick: () => openEditEpisodeModal() },
            { text: "扫描 Cuts 目录", onClick: () => void openScanCutsModal() },
            { text: "设置封面", onClick: () => openEpisodeCoversModal() },
            {
                text: "工作流与 LoRA",
                onClick: () => void openScopeBindingsModal({
                    scopeType: "episode",
                    scopeId: ep.id,
                    title: `${ep.code} · 工作流与默认 LoRA（覆盖项目/全局）`,
                    call,
                    element,
                    flash,
                }),
            },
            {
                text: isArchived ? "恢复启用" : "归档",
                onClick: async () => {
                    await call("/waxa/projects/episodes", {
                        json: {
                            action: "update",
                            project_id: proj.id,
                            episode_id: ep.id,
                            lifecycle: isArchived ? "active" : "archived",
                        },
                    });
                    flash(isArchived ? "已恢复单集" : "已归档单集", "success");
                    await reloadProject();
                },
            },
            {
                text: "删除",
                danger: true,
                onClick: async () => {
                    const ok = await openConfirmModal({
                        title: "删除单集",
                        message: `确认删除「${ep.code} · ${ep.title}」及其分镜数据？此操作不可撤销。`,
                        confirmLabel: "删除",
                        danger: true,
                    });
                    if (!ok) return;
                    await call("/waxa/projects/episodes", {
                        json: { action: "delete", project_id: proj.id, episode_id: ep.id },
                    });
                    state.episodeId = null;
                    state.tab = "episodes";
                    await reloadProject();
                },
            },
        ]);
    });
    heroBtns.append(goTimelineBtn, epMoreBtn);
    hero.append(heroLeft, heroBtns);
    wrap.append(hero);

    // 1. 本集成片（无标题栏；无成片时显示 [ + ] 占位卡，有成片时直接展示卡片）
    const pickAndImportCut = () => {
        openAssetPicker({
            kind: "video",
            title: `为「${ep.code}」选择成片视频`,
            onPick: async (asset) => {
                const rawName = String(asset.waxa_title || asset.title || asset.name || "外部成片").replace(/\.[^/.]+$/, "");
                await call("/waxa/projects/cuts", {
                    json: {
                        action: "create",
                        project_id: proj.id,
                        episode_id: ep.id,
                        title: `${ep.code} · ${rawName}`.slice(0, 120),
                        asset_id: asset.id,
                        duration_sec: Number(asset.duration || 0),
                    },
                });
                flash("已导入成片", "success");
                await reloadProject();
            },
        });
    };

    const cutSec = element("section", "waxa-studio-home-section");

    const openScanCutsModal = async () => {
        const res = await call("/waxa/projects/cuts", {
            json: { action: "scan_preview", project_id: proj.id, episode_id: ep.id },
        });
        const videoGroups = res.video_groups || [];
        const audioFiles = res.audio_files || [];
        if (!videoGroups.length && !audioFiles.length) {
            flash(`Cuts 目录（${res.cuts_dir || ""}）暂无视频或音频文件`, "info");
            return;
        }
        const backdrop = element("div", "waxa-studio-modal-back");
        const modal = element("div", "waxa-studio-modal");
        modal.style.maxWidth = "640px";
        const hd = element("div", "waxa-studio-modal-head");
        hd.append(element("h3", "", "扫描 Cuts 目录（成片 / 音频）"));
        const closeX = element("button", "waxa-studio-btn", "×");
        closeX.type = "button";
        closeX.addEventListener("click", () => backdrop.remove());
        hd.append(closeX);

        const body = element("div", "waxa-studio-modal-body");
        body.style.cssText = "display:flex;flex-direction:column;gap:14px;max-height:66vh;overflow:auto;";
        if (res.cuts_dir) {
            const pathHint = element("div", "waxa-studio-hint", `目录：${res.cuts_dir}（前缀相同的 *_v1 / *_v2 会自动合并为同一成片的多版本）`);
            pathHint.style.wordBreak = "break-all";
            body.append(pathHint);
        }

        const checks = [];
        if (videoGroups.length) {
            body.append(element("div", "waxa-studio-proj-title", `视频文件（${videoGroups.length} 组 · 可确认为成片）`));
            for (const g of videoGroups) {
                const row = element("label", "waxa-ep-pub-row");
                row.style.cssText = "display:flex;align-items:center;gap:10px;cursor:pointer;";
                const cb = document.createElement("input");
                cb.type = "checkbox";
                cb.checked = !g.already_cut;
                cb.disabled = Boolean(g.already_cut);
                const info = element("div", "");
                info.style.flex = "1";
                const verNames = (g.versions || []).map((v) => v.filename).join(" / ");
                const verLabel = (g.versions || []).length > 1 ? ` · ${(g.versions || []).length} 个版本` : "";
                info.append(
                    element("div", "waxa-studio-proj-title", `${g.title}${verLabel}`),
                    element("div", "waxa-studio-hint", verNames),
                );
                const tag = element("span", "waxa-corner-tag", g.already_cut ? "已导入成片" : "确认为成片");
                row.append(cb, info, tag);
                body.append(row);
                const pathsMap = {};
                for (const v of g.versions || []) {
                    if (v.asset_id && v.path) pathsMap[v.asset_id] = v.path;
                }
                checks.push({
                    cb,
                    payload: {
                        role: "cut",
                        title: g.title,
                        asset_id: g.latest?.asset_id || "",
                        asset_ids: (g.versions || []).map((v) => v.asset_id),
                        versions: (g.versions || []).map((v) => ({
                            asset_id: v.asset_id,
                            version: v.version,
                            label: `v${v.version}${v.note ? ` · ${v.note}` : ""}`,
                            filename: v.filename,
                        })),
                        paths: pathsMap,
                    },
                });
            }
        }

        if (audioFiles.length) {
            body.append(element("div", "waxa-studio-proj-title", `音频文件（${audioFiles.length} 个 · 可选择分类并挂载至本集资产）`));
            for (const a of audioFiles) {
                const already = Boolean(a.already_audio ?? a.already_bgm);
                const row = element("label", "waxa-ep-pub-row");
                row.style.cssText = "display:flex;align-items:center;gap:10px;cursor:pointer;";
                const cb = document.createElement("input");
                cb.type = "checkbox";
                cb.checked = !already;
                cb.disabled = already;
                const info = element("div", "");
                info.style.flex = "1";
                info.append(
                    element("div", "waxa-studio-proj-title", a.title || a.filename),
                    element("div", "waxa-studio-hint", a.filename),
                );
                const roleSel = document.createElement("select");
                roleSel.className = "waxa-studio-input";
                roleSel.style.cssText = "width:auto;min-width:88px;padding:4px 8px;height:30px;";
                for (const [rv, rlabel] of [["bgm", "BGM"], ["dialogue", "台词"], ["sfx", "音效"]]) {
                    const opt = document.createElement("option");
                    opt.value = rv;
                    opt.textContent = rlabel;
                    roleSel.append(opt);
                }
                roleSel.value = a.existing_role || a.suggested_role || "bgm";
                roleSel.disabled = already;
                roleSel.addEventListener("click", (ev) => ev.stopPropagation());
                row.append(cb, info, roleSel);
                if (already) row.append(element("span", "waxa-corner-tag", "已挂载"));
                body.append(row);
                checks.push({
                    cb,
                    getPayload: () => ({
                        role: roleSel.value || "bgm",
                        title: a.title || a.filename,
                        asset_id: a.asset_id,
                        path: a.path || "",
                    }),
                });
            }
        }

        const ft = element("div", "waxa-studio-modal-foot");
        const cancelBtn = element("button", "waxa-studio-btn", "取消");
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => backdrop.remove());
        const confirmBtn = element("button", "waxa-studio-btn is-primary", "确认导入");
        confirmBtn.type = "button";
        confirmBtn.addEventListener("click", async () => {
            const selected = checks
                .filter((c) => !c.cb.disabled && c.cb.checked)
                .map((c) => (c.getPayload ? c.getPayload() : c.payload));
            if (!selected.length) {
                backdrop.remove();
                return;
            }
            confirmBtn.disabled = true;
            try {
                const done = await call("/waxa/projects/cuts", {
                    json: { action: "confirm_scan", project_id: proj.id, episode_id: ep.id, items: selected },
                });
                backdrop.remove();
                flash(`已确认 ${done.imported_cuts || 0} 条成片、${done.imported_audio ?? done.imported_bgm ?? 0} 条音频`, "success");
                await reloadProject();
            } finally {
                confirmBtn.disabled = false;
            }
        });
        ft.append(cancelBtn, confirmBtn);
        modal.append(hd, body, ft);
        backdrop.append(modal);
        backdrop.addEventListener("click", (ev) => { if (ev.target === backdrop) backdrop.remove(); });
        document.body.append(backdrop);
    };

    if (!epCuts.length) {
        const cGrid = element("div", "waxa-studio-proj-grid");
        const addCutCard = element("article", "waxa-studio-proj-card waxa-studio-add-card");
        const addInner = element("div", "waxa-studio-add-card-inner");
        addInner.append(
            element("span", "waxa-studio-add-plus", "+"),
            element("span", "waxa-studio-add-text", "导入成片"),
        );
        addCutCard.append(addInner);
        addCutCard.addEventListener("click", () => pickAndImportCut());
        cGrid.append(addCutCard);
        cutSec.append(cGrid);
    } else {
        const cGrid = element("div", "waxa-studio-proj-grid");
        for (const cut of epCuts) {
            const cCard = element("article", "waxa-studio-proj-card");
            const cover = element("div", "waxa-studio-proj-cover waxa-corner-host");
            const rawThumb = mediaThumbUrl(cut.media);
            const thumb = rawThumb ? rawThumb.replace(/([?&])w=\d+/, "$1w=960") : "";
            if (thumb) {
                const img = document.createElement("img");
                img.src = thumb;
                img.alt = cut.title || "成片";
                img.loading = "lazy";
                cover.append(img);
            } else {
                cover.append(element("div", "waxa-studio-proj-placeholder", "🎬 成片"));
            }
            const moreBtn = element("button", "waxa-corner-tr waxa-corner-icon", "⋯");
            moreBtn.type = "button";
            moreBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                const items = [];
                if (cut.media?.url) {
                    items.push({
                        text: "下载成片",
                        onClick: () => {
                            const a = document.createElement("a");
                            a.href = cut.media.url;
                            a.download = cut.media.name || `${cut.title || "cut"}.mp4`;
                            document.body.append(a);
                            a.click();
                            a.remove();
                        },
                    });
                }
                items.push({
                    text: "删除成片记录",
                    danger: true,
                    onClick: async () => {
                        const ok = await openConfirmModal({
                            title: "删除成片",
                            message: `确认删除「${cut.title}」的成片记录？（不删除磁盘文件）`,
                            confirmLabel: "删除",
                            danger: true,
                        });
                        if (!ok) return;
                        await call("/waxa/projects/cuts", { json: { action: "delete", project_id: proj.id, cut_id: cut.id } });
                        await reloadProject();
                    },
                });
                openCornerMenu(moreBtn, items);
            });
            const bl = element("div", "waxa-corner-bl");
            const cutVers = cut.versions || [];
            if (cutVers.length > 1) bl.append(element("span", "waxa-corner-tag", `v${cutVers.length}`));
            if (cut.duration_sec) bl.append(element("span", "waxa-corner-tag", `${Number(cut.duration_sec).toFixed(1)}s`));
            if (cut.media?.url) {
                const playBadge = element("button", "waxa-corner-br waxa-corner-action", "▶ 播放");
                playBadge.type = "button";
                playBadge.addEventListener("click", (e) => {
                    e.stopPropagation();
                    openCutPlayerModal(cut);
                });
                cover.append(playBadge);
            }
            cover.append(moreBtn, bl);
            cover.addEventListener("click", (e) => {
                if (!e.target.closest("button")) openCutPlayerModal(cut);
            });

            const bottom = element("div", "waxa-ep-card-bottom");
            const info = element("div", "waxa-ep-card-info");
            info.append(element("div", "waxa-studio-proj-title", cut.title || "成片"));
            if (cutVers.length > 1) {
                const verBar = element("div", "waxa-cut-ver-bar");
                for (const cv of cutVers) {
                    const isAct = cv.asset_id === cut.output_asset_id;
                    const vBtn = element(
                        "button",
                        `waxa-cut-ver-pill${isAct ? " is-active" : ""}`,
                        cv.label || `v${cv.version || 1}`,
                    );
                    vBtn.type = "button";
                    vBtn.title = cv.filename || "";
                    vBtn.addEventListener("click", async (ev) => {
                        ev.stopPropagation();
                        if (isAct) return;
                        await call("/waxa/projects/cuts", {
                            json: {
                                action: "set_active_version",
                                project_id: proj.id,
                                cut_id: cut.id,
                                asset_id: cv.asset_id,
                            },
                        });
                        flash(`已切换成片版本：${cv.label || `v${cv.version}`}`, "success");
                        await reloadProject();
                    });
                    verBar.append(vBtn);
                }
                info.append(verBar);
            }
            bottom.append(info);
            cCard.append(cover, bottom);
            cGrid.append(cCard);
        }
        cutSec.append(cGrid);
    }
    wrap.append(cutSec);

    // 2. 本集资产（单集独享设定资产 + 整集 BGM / 台词 / 音效）
    const epAssetSec = element("section", "waxa-studio-home-section");
    const epAssetHead = element("div", "waxa-studio-home-head");
    const epAssetLeft = element("div", "waxa-studio-home-head-left");
    epAssetLeft.append(
        element("h3", "waxa-studio-home-title", "本集资产"),
        element("span", "waxa-studio-home-sub", `${epAssets.length} 项设定 · ${epAudioCues.length} 条音频（仅当前单集可用）`),
    );
    const epAssetBtns = element("div");
    epAssetBtns.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;align-items:center;";
    const addEpAssetBtn = element("button", "waxa-studio-btn is-accent-outline", "＋ 新建本集资产");
    addEpAssetBtn.type = "button";
    addEpAssetBtn.addEventListener("click", () => openCreateStudioAssetModal(proj, "", ep.id));
    const addEpAudioBtn = element("button", "waxa-studio-btn is-subtle", "＋ 挂载音频");
    addEpAudioBtn.type = "button";
    addEpAudioBtn.addEventListener("click", () => {
        openAudioCueModal(proj, ep, {
            scopeType: "episode",
            scopeKey: ep.id,
            scopeTitle: `${ep.code} · 本集音频`,
        });
    });
    epAssetBtns.append(addEpAssetBtn, addEpAudioBtn);
    epAssetHead.append(epAssetLeft, epAssetBtns);
    epAssetSec.append(epAssetHead);

    if (!epAssets.length && !epAudioCues.length) {
        epAssetSec.append(element("div", "waxa-studio-empty-box", "暂无本集专属资产与音频。此处添加的角色/道具/BGM/音效/台词仅对当前单集有效，不会混入全局项目资产。"));
    } else {
        if (epAssets.length) {
            const aGrid = element("div", "waxa-studio-proj-grid");
            for (const item of epAssets) {
                const card = element("article", "waxa-studio-proj-card");
                const cover = element("div", "waxa-studio-proj-cover waxa-corner-host");
                const thumb = mediaThumbUrl(item.media);
                if (thumb) {
                    const img = document.createElement("img");
                    img.src = thumb;
                    img.alt = item.name || "";
                    img.loading = "lazy";
                    cover.append(img);
                } else {
                    cover.append(element("div", "waxa-studio-proj-placeholder", studioTypeLabel(item.type)));
                }
                const buildEpMenuItems = () => [
                    { text: "查看详情", onClick: () => openStudioAssetDetailModal(proj, item) },
                    {
                        text: "移动到...",
                        onClick: () => void openTransferStudioAssetModal({
                            mode: "move",
                            proj,
                            item,
                            call,
                            element,
                            flash,
                            reloadProject,
                        }),
                    },
                    {
                        text: "复制到...",
                        onClick: () => void openTransferStudioAssetModal({
                            mode: "copy",
                            proj,
                            item,
                            call,
                            element,
                            flash,
                            reloadProject,
                        }),
                    },
                    {
                        text: T.remove,
                        danger: true,
                        onClick: async () => {
                            const ok = await openConfirmModal({
                                title: "移除本集资产",
                                message: `确认从本集移除「${item.name}」？（原始媒体文件保留）`,
                                confirmLabel: T.remove,
                                danger: true,
                            });
                            if (!ok) return;
                            await call("/waxa/projects/assets", {
                                json: { action: "delete", project_id: proj.id, studio_asset_id: item.id },
                            });
                            await reloadProject();
                        },
                    },
                ];
                const moreBtn = element("button", "waxa-corner-tr waxa-corner-more", "⋯");
                moreBtn.type = "button";
                moreBtn.title = "更多操作";
                moreBtn.addEventListener("click", (e) => {
                    e.stopPropagation();
                    openCornerMenu(moreBtn, buildEpMenuItems());
                });
                card.addEventListener("contextmenu", (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    openCornerMenu(e, buildEpMenuItems());
                });
                const bl = element("div", "waxa-corner-bl");
                bl.append(element("span", "waxa-corner-tag", studioTypeLabel(item.type)));
                if ((item.versions || []).length > 1) {
                    bl.append(element("span", "waxa-corner-tag", `v${item.versions.length}`));
                }
                cover.append(moreBtn, bl);
                cover.addEventListener("click", (e) => {
                    if (!e.target.closest("button")) openStudioAssetDetailModal(proj, item);
                });
                const bottom = element("div", "waxa-ep-card-bottom");
                const info = element("div", "waxa-ep-card-info");
                info.append(element("div", "waxa-studio-proj-title", item.name || "未命名"));
                if (item.summary) info.append(element("div", "waxa-ep-card-desc", item.summary));
                bottom.append(info);
                bottom.addEventListener("click", () => openStudioAssetDetailModal(proj, item));
                card.append(cover, bottom);
                aGrid.append(card);
            }
            epAssetSec.append(aGrid);
        }
        if (epAudioCues.length) {
            const audioList = element("div", "waxa-ep-pub-list");
            for (const cue of epAudioCues) {
                const row = element("div", "waxa-ep-pub-row");
                const left = element("div", "");
                left.append(
                    element("div", "waxa-studio-proj-title", `${AUDIO_ROLE_LABELS[cue.role] || cue.role} · ${cue.title || "未命名音频"}`),
                    element("div", "waxa-studio-hint", cue.media?.name || cue.notes || `音量 ${Math.round((cue.volume ?? 1) * 100)}%`),
                );
                const right = element("div");
                right.style.cssText = "display:flex;gap:8px;align-items:center;";
                if (cue.media?.url) {
                    const aud = document.createElement("audio");
                    aud.controls = true;
                    aud.preload = "none";
                    aud.src = cue.media.url;
                    aud.style.height = "30px";
                    right.append(aud);
                }
                const delCue = element("button", "waxa-studio-btn is-danger", "移除");
                delCue.type = "button";
                delCue.addEventListener("click", async () => {
                    await call("/waxa/projects/audio_cues", {
                        json: { action: "delete", project_id: proj.id, cue_id: cue.id },
                    });
                    await reloadProject();
                });
                right.append(delCue);
                row.append(left, right);
                audioList.append(row);
            }
            epAssetSec.append(audioList);
        }
    }
    wrap.append(epAssetSec);

    // 3. 平台发布与数据统计
    const statSec = element("section", "waxa-studio-home-section");
    const statHead = element("div", "waxa-studio-home-head");
    statHead.append(element("h3", "waxa-studio-home-title", "平台发布与数据统计"));
    const addPubBtn = element("button", "waxa-studio-btn is-accent-outline", "＋ 添加发布记录");
    addPubBtn.type = "button";

    const openPubModal = (existing = null) => {
        const backdrop = element("div", "waxa-studio-modal-back");
        const modal = element("div", "waxa-studio-modal");
        modal.style.maxWidth = "520px";
        const hd = element("div", "waxa-studio-modal-head");
        hd.append(element("h3", "", existing ? `更新数据 · ${existing.platform}` : "添加发布平台记录"));
        const closeX = element("button", "waxa-studio-btn", "×");
        closeX.type = "button";
        closeX.addEventListener("click", () => backdrop.remove());
        hd.append(closeX);

        const body = element("div", "waxa-studio-modal-body");
        body.style.cssText = "display:flex;flex-direction:column;gap:10px;";
        const platSel = element("select", "waxa-studio-select");
        for (const pName of ["Bilibili", "抖音", "小红书", "YouTube", "微信视频号", "快手", "其他"]) {
            const opt = element("option", "", pName);
            opt.value = pName;
            platSel.append(opt);
        }
        platSel.value = existing?.platform || "Bilibili";
        const urlInp = element("input", "waxa-studio-input");
        urlInp.placeholder = "作品链接 https://...";
        urlInp.value = existing?.url || "";
        const numGrid = element("div", "");
        numGrid.style.cssText = "display:grid;grid-template-columns:1fr 1fr;gap:8px;";
        const mkNum = (lbl, val) => {
            const f = element("div", "waxa-studio-field");
            const inp = element("input", "waxa-studio-input");
            inp.type = "number";
            inp.min = "0";
            inp.value = String(val || 0);
            f.append(element("label", "", lbl), inp);
            numGrid.append(f);
            return inp;
        };
        const viewInp = mkNum("播放量", existing?.views);
        const likeInp = mkNum("点赞数", existing?.likes);
        const commInp = mkNum("评论数", existing?.comments);
        const favInp = mkNum("收藏数", existing?.favorites);
        const fPlat = element("div", "waxa-studio-field");
        fPlat.append(element("label", "", "平台"), platSel);
        const fUrl = element("div", "waxa-studio-field");
        fUrl.append(element("label", "", "作品链接"), urlInp);
        body.append(fPlat, fUrl, numGrid);

        const ft = element("div", "waxa-studio-modal-foot");
        const cancelBtn = element("button", "waxa-studio-btn", "取消");
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => backdrop.remove());
        const okBtn = element("button", "waxa-studio-btn is-primary", "保存");
        okBtn.type = "button";
        okBtn.addEventListener("click", async () => {
            await call("/waxa/projects/episodes", {
                json: {
                    action: "save_publication",
                    project_id: proj.id,
                    episode_id: ep.id,
                    pub_id: existing?.id || "",
                    platform: platSel.value,
                    url: urlInp.value.trim(),
                    status: urlInp.value.trim() ? "published" : "draft",
                    views: Number(viewInp.value || 0),
                    likes: Number(likeInp.value || 0),
                    comments: Number(commInp.value || 0),
                    favorites: Number(favInp.value || 0),
                },
            });
            backdrop.remove();
            flash("已保存平台统计数据", "success");
            await reloadProject();
        });
        ft.append(cancelBtn, okBtn);
        modal.append(hd, body, ft);
        backdrop.append(modal);
        backdrop.addEventListener("click", (ev) => { if (ev.target === backdrop) backdrop.remove(); });
        document.body.append(backdrop);
    };

    addPubBtn.addEventListener("click", () => openPubModal(null));
    statHead.append(addPubBtn);
    statSec.append(statHead);

    const pubs = ep.publications || [];
    if (!pubs.length) {
        statSec.append(element("div", "waxa-studio-empty-box", "暂无发布平台记录。发布后可点击「＋ 添加发布记录」登记作品链接与播放/点赞/评论/收藏数据。"));
    } else {
        const pubList = element("div", "waxa-ep-pub-list");
        for (const pub of pubs) {
            const row = element("div", "waxa-ep-pub-row");
            const left = element("div", "");
            left.append(
                element("div", "waxa-studio-proj-title", pub.platform || "平台"),
                element(
                    "div",
                    "waxa-studio-hint",
                    `播放 ${pub.views || 0} · 点赞 ${pub.likes || 0} · 评论 ${pub.comments || 0} · 收藏 ${pub.favorites || 0}`,
                ),
            );
            const right = element("div");
            right.style.cssText = "display:flex;gap:8px;align-items:center;";
            const safePubUrl = safeExternalHttpUrl(pub.url);
            if (safePubUrl) {
                const openLink = element("a", "waxa-studio-btn is-subtle", "查看");
                openLink.href = safePubUrl;
                openLink.target = "_blank";
                openLink.rel = "noopener noreferrer";
                right.append(openLink);
            }
            const updBtn = element("button", "waxa-studio-btn is-subtle", "更新数据");
            updBtn.type = "button";
            updBtn.addEventListener("click", () => openPubModal(pub));
            const delBtn = element("button", "waxa-studio-btn is-danger", "删除");
            delBtn.type = "button";
            delBtn.addEventListener("click", async () => {
                await call("/waxa/projects/episodes", {
                    json: { action: "delete_publication", project_id: proj.id, pub_id: pub.id },
                });
                await reloadProject();
            });
            right.append(updBtn, delBtn);
            row.append(left, right);
            pubList.append(row);
        }
        statSec.append(pubList);
    }
    wrap.append(statSec);

    host.append(wrap);
}

    return { paintEpisodeHome };
}
