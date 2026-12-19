// Waxa Studio — Shot Detail Inspector & Version / Audio / Reference Panel.

import { mediaThumbUrl, parseActNum } from "./project_utils.js";

export function createShotDetail(ctx) {
    const {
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
    } = ctx;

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
        const clearTrimBtn = element("button", "waxa-studio-btn", "↺ 复位");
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
        isAlreadyActive ? "已激活" : "激活",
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

    const isFinalizedView = Boolean(shot.finalized) && isAlreadyActive;
    const finalizeBtn = element(
        "button",
        `waxa-studio-btn${isFinalizedView ? "" : " is-primary"}`,
        isFinalizedView ? "已定稿" : "定稿",
    );
    finalizeBtn.type = "button";
    finalizeBtn.disabled = isFinalizedView || isArchivedShot;
    if (isArchivedShot) finalizeBtn.title = "已归档分镜不可定稿";
    finalizeBtn.addEventListener("click", async () => {
        if (isFinalizedView || isArchivedShot) return;
        finalizeBtn.disabled = true;
        try {
            let activatedInPass = false;
            if (isAlreadyActive) {
                await call("/waxa/projects/shots", {
                    json: { action: "update", project_id: proj.id, shot_id: shot.id, finalized: true },
                });
            } else if (curPreview.versionId) {
                await call("/waxa/projects/shots", {
                    json: {
                        action: "update",
                        project_id: proj.id,
                        shot_id: shot.id,
                        active_version_id: curPreview.versionId,
                        finalized: true,
                    },
                });
                activatedInPass = true;
            } else if (curPreview.assetId) {
                await call("/waxa/projects/shots", {
                    json: { action: "add_version", project_id: proj.id, shot_id: shot.id, asset_id: curPreview.assetId },
                });
                await call("/waxa/projects/shots", {
                    json: { action: "update", project_id: proj.id, shot_id: shot.id, finalized: true },
                });
                activatedInPass = true;
            } else {
                await call("/waxa/projects/shots", {
                    json: { action: "update", project_id: proj.id, shot_id: shot.id, finalized: true },
                });
            }
            state.previewVer = null;
            flash(activatedInPass ? "已激活并定稿该版本" : "已定稿", "success");
            await reloadProject();
        } catch (err) {
            finalizeBtn.disabled = false;
            flash(err?.message || "定稿失败", "error");
        }
    });
    actionRow.append(finalizeBtn);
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
    const feedbackIn = element("textarea", "waxa-studio-textarea");
    feedbackIn.placeholder = "填写给 Agent 的修改反馈：说明当前版本的问题与修改要求（不改动分镜原始描述）";
    feedbackIn.value = shot.feedback || "";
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
                feedback: feedbackIn.value,
                tags: nextTags,
            },
        });
        shot.title = titleIn.value.trim();
        shot.shot_size = sizeIn.value.trim();
        shot.prompt = promptIn.value;
        shot.description = promptIn.value;
        shot.feedback = feedbackIn.value;
        shot.tags = nextTags;
        // Repaint so the list card title / shot-size meta reflect the saved values
        // immediately instead of waiting for the next selection or move.
        paint();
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

    for (const inp of [titleIn, promptIn, feedbackIn, tagsIn, sizeIn]) {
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
        field("反馈（给 Agent 的修改指导）", feedbackIn),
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


    return { paintShotDetail };
}
