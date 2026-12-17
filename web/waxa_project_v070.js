// Waxa Studio — Project Workspace (powered by ComfyUI Asset Library)
// Three focused views: Project List -> Project Workspace (Storyboard Timeline / Studio Assets / Cuts).

import { openAssetChoiceModal, openConfirmModal, openPromptModal } from "./studio_dialogs.js";
import { mountWaxaSidebar, openCreateDialog } from "./waxa_shell_v080.js";
import { installLiveSync } from "./waxa/live_sync.js";
import { applyWaxaTheme, installWaxaThemeRuntime } from "./waxa/theme_runtime.js";
import { PLUGIN_VERSION } from "./waxa/version.js";
import {
    safeExternalHttpUrl,
    toCnNum,
    parseActNum,
    nextActLabel,
    mediaThumbUrl,
    mediaKindShortCode,
} from "./waxa/project_utils.js";
import { createShotDetail } from "./waxa/shot_detail.js";
import { createStoryboard } from "./waxa/storyboard.js";

installWaxaThemeRuntime();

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
    hideArchived: true,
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
        throw new Error(data.message || data.error || `HTTP ${resp.status}`);
    }
    return data;
}

function currentEpisode() {
    const eps = (state.project?.episodes || []).filter(
        (e) => !(state.hideArchived !== false && e.lifecycle === "archived"),
    );
    return eps.find((e) => e.id === state.episodeId) || eps[0] || null;
}

function projectGetUrl(projectId, epId = state.episodeId) {
    const suffix = state.hideArchived === false ? "&include_archived=1" : "";
    const epParam = `&episode_id=${encodeURIComponent(epId || "__auto__")}`;
    return `/waxa/projects/get?id=${encodeURIComponent(projectId)}${epParam}${suffix}`;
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

function openPlaceModal({ projectId, episodeId, shotIds, mode = "move", defaultAct = "第一幕", defaultScene = "SCN 1", defaultClip = 1 }) {
    const isCopy = mode === "copy";
    const NEW_PROJECT = "__new_project__";
    const NEW_EPISODE = "__new_episode__";
    const DEFAULT_EPISODE = "__default_episode__";
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal waxa-studio-modal-sm");
    modal.style.maxWidth = "460px";
    modal.setAttribute("role", "dialog");
    const close = () => backdrop.remove();

    const head = element("div", "waxa-studio-modal-head");
    head.append(element("h3", "", `${isCopy ? "复制到" : "移动到"}指定位置（共 ${shotIds.length} 个片段）`));
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", close);
    head.append(closeBtn);

    const body = element("div", "waxa-studio-place-body");
    let projects = [];
    let episodes = [];
    let episodesToken = 0;

    const episodeLabel = (ep) => {
        const code = String(ep?.code || "").trim();
        const title = String(ep?.title || "").trim();
        if (code && title && !title.includes(code)) return `${code} · ${title}`;
        return title || code || "未命名单集";
    };

    const mkField = (label, control) => {
        const row = element("label", "waxa-studio-field");
        row.append(element("span", "waxa-studio-label", label));
        row.append(control);
        return row;
    };

    const mkRow = (label, value, placeholder, min = 1) => {
        const inp = element("input", "waxa-studio-input");
        inp.type = "number";
        inp.min = String(min);
        inp.step = "1";
        inp.inputMode = "numeric";
        inp.value = String(value);
        inp.placeholder = placeholder;
        const row = mkField(label, inp);
        return { row, inp };
    };

    const projSel = element("select", "waxa-studio-select");
    const newProjInput = element("input", "waxa-studio-input");
    newProjInput.placeholder = "输入新项目名称";
    const newProjRow = mkField("新项目名称", newProjInput);
    newProjRow.hidden = true;

    const epSel = element("select", "waxa-studio-select");
    const newEpInput = element("input", "waxa-studio-input");
    newEpInput.placeholder = "输入新单集名称";
    const newEpRow = mkField("新单集名称", newEpInput);
    newEpRow.hidden = true;

    const syncNewRows = () => {
        newProjRow.hidden = projSel.value !== NEW_PROJECT;
        newEpRow.hidden = epSel.value !== NEW_EPISODE;
    };

    const renderProjectOptions = (items) => {
        projects = Array.isArray(items) ? items.filter((p) => p && p.id) : [];
        const seen = new Set();
        projSel.replaceChildren();
        for (const p of projects) {
            if (seen.has(p.id)) continue;
            seen.add(p.id);
            const opt = element("option", "", `${p.title || "未命名项目"}${p.id === projectId ? "（当前）" : ""}`);
            opt.value = p.id;
            projSel.append(opt);
        }
        if (!seen.has(projectId)) {
            const opt = element("option", "", `${state.project?.title || "当前项目"}（当前）`);
            opt.value = projectId;
            projSel.append(opt);
        }
        const newOpt = element("option", "", "＋ 新建项目…");
        newOpt.value = NEW_PROJECT;
        projSel.append(newOpt);
        projSel.disabled = false;
    };

    const renderEpisodeOptions = (items, preferredId = "") => {
        episodes = Array.isArray(items) ? items.filter((ep) => ep && ep.id) : [];
        epSel.replaceChildren();
        for (const ep of episodes) {
            const opt = element("option", "", `${episodeLabel(ep)}${ep.id === episodeId ? "（当前）" : ""}`);
            opt.value = ep.id;
            epSel.append(opt);
        }
        const newOpt = element("option", "", "＋ 新建单集…");
        newOpt.value = NEW_EPISODE;
        epSel.append(newOpt);
        const wanted = [preferredId, episodeId].find((id) => id && episodes.some((ep) => ep.id === id));
        epSel.value = wanted || episodes[0]?.id || NEW_EPISODE;
        epSel.disabled = false;
        syncNewRows();
    };

    const renderNewProjectEpisodes = () => {
        episodes = [];
        epSel.replaceChildren();
        const defOpt = element("option", "", "EP01 · 第一集（新项目默认）");
        defOpt.value = DEFAULT_EPISODE;
        epSel.append(defOpt);
        const newOpt = element("option", "", "＋ 新建单集…");
        newOpt.value = NEW_EPISODE;
        epSel.append(newOpt);
        epSel.value = DEFAULT_EPISODE;
        epSel.disabled = false;
        syncNewRows();
    };

    const loadEpisodesFor = async (pid, preferredId = "") => {
        const token = ++episodesToken;
        if (pid === NEW_PROJECT) {
            newEpInput.placeholder = "首个单集名称（默认：第一集）";
            renderNewProjectEpisodes();
            return;
        }
        newEpInput.placeholder = "输入新单集名称";
        epSel.disabled = true;
        epSel.replaceChildren();
        const loading = element("option", "", "正在加载单集…");
        loading.value = "__loading__";
        epSel.append(loading);
        syncNewRows();
        try {
            const res = await call(`/waxa/projects/episode_choices?project=${encodeURIComponent(pid)}&structured=1`);
            if (token !== episodesToken || !backdrop.isConnected) return;
            renderEpisodeOptions(res.items || [], preferredId);
        } catch (err) {
            if (token !== episodesToken || !backdrop.isConnected) return;
            if (pid === projectId && Array.isArray(state.project?.episodes)) {
                renderEpisodeOptions(
                    state.project.episodes.filter((ep) => ep && ep.lifecycle !== "archived"),
                    preferredId,
                );
            } else {
                epSel.replaceChildren();
                const newOpt = element("option", "", "＋ 新建单集…");
                newOpt.value = NEW_EPISODE;
                epSel.append(newOpt);
                epSel.value = NEW_EPISODE;
                epSel.disabled = false;
                syncNewRows();
                flash(err?.message || "加载单集列表失败", "error");
            }
        }
    };

    const defActNum = parseActNum(defaultAct);
    const scnMatch = String(defaultScene || "").match(/(\d+)/);
    const defScnNum = scnMatch ? (Number(scnMatch[1]) || 1) : 1;

    const actF = mkRow("幕次 (ACT · 0=已归档)", defActNum, "1", 0);
    const scnF = mkRow("场景 (SCN)", defScnNum, "1");
    const clipF = mkRow("片段位置 (CLIP)", Math.max(1, Number(defaultClip) || 1), "1");
    body.append(
        mkField("目标项目", projSel),
        newProjRow,
        mkField("目标单集", epSel),
        newEpRow,
        actF.row,
        scnF.row,
        clipF.row,
    );

    // Paint the current project immediately from state, then refresh the full
    // lists from the server so the modal stays responsive on slow connections.
    const initialProjects = state.project?.id === projectId ? [state.project] : [];
    renderProjectOptions(initialProjects);
    projSel.value = projectId;
    const initialEpisodes = (state.project?.id === projectId ? (state.project.episodes || []) : [])
        .filter((ep) => ep && ep.id && ep.lifecycle !== "archived");
    if (initialEpisodes.length) {
        renderEpisodeOptions(initialEpisodes, episodeId);
    } else {
        epSel.disabled = true;
        const loading = element("option", "", "正在加载单集…");
        loading.value = "__loading__";
        epSel.append(loading);
    }

    projSel.addEventListener("change", () => {
        newProjInput.value = "";
        newEpInput.value = "";
        if (projSel.value === NEW_PROJECT) void loadEpisodesFor(NEW_PROJECT);
        else void loadEpisodesFor(projSel.value);
    });
    epSel.addEventListener("change", syncNewRows);

    void (async () => {
        const initialProjectValue = projSel.value;
        try {
            const res = await call("/waxa/projects/list");
            if (!backdrop.isConnected) return;
            const currentValue = projSel.value;
            renderProjectOptions(res.projects || []);
            projSel.value = [...projSel.options].some((opt) => opt.value === currentValue)
                ? currentValue
                : projectId;
            syncNewRows();
        } catch {
            // Keep the synchronous fallback list rendered above.
        }
        if (!backdrop.isConnected || projSel.value !== initialProjectValue) return;
        if (projSel.value === NEW_PROJECT) renderNewProjectEpisodes();
        else void loadEpisodesFor(projSel.value, projSel.value === projectId ? episodeId : "");
    })();

    const foot = element("div", "waxa-studio-modal-foot");
    const cancelBtn = element("button", "waxa-studio-btn", T.cancel);
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", close);
    const okBtn = element("button", "waxa-studio-btn is-primary", isCopy ? "确认复制" : "确认移动");
    okBtn.type = "button";
    okBtn.addEventListener("click", async () => {
        okBtn.disabled = true;
        try {
            let targetProjectId = projSel.value;
            let targetEpisodeId = epSel.value;
            let destProjectName = "";
            let destEpisodeName = "";
            if (!targetProjectId || !targetEpisodeId || epSel.disabled || targetEpisodeId === "__loading__") {
                throw new Error("单集列表还在加载，请稍候再试");
            }

            if (targetProjectId === NEW_PROJECT) {
                const title = newProjInput.value.trim();
                if (!title) throw new Error("请输入新项目名称");
                const wantsNewEpisode = targetEpisodeId === NEW_EPISODE;
                const epTitle = wantsNewEpisode ? newEpInput.value.trim() : "";
                if (wantsNewEpisode && !epTitle) throw new Error("请输入新单集名称");
                const createPayload = { title };
                if (epTitle) createPayload.first_episode_title = epTitle;
                const created = await call("/waxa/projects/create", { json: createPayload });
                const firstEp = (created.episodes || [])[0];
                if (!firstEp?.id) throw new Error("新项目已创建，但没有可用的默认单集");
                targetProjectId = created.id;
                targetEpisodeId = firstEp.id;
                destProjectName = created.title || title;
                destEpisodeName = epTitle || episodeLabel(firstEp);
                // Select the created records so a retry after a later failure
                // cannot create duplicates.
                projects = [...projects, { id: created.id, title: destProjectName }];
                renderProjectOptions(projects);
                projSel.value = created.id;
                renderEpisodeOptions(created.episodes || [], firstEp.id);
                newProjInput.value = "";
                newEpInput.value = "";
                syncNewRows();
            } else if (targetEpisodeId === NEW_EPISODE) {
                const epTitle = newEpInput.value.trim();
                if (!epTitle) throw new Error("请输入新单集名称");
                const res = await call("/waxa/projects/episodes", {
                    json: { action: "create", project_id: targetProjectId, title: epTitle },
                });
                const ep = res.episode;
                if (!ep?.id) throw new Error("新建单集失败");
                targetEpisodeId = ep.id;
                const proj = projects.find((p) => p.id === targetProjectId);
                destProjectName = proj?.title || "目标项目";
                destEpisodeName = episodeLabel(ep);
                episodes = [...episodes, ep];
                renderEpisodeOptions(episodes, ep.id);
                epSel.value = ep.id;
                newEpInput.value = "";
                syncNewRows();
            } else {
                const proj = projects.find((p) => p.id === targetProjectId);
                const ep = episodes.find((e) => e.id === targetEpisodeId);
                destProjectName = proj?.title ||
                    projSel.options[projSel.selectedIndex]?.textContent?.replace("（当前）", "") ||
                    "目标项目";
                destEpisodeName = ep
                    ? episodeLabel(ep)
                    : (epSel.options[epSel.selectedIndex]?.textContent?.replace("（当前）", "") || "目标单集");
            }
            if (!targetProjectId || !targetEpisodeId) throw new Error("请选择目标项目和单集");

            const parseIntField = (inp, min, fallback) => {
                const raw = String(inp.value ?? "").trim();
                if (!raw) return fallback;
                const parsed = Number.parseInt(raw, 10);
                return Number.isFinite(parsed) ? Math.max(min, parsed) : fallback;
            };
            const nextAct = parseIntField(actF.inp, 0, 1);
            const nextScn = parseIntField(scnF.inp, 1, 1);
            const nextClip = parseIntField(clipF.inp, 1, 1);
            await call("/waxa/projects/shots", {
                json: {
                    action: isCopy ? "copy" : "move",
                    project_id: projectId,
                    episode_id: episodeId,
                    target_project_id: targetProjectId,
                    target_episode_id: targetEpisodeId,
                    shot_ids: shotIds,
                    act: String(nextAct),
                    scene: String(nextScn),
                    clip: nextClip,
                },
            });
            close();
            if (!isCopy) {
                state.selectedShotIds.clear();
                state.lastShotIdx = -1;
            }
            const destText = [destProjectName, destEpisodeName].filter(Boolean).join(" / ");
            flash(
                `${isCopy ? "已复制" : "已移动"} ${shotIds.length} 个片段${destText ? `到「${destText}」` : ""}${nextAct === 0 ? "的已归档" : ""}`,
                "success",
            );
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

function openReconcileModal(proj, ep, mode = "all") {
    const isOrganizeOnly = mode === "organize";
    const isScanOnly = mode === "scan";
    const modeTitle = isOrganizeOnly ? "整理分镜到文件夹" : (isScanOnly ? "扫描文件夹改动" : "整理扫描");
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.setAttribute("role", "dialog");
    const close = () => backdrop.remove();

    const head = element("div", "waxa-studio-modal-head");
    head.append(element("h3", "", `${modeTitle} · ${ep.code ? `${ep.code} ` : ""}${ep.title || ""}`));
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", close);
    head.append(closeBtn);

    const body = element("div", "waxa-studio-modal-body");
    body.style.maxHeight = "68vh";
    body.style.overflowY = "auto";

    const foot = element("div", "waxa-studio-modal-foot");
    const cancelBtn = element("button", "waxa-studio-btn", T.cancel);
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", close);
    const execBtn = element("button", "waxa-studio-btn is-primary", isScanOnly ? "执行导入" : "执行整理");
    execBtn.type = "button";
    execBtn.disabled = true;
    foot.append(cancelBtn, execBtn);

    modal.append(head, body, foot);
    backdrop.append(modal);
    backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) close();
    });
    document.body.append(backdrop);

    const opts = {
        import_matched: !isOrganizeOnly,
        migrate_shots: !isScanOnly,
        copy_shared: false,
        archive_unmatched: !isOrganizeOnly,
    };
    let latestPlan = null;

    const renderListPreview = (items, formatFn) => {
        const ul = element("div");
        ul.style.cssText = "margin:6px 0 0 22px;font-size:12px;opacity:.85;display:flex;flex-direction:column;gap:3px;max-height:130px;overflow-y:auto;";
        const limit = 40;
        for (const it of items.slice(0, limit)) {
            ul.append(element("div", "", formatFn(it)));
        }
        if (items.length > limit) {
            ul.append(element("div", "", `… 其余 ${items.length - limit} 项`));
        }
        return ul;
    };

    const updateExecButton = () => {
        if (!latestPlan) {
            execBtn.disabled = true;
            return;
        }
        const s = latestPlan.summary || {};
        const total =
            (opts.import_matched ? (s.import_count || 0) : 0) +
            (opts.migrate_shots ? ((s.migrate_count || 0) + (s.copy_count || 0)) : 0) +
            (opts.archive_unmatched ? (s.archive_count || 0) : 0);
        execBtn.disabled = total === 0;
    };

    const loadPreview = async () => {
        body.innerHTML = "";
        body.append(element("div", "waxa-studio-hint", "正在扫描项目目录与时间轴…"));
        execBtn.disabled = true;
        try {
            const res = await call("/waxa/projects/reconcile", {
                json: {
                    project_id: proj.id,
                    episode_id: ep.id,
                    dry_run: true,
                    copy_shared: opts.copy_shared,
                },
            });
            latestPlan = res;
            const p = res.plan || {};
            const s = res.summary || {};
            body.innerHTML = "";

            const dirLine = element("div", "waxa-studio-hint", `目标目录：${res.target_dir || ""}`);
            dirLine.style.wordBreak = "break-all";
            dirLine.style.marginBottom = "10px";
            body.append(dirLine);

            const mkSection = (checked, labelText, onToggle, detailEl) => {
                const box = element("div");
                box.style.cssText = "border:1px solid var(--waxa-prj-line);border-radius:8px;padding:10px 12px;margin-bottom:10px;";
                const lbl = element("label");
                lbl.style.cssText = "display:flex;align-items:center;gap:8px;cursor:pointer;font-weight:600;";
                const cb = document.createElement("input");
                cb.type = "checkbox";
                cb.checked = checked;
                cb.addEventListener("change", () => {
                    onToggle(cb.checked);
                    updateExecButton();
                });
                lbl.append(cb, element("span", "", labelText));
                box.append(lbl);
                if (detailEl) box.append(detailEl);
                return box;
            };

            const impItems = p.to_import || [];
            if (!isOrganizeOnly) {
                body.append(
                    mkSection(
                        opts.import_matched,
                        `扫描导入合规文件（${impItems.length} 个）`,
                        (v) => { opts.import_matched = v; },
                        impItems.length
                            ? renderListPreview(impItems, (it) => `+ ${it.filename} → Act${it.act_num} Scn${it.scene_num} Clip${it.clip_num} v${it.version_num}`)
                            : element("div", "waxa-studio-hint", "暂无需要导入的新文件")
                    )
                );
            }

            if (!isScanOnly) {
                const migItems = p.to_migrate || [];
                const sharedSkips = p.shared_skips || [];
                const migDetail = element("div");
                if (migItems.length) {
                    migDetail.append(
                        renderListPreview(migItems, (it) => `${it.action === "copy" ? "复制" : "移动"}：${it.src_name} → ${it.target_stem}${it.ext}`)
                    );
                } else {
                    migDetail.append(element("div", "waxa-studio-hint", "暂无需要迁移重命名的分镜"));
                }
                if (sharedSkips.length || opts.copy_shared) {
                    const warn = element("div");
                    warn.style.cssText = "margin-top:8px;padding:8px 10px;border-radius:6px;background:rgba(245,158,11,.12);border:1px solid rgba(245,158,11,.35);font-size:12px;";
                    if (sharedSkips.length) {
                        warn.append(element("div", "", `检测到 ${sharedSkips.length} 个共享资产（被其他项目/单集/设定库或同集多处引用），默认跳过移动以避免断链。`));
                        warn.append(renderListPreview(sharedSkips, (it) => `跳过：${it.src_name}（引用 ${it.ref_count} 处）`));
                    }
                    const copyRow = element("label");
                    copyRow.style.cssText = "display:flex;align-items:center;gap:6px;margin-top:6px;cursor:pointer;";
                    const copyCb = document.createElement("input");
                    copyCb.type = "checkbox";
                    copyCb.checked = opts.copy_shared;
                    copyCb.addEventListener("change", () => {
                        opts.copy_shared = copyCb.checked;
                        loadPreview();
                    });
                    copyRow.append(copyCb, element("span", "", "为共享资产复制独立副本到本单集目录（保留原文件）"));
                    warn.append(copyRow);
                    migDetail.append(warn);
                }
                body.append(
                    mkSection(
                        opts.migrate_shots,
                        `迁移并重命名时间轴分镜（移动 ${s.migrate_count || 0} / 复制 ${s.copy_count || 0}）`,
                        (v) => { opts.migrate_shots = v; },
                        migDetail
                    )
                );
            }

            if (!isOrganizeOnly) {
                const arcItems = p.to_archive || [];
                body.append(
                    mkSection(
                        opts.archive_unmatched,
                        `未命名文件列入「已归档」（${arcItems.length} 个）`,
                        (v) => { opts.archive_unmatched = v; },
                        arcItems.length
                            ? renderListPreview(arcItems, (it) => `归档：${it.filename}`)
                            : element("div", "waxa-studio-hint", "目录中没有未命名媒体文件")
                    )
                );
            }

            body.append(element("div", "waxa-studio-hint", `已在目标目录且命名规范：${s.already_organized || 0} 个`));
            updateExecButton();
        } catch (err) {
            body.innerHTML = "";
            body.append(element("div", "waxa-studio-hint", err?.message || "预检失败"));
        }
    };

    execBtn.addEventListener("click", async () => {
        execBtn.disabled = true;
        execBtn.textContent = "整理中…";
        try {
            const res = await call("/waxa/projects/reconcile", {
                json: {
                    project_id: proj.id,
                    episode_id: ep.id,
                    dry_run: false,
                    import_matched: opts.import_matched,
                    migrate_shots: opts.migrate_shots,
                    copy_shared: opts.copy_shared,
                    archive_unmatched: opts.archive_unmatched,
                },
            });
            const ex = res.executed || {};
            close();
            flash(
                `整理完成：导入 ${ex.imported || 0} · 迁移 ${ex.migrated || 0} · 复制 ${ex.copied || 0} · 归档 ${ex.archived || 0}`,
                (ex.errors && ex.errors.length) ? "info" : "success"
            );
            await reloadProject();
        } catch (err) {
            execBtn.disabled = false;
            execBtn.textContent = "执行整理";
            flash(err?.message || "整理执行失败", "error");
        }
    });

    loadPreview();
}

function openNormalizeModal(proj, ep) {
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.setAttribute("role", "dialog");
    const close = () => backdrop.remove();

    const head = element("div", "waxa-studio-modal-head");
    head.append(element("h3", "", `按时间轴规范化重排 · ${ep.code ? `${ep.code} ` : ""}${ep.title || ""}`));
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", close);
    head.append(closeBtn);

    const body = element("div", "waxa-studio-modal-body");
    body.style.maxHeight = "68vh";
    body.style.overflowY = "auto";

    const foot = element("div", "waxa-studio-modal-foot");
    const cancelBtn = element("button", "waxa-studio-btn", T.cancel);
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", close);
    const execBtn = element("button", "waxa-studio-btn is-primary", "执行重命名");
    execBtn.type = "button";
    execBtn.disabled = true;
    foot.append(cancelBtn, execBtn);

    modal.append(head, body, foot);
    backdrop.append(modal);
    backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) close();
    });
    document.body.append(backdrop);

    let renameArchived = true;
    let latestPlan = null;

    const renderListPreview = (items, formatFn) => {
        const ul = element("div");
        ul.style.cssText = "margin:6px 0 0 22px;font-size:12px;opacity:.85;display:flex;flex-direction:column;gap:3px;max-height:140px;overflow-y:auto;";
        const limit = 40;
        for (const it of items.slice(0, limit)) {
            ul.append(element("div", "", formatFn(it)));
        }
        if (items.length > limit) {
            ul.append(element("div", "", `… 其余 ${items.length - limit} 项`));
        }
        return ul;
    };

    const updateExecBtn = () => {
        const s = latestPlan?.summary || {};
        const count = (s.rename_count || 0) + (renameArchived ? (s.archive_rename_count || 0) : 0);
        execBtn.disabled = count === 0;
    };

    const loadPreview = async () => {
        body.replaceChildren(element("div", "waxa-studio-hint", "正在检查时间轴序号与文件名…"));
        execBtn.disabled = true;
        try {
            const res = await call("/waxa/projects/reconcile", {
                json: {
                    action: "normalize",
                    project_id: proj.id,
                    episode_id: ep.id,
                    dry_run: true,
                    rename_archived: renameArchived,
                },
            });
            latestPlan = res;
            const p = res.plan || {};
            const s = res.summary || {};
            body.replaceChildren();

            const dirLine = element("div", "waxa-studio-hint", `单集目录：${res.target_dir || ""}`);
            dirLine.style.wordBreak = "break-all";
            dirLine.style.marginBottom = "10px";
            body.append(dirLine);

            const renItems = p.to_rename || [];
            const renBox = element("div");
            renBox.style.cssText = "border:1px solid var(--waxa-prj-line);border-radius:8px;padding:10px 12px;margin-bottom:10px;";
            renBox.append(element("div", "", `时间轴文件规范化重命名（${renItems.length} 个）`));
            if (renItems.length) {
                renBox.append(renderListPreview(renItems, (it) => `${it.src_name} → ${it.target_name}`));
            } else {
                renBox.append(element("div", "waxa-studio-hint", "所有激活分镜文件名已与当前时间轴序号一致"));
            }
            body.append(renBox);

            const archItems = p.to_archive_rename || [];
            const archBox = element("div");
            archBox.style.cssText = "border:1px solid var(--waxa-prj-line);border-radius:8px;padding:10px 12px;margin-bottom:10px;";
            const archLbl = element("label");
            archLbl.style.cssText = "display:flex;align-items:center;gap:8px;cursor:pointer;font-weight:600;";
            const archCb = document.createElement("input");
            archCb.type = "checkbox";
            archCb.checked = renameArchived;
            archCb.addEventListener("change", () => {
                renameArchived = archCb.checked;
                updateExecBtn();
            });
            archLbl.append(archCb, element("span", "", `已归档文件添加 archived_ 前缀（${archItems.length} 个）`));
            archBox.append(archLbl);
            if (archItems.length) {
                archBox.append(renderListPreview(archItems, (it) => `${it.src_name} → ${it.target_name}`));
            } else {
                archBox.append(element("div", "waxa-studio-hint", "暂无需要加 archived_ 前缀的归档文件"));
            }
            body.append(archBox);

            const sharedSkips = p.shared_skips || [];
            if (sharedSkips.length) {
                const warn = element("div");
                warn.style.cssText = "padding:8px 10px;border-radius:6px;background:rgba(245,158,11,.12);border:1px solid rgba(245,158,11,.35);font-size:12px;margin-bottom:10px;";
                warn.append(element("div", "", `已跳过 ${sharedSkips.length} 个跨项目/多处引用的共享资产，避免重命名造成断链。`));
                body.append(warn);
            }

            if ((s.already_normalized || 0) > 0) {
                body.append(element("div", "waxa-studio-hint", `另有 ${s.already_normalized} 个文件已是规范命名，无需改动。`));
            }
            updateExecBtn();
        } catch (err) {
            body.replaceChildren(element("div", "waxa-studio-hint", `预览失败：${err?.message || err}`));
        }
    };

    execBtn.addEventListener("click", async () => {
        execBtn.disabled = true;
        execBtn.textContent = "重命名中…";
        try {
            const res = await call("/waxa/projects/reconcile", {
                json: {
                    action: "normalize",
                    project_id: proj.id,
                    episode_id: ep.id,
                    dry_run: false,
                    rename_archived: renameArchived,
                },
            });
            const ex = res.executed || {};
            const msg = `重排完成：规范化 ${ex.renamed || 0} 个，已归档前缀 ${ex.archived_renamed || 0} 个`;
            flash((ex.errors && ex.errors.length) ? `${msg}（${ex.errors.length} 个失败）` : msg, ex.errors?.length ? "warning" : "success");
            close();
            await reloadProject();
        } catch (err) {
            execBtn.disabled = false;
            execBtn.textContent = "执行重命名";
            flash(err?.message || "重排执行失败", "error");
        }
    });

    loadPreview();
}

const STUDIO_ASSET_TYPES = [
    ["character", "角色"],
    ["scene", "场景"],
    ["prop", "物品"],
    ["poster", "海报"],
    ["storyboard_ref", "分镜参考"],
    ["style_ref", "风格参考"],
    ["bgm", "音乐·BGM"],
    ["sfx", "音效"],
    ["dialogue", "台词"],
    ["voice_ref", "音色参考"],
];

const studioTypeLabel = (t) =>
    (STUDIO_ASSET_TYPES.find(([k]) => k === t)?.[1]) || (t === "style" ? "风格参考" : (t || "资产"));

function openCutPlayerModal(cut) {
    if (!cut?.media?.url) return;
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.setAttribute("role", "dialog");
    const close = () => backdrop.remove();

    const head = element("div", "waxa-studio-modal-head");
    head.append(element("h3", "", `成片预览 · ${cut.title || "成片"}`));
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", close);
    head.append(closeBtn);

    const body = element("div", "waxa-studio-modal-body");
    const vid = document.createElement("video");
    vid.src = cut.media.url;
    vid.controls = true;
    vid.autoplay = true;
    vid.style.cssText = "width:100%;max-height:68vh;border-radius:8px;background:#000;";
    body.append(vid);

    const foot = element("div", "waxa-studio-modal-foot");
    const dl = element("a", "waxa-studio-btn", "下载成片");
    dl.href = cut.media.url;
    dl.download = cut.media.name || `${cut.title || "cut"}.mp4`;
    const okBtn = element("button", "waxa-studio-btn is-primary", "关闭");
    okBtn.type = "button";
    okBtn.addEventListener("click", close);
    foot.append(dl, okBtn);

    modal.append(head, body, foot);
    backdrop.append(modal);
    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
    document.body.append(backdrop);
}

function openCreateStudioAssetModal(proj, defaultParentId = "") {
    const defaultCat = defaultParentId
        ? "prop"
        : (state.studioAssetFilter && state.studioAssetFilter !== "all" ? state.studioAssetFilter : "character");
    openAssetPicker({
        kind: "all",
        multiple: true,
        title: defaultParentId ? "选择素材新建附属资产（支持多选，导入后可改名）" : "选择素材新建项目资产（支持多选，导入后可改名）",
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
                    },
                });
            }
            flash(`已导入 ${list.length} 个${defaultParentId ? "附属" : "项目"}资产（点击卡片可修改名称）`, "success");
            await reloadProject();
        },
    });
}

function openStudioAssetDetailModal(proj, item) {
    const backdrop = element("div", "waxa-studio-modal-back");
    const modal = element("div", "waxa-studio-modal");
    modal.style.maxWidth = "760px";
    modal.setAttribute("role", "dialog");
    const close = () => backdrop.remove();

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
        const proj = await call(projectGetUrl(route.projectId, route.episodeId || state.episodeId));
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
    const query = state.hideArchived === false ? "?include_archived=1" : "";
    const data = await call(`/waxa/projects/list${query}`);
    state.projects = data.projects || [];
}

async function reloadProject() {
    if (!state.project?.id) return;
    const proj = await call(projectGetUrl(state.project.id));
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

// ------------------------------------------------------------------ shell & views

function paintShell() {
    root.replaceChildren();
    root.append(element("main", "waxa-studio-main"));
}

function paintAppleHeader(host, title, subtitle, rightEl = null) {
    const head = element("header", "waxa-apple-head");
    const titles = element("div", "waxa-apple-titles");
    titles.append(
        element("h1", "waxa-apple-h1", title),
        element("p", "waxa-apple-sub", subtitle),
    );
    head.append(titles);
    if (rightEl) head.append(rightEl);
    host.append(head);
}

function phoneAccessButton(label = "手机访问") {
    const btn = element("button", "waxa-access-entry", label);
    btn.type = "button";
    btn.title = "用手机扫码访问 Waxa Studio";
    btn.addEventListener("click", () => openPhoneAccessDialog());
    return btn;
}

function openPhoneAccessDialog() {
    document.querySelector(".waxa-phone-qr-backdrop")?.remove();
    const backdrop = element("div", "waxa-studio-modal-back waxa-phone-qr-backdrop");
    const modal = element("div", "waxa-studio-modal waxa-phone-qr-dialog");
    modal.style.maxWidth = "400px";
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    modal.setAttribute("aria-label", "手机访问");

    let closed = false;
    let timer = 0;
    const close = () => {
        if (closed) return;
        closed = true;
        window.clearTimeout(timer);
        window.removeEventListener("keydown", onKey);
        backdrop.remove();
    };
    const onKey = (ev) => {
        if (ev.key === "Escape") close();
    };

    const head = element("div", "waxa-studio-modal-head");
    head.append(element("h3", "", "手机访问"));
    const xBtn = element("button", "waxa-studio-iconbtn", "×");
    xBtn.type = "button";
    xBtn.setAttribute("aria-label", "关闭");
    xBtn.addEventListener("click", close);
    head.append(xBtn);

    const body = element("div", "waxa-studio-modal-body waxa-phone-qr-body");
    const qrBox = element("div", "waxa-phone-qr-box");
    const placeholder = element("span", "waxa-phone-qr-placeholder", "正在生成二维码…");
    const img = document.createElement("img");
    img.alt = "手机扫码访问 Waxa Studio 二维码";
    img.hidden = true;
    qrBox.append(img, placeholder);
    const hint = element(
        "p",
        "waxa-phone-qr-hint",
        "手机与电脑需在同一局域网，或都连接 Tailscale。用手机相机扫码后点「确认登录」。二维码 2 分钟有效，仅可使用一次。",
    );
    const status = element("div", "waxa-phone-qr-status");
    status.hidden = true;
    const actions = element("div", "waxa-phone-qr-actions");
    const refresh = element("button", "waxa-studio-btn", "刷新二维码");
    refresh.type = "button";
    const securityLink = element("a", "waxa-studio-btn waxa-phone-qr-link", "访问安全");
    securityLink.href = "/waxa/settings?tab=security";
    securityLink.addEventListener("click", close);
    actions.append(refresh, securityLink);
    body.append(qrBox, hint, status, actions);

    const setStatus = (text, isError = false) => {
        status.textContent = text || "";
        status.hidden = !text;
        status.classList.toggle("is-error", Boolean(text && isError));
    };

    const load = async () => {
        window.clearTimeout(timer);
        timer = 0;
        img.hidden = true;
        img.removeAttribute("src");
        placeholder.hidden = false;
        placeholder.textContent = "正在生成二维码…";
        setStatus("");
        refresh.disabled = true;
        try {
            const result = await call("/waxa/auth/qr", { json: {} });
            if (closed) return;
            img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(result.svg)}`;
            img.hidden = false;
            placeholder.hidden = true;
            timer = window.setTimeout(() => {
                if (closed) return;
                img.hidden = true;
                img.removeAttribute("src");
                placeholder.hidden = false;
                placeholder.textContent = "二维码已过期";
                setStatus("二维码已过期，请点击「刷新二维码」。", true);
            }, Math.max(10, Number(result.expires_in) || 120) * 1000);
        } catch (err) {
            if (closed) return;
            placeholder.hidden = false;
            placeholder.textContent = "无法生成二维码";
            setStatus(err?.message || "二维码生成失败，请稍后重试。", true);
        } finally {
            if (!closed) refresh.disabled = false;
        }
    };
    refresh.addEventListener("click", load);

    modal.append(head, body);
    backdrop.append(modal);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) close();
    });
    window.addEventListener("keydown", onKey);
    document.body.append(backdrop);
    refresh.focus();
    void load();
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
    if (window.location.pathname.startsWith("/waxa/settings")) {
        paintSettingsPage(main);
        return;
    }
    if (!state.project) {
        if (/^\/waxa\/?$/.test(window.location.pathname)) {
            paintUnifiedHome(main);
            return;
        }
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

function paintSettingsPage(host) {
    const page = element("div", "waxa-settings-page");
    paintAppleHeader(page, "Settings", "系统配置、API 接入与媒体管理");
    const urlTab = new URLSearchParams(window.location.search).get("tab");
    let activeTab = ["appearance", "api", "folders", "security", "publish"].includes(urlTab) ? urlTab : "appearance";

    const tabsBar = element("div", "waxa-settings-tabs");
    const body = element("div", "");
    body.style.cssText = "display:flex;flex-direction:column;gap:14px;";

    const tabDefs = [
        ["appearance", "外观"],
        ["api", "API"],
        ["folders", "文件夹管理"],
        ["security", "访问安全"],
        ["publish", "发布"],
    ];

    const renderTabs = () => {
        tabsBar.replaceChildren();
        for (const [key, label] of tabDefs) {
            const b = element("button", `waxa-settings-tab${activeTab === key ? " is-active" : ""}`, label);
            b.type = "button";
            b.addEventListener("click", () => {
                activeTab = key;
                const u = new URL(window.location.href);
                u.searchParams.set("tab", key);
                window.history.replaceState({}, "", u.toString());
                renderTabs();
                void renderTabBody();
            });
            tabsBar.append(b);
        }
    };

    const renderTabBody = async () => {
        body.replaceChildren();
        if (activeTab === "appearance") {
            const card = element("div", "waxa-settings-card");
            card.append(element("h3", "", "主题与配色"));

            const modeRow = element("div", "waxa-create-bar");
            const curMode = window.localStorage.getItem("waxa_theme_mode") || "dark";
            for (const [m, label] of [["dark", "深色 Dark"], ["light", "浅色 Light"], ["system", "跟随系统"]]) {
                const btn = element("button", `waxa-create-pill${curMode === m ? " is-accent" : ""}`, label);
                btn.type = "button";
                btn.addEventListener("click", () => {
                    window.localStorage.setItem("waxa_theme_mode", m);
                    window.localStorage.setItem("waxa.studio.theme", m);
                    applyWaxaTheme();
                    void renderTabBody();
                });
                modeRow.append(btn);
            }
            card.append(modeRow);

            const colorRow = element("div", "waxa-create-bar");
            const curAccent = window.localStorage.getItem("waxa_accent_color") || "#007aff";
            for (const [hex, name] of [
                ["#007aff", "Apple Blue"],
                ["#f34718", "榴花红"],
                ["#34c759", "蛙夏绿"],
                ["#af52de", "紫罗兰"],
                ["#ff9500", "琥珀橙"],
            ]) {
                const btn = element("button", `waxa-create-pill${curAccent.toLowerCase() === hex ? " is-accent" : ""}`, name);
                btn.type = "button";
                const dot = document.createElement("span");
                dot.style.cssText = `width:10px;height:10px;border-radius:50%;background:${hex};display:inline-block;`;
                btn.prepend(dot);
                btn.addEventListener("click", () => {
                    window.localStorage.setItem("waxa_accent_color", hex);
                    window.localStorage.setItem("waxa.studio.accent", hex);
                    applyWaxaTheme();
                    void renderTabBody();
                });
                colorRow.append(btn);
            }
            const picker = document.createElement("input");
            picker.type = "color";
            picker.value = curAccent;
            picker.title = "自定义主题色";
            picker.addEventListener("change", () => {
                window.localStorage.setItem("waxa_accent_color", picker.value);
                window.localStorage.setItem("waxa.studio.accent", picker.value);
                applyWaxaTheme();
                void renderTabBody();
            });
            colorRow.append(picker);
            card.append(colorRow);

            const pageRow = element("div", "waxa-create-bar");
            pageRow.append(element("span", "waxa-studio-genmeta-empty", "资产视图每页数量："));
            const curPS = Number(window.localStorage.getItem("waxa.assets.pageSize") || 100);
            for (const n of [50, 100, 200]) {
                const btn = element("button", `waxa-create-pill${curPS === n ? " is-accent" : ""}`, `${n} 条`);
                btn.type = "button";
                btn.addEventListener("click", () => {
                    window.localStorage.setItem("waxa.assets.pageSize", String(n));
                    void renderTabBody();
                });
                pageRow.append(btn);
            }
            card.append(pageRow);
            body.append(card);
        } else if (activeTab === "api") {
            const card = element("div", "waxa-settings-card");
            card.append(element("h3", "", "AI 大模型接口（OpenAI 兼容）"));
            let cur = {};
            try { cur = await call("/waxa/ai/settings"); } catch {}
            const presets = cur.presets || {};

            const pSel = document.createElement("select");
            pSel.className = "waxa-ai-input";
            for (const [k, v] of Object.entries(presets)) {
                const opt = document.createElement("option");
                opt.value = k;
                opt.textContent = v.label || k;
                pSel.append(opt);
            }
            pSel.value = cur.provider || "openai";

            const baseInp = element("input", "waxa-ai-input");
            baseInp.value = cur.base_url || "";
            const modelInp = element("input", "waxa-ai-input");
            modelInp.value = cur.model || "";
            const keyInp = element("input", "waxa-ai-input");
            keyInp.type = "password";
            keyInp.placeholder = cur.has_key ? `已保存（${cur.key_hint}），留空保持不变` : "sk-...";

            pSel.addEventListener("change", () => {
                const p = presets[pSel.value];
                if (p?.base_url) baseInp.value = p.base_url;
                if (p?.model) modelInp.value = p.model;
            });

            const f1 = element("div", "waxa-ai-field"); f1.append(element("label", "", "服务商预设"), pSel);
            const f2 = element("div", "waxa-ai-field"); f2.append(element("label", "", "Base URL"), baseInp);
            const f3 = element("div", "waxa-ai-field"); f3.append(element("label", "", "Model"), modelInp);
            const f4 = element("div", "waxa-ai-field"); f4.append(element("label", "", "API Key"), keyInp);
            const status = element("div", "waxa-studio-genmeta-empty", "");

            const row = element("div", "waxa-create-bar");
            const saveBtn = element("button", "waxa-shell-btn is-primary", "保存 AI 设置");
            saveBtn.type = "button";
            const testBtn = element("button", "waxa-shell-btn", "保存并测试连通性");
            testBtn.type = "button";
            const doSave = async () => {
                const payload = { provider: pSel.value, base_url: baseInp.value.trim(), model: modelInp.value.trim() };
                if (keyInp.value.trim()) payload.api_key = keyInp.value.trim();
                return await call("/waxa/ai/settings", { json: payload });
            };
            saveBtn.addEventListener("click", async () => {
                const r = await doSave();
                status.textContent = r?.ok ? "已保存。" : "保存失败。";
            });
            testBtn.addEventListener("click", async () => {
                status.textContent = "测试中…";
                await doSave();
                const r = await call("/waxa/ai/test", { json: {} });
                status.textContent = r?.ok ? `连通成功（${r.model}）：${r.reply}` : (r?.message || "测试失败");
            });
            row.append(saveBtn, testBtn);
            card.append(f1, f2, f3, f4, row, status);
            body.append(card);

            const provCard = element("div", "waxa-settings-card");
            provCard.append(element("h3", "", "生产后端与 MCP"));
            try {
                const pr = await call("/waxa/providers");
                for (const p of pr?.providers || []) {
                    provCard.append(element("div", "waxa-studio-genmeta-empty", `${p.name} · ${p.url || ""} · ${p.status || "ready"}`));
                }
            } catch {}
            body.append(provCard);
        } else if (activeTab === "folders") {
            const card = element("div", "waxa-settings-card");
            card.append(element("h3", "", "隐藏文件夹与过滤"));
            let gen = { hidden_folders: [], output_only: false, hide_archived: true };
            try { gen = await call("/waxa/settings/general"); } catch {}
            const hiddenInp = element("input", "waxa-ai-input");
            hiddenInp.value = (gen.hidden_folders || []).join(", ");
            hiddenInp.placeholder = "例如：Examples, Civitai";
            const outOnlyCb = document.createElement("input");
            outOnlyCb.type = "checkbox";
            outOnlyCb.checked = Boolean(gen.output_only);
            const outLabel = element("label", "waxa-create-bar");
            outLabel.append(outOnlyCb, element("span", "", "仅显示 Output 输出目录资产"));
            const hideArchivedCb = document.createElement("input");
            hideArchivedCb.type = "checkbox";
            hideArchivedCb.checked = gen.hide_archived !== false;
            const hideArchivedLabel = element("label", "waxa-create-bar");
            hideArchivedLabel.title = "默认隐藏已归档的项目、单集与资产；关闭后显示所有已归档项";
            hideArchivedLabel.append(
                hideArchivedCb,
                element("span", "", "隐藏所有已归档项"),
            );
            const f1 = element("div", "waxa-ai-field");
            f1.append(element("label", "", "隐藏文件夹（英文逗号分隔）"), hiddenInp);
            const saveBtn = element("button", "waxa-shell-btn is-primary", "保存文件夹规则");
            saveBtn.type = "button";
            saveBtn.style.alignSelf = "flex-start";
            const status = element("div", "waxa-studio-genmeta-empty", "");
            saveBtn.addEventListener("click", async () => {
                const folders = hiddenInp.value.split(",").map((s) => s.trim()).filter(Boolean);
                const saved = await call("/waxa/settings/general", {
                    json: {
                        hidden_folders: folders,
                        output_only: outOnlyCb.checked,
                        hide_archived: hideArchivedCb.checked,
                    },
                });
                state.hideArchived = saved?.hide_archived !== false;
                await loadList();
                status.textContent = "已保存文件夹过滤设置。";
            });
            card.append(f1, outLabel, hideArchivedLabel, saveBtn, status);
            body.append(card);

            const opsCard = element("div", "waxa-settings-card");
            opsCard.append(element("h3", "", "扫描、重复记录与整理"));
            const opsRow = element("div", "waxa-create-bar");
            const opsStatus = element("div", "waxa-studio-genmeta-empty", "");
            const scanBtn = element("button", "waxa-shell-btn", "立即扫描输出目录");
            scanBtn.type = "button";
            scanBtn.addEventListener("click", async () => {
                opsStatus.textContent = "正在扫描…";
                const r = await call("/waxa/assets/scan", { json: {} });
                opsStatus.textContent = r?.ok ? "扫描已触发完成。" : "扫描失败。";
            });
            const dupBtn = element("button", "waxa-shell-btn", "检查重复记录");
            dupBtn.type = "button";
            dupBtn.addEventListener("click", async () => {
                const r = await call("/waxa/assets/duplicates");
                const count = (r?.groups || []).length;
                opsStatus.textContent = count ? `发现 ${count} 组重复资产，可前往 Assets 设置中一键合并。` : "未发现重复资产记录。";
            });
            const batchBtn = element("button", "waxa-shell-btn", "查看可归组批次");
            batchBtn.type = "button";
            batchBtn.addEventListener("click", async () => {
                const r = await call("/waxa/assets/batches?min=2");
                opsStatus.textContent = `当前共有 ${(r?.groups || []).length} 个可归组生成批次。`;
            });
            opsRow.append(scanBtn, dupBtn, batchBtn);
            opsCard.append(opsRow, opsStatus);
            body.append(opsCard);
        } else if (activeTab === "publish") {
            const civCard = element("div", "waxa-settings-card");
            civCard.append(element("h3", "", "CivitAI 发布配置"));
            let civ = {};
            try { civ = await call("/waxa/civitai/settings"); } catch {}
            const keyInp = element("input", "waxa-ai-input");
            keyInp.type = "password";
            keyInp.placeholder = civ.has_key ? `已保存（${civ.key_hint || "****"}），留空保持不变` : "输入 CivitAI API Token";
            const proxyInp = element("input", "waxa-ai-input");
            proxyInp.value = civ.proxy || "";
            proxyInp.placeholder = "可选代理，如 http://127.0.0.1:7890";
            const tagsInp = element("input", "waxa-ai-input");
            tagsInp.value = (civ.default_tags || []).join(", ");
            const f1 = element("div", "waxa-ai-field"); f1.append(element("label", "", "API Token"), keyInp);
            const f2 = element("div", "waxa-ai-field"); f2.append(element("label", "", "代理地址"), proxyInp);
            const f3 = element("div", "waxa-ai-field"); f3.append(element("label", "", "默认标签（逗号分隔）"), tagsInp);
            const civStatus = element("div", "waxa-studio-genmeta-empty", "");
            const civRow = element("div", "waxa-create-bar");
            const civSave = element("button", "waxa-shell-btn is-primary", "保存 CivitAI");
            civSave.type = "button";
            const civTest = element("button", "waxa-shell-btn", "验证账号");
            civTest.type = "button";
            civSave.addEventListener("click", async () => {
                const payload = { proxy: proxyInp.value.trim(), default_tags: tagsInp.value.split(",").map((s) => s.trim()).filter(Boolean) };
                if (keyInp.value.trim()) payload.api_key = keyInp.value.trim();
                await call("/waxa/civitai/settings", { json: payload });
                civStatus.textContent = "CivitAI 配置已保存。";
            });
            civTest.addEventListener("click", async () => {
                civStatus.textContent = "验证中…";
                const r = await call("/waxa/civitai/whoami", { json: {} });
                civStatus.textContent = r?.ok ? `已连接：${r.username || "OK"}` : (r?.error || "验证失败");
            });
            civRow.append(civSave, civTest);
            civCard.append(f1, f2, f3, civRow, civStatus);
            body.append(civCard);

            const picCard = element("div", "waxa-settings-card");
            picCard.append(element("h3", "", "PicList 图床配置"));
            let pub = {};
            try { pub = await call("/waxa/publish/settings"); } catch {}
            const pic = pub.piclist || {};
            const picUrl = element("input", "waxa-ai-input");
            picUrl.value = pic.endpoint || "http://127.0.0.1:36677/upload";
            const picEn = document.createElement("input");
            picEn.type = "checkbox";
            picEn.checked = Boolean(pic.enabled);
            const picLabel = element("label", "waxa-create-bar");
            picLabel.append(picEn, element("span", "", "启用 PicList 图床上传"));
            const picStatus = element("div", "waxa-studio-genmeta-empty", "");
            const picRow = element("div", "waxa-create-bar");
            const picSave = element("button", "waxa-shell-btn is-primary", "保存 PicList");
            picSave.type = "button";
            const picTest = element("button", "waxa-shell-btn", "测试心跳");
            picTest.type = "button";
            picSave.addEventListener("click", async () => {
                await call("/waxa/publish/settings", { json: { piclist: { enabled: picEn.checked, endpoint: picUrl.value.trim() } } });
                picStatus.textContent = "PicList 配置已保存。";
            });
            picTest.addEventListener("click", async () => {
                const r = await call("/waxa/publish/piclist/heartbeat", { json: { endpoint: picUrl.value.trim() } });
                picStatus.textContent = r?.ok ? "PicList 心跳正常。" : "无法连接 PicList。";
            });
            picRow.append(picSave, picTest);
            picCard.append(picLabel, picUrl, picRow, picStatus);
            body.append(picCard);
        } else if (activeTab === "security") {
            const mount = element("div", "");
            body.append(mount);
            try {
                const security = await import(`/waxa/static/waxa_auth_v081.js?v=${PLUGIN_VERSION}`);
                if (activeTab === "security" && mount.isConnected) {
                    security.mountSecurityPanel(mount);
                }
            } catch (err) {
                mount.textContent = `访问安全面板加载失败：${err?.message || err}`;
            }
        }
    };

    renderTabs();
    void renderTabBody();
    page.append(tabsBar, body);
    host.append(page);
}

let _homeProjectsResizeObserver = null;

function paintUnifiedHome(host) {
    paintAppleHeader(
        host,
        "Waxa Studio",
        "开始创作、近期产出与项目工作台",
        phoneAccessButton("手机访问"),
    );
    // Keep the Apple header fixed while the sections + footer scroll as one
    // page; .waxa-studio-main is overflow:hidden, so the scroller must live
    // inside it or the last section (and footer) gets clipped.
    const scroller = element("div", "waxa-studio-home-scroll");
    const wrap = element("div", "waxa-studio-home-container");

    // 1. 开始创作（直通 Create 对话框）
    const createSec = element("section", "waxa-studio-home-section");
    const createBox = element("div", "waxa-studio-genmeta");
    createBox.style.cssText = "padding:14px 16px;border-radius:var(--waxa-radius-md, 12px);display:flex;flex-direction:column;gap:10px;";
    const quickInput = document.createElement("textarea");
    quickInput.className = "waxa-create-textarea";
    quickInput.style.minHeight = "96px";
    quickInput.placeholder = "有了一点灵感？直接写下来，或点击右侧打开完整创作对话框…";
    const bar = element("div", "");
    bar.style.cssText = "display:flex;align-items:center;justify-content:flex-end;gap:8px;";
    const openBtn = element("button", "waxa-studio-btn is-primary", "打开 AI 创作对话框");
    openBtn.type = "button";
    openBtn.addEventListener("click", () => openCreateDialog(quickInput.value.trim()));
    bar.append(openBtn);
    createBox.append(quickInput, bar);
    createSec.append(createBox);
    wrap.append(createSec);

    // 2. 近期产出（流式原比例两端对齐双行展示，打通 Assets）
    const recentSec = element("section", "waxa-studio-home-section");
    const recentHead = element("div", "waxa-studio-home-head");
    recentHead.append(element("h2", "waxa-studio-home-title", "近期产出"));
    const allAssetsLink = element("a", "waxa-home-more-link", "查看所有资产 →");
    allAssetsLink.href = "/waxa/assets";
    recentHead.append(allAssetsLink);
    recentSec.append(recentHead);

    const recentFlow = element("div", "");
    recentFlow.style.cssText = "display:flex;flex-wrap:wrap;gap:10px;max-height:362px;overflow:hidden;width:100%;";
    recentSec.append(recentFlow);
    fetch("/waxa/assets/query?limit=18&sort=file_time&order=desc&version_main=1")
        .then((r) => r.json())
        .then((data) => {
            recentFlow.replaceChildren();
            for (const a of data?.assets || []) {
                const tile = document.createElement("a");
                tile.href = `/waxa/assets?asset=${encodeURIComponent(a.id)}`;
                tile.title = a.name || "";
                tile.style.cssText = "text-decoration:none;display:block;height:176px;flex:1 1 176px;border-radius:12px;overflow:hidden;";
                const img = document.createElement("img");
                img.loading = "lazy";
                img.src = a.kind === "video" ? `/waxa/media/thumb?id=${encodeURIComponent(a.id)}&w=480` : (a.preview_url || `/waxa/media/file?id=${encodeURIComponent(a.id)}`);
                img.style.cssText = "width:100%;height:176px;display:block;border-radius:12px;object-fit:cover;";
                img.addEventListener("load", () => {
                    if (img.naturalWidth && img.naturalHeight) {
                        const ratio = img.naturalWidth / img.naturalHeight;
                        tile.style.flexGrow = String(ratio);
                        tile.style.flexBasis = `${Math.round(ratio * 176)}px`;
                    }
                });
                tile.append(img);
                recentFlow.append(tile);
            }
        })
        .catch(() => {});
    wrap.append(recentSec);

    // 3. 最近项目（与 Studio 卡片保持一致）
    const projSec = element("section", "waxa-studio-home-section");
    const projHead = element("div", "waxa-studio-home-head");
    projHead.append(element("h2", "waxa-studio-home-title", "最近项目"));
    const allProjLink = element("a", "waxa-home-more-link", "查看所有项目 →");
    allProjLink.href = "/waxa/projects";
    projHead.append(allProjLink);
    projSec.append(projHead);

    const projGrid = element("div", "waxa-studio-proj-grid");
    const projects = state.projects || [];
    let renderedCols = 0;
    const renderProjects = () => {
        const available = projGrid.clientWidth || Math.max(260, scroller.clientWidth - 56);
        const cols = Math.max(1, Math.floor((available + 18) / (260 + 18)));
        if (cols === renderedCols && projGrid.childElementCount) return;
        renderedCols = cols;
        projGrid.style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`;
        projGrid.replaceChildren(
            ...projects.slice(0, cols * 2).map((p) =>
                buildProjectCard(p, {
                    onOpen: () => {
                        window.location.href = `/waxa/projects#/project/${encodeURIComponent(p.id)}`;
                    },
                }),
            ),
        );
    };
    renderProjects();
    projSec.append(projGrid);
    wrap.append(projSec);

    // Footer: MIT attribution and contact links.
    const footer = element("footer", "waxa-studio-home-footer");
    footer.append(
        element("div", "waxa-studio-home-footer-copy", "© 2026 kaerozhi aka bakamaru · MIT License"),
    );
    const footerLinks = element("div", "waxa-studio-home-footer-links");
    const siteLink = element("a", "", "kaerozhi.com");
    siteLink.href = "https://kaerozhi.com";
    siteLink.target = "_blank";
    siteLink.rel = "noopener noreferrer";
    const xLink = element("a", "", "x.com/kaero");
    xLink.href = "https://x.com/kaero";
    xLink.target = "_blank";
    xLink.rel = "noopener noreferrer";
    footerLinks.append(siteLink, element("span", "waxa-studio-home-footer-sep", "·"), xLink);
    footer.append(footerLinks);
    wrap.append(footer);

    scroller.append(wrap);
    host.append(scroller);
    requestAnimationFrame(() => {
        if (projGrid.isConnected) renderProjects();
    });

    if (typeof ResizeObserver !== "undefined") {
        _homeProjectsResizeObserver?.disconnect();
        let frame = 0;
        const observer = new ResizeObserver(() => {
            if (!projGrid.isConnected) {
                observer.disconnect();
                if (_homeProjectsResizeObserver === observer) {
                    _homeProjectsResizeObserver = null;
                }
                return;
            }
            if (frame) return;
            frame = requestAnimationFrame(() => {
                frame = 0;
                if (projGrid.isConnected) renderProjects();
            });
        });
        _homeProjectsResizeObserver = observer;
        observer.observe(scroller);
    } else {
        window.addEventListener("resize", () => {
            if (projGrid.isConnected) renderProjects();
        });
    }
}

function openEditProjectModal(p) {
    document.querySelectorAll(".waxa-studio-modal-back[data-proj-edit]").forEach((el) => el.remove());
    const backdrop = element("div", "waxa-studio-modal-back");
    backdrop.dataset.projEdit = "1";
    const modal = element("div", "waxa-studio-modal");
    modal.style.maxWidth = "520px";
    modal.setAttribute("role", "dialog");
    const head = element("div", "waxa-studio-modal-head");
    head.append(element("h3", "", "编辑项目信息"));
    const closeBtn = element("button", "waxa-studio-iconbtn", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => backdrop.remove());
    head.append(closeBtn);

    const body = element("div", "waxa-studio-modal-body");
    const titleIn = element("input", "waxa-studio-input");
    titleIn.value = p.title || "";
    const categoryIn = element("input", "waxa-studio-input");
    categoryIn.value = p.category || "";
    const genreIn = element("input", "waxa-studio-input");
    genreIn.value = p.genre || "";
    const styleIn = element("input", "waxa-studio-input");
    styleIn.value = p.style || "";
    const aspectSel = element("select", "waxa-studio-select");
    for (const ratio of ["16:9", "9:16", "4:3", "3:4", "1:1"]) {
        const opt = element("option", "", ratio);
        opt.value = ratio;
        aspectSel.append(opt);
    }
    aspectSel.value = ["16:9", "9:16", "4:3", "3:4", "1:1"].includes(p.aspect_ratio)
        ? p.aspect_ratio
        : "16:9";
    const descIn = element("textarea", "waxa-studio-textarea");
    descIn.rows = 4;
    descIn.value = p.description || "";

    const mkField = (labelText, ctl) => {
        const f = element("div", "waxa-studio-field");
        f.append(element("label", "waxa-studio-label", labelText), ctl);
        return f;
    };
    const metaRow = element("div");
    metaRow.style.cssText = "display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;";
    metaRow.append(
        mkField("分类", categoryIn),
        mkField("题材", genreIn),
        mkField("风格", styleIn),
    );
    body.append(
        mkField("项目名称", titleIn),
        metaRow,
        mkField("画面比例", aspectSel),
        mkField("项目简介", descIn),
    );

    const foot = element("div", "waxa-studio-modal-foot");
    const cancelBtn = element("button", "waxa-studio-btn", "取消");
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", () => backdrop.remove());
    const saveBtn = element("button", "waxa-studio-btn is-primary", "保存");
    saveBtn.type = "button";
    saveBtn.addEventListener("click", async () => {
        saveBtn.disabled = true;
        try {
            const title = titleIn.value.trim();
            if (!title) throw new Error("项目名称不能为空");
            await call("/waxa/projects/update", {
                json: {
                    id: p.id,
                    title,
                    category: categoryIn.value.trim(),
                    genre: genreIn.value.trim(),
                    style: styleIn.value.trim(),
                    aspect_ratio: aspectSel.value,
                    description: descIn.value.trim(),
                },
            });
            backdrop.remove();
            flash("项目信息已保存", "success");
            await loadList();
            if (state.project?.id === p.id) await reloadProject();
            else paint();
        } catch (err) {
            saveBtn.disabled = false;
            flash(err?.message || "保存失败", "error");
        }
    });
    foot.append(cancelBtn, saveBtn);
    modal.append(head, body, foot);
    backdrop.append(modal);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);
    titleIn.focus();
}

function buildProjectCard(p, { onOpen } = {}) {
    const isArchived = p.lifecycle === "archived";
    const card = element("article", `waxa-studio-proj-card${isArchived ? " is-archived-card" : ""}`);
    const cover = element("div", "waxa-studio-proj-cover waxa-corner-host");
    const url = mediaThumbUrl(p.cover);
    if (url) {
        const img = element("img");
        img.src = url;
        img.loading = "lazy";
        cover.append(img);
    } else {
        cover.append(element("div", "waxa-studio-proj-placeholder", (p.title || "W")[0].toUpperCase()));
    }
    const moreBtn = element("button", "waxa-corner-tr waxa-corner-more", "⋯");
    moreBtn.type = "button";
    moreBtn.title = "更多操作";
    moreBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openCornerMenu(moreBtn, [
            {
                text: "编辑项目信息",
                onClick: () => openEditProjectModal(p),
            },
            {
                text: isArchived ? "恢复项目" : "归档（隐藏项目）",
                onClick: async () => {
                    await call("/waxa/projects/update", {
                        json: {
                            id: p.id,
                            lifecycle: isArchived ? "active" : "archived",
                        },
                    });
                    flash(isArchived ? `已恢复「${p.title}」` : `已归档「${p.title}」`, "success");
                    await loadList();
                    paint();
                },
            },
            {
                text: "删除（资产保留）",
                danger: true,
                onClick: async () => {
                    const ok = await openConfirmModal({
                        title: "删除项目",
                        message: T.confirmDelProject,
                        confirmLabel: "删除",
                        danger: true,
                    });
                    if (!ok) return;
                    await call(`/waxa/projects/delete?id=${encodeURIComponent(p.id)}`, { method: "DELETE" });
                    await loadList();
                    paint();
                },
            },
        ]);
    });
    cover.append(moreBtn);
    const info = element("div", "waxa-studio-proj-info");
    info.append(element("div", "waxa-studio-proj-title", p.title || T.untitled));
    info.append(
        element(
            "div",
            "waxa-studio-proj-meta",
            `${p.category || "短片"} · ${p.episode_count || 0} 集 · ${p.shot_count || 0} 分镜 · ${p.asset_count || 0} 设定`,
        ),
    );
    card.append(cover, info);
    card.addEventListener("click", (e) => {
        if (!e.target.closest("button")) onOpen?.();
    });
    return card;
}

function paintProjectList(host) {
    const newBtn = element("button", "waxa-studio-btn is-primary", T.newProject);
    newBtn.type = "button";
    newBtn.addEventListener("click", async () => {
        const title = await openPromptModal({ title: "新建项目", label: "项目名称", defaultValue: "未命名短片" });
        if (title === null) return;
        const created = await call("/waxa/projects/create", { json: { title: title.trim() || "未命名短片" } });
        go(created.id);
    });
    paintAppleHeader(host, "Studio", "项目空间与分镜时间轴", newBtn);

    if (!state.projects.length) {
        const empty = element("div", "waxa-studio-empty-box");
        empty.append(element("div", "waxa-studio-empty-title", T.emptyList));
        empty.append(element("p", "waxa-studio-empty-desc", T.emptyHint));
        host.append(empty);
        return;
    }

    const grid = element("div", "waxa-studio-proj-grid");
    for (const p of state.projects) {
        grid.append(buildProjectCard(p, { onOpen: () => go(p.id) }));
    }
    host.append(grid);
}

function paintProjectWorkspace(host) {
    const proj = state.project;
    const ep = currentEpisode();
    const inTimeline = state.tab === "timeline";
    const inEpHome = state.tab === "ep_home";
    const inDocEditor = state.tab === "doc_editor";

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
    if (inDocEditor) {
        const projBtn = element("button", "waxa-studio-crumb-btn", proj.title || T.untitled);
        projBtn.type = "button";
        projBtn.addEventListener("click", () => {
            state.tab = "episodes";
            paint();
        });
        crumbs.append(projBtn);
        addSep();
        const curDoc = (proj.documents || []).find((d) => d.id === state.selectedDocId);
        crumbs.append(element("span", "waxa-studio-crumb-current", curDoc ? curDoc.title : "文档编辑"));
    } else if (inTimeline || inEpHome) {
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
            if (inTimeline) {
                const epHomeBtn = element("button", "waxa-studio-crumb-btn", `${ep.code} · ${ep.title}`);
                epHomeBtn.type = "button";
                epHomeBtn.title = "进入单集主页（成片 / 封面 / 发布）";
                epHomeBtn.addEventListener("click", () => {
                    state.tab = "ep_home";
                    state.mobileDetailOpen = false;
                    state.playingSeq = false;
                    state.playScopeIds = null;
                    paint();
                });
                crumbs.append(epHomeBtn);
                addSep();
                if (state.mobileDetailOpen) {
                    const tlBackBtn = element("button", "waxa-studio-crumb-btn is-current", "分镜时间轴");
                    tlBackBtn.type = "button";
                    tlBackBtn.title = "返回分镜时间轴";
                    tlBackBtn.addEventListener("click", () => {
                        state.mobileDetailOpen = false;
                        state.playingSeq = false;
                        state.playScopeIds = null;
                        paint();
                    });
                    crumbs.append(tlBackBtn);
                } else {
                    crumbs.append(element("span", "waxa-studio-crumb-current", "分镜时间轴"));
                }
            } else {
                crumbs.append(element("span", "waxa-studio-crumb-current", `${ep.code} · ${ep.title}`));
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
    else if (inEpHome) paintEpisodeHome(body);
    else if (inDocEditor) paintDocumentEditor(body);
    else paintEpisodesTab(body);
    host.append(body);
}

const DOC_KIND_LABELS = { note: "灵感", chapter: "章节", script: "脚本", outline: "大纲" };
const SLOT_KIND_LABELS = { image: "插图", video: "视频", audio: "音频" };

function paintDocumentEditor(host) {
    const proj = state.project;
    const docs = proj.documents || [];
    const doc = docs.find((d) => d.id === state.selectedDocId) || docs[0];
    if (!doc) {
        state.tab = "episodes";
        paint();
        return;
    }
    state.selectedDocId = doc.id;

    const wrap = element("div");
    wrap.style.cssText = "display:grid;grid-template-columns:minmax(0,1.4fr) minmax(280px,1fr);gap:18px;padding:18px;max-width:1440px;margin:0 auto;width:100%;box-sizing:border-box;";

    // Left: Markdown editor
    const left = element("section", "waxa-studio-home-section");
    left.style.cssText = "display:flex;flex-direction:column;gap:12px;";

    const topRow = element("div");
    topRow.style.cssText = "display:flex;gap:8px;align-items:center;flex-wrap:wrap;";
    const kindSel = element("select", "waxa-studio-select");
    kindSel.style.width = "110px";
    for (const [k, lbl] of Object.entries(DOC_KIND_LABELS)) {
        const opt = element("option", "", lbl);
        opt.value = k;
        kindSel.append(opt);
    }
    kindSel.value = doc.kind || "note";

    const titleIn = element("input", "waxa-studio-input");
    titleIn.style.flex = "1";
    titleIn.value = doc.title || "";
    titleIn.placeholder = "标题（灵感、章节名或脚本名）";

    const saveBtn = element("button", "waxa-studio-btn is-primary", T.save);
    saveBtn.type = "button";
    const exportMdBtn = element("button", "waxa-studio-btn", "导出 MD");
    exportMdBtn.type = "button";
    const promoteBtn = element("button", "waxa-studio-btn", "推入分镜时间轴");
    promoteBtn.type = "button";
    const delDocBtn = element("button", "waxa-studio-btn is-danger", T.remove);
    delDocBtn.type = "button";

    const contentTa = element("textarea", "waxa-studio-textarea");
    contentTa.rows = 22;
    contentTa.style.cssText = "width:100%;min-height:460px;line-height:1.65;font-size:14px;";
    contentTa.placeholder = "在这里自由记录灵感、撰写连载小说章节或脚本。需要配图/音频时，在右侧添加媒体槽即可，无需强行进入视频流程。";
    contentTa.value = doc.content || "";

    saveBtn.addEventListener("click", async () => {
        await call("/waxa/projects/documents", {
            json: {
                action: "update",
                project_id: proj.id,
                document_id: doc.id,
                kind: kindSel.value,
                title: titleIn.value.trim() || "未命名文档",
                content: contentTa.value,
            },
        });
        flash("文档已保存", "success");
        await reloadProject();
    });

    exportMdBtn.addEventListener("click", () => {
        const slotLines = (doc.slots || []).map((sl) => {
            const url = sl.media?.path || sl.media?.url || "(待生成)";
            return `\n> [${SLOT_KIND_LABELS[sl.kind] || sl.kind}] ${sl.title}: ${url}`;
        });
        const md = `# ${titleIn.value.trim() || doc.title}\n\n${contentTa.value}${slotLines.length ? `\n\n---\n${slotLines.join("\n")}\n` : ""}`;
        const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `${(titleIn.value.trim() || doc.title || "document").replace(/[\\/:*?"<>|]/g, "_")}.md`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });

    promoteBtn.addEventListener("click", async () => {
        const eps = proj.episodes || [];
        let epId = eps[0]?.id || "";
        if (!epId) {
            const createdEp = await call("/waxa/projects/episodes", {
                json: { action: "create", project_id: proj.id, title: doc.title || "第1集" },
            });
            epId = createdEp.episode?.id || "";
        }
        if (!epId) return;
        const ok = await openConfirmModal({
            title: "推入分镜时间轴",
            message: `将当前文档的媒体槽/脚本内容生成分镜并追加到「${eps[0]?.code || "EP01"}」时间轴？`,
            confirmLabel: "确认推入",
        });
        if (!ok) return;
        const res = await call("/waxa/projects/documents", {
            json: { action: "promote", project_id: proj.id, document_id: doc.id, episode_id: epId },
        });
        flash(`已推入 ${res.created_count || 0} 个分镜`, "success");
        state.selectedEpisodeId = epId;
        state.tab = "timeline";
        await reloadProject();
    });

    delDocBtn.addEventListener("click", async () => {
        const ok = await openConfirmModal({
            title: "删除文档",
            message: `确定删除「${doc.title}」及其媒体槽？已生成的资产文件不会被删除。`,
            confirmLabel: "删除",
            danger: true,
        });
        if (!ok) return;
        await call("/waxa/projects/documents", {
            json: { action: "delete", project_id: proj.id, document_id: doc.id },
        });
        state.selectedDocId = null;
        state.tab = "episodes";
        flash("文档已删除", "success");
        await reloadProject();
    });

    topRow.append(kindSel, titleIn, saveBtn, exportMdBtn, promoteBtn, delDocBtn);
    left.append(topRow, contentTa);

    // Right: Media slots (illustrations / audio / clips)
    const right = element("section", "waxa-studio-home-section");
    right.style.cssText = "display:flex;flex-direction:column;gap:12px;";
    const rHead = element("div", "waxa-studio-home-head");
    rHead.append(element("h3", "waxa-studio-home-title", `媒体槽 (${(doc.slots || []).length})`));
    const addSlotBtn = element("button", "waxa-studio-btn is-primary", "＋ 添加插图 / 媒体槽");
    addSlotBtn.type = "button";
    addSlotBtn.addEventListener("click", async () => {
        const title = await openPromptModal({
            title: "新建媒体槽",
            label: "槽位标题（如：第一章雨夜插图）",
            defaultValue: `插图 ${(doc.slots || []).length + 1}`,
        });
        if (title === null) return;
        await call("/waxa/projects/documents", {
            json: { action: "create_slot", project_id: proj.id, document_id: doc.id, title: title.trim() || "插图槽", kind: "image" },
        });
        flash("已添加媒体槽", "success");
        await reloadProject();
    });
    rHead.append(addSlotBtn);
    right.append(rHead);

    const slots = doc.slots || [];
    if (!slots.length) {
        right.append(
            element(
                "div",
                "waxa-studio-empty-box",
                "暂无媒体槽。你可以为小说/脚本的任意段落添加插图、配音或视频占位，手动挑选素材或交给 Agent 自动填充。",
            ),
        );
    } else {
        for (const sl of slots) {
            const card = element("div", "waxa-ep-pub-row");
            card.style.cssText = "flex-direction:column;align-items:stretch;gap:8px;";
            const headLine = element("div");
            headLine.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;";
            headLine.append(
                element("div", "waxa-studio-proj-title", `[${SLOT_KIND_LABELS[sl.kind] || sl.kind}] ${sl.title}`),
                element("span", "waxa-studio-hint", sl.asset_id ? "已填充" : "待生成"),
            );
            card.append(headLine);

            if (sl.media?.url) {
                if (sl.media.kind === "audio") {
                    const au = document.createElement("audio");
                    au.controls = true;
                    au.src = sl.media.url;
                    au.style.width = "100%";
                    card.append(au);
                } else {
                    const img = document.createElement("img");
                    img.src = mediaThumbUrl(sl.media) || sl.media.url;
                    img.style.cssText = "width:100%;max-height:180px;object-fit:contain;border-radius:6px;background:rgba(0,0,0,.3);";
                    card.append(img);
                }
            }

            const pIn = element("input", "waxa-studio-input");
            pIn.placeholder = "提示词 / 画面描述（供自己或 Agent 生成使用）";
            pIn.value = sl.prompt || "";
            pIn.addEventListener("change", async () => {
                await call("/waxa/projects/documents", {
                    json: { action: "update_slot", project_id: proj.id, slot_id: sl.id, prompt: pIn.value.trim() },
                });
                flash("槽位提示词已保存", "success");
            });
            card.append(pIn);

            const actRow = element("div");
            actRow.style.cssText = "display:flex;gap:6px;flex-wrap:wrap;";
            const pickBtn = element("button", "waxa-studio-btn", sl.asset_id ? "替换素材" : "从资产库填充");
            pickBtn.type = "button";
            pickBtn.addEventListener("click", () => {
                openAssetPicker({
                    kind: "all",
                    title: `为「${sl.title}」选择素材`,
                    onPick: async (asset) => {
                        await call("/waxa/projects/documents", {
                            json: { action: "update_slot", project_id: proj.id, slot_id: sl.id, asset_id: asset.id },
                        });
                        flash("已填充媒体槽", "success");
                        await reloadProject();
                    },
                });
            });
            const delSlBtn = element("button", "waxa-studio-btn is-danger", T.remove);
            delSlBtn.type = "button";
            delSlBtn.addEventListener("click", async () => {
                await call("/waxa/projects/documents", {
                    json: { action: "delete_slot", project_id: proj.id, slot_id: sl.id },
                });
                await reloadProject();
            });
            actRow.append(pickBtn, delSlBtn);
            card.append(actRow);
            right.append(card);
        }
    }

    wrap.append(left, right);
    host.append(wrap);
}

let _activeCornerMenu = null;
function closeCornerMenu() {
    if (_activeCornerMenu) {
        _activeCornerMenu.remove();
        _activeCornerMenu = null;
    }
}
document.addEventListener("click", closeCornerMenu);

function openCornerMenu(anchorBtn, items) {
    const prevAnchor = _activeCornerMenu?._anchorBtn;
    closeCornerMenu();
    if (prevAnchor === anchorBtn) return;

    const menu = element("div", "waxa-studio-cardmenu");
    menu._anchorBtn = anchorBtn;
    for (const item of items) {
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
    const rect = anchorBtn.getBoundingClientRect();
    const mw = menu.offsetWidth || 156;
    const mh = menu.offsetHeight || 120;
    const left = Math.max(8, Math.min(window.innerWidth - mw - 8, rect.right - mw));
    const top = rect.bottom + 6 + mh > window.innerHeight ? Math.max(8, rect.top - mh - 6) : rect.bottom + 6;
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
    menu.style.zIndex = "9999";
    _activeCornerMenu = menu;
}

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

function paintEpisodesTab(host) {
    const proj = state.project;
    const allEps = proj.episodes || [];
    const eps = allEps.filter((e) => e.lifecycle !== "archived");
    const archivedEps = state.hideArchived === false
        ? allEps.filter((e) => e.lifecycle === "archived")
        : [];
    const allShots = proj.shots || [];
    const docs = proj.documents || [];

    const pageWrap = element("div", "waxa-studio-home-container");

    // 0. 灵感创作（自由文字 / 小说章节 / 脚本 + 内联媒体槽）
    const docSection = element("section", "waxa-studio-home-section");
    const docHead = element("div", "waxa-studio-home-head");
    const docHeadLeft = element("div", "waxa-studio-home-head-left");
    docHeadLeft.append(
        element("h2", "waxa-studio-home-title", "灵感创作"),
        element("span", "waxa-studio-home-sub", `共 ${docs.length} 篇`),
    );
    const newDocBtn = element("button", "waxa-studio-btn is-accent-outline", "＋ 新建灵感 / 章节");
    newDocBtn.type = "button";
    newDocBtn.addEventListener("click", async () => {
        const title = await openPromptModal({
            title: "新建灵感 / 章节文档",
            label: "文档标题（如：第一章 雨夜重逢 / 角色设定随记）",
            defaultValue: `新文档 ${docs.length + 1}`,
        });
        if (title === null) return;
        const res = await call("/waxa/projects/documents", {
            json: { action: "create", project_id: proj.id, kind: "chapter", title: title.trim() || "未命名文档" },
        });
        state.selectedDocId = res.document?.id || null;
        state.tab = "doc_editor";
        await reloadProject();
    });
    docHead.append(docHeadLeft, newDocBtn);
    docSection.append(docHead);
    if (!docs.length) {
        docSection.append(
            element(
                "div",
                "waxa-studio-empty-box",
                "在这里记录零散灵感、撰写连载小说章节或脚本，并在任意段落挂载插图/音频槽；无需进入视频时间轴即可独立完成图文创作。",
            ),
        );
    } else {
        const docGrid = element("div", "waxa-ep-pub-list");
        for (const d of docs) {
            const row = element("div", "waxa-ep-pub-row");
            row.style.cursor = "pointer";
            const slotCount = (d.slots || []).length;
            const emptySlots = (d.slots || []).filter((s) => !s.asset_id).length;
            const left = element("div");
            left.append(
                element("div", "waxa-studio-proj-title", `[${DOC_KIND_LABELS[d.kind] || d.kind}] ${d.title}`),
                element(
                    "div",
                    "waxa-studio-hint",
                    `${slotCount} 媒体槽${emptySlots ? `（${emptySlots} 待生成）` : ""} · 更新于 ${d.updated_at || ""}`,
                ),
            );
            const openBtn = element("button", "waxa-studio-btn is-subtle", "打开编辑");
            openBtn.type = "button";
            openBtn.addEventListener("click", (ev) => {
                ev.stopPropagation();
                state.selectedDocId = d.id;
                state.tab = "doc_editor";
                paint();
            });
            row.addEventListener("click", () => {
                state.selectedDocId = d.id;
                state.tab = "doc_editor";
                paint();
            });
            row.append(left, openBtn);
            docGrid.append(row);
        }
        docSection.append(docGrid);
    }
    pageWrap.append(docSection);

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

        // Bottom-Left: Type / Info tags only
        const bl = element("div", "waxa-corner-bl");
        bl.append(
            element("span", "waxa-corner-tag", kindLabel(ep.kind)),
            element("span", "waxa-corner-tag", `${epShots.length} 镜 · ${totalSec.toFixed(1)}s`),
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
        const shotCnt = epShots.length || ep.shot_count || 0;
        const shotSec = totalSec || Number(ep.total_seconds || 0);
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

    let assetFilterType = state.studioAssetFilter || "all";
    let assetMultiMode = false;
    const selectedStudioAssetIds = new Set();

    const multiToggleBtn = element("button", "waxa-studio-btn", "多选");
    multiToggleBtn.type = "button";
    assetHeadRight.append(multiToggleBtn, addAssetBtn);
    assetHead.append(assetHeadRight);
    assetSection.append(assetHead);

    // Category filter bar
    const filterBar = element("div", "waxa-studio-filter-bar");
    const assetBodyHost = element("div");
    assetSection.append(filterBar, assetBodyHost);

    const renderProjectAssetsBody = () => {
        filterBar.replaceChildren();
        assetBodyHost.replaceChildren();
        if (_studioAssetMasonryObserver) _studioAssetMasonryObserver.disconnect();
        _studioAssetMasonryGrid = null;
        _studioAssetMasonryWidth = 0;

        const allAssets = proj.assets || [];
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
                state.studioAssetFilter = k;
                renderProjectAssetsBody();
            });
            filterBar.append(pill);
        }

        if (assetMultiMode || selectedStudioAssetIds.size > 0) {
            const bulkBar = element("div");
            bulkBar.style.cssText = "display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:8px 10px;border-radius:8px;background:#ffffff;border:1px solid var(--waxa-prj-line);margin-bottom:10px;";
            bulkBar.append(element("span", "waxa-studio-label", `已选中：${selectedStudioAssetIds.size}`));

            const mergeBtn = element("button", "waxa-studio-btn is-primary", "合并为多版本资产集");
            mergeBtn.type = "button";
            mergeBtn.disabled = selectedStudioAssetIds.size < 2;
            mergeBtn.addEventListener("click", async () => {
                const ids = [...selectedStudioAssetIds];
                if (ids.length < 2) return;
                const first = allAssets.find((a) => a.id === ids[0]);
                const name = await openPromptModal({
                    title: "合并为多版本资产集",
                    label: "合并后的资产名称",
                    defaultValue: first?.name || "未命名资产集",
                });
                if (name === null) return;
                await call("/waxa/projects/assets", {
                    json: { action: "merge", project_id: proj.id, studio_asset_ids: ids, name: name.trim() || first?.name },
                });
                selectedStudioAssetIds.clear();
                assetMultiMode = false;
                flash("已合并为多版本资产集", "success");
                await reloadProject();
            });

            const typeSel = element("select", "waxa-studio-select");
            typeSel.style.width = "auto";
            for (const [val, lbl] of STUDIO_ASSET_TYPES) {
                const opt = element("option", "", `改分类：${lbl}`);
                opt.value = val;
                typeSel.append(opt);
            }
            const applyTypeBtn = element("button", "waxa-studio-btn", "应用分类");
            applyTypeBtn.type = "button";
            applyTypeBtn.disabled = selectedStudioAssetIds.size === 0;
            applyTypeBtn.addEventListener("click", async () => {
                await call("/waxa/projects/assets", {
                    json: { action: "bulk_type", project_id: proj.id, studio_asset_ids: [...selectedStudioAssetIds], type: typeSel.value },
                });
                selectedStudioAssetIds.clear();
                assetMultiMode = false;
                flash("已批量更新分类", "success");
                await reloadProject();
            });

            const bulkDelBtn = element("button", "waxa-studio-btn is-danger", "批量移除");
            bulkDelBtn.type = "button";
            bulkDelBtn.disabled = selectedStudioAssetIds.size === 0;
            bulkDelBtn.addEventListener("click", async () => {
                const ok = await openConfirmModal({
                    title: "批量移除资产",
                    message: `确认从当前项目移除选中的 ${selectedStudioAssetIds.size} 个资产？`,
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
            });

            const groupBtn = element("button", "waxa-studio-btn", "归入集合");
            groupBtn.type = "button";
            groupBtn.disabled = selectedStudioAssetIds.size < 2;
            groupBtn.addEventListener("click", async () => {
                const ids = [...selectedStudioAssetIds];
                if (ids.length < 2) return;
                const first = allAssets.find((a) => a.id === ids[0]);
                await call("/waxa/projects/assets", {
                    json: { action: "group", project_id: proj.id, studio_asset_ids: ids },
                });
                selectedStudioAssetIds.clear();
                assetMultiMode = false;
                flash(`已将 ${ids.length - 1} 个附属资产归入「${first?.name || "主资产"}」集合`, "success");
                await reloadProject();
            });

            bulkBar.append(mergeBtn, groupBtn, typeSel, applyTypeBtn, bulkDelBtn);
            assetBodyHost.append(bulkBar);
        }

        const list =
            assetFilterType === "all"
                ? topAssets
                : topAssets.filter((a) => typeOfAsset(a) === assetFilterType);
        if (!list.length) {
            assetBodyHost.append(element("div", "waxa-studio-empty-box", "暂无该分类的项目资产，点击右上角「＋ 新建资产」添加。"));
            return;
        }
        const assetGrid = element("div", "waxa-studio-asset-grid");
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

            // Top-Left: selection checkbox only in multi-select mode; the title
            // lives below the image so it never covers the artwork.
            if (assetMultiMode) {
                const tl = element("div", "waxa-corner-tl");
                const cb = document.createElement("input");
                cb.type = "checkbox";
                cb.checked = isSel;
                cb.title = "选择该资产";
                cb.style.cssText = "width:15px;height:15px;margin:0;display:block;cursor:pointer;";
                cb.addEventListener("click", (e) => {
                    e.stopPropagation();
                    if (cb.checked) selectedStudioAssetIds.add(item.id);
                    else selectedStudioAssetIds.delete(item.id);
                    renderProjectAssetsBody();
                });
                tl.append(cb);
                cover.append(tl);
            }

            // Top-Right: Hidden actions menu (...)
            const moreBtn = element("button", "waxa-corner-tr waxa-corner-more", "⋯");
            moreBtn.type = "button";
            moreBtn.title = "更多操作";
            moreBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                openCornerMenu(moreBtn, [
                    { text: "查看详情", onClick: () => openStudioAssetDetailModal(proj, item) },
                    {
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
                    },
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
                                title: "移除项目资产",
                                message: `确认从当前项目移除「${item.name}」？（原始媒体文件保留）`,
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
                ]);
            });

            // Bottom-Left: Compact info tags (category + p/v/a/t + vN + collection)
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
            card.addEventListener("click", () => {
                if (assetMultiMode) {
                    if (selectedStudioAssetIds.has(item.id)) selectedStudioAssetIds.delete(item.id);
                    else selectedStudioAssetIds.add(item.id);
                    renderProjectAssetsBody();
                } else {
                    openStudioAssetDetailModal(proj, item);
                }
            });
            assetGrid.append(card);
        }
        assetBodyHost.append(assetGrid);
        observeStudioAssetMasonryGrid(assetGrid, assetBodyHost);
    };

    multiToggleBtn.addEventListener("click", () => {
        assetMultiMode = !assetMultiMode;
        if (!assetMultiMode) selectedStudioAssetIds.clear();
        multiToggleBtn.classList.toggle("is-accent-outline", assetMultiMode);
        renderProjectAssetsBody();
    });
    renderProjectAssetsBody();
    pageWrap.append(assetSection);
    host.append(pageWrap);
}

function paintEpisodeHome(host) {
    const proj = state.project;
    const ep = currentEpisode();
    if (!proj || !ep) {
        host.append(element("div", "waxa-studio-empty-box", "未找到当前单集"));
        return;
    }
    const epShots = currentShots();
    const epCuts = (proj.cuts || []).filter((c) => c.episode_id === ep.id);
    const wrap = element("div", "waxa-ep-home");

    // Hero bar
    const hero = element("div", "waxa-ep-hero");
    const heroInfo = element("div");
    heroInfo.append(
        element("h2", "waxa-studio-home-title", `${ep.code} · ${ep.title}`),
        element(
            "div",
            "waxa-studio-hint",
            `${epShots.length} 个激活分镜 · ${epCuts.length} 个成片版本${ep.synopsis ? ` · ${ep.synopsis}` : ""}`,
        ),
    );
    const heroBtns = element("div");
    heroBtns.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;";
    const goTimelineBtn = element("button", "waxa-studio-btn is-accent-outline", "编辑分镜 →");
    goTimelineBtn.type = "button";
    goTimelineBtn.addEventListener("click", () => {
        state.tab = "timeline";
        state.mobileDetailOpen = false;
        state.selectedShotId = epShots[0]?.id || null;
        go(proj.id, ep.id);
    });
    heroBtns.append(goTimelineBtn);
    hero.append(heroInfo, heroBtns);
    wrap.append(hero);

    // 1. 本集成片
    const cutSec = element("section", "waxa-studio-home-section");
    const cutHead = element("div", "waxa-studio-home-head");
    const cutHeadLeft = element("div", "waxa-studio-home-head-left");
    cutHeadLeft.append(
        element("h3", "waxa-studio-home-title", "本集成片"),
        element("span", "waxa-studio-home-sub", `共 ${epCuts.length} 个版本`),
    );
    cutHead.append(cutHeadLeft);
    const cutBtns = element("div");
    cutBtns.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;align-items:center;";
    const impCutBtn = element("button", "waxa-studio-btn is-accent-outline", "＋ 导入成片");
    impCutBtn.type = "button";
    impCutBtn.addEventListener("click", async () => {
        const title = await openPromptModal({
            title: "导入外部成片",
            label: "成片名称",
            placeholder: "如：v1_抖音古风bgm版",
            defaultValue: `${ep.code} 外部成片`,
        });
        if (!title) return;
        openAssetPicker({
            kind: "video",
            title: `为「${ep.code}」选择成片视频`,
            onPick: async (asset) => {
                await call("/waxa/projects/cuts", {
                    json: {
                        action: "create",
                        project_id: proj.id,
                        episode_id: ep.id,
                        title: title.trim(),
                        asset_id: asset.id,
                        duration_sec: Number(asset.duration || 0),
                    },
                });
                flash("已导入成片", "success");
                await reloadProject();
            },
        });
    });
    const cutMoreBtn = element("button", "waxa-studio-btn", "⋯");
    cutMoreBtn.type = "button";
    cutMoreBtn.title = "更多成片操作";
    cutMoreBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openCornerMenu(cutMoreBtn, [
            {
                text: "扫描 Cuts 目录",
                onClick: async () => {
                    const res = await call("/waxa/projects/cuts", {
                        json: { action: "scan", project_id: proj.id, episode_id: ep.id },
                    });
                    flash(res.imported ? `已同步 ${res.imported} 条成片` : "未发现新成片", res.imported ? "success" : "info");
                    if (res.imported) await reloadProject();
                },
            },
        ]);
    });
    cutBtns.append(impCutBtn, cutMoreBtn);
    cutHead.append(cutBtns);
    cutSec.append(cutHead);
    if (!epCuts.length) {
        cutSec.append(element("div", "waxa-studio-empty-box", "本集暂无成片。可进入分镜时间轴「导出成片」，或将外部剪辑好的 v1/v2.mp4 放入 Cuts 目录后扫描。"));
    } else {
        const cGrid = element("div", "waxa-studio-proj-grid");
        for (const cut of epCuts) {
            const card = element("article", "waxa-studio-proj-card waxa-ep-card");
            const cover = element("div", "waxa-studio-proj-cover waxa-corner-host");
            const thumb = mediaThumbUrl(cut.media);
            if (thumb) {
                const img = element("img");
                img.src = thumb;
                cover.append(img);
            } else {
                cover.append(element("div", "waxa-studio-proj-placeholder", "🎬 成片"));
            }
            const tl = element("div", "waxa-corner-tl", cut.title || "成片");
            const moreBtn = element("button", "waxa-corner-tr waxa-corner-more", "⋯");
            moreBtn.type = "button";
            const mItems = [];
            if (cut.media?.url) {
                mItems.push({
                    text: "下载成片",
                    onClick: () => {
                        const a = document.createElement("a");
                        a.href = cut.media.url;
                        a.download = cut.media.name || `${cut.title || "cut"}.mp4`;
                        a.click();
                    },
                });
            }
            mItems.push({
                text: T.remove,
                danger: true,
                onClick: async () => {
                    const ok = await openConfirmModal({
                        title: "移除成片记录",
                        message: "确认移除这条成片记录？（磁盘文件保留）",
                        confirmLabel: "移除",
                        danger: true,
                    });
                    if (!ok) return;
                    await call("/waxa/projects/cuts", { json: { action: "delete", project_id: proj.id, cut_id: cut.id } });
                    await reloadProject();
                },
            });
            moreBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                openCornerMenu(moreBtn, mItems);
            });
            const bl = element("div", "waxa-corner-bl");
            bl.append(element("span", "waxa-corner-tag is-mono", "v"));
            if (cut.duration_sec) bl.append(element("span", "waxa-corner-tag", `${Number(cut.duration_sec).toFixed(1)}s`));
            cover.append(tl, moreBtn, bl);
            if (cut.media?.url) {
                const pBtn = element("button", "waxa-corner-br waxa-corner-action", "▶ 播放");
                pBtn.type = "button";
                pBtn.addEventListener("click", (e) => {
                    e.stopPropagation();
                    openCutPlayerModal(cut);
                });
                cover.append(pBtn);
                cover.addEventListener("click", (e) => {
                    if (!e.target.closest("button")) openCutPlayerModal(cut);
                });
            }
            card.append(cover);
            cGrid.append(card);
        }
        cutSec.append(cGrid);
    }
    wrap.append(cutSec);

    // 2. 发布基本信息（标题 / 描述 / 标签三件套）
    const pubInfoSec = element("section", "waxa-studio-home-section");
    const pubInfoHead = element("div", "waxa-studio-home-head");
    pubInfoHead.append(element("h3", "waxa-studio-home-title", "发布基本信息"));
    const savePubBtn = element("button", "waxa-studio-btn is-accent-outline", "保存发布信息");
    savePubBtn.type = "button";
    pubInfoHead.append(savePubBtn);
    pubInfoSec.append(pubInfoHead);

    const ptIn = element("input", "waxa-studio-input");
    ptIn.placeholder = `发布标题（默认可填：${ep.title}）`;
    ptIn.value = ep.publish_title || "";
    const pdIn = element("textarea", "waxa-studio-textarea");
    pdIn.rows = 3;
    pdIn.placeholder = "发布文案 / 简介…";
    pdIn.value = ep.publish_desc || "";
    const ptagIn = element("input", "waxa-studio-input");
    ptagIn.placeholder = "标签1, 标签2, 标签3（支持中英文逗号）";
    ptagIn.value = ep.publish_tags || "";
    const mkPF = (l, c) => {
        const f = element("div", "waxa-studio-field");
        f.append(element("label", "waxa-studio-label", l), c);
        return f;
    };
    const pubForm = element("div");
    pubForm.style.cssText = "display:flex;flex-direction:column;gap:10px;";
    pubForm.append(mkPF("发布标题", ptIn), mkPF("发布描述", pdIn), mkPF("发布标签", ptagIn));
    savePubBtn.addEventListener("click", async () => {
        await call("/waxa/projects/episodes", {
            json: {
                action: "update_publish",
                project_id: proj.id,
                episode_id: ep.id,
                publish_title: ptIn.value.trim(),
                publish_desc: pdIn.value.trim(),
                publish_tags: ptagIn.value.trim(),
            },
        });
        ep.publish_title = ptIn.value.trim();
        ep.publish_desc = pdIn.value.trim();
        ep.publish_tags = ptagIn.value.trim();
        flash("发布基本信息已保存", "success");
    });
    pubInfoSec.append(pubForm);
    wrap.append(pubInfoSec);

    // 3. 多比例封面设置 (3:4, 16:9, 4:3, 9:16)
    const covSec = element("section", "waxa-studio-home-section");
    covSec.append(element("div", "waxa-studio-home-head", element("h3", "waxa-studio-home-title", "多比例平台封面")));
    const covGrid = element("div", "waxa-ep-cover-grid");
    const COVER_RATIOS = [
        ["3:4", "3:4 竖版海报（小红书/B站竖屏）", "3 / 4"],
        ["16:9", "16:9 横版封面（B站/YouTube）", "16 / 9"],
        ["4:3", "4:3 传统封面", "4 / 3"],
        ["9:16", "9:16 竖屏封面（抖音/快手）", "9 / 16"],
    ];
    for (const [ratio, label, cssRatio] of COVER_RATIOS) {
        const covCard = element("div", "waxa-ep-cover-card");
        const covData = (ep.covers || {})[ratio] || null;
        const frame = element("div", "waxa-ep-cover-frame");
        frame.style.aspectRatio = cssRatio;
        const thumb = mediaThumbUrl(covData?.media);
        if (thumb) {
            const im = document.createElement("img");
            im.src = thumb;
            frame.append(im);
        } else {
            frame.append(element("span", "waxa-studio-hint", ratio));
        }
        const btns = element("div");
        btns.style.cssText = "display:flex;gap:6px;";
        const pickCBtn = element("button", "waxa-studio-btn", covData ? "更换" : "设置封面");
        pickCBtn.type = "button";
        pickCBtn.style.flex = "1";
        pickCBtn.addEventListener("click", () => {
            openAssetPicker({
                kind: "image",
                title: `选择 ${ratio} 封面图`,
                onPick: async (asset) => {
                    await call("/waxa/projects/episodes", {
                        json: {
                            action: "update_publish",
                            project_id: proj.id,
                            episode_id: ep.id,
                            covers: { [ratio]: { asset_id: asset.id } },
                        },
                    });
                    flash(`已设置 ${ratio} 封面`, "success");
                    await reloadProject();
                },
            });
        });
        btns.append(pickCBtn);
        if (covData) {
            const clrBtn = element("button", "waxa-studio-btn is-danger", "清除");
            clrBtn.type = "button";
            clrBtn.addEventListener("click", async () => {
                await call("/waxa/projects/episodes", {
                    json: {
                        action: "update_publish",
                        project_id: proj.id,
                        episode_id: ep.id,
                        covers: { [ratio]: { asset_id: "" } },
                    },
                });
                await reloadProject();
            });
            btns.append(clrBtn);
        }
        covCard.append(frame, element("div", "waxa-studio-hint", label), btns);
        covGrid.append(covCard);
    }
    covSec.append(covGrid);
    wrap.append(covSec);

    // 4. 平台发布与数据统计
    const statSec = element("section", "waxa-studio-home-section");
    const statHead = element("div", "waxa-studio-home-head");
    statHead.append(element("h3", "waxa-studio-home-title", "平台发布与数据统计"));
    const addPubBtn = element("button", "waxa-studio-btn is-accent-outline", "＋ 添加发布记录");
    addPubBtn.type = "button";
    const openPubModal = (existing = null) => {
        const back = element("div", "waxa-studio-modal-back");
        const mod = element("div", "waxa-studio-modal");
        mod.style.maxWidth = "480px";
        const close = () => back.remove();
        const hd = element("div", "waxa-studio-modal-head");
        hd.append(element("h3", "", existing ? `更新数据 · ${existing.platform}` : "添加发布平台记录"));
        const xb = element("button", "waxa-studio-iconbtn", "×");
        xb.type = "button";
        xb.addEventListener("click", close);
        hd.append(xb);
        const bd = element("div", "waxa-studio-modal-body");
        const platSel = element("select", "waxa-studio-select");
        for (const p of ["B站", "抖音", "小红书", "YouTube", "微信视频号", "CivitAI", "其他"]) {
            const opt = element("option", "", p);
            opt.value = p;
            platSel.append(opt);
        }
        platSel.value = existing?.platform || "B站";
        const urlIn = element("input", "waxa-studio-input");
        urlIn.placeholder = "作品链接（可选）";
        urlIn.value = existing?.url || "";
        const mkNum = (v) => {
            const i = element("input", "waxa-studio-input");
            i.type = "number";
            i.min = "0";
            i.value = String(v ?? 0);
            return i;
        };
        const viewsIn = mkNum(existing?.views);
        const likesIn = mkNum(existing?.likes);
        const favIn = mkNum(existing?.favorites);
        const cmtIn = mkNum(existing?.comments);
        const grid2 = element("div");
        grid2.style.cssText = "display:grid;grid-template-columns:1fr 1fr;gap:10px;";
        grid2.append(mkPF("播放 / 浏览", viewsIn), mkPF("点赞", likesIn), mkPF("收藏", favIn), mkPF("评论", cmtIn));
        bd.append(mkPF("发布平台", platSel), mkPF("作品链接", urlIn), grid2);

        const ft = element("div", "waxa-studio-modal-foot");
        const cBtn = element("button", "waxa-studio-btn", T.cancel);
        cBtn.type = "button";
        cBtn.addEventListener("click", close);
        const sBtn = element("button", "waxa-studio-btn is-primary", T.save);
        sBtn.type = "button";
        sBtn.addEventListener("click", async () => {
            await call("/waxa/projects/episodes", {
                json: {
                    action: "save_publication",
                    project_id: proj.id,
                    episode_id: ep.id,
                    publication_id: existing?.id || "",
                    platform: platSel.value,
                    url: urlIn.value.trim(),
                    views: Number(viewsIn.value) || 0,
                    likes: Number(likesIn.value) || 0,
                    favorites: Number(favIn.value) || 0,
                    comments: Number(cmtIn.value) || 0,
                },
            });
            close();
            flash("发布统计已保存", "success");
            await reloadProject();
        });
        ft.append(cBtn, sBtn);
        mod.append(hd, bd, ft);
        back.append(mod);
        back.addEventListener("click", (ev) => { if (ev.target === back) close(); });
        document.body.append(back);
    };
    addPubBtn.addEventListener("click", () => openPubModal(null));
    statHead.append(addPubBtn);
    statSec.append(statHead);

    const pubs = ep.publications || [];
    if (!pubs.length) {
        statSec.append(element("div", "waxa-studio-empty-box", "暂无平台发布记录。发布成片后可在此登记各平台链接与播放/点赞/收藏数据。"));
    } else {
        const pList = element("div", "waxa-ep-pub-list");
        for (const pub of pubs) {
            const row = element("div", "waxa-ep-pub-row");
            const left = element("div");
            left.append(
                element("div", "waxa-studio-proj-title", `${pub.platform} · 播放 ${pub.views || 0} · 点赞 ${pub.likes || 0} · 收藏 ${pub.favorites || 0} · 评论 ${pub.comments || 0}`),
                element("div", "waxa-studio-hint", `${pub.url ? `${pub.url} · ` : ""}更新于 ${pub.updated_at || ""}`),
            );
            const right = element("div");
            right.style.cssText = "display:flex;gap:6px;flex-wrap:wrap;";
            const publicationUrl = safeExternalHttpUrl(pub.url);
            if (publicationUrl) {
                const openLink = element("a", "waxa-studio-btn", "打开");
                openLink.href = publicationUrl;
                openLink.target = "_blank";
                openLink.rel = "noopener noreferrer";
                right.append(openLink);
            }
            const editPBtn = element("button", "waxa-studio-btn", "更新数据");
            editPBtn.type = "button";
            editPBtn.addEventListener("click", () => openPubModal(pub));
            const delPBtn = element("button", "waxa-studio-btn is-danger", T.remove);
            delPBtn.type = "button";
            delPBtn.addEventListener("click", async () => {
                await call("/waxa/projects/episodes", {
                    json: { action: "delete_publication", project_id: proj.id, episode_id: ep.id, publication_id: pub.id },
                });
                await reloadProject();
            });
            right.append(editPBtn, delPBtn);
            row.append(left, right);
            pList.append(row);
        }
        statSec.append(pList);
    }
    wrap.append(statSec);

    // 5. 整集 BGM / 音频挂载
    const epAudioSec = element("section", "waxa-studio-home-section");
    const epAudioHead = element("div", "waxa-studio-home-head");
    epAudioHead.append(element("h3", "waxa-studio-home-title", "整集 BGM / 音频"));
    const manageEpAudioBtn = element("button", "waxa-studio-btn is-accent-outline", "＋ 挂载音频");
    manageEpAudioBtn.type = "button";
    manageEpAudioBtn.addEventListener("click", () => {
        openAudioCueModal(proj, ep, {
            scopeType: "episode",
            scopeKey: "",
            scopeTitle: `${ep.code} ${ep.title} · 整集音频`,
        });
    });
    epAudioHead.append(manageEpAudioBtn);
    epAudioSec.append(epAudioHead);
    const epCues = (proj.audio_cues || []).filter(
        (c) => c.episode_id === ep.id && c.scope_type === "episode",
    );
    if (!epCues.length) {
        epAudioSec.append(
            element(
                "div",
                "waxa-studio-empty-box",
                "暂未挂载整集 BGM / 音频。挂载后导出 Resolve/Premiere XML 或剪映草稿时会自动生成独立音轨。",
            ),
        );
    } else {
        const cList = element("div", "waxa-ep-pub-list");
        for (const cue of epCues) {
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
                au.style.cssText = "height:28px;max-width:320px;";
                left.append(au);
            }
            const rmBtn = element("button", "waxa-studio-btn is-danger", T.remove);
            rmBtn.type = "button";
            rmBtn.addEventListener("click", async () => {
                await call("/waxa/projects/audio_cues", {
                    json: { action: "delete", project_id: proj.id, cue_id: cue.id },
                });
                await reloadProject();
            });
            row.append(left, rmBtn);
            cList.append(row);
        }
        epAudioSec.append(cList);
    }
    wrap.append(epAudioSec);
    host.append(wrap);
}

const AUDIO_ROLE_LABELS = { bgm: "BGM", sfx: "音效", dialogue: "台词" };

// Storyboard timeline & sequence player extracted to ./waxa/storyboard.js
let _storyboardApi = null;
function _storyboard() {
    if (!_storyboardApi) {
        _storyboardApi = createStoryboard({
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
        });
    }
    return _storyboardApi;
}
function openAudioCueModal(proj, ep, opts) { return _storyboard().openAudioCueModal(proj, ep, opts); }
function openShotCardMenu(anchorBtn, proj, ep, shot, clipNum) { return _storyboard().openShotCardMenu(anchorBtn, proj, ep, shot, clipNum); }
function paintTimelineTab(host) { return _storyboard().paintTimelineTab(host); }
function buildFilmstripUrl(assetId, startSec, endSec, totalSec) { return _storyboard().buildFilmstripUrl(assetId, startSec, endSec, totalSec); }
// Shot detail panel extracted to ./waxa/shot_detail.js
let _shotDetailApi = null;
function paintShotDetail(host, proj, ep, shot, shots) {
    if (!_shotDetailApi) {
        _shotDetailApi = createShotDetail({
            AUDIO_ROLE_LABELS,
            T,
            assetMetaCache,
            buildFilmstripUrl,
            call,
            element,
            flash,
            openAssetPicker,
            openAudioCueModal,
            openShotCardMenu,
            openStudioAssetDetailModal,
            paint,
            reloadProject,
            state,
            studioTypeLabel,
        });
    }
    return _shotDetailApi.paintShotDetail(host, proj, ep, shot, shots);
}

installLiveSync({ call, state, loadList, paint, currentShots, projectGetUrl });

async function loadGeneralPreferences() {
    try {
        const general = await call("/waxa/settings/general");
        state.hideArchived = general?.hide_archived !== false;
    } catch {
        state.hideArchived = true;
    }
}

paintShell();
mountWaxaSidebar({
    active: /^\/waxa\/?$/.test(window.location.pathname)
        ? "home"
        : window.location.pathname.startsWith("/waxa/settings")
          ? "settings"
          : "studio",
    onSettings: () => {
        window.location.href = "/waxa/assets?settings=1";
    },
});
window.addEventListener("hashchange", () => void applyRoute());
void (async () => {
    await loadGeneralPreferences();
    await applyRoute();
})();
