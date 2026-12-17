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
        const tin = Math.max(0, Number(shot.trim_in_sec || 0));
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
        const videoClips = shots
            .filter((s) => s.asset_id && s.media && !s.media.missing && (s.media.kind === "video" || s.media.kind === "image"))
            .map((s) => (
                s.media.kind === "image"
                    ? { id: s.asset_id, in: 0, out: 0, duration: Number(s.seconds) || 2.5 }
                    : { id: s.asset_id, in: Number(s.trim_in_sec) || 0, out: Number(s.trim_out_sec) || 0 }
            ));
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
    const archiveBatchBtn = element("button", "waxa-studio-btn", "归档");
    archiveBatchBtn.type = "button";
    const restoreBatchBtn = element("button", "waxa-studio-btn is-primary", "批量启用");
    restoreBatchBtn.type = "button";
    const removeBatchBtn = element("button", "waxa-studio-btn is-danger", "");
    removeBatchBtn.type = "button";
    batchActions.append(selectAllShotsBtn, clearShotsBtn, mergeVerBtn, moveBatchBtn, copyBatchBtn, restoreBatchBtn, archiveBatchBtn, removeBatchBtn);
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
        const movingIds = state.selectedShotIds.has(draggedShotId) && state.selectedShotIds.size > 1
            ? allSelectable.filter((s) => state.selectedShotIds.has(s.id)).map((s) => s.id)
            : [draggedShotId];
        const dragShot = allSelectable.find((s) => s.id === draggedShotId);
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
    for (const actGroup of actGroups) {
        const actBox = element("section", "waxa-studio-act");
        const actHead = element("div", "waxa-studio-act-head");
        const actCueCount = epAudioCues.filter((c) => c.scope_type === "act" && c.scope_key === actGroup.name).length;
        const actAudioBtn = element("button", "waxa-studio-btn", actCueCount ? `🎵 ${actCueCount}` : "🎵");
        actAudioBtn.type = "button";
        actAudioBtn.title = `管理「${actGroup.name}」的 BGM / 音效`;
        actAudioBtn.style.cssText = "padding:2px 8px;font-size:11px;min-height:22px;margin-left:auto;";
        actAudioBtn.addEventListener("click", () => {
            openAudioCueModal(proj, ep, {
                scopeType: "act",
                scopeKey: actGroup.name,
                scopeTitle: `${actGroup.name} · 音频挂载`,
            });
        });
        actHead.append(
            element("span", "waxa-studio-act-badge", actGroup.name),
            element("span", "waxa-studio-act-stats", `${actGroup.scenes.length} 场景 · ${actGroup.count} 片段 · ${actGroup.totalSec.toFixed(1)}s`),
            actAudioBtn,
        );
        actBox.append(actHead);

        for (const sceneGroup of actGroup.scenes) {
            const sceneBox = element("div", "waxa-studio-scene");
            const sceneHead = element("div", "waxa-studio-scene-head");
            const sceneKey = `${actGroup.name}||${sceneGroup.name}`;
            const scnCueCount = epAudioCues.filter((c) => c.scope_type === "scene" && c.scope_key === sceneKey).length;
            const scnAudioBtn = element("button", "waxa-studio-btn", scnCueCount ? `🎵 ${scnCueCount}` : "🎵");
            scnAudioBtn.type = "button";
            scnAudioBtn.title = `管理「${actGroup.name} · ${sceneGroup.name}」的 BGM / 音效`;
            scnAudioBtn.style.cssText = "padding:1px 7px;font-size:11px;min-height:20px;margin-left:auto;";
            scnAudioBtn.addEventListener("click", () => {
                openAudioCueModal(proj, ep, {
                    scopeType: "scene",
                    scopeKey: sceneKey,
                    scopeTitle: `${actGroup.name} · ${sceneGroup.name} · 音频挂载`,
                });
            });
            sceneHead.append(
                element("span", "waxa-studio-scene-badge", sceneGroup.name),
                element("span", "waxa-studio-scene-stats", `${sceneGroup.items.length} 片段 · ${sceneGroup.totalSec.toFixed(1)}s`),
                scnAudioBtn,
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
    const isArchivedShot = shot.lifecycle === "archived";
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

    const openMediaLightbox = (media, titleText) => {
        if (!media?.url) return;
        const back = element("div", "waxa-studio-lightbox-back");
        const closeBtn = element("button", "waxa-studio-lightbox-close", "×");
        closeBtn.type = "button";
        closeBtn.title = "关闭 (Esc)";
        const closeBox = () => {
            window.removeEventListener("keydown", onKey);
            back.remove();
        };
        const onKey = (ev) => {
            if (ev.key === "Escape") {
                ev.stopPropagation();
                closeBox();
            }
        };
        window.addEventListener("keydown", onKey);
        closeBtn.addEventListener("click", closeBox);
        back.addEventListener("click", (ev) => {
            if (ev.target === back) closeBox();
        });
        let mediaNode;
        if (media.kind === "video") {
            mediaNode = element("video", "waxa-studio-lightbox-media");
            mediaNode.src = media.url;
            mediaNode.controls = true;
            mediaNode.autoplay = true;
            mediaNode.playsInline = true;
        } else {
            mediaNode = element("img", "waxa-studio-lightbox-media");
            mediaNode.src = media.url;
            mediaNode.alt = titleText || media.name || "";
        }
        back.append(closeBtn, mediaNode);
        if (titleText || media.name) {
            back.append(element("div", "waxa-studio-lightbox-caption", titleText || media.name));
        }
        document.body.append(back);
    };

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
            img.style.cursor = "zoom-in";
            img.addEventListener("dblclick", () => openMediaLightbox(previewMedia, shot.title || previewMedia.name || ""));
            preview.append(img);
        }
        if (previewMedia.url && previewMedia.kind !== "audio") {
            const zoomBtn = element("button", `waxa-studio-preview-zoom${isVideo ? " is-video" : ""}`);
            zoomBtn.type = "button";
            zoomBtn.title = "放大查看";
            zoomBtn.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 3 3 3 3 9"/><polyline points="15 21 21 21 21 15"/><line x1="3" y1="3" x2="10" y2="10"/><line x1="21" y1="21" x2="14" y2="14"/></svg>`;
            zoomBtn.addEventListener("click", (ev) => {
                ev.stopPropagation();
                openMediaLightbox(previewMedia, shot.title || previewMedia.name || "");
            });
            preview.append(zoomBtn);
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

    const curActNum = isArchivedShot ? 0 : parseActNum(curAct);
    const curScnNum = Number((curScene.match(/(\d+)/) || [])[1]) || 1;

    const titleIn = element("input", "waxa-studio-input");
    titleIn.value = shot.title || "";
    const mkNumIn = (val, min = 1) => {
        const inp = element("input", "waxa-studio-input");
        inp.type = "number";
        inp.min = String(min);
        inp.step = "1";
        inp.inputMode = "numeric";
        inp.value = String(val);
        return inp;
    };
    const actIn = mkNumIn(curActNum, 0);
    const sceneIn = mkNumIn(curScnNum);
    const clipIn = mkNumIn(clipNum);
    const SHOT_SIZES = ["远景", "全景", "中景", "中近景", "近景", "特写", "大特写", "微距"];
    const sizeIn = element("select", "waxa-studio-select");
    const curSize = (shot.shot_size || "中景").trim() || "中景";
    const sizeOpts = SHOT_SIZES.includes(curSize) ? SHOT_SIZES : [curSize, ...SHOT_SIZES];
    for (const sz of sizeOpts) {
        const opt = element("option", "", sz);
        opt.value = sz;
        sizeIn.append(opt);
    }
    sizeIn.value = curSize;
    const promptIn = element("textarea", "waxa-studio-textarea");
    promptIn.value = shot.prompt || shot.description || "";
    const parseShotTags = (raw) => {
        const seen = new Set();
        const out = [];
        for (const part of String(raw || "").split(/[,，]+/)) {
            const t = part.trim();
            if (t && t !== "missing" && !t.startsWith("waxa:") && !seen.has(t)) {
                seen.add(t);
                out.push(t);
            }
        }
        return out;
    };
    const tagsIn = element("input", "waxa-studio-input");
    tagsIn.placeholder = "逗号分隔标签，与资产库同步";
    tagsIn.value = (Array.isArray(shot.tags) ? shot.tags : [])
        .filter((t) => t && t !== "missing" && !String(t).startsWith("waxa:"))
        .join(", ");

    const saveFieldsQuiet = async (silent = false) => {
        const nextTags = parseShotTags(tagsIn.value);
        await call("/waxa/projects/shots", {
            json: {
                action: "update",
                project_id: proj.id,
                shot_id: shot.id,
                title: titleIn.value.trim(),
                shot_size: sizeIn.value.trim(),
                seconds: Number(fullDur.toFixed(2)) || Number(shot.seconds) || 5,
                trim_in_sec: Number(shot.trim_in_sec) || 0,
                trim_out_sec: Number(shot.trim_out_sec) || 0,
                prompt: promptIn.value,
                tags: nextTags,
            },
        });
        shot.title = titleIn.value.trim();
        shot.shot_size = sizeIn.value.trim();
        shot.prompt = promptIn.value;
        shot.description = promptIn.value;
        shot.tags = nextTags;
        if (!silent) flash("已自动保存", "success");
    };

    const moveShotByNumbers = async () => {
        const readInt = (inp, min, fallback) => {
            const raw = String(inp.value ?? "").trim();
            if (!raw) return fallback;
            const parsed = Number.parseInt(raw, 10);
            return Number.isFinite(parsed) ? Math.max(min, parsed) : fallback;
        };
        const nextAct = readInt(actIn, 0, isArchivedShot ? 0 : 1);
        const nextScn = readInt(sceneIn, 1, 1);
        const nextClip = readInt(clipIn, 1, 1);
        actIn.value = String(nextAct);
        sceneIn.value = String(nextScn);
        clipIn.value = String(nextClip);
        try {
            await call("/waxa/projects/shots", {
                json: {
                    action: "move",
                    project_id: proj.id,
                    episode_id: ep.id,
                    shot_ids: [shot.id],
                    act: String(nextAct),
                    scene: String(nextScn),
                    clip: nextClip,
                },
            });
            flash(
                nextAct === 0
                    ? "已移动到已归档（ACT 0）"
                    : `已移动到 ACT ${nextAct} / SCN ${nextScn} / Clip ${nextClip}`,
                "success",
            );
            await reloadProject();
        } catch (err) {
            flash(err?.message || "移动失败", "error");
        }
    };

    for (const inp of [titleIn, promptIn, tagsIn, sizeIn]) {
        inp.addEventListener("change", () => void saveFieldsQuiet(false));
    }
    for (const inp of [actIn, sceneIn, clipIn]) {
        inp.addEventListener("change", () => void moveShotByNumbers());
    }

    const twoColGrid = element("div");
    twoColGrid.style.cssText = "display:grid;grid-template-columns:1fr 1fr;gap:10px;";
    twoColGrid.append(
        field("幕次 (ACT · 0=已归档)", actIn),
        field("场景 (SCN)", sceneIn),
        field("分镜 (CLIP)", clipIn),
        field("景别", sizeIn),
    );

    form.append(
        field("标题", titleIn),
        field("描述 / 画面提示词", promptIn),
        field("标签", tagsIn),
        twoColGrid,
    );
    host.append(form);

    // 本镜引用参考 (shot_asset_refs)
    const refsBox = element("div", "waxa-studio-genmeta");
    const renderShotRefs = () => {
        refsBox.replaceChildren();
        const rHead = element("div");
        rHead.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;";
        rHead.append(element("div", "waxa-studio-genmeta-title", "本镜引用参考"));
        const addRefBtn = element("button", "waxa-studio-btn", "＋ 关联项目资产");
        addRefBtn.type = "button";
        addRefBtn.style.padding = "4px 10px";
        addRefBtn.style.fontSize = "12px";
        addRefBtn.addEventListener("click", () => {
            const avail = (proj.assets || []).filter((a) => !(shot.asset_refs || []).includes(a.id));
            if (!avail.length) {
                flash("没有可关联的新项目资产（可在项目主页新建）", "info");
                return;
            }
            const back = element("div", "waxa-studio-modal-back");
            const mod = element("div", "waxa-studio-modal");
            mod.style.maxWidth = "560px";
            const hd = element("div", "waxa-studio-modal-head");
            hd.append(element("h3", "", "选择要关联到本镜的项目资产"));
            const xb = element("button", "waxa-studio-iconbtn", "×");
            xb.type = "button";
            xb.addEventListener("click", () => back.remove());
            hd.append(xb);
            const bd = element("div", "waxa-studio-modal-body");
            const grid = element("div");
            grid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:10px;";
            for (const a of avail) {
                const tile = element("button", "waxa-studio-btn");
                tile.type = "button";
                tile.style.cssText = "display:flex;flex-direction:column;align-items:center;gap:6px;padding:8px;height:auto;";
                const tUrl = mediaThumbUrl(a.media);
                if (tUrl) {
                    const im = document.createElement("img");
                    im.src = tUrl;
                    im.style.cssText = "width:100%;height:76px;object-fit:cover;border-radius:6px;";
                    tile.append(im);
                }
                tile.append(element("span", "", `${studioTypeLabel(a.type)} · ${a.name}`));
                tile.addEventListener("click", async () => {
                    const nextRefs = [...(shot.asset_refs || []), a.id];
                    await call("/waxa/projects/shots", {
                        json: { action: "update", project_id: proj.id, shot_id: shot.id, asset_refs: nextRefs },
                    });
                    shot.asset_refs = nextRefs;
                    back.remove();
                    renderShotRefs();
                    flash("已关联参考资产", "success");
                });
                grid.append(tile);
            }
            bd.append(grid);
            mod.append(hd, bd);
            back.append(mod);
            back.addEventListener("click", (ev) => { if (ev.target === back) back.remove(); });
            document.body.append(back);
        });
        rHead.append(addRefBtn);
        refsBox.append(rHead);

        const refIds = shot.asset_refs || [];
        const assetMap = new Map((proj.assets || []).map((a) => [a.id, a]));
        const resolved = refIds.map((id) => assetMap.get(id)).filter(Boolean);
        if (!resolved.length) {
            refsBox.append(element("div", "waxa-studio-genmeta-empty", "暂无引用参考（使用「Waxa Load Project Asset」节点或 LoadImage 时会自动记录）"));
            return;
        }
        const row = element("div");
        row.style.cssText = "display:flex;gap:10px;flex-wrap:wrap;";
        for (const a of resolved) {
            const chip = element("div");
            chip.style.cssText = "display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:8px;background:var(--waxa-prj-sunken);border:1px solid var(--waxa-prj-line);cursor:pointer;";
            const tUrl = mediaThumbUrl(a.media);
            if (tUrl) {
                const im = document.createElement("img");
                im.src = tUrl;
                im.style.cssText = "width:36px;height:36px;object-fit:cover;border-radius:6px;";
                chip.append(im);
            }
            const txt = element("div");
            txt.style.fontSize = "12px";
            txt.append(element("div", "", a.name), element("div", "waxa-studio-hint", studioTypeLabel(a.type)));
            chip.append(txt);
            const rm = element("button", "waxa-studio-iconbtn", "×");
            rm.type = "button";
            rm.title = "移除关联";
            rm.addEventListener("click", async (ev) => {
                ev.stopPropagation();
                const nextRefs = (shot.asset_refs || []).filter((id) => id !== a.id);
                await call("/waxa/projects/shots", {
                    json: { action: "update", project_id: proj.id, shot_id: shot.id, asset_refs: nextRefs },
                });
                shot.asset_refs = nextRefs;
                renderShotRefs();
            });
            chip.append(rm);
            chip.addEventListener("click", () => openStudioAssetDetailModal(proj, a));
            row.append(chip);
        }
        refsBox.append(row);
    };
    renderShotRefs();
    host.append(refsBox);

    // Shot-level audio cues (dialogue / SFX)
    const shotAudioBox = element("div", "waxa-studio-genmeta");
    const saHead = element("div");
    saHead.style.cssText = "display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;";
    saHead.append(element("div", "waxa-studio-genmeta-title", "本镜台词 / 音效"));
    const addShotAudioBtn = element("button", "waxa-studio-btn", "＋ 挂载音频");
    addShotAudioBtn.type = "button";
    addShotAudioBtn.addEventListener("click", () => {
        openAudioCueModal(proj, ep, {
            scopeType: "shot",
            scopeKey: shot.id,
            scopeTitle: `${shot.title || "当前分镜"} · 台词 / 音效`,
        });
    });
    saHead.append(addShotAudioBtn);
    shotAudioBox.append(saHead);
    const shotCues = (proj.audio_cues || []).filter(
        (c) => c.episode_id === ep.id && c.scope_type === "shot" && c.scope_key === shot.id,
    );
    if (!shotCues.length) {
        shotAudioBox.append(element("div", "waxa-studio-genmeta-empty", "暂无本镜音频（可挂载台词、配音或局部音效，导出 NLE 时自动对齐本镜时间）"));
    } else {
        for (const cue of shotCues) {
            const row = element("div");
            row.style.cssText = "display:flex;align-items:center;gap:8px;margin-bottom:6px;flex-wrap:wrap;";
            row.append(element("span", "waxa-studio-genmeta-chip", `${AUDIO_ROLE_LABELS[cue.role] || cue.role} · ${cue.title}`));
            if (cue.media?.url) {
                const au = document.createElement("audio");
                au.controls = true;
                au.preload = "none";
                au.src = cue.media.url;
                au.style.cssText = "height:26px;flex:1;min-width:160px;";
                row.append(au);
            }
            const rm = element("button", "waxa-studio-iconbtn", "×");
            rm.type = "button";
            rm.title = "移除音频";
            rm.addEventListener("click", async () => {
                await call("/waxa/projects/audio_cues", {
                    json: { action: "delete", project_id: proj.id, cue_id: cue.id },
                });
                await reloadProject();
            });
            row.append(rm);
            shotAudioBox.append(row);
        }
    }
    host.append(shotAudioBox);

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
