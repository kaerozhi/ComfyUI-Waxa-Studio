// Waxa Studio — Shot Detail Inspector & Version / Audio / Reference Panel.

import { mediaThumbUrl, parseActNum } from "./project_utils.js";
import { sendAssetWorkflowToComfyUI } from "./workflow_bridge.js";
import {
    hasUsableGenMeta,
    formatMetaToText,
    appendGenDataSections,
} from "./asset_gen_view.js";

export function openAssetDetailLightbox({
    entries = null,
    index = 0,
    assetId = "",
    media = null,
    title = "",
    call,
    element,
    flash,
    metaCache = null,
    onNavigate = null,
}) {
    const list = Array.isArray(entries) && entries.length
        ? entries
        : (media?.url ? [{ assetId, media, title }] : []);
    if (!list.length) return;
    let curIdx = Math.max(0, Math.min(list.length - 1, Number(index) || 0));
    let zoomed = false;
    let curMeta = null;
    let curAssetRecord = null;
    let wheelLockUntil = 0;

    const back = element("div", "waxa-studio-asset-lightbox");

    const stage = element("div", "waxa-studio-asset-lightbox-stage");

    const topLeft = element("div", "");
    topLeft.style.cssText =
        "position:absolute;top:14px;left:16px;z-index:5;display:flex;align-items:center;gap:10px;padding:5px 12px;border-radius:999px;background:rgba(15,18,24,0.72);backdrop-filter:blur(8px);border:1px solid rgba(255,255,255,0.12);font-size:12.5px;color:#e2e8f0;max-width:60%;";
    const counterEl = element("span", "");
    counterEl.style.cssText = "font-variant-numeric:tabular-nums;color:#94a3b8;white-space:nowrap;";
    const stageTitleEl = element("span", "");
    stageTitleEl.style.cssText = "overflow:hidden;text-overflow:ellipsis;white-space:nowrap;";
    topLeft.append(counterEl, stageTitleEl);

    const topRight = element("div", "");
    topRight.style.cssText =
        "position:absolute;top:14px;right:16px;z-index:5;display:flex;align-items:center;gap:8px;";
    const zoomBtn = element("button", "", "放大");
    zoomBtn.type = "button";
    zoomBtn.style.cssText =
        "border:1px solid rgba(255,255,255,0.16);background:rgba(15,18,24,0.72);backdrop-filter:blur(8px);color:#eef2f7;border-radius:8px;padding:5px 11px;font-size:12px;cursor:pointer;";
    const closeBtn = element("button", "", "×");
    closeBtn.type = "button";
    closeBtn.title = "关闭 (Esc)";
    closeBtn.style.cssText =
        "border:1px solid rgba(255,255,255,0.16);background:rgba(15,18,24,0.72);backdrop-filter:blur(8px);color:#eef2f7;border-radius:8px;width:32px;height:32px;font-size:19px;line-height:1;cursor:pointer;";
    topRight.append(zoomBtn, closeBtn);

    const mediaHost = element("div", "");
    mediaHost.style.cssText =
        "width:100%;height:100%;display:flex;align-items:center;justify-content:center;padding:56px 52px 44px;box-sizing:border-box;overflow:hidden;";

    const mkNavBtn = (label, sideProp) => {
        const b = element("button", "", label);
        b.type = "button";
        b.style.cssText =
            `position:absolute;top:50%;${sideProp}:14px;transform:translateY(-50%);z-index:5;width:40px;height:56px;border-radius:10px;border:1px solid rgba(255,255,255,0.14);background:rgba(15,18,24,0.62);backdrop-filter:blur(8px);color:#f8fafc;font-size:24px;line-height:1;cursor:pointer;display:flex;align-items:center;justify-content:center;`;
        return b;
    };
    const prevBtn = mkNavBtn("‹", "left");
    const nextBtn = mkNavBtn("›", "right");

    const hintBar = element("div", "waxa-studio-asset-lightbox-hint");
    hintBar.style.cssText =
        "position:absolute;bottom:12px;left:50%;transform:translateX(-50%);z-index:5;padding:4px 12px;border-radius:999px;background:rgba(15,18,24,0.68);backdrop-filter:blur(8px);border:1px solid rgba(255,255,255,0.1);font-size:11.5px;color:#94a3b8;white-space:nowrap;pointer-events:none;";
    hintBar.textContent = "←→ / 滚轮 翻页 · 0-5 评分 · E 编辑 · C 复制提示词 · Esc 关闭";

    stage.append(topLeft, topRight, mediaHost, prevBtn, nextBtn, hintBar);

    const side = element("aside", "waxa-studio-asset-lightbox-side");

    back.append(stage, side);
    document.body.append(back);

    const copyText = async (text, label) => {
        if (!text) return;
        try {
            await navigator.clipboard.writeText(text);
            flash(`已复制${label}`, "success");
        } catch {
            flash(`复制${label}失败`, "error");
        }
    };

    const mkSmallBtn = (txt, onClick) => {
        const b = element("button", "", txt);
        b.type = "button";
        b.style.cssText =
            "border:1px solid rgba(255,255,255,0.16);background:rgba(255,255,255,0.06);color:#eef2f7;border-radius:6px;padding:4px 9px;font-size:11.5px;cursor:pointer;";
        b.addEventListener("click", onClick);
        return b;
    };

    const applyZoom = () => {
        const img = mediaHost.querySelector("img");
        if (!img) {
            zoomBtn.hidden = true;
            return;
        }
        zoomBtn.hidden = false;
        zoomBtn.textContent = zoomed ? "适应" : "放大";
        if (zoomed) {
            mediaHost.style.overflow = "auto";
            mediaHost.style.alignItems = "flex-start";
            mediaHost.style.justifyContent = "flex-start";
            img.style.maxWidth = "none";
            img.style.maxHeight = "none";
            img.style.cursor = "zoom-out";
        } else {
            mediaHost.style.overflow = "hidden";
            mediaHost.style.alignItems = "center";
            mediaHost.style.justifyContent = "center";
            img.style.maxWidth = "100%";
            img.style.maxHeight = "100%";
            img.style.cursor = "zoom-in";
        }
    };

    zoomBtn.addEventListener("click", () => {
        zoomed = !zoomed;
        applyZoom();
    });

    const curEntry = () => list[curIdx];

    const rateCurrent = async (val) => {
        const aid = curEntry()?.assetId;
        if (!aid) return;
        try {
            await call("/waxa/assets/batch", {
                json: { action: "rate", ids: [aid], value: val },
            });
            if (curAssetRecord) {
                curAssetRecord.user_metadata = { ...(curAssetRecord.user_metadata || {}), waxa_rating: val || undefined };
            }
            flash(val ? `已评分 ★${val}` : "已清除评分", "success");
            renderSidePanel();
        } catch (err) {
            flash(err?.message || "评分失败", "error");
        }
    };

    const saveMetaField = async (key, rawValue) => {
        const entry = curEntry();
        const aid = entry?.assetId;
        if (!aid) return;
        const val = String(rawValue || "").trim();
        const nextMeta = { ...(curAssetRecord?.user_metadata || {}) };
        if (val) nextMeta[key] = val;
        else delete nextMeta[key];
        try {
            await call(`/api/assets/${encodeURIComponent(aid)}`, {
                method: "PUT",
                json: { user_metadata: nextMeta },
            });
            curAssetRecord = { ...(curAssetRecord || {}), user_metadata: nextMeta };
            if (key === "waxa_title") {
                stageTitleEl.textContent = val || entry?.title || entry?.media?.name || "";
            }
            flash("已保存", "success");
            renderSidePanel();
        } catch (err) {
            flash(err?.message || "保存失败", "error");
            renderSidePanel();
        }
    };

    const parseEditableTags = (raw) =>
        [...new Set(String(raw || "").split(/[,，\n\r]+/).map((s) => s.trim()).filter(Boolean))];

    const saveTagsInline = async (rawText) => {
        const aid = curEntry()?.assetId;
        if (!aid) return;
        const allTags = curAssetRecord?.tags || [];
        const original = allTags.filter((t) => t !== "output" && t !== "input" && !String(t).startsWith("waxa:"));
        const next = parseEditableTags(rawText);
        const added = next.filter((t) => !original.includes(t));
        const removed = original.filter((t) => !next.includes(t));
        if (!added.length && !removed.length) {
            renderSidePanel();
            return;
        }
        try {
            if (added.length) {
                await call(`/api/assets/${encodeURIComponent(aid)}/tags`, {
                    method: "POST",
                    json: { tags: added },
                });
            }
            let protectedTags = [];
            if (removed.length) {
                const res = await call(`/api/assets/${encodeURIComponent(aid)}/tags`, {
                    method: "DELETE",
                    json: { tags: removed },
                });
                protectedTags = res?.protected || [];
            }
            const keptSystem = allTags.filter((t) => t === "output" || t === "input" || String(t).startsWith("waxa:"));
            curAssetRecord = {
                ...(curAssetRecord || {}),
                tags: [...new Set([...keptSystem, ...next, ...protectedTags])],
            };
            flash(protectedTags.length ? `已保存（受保护标签保留：${protectedTags.join(", ")}）` : "已保存标签", "success");
            renderSidePanel();
        } catch (err) {
            flash(err?.message || "保存标签失败", "error");
            renderSidePanel();
        }
    };

    const renderSidePanel = () => {
        side.replaceChildren();
        const entry = curEntry();
        const m = entry?.media || {};
        const aid = entry?.assetId || "";
        const um = curAssetRecord?.user_metadata || {};
        const rating = Number(um.waxa_rating || 0);
        const assetTitle = String(um.waxa_title || "").trim();
        const assetDesc = String(um.waxa_description || "").trim();
        const tags = (curAssetRecord?.tags || []).filter((t) => !String(t).startsWith("waxa:"));
        const editableTags = tags.filter((t) => t !== "output" && t !== "input");
        const projects = Array.isArray(curMeta?.projects) ? curMeta.projects : [];

        // Section 1: 资产信息
        const sec1 = element("section", "");
        sec1.style.cssText = "display:flex;flex-direction:column;gap:10px;padding-bottom:14px;border-bottom:1px solid rgba(255,255,255,0.08);";
        const s1Head = element("div", "");
        s1Head.style.cssText = "display:flex;align-items:center;justify-content:space-between;";
        const s1Title = element("div", "", "资产信息");
        s1Title.style.cssText = "font-size:13.5px;font-weight:600;color:#f8fafc;";
        s1Head.append(s1Title);
        sec1.append(s1Head);

        const addInfoRow = (label, contentNode) => {
            const row = element("div", "");
            row.style.cssText = "display:grid;grid-template-columns:64px 1fr;gap:8px;align-items:start;";
            const lbl = element("span", "", label);
            lbl.style.cssText = "color:#94a3b8;font-size:12px;padding-top:2px;";
            row.append(lbl, contentNode);
            sec1.append(row);
        };

        const makeInlineText = ({ value, placeholder, multiline = false, editKey, onSave }) => {
            const host = element("div", aid ? "waxa-inline-editable" : "");
            host.textContent = value || placeholder;
            host.style.cssText = value
                ? `color:#f1f5f9;${multiline ? "white-space:pre-wrap;" : ""}word-break:break-word;`
                : "color:#64748b;font-style:italic;";
            if (!aid) return host;
            host.dataset.inlineEdit = editKey;
            host.title = multiline ? "点击编辑（失焦或 Ctrl+Enter 保存，Esc 取消）" : "点击编辑（回车或失焦保存，Esc 取消）";
            host.addEventListener("click", () => {
                if (host.dataset.editing === "1") return;
                host.dataset.editing = "1";
                const inp = document.createElement(multiline ? "textarea" : "input");
                inp.className = "waxa-inline-editor";
                if (multiline) inp.rows = 3;
                else inp.type = "text";
                inp.value = value;
                inp.placeholder = placeholder;
                let done = false;
                const finish = (commit) => {
                    if (done) return;
                    done = true;
                    const nextVal = inp.value.trim();
                    if (commit && nextVal !== value) {
                        void onSave(nextVal);
                    } else {
                        renderSidePanel();
                    }
                };
                inp.addEventListener("keydown", (ev) => {
                    if (ev.key === "Escape") {
                        ev.preventDefault();
                        ev.stopPropagation();
                        finish(false);
                    } else if (ev.key === "Enter" && (!multiline || ev.ctrlKey || ev.metaKey)) {
                        ev.preventDefault();
                        ev.stopPropagation();
                        finish(true);
                    }
                });
                inp.addEventListener("blur", () => finish(true));
                host.replaceWith(inp);
                inp.focus();
                if (!multiline) inp.select();
            });
            return host;
        };

        // Rating stars
        if (aid) {
            const starWrap = element("div", "");
            starWrap.style.cssText = "display:flex;align-items:center;gap:4px;";
            for (let i = 1; i <= 5; i += 1) {
                const sb = element("button", "", i <= rating ? "★" : "☆");
                sb.type = "button";
                sb.title = `评分 ${i} 星`;
                sb.style.cssText = `border:0;background:transparent;padding:0 2px;font-size:16px;cursor:pointer;color:${i <= rating ? "#f59e0b" : "#475569"};`;
                sb.addEventListener("click", () => void rateCurrent(i === rating ? 0 : i));
                starWrap.append(sb);
            }
            addInfoRow("评分", starWrap);
        }

        addInfoRow(
            "标题",
            makeInlineText({
                value: assetTitle,
                placeholder: "未填写",
                multiline: false,
                editKey: "title",
                onSave: (v) => saveMetaField("waxa_title", v),
            }),
        );

        addInfoRow(
            "描述",
            makeInlineText({
                value: assetDesc,
                placeholder: "未填写",
                multiline: true,
                editKey: "description",
                onSave: (v) => saveMetaField("waxa_description", v),
            }),
        );

        const projWrap = element("div", "");
        projWrap.style.cssText = "display:flex;flex-wrap:wrap;gap:6px;";
        if (projects.length) {
            for (const p of projects) {
                const pc = element("span", "", p.title || p.id);
                pc.style.cssText = "padding:2px 8px;border-radius:999px;background:rgba(34,197,94,0.16);border:1px solid rgba(34,197,94,0.45);color:#86efac;font-size:11.5px;";
                projWrap.append(pc);
                for (const ep of p.episodes || []) {
                    const ec = element("span", "", ep.title || ep.code || ep.id);
                    ec.style.cssText = "padding:2px 8px;border-radius:999px;background:rgba(34,197,94,0.12);border:1px solid rgba(34,197,94,0.35);color:#bbf7d0;font-size:11.5px;";
                    projWrap.append(ec);
                }
            }
        } else {
            const emptyP = element("span", "", "未填写");
            emptyP.style.cssText = "color:#64748b;font-style:italic;";
            projWrap.append(emptyP);
        }
        addInfoRow("所属项目", projWrap);

        const tagWrap = element("div", aid ? "waxa-inline-editable" : "");
        tagWrap.style.cssText = "display:flex;flex-wrap:wrap;align-items:center;gap:5px;";
        if (aid) {
            tagWrap.dataset.inlineEdit = "tags";
            tagWrap.title = "点击编辑标签（逗号分隔，回车或失焦保存，Esc 取消）";
            tagWrap.addEventListener("click", () => {
                if (tagWrap.dataset.editing === "1") return;
                tagWrap.dataset.editing = "1";
                const inp = document.createElement("input");
                inp.type = "text";
                inp.className = "waxa-inline-editor";
                inp.value = editableTags.join(", ");
                inp.placeholder = "多个标签用逗号分隔，回车保存";
                let done = false;
                const finish = (commit) => {
                    if (done) return;
                    done = true;
                    if (commit) void saveTagsInline(inp.value);
                    else renderSidePanel();
                };
                inp.addEventListener("keydown", (ev) => {
                    if (ev.key === "Escape") {
                        ev.preventDefault();
                        ev.stopPropagation();
                        finish(false);
                    } else if (ev.key === "Enter") {
                        ev.preventDefault();
                        ev.stopPropagation();
                        finish(true);
                    }
                });
                inp.addEventListener("blur", () => finish(true));
                tagWrap.replaceWith(inp);
                inp.focus();
                inp.select();
            });
        }
        if (tags.length) {
            for (const t of tags) {
                const tg = element("span", "", t);
                tg.style.cssText = "padding:2px 7px;border-radius:6px;background:rgba(255,255,255,0.08);color:#e2e8f0;font-size:11.5px;";
                tagWrap.append(tg);
            }
        } else {
            const emptyT = element("span", "", "未填写");
            emptyT.style.cssText = "color:#64748b;font-style:italic;";
            tagWrap.append(emptyT);
        }
        addInfoRow("标签", tagWrap);

        if (m.path) {
            const pathWrap = element("div", "");
            pathWrap.style.cssText = "display:flex;align-items:flex-start;justify-content:space-between;gap:6px;";
            const pTxt = element("span", "", m.path);
            pTxt.style.cssText = "font-family:monospace;font-size:11px;color:#94a3b8;word-break:break-all;";
            pathWrap.append(pTxt, mkSmallBtn("复制", () => void copyText(m.path, "文件路径")));
            addInfoRow("文件路径", pathWrap);
        }
        side.append(sec1);

        // Section 2: 生成数据 (shared renderer with /assets)
        const sec2 = element("section", "");
        sec2.style.cssText = "display:flex;flex-direction:column;gap:8px;";
        const usable = hasUsableGenMeta(curMeta);
        const genHead = element("div", "waxa-assets-gen-head");
        genHead.append(element("h4", "", "生成数据"));
        const genActions = element("div", "waxa-assets-head-actions");
        const copyAllBtn = element("button", "waxa-assets-gen-copy", "复制全部");
        copyAllBtn.type = "button";
        copyAllBtn.disabled = !usable;
        copyAllBtn.addEventListener("click", () => {
            void copyText(formatMetaToText(curMeta), "生成数据");
        });
        genActions.append(copyAllBtn);
        genHead.append(genActions);
        sec2.append(genHead);

        const actRow = element("div", "");
        actRow.style.cssText = "display:flex;flex-wrap:wrap;gap:6px;";
        if (aid && ["image", "video"].includes(String(m.kind || "").toLowerCase())) {
            actRow.append(
                mkSmallBtn("载入工作流", () => void sendAssetWorkflowToComfyUI(aid, {
                    onStatus: (msg, level) => flash(msg, level === "error" ? "error" : "success"),
                })),
            );
        }
        if (curMeta?.workflow) {
            actRow.append(
                mkSmallBtn("导出工作流 JSON", () => {
                    let text = curMeta.workflow;
                    try {
                        text = JSON.stringify(JSON.parse(text), null, 2);
                    } catch {}
                    const blob = new Blob([text], { type: "application/json" });
                    const a = document.createElement("a");
                    a.href = URL.createObjectURL(blob);
                    a.download = `${String(assetTitle || m.name || "workflow").replace(/\.[^.]+$/, "")}.json`;
                    document.body.append(a);
                    a.click();
                    a.remove();
                }),
            );
        }
        if (m.url) {
            actRow.append(mkSmallBtn("打开源文件", () => window.open(m.url, "_blank", "noopener")));
        }
        if (actRow.childNodes.length) sec2.append(actRow);

        if (!curMeta) {
            sec2.append(
                element(
                    "p",
                    "waxa-assets-gen-empty",
                    aid ? "正在读取或暂无生成元数据…" : "未关联资产库记录",
                ),
            );
        } else {
            appendGenDataSections(sec2, curMeta, {
                onCopy: (text, label) => copyText(text, label),
                resourceTitle: (_item, cleanName) => `点击复制模型名：${cleanName}`,
                onResourceClick: (_item, cleanName) => void copyText(cleanName, "模型名称"),
            });
        }
        side.append(sec2);
    };

    let loadSeq = 0;
    const renderEntry = (idx) => {
        curIdx = (idx + list.length) % list.length;
        zoomed = false;
        curMeta = null;
        curAssetRecord = null;
        const entry = curEntry();
        const m = entry?.media || {};
        const aid = entry?.assetId || "";

        counterEl.textContent = list.length > 1 ? `${curIdx + 1} / ${list.length}` : "1 / 1";
        stageTitleEl.textContent = entry?.title || m.name || "";
        prevBtn.hidden = list.length <= 1;
        nextBtn.hidden = list.length <= 1;

        mediaHost.replaceChildren();
        if (m.kind === "video") {
            const vid = element("video", "");
            vid.src = m.url;
            vid.controls = true;
            vid.autoplay = true;
            vid.playsInline = true;
            vid.style.cssText = "max-width:100%;max-height:100%;border-radius:4px;";
            mediaHost.append(vid);
        } else {
            const img = element("img", "");
            img.src = m.url;
            img.alt = entry?.title || m.name || "";
            img.style.cssText = "max-width:100%;max-height:100%;object-fit:contain;border-radius:4px;";
            img.addEventListener("click", () => {
                zoomed = !zoomed;
                applyZoom();
            });
            mediaHost.append(img);
        }
        applyZoom();
        renderSidePanel();
        onNavigate?.(entry, curIdx);

        if (!aid) return;
        const seq = ++loadSeq;
        const metaP = metaCache && metaCache.has(aid)
            ? Promise.resolve(metaCache.get(aid))
            : call(`/waxa/assets/meta?id=${encodeURIComponent(aid)}`).then((d) => {
                if (metaCache) metaCache.set(aid, d);
                return d;
            }).catch(() => null);
        const recP = call(`/api/assets/${encodeURIComponent(aid)}`).catch(() => null);
        Promise.all([metaP, recP]).then(([metaData, recData]) => {
            if (!back.isConnected || seq !== loadSeq) return;
            curMeta = metaData;
            curAssetRecord = recData;
            renderSidePanel();
        });
    };

    const step = (delta) => {
        if (list.length <= 1) return;
        renderEntry(curIdx + delta);
    };

    prevBtn.addEventListener("click", () => step(-1));
    nextBtn.addEventListener("click", () => step(1));

    stage.addEventListener("wheel", (ev) => {
        if (zoomed || list.length <= 1) return;
        if (Math.abs(ev.deltaY) < 4) return;
        ev.preventDefault();
        const now = Date.now();
        if (now < wheelLockUntil) return;
        wheelLockUntil = now + 140;
        step(ev.deltaY > 0 ? 1 : -1);
    }, { passive: false });

    const closeBox = () => {
        window.removeEventListener("keydown", onKey, true);
        back.remove();
    };
    const onKey = (ev) => {
        const tag = String(document.activeElement?.tagName || "").toUpperCase();
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
        if (ev.key === "Escape") {
            ev.preventDefault();
            ev.stopPropagation();
            closeBox();
        } else if (ev.key === "ArrowLeft") {
            ev.preventDefault();
            ev.stopPropagation();
            step(-1);
        } else if (ev.key === "ArrowRight") {
            ev.preventDefault();
            ev.stopPropagation();
            step(1);
        } else if (/^[0-5]$/.test(ev.key) && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
            ev.preventDefault();
            ev.stopPropagation();
            void rateCurrent(Number(ev.key));
        } else if ((ev.key === "e" || ev.key === "E") && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
            const target = side.querySelector('[data-inline-edit="title"]');
            if (target) {
                ev.preventDefault();
                ev.stopPropagation();
                target.click();
            }
        } else if ((ev.key === "c" || ev.key === "C") && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
            if (curMeta?.prompt) {
                ev.preventDefault();
                ev.stopPropagation();
                void copyText(curMeta.prompt, "提示词");
            }
        }
    };
    window.addEventListener("keydown", onKey, true);
    closeBtn.addEventListener("click", closeBox);

    renderEntry(curIdx);
}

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

    // Continuous Long-Take continuation bar (22-frame tail video+audio reference)
    const ltGid = String(shot.long_take_group_id || "").trim();
    if (ltGid) {
        const ltMembers = sameScene.filter((s) => String(s.long_take_group_id || "").trim() === ltGid);
        const ltIdx = ltMembers.findIndex((s) => s.id === shot.id);
        if (ltMembers.length >= 2 && ltIdx >= 0) {
            const ltBar = element("div", "");
            ltBar.style.cssText =
                "display:flex;align-items:center;flex-wrap:wrap;gap:8px;padding:7px 10px;margin:6px 0 8px;border-radius:8px;background:rgba(34,197,94,0.10);border:1px solid rgba(34,197,94,0.35);font-size:12px;";
            const badge = element("span", "", `连续长镜头 · 第 ${ltIdx + 1}/${ltMembers.length} 镜`);
            badge.style.cssText = "font-weight:600;color:#16a34a;";
            ltBar.append(badge);

            if (ltIdx > 0) {
                const curOv = Number(shot.splice_overlap_frames ?? 22);
                const ovWrap = element("label", "");
                ovWrap.style.cssText = "display:inline-flex;align-items:center;gap:4px;opacity:0.9;";
                ovWrap.append(document.createTextNode("重叠"));
                const ovInp = document.createElement("input");
                ovInp.type = "number";
                ovInp.min = "0";
                ovInp.max = "120";
                ovInp.value = String(curOv);
                ovInp.style.cssText =
                    "width:48px;padding:2px 5px;border-radius:5px;border:1px solid rgba(128,128,128,0.35);background:transparent;color:inherit;font-size:12px;text-align:center;";
                const secSpan = element("span", "", `帧 (≈${(curOv / 24).toFixed(2)}s)`);
                ovInp.addEventListener("change", async () => {
                    const nextOv = Math.max(0, Math.min(120, Math.round(Number(ovInp.value) || 0)));
                    ovInp.value = String(nextOv);
                    secSpan.textContent = `帧 (≈${(nextOv / 24).toFixed(2)}s)`;
                    try {
                        await call("/waxa/projects/shots", {
                            json: { action: "update", project_id: proj.id, shot_id: shot.id, splice_overlap_frames: nextOv },
                        });
                        shot.splice_overlap_frames = nextOv;
                        flash(`已更新接片重叠为 ${nextOv} 帧`, "success");
                    } catch (err) {
                        flash(err?.message || "更新失败", "error");
                    }
                });
                ovWrap.append(ovInp, secSpan);
                ltBar.append(ovWrap);

                const tailBtn = element("button", "waxa-studio-btn", `提取前镜尾 ${curOv} 帧参考`);
                tailBtn.type = "button";
                tailBtn.style.cssText = "margin-left:auto;padding:3px 9px;font-size:11.5px;";
                tailBtn.addEventListener("click", async () => {
                    const frames = Math.max(1, Math.min(120, Math.round(Number(ovInp.value) || 22)));
                    tailBtn.disabled = true;
                    tailBtn.textContent = "提取中…";
                    try {
                        const res = await call("/waxa/projects/shots", {
                            json: {
                                action: "extract_long_take_tail",
                                project_id: proj.id,
                                episode_id: ep.id,
                                shot_id: shot.id,
                                overlap_frames: frames,
                            },
                        });
                        if (res?.path) {
                            try { await navigator.clipboard.writeText(res.path); } catch {}
                        }
                        flash(`已提取前镜尾 ${res.overlap_frames} 帧（含音轨）并复制路径：${res.filename}`, "success");
                    } catch (err) {
                        flash(err?.message || "提取前镜尾片段失败", "error");
                    } finally {
                        tailBtn.disabled = false;
                        tailBtn.textContent = `提取前镜尾 ${Math.max(0, Math.round(Number(ovInp.value) || 22))} 帧参考`;
                    }
                });
                ltBar.append(tailBtn);
            } else {
                const tip = element("span", "", "起始镜（后镜将自动承接本镜尾 22 帧视频与音轨）");
                tip.style.cssText = "opacity:0.75;font-size:11.5px;";
                ltBar.append(tip);
            }
            host.append(ltBar);
        }
    }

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

    const openShotAssetDetail = () => {
        const entries = (shots || [])
            .filter((s) => {
                const m = s.id === shot.id ? previewMedia : s.media;
                return m && !m.missing && m.url && m.kind !== "audio";
            })
            .map((s) => ({
                shotId: s.id,
                assetId: s.id === shot.id ? (curPreview.assetId || shot.asset_id || "") : (s.asset_id || s.media?.asset_id || ""),
                media: s.id === shot.id ? previewMedia : s.media,
                title: s.title || (s.id === shot.id ? previewMedia?.name : s.media?.name) || s.code || "",
            }));
        const curIdx = Math.max(0, entries.findIndex((e) => e.shotId === shot.id));
        openAssetDetailLightbox({
            entries: entries.length
                ? entries
                : [{ shotId: shot.id, assetId: curPreview.assetId || shot.asset_id || "", media: previewMedia, title: shot.title || previewMedia?.name || "" }],
            index: curIdx,
            call,
            element,
            flash,
            metaCache: assetMetaCache,
            onNavigate: (entry) => {
                if (entry?.shotId && state.selectedShotId !== entry.shotId) {
                    state.selectedShotId = entry.shotId;
                    state.previewVer = null;
                    paint();
                }
            },
        });
    };

    if (previewMedia && !previewMedia.missing) {
        if (isVideo) {
            videoEl = element("video");
            videoEl.src = previewMedia.url;
            videoEl.controls = true;
            videoEl.playsInline = true;
            videoEl.title = "双击打开资产详情";
            videoEl.addEventListener("dblclick", openShotAssetDetail);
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
            img.title = "点击打开资产详情";
            img.addEventListener("click", openShotAssetDetail);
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
