// Waxa Studio — Storyboard Timeline, Sequence Player, Audio Cues & Script Import.

import { openConfirmModal, openPromptModal } from "../studio_dialogs.js";
import { mediaThumbUrl, nextActLabel, parseActNum } from "./project_utils.js";
import { openAssetDetailLightbox } from "./shot_detail.js";
import { sendAssetWorkflowToComfyUI } from "./workflow_bridge.js";

export function createStoryboard(ctx) {
    const {
        AUDIO_ROLE_LABELS,
        T,
        archivedShots,
        attachChromeScroll,
        call,
        createDropdownMenu,
        currentEpisode,
        currentShots,
        deleteShotsSafe,
        element,
        flash,
        openAssetPicker,
        openNormalizeModal,
        openPlaceModal,
        openReconcileModal,
        paint,
        paintShotDetail,
        reloadProject,
        state,
        studioTypeLabel,
    } = ctx;

function openAudioCueModal(proj, ep, { scopeType, scopeKey, scopeTitle }) {
    const back = element("div", "waxa-studio-modal-back");
    const mod = element("div", "waxa-studio-modal");
    mod.style.maxWidth = "560px";
    const close = () => back.remove();

    const hd = element("div", "waxa-studio-modal-head");
    hd.append(element("h3", "", `🎵 ${scopeTitle}`));
    const xb = element("button", "waxa-studio-iconbtn", "×");
    xb.type = "button";
    xb.addEventListener("click", close);
    hd.append(xb);

    const bd = element("div", "waxa-studio-modal-body");
    const listWrap = element("div");
    listWrap.style.cssText = "display:flex;flex-direction:column;gap:8px;margin-bottom:14px;";

    const renderList = () => {
        listWrap.replaceChildren();
        const curProj = state.project || proj;
        const cues = (curProj.audio_cues || []).filter(
            (c) => c.episode_id === ep.id && c.scope_type === scopeType && (c.scope_key || "") === (scopeKey || ""),
        );
        if (!cues.length) {
            listWrap.append(element("div", "waxa-studio-empty-box", "当前位置尚未挂载音频。"));
            return;
        }
        for (const cue of cues) {
            const row = element("div", "waxa-ep-pub-row");
            const left = element("div");
            left.style.cssText = "display:flex;flex-direction:column;gap:4px;flex:1;min-width:0;";
            left.append(
                element("div", "waxa-studio-proj-title", `[${AUDIO_ROLE_LABELS[cue.role] || cue.role}] ${cue.title}`),
            );
            if (cue.media?.url) {
                const au = document.createElement("audio");
                au.controls = true;
                au.preload = "none";
                au.src = cue.media.url;
                au.style.cssText = "height:28px;width:100%;max-width:340px;";
                left.append(au);
            }
            const rm = element("button", "waxa-studio-btn is-danger", T.remove);
            rm.type = "button";
            rm.addEventListener("click", async () => {
                await call("/waxa/projects/audio_cues", {
                    json: { action: "delete", project_id: proj.id, cue_id: cue.id },
                });
                await reloadProject();
                renderList();
            });
            row.append(left, rm);
            listWrap.append(row);
        }
    };
    renderList();

    const addBox = element("div");
    addBox.style.cssText = "display:flex;flex-direction:column;gap:10px;padding-top:12px;border-top:1px solid var(--waxa-prj-line);";
    const row1 = element("div");
    row1.style.cssText = "display:grid;grid-template-columns:120px 1fr;gap:8px;";
    const roleSel = element("select", "waxa-studio-select");
    for (const [v, lbl] of [["bgm", "BGM 配乐"], ["sfx", "音效 SFX"], ["dialogue", "台词 / 旁白"]]) {
        const opt = element("option", "", lbl);
        opt.value = v;
        roleSel.append(opt);
    }
    roleSel.value = scopeType === "shot" ? "dialogue" : "bgm";
    const titleIn = element("input", "waxa-studio-input");
    titleIn.placeholder = "音频名称（留空则使用资产名）";
    row1.append(roleSel, titleIn);

    const btnRow = element("div");
    btnRow.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;";

    const projAudioAssets = (proj.assets || []).filter((a) =>
        ["bgm", "sfx", "dialogue", "voice_ref"].includes(a.type) || a.media?.kind === "audio",
    );
    if (projAudioAssets.length) {
        const saSel = element("select", "waxa-studio-select");
        saSel.style.flex = "1";
        for (const a of projAudioAssets) {
            const opt = element("option", "", `${studioTypeLabel(a.type)} · ${a.name}`);
            opt.value = a.id;
            saSel.append(opt);
        }
        const addSaBtn = element("button", "waxa-studio-btn is-primary", "挂载项目音频");
        addSaBtn.type = "button";
        addSaBtn.addEventListener("click", async () => {
            const sa = projAudioAssets.find((x) => x.id === saSel.value);
            if (!sa) return;
            await call("/waxa/projects/audio_cues", {
                json: {
                    action: "create",
                    project_id: proj.id,
                    episode_id: ep.id,
                    scope_type: scopeType,
                    scope_key: scopeKey || "",
                    role: roleSel.value,
                    studio_asset_id: sa.id,
                    asset_id: sa.active_asset_id || "",
                    title: titleIn.value.trim() || sa.name,
                },
            });
            titleIn.value = "";
            flash("已挂载音频", "success");
            await reloadProject();
            renderList();
        });
        const saRow = element("div");
        saRow.style.cssText = "display:flex;gap:8px;width:100%;";
        saRow.append(saSel, addSaBtn);
        addBox.append(row1, saRow);
    } else {
        addBox.append(row1);
    }

    const pickLibBtn = element("button", "waxa-studio-btn", "从 ComfyUI 资产库选择音频");
    pickLibBtn.type = "button";
    pickLibBtn.addEventListener("click", () => {
        openAssetPicker({
            kind: "audio",
            title: "选择音频文件挂载到当前位置",
            onPick: async (asset) => {
                await call("/waxa/projects/audio_cues", {
                    json: {
                        action: "create",
                        project_id: proj.id,
                        episode_id: ep.id,
                        scope_type: scopeType,
                        scope_key: scopeKey || "",
                        role: roleSel.value,
                        asset_id: asset.id,
                        title: titleIn.value.trim() || asset.title || asset.name || "音频",
                    },
                });
                titleIn.value = "";
                flash("已挂载音频", "success");
                await reloadProject();
                renderList();
            },
        });
    });
    btnRow.append(pickLibBtn);
    addBox.append(btnRow);

    bd.append(listWrap, addBox);
    const ft = element("div", "waxa-studio-modal-foot");
    const doneBtn = element("button", "waxa-studio-btn", T.close);
    doneBtn.type = "button";
    doneBtn.addEventListener("click", close);
    ft.append(doneBtn);

    mod.append(hd, bd, ft);
    back.append(mod);
    back.addEventListener("click", (ev) => { if (ev.target === back) close(); });
    document.body.append(back);
}

function openImportScriptModal(proj, ep) {
    const back = element("div", "waxa-studio-modal-back");
    const mod = element("div", "waxa-studio-modal");
    mod.style.maxWidth = "640px";
    const close = () => back.remove();

    const hd = element("div", "waxa-studio-modal-head");
    hd.append(element("h3", "", `导入分镜表 · ${ep.code} ${ep.title}`));
    const xb = element("button", "waxa-studio-iconbtn", "×");
    xb.type = "button";
    xb.addEventListener("click", close);
    hd.append(xb);

    const bd = element("div", "waxa-studio-modal-body");
    bd.append(
        element(
            "div",
            "waxa-studio-hint",
            "粘贴 Markdown（标题+列表或表格）、CSV 或 JSON 分镜脚本，将自动批量生成空镜占位骨架（含提示词、台词与参考资产关联）。",
        ),
    );
    const ta = element("textarea", "waxa-studio-textarea");
    ta.rows = 12;
    ta.style.cssText = "width:100%;margin-top:10px;font-family:monospace;font-size:12px;";
    ta.placeholder = [
        "# 第一幕",
        "## SCN 1",
        "- [全景][4s] 雨夜古宅外景 | prompt: cinematic rainy night ancient mansion | dialogue: 旁白：那年冬天 | refs: 古宅",
        "- [近景][3s] 主角推开木门 | prompt: close up pushing wooden door | refs: 主角",
    ].join("\n");
    bd.append(ta);

    const ft = element("div", "waxa-studio-modal-foot");
    const cBtn = element("button", "waxa-studio-btn", T.cancel);
    cBtn.type = "button";
    cBtn.addEventListener("click", close);
    const okBtn = element("button", "waxa-studio-btn is-primary", "批量生成空镜骨架");
    okBtn.type = "button";
    okBtn.addEventListener("click", async () => {
        const text = ta.value.trim();
        if (!text) {
            flash("请先粘贴分镜脚本内容", "error");
            return;
        }
        okBtn.disabled = true;
        try {
            const res = await call("/waxa/projects/import_script", {
                json: { project_id: proj.id, episode_id: ep.id, text },
            });
            close();
            flash(`已导入 ${res.created_count || 0} 个空镜骨架（${res.format || ""}）`, "success");
            await reloadProject();
        } catch (err) {
            flash(err.message || "导入分镜表失败", "error");
            okBtn.disabled = false;
        }
    });
    ft.append(cBtn, okBtn);
    mod.append(hd, bd, ft);
    back.append(mod);
    back.addEventListener("click", (ev) => { if (ev.target === back) close(); });
    document.body.append(back);
}

let openShotMenuEl = null;

function closeShotCardMenu() {
    if (openShotMenuEl) {
        openShotMenuEl.remove();
        openShotMenuEl = null;
    }
    for (const el of document.querySelectorAll(".waxa-studio-cardmenu")) el.remove();
}

function openShotCardMenu(anchorOrEvent, proj, ep, shot, clipNum) {
    const isElementAnchor = anchorOrEvent && typeof anchorOrEvent.getBoundingClientRect === "function";
    const anchorTag = isElementAnchor ? (anchorOrEvent.dataset?.menuAnchor || "card") : "context";
    const wasSame = isElementAnchor && openShotMenuEl && openShotMenuEl.dataset.shotId === shot.id && openShotMenuEl.dataset.anchor === anchorTag;
    closeShotCardMenu();
    if (wasSame) return;

    const menu = element("div", "waxa-studio-cardmenu");
    menu.dataset.shotId = shot.id;
    menu.dataset.anchor = anchorTag;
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

    const addSep = () => menu.append(element("div", "waxa-studio-cardmenu-sep"));

    const media = shot.media || null;
    const mediaAid = shot.asset_id || media?.asset_id || "";
    const mediaUrl = media?.url || "";
    const mediaKind = String(media?.kind || "").toLowerCase();

    if (mediaUrl) {
        addMenuItem("预览 / 资产详情", "", () => {
            const epShots = currentShots();
            const entries = epShots
                .filter((s) => s.media && !s.media.missing && s.media.url && s.media.kind !== "audio")
                .map((s) => ({
                    shotId: s.id,
                    assetId: s.asset_id || s.media?.asset_id || "",
                    media: s.media,
                    title: s.title || s.media?.name || s.code || "",
                }));
            const idx = Math.max(0, entries.findIndex((e) => e.shotId === shot.id));
            openAssetDetailLightbox({
                entries: entries.length ? entries : [{ shotId: shot.id, assetId: mediaAid, media, title: shot.title || media?.name || `Clip ${clipNum}` }],
                index: idx,
                call,
                element,
                flash,
                onNavigate: (entry) => {
                    if (entry?.shotId && state.selectedShotId !== entry.shotId) {
                        state.selectedShotId = entry.shotId;
                        state.previewVer = null;
                        paint();
                    }
                },
            });
        });
        addMenuItem("新标签页打开源文件", "", () => {
            window.open(mediaUrl, "_blank", "noopener");
        });
    }
    if (mediaAid && ["image", "video"].includes(mediaKind)) {
        if (mediaUrl) addSep();
        addMenuItem("复制提示词", "", async () => {
            const meta = await call(`/waxa/assets/meta?id=${encodeURIComponent(mediaAid)}`);
            const prompt = String(meta?.prompt || "").trim();
            if (!prompt) {
                flash("该资产未记录提示词", "error");
                return;
            }
            await navigator.clipboard.writeText(prompt);
            flash("已复制提示词", "success");
        });
        addMenuItem("载入工作流", "", () =>
            sendAssetWorkflowToComfyUI(mediaAid, {
                onStatus: (msg, level) => flash(msg, level === "error" ? "error" : "success"),
            }),
        );
        if (mediaKind === "image") {
            addMenuItem("导出工作流 JSON", "", async () => {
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
                a.download = `${String(shot.title || media?.name || "workflow").replace(/\.[^.]+$/, "")}.json`;
                document.body.append(a);
                a.click();
                a.remove();
            });
        }
    }
    if (mediaUrl || mediaAid) addSep();
    if (mediaAid) {
        addMenuItem("编辑标签", "", async () => {
            const raw = await openPromptModal({
                title: `为「${shot.title || shot.code || `Clip ${clipNum}`}」添加标签`,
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
        });
    }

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
    addMenuItem(shot.finalized ? "未定稿" : "定稿", "", async () => {
        const nextFinalized = !shot.finalized;
        await call("/waxa/projects/shots", {
            json: {
                action: "update",
                project_id: proj.id,
                shot_id: shot.id,
                finalized: nextFinalized,
            },
        });
        state.mobileDetailOpen = false;
        flash(nextFinalized ? "已定稿" : "已切换为未定稿", "success");
        await reloadProject();
    });
    addSep();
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
        const ok = await openConfirmModal({
            title: `${T.remove}片段`,
            message: `确定从剧集中${T.remove}片段「${shot.title || shot.code}」？`,
            confirmLabel: T.remove,
            danger: true,
        });
        if (!ok) return;
        await call("/waxa/projects/shots", {
            json: { action: "delete_batch", project_id: proj.id, shot_ids: [shot.id] },
        });
        state.mobileDetailOpen = false;
        flash(`已${T.remove}片段`, "success");
        await reloadProject();
    });

    menu.style.position = "fixed";
    menu.style.zIndex = "120";
    document.body.append(menu);
    const mw = menu.offsetWidth || 168;
    const mh = menu.offsetHeight || 220;
    let left;
    let top;
    if (isElementAnchor) {
        const rect = anchorOrEvent.getBoundingClientRect();
        left = Math.max(8, Math.min(window.innerWidth - mw - 8, rect.right - mw));
        top = rect.bottom + 6 + mh > window.innerHeight
            ? Math.max(8, Math.round(rect.top - mh - 6))
            : Math.round(rect.bottom + 6);
    } else {
        const cx = Number(anchorOrEvent?.clientX || 16);
        const cy = Number(anchorOrEvent?.clientY || 16);
        left = Math.max(8, Math.min(window.innerWidth - mw - 8, cx));
        top = cy + mh > window.innerHeight ? Math.max(8, Math.round(cy - mh)) : Math.round(cy);
    }
    menu.style.left = `${Math.round(left)}px`;
    menu.style.right = "auto";
    menu.style.top = `${top}px`;
    openShotMenuEl = menu;
}

function groupKey(level, act, scene) {
    return level === "act" ? `act||${act}` : `scene||${act}||${scene}`;
}

function toggleCollapse(key) {
    if (state.collapsedGroups.has(key)) state.collapsedGroups.delete(key);
    else state.collapsedGroups.add(key);
    try {
        window.localStorage?.setItem("waxa_collapsed_groups", JSON.stringify([...state.collapsedGroups]));
    } catch {}
    paint();
}

function toggleFocus(group) {
    const same =
        state.focusGroup &&
        state.focusGroup.level === group.level &&
        state.focusGroup.act === group.act &&
        state.focusGroup.scene === group.scene;
    state.focusGroup = same ? null : group;
    paint();
}

function openGroupMenu(anchorBtn, proj, ep, level, act, scene, groupShots) {
    const key = groupKey(level, act, scene);
    const wasSame = openShotMenuEl && openShotMenuEl.dataset.groupKey === key;
    closeShotCardMenu();
    if (wasSame) return;
    const menu = element("div", "waxa-studio-cardmenu");
    menu.dataset.groupKey = key;
    const ids = groupShots.map((s) => s.id);
    const isAct = level === "act";
    const scopeLabel = isAct ? act : `${act} · ${scene}`;
    const focused =
        state.focusGroup &&
        state.focusGroup.level === level &&
        state.focusGroup.act === act &&
        state.focusGroup.scene === scene;

    const addItem = (label, cls, handler) => {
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

    addItem(focused ? "退出专注模式" : "专注模式", "", () => toggleFocus({ level, act, scene }));
    addItem("移动到…", "", () => {
        openPlaceModal({
            projectId: proj.id,
            episodeId: ep.id,
            shotIds: ids,
            mode: "move",
            level,
            defaultAct: act,
            defaultScene: scene,
            defaultClip: 1,
        });
    });
    addItem("复制到…", "", () => {
        openPlaceModal({
            projectId: proj.id,
            episodeId: ep.id,
            shotIds: ids,
            mode: "copy",
            level,
            defaultAct: act,
            defaultScene: scene,
            defaultClip: 1,
        });
    });
    addItem("解散", "", async () => {
        const ok = await openConfirmModal({
            title: `解散${isAct ? "幕" : "场景"}`,
            message: `确定解散「${scopeLabel}」？其内片段将并入上一${isAct ? "幕" : "场景"}，并自动重排编号。`,
            confirmLabel: "解散",
        });
        if (!ok) return;
        await call("/waxa/projects/shots", {
            json: { action: "dissolve_group", project_id: proj.id, episode_id: ep.id, level, act, scene },
        });
        flash("已解散并重新编号", "success");
        await reloadProject();
    });
    addItem("导出 XML (Resolve / Premiere)", "", async () => {
        const res = await call("/waxa/projects/export", {
            json: { project_id: proj.id, episode_id: ep.id, format: "fcp7_xml", act, scene },
        });
        flash(res.hint || "导出成功", "success");
        if (res.url) {
            const a = document.createElement("a");
            a.href = res.url;
            a.download = res.filename || "export";
            a.click();
        }
    });
    addItem("归档", "", async () => {
        const ok = await openConfirmModal({
            title: `归档${isAct ? "幕" : "场景"}`,
            message: `归档「${scopeLabel}」内 ${ids.length} 个片段？被改过的片段进入归档区，初始空占位将直接移除。`,
            confirmLabel: "归档",
        });
        if (!ok) return;
        const res = await call("/waxa/projects/shots", {
            json: { action: "archive_group", project_id: proj.id, episode_id: ep.id, level, act, scene },
        });
        flash(`已归档 ${res?.archived ?? 0} 个片段，移除空占位 ${res?.deleted ?? 0} 个`, "success");
        await reloadProject();
    });
    addItem("删除", "is-danger", async () => {
        const ok = await openConfirmModal({
            title: `删除${isAct ? "幕" : "场景"}`,
            message: `确定删除「${scopeLabel}」内 ${ids.length} 个片段？分镜将从项目移除，素材仍保留在资产库。`,
            confirmLabel: "删除",
            danger: true,
        });
        if (!ok) return;
        const res = await call("/waxa/projects/shots", {
            json: { action: "delete_group", project_id: proj.id, episode_id: ep.id, level, act, scene },
        });
        flash(`已删除 ${res?.removed ?? 0} 个片段`, "success");
        await reloadProject();
    });

    const rect = anchorBtn.getBoundingClientRect();
    menu.style.position = "fixed";
    menu.style.right = `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`;
    menu.style.left = "auto";
    menu.style.zIndex = "120";
    document.body.append(menu);
    const mh = menu.offsetHeight || 220;
    const top = rect.bottom + 6 + mh > window.innerHeight
        ? Math.max(8, Math.round(rect.top - mh - 6))
        : Math.round(rect.bottom + 6);
    menu.style.top = `${top}px`;
    openShotMenuEl = menu;
}

function paintTimelineTab(host) {
    if (state._timelineKeyHandler) {
        window.removeEventListener("keydown", state._timelineKeyHandler);
        state._timelineKeyHandler = null;
    }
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
    let playToken = 0;

    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal waxa-studio-player-modal");
    modal.setAttribute("role", "dialog");

    const stopStageMedia = () => {
        for (const el of stage.querySelectorAll("video, audio")) {
            try {
                el.pause();
                el.removeAttribute("src");
                el.load();
            } catch {}
        }
    };

    const closeModal = () => {
        playToken += 1;
        window.clearTimeout(imgTimer);
        stopStageMedia();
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
        const myToken = ++playToken;
        let didAdvance = false;
        curIdx = idx;
        const shot = playable[curIdx];
        counterEl.textContent = `${curIdx + 1} / ${playable.length}`;
        prevBtn.disabled = curIdx <= 0;
        nextBtn.disabled = curIdx >= playable.length - 1;

        for (let i = 0; i < itemEls.length; i += 1) {
            itemEls[i].classList.toggle("is-playing", i === curIdx);
        }
        itemEls[curIdx]?.scrollIntoView({ block: "nearest", behavior: "smooth" });

        stopStageMedia();
        stage.replaceChildren();
        const prevPlayShot = curIdx > 0 ? playable[curIdx - 1] : null;
        let tin = Math.max(0, Number(shot.trim_in_sec || 0));
        const curLtGid = String(shot.long_take_group_id || "").trim();
        if (curLtGid && prevPlayShot && String(prevPlayShot.long_take_group_id || "").trim() === curLtGid) {
            const ov = Number(shot.splice_overlap_frames ?? 22);
            if (Number.isFinite(ov) && ov > 0) tin = Math.max(tin, ov / 24.0);
        }
        const rawOut = Number(shot.trim_out_sec || 0);
        const fullDur = Math.max(0.5, Number(shot.seconds || 5));
        const effOut = rawOut > tin ? Math.min(rawOut, fullDur) : fullDur;
        infoLabel.textContent = `${shot.title || shot.code || ""} · ${Math.max(0.1, effOut - tin).toFixed(1)}s`;

        const advance = () => {
            if (myToken !== playToken || didAdvance) return;
            didAdvance = true;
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
            let hasExplicitTrimOut = rawOut > tin;

            video.addEventListener("loadedmetadata", () => {
                if (myToken !== playToken) return;
                if (video.duration && Number.isFinite(video.duration)) {
                    if (rawOut > tin && rawOut < video.duration - 0.08) {
                        boundOut = rawOut;
                        hasExplicitTrimOut = true;
                    } else {
                        boundOut = video.duration;
                        hasExplicitTrimOut = false;
                    }
                    infoLabel.textContent = `${shot.title || shot.code || ""} · ${Math.max(0.1, boundOut - tin).toFixed(1)}s`;
                }
                if (tin > 0) {
                    try { video.currentTime = tin; } catch {}
                }
            });
            video.addEventListener("timeupdate", () => {
                if (myToken !== playToken || didAdvance || !hasExplicitTrimOut) return;
                if ((video.currentTime || 0) >= boundOut - 0.04) {
                    video.pause();
                    advance();
                }
            });
            video.addEventListener("ended", advance);
            video.addEventListener("play", () => { if (myToken === playToken) playPauseBtn.textContent = "⏸ 暂停"; });
            video.addEventListener("pause", () => { if (myToken === playToken) playPauseBtn.textContent = "▶ 继续"; });
            stage.append(video);
            playPauseBtn.onclick = () => {
                if (curIdx === playable.length - 1 && (video.ended || (hasExplicitTrimOut && (video.currentTime || 0) >= boundOut - 0.06))) {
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
            audio.addEventListener("play", () => { if (myToken === playToken) playPauseBtn.textContent = "⏸ 暂停"; });
            audio.addEventListener("pause", () => { if (myToken === playToken) playPauseBtn.textContent = "▶ 继续"; });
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
        const prevPl = idx > 0 ? playable[idx - 1] : null;
        let tin = Math.max(0, Number(shot.trim_in_sec || 0));
        const plGid = String(shot.long_take_group_id || "").trim();
        if (plGid && prevPl && String(prevPl.long_take_group_id || "").trim() === plGid) {
            const ov = Number(shot.splice_overlap_frames ?? 22);
            if (Number.isFinite(ov) && ov > 0) tin = Math.max(tin, ov / 24.0);
        }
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
                const last = shots[shots.length - 1];
                const lastAct = (last?.act || "第一幕").trim() || "第一幕";
                const lastScene = (last?.scene || "SCN 1").trim() || "SCN 1";
                const lastSceneMatch = lastScene.match(/(\d+)/);
                const lastActNum = Math.max(1, parseActNum(lastAct));
                const lastSceneNum = lastSceneMatch ? Number(lastSceneMatch[1]) || 1 : 1;
                const lastClipNum = last
                    ? shots.filter((s) => (s.act || "第一幕") === lastAct && (s.scene || "SCN 1") === lastScene).length + 1
                    : 1;
                openAssetPicker({
                    kind: "all",
                    title: "从资产库导入分镜 (Clip)",
                    multiple: true,
                    showDateRange: true,
                    showStoryboardImport: true,
                    importProjectId: proj.id,
                    importEpisodeId: ep.id,
                    defaultAct: lastActNum,
                    defaultScene: lastSceneNum,
                    defaultClip: lastClipNum,
                    onPick: async (assets, _category, pos = null) => {
                        const list = Array.isArray(assets) ? assets : [assets];
                        if (!list.length) return;
                        const payload = {
                            project_id: proj.id,
                            episode_id: ep.id,
                            target_kind: "shot",
                            asset_ids: list.map((a) => a.id),
                        };
                        if (pos) {
                            payload.act = String(pos.act);
                            payload.scene = String(pos.scene);
                            payload.clip = pos.clip;
                        }
                        await call("/waxa/projects/clips", {
                            json: payload,
                        });
                        flash(
                            pos?.act === 0
                                ? `已导入 ${list.length} 个已归档分镜`
                                : `已导入 ${list.length} 个分镜`,
                            "success",
                        );
                        await reloadProject();
                    },
                });
            },
        },
        {
            text: "导入分镜表 (MD/CSV/JSON)",
            onClick: () => {
                if (!ep) return;
                openImportScriptModal(proj, ep);
            },
        },
        {
            text: "整理分镜到文件夹",
            onClick: () => {
                if (!ep) return;
                openReconcileModal(proj, ep, "organize");
            },
        },
        {
            text: "按时间轴规范化重排",
            onClick: () => {
                if (!ep) return;
                openNormalizeModal(proj, ep);
            },
        },
        {
            text: "扫描文件夹改动",
            onClick: () => {
                if (!ep) return;
                openReconcileModal(proj, ep, "scan");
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
                const ok = await openConfirmModal({
                    title: "一键清理重复分镜",
                    message: `检测到 ${dupIds.length} 个重复导入的分镜（保留首次出现的分镜），确认一键移除？`,
                    confirmLabel: "一键移除",
                    danger: true,
                });
                if (!ok) return;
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
        const validShots = shots
            .filter((s) => s.asset_id && s.media && !s.media.missing && (s.media.kind === "video" || s.media.kind === "image"));
        const videoClips = validShots.map((s, idx) => {
            if (s.media.kind === "image") {
                return { id: s.asset_id, in: 0, out: 0, duration: Number(s.seconds) || 2.5 };
            }
            const prevS = idx > 0 ? validShots[idx - 1] : null;
            let tin = Math.max(0, Number(s.trim_in_sec) || 0);
            const gid = String(s.long_take_group_id || "").trim();
            if (gid && prevS && String(prevS.long_take_group_id || "").trim() === gid) {
                const ov = Number(s.splice_overlap_frames ?? 22);
                if (Number.isFinite(ov) && ov > 0) tin = Math.max(tin, ov / 24.0);
            }
            return { id: s.asset_id, in: Number(tin.toFixed(4)), out: Number(s.trim_out_sec) || 0 };
        });
        if (videoClips.length < 2) {
            flash("导出成片至少需要 2 段可用视频/图片片段", "error");
            return;
        }
        try {
            const note = await openPromptModal({
                title: "导出成片 (MP4)",
                label: "成片备注（可留空，如：抖音古风bgm版）",
                placeholder: "留空则自动命名为 v1.mp4 / v2.mp4",
                defaultValue: "",
                confirmLabel: "开始导出",
                allowEmpty: true,
            });
            if (note === null) return;
            flash(`正在提交成片渲染（共 ${videoClips.length} 段）…`, "info");
            const started = await call("/waxa/video/stitch", {
                json: {
                    clips: videoClips,
                    fit: "contain",
                    audio: true,
                    project_id: proj.id,
                    episode_id: ep.id,
                    note: note.trim(),
                },
            });
            const jobId = started.job;
            if (!jobId) throw new Error("未获取到渲染任务 ID");
            while (true) {
                await new Promise((r) => window.setTimeout(r, 900));
                const prog = await call(`/waxa/video/progress?job=${encodeURIComponent(jobId)}`);
                if (prog.state === "done") {
                    flash("成片导出完成并已写入成片记录！", "success");
                    if (prog.url) {
                        const a = document.createElement("a");
                        a.href = prog.url;
                        a.download = prog.result?.filename || `${ep.code || "episode"}.mp4`;
                        a.click();
                    }
                    await reloadProject();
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
    const validIds = new Set([...shots, ...archived].map((s) => s.id));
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
    const restoreBatchBtn = element("button", "waxa-studio-btn is-primary", "批量启用");
    restoreBatchBtn.type = "button";
    const finalizeBatchBtn = element("button", "waxa-studio-btn", "定稿");
    finalizeBatchBtn.type = "button";
    const archiveBatchBtn = element("button", "waxa-studio-btn", "归档");
    archiveBatchBtn.type = "button";
    const removeBatchBtn = element("button", "waxa-studio-btn is-danger", "");
    removeBatchBtn.type = "button";
    batchActions.append(selectAllShotsBtn, clearShotsBtn, mergeVerBtn, moveBatchBtn, copyBatchBtn, restoreBatchBtn, finalizeBatchBtn, archiveBatchBtn, removeBatchBtn);
    batchBar.append(batchText, batchActions);
    host.append(batchBar);

    const shotCardMap = new Map();
    const shotTargetMap = new Map();
    const archivedIdSet = new Set(archived.map((s) => s.id));
    const syncShotBatchBar = () => {
        const count = state.selectedShotIds.size;
        const archivedSelCount = [...state.selectedShotIds].filter((id) => archivedIdSet.has(id)).length;
        const activeMulti = state.multiSelectMode || count > 0;
        batchBar.hidden = !activeMulti;
        mergeVerBtn.hidden = count < 2;
        moveBatchBtn.disabled = count === 0;
        copyBatchBtn.disabled = count === 0;
        restoreBatchBtn.hidden = archivedSelCount === 0;
        restoreBatchBtn.textContent = archivedSelCount > 0 ? `批量启用 (${archivedSelCount})` : "批量启用";
        const selectedActive = [...state.selectedShotIds]
            .map((id) => shots.find((s) => s.id === id))
            .filter(Boolean);
        const allSelectedFinalized = selectedActive.length > 0 && selectedActive.every((s) => s.finalized);
        finalizeBatchBtn.textContent = allSelectedFinalized ? "未定稿" : "定稿";
        finalizeBatchBtn.disabled = selectedActive.length === 0;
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
        const ok = await openConfirmModal({
            title: "合并为多版本分镜",
            message: `确定将选中的 ${ids.length} 个分镜合并为 1 个多版本分镜？（原资产文件保留）`,
            confirmLabel: "确认合并",
        });
        if (!ok) return;
        const res = await call("/waxa/projects/shots", {
            json: { action: "merge_versions", project_id: proj.id, shot_ids: ids },
        });
        state.selectedShotIds.clear();
        state.lastShotIdx = -1;
        if (res.shot_id) state.selectedShotId = res.shot_id;
        flash(`已合并为多版本分镜（共 ${res.versions || ids.length} 个版本）`, "success");
        await reloadProject();
    });
    restoreBatchBtn.addEventListener("click", async () => {
        const ids = [...state.selectedShotIds].filter((id) => archivedIdSet.has(id));
        if (!ids.length) return;
        await call("/waxa/projects/shots", {
            json: { action: "archive_batch", project_id: proj.id, shot_ids: ids, archived: false },
        });
        state.selectedShotIds.clear();
        state.lastShotIdx = -1;
        flash(`已恢复启用 ${ids.length} 个片段`, "success");
        await reloadProject();
    });
    finalizeBatchBtn.addEventListener("click", async () => {
        const selectedActive = [...state.selectedShotIds]
            .map((id) => shots.find((s) => s.id === id))
            .filter(Boolean);
        if (!selectedActive.length) return;
        const allFinalized = selectedActive.every((s) => s.finalized);
        const nextFinalized = !allFinalized;
        const ids = selectedActive.map((s) => s.id);
        await call("/waxa/projects/shots", {
            json: { action: "finalize_batch", project_id: proj.id, shot_ids: ids, finalized: nextFinalized },
        });
        state.selectedShotIds.clear();
        state.lastShotIdx = -1;
        flash(nextFinalized ? `已定稿 ${ids.length} 个片段` : `已设为未定稿 ${ids.length} 个片段`, "success");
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
        const ok = await openConfirmModal({
            title: "批量移除分镜",
            message: T.confirmDelShots.replace("{n}", String(ids.length)),
            confirmLabel: "批量移除",
            danger: true,
        });
        if (!ok) return;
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
        const allSelectable = [...shots, ...archived];
        const dragShot = allSelectable.find((s) => s.id === draggedShotId);
        let movingIds = state.selectedShotIds.has(draggedShotId) && state.selectedShotIds.size > 1
            ? allSelectable.filter((s) => state.selectedShotIds.has(s.id)).map((s) => s.id)
            : [draggedShotId];
        if (zone !== "merge" && dragShot?.long_take_group_id) {
            const gid = dragShot.long_take_group_id;
            const groupIds = shots.filter((s) => s.long_take_group_id === gid).map((s) => s.id);
            if (groupIds.length > 1) {
                movingIds = [...new Set([...groupIds, ...movingIds])];
                movingIds = shots.filter((s) => movingIds.includes(s.id)).map((s) => s.id);
            }
        }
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

    const epAudioCues = (proj.audio_cues || []).filter((c) => c.episode_id === ep.id);
    const focus = state.focusGroup;
    for (const actGroup of actGroups) {
        if (focus && focus.level === "act" && actGroup.name !== focus.act) continue;
        if (focus && focus.level === "scene" && actGroup.name !== focus.act) continue;
        const actKey = groupKey("act", actGroup.name, "");
        const actCollapsed = state.collapsedGroups.has(actKey);
        const actBox = element("section", `waxa-studio-act${actCollapsed ? " is-collapsed" : ""}`);
        const actHead = element("div", "waxa-studio-act-head");
        const actChev = element("span", "waxa-studio-group-chevron", actCollapsed ? "▸" : "▾");
        actChev.addEventListener("click", (e) => {
            e.stopPropagation();
            toggleCollapse(actKey);
        });
        const actCueCount = epAudioCues.filter((c) => c.scope_type === "act" && c.scope_key === actGroup.name).length;
        const actAudioBtn = element("button", "waxa-studio-head-audio", actCueCount ? `🎵 ${actCueCount}` : "🎵");
        actAudioBtn.type = "button";
        actAudioBtn.title = `管理「${actGroup.name}」的 BGM / 音效`;
        actAudioBtn.style.marginLeft = "auto";
        actAudioBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            openAudioCueModal(proj, ep, {
                scopeType: "act",
                scopeKey: actGroup.name,
                scopeTitle: `${actGroup.name} · 音频挂载`,
            });
        });
        const actMore = element("button", "waxa-studio-head-more", "⋯");
        actMore.type = "button";
        actMore.title = `「${actGroup.name}」操作`;
        actMore.addEventListener("click", (e) => {
            e.stopPropagation();
            openGroupMenu(
                actMore,
                proj,
                ep,
                "act",
                actGroup.name,
                "",
                actGroup.scenes.flatMap((sc) => sc.items.map((i) => i.shot)),
            );
        });
        actHead.addEventListener("click", () => toggleCollapse(actKey));
        actHead.addEventListener("dblclick", () => toggleFocus({ level: "act", act: actGroup.name, scene: "" }));
        actHead.append(
            actChev,
            element("span", "waxa-studio-act-badge", actGroup.name),
            element("span", "waxa-studio-act-stats", `${actGroup.scenes.length} 场景 · ${actGroup.count} 片段 · ${actGroup.totalSec.toFixed(1)}s`),
            actAudioBtn,
            actMore,
        );
        actBox.append(actHead);

        for (const sceneGroup of actGroup.scenes) {
            if (focus && focus.level === "scene" && !(focus.act === actGroup.name && focus.scene === sceneGroup.name)) continue;
            const sceneKey = groupKey("scene", actGroup.name, sceneGroup.name);
            const sceneKeyCue = `${actGroup.name}||${sceneGroup.name}`;
            const scnCollapsed = state.collapsedGroups.has(sceneKey);
            const sceneBox = element("div", `waxa-studio-scene${scnCollapsed ? " is-collapsed" : ""}`);
            const sceneHead = element("div", "waxa-studio-scene-head");
            const scnChev = element("span", "waxa-studio-group-chevron", scnCollapsed ? "▸" : "▾");
            scnChev.addEventListener("click", (e) => {
                e.stopPropagation();
                toggleCollapse(sceneKey);
            });
            const scnCueCount = epAudioCues.filter((c) => c.scope_type === "scene" && c.scope_key === sceneKeyCue).length;
            const scnAudioBtn = element("button", "waxa-studio-head-audio", scnCueCount ? `🎵 ${scnCueCount}` : "🎵");
            scnAudioBtn.type = "button";
            scnAudioBtn.title = `管理「${actGroup.name} · ${sceneGroup.name}」的 BGM / 音效`;
            scnAudioBtn.style.marginLeft = "auto";
            scnAudioBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                openAudioCueModal(proj, ep, {
                    scopeType: "scene",
                    scopeKey: sceneKeyCue,
                    scopeTitle: `${actGroup.name} · ${sceneGroup.name} · 音频挂载`,
                });
            });
            const scnMore = element("button", "waxa-studio-head-more", "⋯");
            scnMore.type = "button";
            scnMore.title = `「${actGroup.name} · ${sceneGroup.name}」操作`;
            scnMore.addEventListener("click", (e) => {
                e.stopPropagation();
                openGroupMenu(
                    scnMore,
                    proj,
                    ep,
                    "scene",
                    actGroup.name,
                    sceneGroup.name,
                    sceneGroup.items.map((i) => i.shot),
                );
            });
            sceneHead.addEventListener("click", () => toggleCollapse(sceneKey));
            sceneHead.addEventListener("dblclick", () => toggleFocus({ level: "scene", act: actGroup.name, scene: sceneGroup.name }));
            sceneHead.append(
                scnChev,
                element("span", "waxa-studio-scene-badge", sceneGroup.name),
                element("span", "waxa-studio-scene-stats", `${sceneGroup.items.length} 片段 · ${sceneGroup.totalSec.toFixed(1)}s`),
                scnAudioBtn,
                scnMore,
            );
            sceneBox.append(sceneHead);

            const grid = element("div", "waxa-studio-scene-grid");
            let activeLtGroupEl = null;
            let activeLtGid = "";
            sceneGroup.items.forEach(({ shot, globalIdx: idx, clipNum }, itemPos) => {
                const prevShot = itemPos > 0 ? sceneGroup.items[itemPos - 1].shot : null;
                const nextShot = itemPos < sceneGroup.items.length - 1 ? sceneGroup.items[itemPos + 1].shot : null;
                const gid = String(shot.long_take_group_id || "");
                const linkedLeft = Boolean(gid && prevShot && prevShot.long_take_group_id === gid);
                const linkedRight = Boolean(gid && nextShot && nextShot.long_take_group_id === gid);
                const inLtGroup = linkedLeft || linkedRight;
                const ltClasses = inLtGroup
                    ? ` is-lt-member${!linkedLeft ? " is-lt-start" : (!linkedRight ? " is-lt-end" : " is-lt-mid")}`
                    : "";
                const card = element(
                    "article",
                    `waxa-studio-shot-card${shot.id === state.selectedShotId ? " is-selected" : ""}${shot.finalized ? " is-finalized" : ""}${ltClasses}`,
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
                card.addEventListener("contextmenu", (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    openShotCardMenu(e, proj, ep, shot, clipNum);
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
                if (inLtGroup) {
                    if (!activeLtGroupEl || activeLtGid !== gid) {
                        let spanCount = 1;
                        for (let k = itemPos + 1; k < sceneGroup.items.length; k += 1) {
                            if (String(sceneGroup.items[k].shot.long_take_group_id || "") === gid) spanCount += 1;
                            else break;
                        }
                        activeLtGroupEl = element("div", "waxa-lt-group");
                        activeLtGroupEl.style.setProperty("--lt-span", String(spanCount));
                        activeLtGid = gid;
                        grid.append(activeLtGroupEl);
                    }
                    activeLtGroupEl.append(card);
                } else {
                    activeLtGroupEl = null;
                    activeLtGid = "";
                    grid.append(card);
                }

                // Hover splitter (desktop) & rail "+" button (mobile) between consecutive clips
                if (itemPos < sceneGroup.items.length - 1) {
                    const doInsertAfter = () => {
                        openAssetPicker({
                            kind: "all",
                            multiple: true,
                            importProjectId: proj.id,
                            importEpisodeId: ep.id,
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
                                    if (linkedRight && gid) {
                                        for (const newSid of res.shot_ids) {
                                            await call("/waxa/projects/shots", {
                                                json: { action: "update", project_id: proj.id, shot_id: newSid, long_take_group_id: gid },
                                            });
                                        }
                                    }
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
                                ...(linkedRight && gid ? { long_take_group_id: gid } : {}),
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

                    const doToggleLongTake = async () => {
                        if (!nextShot) return;
                        await call("/waxa/projects/shots", {
                            json: {
                                action: linkedRight ? "unlink_long_take" : "link_long_take",
                                project_id: proj.id,
                                episode_id: ep.id,
                                left_shot_id: shot.id,
                                right_shot_id: nextShot.id,
                            },
                        });
                        flash(linkedRight ? "已断开连续长镜头" : "已设为连续长镜头", "success");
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
                        if (linkedRight) {
                            addOpt("✂ 断开长镜头", doToggleLongTake);
                        } else {
                            addOpt("🔗 连续长镜头", doToggleLongTake);
                            addOpt("+ 划分场景 (SCN)", () => doSplit(shot.id, "scene"));
                            addOpt("+ 划分幕次 (ACT)", () => doSplit(shot.id, "act"));
                        }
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

                    const splitter = element("div", `waxa-studio-splitter${linkedRight ? " is-lt-inner" : ""}`);
                    const railPlus = element("button", "waxa-studio-rail-plus", "+");
                    railPlus.type = "button";
                    railPlus.title = linkedRight ? "在长镜头内插入或断开长镜头" : "在此处插入分镜、连接长镜头或划分场景/幕次";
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
                    if (linkedRight) {
                        const unlinkBtn = element("button", "waxa-studio-splitter-btn", "✂ 断开长镜头");
                        unlinkBtn.type = "button";
                        unlinkBtn.title = "在此处断开连续长镜头";
                        unlinkBtn.addEventListener("click", (e) => {
                            e.stopPropagation();
                            void doToggleLongTake();
                        });
                        bar.append(insertEmptyBtn, insertBtn, unlinkBtn);
                    } else {
                        const linkBtn = element("button", "waxa-studio-splitter-btn", "🔗 连续长镜头");
                        linkBtn.type = "button";
                        linkBtn.title = "将前后两个分镜连接为连续长镜头（Agent 将采用尾帧接片连续生成）";
                        linkBtn.addEventListener("click", (e) => {
                            e.stopPropagation();
                            void doToggleLongTake();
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
                        bar.append(insertEmptyBtn, insertBtn, linkBtn, splitScnBtn, splitActBtn);
                    }
                    splitter.append(railPlus, bar);
                    card.append(splitter);
                }
                if (!linkedRight) {
                    activeLtGroupEl = null;
                    activeLtGid = "";
                }
            });
            sceneBox.append(grid);
            actBox.append(sceneBox);
        }
        strip.append(actBox);
    }

    if (focus) {
        const focusBar = element("div", "waxa-studio-focus-bar");
        const focusLabel = focus.level === "act" ? `专注：${focus.act}` : `专注：${focus.act} · ${focus.scene}`;
        focusBar.append(element("span", "waxa-studio-focus-label", focusLabel));
        const exitBtn = element("button", "waxa-studio-btn", "退出专注");
        exitBtn.type = "button";
        exitBtn.addEventListener("click", () => toggleFocus(focus));
        focusBar.append(exitBtn);
        strip.append(focusBar);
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
            shotCardMap.set(shot.id, card);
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
                    const ok = await openConfirmModal({
                        title: `${T.remove}已归档片段`,
                        message: `确定从剧集中${T.remove}已归档片段「${shot.title || shot.code}」？`,
                        confirmLabel: T.remove,
                        danger: true,
                    });
                    if (!ok) return;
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

            const chk = element("button", "waxa-studio-shot-check", "");
            chk.type = "button";
            chk.title = "多选 / 批量启用";
            chk.addEventListener("pointerdown", (e) => e.stopPropagation());
            chk.addEventListener("click", (e) => {
                e.stopPropagation();
                if (state.selectedShotIds.has(shot.id)) state.selectedShotIds.delete(shot.id);
                else state.selectedShotIds.add(shot.id);
                syncShotBatchBar();
            });

            mediaBox.append(chk, moreBtn);
            mediaBox.append(element("span", "waxa-studio-shot-code", "已归档"));
            mediaBox.append(element("span", "waxa-studio-shot-dur", `${shot.seconds || 5}s`));

            const body = element("div", "waxa-studio-shot-body");
            body.append(element("div", "waxa-studio-shot-title", shot.title || `归档 ${aIdx + 1}`));
            body.append(element("div", "waxa-studio-shot-meta", `ACT 0 · ${shot.scene || "SCN 1"}`));
            card.append(mediaBox, body, dragHandle);
            card.addEventListener("click", (e) => {
                if (suppressShotClick) return;
                closeCardMenu();
                if (state.multiSelectMode || e.ctrlKey || e.metaKey) {
                    if (state.selectedShotIds.has(shot.id)) state.selectedShotIds.delete(shot.id);
                    else state.selectedShotIds.add(shot.id);
                    syncShotBatchBar();
                    return;
                }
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
            for (const s of [...shots, ...archived]) {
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

    // Keyboard shortcuts for the storyboard timeline: arrows move the selected
    // shot; M/C/A/D = Move/Copy/Archive/Delete; L = link long take; F = finalize toggle.
    const flatNavEntries = [];
    for (const ag of actGroups) {
        for (const sg of ag.scenes) {
            for (const it of sg.items) {
                flatNavEntries.push({
                    shot: it.shot,
                    actName: ag.name,
                    sceneName: sg.name,
                    clipNum: it.clipNum,
                    globalIdx: it.globalIdx,
                    sceneItems: sg.items,
                });
            }
        }
    }
    const allSelectableShots = [...shots, ...archived];
    const selectedAllShots = () => {
        const picked = [...state.selectedShotIds]
            .map((id) => allSelectableShots.find((s) => s.id === id))
            .filter(Boolean);
        if (picked.length) return picked;
        const cur = allSelectableShots.find((s) => s.id === state.selectedShotId);
        return cur ? [cur] : [];
    };
    const selectedActiveShots = () => {
        const activeIds = new Set(shots.map((s) => s.id));
        return selectedAllShots().filter((s) => activeIds.has(s.id));
    };
    const selectedAssetIds = () => [
        ...new Set(
            selectedActiveShots()
                .map((s) => String(s.asset_id || "").trim())
                .filter(Boolean),
        ),
    ];
    const downloadSelectedShotAssets = () => {
        const ids = selectedAssetIds();
        if (!ids.length) {
            flash("所选分镜没有可下载的关联资产", "error");
            return;
        }
        const link = document.createElement("a");
        link.href = `/waxa/assets/download?ids=${ids.map(encodeURIComponent).join(",")}`;
        link.rel = "noopener";
        document.body.append(link);
        link.click();
        link.remove();
        flash(`开始打包下载 ${ids.length} 个资产`, "success");
    };
    const mergeSelectedShotVersions = async () => {
        const ids = selectedAssetIds();
        if (ids.length < 2) {
            flash("合并为多版本至少需要 2 个不同的关联资产", "error");
            return;
        }
        timelineKeyBusy = true;
        try {
            const result = await call("/waxa/assets/join_versions", {
                method: "POST",
                json: { ids },
            });
            if (!result?.ok) {
                throw new Error(result?.error || "合并失败");
            }
            flash(`已将 ${result.updated || ids.length} 个资产合并为同一版本集`, "success");
        } catch (err) {
            flash(err?.message || "合并版本失败", "error");
        } finally {
            timelineKeyBusy = false;
        }
    };
    const currentNavShot = () => {
        const bySel = shots.find((s) => s.id === state.selectedShotId);
        if (bySel) return bySel;
        if (state.selectedShotIds.size === 1) {
            const onlyId = [...state.selectedShotIds][0];
            return shots.find((s) => s.id === onlyId) || null;
        }
        return null;
    };
    let timelineKeyBusy = false;
    const onTimelineKeyDown = async (ev) => {
        if (!host.isConnected || timelineKeyBusy) return;
        if (ev.defaultPrevented || ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat) return;
        const tgt = ev.target;
        if (tgt && (tgt.tagName === "INPUT" || tgt.tagName === "TEXTAREA" || tgt.tagName === "SELECT" || tgt.tagName === "VIDEO" || tgt.tagName === "AUDIO" || tgt.isContentEditable)) return;
        if (document.querySelector(".waxa-studio-modal-back, .waxa-studio-lightbox-back, .waxa-studio-cardmenu")) return;
        const key = ev.key;
        const lowerKey = String(key || "").toLowerCase();
        const isArrow = key === "ArrowLeft" || key === "ArrowRight" || key === "ArrowUp" || key === "ArrowDown";
        // T toggles 定稿; F stays free so it keeps meaning "移动到文件夹" across
        // the app instead of switching jobs on this tab.
        // Shift+D downloads the mapped assets; plain D/Del/Backspace removes shots.
        const isShortcut = lowerKey === "m" || lowerKey === "a" || lowerKey === "c" || lowerKey === "d"
            || lowerKey === "delete" || lowerKey === "backspace" || lowerKey === "l"
            || lowerKey === "t" || lowerKey === "v";
        if (!isArrow && !isShortcut) return;

        if (isShortcut) {
            ev.preventDefault();
            if (ev.shiftKey && lowerKey === "d") {
                downloadSelectedShotAssets();
                return;
            }
            if (lowerKey === "v" && !ev.shiftKey) {
                await mergeSelectedShotVersions();
                return;
            }
            if (lowerKey === "l") {
                if (state.selectedShotIds.size < 2) {
                    flash("连接长镜头需先多选至少 2 个相邻分镜", "error");
                    return;
                }
                const selectedSet = new Set(state.selectedShotIds);
                const ordered = shots.filter((s) => selectedSet.has(s.id));
                if (ordered.length < 2) {
                    flash("连接长镜头仅支持多选中的可启用分镜", "error");
                    return;
                }
                const firstAct = ordered[0].act || "第一幕";
                const firstScene = ordered[0].scene || "SCN 1";
                for (let i = 1; i < ordered.length; i += 1) {
                    const adjacent = shots.indexOf(ordered[i]) === shots.indexOf(ordered[i - 1]) + 1;
                    const sameScene = (ordered[i].act || "第一幕") === firstAct && (ordered[i].scene || "SCN 1") === firstScene;
                    if (!adjacent || !sameScene) {
                        flash("长镜头仅支持同一场景内连续相邻的多个分镜", "error");
                        return;
                    }
                }
                timelineKeyBusy = true;
                try {
                    for (let i = 1; i < ordered.length; i += 1) {
                        await call("/waxa/projects/shots", {
                            json: {
                                action: "link_long_take",
                                project_id: proj.id,
                                episode_id: ep.id,
                                left_shot_id: ordered[i - 1].id,
                                right_shot_id: ordered[i].id,
                            },
                        });
                    }
                    flash(`已连接 ${ordered.length} 个分镜为连续长镜头`, "success");
                    await reloadProject();
                } catch (err) {
                    flash(err?.message || "连接长镜头失败", "error");
                } finally {
                    timelineKeyBusy = false;
                }
                return;
            }

            if (lowerKey === "m" || lowerKey === "c") {
                const targets = selectedAllShots();
                if (!targets.length) {
                    flash("请先选择分镜", "error");
                    return;
                }
                const first = targets[0];
                const entry = flatNavEntries.find((x) => x.shot.id === first.id);
                openPlaceModal({
                    projectId: proj.id,
                    episodeId: ep.id,
                    shotIds: targets.map((s) => s.id),
                    mode: lowerKey === "m" ? "move" : "copy",
                    defaultAct: first.act || "第一幕",
                    defaultScene: first.scene || "SCN 1",
                    defaultClip: entry ? (lowerKey === "c" ? entry.clipNum + 1 : entry.clipNum) : 1,
                });
                return;
            }

            if (lowerKey === "d" || lowerKey === "delete" || lowerKey === "backspace") {
                const targets = selectedAllShots();
                if (!targets.length) {
                    flash("请先选择分镜", "error");
                    return;
                }
                const ids = targets.map((s) => s.id);
                timelineKeyBusy = true;
                try {
                    const ok = await openConfirmModal({
                        title: ids.length > 1 ? "批量移除分镜" : `${T.remove}片段`,
                        message: ids.length > 1
                            ? T.confirmDelShots.replace("{n}", String(ids.length))
                            : `确定从剧集中${T.remove}片段「${targets[0].title || targets[0].code}」？`,
                        confirmLabel: ids.length > 1 ? "批量移除" : T.remove,
                        danger: true,
                    });
                    if (!ok) return;
                    await deleteShotsSafe(proj.id, ids);
                    if (ids.includes(state.selectedShotId)) state.selectedShotId = "";
                    state.selectedShotIds.clear();
                    state.lastShotIdx = -1;
                    flash(ids.length > 1 ? `已从当前剧集${T.remove} ${ids.length} 个片段` : `已${T.remove}片段`, "success");
                    await reloadProject();
                } catch (err) {
                    flash(err?.message || "移除失败", "error");
                } finally {
                    timelineKeyBusy = false;
                }
                return;
            }

            if (lowerKey === "a") {
                const targets = selectedActiveShots();
                if (!targets.length) {
                    flash("请先选择要归档的分镜", "error");
                    return;
                }
                const ids = targets.filter((s) => Boolean(s.asset_id)).map((s) => s.id);
                if (!ids.length) {
                    flash("空占位分镜无法归档，如需删除请直接移除", "error");
                    return;
                }
                timelineKeyBusy = true;
                try {
                    await call("/waxa/projects/shots", {
                        json: { action: "archive_batch", project_id: proj.id, shot_ids: ids, archived: true },
                    });
                    if (ids.includes(state.selectedShotId)) state.selectedShotId = "";
                    state.selectedShotIds.clear();
                    state.lastShotIdx = -1;
                    flash(`已归档 ${ids.length} 个片段`, "success");
                    await reloadProject();
                } catch (err) {
                    flash(err?.message || "归档失败", "error");
                } finally {
                    timelineKeyBusy = false;
                }
                return;
            }

            if (lowerKey === "t") {
                const targets = selectedActiveShots();
                if (!targets.length) {
                    flash("请先选择要定稿或取消定稿的分镜", "error");
                    return;
                }
                const allFinalized = targets.every((s) => Boolean(s.finalized));
                const nextFinalized = !allFinalized;
                const ids = targets.map((s) => s.id);
                timelineKeyBusy = true;
                try {
                    await call("/waxa/projects/shots", {
                        json: { action: "finalize_batch", project_id: proj.id, shot_ids: ids, finalized: nextFinalized },
                    });
                    flash(
                        nextFinalized ? `已定稿 ${ids.length} 个片段` : `已设为未定稿 ${ids.length} 个片段`,
                        "success",
                    );
                    await reloadProject();
                } catch (err) {
                    flash(err?.message || "切换定稿状态失败", "error");
                } finally {
                    timelineKeyBusy = false;
                }
                return;
            }
            return;
        }

        const shot = currentNavShot();
        if (!shot) return;
        const entry = flatNavEntries.find((x) => x.shot.id === shot.id);
        if (!entry) return;
        ev.preventDefault();
        if (key === "ArrowLeft" || key === "ArrowRight") {
            const dir = key === "ArrowLeft" ? -1 : 1;
            const idxInScene = entry.clipNum - 1 + dir;
            if (idxInScene < 0 || idxInScene >= entry.sceneItems.length) {
                flash(dir < 0 ? "已是当前场景第一个分镜" : "已是当前场景最后一个分镜", "error");
                return;
            }
            const neighbor = entry.sceneItems[idxInScene].shot;
            const newIds = shots.map((s) => s.id);
            const a = newIds.indexOf(shot.id);
            const b = newIds.indexOf(neighbor.id);
            if (a < 0 || b < 0) return;
            [newIds[a], newIds[b]] = [newIds[b], newIds[a]];
            timelineKeyBusy = true;
            try {
                await call("/waxa/projects/shots", {
                    json: { action: "reorder", project_id: proj.id, episode_id: ep.id, shot_ids: newIds },
                });
                flash(dir < 0 ? "已向前移动一个分镜" : "已向后移动一个分镜", "success");
                await reloadProject();
            } finally {
                timelineKeyBusy = false;
            }
            return;
        }
        const dir = key === "ArrowUp" ? -1 : 1;
        const sceneList = [];
        for (const ag of actGroups) {
            for (const sg of ag.scenes) {
                sceneList.push({ act: ag.name, scene: sg.name, count: sg.items.length });
            }
        }
        const sceneIdx = sceneList.findIndex((x) => x.act === entry.actName && x.scene === entry.sceneName);
        const targetScene = sceneList[sceneIdx + dir];
        if (!targetScene) {
            flash(dir < 0 ? "已经是第一个场景" : "已经是最后一个场景", "error");
            return;
        }
        const targetClip = Math.min(entry.clipNum, targetScene.count + 1);
        timelineKeyBusy = true;
        try {
            await call("/waxa/projects/shots", {
                json: {
                    action: "move",
                    project_id: proj.id,
                    episode_id: ep.id,
                    shot_ids: [shot.id],
                    act: targetScene.act,
                    scene: targetScene.scene,
                    clip: targetClip,
                },
            });
            flash(dir < 0 ? "已移至上一场景" : "已移至下一场景", "success");
            await reloadProject();
        } finally {
            timelineKeyBusy = false;
        }
    };
    state._timelineKeyHandler = onTimelineKeyDown;
    window.addEventListener("keydown", onTimelineKeyDown);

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



    return {
        openAudioCueModal,
        openImportScriptModal,
        closeShotCardMenu,
        openShotCardMenu,
        paintTimelineTab,
        buildFilmstripUrl,
    };
}
