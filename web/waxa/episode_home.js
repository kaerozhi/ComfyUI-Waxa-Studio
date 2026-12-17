// Waxa Studio — Episode Home (Cut Preview, Publication Info, Audio Cues & Stats).

import { openConfirmModal, openPromptModal } from "../studio_dialogs.js";
import { mediaThumbUrl, safeExternalHttpUrl } from "./project_utils.js";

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
        openCutPlayerModal,
        reloadProject,
        state,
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
        hd.append(element("h3", "", "扫描 Cuts 目录（成片 / BGM）"));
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
                const tag = element(
                    "span",
                    "waxa-corner-tag",
                    g.already_cut ? "已导入成片" : "确认为成片",
                );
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
                        paths: pathsMap,
                    },
                });
            }
        }

        if (audioFiles.length) {
            body.append(element("div", "waxa-studio-proj-title", `音频文件（${audioFiles.length} 个 · 可选择分类并挂载）`));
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
                if (already) {
                    row.append(element("span", "waxa-corner-tag", "已挂载"));
                }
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
        cancelBtn.disabled = false;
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
        backdrop.addEventListener("click", (ev) => {
            if (ev.target === backdrop) backdrop.remove();
        });
        document.body.append(backdrop);
    };

    const cutMoreBtn = element("button", "waxa-studio-btn", "⋯");
    cutMoreBtn.type = "button";
    cutMoreBtn.title = "更多成片操作";
    cutMoreBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openCornerMenu(cutMoreBtn, [
            {
                text: "扫描 Cuts 目录",
                onClick: () => void openScanCutsModal(),
            },
        ]);
    });
    cutBtns.append(impCutBtn, cutMoreBtn);
    cutHead.append(cutBtns);
    cutSec.append(cutHead);
    if (!epCuts.length) {
        cutSec.append(element("div", "waxa-studio-empty-box", "本集暂无成片。可进入分镜时间轴「导出成片」，或将任意视频 / BGM 音频放入 Cuts 目录后点击「⋯ → 扫描 Cuts 目录」确认导入。"));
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
    const covHead = element("div", "waxa-studio-home-head");
    covHead.append(element("h3", "waxa-studio-home-title", "多比例平台封面"));
    covSec.append(covHead);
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




    return { paintEpisodeHome };
}
