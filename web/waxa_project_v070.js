// Waxa Studio — Project Workspace (powered by ComfyUI Asset Library)
// Three focused views: Project List -> Project Workspace (Storyboard Timeline / Studio Assets / Cuts).

import { openAssetChoiceModal, openConfirmModal, openPromptModal } from "./studio_dialogs.js";
import { mountWaxaSidebar } from "./waxa_shell_v080.js";
import { installLiveSync } from "./waxa/live_sync.js";
import {
    applyWaxaTheme,
    installWaxaThemeRuntime,
    getWaxaMobileLayout,
    applyWaxaMobileLayout,
    WAXA_MOBILE_LAYOUT_KEY,
} from "./waxa/theme_runtime.js";
import { PLUGIN_VERSION } from "./waxa/version.js";
import {
    safeExternalHttpUrl,
    toCnNum,
    mediaThumbUrl,
    mediaKindShortCode,
} from "./waxa/project_utils.js";
import { createShotDetail } from "./waxa/shot_detail.js";
import { createStoryboard } from "./waxa/storyboard.js";
import { createAssetPicker } from "./waxa/asset_picker.js";
import { createEpisodeHome } from "./waxa/episode_home.js";
import { createStudioAssets } from "./waxa/studio_assets.js";
import { createToolsPage } from "./waxa/tools_page.js";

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
    collapsedGroups: new Set(),
    focusGroup: null,
};

function loadCollapsedGroups() {
    try {
        const raw = window.localStorage?.getItem("waxa_collapsed_groups");
        if (raw) {
            const parsed = JSON.parse(raw);
            if (Array.isArray(parsed)) state.collapsedGroups = new Set(parsed.map(String));
        }
    } catch {}
}

function persistCollapsedGroups() {
    try {
        window.localStorage?.setItem("waxa_collapsed_groups", JSON.stringify([...state.collapsedGroups]));
    } catch {}
}

loadCollapsedGroups();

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

function openPlaceModal({ projectId, episodeId, shotIds, mode = "move", level = "scene", defaultAct = "第一幕", defaultScene = "SCN 1", defaultClip = 1 }) {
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
    let destShots = [];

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
            void loadDestShots(NEW_PROJECT, "");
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
            void loadDestShots(pid, epSel.value);
        } catch (err) {
            if (token !== episodesToken || !backdrop.isConnected) return;
            if (pid === projectId && Array.isArray(state.project?.episodes)) {
                renderEpisodeOptions(
                    state.project.episodes.filter((ep) => ep && ep.lifecycle !== "archived"),
                    preferredId,
                );
                void loadDestShots(pid, epSel.value);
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

    const actSel = element("select", "waxa-studio-select");
    const scnSel = element("select", "waxa-studio-select");
    const shotSel = element("select", "waxa-studio-select");
    const splitChk = document.createElement("input");
    splitChk.type = "checkbox";
    splitChk.checked = true;
    const splitChkRow = mkField("独立成组（插入后在位置划分新幕/场景）", splitChk);
    const scnRow = mkField("场景", scnSel);
    const isActLevel = level === "act";
    scnRow.hidden = isActLevel;
    body.append(
        mkField("目标项目", projSel),
        newProjRow,
        mkField("目标单集", epSel),
        newEpRow,
        mkField("幕", actSel),
        scnRow,
        mkField("插入到分镜后", shotSel),
        splitChkRow,
    );

    const groupDestShots = () => {
        const acts = [];
        const byAct = new Map();
        for (const s of destShots) {
            const a = String(s.act || "第一幕").trim() || "第一幕";
            const sc = String(s.scene || "SCN 1").trim() || "SCN 1";
            if (!byAct.has(a)) {
                byAct.set(a, new Map());
                acts.push(a);
            }
            const scMap = byAct.get(a);
            if (!scMap.has(sc)) scMap.set(sc, []);
            scMap.get(sc).push(s);
        }
        return { acts, byAct };
    };

    const shotLabel = (s) => `${s.code || "Clip"} · ${s.title || "未命名"}`;

    const renderShotOptions = () => {
        shotSel.replaceChildren();
        const { byAct } = groupDestShots();
        const scMap = byAct.get(actSel.value);
        const shots = scMap?.get(scnSel.value) || [];
        const endOpt = element("option", "", "（插入到组末尾）");
        endOpt.value = "end";
        shotSel.append(endOpt);
        for (const s of shots) {
            const opt = element("option", "", shotLabel(s));
            opt.value = s.id;
            shotSel.append(opt);
        }
        shotSel.disabled = !shots.length;
    };

    const renderScnOptions = () => {
        scnSel.replaceChildren();
        const { byAct } = groupDestShots();
        const scMap = byAct.get(actSel.value);
        const scenes = scMap ? [...scMap.keys()] : [];
        for (const sc of scenes) {
            const opt = element("option", "", sc);
            opt.value = sc;
            scnSel.append(opt);
        }
        scnSel.disabled = !scenes.length;
        renderShotOptions();
    };

    const renderActOptions = () => {
        actSel.replaceChildren();
        const { acts } = groupDestShots();
        for (const a of acts) {
            const opt = element("option", "", a);
            opt.value = a;
            actSel.append(opt);
        }
        actSel.disabled = !acts.length;
        renderScnOptions();
    };

    const refreshSplitState = () => {
        const hasDest = destShots.length > 0;
        splitChk.disabled = !hasDest;
        if (!hasDest) splitChk.checked = true;
    };

    const loadDestShots = async (pid, eid) => {
        destShots = [];
        refreshSplitState();
        if (!pid || !eid || pid === NEW_PROJECT || eid === NEW_EPISODE) {
            renderActOptions();
            return;
        }
        try {
            const proj = pid === projectId && state.project?.id === projectId
                ? state.project
                : await call(`/waxa/projects/get?id=${encodeURIComponent(pid)}`);
            destShots = (proj.shots || [])
                .filter((s) => s.episode_id === eid && s.lifecycle !== "archived")
                .sort((a, b) => (a.timeline_order || 0) - (b.timeline_order || 0));
        } catch {
            destShots = [];
        }
        refreshSplitState();
        renderActOptions();
    };

    actSel.addEventListener("change", renderScnOptions);
    scnSel.addEventListener("change", renderShotOptions);

    // Paint the current project immediately from state, then refresh the full
    // lists from the server so the modal stays responsive on slow connections.
    const initialProjects = state.project?.id === projectId ? [state.project] : [];
    renderProjectOptions(initialProjects);
    projSel.value = projectId;
    const initialEpisodes = (state.project?.id === projectId ? (state.project.episodes || []) : [])
        .filter((ep) => ep && ep.id && ep.lifecycle !== "archived");
    if (initialEpisodes.length) {
        renderEpisodeOptions(initialEpisodes, episodeId);
        void loadDestShots(projectId, epSel.value);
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
    epSel.addEventListener("change", () => {
        syncNewRows();
        void loadDestShots(projSel.value, epSel.value);
    });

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

            const afterShotId = shotSel.value && shotSel.value !== "end" ? shotSel.value : "";
            const splitNewGroup = splitChk.checked && destShots.length > 0;
            const nextAct = actSel.value || defaultAct;
            const nextScn = isActLevel ? "" : scnSel.value || defaultScene;
            await call("/waxa/projects/shots", {
                json: {
                    action: isCopy ? "copy" : "move",
                    project_id: projectId,
                    episode_id: episodeId,
                    target_project_id: targetProjectId,
                    target_episode_id: targetEpisodeId,
                    shot_ids: shotIds,
                    act: nextAct,
                    scene: nextScn,
                    clip: 1,
                    after_shot_id: afterShotId,
                    split_new_group: splitNewGroup,
                    split_level: level,
                },
            });
            close();
            if (!isCopy) {
                state.selectedShotIds.clear();
                state.lastShotIdx = -1;
            }
            const destText = [destProjectName, destEpisodeName].filter(Boolean).join(" / ");
            const groupTag = splitNewGroup ? "（独立成组）" : "（并入目标组）";
            flash(
                `${isCopy ? "已复制" : "已移动"} ${shotIds.length} 个片段${destText ? `到「${destText}」` : ""}${groupTag}`,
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
    projSel.focus();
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

// Studio assets, corner menu & episodes tab extracted to ./waxa/studio_assets.js
let _studioAssetsApi = null;
function _studioAssets() {
    if (!_studioAssetsApi) {
        _studioAssetsApi = createStudioAssets({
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
        });
    }
    return _studioAssetsApi;
}
function openCreateStudioAssetModal(proj, defaultParentId = "", defaultEpisodeId = "") {
    return _studioAssets().openCreateStudioAssetModal(proj, defaultParentId, defaultEpisodeId);
}
function openStudioAssetDetailModal(proj, item) { return _studioAssets().openStudioAssetDetailModal(proj, item); }
function restoreStudioAssetDetailRoute() { return _studioAssets().restoreDetailRoute(); }
function closeCornerMenu() { return _studioAssets().closeCornerMenu(); }
function openCornerMenu(anchorBtn, items) { return _studioAssets().openCornerMenu(anchorBtn, items); }
function paintEpisodesTab(host) { return _studioAssets().paintEpisodesTab(host); }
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
        restoreStudioAssetDetailRoute();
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

// Asset picker modal extracted to ./waxa/asset_picker.js
let _assetPickerApi = null;
function openAssetPicker(opts) {
    if (!_assetPickerApi) {
        _assetPickerApi = createAssetPicker({ T, call, element, flash });
    }
    return _assetPickerApi.openAssetPicker(opts);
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
    const prevDetailShot = state._detailShotId || "";
    const detailShotChanged = prevDetailShot !== (state.selectedShotId || "");
    state._scrollKey = curKey;

    if (!state.project || state.tab !== "timeline" || state.mobileDetailOpen) {
        root.classList.remove("is-chrome-collapsed");
    }
    main.replaceChildren();
    if (window.location.pathname.startsWith("/waxa/settings")) {
        paintSettingsPage(main);
        return;
    }
    if (window.location.pathname.startsWith("/waxa/tools")) {
        void paintToolsPage(main);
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
    // Only preserve the inspector scroll position when repainting the same shot;
    // switching to another shot opens the inspector at its top.
    if (!detailShotChanged && prevDetailTop > 0) {
        const d = main.querySelector(".waxa-studio-detail");
        if (d) d.scrollTop = prevDetailTop;
    }
    state._detailShotId = state.selectedShotId || "";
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

/*
 * Shortcut matrix for Settings → 快捷键.
 * Rows are functions, columns are the surfaces that own a key handler:
 * the asset grid (list), its lightbox, and the storyboard timeline
 * (web/waxa_assets_v026.js, web/waxa/storyboard.js).
 * A cell is `true` when that surface uses the row's key, a string when it uses
 * a different one, and absent when the action does not exist there. Because
 * the same table also drives the consistency audit, keep it truthful rather
 * than tidy.
 */
const SHORTCUT_SURFACES = [
    { key: "list", label: "资产库 · 列表" },
    { key: "lightbox", label: "资产详情 · 灯箱" },
    { key: "timeline", label: "项目 · 分镜时间轴" },
];

const SHORTCUT_MATRIX = [
    { name: "全选", key: "Ctrl + A", list: true },
    { name: "取消选择", key: "Alt + A", list: true },
    { name: "框选", key: "拖拽", list: true },
    { name: "归档", key: "A", list: true, lightbox: true, timeline: true },
    { name: "删除（含文件）", key: "D / Del / Backspace", list: true, lightbox: true, timeline: "D / Del / Backspace" },
    {
        name: "移动",
        note: "列表与灯箱里是「加入项目」，时间轴里是「移动到幕 / 场景」，都是把选中的东西放进项目里的指定位置。",
        key: "M",
        list: true,
        lightbox: true,
        timeline: true,
    },
    { name: "移动到文件夹", key: "F", list: true, lightbox: true },
    { name: "编辑标签", key: "E", lightbox: true },
    { name: "评分", key: "0 – 5", list: true, lightbox: true },
    { name: "发布到 CivitAI", key: "P", list: true, lightbox: true },
    { name: "上传到 PicList", key: "U", list: true, lightbox: true },
    {
        name: "合并为多版本",
        key: "V",
        list: true,
        timeline: true,
        note: "时间轴里按选中分镜当前引用的媒体合并为同一全局版本集，不改动剪辑顺序。",
    },
    { name: "拼接成片", key: "S", list: true },
    { name: "打包下载", key: "⇧ + D", list: true, timeline: "⇧ + D" },
    { name: "加载工作流", key: "W", list: true },
    { name: "上一张 / 下一张", key: "← / →", lightbox: true, intentional: "「前一个 / 后一个」在两个界面都是同一个方向直觉，只是灯箱在翻看、时间轴在挪位置。" },
    { name: "复制到幕 / 场景", key: "C", timeline: true },
    { name: "切换定稿", key: "T", timeline: true },
    { name: "连接长镜头", key: "L", timeline: true },
    { name: "同场景内前移 / 后移", key: "← / →", timeline: true, intentional: "同上：方向键表示前一个 / 后一个。" },
    { name: "移到上一个 / 下一个场景", key: "↑ / ↓", timeline: true },
];

const SHORTCUT_GENERAL = [
    ["Esc", "关闭弹窗 / 退出详情"],
    ["Enter", "执行搜索、确认标题、跳转页码"],
];

/** The key a given surface actually uses for one row, or null when unsupported. */
function shortcutCellKey(row, surface) {
    const cell = row[surface];
    if (!cell) return null;
    return cell === true ? row.key : cell;
}

/**
 * Scan the matrix for the things a table like this exists to reveal:
 * one key doing two jobs on the same surface, one key doing different jobs on
 * different surfaces, and one function drifting to another key between them.
 */
function auditShortcutMatrix() {
    const sameSurface = [];
    const drift = [];
    const acknowledged = [];
    const byKey = new Map();
    const rowByName = new Map(SHORTCUT_MATRIX.map((r) => [r.name, r]));
    for (const surface of SHORTCUT_SURFACES) {
        const perSurface = new Map();
        for (const row of SHORTCUT_MATRIX) {
            const key = shortcutCellKey(row, surface.key);
            if (!key) continue;
            if (!perSurface.has(key)) perSurface.set(key, []);
            perSurface.get(key).push(row.name);
            if (!byKey.has(key)) byKey.set(key, new Map());
            const users = byKey.get(key);
            if (!users.has(row.name)) users.set(row.name, []);
            users.get(row.name).push(surface.label);
        }
        for (const [key, names] of perSurface) {
            if (names.length > 1) sameSurface.push({ surface: surface.label, key, names });
        }
    }
    // Same key, different function, across surfaces (M = 加入项目 in the grid
    // but 移动到幕/场景 in the timeline, and so on). Rows can opt out with
    // `intentional` when the overlap is deliberate.
    const crossSurface = [];
    for (const [key, users] of byKey) {
        if (users.size <= 1) continue;
        const entries = [...users].map(([name, surfaces]) => ({ name, surfaces }));
        const allIntentional = entries.every((e) => rowByName.get(e.name)?.intentional);
        const target = allIntentional ? acknowledged : crossSurface;
        target.push({ key, users: entries, reason: allIntentional ? rowByName.get(entries[0].name).intentional : "" });
    }
    for (const row of SHORTCUT_MATRIX) {
        const pairs = SHORTCUT_SURFACES
            .map((s) => ({ surface: s.label, key: shortcutCellKey(row, s.key) }))
            .filter((x) => x.key);
        const distinct = [...new Set(pairs.map((x) => x.key))];
        if (distinct.length > 1) drift.push({ name: row.name, pairs });
    }
    return { sameSurface, crossSurface, acknowledged, drift };
}

/** Render "Ctrl + A" / "D / Del" style key specs as key caps. */
function paintShortcutKeys(spec) {
    const wrap = element("div", "waxa-settings-keys");
    String(spec)
        .split(" / ")
        .forEach((chord, chordIndex) => {
            if (chordIndex) wrap.append(element("span", "waxa-settings-keys-or", "/"));
            chord.split(" + ").forEach((part, partIndex) => {
                if (partIndex) wrap.append(element("span", "waxa-settings-keys-or", "+"));
                wrap.append(element("kbd", "waxa-settings-kbd", part));
            });
        });
    return wrap;
}

/** 功能 × 界面 × 快捷键 对照表 */
function paintShortcutMatrixCard() {
    const card = element("div", "waxa-settings-card");
    card.append(element("h3", "", "快捷键对照表"));
    card.append(element(
        "p",
        "waxa-settings-note",
        "行是要做的事，列是界面：✓ 表示该界面支持这一行，格子里的键与最后一列不同时会直接写出该界面的键，— 表示该界面没有这个动作。"
            + "在搜索框、标签框等输入框里打字时，字母键不会触发；Mac 上把 Ctrl 换成 Cmd。",
    ));

    const wrap = element("div", "waxa-settings-tablewrap");
    const table = element("table", "waxa-settings-table");
    // Rows that show up in the audit get a marker, so "同一个键在做两件事" is
    // visible in the table itself and not only in the card below.
    const audit = auditShortcutMatrix();
    const flagged = new Set();
    for (const hit of audit.crossSurface) for (const user of hit.users) flagged.add(user.name);
    for (const hit of audit.sameSurface) for (const name of hit.names) flagged.add(name);
    for (const hit of audit.drift) flagged.add(hit.name);
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    headRow.append(element("th", "waxa-settings-th-fn", "功能"));
    for (const surface of SHORTCUT_SURFACES) {
        headRow.append(element("th", "waxa-settings-th-surface", surface.label));
    }
    headRow.append(element("th", "waxa-settings-th-key", "快捷键"));
    thead.append(headRow);
    table.append(thead);

    const tbody = document.createElement("tbody");
    for (const row of SHORTCUT_MATRIX) {
        const tr = document.createElement("tr");
        if (flagged.has(row.name)) {
            tr.className = "is-flagged";
            tr.title = "该行在下面的「一致性检查」里有提示";
        }
        const fnCell = element("td", "waxa-settings-td-fn");
        fnCell.append(element("span", "waxa-settings-fn-name", row.name));
        if (row.note) fnCell.append(element("span", "waxa-settings-fn-note", row.note));
        tr.append(fnCell);
        for (const surface of SHORTCUT_SURFACES) {
            const key = shortcutCellKey(row, surface.key);
            const td = element("td", "waxa-settings-td-surface");
            if (!key) {
                td.classList.add("is-muted");
                td.textContent = "—";
            } else if (key === row.key) {
                td.classList.add("is-supported");
                td.textContent = "✓";
                td.title = key;
            } else {
                td.classList.add("is-variant");
                td.append(paintShortcutKeys(key));
            }
            tr.append(td);
        }
        const keyCell = element("td", "waxa-settings-td-key");
        keyCell.append(paintShortcutKeys(row.key));
        tr.append(keyCell);
        tbody.append(tr);
    }
    table.append(tbody);
    wrap.append(table);
    card.append(wrap);
    return card;
}

/** 自动生成的一致性检查：同界面撞键、跨界面同键不同义、同功能换键 */
function paintShortcutAuditCard() {
    const card = element("div", "waxa-settings-card");
    card.append(element("h3", "", "一致性检查"));
    card.append(element(
        "p",
        "waxa-settings-note",
        "由上面的表自动算出，改表即改结论。三类问题：同一界面里一键两用；不同界面用同一个键做不同的事；同一件事在不同界面换了键。",
    ));
    const { sameSurface, crossSurface, acknowledged, drift } = auditShortcutMatrix();
    const list = element("div", "waxa-settings-audit");
    if (!sameSurface.length && !crossSurface.length && !drift.length) {
        list.append(element("p", "waxa-settings-note", "未发现冲突：每个界面内没有一键两用，同一功能在各界面键位一致。"));
    }
    for (const hit of sameSurface) {
        const item = element("div", "waxa-settings-audit-item");
        item.append(
            element("span", "waxa-settings-badge is-bad", "一键两用"),
            element("span", "", `${hit.surface}：${hit.key} 同时用于「${hit.names.join("」「")}」`),
        );
        list.append(item);
    }
    for (const hit of crossSurface) {
        const item = element("div", "waxa-settings-audit-item");
        const detail = hit.users.map((u) => `${u.name}（${u.surfaces.join("、")}）`).join(" / ");
        item.append(
            element("span", "waxa-settings-badge is-warn", "跨界面同键"),
            element("span", "", `${hit.key}：${detail}`),
        );
        list.append(item);
    }
    for (const hit of drift) {
        const item = element("div", "waxa-settings-audit-item");
        const detail = hit.pairs.map((p) => `${p.surface.split(" · ").pop()} ${p.key}`).join("、");
        item.append(
            element("span", "waxa-settings-badge is-warn", "键位漂移"),
            element("span", "", `「${hit.name}」：${detail}`),
        );
        list.append(item);
    }
    // Deliberate reuse: nothing to fix, but worth telling the reader so the
    // table's duplicate keys do not look like an oversight.
    for (const hit of acknowledged) {
        const item = element("div", "waxa-settings-audit-item is-ack");
        const detail = hit.users.map((u) => `${u.name}（${u.surfaces.join("、")}）`).join(" / ");
        item.append(
            element("span", "waxa-settings-badge is-ok", "已确认共用"),
            element("span", "", `${hit.key}：${detail}${hit.reason ? `。${hit.reason}` : ""}`),
        );
        list.append(item);
    }
    card.append(list);
    return card;
}

/** 不按界面区分、所有界面共用的按键 */
function paintShortcutGeneralCard() {
    const card = element("div", "waxa-settings-card");
    card.append(element("h3", "", "通用按键"));
    const list = element("div", "waxa-settings-keylist");
    for (const [keys, label] of SHORTCUT_GENERAL) {
        const row = element("div", "waxa-settings-keyline");
        row.append(element("span", "waxa-settings-keylabel", label), paintShortcutKeys(keys));
        list.append(row);
    }
    card.append(list);
    return card;
}

function paintSettingsPage(host) {
    const page = element("div", "waxa-settings-page");
    paintAppleHeader(page, "Settings", "系统配置与媒体管理");
    const urlTab = new URLSearchParams(window.location.search).get("tab");
    const settingsTabs = ["appearance", "folders", "security", "publish", "shortcuts"];
    let activeTab = settingsTabs.includes(urlTab) ? urlTab : "appearance";

    const tabsBar = element("div", "waxa-settings-tabs");
    const body = element("div", "");
    body.style.cssText = "display:flex;flex-direction:column;gap:14px;";

    const tabDefs = [
        ["appearance", "外观"],
        ["folders", "文件夹管理"],
        ["security", "访问安全"],
        ["publish", "发布"],
        ["shortcuts", "快捷键"],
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
        // Each tab starts at its own top; the shortcut list is long enough that
        // carrying the previous scroll position would look like a broken page.
        page.scrollTop = 0;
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

            const layoutRow = element("div", "waxa-create-bar");
            layoutRow.append(element("span", "waxa-studio-genmeta-empty", "手机端资产视图："));
            const curLayout = getWaxaMobileLayout();
            for (const [lv, label] of [
                ["compact", "紧凑（双列）"],
                ["large", "大图（单列）"],
            ]) {
                const layoutBtn = element(
                    `button`,
                    `waxa-create-pill${curLayout === lv ? " is-accent" : ""}`,
                    label,
                );
                layoutBtn.type = "button";
                layoutBtn.addEventListener("click", () => {
                    window.localStorage.setItem(WAXA_MOBILE_LAYOUT_KEY, lv);
                    applyWaxaMobileLayout();
                    void renderTabBody();
                });
                layoutRow.append(layoutBtn);
            }
            card.append(layoutRow);
            body.append(card);
        } else if (activeTab === "shortcuts") {
            body.append(paintShortcutMatrixCard(), paintShortcutAuditCard(), paintShortcutGeneralCard());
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
        "近期产出与项目工作台",
        phoneAccessButton("手机访问"),
    );
    // Keep the Apple header fixed while the sections + footer scroll as one
    // page; .waxa-studio-main is overflow:hidden, so the scroller must live
    // inside it or the last section (and footer) gets clipped.
    const scroller = element("div", "waxa-studio-home-scroll");
    const wrap = element("div", "waxa-studio-home-container");

    // 1. 近期产出（流式原比例两端对齐双行展示，打通 Assets）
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
            let activeHomeAudio = null;
            let activeHomeBtn = null;
            const projCovers = new Map();
            for (const p of state.projects || []) {
                if (p?.title && p?.cover_media) {
                    const cUrl = mediaThumbUrl(p.cover_media);
                    if (cUrl) projCovers.set(p.title, cUrl);
                }
            }
            for (const a of data?.assets || []) {
                if (a.kind === "audio") {
                    const tile = element("div", "");
                    tile.title = a.name || "";
                    tile.style.cssText =
                        "position:relative;display:flex;flex-direction:column;justify-content:flex-end;height:176px;flex:1 1 200px;border-radius:12px;overflow:hidden;cursor:pointer;padding:12px;background:linear-gradient(135deg, rgba(0,122,255,0.18), rgba(128,128,128,0.16));border:1px solid var(--waxa-prj-border);";
                    const projBg = (a.project_names || []).map((n) => projCovers.get(n)).find(Boolean);
                    if (projBg) {
                        const bgImg = document.createElement("img");
                        bgImg.loading = "lazy";
                        bgImg.src = projBg;
                        bgImg.style.cssText = "position:absolute;inset:0;width:100%;height:100%;object-fit:cover;opacity:0.42;filter:blur(1px);pointer-events:none;";
                        tile.append(bgImg);
                    }
                    const playPill = element("button", "waxa-studio-btn is-accent-outline", "▶ 播放音频");
                    playPill.type = "button";
                    playPill.style.cssText = "position:relative;z-index:1;align-self:flex-start;margin-bottom:auto;padding:4px 10px;font-size:12px;";
                    const label = element("div", "waxa-studio-proj-title", `♪ ${a.name || "音频"}`);
                    label.style.cssText = "position:relative;z-index:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
                    const togglePlay = () => {
                        const audioSrc = a.preview_url || `/waxa/media/file?id=${encodeURIComponent(a.id)}`;
                        if (activeHomeAudio && activeHomeBtn === playPill) {
                            if (activeHomeAudio.paused) {
                                void activeHomeAudio.play().catch(() => {});
                                playPill.textContent = "⏸ 暂停";
                            } else {
                                activeHomeAudio.pause();
                                playPill.textContent = "▶ 播放音频";
                            }
                            return;
                        }
                        if (activeHomeAudio) {
                            activeHomeAudio.pause();
                            if (activeHomeBtn) activeHomeBtn.textContent = "▶ 播放音频";
                        }
                        const aud = new Audio(audioSrc);
                        activeHomeAudio = aud;
                        activeHomeBtn = playPill;
                        playPill.textContent = "⏸ 暂停";
                        aud.addEventListener("ended", () => {
                            playPill.textContent = "▶ 播放音频";
                        });
                        void aud.play().catch(() => {
                            playPill.textContent = "▶ 播放音频";
                        });
                    };
                    playPill.addEventListener("click", (ev) => {
                        ev.stopPropagation();
                        togglePlay();
                    });
                    tile.addEventListener("click", () => togglePlay());
                    tile.append(playPill, label);
                    recentFlow.append(tile);
                    continue;
                }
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

// Episode home view extracted to ./waxa/episode_home.js
let _episodeHomeApi = null;
function paintEpisodeHome(host) {
    if (!_episodeHomeApi) {
        _episodeHomeApi = createEpisodeHome({
            AUDIO_ROLE_LABELS,
            STUDIO_ASSET_TYPES,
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
        });
    }
    return _episodeHomeApi.paintEpisodeHome(host);
}
const AUDIO_ROLE_LABELS = { bgm: "BGM", sfx: "音效", dialogue: "台词" };
// Storyboard timeline & sequence player extracted to ./waxa/storyboard.js
let _storyboardApi = null;
function _storyboard() {
    if (!_storyboardApi) {
        _storyboardApi = createStoryboard({
            AUDIO_ROLE_LABELS,
            STUDIO_ASSET_TYPES,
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
const assetMetaCache = new Map();
let _shotDetailApi = null;
function paintShotDetail(host, proj, ep, shot, shots) {
    if (!_shotDetailApi) {
        _shotDetailApi = createShotDetail({
            AUDIO_ROLE_LABELS,
            STUDIO_ASSET_TYPES,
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

// Tools page extracted to ./waxa/tools_page.js
let _toolsPageApi = null;
function paintToolsPage(host) {
    if (!_toolsPageApi) {
        _toolsPageApi = createToolsPage({
            call,
            element,
            flash,
            openCornerMenu,
            openAssetPicker,
            openConfirmModal,
            paintAppleHeader,
        });
    }
    return _toolsPageApi.paintToolsPage(host);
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
          : window.location.pathname.startsWith("/waxa/tools")
            ? "tools"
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
