// Waxa Studio — Studio Assets (Character / Scene / Prop), Masonry Layout, Corner Menu & Episodes Overview.

import { openAssetChoiceModal, openConfirmModal, openPromptModal } from "../studio_dialogs.js";
import { mediaKindShortCode, mediaThumbUrl } from "./project_utils.js";
import { openScopeBindingsModal } from "./tools_page.js";
import { sendAssetWorkflowToComfyUI } from "./workflow_bridge.js";

// Row-major masonry matching the asset manager view: each tile drops into the
// shortest column, so visual order stays left-to-right then top-to-bottom.
const STUDIO_ASSET_MASONRY_MIN = 220;
const STUDIO_ASSET_MASONRY_MIN_PHONE = 148;
const STUDIO_ASSET_MASONRY_PHONE_WIDTH = 560;
const STUDIO_ASSET_MASONRY_GAP = 12;

let _studioAssetMasonryGrid = null;
let _studioAssetMasonryObserver = null;
let _studioAssetMasonryWidth = 0;

function layoutStudioAssetMasonry(grid) {
    if (!grid || !grid.isConnected) return;
    const tiles = [...grid.children];
    if (!tiles.length) {
        grid.style.height = "";
        return;
    }
    const width = grid.clientWidth;
    if (!width) return;
    const minColumn =
        width <= STUDIO_ASSET_MASONRY_PHONE_WIDTH
            ? STUDIO_ASSET_MASONRY_MIN_PHONE
            : STUDIO_ASSET_MASONRY_MIN;
    const columns = Math.max(
        1,
        Math.floor((width + STUDIO_ASSET_MASONRY_GAP) / (minColumn + STUDIO_ASSET_MASONRY_GAP)),
    );
    const columnWidth = (width - STUDIO_ASSET_MASONRY_GAP * (columns - 1)) / columns;
    for (const tile of tiles) {
        tile.style.width = `${columnWidth}px`;
    }
    const heights = new Array(columns).fill(0);
    for (const tile of tiles) {
        const height = tile.offsetHeight;
        let column = 0;
        for (let i = 1; i < columns; i += 1) {
            if (heights[i] < heights[column] - 0.5) column = i;
        }
        tile.style.transform = `translate(${column * (columnWidth + STUDIO_ASSET_MASONRY_GAP)}px, ${
            heights[column]
        }px)`;
        heights[column] += height + STUDIO_ASSET_MASONRY_GAP;
    }
    grid.style.height = `${Math.max(...heights) - STUDIO_ASSET_MASONRY_GAP}px`;
}

function scheduleStudioAssetMasonry(grid) {
    const target = grid || _studioAssetMasonryGrid;
    if (!target || !target.isConnected || target._masonryFrame) return;
    target._masonryFrame = requestAnimationFrame(() => {
        target._masonryFrame = 0;
        if (target.isConnected) layoutStudioAssetMasonry(target);
    });
}

function observeStudioAssetMasonryGrid(grid, host) {
    if (_studioAssetMasonryObserver) _studioAssetMasonryObserver.disconnect();
    _studioAssetMasonryGrid = grid;
    if (!grid) return;
    if (typeof ResizeObserver !== "undefined" && host) {
        if (!_studioAssetMasonryObserver) {
            _studioAssetMasonryObserver = new ResizeObserver(() => {
                const width = _studioAssetMasonryGrid?.clientWidth || 0;
                if (width && width !== _studioAssetMasonryWidth) {
                    _studioAssetMasonryWidth = width;
                    scheduleStudioAssetMasonry(_studioAssetMasonryGrid);
                }
            });
        }
        _studioAssetMasonryWidth = grid.clientWidth || 0;
        _studioAssetMasonryObserver.observe(host);
    }
    scheduleStudioAssetMasonry(grid);
}

function openStudioMontageModal({ ids, element, call, flash }) {
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.style.maxWidth = "440px";
    const hd = element("div", "waxa-studio-modal-head");
    hd.append(element("h3", "", `拼图合成（${ids.length} 张）`));
    const closeX = element("button", "waxa-studio-btn", "×");
    closeX.type = "button";
    closeX.addEventListener("click", () => backdrop.remove());
    hd.append(closeX);

    const body = element("div", "waxa-studio-modal-body");
    body.style.cssText = "display:flex;flex-direction:column;gap:10px;";
    const modeSel = element("select", "waxa-studio-select");
    for (const [v, l] of [["auto", "自动网格"], ["row", "横向单行"], ["column", "纵向单列"]]) {
        const o = element("option", "", l);
        o.value = v;
        modeSel.append(o);
    }
    const gapSel = element("select", "waxa-studio-select");
    for (const [v, l] of [["0", "0 px（无间距）"], ["8", "8 px"], ["16", "16 px"], ["24", "24 px"]]) {
        const o = element("option", "", l);
        o.value = v;
        gapSel.append(o);
    }
    gapSel.value = "8";
    const fitSel = element("select", "waxa-studio-select");
    for (const [v, l] of [["contain", "完整留白（Contain）"], ["cover", "裁切铺满（Cover）"]]) {
        const o = element("option", "", l);
        o.value = v;
        fitSel.append(o);
    }
    const titleInp = element("input", "waxa-studio-input");
    titleInp.placeholder = "可选主标题";

    const mkField = (lbl, el) => {
        const f = element("div", "waxa-studio-field");
        f.append(element("label", "", lbl), el);
        return f;
    };
    body.append(
        mkField("排版方式", modeSel),
        mkField("间距", gapSel),
        mkField("缩放方式", fitSel),
        mkField("标题（可选）", titleInp),
        element("div", "waxa-studio-hint", "生成后的拼图会自动保存到输出目录并入库，可在资产库查看或追加到项目。"),
    );

    const ft = element("div", "waxa-studio-modal-foot");
    const cancelBtn = element("button", "waxa-studio-btn", "取消");
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", () => backdrop.remove());
    const okBtn = element("button", "waxa-studio-btn is-primary", "生成拼图");
    okBtn.type = "button";
    okBtn.addEventListener("click", async () => {
        okBtn.disabled = true;
        okBtn.textContent = "生成中…";
        try {
            const res = await call("/waxa/montage", {
                json: {
                    ids,
                    layout: { mode: modeSel.value },
                    gap: Number(gapSel.value),
                    fit: fitSel.value,
                    main_title: titleInp.value.trim(),
                    titles: Boolean(titleInp.value.trim()),
                },
            });
            backdrop.remove();
            flash(`已生成拼图（${res?.count || ids.length} 张），已自动入库`, "success");
        } catch (err) {
            flash(err?.message || "拼图生成失败", "error");
            okBtn.disabled = false;
            okBtn.textContent = "生成拼图";
        }
    });
    ft.append(cancelBtn, okBtn);
    modal.append(hd, body, ft);
    backdrop.append(modal);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);
}

function openStudioStitchModal({ ids, proj, episodeId = "", element, call, flash, reloadProject }) {
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.style.maxWidth = "440px";
    const hd = element("div", "waxa-studio-modal-head");
    hd.append(element("h3", "", `拼接视频（${ids.length} 段）`));
    const closeX = element("button", "waxa-studio-btn", "×");
    closeX.type = "button";
    closeX.addEventListener("click", () => backdrop.remove());
    hd.append(closeX);

    const body = element("div", "waxa-studio-modal-body");
    body.style.cssText = "display:flex;flex-direction:column;gap:10px;";
    const heightSel = element("select", "waxa-studio-select");
    for (const [v, l] of [["0", "保持源分辨率"], ["1080", "1080p"], ["720", "720p"], ["480", "480p"]]) {
        const o = element("option", "", l);
        o.value = v;
        heightSel.append(o);
    }
    const fpsSel = element("select", "waxa-studio-select");
    for (const [v, l] of [["0", "自动帧率"], ["24", "24 fps"], ["25", "25 fps"], ["30", "30 fps"]]) {
        const o = element("option", "", l);
        o.value = v;
        fpsSel.append(o);
    }
    const audioLbl = element("label");
    audioLbl.style.cssText = "display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;";
    const audioCb = document.createElement("input");
    audioCb.type = "checkbox";
    audioCb.checked = true;
    audioLbl.append(audioCb, document.createTextNode("保留并拼接音轨"));

    const statusEl = element("div", "waxa-studio-hint", "将按当前选中顺序拼接视频并保存至输出目录。");
    const mkField = (lbl, el) => {
        const f = element("div", "waxa-studio-field");
        f.append(element("label", "", lbl), el);
        return f;
    };
    body.append(mkField("输出高度", heightSel), mkField("目标帧率", fpsSel), audioLbl, statusEl);

    const ft = element("div", "waxa-studio-modal-foot");
    const cancelBtn = element("button", "waxa-studio-btn", "取消");
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", () => backdrop.remove());
    const okBtn = element("button", "waxa-studio-btn is-primary", "开始拼接");
    okBtn.type = "button";
    okBtn.addEventListener("click", async () => {
        okBtn.disabled = true;
        okBtn.textContent = "拼接中…";
        try {
            const started = await call("/waxa/video/stitch", {
                json: {
                    clips: ids.map((id) => ({ id })),
                    height: Number(heightSel.value),
                    fps: Number(fpsSel.value),
                    audio: audioCb.checked,
                    project_id: episodeId ? proj.id : "",
                    episode_id: episodeId || "",
                },
            });
            const job = started?.job;
            if (!job) throw new Error("未返回拼接任务编号");
            const poll = async () => {
                if (!backdrop.isConnected) return;
                const data = await call(`/waxa/video/progress?job=${encodeURIComponent(job)}`);
                if (data?.state === "done") {
                    backdrop.remove();
                    flash("视频拼接完成，已保存并入库", "success");
                    if (episodeId) await reloadProject();
                    return;
                }
                if (data?.state === "error") {
                    throw new Error(data?.message || "拼接失败");
                }
                statusEl.textContent = `拼接进度：${data?.percent || 0}%`;
                window.setTimeout(() => void poll().catch((e) => {
                    flash(e?.message || "拼接失败", "error");
                    okBtn.disabled = false;
                    okBtn.textContent = "开始拼接";
                }), 700);
            };
            window.setTimeout(() => void poll().catch((e) => {
                flash(e?.message || "拼接失败", "error");
                okBtn.disabled = false;
                okBtn.textContent = "开始拼接";
            }), 500);
        } catch (err) {
            flash(err?.message || "拼接启动失败", "error");
            okBtn.disabled = false;
            okBtn.textContent = "开始拼接";
        }
    });
    ft.append(cancelBtn, okBtn);
    modal.append(hd, body, ft);
    backdrop.append(modal);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);
}

export function mountStudioAssetsSection({
    proj,
    assets,
    container,
    emptyMessage = "暂无该分类的资产，点击右上角「＋ 新建」添加。",
    filterKey = "studioAssetFilter",
    STUDIO_ASSET_TYPES,
    T,
    call,
    element,
    flash,
    openAssetPicker,
    openCornerMenu,
    openStudioAssetDetailModal,
    reloadProject,
    state,
    studioTypeLabel,
}) {
    let assetFilterType = state[filterKey] || "all";
    let assetMultiMode = false;
    const selectedStudioAssetIds = new Set();
    let assetAnchorId = null;

    const filterBar = element("div", "waxa-studio-filter-bar");
    const assetBodyHost = element("div");
    container.append(filterBar, assetBodyHost);

    const renderBody = () => {
        filterBar.replaceChildren();
        assetBodyHost.replaceChildren();
        if (_studioAssetMasonryObserver) _studioAssetMasonryObserver.disconnect();
        _studioAssetMasonryGrid = null;
        _studioAssetMasonryWidth = 0;

        const allAssets = Array.isArray(assets) ? assets : [];
        const childrenByParent = new Map();
        for (const a of allAssets) {
            if (a.parent_id) {
                if (!childrenByParent.has(a.parent_id)) childrenByParent.set(a.parent_id, []);
                childrenByParent.get(a.parent_id).push(a);
            }
        }
        const topAssets = allAssets.filter((a) => !a.parent_id);
        const filterOpts = [["all", `全部 (${topAssets.length})`]];
        const typeOfAsset = (a) => (a?.type === "style" ? "style_ref" : (a?.type || ""));
        for (const [k, lbl] of STUDIO_ASSET_TYPES) {
            const cnt = topAssets.filter((a) => typeOfAsset(a) === k).length;
            if (cnt > 0 || assetFilterType === k) {
                filterOpts.push([k, `${lbl} (${cnt})`]);
            }
        }
        for (const [k, lbl] of filterOpts) {
            const pill = element("button", `waxa-studio-btn${assetFilterType === k ? " is-primary" : ""}`, lbl);
            pill.type = "button";
            pill.style.padding = "4px 10px";
            pill.style.fontSize = "12px";
            pill.addEventListener("click", () => {
                assetFilterType = k;
                state[filterKey] = k;
                renderBody();
            });
            filterBar.append(pill);
        }

        const list =
            assetFilterType === "all"
                ? topAssets
                : topAssets.filter((a) => typeOfAsset(a) === assetFilterType);

        if (assetMultiMode || selectedStudioAssetIds.size > 0) {
            const bulkBar = element("div");
            bulkBar.style.cssText = "display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:8px 10px;border-radius:8px;background:var(--waxa-prj-card, #ffffff);border:1px solid var(--waxa-prj-line);margin-bottom:10px;";
            const countLabel = element(
                "span",
                "waxa-studio-label js-asset-sel-count",
                selectedStudioAssetIds.size
                    ? `已选中：${selectedStudioAssetIds.size}`
                    : "拖动框选，Shift 增集 · Ctrl 交集 · Alt 新建集",
            );

            const selectAllBtn = element("button", "waxa-studio-btn", "全选");
            selectAllBtn.type = "button";
            selectAllBtn.dataset.bulk = "all";
            selectAllBtn.addEventListener("click", () => {
                assetMultiMode = true;
                for (const a of list) selectedStudioAssetIds.add(a.id);
                assetAnchorId = list.length ? list[list.length - 1].id : assetAnchorId;
                paintAssetSelection();
            });
            const clearSelBtn = element("button", "waxa-studio-btn", "取消选择");
            clearSelBtn.type = "button";
            clearSelBtn.dataset.bulk = "clear";
            clearSelBtn.disabled = selectedStudioAssetIds.size === 0;
            clearSelBtn.addEventListener("click", () => {
                selectedStudioAssetIds.clear();
                assetAnchorId = null;
                assetMultiMode = false;
                renderBody();
            });

            const collectComfyAssetIds = () => {
                const seen = new Set();
                for (const sid of selectedStudioAssetIds) {
                    const item = allAssets.find((a) => a.id === sid);
                    if (!item) continue;
                    if (item.active_asset_id) seen.add(item.active_asset_id);
                    if (item.media?.asset_id) seen.add(item.media.asset_id);
                    for (const v of item.versions || []) {
                        if (v?.asset_id) seen.add(v.asset_id);
                    }
                    for (const lv of item.library_versions || []) {
                        if (lv?.asset_id) seen.add(lv.asset_id);
                    }
                }
                return [...seen];
            };

            const rateSel = element("select", "waxa-studio-select");
            rateSel.style.width = "auto";
            for (const [val, lbl] of [
                ["5", "★5 评分"],
                ["4", "★4 评分"],
                ["3", "★3 评分"],
                ["2", "★2 评分"],
                ["1", "★1 评分"],
                ["0", "清除评分"],
            ]) {
                const opt = element("option", "", lbl);
                opt.value = val;
                rateSel.append(opt);
            }
            const applyRateBtn = element("button", "waxa-studio-btn", "应用评分");
            applyRateBtn.type = "button";
            applyRateBtn.dataset.bulk = "rate";
            applyRateBtn.disabled = selectedStudioAssetIds.size === 0;
            applyRateBtn.addEventListener("click", async () => {
                const ids = collectComfyAssetIds();
                if (!ids.length) {
                    flash("所选资产暂无关联媒体文件", "error");
                    return;
                }
                await call("/waxa/assets/batch", {
                    json: { action: "rate", ids, value: Number(rateSel.value) },
                });
                flash("已批量更新评分", "success");
                await reloadProject();
            });

            const bulkTagBtn = element("button", "waxa-studio-btn", "批量加标签");
            bulkTagBtn.type = "button";
            bulkTagBtn.dataset.bulk = "tag";
            bulkTagBtn.disabled = selectedStudioAssetIds.size === 0;
            bulkTagBtn.addEventListener("click", async () => {
                const ids = collectComfyAssetIds();
                if (!ids.length) {
                    flash("所选资产暂无关联媒体文件", "error");
                    return;
                }
                const raw = await openPromptModal({
                    title: "批量添加标签",
                    label: "标签（多个用逗号分隔）",
                    defaultValue: "",
                });
                if (!raw) return;
                const tags = raw.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
                if (!tags.length) return;
                await call("/waxa/assets/batch", {
                    json: { action: "tag_add", ids, tags },
                });
                flash(`已为 ${ids.length} 个媒体添加标签`, "success");
                await reloadProject();
            });

            const selectedStudioItems = () =>
                allAssets.filter((a) => selectedStudioAssetIds.has(a.id));

            const collectMediaIdsByKind = (kindFilter = "") => {
                const seen = new Set();
                for (const item of selectedStudioItems()) {
                    const aid = item.active_asset_id || item.media?.asset_id || "";
                    const kind = String(item.media?.kind || "").toLowerCase();
                    if (aid && (!kindFilter || kind === kindFilter)) seen.add(aid);
                }
                return [...seen];
            };

            const editMenuBtn = element("button", "waxa-studio-btn", "编辑 ▾");
            editMenuBtn.type = "button";
            editMenuBtn.dataset.bulk = "edit";
            editMenuBtn.disabled = selectedStudioAssetIds.size < 2;
            editMenuBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                if (selectedStudioAssetIds.size < 2) return;
                openCornerMenu(editMenuBtn, [
                    {
                        text: "拼图（多图合成）",
                        onClick: () => {
                            const imgIds = collectMediaIdsByKind("image");
                            if (imgIds.length < 2) {
                                flash("至少需要选中 2 张图片才能拼图", "error");
                                return;
                            }
                            openStudioMontageModal({ ids: imgIds, element, call, flash });
                        },
                    },
                    {
                        text: "拼接视频",
                        onClick: () => {
                            const vidIds = collectMediaIdsByKind("video");
                            if (vidIds.length < 2) {
                                flash("至少需要选中 2 段视频才能拼接", "error");
                                return;
                            }
                            const firstEpId = selectedStudioItems().find((it) => it.episode_id)?.episode_id || "";
                            openStudioStitchModal({
                                ids: vidIds,
                                proj,
                                episodeId: firstEpId,
                                element,
                                call,
                                flash,
                                reloadProject,
                            });
                        },
                    },
                ]);
            });

            const versionMenuBtn = element("button", "waxa-studio-btn is-primary", "版本 ▾");
            versionMenuBtn.type = "button";
            versionMenuBtn.dataset.bulk = "version";
            versionMenuBtn.disabled = selectedStudioAssetIds.size < 2;
            versionMenuBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                const ids = [...selectedStudioAssetIds];
                if (ids.length < 2) return;
                const first = allAssets.find((a) => a.id === ids[0]);
                openCornerMenu(versionMenuBtn, [
                    {
                        text: "合并为版本集（同一资产多版本）",
                        onClick: async () => {
                            const name = await openPromptModal({
                                title: "合并为版本集",
                                label: "版本集资产名称",
                                defaultValue: first?.name || "未命名资产",
                            });
                            if (name === null) return;
                            await call("/waxa/projects/assets", {
                                json: { action: "merge", project_id: proj.id, studio_asset_ids: ids, name: name.trim() || first?.name },
                            });
                            selectedStudioAssetIds.clear();
                            assetMultiMode = false;
                            flash("已合并为版本集", "success");
                            await reloadProject();
                        },
                    },
                    {
                        text: "合并为资产集（同主体多状态/物品）",
                        onClick: async () => {
                            await call("/waxa/projects/assets", {
                                json: { action: "group", project_id: proj.id, studio_asset_ids: ids },
                            });
                            selectedStudioAssetIds.clear();
                            assetMultiMode = false;
                            flash(`已将 ${ids.length - 1} 个附属资产归入「${first?.name || "主资产"}」资产集`, "success");
                            await reloadProject();
                        },
                    },
                ]);
            });

            const projectMenuBtn = element("button", "waxa-studio-btn", "项目 ▾");
            projectMenuBtn.type = "button";
            projectMenuBtn.dataset.bulk = "project";
            projectMenuBtn.disabled = selectedStudioAssetIds.size === 0;
            projectMenuBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                const items = selectedStudioItems();
                if (!items.length) return;
                openCornerMenu(projectMenuBtn, [
                    {
                        text: "批量移动到...",
                        onClick: () => void openTransferStudioAssetModal({
                            mode: "move",
                            proj,
                            items,
                            call,
                            element,
                            flash,
                            reloadProject,
                            onDone: () => {
                                selectedStudioAssetIds.clear();
                                assetMultiMode = false;
                            },
                        }),
                    },
                    {
                        text: "批量复制到...",
                        onClick: () => void openTransferStudioAssetModal({
                            mode: "copy",
                            proj,
                            items,
                            call,
                            element,
                            flash,
                            reloadProject,
                            onDone: () => {
                                selectedStudioAssetIds.clear();
                                assetMultiMode = false;
                            },
                        }),
                    },
                    ...STUDIO_ASSET_TYPES.map(([val, lbl]) => ({
                        text: `分类设为：${lbl}`,
                        onClick: async () => {
                            await call("/waxa/projects/assets", {
                                json: { action: "bulk_type", project_id: proj.id, studio_asset_ids: [...selectedStudioAssetIds], type: val },
                            });
                            selectedStudioAssetIds.clear();
                            assetMultiMode = false;
                            flash(`已批量更新分类为「${lbl}」`, "success");
                            await reloadProject();
                        },
                    })),
                ]);
            });

            const fileMenuBtn = element("button", "waxa-studio-btn", "文件 ▾");
            fileMenuBtn.type = "button";
            fileMenuBtn.dataset.bulk = "files";
            fileMenuBtn.disabled = selectedStudioAssetIds.size === 0;
            fileMenuBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                if (!selectedStudioAssetIds.size) return;
                openCornerMenu(fileMenuBtn, [
                    {
                        text: "载入工作流",
                        onClick: () => {
                            const target = selectedStudioItems().find((it) =>
                                (it.active_asset_id || it.media?.asset_id) &&
                                ["image", "video"].includes(String(it.media?.kind || "").toLowerCase()),
                            );
                            const aid = target?.active_asset_id || target?.media?.asset_id || "";
                            if (!aid) {
                                flash("所选资产中没有可载入工作流的图片或视频", "error");
                                return;
                            }
                            void sendAssetWorkflowToComfyUI(aid, {
                                onStatus: (msg, level) => flash(msg, level === "error" ? "error" : "success"),
                            });
                        },
                    },
                    {
                        text: "打包下载",
                        onClick: () => {
                            const ids = collectComfyAssetIds();
                            if (!ids.length) {
                                flash("所选资产暂无关联媒体文件", "error");
                                return;
                            }
                            const a = document.createElement("a");
                            a.href = `/waxa/assets/download?ids=${encodeURIComponent(ids.join(","))}`;
                            a.download = "";
                            document.body.append(a);
                            a.click();
                            a.remove();
                        },
                    },
                    {
                        text: "批量移除",
                        danger: true,
                        onClick: async () => {
                            const ok = await openConfirmModal({
                                title: "批量移除资产",
                                message: `确认从当前列表移除选中的 ${selectedStudioAssetIds.size} 个资产？`,
                                confirmLabel: "移除",
                                danger: true,
                            });
                            if (!ok) return;
                            await call("/waxa/projects/assets", {
                                json: { action: "bulk_delete", project_id: proj.id, studio_asset_ids: [...selectedStudioAssetIds] },
                            });
                            selectedStudioAssetIds.clear();
                            assetMultiMode = false;
                            await reloadProject();
                        },
                    },
                ]);
            });

            bulkBar.append(
                countLabel,
                selectAllBtn,
                clearSelBtn,
                rateSel,
                applyRateBtn,
                bulkTagBtn,
                editMenuBtn,
                versionMenuBtn,
                projectMenuBtn,
                fileMenuBtn,
            );
            assetBodyHost.append(bulkBar);
        }

        if (!list.length) {
            assetBodyHost.append(element("div", "waxa-studio-empty-box", emptyMessage));
            return;
        }

        const assetGrid = element("div", `waxa-studio-asset-grid${assetMultiMode ? " is-multi-mode" : ""}`);
        for (const item of list) {
            const isSel = selectedStudioAssetIds.has(item.id);
            const kids = childrenByParent.get(item.id) || [];
            const versionAssetIds = new Set();
            for (const v of item.versions || []) {
                if (v?.asset_id) versionAssetIds.add(v.asset_id);
            }
            for (const lv of item.library_versions || []) {
                if (lv?.asset_id) versionAssetIds.add(lv.asset_id);
            }
            const verCount = Math.max((item.versions || []).length, versionAssetIds.size);
            const isArchivedAsset = item.lifecycle === "archived";
            const defaultChild = item.default_child_id
                ? kids.find((k) => k.id === item.default_child_id && k.lifecycle !== "archived")
                : null;
            const coverItem = defaultChild || item;
            const coverMedia = coverItem.media || item.media;
            const card = element(
                "article",
                `waxa-studio-asset-card${isSel ? " is-selected" : ""}${isArchivedAsset ? " is-archived-card" : ""}`,
            );
            card.dataset.assetId = item.id;
            card.style.cursor = "pointer";

            const cover = element("div", "waxa-studio-asset-cover waxa-corner-host");
            const url = mediaThumbUrl(coverMedia);
            if (coverMedia?.kind === "audio" && coverMedia?.url) {
                const audioWrap = element("div");
                audioWrap.style.cssText = "width:100%;min-height:160px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;padding:34px 12px 34px;box-sizing:border-box;background:linear-gradient(135deg,#f2f2f7,#e5e7eb);";
                audioWrap.append(element("div", "waxa-studio-proj-placeholder", `🎵 ${studioTypeLabel(coverItem.type)}`));
                const aud = document.createElement("audio");
                aud.src = coverMedia.url;
                aud.controls = true;
                aud.style.cssText = "width:100%;height:30px;";
                aud.addEventListener("click", (e) => e.stopPropagation());
                audioWrap.append(aud);
                cover.append(audioWrap);
            } else if (url) {
                const img = element("img");
                img.loading = "lazy";
                img.decoding = "async";
                img.alt = item.name || "";
                img.addEventListener("load", () => scheduleStudioAssetMasonry(assetGrid));
                img.addEventListener("error", () => scheduleStudioAssetMasonry(assetGrid));
                img.src = url;
                cover.append(img);
            } else {
                const ph = element("div", "waxa-studio-proj-placeholder", studioTypeLabel(item.type));
                ph.style.minHeight = "160px";
                cover.append(ph);
            }

            const checkBtn = element("button", `waxa-studio-asset-check${isSel ? " is-on" : ""}`, isSel ? "✓" : "");
            checkBtn.type = "button";
            checkBtn.title = "选择该资产";
            checkBtn.setAttribute("aria-label", "选择该资产");
            checkBtn.setAttribute("aria-pressed", String(isSel));
            checkBtn.addEventListener("pointerdown", (e) => e.stopPropagation());
            checkBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                applyAssetClick(item, e, { fromCheckbox: true });
            });
            cover.append(checkBtn);

            const mediaAid = coverMedia?.asset_id || item.active_asset_id || "";
            const mediaUrl = coverMedia?.url || "";
            const mediaKind = String(coverMedia?.kind || "").toLowerCase();
            const buildMenuItems = () => {
                const items = [
                    { text: "查看详情", onClick: () => openStudioAssetDetailModal(proj, item) },
                    ...(mediaUrl
                        ? [{ text: "新标签页打开源文件", onClick: () => window.open(mediaUrl, "_blank", "noopener") }]
                        : []),
                ];
                if (mediaAid && ["image", "video"].includes(mediaKind)) {
                    items.push({ sep: true });
                    items.push({
                        text: "复制提示词",
                        onClick: async () => {
                            try {
                                const meta = await call(`/waxa/assets/meta?id=${encodeURIComponent(mediaAid)}`);
                                const prompt = String(meta?.prompt || "").trim();
                                if (!prompt) {
                                    flash("该资产未记录提示词", "error");
                                    return;
                                }
                                await navigator.clipboard.writeText(prompt);
                                flash("已复制提示词", "success");
                            } catch {
                                flash("复制提示词失败", "error");
                            }
                        },
                    });
                    items.push({
                        text: "载入工作流",
                        onClick: () => void sendAssetWorkflowToComfyUI(mediaAid, {
                            onStatus: (msg, level) => flash(msg, level === "error" ? "error" : "success"),
                        }),
                    });
                    if (mediaKind === "image") {
                        items.push({
                            text: "导出工作流 JSON",
                            onClick: async () => {
                                try {
                                    const meta = await call(`/waxa/assets/meta?id=${encodeURIComponent(mediaAid)}`);
                                    if (!meta?.workflow) {
                                        flash("该图像未包含工作流", "error");
                                        return;
                                    }
                                    let text = meta.workflow;
                                    try {
                                        text = JSON.stringify(JSON.parse(text), null, 2);
                                    } catch {}
                                    const blob = new Blob([text], { type: "application/json" });
                                    const a = document.createElement("a");
                                    a.href = URL.createObjectURL(blob);
                                    a.download = `${String(item.name || "workflow").replace(/\.[^.]+$/, "")}.json`;
                                    document.body.append(a);
                                    a.click();
                                    a.remove();
                                } catch {
                                    flash("导出工作流失败", "error");
                                }
                            },
                        });
                    }
                }
                items.push({ sep: true });
                if (mediaAid) {
                    items.push({
                        text: "编辑标签",
                        onClick: async () => {
                            const raw = await openPromptModal({
                                title: `为「${item.name}」添加标签`,
                                label: "标签（多个用逗号分隔）",
                                defaultValue: "",
                            });
                            if (!raw) return;
                            const tags = raw.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
                            if (!tags.length) return;
                            await call("/waxa/assets/batch", {
                                json: { action: "tag_add", ids: [mediaAid], tags },
                            });
                            flash("已更新标签", "success");
                        },
                    });
                }
                items.push({
                    text: T.addVersion,
                    onClick: () => {
                        const isAudio = ["bgm", "sfx", "dialogue", "voice_ref"].includes(item.type);
                        openAssetPicker({
                            kind: isAudio ? "audio" : "all",
                            title: `为「${item.name}」追加版本`,
                            onPick: async (asset) => {
                                await call("/waxa/projects/assets", {
                                    json: { action: "add_version", project_id: proj.id, studio_asset_id: item.id, asset_id: asset.id },
                                });
                                await reloadProject();
                            },
                        });
                    },
                });
                items.push(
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
                    { sep: true },
                    {
                        text: isArchivedAsset ? "恢复启用" : "归档（隐藏不启用）",
                        onClick: async () => {
                            await call("/waxa/projects/assets", {
                                json: {
                                    action: "update",
                                    project_id: proj.id,
                                    studio_asset_id: item.id,
                                    lifecycle: isArchivedAsset ? "active" : "archived",
                                },
                            });
                            flash(isArchivedAsset ? `已恢复「${item.name}」` : `已归档「${item.name}」`, "success");
                            await reloadProject();
                        },
                    },
                    {
                        text: T.remove,
                        danger: true,
                        onClick: async () => {
                            const ok = await openConfirmModal({
                                title: "移除资产",
                                message: `确认移除「${item.name}」？（原始媒体文件保留）`,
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
                );
                return items;
            };
            const moreBtn = element("button", "waxa-corner-tr waxa-corner-more", "⋯");
            moreBtn.type = "button";
            moreBtn.title = "更多操作";
            moreBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                openCornerMenu(moreBtn, buildMenuItems());
            });
            card.addEventListener("contextmenu", (e) => {
                e.preventDefault();
                e.stopPropagation();
                openCornerMenu(e, buildMenuItems());
            });

            const bl = element("div", "waxa-corner-bl");
            bl.append(element("span", "waxa-corner-tag", studioTypeLabel(item.type)));
            const kindCode = mediaKindShortCode(coverMedia, coverItem.type);
            if (kindCode) bl.append(element("span", "waxa-corner-tag is-mono", kindCode));
            if (verCount > 1) bl.append(element("span", "waxa-corner-tag is-mono", `v${verCount}`));
            if (kids.length) bl.append(element("span", "waxa-corner-tag is-accent", `+${kids.length}`));

            cover.append(moreBtn, bl);
            const bottom = element("div", "waxa-studio-asset-bottom");
            const titleEl = element("div", "waxa-studio-asset-title", item.name);
            titleEl.title = item.name;
            bottom.append(titleEl);
            card.append(cover, bottom);
            card.addEventListener("click", (e) => {
                applyAssetClick(item, e);
            });
            assetGrid.append(card);
        }
        assetBodyHost.append(assetGrid);
        observeStudioAssetMasonryGrid(assetGrid, assetBodyHost);

        function paintAssetSelection() {
            const grid = assetBodyHost.querySelector(".waxa-studio-asset-grid");
            if (grid) {
                for (const cardEl of grid.children) {
                    const id = cardEl.dataset.assetId;
                    if (!id) continue;
                    const on = selectedStudioAssetIds.has(id);
                    cardEl.classList.toggle("is-selected", on);
                    const chk = cardEl.querySelector(".waxa-studio-asset-check");
                    if (chk) {
                        chk.classList.toggle("is-on", on);
                        chk.textContent = on ? "✓" : "";
                        chk.setAttribute("aria-pressed", String(on));
                    }
                }
            }
            const n = selectedStudioAssetIds.size;
            const countEl = assetBodyHost.querySelector(".js-asset-sel-count");
            if (countEl) {
                countEl.textContent = n
                    ? `已选中：${n}`
                    : "拖动框选，Shift 增集 · Ctrl 交集 · Alt 新建集";
            }
            const setBtn = (name, disabled) => {
                const btn = assetBodyHost.querySelector(`[data-bulk="${name}"]`);
                if (btn) btn.disabled = disabled;
            };
            setBtn("edit", n < 2);
            setBtn("version", n < 2);
            setBtn("project", n === 0);
            setBtn("files", n === 0);
            setBtn("rate", n === 0);
            setBtn("tag", n === 0);
            setBtn("clear", n === 0);
        }

        function applyAssetClick(item, event, { fromCheckbox = false } = {}) {
            const wasMulti = assetMultiMode;
            const shift = event.shiftKey;
            const ctrl = event.ctrlKey || event.metaKey;
            const alt = event.altKey;
            if (!fromCheckbox && !wasMulti && !shift && !ctrl && !alt) {
                openStudioAssetDetailModal(proj, item);
                return;
            }
            if (!wasMulti) assetMultiMode = true;
            const idx = list.findIndex((a) => a.id === item.id);
            const anchorIdx = list.findIndex((a) => a.id === assetAnchorId);
            if (shift && anchorIdx >= 0 && idx >= 0) {
                const lo = Math.min(anchorIdx, idx);
                const hi = Math.max(anchorIdx, idx);
                for (let i = lo; i <= hi; i += 1) selectedStudioAssetIds.add(list[i].id);
            } else if (alt) {
                selectedStudioAssetIds.clear();
                selectedStudioAssetIds.add(item.id);
            } else if (ctrl) {
                if (selectedStudioAssetIds.has(item.id)) selectedStudioAssetIds.delete(item.id);
                else selectedStudioAssetIds.add(item.id);
            } else if (selectedStudioAssetIds.has(item.id)) {
                selectedStudioAssetIds.delete(item.id);
            } else {
                selectedStudioAssetIds.add(item.id);
            }
            assetAnchorId = item.id;
            if (assetMultiMode && selectedStudioAssetIds.size === 0) {
                assetMultiMode = false;
                renderBody();
                return;
            }
            if (!wasMulti) renderBody();
            else paintAssetSelection();
        }

        assetGrid.addEventListener("pointerdown", (event) => {
            if (event.pointerType && event.pointerType !== "mouse") return;
            if (event.button !== 0) return;
            if (event.target.closest("button, input, select, textarea, a, label, audio")) return;
            const startX = event.clientX;
            const startY = event.clientY;
            const base = new Set(selectedStudioAssetIds);
            const mode = event.ctrlKey || event.metaKey
                ? "intersect"
                : event.shiftKey
                    ? "add"
                    : "replace";
            let active = false;
            let band = null;
            let hitGrid = assetGrid;

            const finish = (upEvent) => {
                window.removeEventListener("pointermove", onMove, true);
                window.removeEventListener("pointerup", finish, true);
                window.removeEventListener("pointercancel", finish, true);
                band?.remove();
                if (active && upEvent?.type !== "pointercancel") {
                    const swallow = (clickEvent) => {
                        clickEvent.stopPropagation();
                        clickEvent.preventDefault();
                    };
                    window.addEventListener("click", swallow, true);
                    window.setTimeout(
                        () => window.removeEventListener("click", swallow, true),
                        120,
                    );
                }
            };

            const onMove = (moveEvent) => {
                const rect = {
                    left: Math.min(startX, moveEvent.clientX),
                    top: Math.min(startY, moveEvent.clientY),
                    right: Math.max(startX, moveEvent.clientX),
                    bottom: Math.max(startY, moveEvent.clientY),
                };
                if (!active) {
                    if (rect.right - rect.left < 5 && rect.bottom - rect.top < 5) return;
                    active = true;
                    if (!assetMultiMode) {
                        assetMultiMode = true;
                        renderBody();
                        hitGrid = assetBodyHost.querySelector(".waxa-studio-asset-grid");
                    }
                    band = element("div", "waxa-studio-marquee");
                    document.body.append(band);
                }
                band.style.left = `${rect.left}px`;
                band.style.top = `${rect.top}px`;
                band.style.width = `${rect.right - rect.left}px`;
                band.style.height = `${rect.bottom - rect.top}px`;

                const hits = new Set();
                if (hitGrid) {
                    for (const cardEl of hitGrid.children) {
                        const box = cardEl.getBoundingClientRect();
                        const overlap =
                            box.left < rect.right &&
                            box.right > rect.left &&
                            box.top < rect.bottom &&
                            box.bottom > rect.top;
                        if (overlap && cardEl.dataset.assetId) hits.add(cardEl.dataset.assetId);
                    }
                }
                let next;
                if (mode === "add") {
                    next = new Set(base);
                    for (const id of hits) next.add(id);
                } else if (mode === "intersect") {
                    next = new Set([...base].filter((id) => hits.has(id)));
                } else {
                    next = hits;
                }
                selectedStudioAssetIds.clear();
                for (const id of next) selectedStudioAssetIds.add(id);
                paintAssetSelection();
            };

            window.addEventListener("pointermove", onMove, true);
            window.addEventListener("pointerup", finish, true);
            window.addEventListener("pointercancel", finish, true);
        });

        paintAssetSelection();
    };

    renderBody();
}

export async function openTransferStudioAssetModal({ mode = "move", proj, item = null, items = null, call, element, flash, reloadProject, onDone = null }) {
    const targets = Array.isArray(items) && items.length ? items : (item ? [item] : []);
    if (!targets.length) return;
    const isMove = mode === "move";
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.style.maxWidth = "480px";
    const hd = element("div", "waxa-studio-modal-head");
    const titleText = targets.length > 1
        ? `${isMove ? "批量移动" : "批量复制"} ${targets.length} 项资产到…`
        : `${isMove ? "移动" : "复制"}「${targets[0].name || "资产"}」到…`;
    hd.append(element("h3", "", titleText));
    const closeX = element("button", "waxa-studio-btn", "×");
    closeX.type = "button";
    closeX.addEventListener("click", () => backdrop.remove());
    hd.append(closeX);

    const body = element("div", "waxa-studio-modal-body");
    body.style.cssText = "display:flex;flex-direction:column;gap:12px;";
    const projSel = element("select", "waxa-studio-select");
    const epSel = element("select", "waxa-studio-select");
    const fProj = element("div", "waxa-studio-field");
    fProj.append(element("label", "", "目标项目"), projSel);
    const fEp = element("div", "waxa-studio-field");
    fEp.append(element("label", "", "目标归属（项目公用 / 指定单集）"), epSel);
    const hint = element(
        "div",
        "waxa-studio-hint",
        isMove
            ? "移动会将该资产（含所有版本、子资产及 LoRA 配方）转移到目标位置。"
            : "复制会在目标位置创建一份独立副本（含所有版本、子资产及 LoRA 配方），原资产保持不变。",
    );
    body.append(fProj, fEp, hint);

    const ft = element("div", "waxa-studio-modal-foot");
    const cancelBtn = element("button", "waxa-studio-btn", "取消");
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", () => backdrop.remove());
    const okBtn = element("button", "waxa-studio-btn is-primary", isMove ? "确认移动" : "确认复制");
    okBtn.type = "button";
    okBtn.disabled = true;
    ft.append(cancelBtn, okBtn);
    modal.append(hd, body, ft);
    backdrop.append(modal);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);

    const loadEpisodesForProject = async (targetPid) => {
        epSel.replaceChildren();
        const optProj = element("option", "", "项目公用资产（所有单集可见）");
        optProj.value = "";
        epSel.append(optProj);
        try {
            const pData = targetPid === proj.id
                ? { episodes: proj.episodes || [] }
                : await call(`/waxa/projects/get?id=${encodeURIComponent(targetPid)}`);
            const eps = pData?.episodes || [];
            for (const ep of eps) {
                const o = element("option", "", `仅单集：${ep.code || ""} ${ep.title || ""}`.trim());
                o.value = ep.id;
                epSel.append(o);
            }
        } catch {
            // keep project public option
        }
    };

    try {
        const listRes = await call("/waxa/projects/list");
        const projects = listRes?.projects || [proj];
        for (const p of projects) {
            const opt = element("option", "", `${p.title || p.id}${p.id === proj.id ? "（当前项目）" : ""}`);
            opt.value = p.id;
            projSel.append(opt);
        }
        projSel.value = proj.id;
        await loadEpisodesForProject(proj.id);
        projSel.addEventListener("change", () => void loadEpisodesForProject(projSel.value));
        okBtn.disabled = false;
    } catch (err) {
        flash(err?.message || "加载项目列表失败", "error");
    }

    okBtn.addEventListener("click", async () => {
        okBtn.disabled = true;
        try {
            for (const targetItem of targets) {
                await call("/waxa/projects/assets", {
                    json: {
                        action: isMove ? "move" : "copy",
                        project_id: proj.id,
                        studio_asset_id: targetItem.id,
                        target_project_id: projSel.value,
                        target_episode_id: epSel.value,
                    },
                });
            }
            backdrop.remove();
            const msg = targets.length > 1
                ? `已${isMove ? "移动" : "复制"} ${targets.length} 项资产`
                : (isMove ? `已移动「${targets[0].name}」` : `已复制「${targets[0].name}」`);
            flash(msg, "success");
            onDone?.();
            await reloadProject();
        } finally {
            okBtn.disabled = false;
        }
    });
}

export function createStudioAssets(ctx) {
    const {
        DOC_KIND_LABELS,
        STUDIO_ASSET_TYPES,
        T,
        call,
        element,
        flash,
        go,
        openAssetPicker,
        openCutPlayerModal,
        paint,
        reloadProject,
        state,
        studioTypeLabel,
    } = ctx;

    let detailModal = null;
    let suppressNextPopstate = false;

    function closeDetailModal(closeOpts) {
        if (!detailModal) return;
        detailModal.backdrop.remove();
        const wasPushed = detailModal.pushed;
        detailModal = null;
        if (!closeOpts?.viaHistory && wasPushed) {
            suppressNextPopstate = true;
            history.back();
        }
    }

    window.addEventListener("popstate", () => {
        if (suppressNextPopstate) {
            suppressNextPopstate = false;
            return;
        }
        if (detailModal) closeDetailModal({ viaHistory: true });
    });

function openCreateStudioAssetModal(proj, defaultParentId = "", defaultEpisodeId = "") {
    const defaultCat = defaultParentId
        ? "prop"
        : (state.studioAssetFilter && state.studioAssetFilter !== "all" ? state.studioAssetFilter : "character");
    openAssetPicker({
        kind: "all",
        multiple: true,
        title: defaultParentId
            ? "选择素材新建附属资产（支持多选，导入后可改名）"
            : defaultEpisodeId
              ? "选择素材新建本集资产（仅当前单集可见，支持多选）"
              : "选择素材新建项目资产（支持多选，导入后可改名）",
        categoryOptions: STUDIO_ASSET_TYPES,
        defaultCategory: defaultCat,
        onPick: async (assets, pickedCat) => {
            const list = Array.isArray(assets) ? assets : [assets];
            if (!list.length) return;
            const cat = pickedCat || defaultCat || "character";
            for (const asset of list) {
                const rawName = String(asset.waxa_title || asset.title || asset.name || asset.filename || "未命名资产").trim();
                const cleanName = rawName.replace(/\.[^/.]+$/, "").trim() || rawName;
                await call("/waxa/projects/assets", {
                    json: {
                        action: "create",
                        project_id: proj.id,
                        type: cat,
                        name: cleanName.slice(0, 80),
                        summary: "",
                        active_asset_id: asset.id,
                        parent_id: defaultParentId || "",
                        episode_id: defaultEpisodeId || "",
                    },
                });
            }
            flash(`已导入 ${list.length} 个${defaultParentId ? "附属" : defaultEpisodeId ? "本集" : "项目"}资产（点击卡片可修改名称）`, "success");
            await reloadProject();
        },
    });
}

function openStudioAssetDetailModal(proj, item, opts = {}) {
    closeDetailModal({ viaHistory: true });
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.style.maxWidth = "760px";
    modal.setAttribute("role", "dialog");
    const close = () => closeDetailModal();

    const projectVersions = [...(item.versions || [])].reverse();
    const versions = [];
    const librarySet = Array.isArray(item.library_versions) ? item.library_versions : [];
    if (librarySet.length) {
        // Show the whole library version set, including takes that were never
        // materialized into studio_asset_versions (legacy project assets).
        const usedProjectRows = new Set();
        for (const lv of librarySet) {
            const aid = lv?.asset_id || "";
            if (!aid) continue;
            const pv = projectVersions.find((v) => v.asset_id === aid && !usedProjectRows.has(v));
            if (pv) {
                usedProjectRows.add(pv);
                versions.push(pv);
            } else {
                versions.push({
                    id: "",
                    state_label: "默认",
                    version: lv.index != null ? `资产v${lv.index}` : (lv.name || "版本"),
                    asset_id: aid,
                    notes: "",
                    media: lv.media || null,
                    isLibrary: true,
                });
            }
        }
        for (const pv of projectVersions) {
            if (!usedProjectRows.has(pv)) versions.push(pv);
        }
    } else {
        versions.push(...projectVersions);
    }
    let previewVer =
        versions.find((v) => v.asset_id && v.asset_id === item.active_asset_id) ||
        versions.find((v) => v.id) ||
        versions[0] ||
        null;

    const head = element("div", "waxa-studio-modal-head");
    const headTitle = element("h3", "", `${studioTypeLabel(item.type)} · ${item.name}`);
    head.append(headTitle);
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", close);
    head.append(closeBtn);

    const body = element("div", "waxa-studio-modal-body");

    // Version strip
    const verBar = element("div");
    verBar.style.cssText = "display:flex;align-items:center;gap:6px;overflow-x:auto;flex-wrap:nowrap;flex-shrink:0;padding-bottom:6px;";
    const previewBox = element("div");
    previewBox.style.cssText = "background:#0e0e12;border-radius:10px;padding:12px;display:flex;align-items:center;justify-content:center;min-height:200px;max-height:364px;flex-shrink:0;overflow:hidden;";
    const verActionRow = element("div");
    verActionRow.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;";

    const stateIn = element("input", "waxa-studio-input");
    stateIn.placeholder = "版本状态标签（如 常服 / 战损 / 三视图）";
    stateIn.style.flex = "1";

    const renderVersionState = () => {
        verBar.replaceChildren();
        previewBox.replaceChildren();
        verActionRow.replaceChildren();

        for (const v of versions) {
            const isCurPreview = previewVer === v;
            const isActive = v.asset_id === item.active_asset_id;
            const b = element(
                "button",
                `waxa-studio-btn${isCurPreview ? " is-primary" : ""}`,
                `${v.version}${isActive ? " ★" : ""}`,
            );
            b.type = "button";
            b.style.cssText = "white-space:nowrap;flex-shrink:0;";
            if (v.state_label && v.state_label !== "默认") b.title = v.state_label;
            b.addEventListener("click", () => {
                previewVer = v;
                renderVersionState();
            });
            verBar.append(b);
        }
        const addVBtn = element("button", "waxa-studio-btn", "＋ 追加版本");
        addVBtn.type = "button";
        addVBtn.style.cssText = "white-space:nowrap;flex-shrink:0;";
        addVBtn.addEventListener("click", () => {
            const isAudio = ["bgm", "sfx", "dialogue", "voice_ref"].includes(typeSel.value);
            openAssetPicker({
                kind: isAudio ? "audio" : "all",
                title: `为「${item.name}」追加版本`,
                onPick: async (asset) => {
                    await call("/waxa/projects/assets", {
                        json: { action: "add_version", project_id: proj.id, studio_asset_id: item.id, asset_id: asset.id },
                    });
                    close();
                    flash("已追加新版本", "success");
                    await reloadProject();
                },
            });
        });
        verBar.append(addVBtn);

        const media = previewVer?.media || item.media || null;
        if (media?.url) {
            if (media.kind === "audio") {
                const aud = document.createElement("audio");
                aud.src = media.url;
                aud.controls = true;
                aud.style.width = "100%";
                previewBox.append(aud);
            } else if (media.kind === "video") {
                const vid = document.createElement("video");
                vid.src = media.url;
                vid.controls = true;
                vid.style.cssText = "display:block;max-width:100%;max-height:340px;width:auto;height:auto;border-radius:8px;";
                previewBox.append(vid);
            } else {
                const img = document.createElement("img");
                img.src = media.url;
                img.style.cssText = "display:block;max-width:100%;max-height:340px;width:auto;height:auto;object-fit:contain;border-radius:8px;";
                previewBox.append(img);
            }
        } else {
            previewBox.append(element("div", "waxa-studio-hint", "暂无预览媒体"));
        }

        const libraryOnly = Boolean(previewVer && !previewVer.id);
        stateIn.value = previewVer?.state_label || "默认";
        stateIn.disabled = libraryOnly;
        stateIn.placeholder = libraryOnly
            ? "资产库版本：设为选用版本后可编辑标签"
            : "版本状态标签（如 常服 / 战损 / 三视图）";
        const isAlreadyActive = !previewVer || previewVer.asset_id === item.active_asset_id;
        const activateBtn = element("button", "waxa-studio-btn is-primary", isAlreadyActive ? "当前为选用版本" : "设为选用版本");
        activateBtn.type = "button";
        activateBtn.disabled = isAlreadyActive;
        activateBtn.addEventListener("click", async () => {
            if (!previewVer) return;
            activateBtn.disabled = true;
            try {
                if (previewVer.id) {
                    await call("/waxa/projects/assets", {
                        json: { action: "update", project_id: proj.id, studio_asset_id: item.id, active_version_id: previewVer.id },
                    });
                } else if (previewVer.asset_id) {
                    // A library-only take becomes a real project version on activation.
                    const res = await call("/waxa/projects/assets", {
                        json: { action: "add_version", project_id: proj.id, studio_asset_id: item.id, asset_id: previewVer.asset_id },
                    });
                    if (res?.version?.id) previewVer.id = res.version.id;
                    if (res?.version?.version) previewVer.version = res.version.version;
                } else {
                    activateBtn.disabled = false;
                    return;
                }
                item.active_asset_id = previewVer.asset_id;
                item.media = previewVer.media || item.media;
                renderVersionState();
                flash("已切换选用版本", "success");
                void reloadProject();
            } catch (err) {
                activateBtn.disabled = false;
                flash(err?.message || "切换选用版本失败", "error");
            }
        });

        const rmVerBtn = element("button", "waxa-studio-btn is-danger", "从合集移除");
        rmVerBtn.type = "button";
        rmVerBtn.disabled = versions.length <= 1 || !previewVer?.id;
        if (previewVer && !previewVer.id) {
            rmVerBtn.title = "资产库版本，先设为选用版本后再移除";
        }
        rmVerBtn.addEventListener("click", async () => {
            if (!previewVer || !previewVer.id || versions.length <= 1) return;
            const ok = await openConfirmModal({
                title: "移除版本",
                message: `确认从当前资产移除版本 ${previewVer.version}？（磁盘与资产库文件保留）`,
                confirmLabel: "确认移除",
                danger: true,
            });
            if (!ok) return;
            await call("/waxa/projects/assets", {
                json: { action: "remove_version", project_id: proj.id, studio_asset_id: item.id, version_id: previewVer.id },
            });
            close();
            flash("已移除该版本", "success");
            await reloadProject();
        });

        const leftVer = element("div");
        leftVer.style.cssText = "display:flex;align-items:center;gap:8px;flex:1;min-width:200px;";
        leftVer.append(element("span", "waxa-studio-label", "版本标签"), stateIn);
        const rightVer = element("div");
        rightVer.style.cssText = "display:flex;align-items:center;gap:8px;";
        rightVer.append(activateBtn, rmVerBtn);
        verActionRow.append(leftVer, rightVer);
    };

    const typeSel = element("select", "waxa-studio-select");
    for (const [val, lbl] of STUDIO_ASSET_TYPES) {
        const opt = element("option", "", lbl);
        opt.value = val;
        typeSel.append(opt);
    }
    const normalizedType = item.type === "style" ? "style_ref" : item.type;
    typeSel.value = STUDIO_ASSET_TYPES.some(([v]) => v === normalizedType) ? normalizedType : "character";

    const nameIn = element("input", "waxa-studio-input");
    nameIn.value = item.name || "";
    const sumIn = element("input", "waxa-studio-input");
    sumIn.value = item.summary || "";
    const promptIn = element("textarea", "waxa-studio-textarea");
    promptIn.rows = 3;
    promptIn.placeholder = "外观描述 / 提示词 / 音色特征（生成时可直接参考）";
    promptIn.value = item.appearance_prompt || "";

    const mkF = (l, c) => {
        const f = element("div", "waxa-studio-field");
        f.append(element("label", "waxa-studio-label", l), c);
        return f;
    };
    const metaRow = element("div");
    metaRow.style.cssText = "display:grid;grid-template-columns:130px 1fr 150px;gap:10px;";
    const parentSel = element("select", "waxa-studio-select");
    const rootOpt = element("option", "", "（顶级主资产）");
    rootOpt.value = "";
    parentSel.append(rootOpt);
    for (const a of (proj.assets || [])) {
        if (a.id === item.id || a.parent_id) continue;
        const opt = element("option", "", `${studioTypeLabel(a.type)} · ${a.name}`);
        opt.value = a.id;
        parentSel.append(opt);
    }
    parentSel.value = item.parent_id || "";
    metaRow.append(mkF("分类", typeSel), mkF("资产名称", nameIn), mkF("所属集合", parentSel));

    // Collection children section
    const children = (proj.assets || []).filter((a) => a.parent_id === item.id);
    const colBox = element("div");
    colBox.style.cssText = "border:1px solid var(--waxa-prj-line);border-radius:10px;padding:10px 12px;";
    const colHead = element("div");
    colHead.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:8px;";
    colHead.append(element("span", "waxa-studio-label", `集合附属资产（${children.length}）`));
    const colBtns = element("div");
    colBtns.style.cssText = "display:flex;gap:6px;flex-wrap:wrap;";
    const newSubBtn = element("button", "waxa-studio-btn", "＋ 新建附属资产");
    newSubBtn.type = "button";
    newSubBtn.style.cssText = "padding:4px 10px;font-size:12px;";
    newSubBtn.addEventListener("click", () => {
        close();
        openCreateStudioAssetModal(proj, item.id);
    });
    const addExistBtn = element("button", "waxa-studio-btn", "＋ 移入已有资产");
    addExistBtn.type = "button";
    addExistBtn.style.cssText = "padding:4px 10px;font-size:12px;";
    addExistBtn.addEventListener("click", () => {
        const candidates = (proj.assets || []).filter((a) => a.id !== item.id && a.parent_id !== item.id);
        if (!candidates.length) {
            flash("没有可移入的其他项目资产", "info");
            return;
        }
        openAssetChoiceModal({
            title: `选择要移入「${item.name}」的附属资产`,
            items: candidates.map((c) => ({
                value: c,
                label: `${studioTypeLabel(c.type)} · ${c.name}`,
                thumbUrl: mediaThumbUrl(c.media),
            })),
            onPick: async (pickedList) => {
                const ids = pickedList.map((c) => c.id);
                await call("/waxa/projects/assets", {
                    json: { action: "group", project_id: proj.id, studio_asset_ids: ids, parent_id: item.id },
                });
                close();
                flash(`已将 ${ids.length} 个资产移入集合`, "success");
                await reloadProject();
            },
        });
    });
    colBtns.append(newSubBtn, addExistBtn);
    colHead.append(colBtns);
    colBox.append(colHead);
    if (!children.length) {
        colBox.append(element("div", "waxa-studio-hint", "暂无附属资产（例如角色的武器、场景中的固定道具等可归入此集合）"));
    } else {
        const cGrid = element("div");
        cGrid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:8px;";
        for (const ch of children) {
            const tile = element("div", "waxa-corner-host");
            tile.style.cssText = "border:1px solid var(--waxa-prj-line);border-radius:8px;padding:6px;background:var(--waxa-prj-sunken);cursor:pointer;display:flex;flex-direction:column;gap:4px;";
            const cUrl = mediaThumbUrl(ch.media);
            if (cUrl) {
                const cim = document.createElement("img");
                cim.src = cUrl;
                cim.style.cssText = "width:100%;height:78px;object-fit:contain;background:#0d0d11;border-radius:6px;";
                tile.append(cim);
            }
            tile.append(element("div", "", `${studioTypeLabel(ch.type)} · ${ch.name}`));
            if (item.default_child_id === ch.id) {
                const badge = element("span", "", "默认");
                badge.style.cssText =
                    "position:absolute;left:6px;top:6px;padding:1px 6px;border-radius:999px;" +
                    "font-size:10px;line-height:16px;background:var(--waxa-prj-accent, #007aff);color:#fff;";
                tile.append(badge);
            }
            const moreBtn = element("button", "waxa-corner-tr waxa-corner-more", "⋯");
            moreBtn.type = "button";
            moreBtn.title = "更多操作";
            moreBtn.addEventListener("click", (ev) => {
                ev.stopPropagation();
                openCornerMenu(moreBtn, [
                    {
                        text: "编辑资产信息",
                        onClick: () => {
                            close();
                            openStudioAssetDetailModal(proj, ch);
                        },
                    },
                    {
                        text: "设为默认资产",
                        onClick: async () => {
                            if (ch.lifecycle === "archived") {
                                flash("请先恢复启用该附属资产", "info");
                                return;
                            }
                            await call("/waxa/projects/assets", {
                                json: {
                                    action: "set_default",
                                    project_id: proj.id,
                                    studio_asset_id: item.id,
                                    default_asset_id: ch.id,
                                },
                            });
                            close();
                            flash(`已将「${ch.name}」设为「${item.name}」的默认资产`, "success");
                            await reloadProject();
                        },
                    },
                    {
                        text: "移出资产集合",
                        onClick: async () => {
                            await call("/waxa/projects/assets", {
                                json: {
                                    action: "update",
                                    project_id: proj.id,
                                    studio_asset_id: ch.id,
                                    parent_id: "",
                                },
                            });
                            close();
                            flash(`已将「${ch.name}」移出集合`, "info");
                            await reloadProject();
                        },
                    },
                    {
                        text: ch.lifecycle === "archived" ? "恢复启用" : "归档",
                        onClick: async () => {
                            await call("/waxa/projects/assets", {
                                json: {
                                    action: "update",
                                    project_id: proj.id,
                                    studio_asset_id: ch.id,
                                    lifecycle: ch.lifecycle === "archived" ? "active" : "archived",
                                },
                            });
                            close();
                            flash(
                                ch.lifecycle === "archived"
                                    ? `已恢复「${ch.name}」`
                                    : `已归档「${ch.name}」`,
                                "success",
                            );
                            await reloadProject();
                        },
                    },
                    {
                        text: "删除",
                        danger: true,
                        onClick: async () => {
                            const ok = await openConfirmModal({
                                title: "删除附属资产",
                                message: `确认从磁盘删除「${ch.name}」？此操作不可恢复。`,
                                confirmLabel: "删除",
                                danger: true,
                            });
                            if (!ok) return;
                            await call("/waxa/projects/assets", {
                                json: {
                                    action: "delete_file",
                                    project_id: proj.id,
                                    studio_asset_id: ch.id,
                                },
                            });
                            close();
                            flash(`已删除「${ch.name}」`, "success");
                            await reloadProject();
                        },
                    },
                ]);
            });
            tile.append(moreBtn);
            tile.addEventListener("click", () => {
                close();
                openStudioAssetDetailModal(proj, ch);
            });
            cGrid.append(tile);
        }
        colBox.append(cGrid);
    }

    renderVersionState();
    body.append(verBar, previewBox, verActionRow, metaRow, mkF("设定说明", sumIn), mkF("参考提示词 / 特征", promptIn), colBox);

    if (item.type === "character") {
        const recipeBox = element("div", "waxa-studio-collection-box");
        const recHead = element("div", "waxa-studio-collection-head");
        recHead.append(element("span", "", "角色 LoRA 配方（按工作流底模严格匹配）"));
        const recList = element("div", "");
        recList.style.cssText = "display:flex;flex-direction:column;gap:8px;margin-top:8px;";
        recipeBox.append(recHead, recList);
        body.append(recipeBox);

        void (async () => {
            try {
                const [recRes, wfRes, loraRes] = await Promise.all([
                    call(`/waxa/projects/asset_recipes?studio_asset_id=${encodeURIComponent(item.id)}`),
                    call("/waxa/tools/list"),
                    call("/waxa/tools/loras"),
                ]);
                const recipes = recRes?.recipes || [];
                const autoRecipes = recRes?.auto_recipes || [];
                const workflows = wfRes?.workflows || [];
                const allLoras = loraRes?.loras || [];
                const baseModels = [...new Set([
                    ...workflows.map((w) => String(w.base_model || "").trim()).filter(Boolean),
                    ...allLoras.map((l) => String(l.base_model || "").trim()).filter(Boolean),
                    ...recipes.map((r) => String(r.base_model || "").trim()).filter(Boolean),
                    ...autoRecipes.map((r) => String(r.base_model || "").trim()).filter(Boolean),
                ])];

                const renderRecipes = () => {
                    recList.replaceChildren();
                    if (!recipes.length && !autoRecipes.length) {
                        recList.append(element("div", "waxa-studio-hint", "暂未配置角色 LoRA 配方（若设定图由 ComfyUI 生成且包含 characters 路径 LoRA，将自动识别）。"));
                    } else {
                        for (const r of recipes) {
                            const row = element("div", "waxa-ep-pub-row");
                            const left = element("div", "");
                            const lDesc = (r.loras || []).map((l) => `${l.name}(${l.model_weight ?? 1})`).join(" + ") || "未选 LoRA";
                            left.append(
                                element("div", "waxa-studio-proj-title", `底模：${r.base_model}`),
                                element("div", "waxa-studio-hint", `${lDesc}${r.trigger_words ? ` · 触发词：${r.trigger_words}` : ""}`),
                            );
                            const delBtn = element("button", "waxa-studio-btn is-danger", "删除");
                            delBtn.type = "button";
                            delBtn.addEventListener("click", async () => {
                                await call("/waxa/projects/asset_recipes", {
                                    json: { action: "delete", id: r.id },
                                });
                                const idx = recipes.findIndex((x) => x.id === r.id);
                                if (idx >= 0) recipes.splice(idx, 1);
                                renderRecipes();
                            });
                            row.append(left, delBtn);
                            recList.append(row);
                        }
                        for (const ar of autoRecipes) {
                            const row = element("div", "waxa-ep-pub-row");
                            const left = element("div", "");
                            const lDesc = (ar.loras || []).map((l) => `${l.name}(${l.model_weight ?? 1})`).join(" + ") || "未选 LoRA";
                            left.append(
                                element("div", "waxa-studio-proj-title", `底模：${ar.base_model}（✨ 从设定图自动识别）`),
                                element("div", "waxa-studio-hint", `${lDesc}${ar.trigger_words ? ` · 触发词：${ar.trigger_words}` : ""}`),
                            );
                            const pinBtn = element("button", "waxa-studio-btn is-subtle", "固定保存");
                            pinBtn.type = "button";
                            pinBtn.addEventListener("click", async () => {
                                const res = await call("/waxa/projects/asset_recipes", {
                                    json: {
                                        studio_asset_id: item.id,
                                        base_model: ar.base_model,
                                        loras: ar.loras,
                                        trigger_words: ar.trigger_words || "",
                                        notes: ar.notes || "",
                                    },
                                });
                                if (res?.recipe) {
                                    recipes.push(res.recipe);
                                    const idx = autoRecipes.findIndex((x) => x.base_model === ar.base_model);
                                    if (idx >= 0) autoRecipes.splice(idx, 1);
                                    renderRecipes();
                                    flash("已固定保存角色 LoRA 配方", "success");
                                }
                            });
                            row.append(left, pinBtn);
                            recList.append(row);
                        }
                    }

                    // Inline add/update recipe builder
                    const builder = element("div", "");
                    builder.style.cssText = "display:flex;flex-direction:column;gap:8px;padding-top:8px;border-top:1px solid var(--waxa-prj-line);";
                    const topRow = element("div", "");
                    topRow.style.cssText = "display:flex;gap:8px;align-items:center;flex-wrap:wrap;";
                    const bmSel = element("select", "waxa-studio-select");
                    bmSel.style.width = "auto";
                    for (const bm of baseModels.length ? baseModels : ["Moss", "Krea2", "Flux", "SDXL"]) {
                        const opt = element("option", "", `底模：${bm}`);
                        opt.value = bm;
                        bmSel.append(opt);
                    }
                    const loraSel = element("select", "waxa-studio-select");
                    loraSel.style.flex = "1";
                    const wInp = element("input", "waxa-studio-input");
                    wInp.type = "number";
                    wInp.step = "0.05";
                    wInp.value = "0.8";
                    wInp.style.width = "74px";
                    const addLoraBtn = element("button", "waxa-studio-btn is-subtle", "＋ 加入配方");
                    addLoraBtn.type = "button";

                    const pickedLoras = [];
                    const pickedChips = element("div", "waxa-ep-tag-row");
                    const trigInp = element("input", "waxa-studio-input");
                    trigInp.placeholder = "角色触发词（可选，逗号分隔）";

                    const syncFilteredLoras = () => {
                        loraSel.replaceChildren();
                        const curBm = (bmSel.value || "").toLowerCase();
                        const matched = allLoras.filter(
                            (l) => !curBm || String(l.base_model || "").toLowerCase() === curBm,
                        );
                        const ph = element("option", "", matched.length ? `选择 ${bmSel.value} 角色 LoRA…` : `暂无底模为 ${bmSel.value} 的 LoRA`);
                        ph.value = "";
                        loraSel.append(ph);
                        for (const l of matched) {
                            const opt = element("option", "", `${l.category === "character" ? "[角色] " : ""}${l.name}`);
                            opt.value = l.id;
                            loraSel.append(opt);
                        }
                    };
                    const syncChips = () => {
                        pickedChips.replaceChildren();
                        pickedLoras.forEach((pl, idx) => {
                            const ch = element("span", "waxa-ep-tag-chip", `${pl.name} (${pl.model_weight})`);
                            const x = element("button", "waxa-studio-btn", "×");
                            x.type = "button";
                            x.style.cssText = "padding:0 4px;margin-left:4px;border:none;background:transparent;";
                            x.addEventListener("click", () => {
                                pickedLoras.splice(idx, 1);
                                syncChips();
                            });
                            ch.append(x);
                            pickedChips.append(ch);
                        });
                    };
                    bmSel.addEventListener("change", () => {
                        pickedLoras.length = 0;
                        syncChips();
                        syncFilteredLoras();
                    });
                    addLoraBtn.addEventListener("click", () => {
                        const found = allLoras.find((l) => l.id === loraSel.value);
                        if (!found) return;
                        pickedLoras.push({
                            lora_id: found.id,
                            name: found.name,
                            rel_path: found.rel_path,
                            model_weight: Number(wInp.value || 0.8),
                            clip_weight: Number(wInp.value || 0.8),
                        });
                        if (found.trigger_words && !trigInp.value.trim()) {
                            trigInp.value = found.trigger_words;
                        }
                        syncChips();
                    });
                    syncFilteredLoras();

                    const saveRecBtn = element("button", "waxa-studio-btn is-accent-outline", "保存配方");
                    saveRecBtn.type = "button";
                    saveRecBtn.addEventListener("click", async () => {
                        if (!pickedLoras.length && !trigInp.value.trim()) {
                            flash("请先添加至少一个 LoRA 或填写触发词", "info");
                            return;
                        }
                        const res = await call("/waxa/projects/asset_recipes", {
                            json: {
                                action: "save",
                                studio_asset_id: item.id,
                                base_model: bmSel.value,
                                loras: pickedLoras,
                                trigger_words: trigInp.value.trim(),
                            },
                        });
                        const idx = recipes.findIndex((x) => x.base_model.toLowerCase() === bmSel.value.toLowerCase());
                        if (idx >= 0) recipes[idx] = res.recipe;
                        else recipes.push(res.recipe);
                        pickedLoras.length = 0;
                        trigInp.value = "";
                        flash(`已保存 ${bmSel.value} 角色 LoRA 配方`, "success");
                        renderRecipes();
                    });

                    topRow.append(bmSel, loraSel, wInp, addLoraBtn);
                    const btmRow = element("div", "");
                    btmRow.style.cssText = "display:flex;gap:8px;align-items:center;";
                    trigInp.style.flex = "1";
                    btmRow.append(trigInp, saveRecBtn);
                    builder.append(topRow, pickedChips, btmRow);
                    recList.append(builder);
                };
                renderRecipes();
            } catch {
                recList.append(element("div", "waxa-studio-hint", "加载角色 LoRA 配方失败"));
            }
        })();
    }

    const foot = element("div", "waxa-studio-modal-foot");
    const delBtn = element("button", "waxa-studio-btn is-danger", "删除资产");
    delBtn.type = "button";
    delBtn.addEventListener("click", async () => {
        const ok = await openConfirmModal({ title: "删除项目资产", message: T.confirmDelAsset, confirmLabel: "删除", danger: true });
        if (!ok) return;
        await call("/waxa/projects/assets", {
            json: { action: "delete", project_id: proj.id, studio_asset_id: item.id },
        });
        close();
        await reloadProject();
    });
    const cancelBtn = element("button", "waxa-studio-btn", T.cancel);
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", close);
    const saveBtn = element("button", "waxa-studio-btn is-primary", T.save);
    saveBtn.type = "button";
    saveBtn.addEventListener("click", async () => {
        await call("/waxa/projects/assets", {
            json: {
                action: "update",
                project_id: proj.id,
                studio_asset_id: item.id,
                type: typeSel.value,
                name: nameIn.value.trim() || item.name,
                summary: sumIn.value.trim(),
                appearance_prompt: promptIn.value.trim(),
                parent_id: parentSel.value,
                version_id: previewVer?.id || "",
                state_label: stateIn.value.trim() || "默认",
            },
        });
        close();
        flash("资产信息已保存", "success");
        await reloadProject();
    });
    foot.append(delBtn, cancelBtn, saveBtn);

    modal.append(head, body, foot);
    backdrop.append(modal);
    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
    document.body.append(backdrop);

    const restoring = !!opts.restored;
    const url = new URL(window.location.href);
    url.searchParams.set("asset", item.id);
    if (restoring) {
        history.replaceState({ waxaStudioAsset: item.id }, "", url.toString());
    } else {
        history.pushState({ waxaStudioAsset: item.id }, "", url.toString());
    }
    detailModal = { backdrop, pushed: !restoring, assetId: item.id };
}

function restoreDetailRoute() {
    const assetId = new URLSearchParams(window.location.search).get("asset");
    if (!assetId || !state.project) return;
    const item = (state.project.assets || []).find((a) => a.id === assetId);
    if (item) openStudioAssetDetailModal(state.project, item, { restored: true });
}


let _activeCornerMenu = null;
function closeCornerMenu() {
    if (_activeCornerMenu) {
        _activeCornerMenu.remove();
        _activeCornerMenu = null;
    }
}
document.addEventListener("click", closeCornerMenu);

function openCornerMenu(anchorOrEvent, items) {
    const prevAnchor = _activeCornerMenu?._anchorBtn;
    closeCornerMenu();
    if (anchorOrEvent && prevAnchor === anchorOrEvent && typeof anchorOrEvent.getBoundingClientRect === "function") return;

    const menu = element("div", "waxa-studio-cardmenu");
    menu._anchorBtn = anchorOrEvent;
    for (const item of items) {
        if (item?.sep) {
            menu.append(element("div", "waxa-studio-cardmenu-sep"));
            continue;
        }
        const btn = element("button", `waxa-studio-cardmenu-item${item.danger ? " is-danger" : ""}`, item.text);
        btn.type = "button";
        btn.addEventListener("click", (e) => {
            e.stopPropagation();
            closeCornerMenu();
            item.onClick?.();
        });
        menu.append(btn);
    }
    document.body.append(menu);
    menu.style.position = "fixed";
    menu.style.right = "auto";
    menu.style.bottom = "auto";
    menu.style.width = "max-content";
    menu.style.minWidth = "148px";
    menu.style.maxWidth = "220px";
    const mw = menu.offsetWidth || 156;
    const mh = menu.offsetHeight || 120;
    let left;
    let top;
    if (anchorOrEvent && typeof anchorOrEvent.getBoundingClientRect === "function") {
        const rect = anchorOrEvent.getBoundingClientRect();
        left = Math.max(8, Math.min(window.innerWidth - mw - 8, rect.right - mw));
        top = rect.bottom + 6 + mh > window.innerHeight ? Math.max(8, rect.top - mh - 6) : rect.bottom + 6;
    } else {
        const cx = Number(anchorOrEvent?.clientX || 16);
        const cy = Number(anchorOrEvent?.clientY || 16);
        left = Math.max(8, Math.min(window.innerWidth - mw - 8, cx));
        top = cy + mh > window.innerHeight ? Math.max(8, cy - mh) : cy;
    }
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
    menu.style.zIndex = "9999";
    _activeCornerMenu = menu;
}

function paintEpisodesTab(host) {
    const proj = state.project;
    const allEps = proj.episodes || [];
    const eps = allEps.filter((e) => e.lifecycle !== "archived");
    const archivedEps = state.hideArchived === false
        ? allEps.filter((e) => e.lifecycle === "archived")
        : [];
    const allShots = proj.shots || [];

    const pageWrap = element("div", "waxa-studio-home-container");

    const epSection = element("section", "waxa-studio-home-section");
    const epHead = element("div", "waxa-studio-home-head");
    const epHeadLeft = element("div", "waxa-studio-home-head-left");
    epHeadLeft.append(
        element("h2", "waxa-studio-home-title", "单集"),
        element("span", "waxa-studio-home-sub", `共 ${eps.length} 集`),
    );
    epHead.append(epHeadLeft);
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
        const title = await openPromptModal({ title: "新建单集", label: "单集名称", defaultValue: `第${eps.length + 1}集` });
        if (title === null) return;
        const res = await call("/waxa/projects/episodes", {
            json: { action: "create", project_id: proj.id, title: title.trim() },
        });
        state.episodeId = res.episode.id;
        await reloadProject();
    });
    grid.append(addCard);

    const EPISODE_KINDS = [
        ["episode", "剧集", "EP"],
        ["movie", "电影", "Movie"],
        ["mv", "MV", "MV"],
        ["trailer", "预告片", "Trailer"],
        ["special", "番外 / 特典", "SP"],
        ["short", "短片", "Short"],
    ];
    const kindLabel = (k) => (EPISODE_KINDS.find(([val]) => val === k)?.[1]) || "剧集";
    const kindPrefix = (k) => (EPISODE_KINDS.find(([val]) => val === k)?.[2]) || "EP";
    const formatEpisodeCode = (k, order) => `${kindPrefix(k)}${String(Math.max(1, Number(order) || 1)).padStart(2, "0")}`;

    const openEditEpisodeModal = (ep) => {
        document.querySelectorAll(".waxa-studio-modal-back[data-ep-edit]").forEach((el) => el.remove());
        const backdrop = element("div", "waxa-studio-modal-back");
        backdrop.dataset.epEdit = "1";
        const modal = element("div", "waxa-studio-modal");
        modal.style.maxWidth = "520px";
        modal.setAttribute("role", "dialog");
        const head = element("div", "waxa-studio-modal-head");
        const headTitle = element("h3", "", `编辑单集信息 · ${ep.code}`);
        head.append(headTitle);
        const closeBtn = element("button", "waxa-studio-iconbtn", "×");
        closeBtn.type = "button";
        closeBtn.addEventListener("click", () => backdrop.remove());
        head.append(closeBtn);

        const body = element("div", "waxa-studio-modal-body");
        const kindSel = element("select", "waxa-studio-select");
        for (const [val, lbl, pfx] of EPISODE_KINDS) {
            const opt = element("option", "", `${lbl} (${pfx})`);
            opt.value = val;
            kindSel.append(opt);
        }
        kindSel.value = EPISODE_KINDS.some(([v]) => v === ep.kind) ? ep.kind : "episode";

        const orderIn = element("input", "waxa-studio-input");
        orderIn.type = "number";
        orderIn.min = "1";
        orderIn.step = "1";
        orderIn.value = String(ep.sort_order ?? 1);

        const updateHeadCode = () => {
            headTitle.textContent = `编辑单集信息 · ${formatEpisodeCode(kindSel.value, orderIn.value)}`;
        };
        kindSel.addEventListener("change", updateHeadCode);
        orderIn.addEventListener("input", updateHeadCode);
        updateHeadCode();

        const titleIn = element("input", "waxa-studio-input");
        titleIn.value = ep.title || "";

        const synIn = element("textarea", "waxa-studio-textarea");
        synIn.rows = 3;
        synIn.value = ep.synopsis || "";

        const mkField = (labelText, ctl) => {
            const f = element("div", "waxa-studio-field");
            f.append(element("label", "waxa-studio-label", labelText), ctl);
            return f;
        };
        const topRow = element("div");
        topRow.style.cssText = "display:grid;grid-template-columns:1fr 140px;gap:10px;align-items:end;";
        topRow.append(mkField("类型", kindSel), mkField("排序序号", orderIn));
        body.append(topRow, mkField("单集名称", titleIn), mkField("简介", synIn));

        const foot = element("div", "waxa-studio-modal-foot");
        const cancelBtn = element("button", "waxa-studio-btn", "取消");
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => backdrop.remove());
        const saveBtn = element("button", "waxa-studio-btn is-primary", "保存");
        saveBtn.type = "button";
        saveBtn.addEventListener("click", async () => {
            const sortOrder = Math.max(1, Number.parseInt(orderIn.value, 10) || 1);
            await call("/waxa/projects/episodes", {
                json: {
                    action: "update",
                    project_id: proj.id,
                    episode_id: ep.id,
                    kind: kindSel.value,
                    code: formatEpisodeCode(kindSel.value, sortOrder),
                    sort_order: sortOrder,
                    title: titleIn.value.trim() || ep.title,
                    synopsis: synIn.value.trim(),
                },
            });
            backdrop.remove();
            flash("单集信息已保存", "success");
            await reloadProject();
        });
        foot.append(cancelBtn, saveBtn);

        modal.append(head, body, foot);
        backdrop.append(modal);
        backdrop.addEventListener("click", (ev) => {
            if (ev.target === backdrop) backdrop.remove();
        });
        document.body.append(backdrop);
    };

    const buildEpisodeCard = (ep, { isArchived = false } = {}) => {
        const epShots = allShots
            .filter((s) => s.episode_id === ep.id && s.lifecycle !== "archived")
            .sort((a, b) => (a.timeline_order || 0) - (b.timeline_order || 0));
        const totalSec = epShots.reduce((sum, s) => sum + (Number(s.seconds) || 0), 0);
        const epCuts = (proj.cuts || []).filter((c) => c.episode_id === ep.id && c.media && c.media.url);
        const firstThumb = (epCuts[0] && mediaThumbUrl(epCuts[0].media)) || epShots.map((s) => mediaThumbUrl(s.media)).find(Boolean) || "";

        const card = element("article", `waxa-studio-proj-card waxa-ep-card${isArchived ? " is-archived-card" : ""}`);
        const cover = element("div", "waxa-studio-proj-cover waxa-corner-host");
        if (firstThumb) {
            const img = element("img");
            img.src = firstThumb;
            img.loading = "lazy";
            cover.append(img);
        } else {
            cover.append(element("div", "waxa-studio-proj-placeholder", ep.code || "EP"));
        }

        // Top-Right: Hidden actions menu (...) — Top-Left left empty because title/desc live below the image
        const moreBtn = element("button", "waxa-corner-tr waxa-corner-more", "⋯");
        moreBtn.type = "button";
        moreBtn.title = "更多操作";
        moreBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            openCornerMenu(moreBtn, [
                { text: "编辑单集信息", onClick: () => openEditEpisodeModal(ep) },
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
                        flash(isArchived ? `已恢复「${ep.code}」` : `已归档「${ep.code}」`, "success");
                        await reloadProject();
                    },
                },
                {
                    text: T.remove,
                    danger: true,
                    onClick: async () => {
                        const ok = await openConfirmModal({
                            title: `${T.remove}单集`,
                            message: `确认${T.remove}单集「${ep.code} · ${ep.title}」？`,
                            confirmLabel: T.remove,
                            danger: true,
                        });
                        if (!ok) return;
                        await call("/waxa/projects/episodes", {
                            json: { action: "delete", project_id: proj.id, episode_id: ep.id },
                        });
                        await reloadProject();
                    },
                },
            ]);
        });

        const shotCnt = epShots.length || ep.shot_count || 0;
        const shotSec = totalSec || Number(ep.total_seconds || 0);

        // Bottom-Left: Type / Info tags only
        const bl = element("div", "waxa-corner-bl");
        bl.append(
            element("span", "waxa-corner-tag", kindLabel(ep.kind)),
            element("span", "waxa-corner-tag", `${shotCnt} 镜 · ${shotSec.toFixed(1)}s`),
        );
        if (epCuts.length) {
            bl.append(element("span", "waxa-corner-tag is-accent", `成片 v${epCuts.length}`));
        }

        // Bottom-Right: Play badge if finalized cut exists (hover-revealed)
        if (epCuts.length) {
            const playBadge = element("button", "waxa-corner-br waxa-corner-action", "▶ 播放");
            playBadge.type = "button";
            playBadge.addEventListener("click", (e) => {
                e.stopPropagation();
                openCutPlayerModal(epCuts[0]);
            });
            cover.append(playBadge);
        }

        cover.append(moreBtn, bl);
        cover.addEventListener("click", (e) => {
            if (e.target.closest("button")) return;
            if (epCuts.length) {
                openCutPlayerModal(epCuts[0]);
            } else {
                state.episodeId = ep.id;
                state.tab = "ep_home";
                state.mobileDetailOpen = false;
                if (proj.loaded_episode_id && proj.loaded_episode_id !== ep.id) {
                    void reloadProject();
                } else {
                    paint();
                }
            }
        });

        // Bottom area: Left = Title + Description (click -> Episode Detail), Right = hover-revealed "编辑" (click -> Timeline)
        const bottom = element("div", "waxa-ep-card-bottom");
        const info = element("div", "waxa-ep-card-info");
        info.append(element("div", "waxa-studio-proj-title", `${ep.code} · ${ep.title}`));
        const descText = (ep.synopsis || "").trim() || `${shotCnt} 个分镜 · 约 ${shotSec.toFixed(1)}s`;
        const descEl = element("div", "waxa-ep-card-desc", descText);
        descEl.title = descText;
        info.append(descEl);
        info.addEventListener("click", (e) => {
            e.stopPropagation();
            state.episodeId = ep.id;
            state.tab = "ep_home";
            state.mobileDetailOpen = false;
            if (proj.loaded_episode_id && proj.loaded_episode_id !== ep.id) {
                void reloadProject();
            } else {
                paint();
            }
        });

        const editBtn = element("button", "waxa-studio-btn is-accent-outline waxa-ep-edit-btn", "编辑");
        editBtn.type = "button";
        editBtn.title = "进入分镜时间轴";
        editBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            state.episodeId = ep.id;
            state.tab = "timeline";
            state.mobileDetailOpen = false;
            state.selectedShotId = epShots[0]?.id || null;
            go(proj.id, ep.id);
        });

        bottom.append(info, editBtn);
        card.append(cover, bottom);
        return card;
    };

    for (const ep of eps) {
        grid.append(buildEpisodeCard(ep));
    }
    epSection.append(grid);

    if (archivedEps.length) {
        const archDetails = element("details", "waxa-archived-eps");
        archDetails.append(element("summary", "waxa-archived-eps-sum", `已归档单集 (${archivedEps.length})`));
        const archGrid = element("div", "waxa-studio-proj-grid");
        for (const ep of archivedEps) {
            archGrid.append(buildEpisodeCard(ep, { isArchived: true }));
        }
        archDetails.append(archGrid);
        epSection.append(archDetails);
    }
    pageWrap.append(epSection);

    // 项目资产区直接显示在项目主页
    const assetSection = element("section", "waxa-studio-home-section");
    const assetHead = element("div", "waxa-studio-home-head");
    const assetHeadLeft = element("div", "waxa-studio-home-head-left");
    assetHeadLeft.append(
        element("h2", "waxa-studio-home-title", "项目资产"),
        element("span", "waxa-studio-home-sub", `共 ${(proj.assets || []).filter((a) => !a.parent_id).length} 项`),
    );
    assetHead.append(assetHeadLeft);
    const assetHeadRight = element("div");
    assetHeadRight.style.cssText = "display:flex;align-items:center;gap:8px;flex-wrap:wrap;";
    const addAssetBtn = element("button", "waxa-studio-btn is-accent-outline", "＋ 新建资产");
    addAssetBtn.type = "button";
    addAssetBtn.addEventListener("click", () => openCreateStudioAssetModal(proj));

    const projToolsBtn = element("button", "waxa-studio-btn", "工作流与 LoRA");
    projToolsBtn.type = "button";
    projToolsBtn.addEventListener("click", () => {
        void openScopeBindingsModal({
            scopeType: "project",
            scopeId: proj.id,
            title: `${proj.title} · 项目工作流与默认 LoRA`,
            call,
            element,
            flash,
        });
    });
    assetHeadRight.append(projToolsBtn, addAssetBtn);
    assetHead.append(assetHeadRight);
    assetSection.append(assetHead);

    mountStudioAssetsSection({
        proj,
        assets: (proj.assets || []).filter((a) => !a.episode_id),
        container: assetSection,
        emptyMessage: "暂无该分类的项目资产，点击右上角「＋ 新建资产」添加。",
        filterKey: "studioAssetFilter",
        STUDIO_ASSET_TYPES,
        T,
        call,
        element,
        flash,
        openAssetPicker,
        openCornerMenu,
        openStudioAssetDetailModal,
        reloadProject,
        state,
        studioTypeLabel,
    });
    pageWrap.append(assetSection);
    host.append(pageWrap);
}




    return {
        openCreateStudioAssetModal,
        openStudioAssetDetailModal,
        closeCornerMenu,
        openCornerMenu,
        paintEpisodesTab,
        restoreDetailRoute,
    };
}
