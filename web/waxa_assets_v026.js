// This module has two hosts: ComfyUI's extension loader and the standalone
// page at /waxa/assets, which imports it without the app shell so a refresh
// stays cheap. The imports are therefore conditional, and ``api`` below is a
// thin adapter that falls back to plain fetch when ComfyUI is not around.
const STANDALONE = window.__WAXA_STANDALONE__ === true;

import {
    WAXA_THEME_MODE_KEY,
    WAXA_ACCENT_COLOR_KEY,
    WAXA_ACCENT_PRESETS,
    getWaxaThemeMode,
    getWaxaAccentColor,
    getWaxaMobileLayout,
    applyWaxaTheme,
    installWaxaThemeRuntime,
} from "./waxa/theme_runtime.js";
import { batchRatingChoices, createBatchActions } from "./waxa/assets_batch.js";
import { PLUGIN_VERSION } from "./waxa/version.js";
import {
    cleanModelName,
    parseTags,
    formatCount,
    formatSize,
    formatDuration,
} from "./waxa/asset_format.js";
import {
    hasUsableGenMeta,
    formatMetaToText,
    appendGenDataSections,
} from "./waxa/asset_gen_view.js";
import { createColorFilterControl } from "./waxa/color_picker.js";

installWaxaThemeRuntime();

let app = null;
let comfyApi = null;
if (!STANDALONE) {
    ({ app } = await import("../../scripts/app.js"));
    ({ api: comfyApi } = await import("../../scripts/api.js"));
}

const api = {
    fetchApi: (path, options) => {
        if (comfyApi?.fetchApi) return comfyApi.fetchApi(path, options);
        const url = String(path ?? "");
        if (url.startsWith("/waxa/") || url.startsWith("/view") || url.startsWith("/api")) {
            return window.fetch(url, options);
        }
        return window.fetch(`/api${url}`, options);
    },
    apiURL: (path) => {
        if (comfyApi?.apiURL) return comfyApi.apiURL(path);
        const url = String(path ?? "");
        if (/^https?:\/\//i.test(url)) return url;
        if (url.startsWith("/waxa/") || url.startsWith("/view") || url.startsWith("/api")) return url;
        return `/api${url}`;
    },
};

const EXTENSION_NAME = "Waxa.Assets";
const TOPBAR_ID = "waxa-assets-launch";
const RATING_PREFIX = "waxa:rating:";
const RATING_META = "waxa_rating";
// Free-form fields the manager owns. Civitai publishing reads them back so a
// post does not have to be re-typed for every asset.
const TITLE_META = "waxa_title";
const DESCRIPTION_META = "waxa_description";
// Nine cells is the ceiling: beyond that a feed thumbnail is unreadable, and
// 3x3 is the shape people already know from WeChat.
const MONTAGE_MAX = 9;
const MONTAGE_MAX_EDGE = 8192;
const UUID_RE =
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
// A big workflow graph can take a while to leave the machine; 20s is generous
// for the LAN case and still short enough to fail visibly instead of hanging.
const API_TIMEOUT_MS = 30000;
// One wheel notch per page: trackpads fire dozens of events per flick.
const WHEEL_STEP_MS = 220;

const STRINGS = {
    zh: {
        filter: "Waxa 筛选",
        all: "全部",
        unrated: "未评分",
        rating: "评分",
        tags: "标签",
        apply: "筛选",
        tagPlaceholder: "标签，例如 portrait",
        resultsTitle: "Waxa Studio",
        viewAssets: "资产视图",
        viewProjects: "项目视图",
        viewTimeline: "时间线视图",
        viewTimelineHint: "时间线视图将在后续版本加入",
        resultsTitleHome: "回到默认视图（清空搜索与筛选）",
        compactFilters: "筛选面板",
        resultsHint: "按评分、标签、元数据与工作流检索全库，可按时间 / 名称 / 评分排序",
        stats: "库内共 {image} 张图片 · {video} 个视频 · {audio} 个音频",
        loading: "加载中…",
        empty: "没有匹配的资产",
        count: "共 {n} 个",
        copy: "复制文件名",
        copyShort: "复制",
        copied: "已复制",
        save: "保存",
        cancel: "取消",
        close: "关闭",
        tagTitle: "Waxa 标签",
        tagHint: "逗号分隔；input / output / temp 等系统标签无法删除。",
        tagSaved: "标签已保存",
        ratingSaved: "评分已保存",
        ratingCleared: "评分已清除",
        failed: "操作失败",
        settings: "设置",
        settingsTitle: "设置",
        settingsHint: "全局偏好与发布出口各占一个页签，改动即时生效。",
        tabGeneral: "全局设置",
        tabPublish: "发布相关",
        hiddenTitle: "隐藏文件夹",
        outputOnlyTitle: "仅显示 /output 文件夹内容",
        outputOnlyHint: "开启后，默认列表与项目素材选择器仅显示 /output 目录内容，不再显示 /temp 临时图与 /input 素材。",
        hiddenHint:
            "选中的文件夹（含子目录）不会出现在列表和统计里，磁盘上原封不动。Lora 预览图这类不想看又不能删的东西放在这里。",
        hiddenNone: "还没有隐藏任何文件夹。",
        hiddenRemove: "取消隐藏",
        hiddenRoot: "根目录",
        hiddenSave: "保存隐藏列表",
        hiddenSaved: "隐藏列表已保存，列表已刷新",
        hiddenEmpty: "这个目录下没有子文件夹。",
        dupTitle: "重复记录",
        dupHint:
            "同一个文件被写进库两次时，列表里已经自动隐藏多出来的那张。合并会把它的标签与评分并到保留的那条，再删掉多余记录；磁盘文件不受影响，ComfyUI 自带的资产面板也会跟着干净。",
        dupChecking: "正在检查…",
        dupNone: "没有重复记录。",
        dupFound: "组重复，共",
        dupRecords: "条多余记录",
        dupGroups: "组重复",
        dupMerge: "合并重复记录",
        dupConfirm: "合并重复记录？只删库里多出来的行，磁盘上的文件不会动。",
        dupMerging: "合并中…",
        dupMerged: "已合并",
        dupRetired: "条记录，回收",
        dupContents: "条内容行",
        scanOutputTitle: "Output 目录扫描",
        scanOutputHint: "在资源管理器手动移动、重命名或删除 Output 下的文件后，点击触发 ComfyUI 后台重新扫描同步。",
        scanOutputBtn: "扫描 Output 目录变动",
        scanOutputStarted: "已启动 Output 目录后台扫描，稍后列表将自动更新",
        scanOutputRunning: "Output 扫描已在运行中，请稍候",
        versionMenu: "版本…",
        versionJoin: "合并为多版本",
        versionLeave: "移出版本",
        versionMixed: "只有同类型资产才能合并为多版本",
        versionNeedTwo: "至少选两个才能合并为多版本",
        versionJoined: "{n} 个资产已归为一组，最新的一版设为主版本",
        versionLeft: "{n} 个资产已移出多版本",
        versionLeaveMissing: "这条记录的版本信息读不到，刷新一下再试",
        versionMain: "合并显示多版本",
        versionMainHint: "同一组只显示主版本；关掉就能看到每一个 take",
        versionMany: "多版本",
        projectMenu: "项目…",
        projectAdd: "加入项目…",
        projectOnlyVideo: "只有视频能进分镜时间轴",
        projectTitle: "加入项目",
        projectSubtitle: "把选中的 {n} 个资产加入项目，可选择分镜或项目/单集资产",
        projectPick: "项目",
        projectImportPosition: "导入位置",
        projectEpisode: "单集",
        projectTarget: "加到位置",
        projectAssetScope: "归属（项目公用 / 指定单集）",
        projectPublicScope: "项目公用资产（所有单集可见）",
        projectEpisodeScope: "仅单集：{name}",
        projectNewScene: "（末尾新建场景）",
        projectSceneCount: "{n} 镜",
        projectDefaultEpisode: "默认单集",
        projectEmpty: "还没有项目，先去项目页新建一个",
        projectOpen: "打开项目",
        projectAddButton: "加入",
        projectAdded: "{n} 个片段已加入",
        projectDuplicate: "这几条已经都在这个场景里了",
        projectFailed: "加入失败",
        versionBadge: "v{n}",
        versionStrip: "版本",
        versionMakeMain: "设为主版本",
        versionIsMain: "主版本",
        versionSetNow: "已设为主版本",
        batchTitle: "同批归组",
        batchHint:
            "一次生成出来的多张图，本来就是同一件事的几个 take。ComfyUI 会给同一次执行的所有产出盖同一个 job 号，这里就按它归组：质量、构图各挑一版，列表里只出一张。已经手动分过组的不动。",
        batchAuto: "生成后自动归组",
        batchChecking: "正在检查…",
        batchNone: "没有待归组的批次",
        batchFound: "{g} 组 · {n} 张待归组",
        batchAction: "立即归组",
        batchConfirm: "把这 {g} 组共 {n} 张按批次合并为多版本？每一组里最新的一张会成为主版本。",
        batchBusy: "归组中…",
        batchDone: "已归组 {g} 组 · {n} 张",
        batchAutoOn: "新生成的同批产出会自动归组",
        batchAutoOff: "已关闭自动归组，可以随时手动归组",
        credsSaved: "已连接 · 修改凭据",
        credsMissing: "尚未连接 · 填写凭据",
        credsHint: "凭据保存后收在这一栏里，需要换 token 或地址时再展开。",
        selectAll: "全选",
        publish: "发布…",
        publishCivitai: "发布到 Civitai",
        publishPiclist: "上传到 PicList",
        publishCivitaiOff: "在设置里开启并验证 Token",
        publishPiclistOff: "在设置里开启 PicList",
        publishNoImage: "选中的项目里没有可发布的图片",
        publishVideoUnsupported:
            "CivitAI 官方接口只收图片（PNG / JPEG / GIF / WebP / AVIF），视频请到 civitai.com 手动上传",
        publishOneAtATime: "Civitai 一次发一张，已为第一张打开窗口",
        settingsCivitai: "Civitai 发布",
        settingsCivitaiHint: "右键菜单的「发布 / 快速发布」与灯箱里的 P；需要先验证 Token",
        civitaiKey: "Civitai API Token",
        civitaiKeySaved: "Token 已保存，输入新值可覆盖",
        civitaiKeyPlaceholder: "粘贴 API Token（Full access，含 MediaWrite）",
        civitaiKeyHint: "在 civitai.com 的账号设置里生成。",
        civitaiKeyLink: "去生成 →",
        civitaiTest: "验证 Token",
        civitaiTesting: "正在验证 Token…",
        civitaiOk: "Token 可用",
        civitaiFail: "Token 验证失败",
        enableNeedsTest: "连接测试没有通过，功能保持关闭",
        settingsPiclist: "PicList 上传",
        settingsPiclistHint:
            "把资产直接送进本机 PicList（需在 PicList 设置 → 高级设置里开启上传 API）",
        piclistUrl: "PicList 地址",
        piclistKey: "上传密钥（远端访问才需要）",
        piclistPicbed: "图床 ID（可选）",
        piclistConfig: "配置名（可选）",
        piclistTest: "测试连接",
        piclistTesting: "正在连接 PicList…",
        piclistOk: "PicList 连接正常",
        piclistFail: "连不上 PicList",
        piclistSaved: "设置已保存",
        upload: "上传到 PicList",
        uploading: "正在上传 {n} 个文件…",
        uploaded: "已上传 {n} 个文件",
        uploadCopied: "图床链接已复制",
        uploadDisabled: "请先在设置里开启 PicList 上传",
        uploadNoUrl: "PicList 没有返回链接，请检查图床配置",
        disabledTitle: "资产系统未开启",
        disabled:
            "请用 --enable-assets 启动 ComfyUI；否则资产没有持久 ID，无法评分和打标签。",
        protectedTitle: "部分标签受保护",
        noPreview: "无预览",
        refresh: "刷新",
        loadMore: "加载更多",
        open: "打开源文件",
        remove: "清除",
        scanTitle: "正在扫描历史资产",
        scanDetail:
            "首次启用资产系统会在后台导入已有的输出 / 输入文件，数量会逐步增加，不用重启。",
        scanDone: "历史资产扫描完成",
        scanCount: "已入库 {n} 个",
        scanning: "后台扫描中… 已入库 {n} 个",
        searchPlaceholder: "搜索文件名、标签、标题、描述",
        searchTagPlaceholder: "按标签搜索",
        sortGeneratedDesc: "生成时间 ↓",
        sortGeneratedAsc: "生成时间 ↑",
        sortCreated: "入库时间 ↓",
        sortNameAsc: "名称 A→Z",
        sortNameDesc: "名称 Z→A",
        sortSize: "大小 ↓",
        sortRatingDesc: "评分 ↓",
        sortRatingAsc: "评分 ↑",
        sourceMedia: "媒体",
        sourceMediaTitle: "输出 + 输入 + 临时目录中的图片/视频/音频",
        sourceOutput: "输出",
        sourceInput: "输入",
        sourceTemp: "临时",
        sourceAll: "全部（含模型）",
        hasMeta: "有元数据",
        hasWorkflow: "有工作流",
        hasPrompt: "有提示词",
        indexStart: "首次按工作流筛选需要建立索引（约 3~5 分钟，只读文件，可继续使用）",
        indexProgress: "索引中 {done}/{total}",
        indexDone: "索引完成，含工作流 {n} 个",
        indexFailed: "索引失败：{msg}",
        badgeWorkflow: "WF",
        badgePrompt: "P",
        unknownTime: "时间未知",
        popout: "在新窗口打开",
        popoutBlocked: "浏览器拦截了新窗口，请允许弹出窗口",
        typeAll: "全部",
        typeImage: "图片",
        typeVideo: "视频",
        typeAudio: "音频",
        searchByName: "文件名",
        searchByTag: "标签",
        filterButton: "筛选",
        filterTime: "时间段",
        filterClear: "清除",
        filterApply: "应用",
        filterActive: "已启用 {n} 项",
        search: "搜索",
        labelSort: "排序：",
        labelRating: "评分：",
        labelSource: "范围：",
        labelType: "类型：",
        folderToggle: "文件夹",
        folderAll: "全部文件夹",
        folderIncludeSub: "包含子文件夹",
        folderEmpty: "没有子文件夹",
        folderLoading: "加载中…",
        folderFiles: "{n} 个文件",
        prevPage: "上一页",
        nextPage: "下一页",
        lightboxOpen: "打开源文件",
        lightboxOf: "{i} / {n}",
        topbar: "Waxa Studio",
        topbarHint: "打开 Waxa Studio（独立窗口）",
        menuPreview: "预览",
        menuOpenTab: "在新标签页打开源文件",
        menuLoadWorkflow: "在 ComfyUI 中加载工作流",
        menuNoWorkflow: "这张图没有内嵌工作流",
        workflowSent: "已发送到 ComfyUI 页面",
        workflowNoneSelected: "选中的资产里没有图片或视频可发送",
        workflowOneAtATime: "ComfyUI 一次只加载一个工作流，已发送选中的第一个",
        workflowNeedsComfyUI: "独立管理页无法载入工作流，请在 ComfyUI 页面里打开资产库再发送",
        menuCopyPrompt: "复制提示词",
        menuExportWorkflow: "导出工作流",
        menuDelete: "归档",
        menuDeleteFile: "删除（含磁盘文件）",
        copyPromptEmpty: "这张图没有可读取的提示词",
        exportEmpty: "这张图没有可导出的工作流",
        deleteConfirm: "确定归档这个资产？只从资产管理器移除这一条记录，磁盘文件保留。",
        deleteFileConfirm:
            "确定删除这个资产并同时删除磁盘文件？文件会被永久删除，无法撤销。",
        deleteFileShared:
            "资产记录已删除，但同一文件还有其他资产引用，磁盘文件已保留。",
        deleteFileFailed: "资产记录已删除，但磁盘文件删除失败：{reason}",
        deleteDone: "已删除",
        genTitle: "生成数据",
        genCopyAll: "复制全部",
        genResources: "使用的资源",
        genPrompt: "提示词",
        genNegative: "负向提示词",
        genOther: "其他参数",
        genNone: "这个资产没有可读取的生成数据",
        genLoading: "读取中…",
        genCopied: "已复制",
        genNodeCount: "{n} 个节点",
        networkRetry: "网络请求失败，正在重试…",
        organize: "整理",
        organizeTitle: "自动整理输出目录",
        organizeHint:
            "按模板把输出图片移动到子目录。可用变量：<base model>、<date:yyyy-MM-dd>、<finetuned model name>、<title:optional>、<000x>（序号）、<seed>、<prompt:40>；带 :optional 的变量为空时连同相邻的 - 一起省略。",
        organizeEnable: "启用自动整理（每 5 分钟扫描一次）",
        organizeRootOnly: "只整理输出根目录（自动保护所有子文件夹）",
        organizeTemplate: "整理模板",
        organizeProtected: "保护目录（一行一个，相对输出目录或绝对路径）",
        organizeProtectedPlaceholder: "例如：旧版本、草稿（一行一个）",
        organizeAge: "只整理早于（分钟）",
        organizeSave: "保存",
        organizePreview: "预览",
        organizeRun: "立即整理",
        organizeSaved: "整理设置已保存",
        organizeSummary:
            "候选 {candidates} 个，移动 {moved} 个，跳过 {skipped} 个",
        organizeEmpty: "没有需要整理的文件",
        organizeRunning: "整理中…",
        organizeOff: "自动整理未启用",
        menuPublish: "发布到 CivitAI…",
        menuQuickPublish: "快速发布到 CivitAI",
        quickPublishShort: "快速发布",
        quickPublishHint: "用已保存的标题、描述和标签直接发布，不打开编辑窗口",
        audioLabel: "音频",
        selectTile: "选择（Shift 连选）",
        batchSelected: "已选 {n} 项",
        batchRate: "评分",
        batchRateClear: "清除评分",
        batchTagPlaceholder: "添加标签，逗号分隔",
        batchTagAdd: "加标签",
        batchTagsDone: "已给 {n} 个资产加上标签",
        batchRemove: "归档",
        batchDeleteFile: "删除（含文件）",
        batchFiles: "文件…",
        batchMove: "移动到文件夹…",
        batchMoveTitle: "移动资产",
        batchMoveSubtitle: "已选 {n} 项",
        batchMoveFolder: "目标文件夹",
        batchMovePlaceholder: "如 2026-12、人物/精选；留空表示根目录",
        batchMoveHint:
            "路径相对于文件所在的根目录（输出 / 输入 / 临时），不会跨根移动；重名文件自动加序号。",
        batchMoveDone: "已移动 {n} 个资产",
        batchMoveFailed: "{n} 个没移动",
        moveHere: "移动到这里",
        parentFolder: "上一级",
        moveNoFolders: "这里没有子文件夹，可以直接移动到这里。",
        batchDownload: "打包下载",
        batchDownloadStarting: "正在打包 {n} 个文件…",
        batchDownloadFailed: "打包失败",
        batchRemoveConfirm: "归档选中的 {n} 个资产？只移除资产记录，磁盘文件保留。",
        batchDeleteConfirm:
            "删除选中的 {n} 个资产及其磁盘文件？文件会被永久删除，无法撤销。",
        batchClear: "取消选择",
        quickEdit: "编辑…",
        stitchVideo: "拼接成片",
        stitchTitle: "拼接成片",
        stitchSubtitle: "{n} 段 · 成片 {time}",
        stitchNeedTwo: "至少要选 2 段视频才能拼接。",
        stitchTooMany: "最多拼 {max} 段，当前选了 {n} 段。",
        stitchReorder: "拖动调整顺序",
        stitchTrimHint: "拖动两端修剪入点 / 出点，拖动片段本身调整顺序",
        stitchPreviewOf: "预览 {i} / {n}",
        stitchPlay: "播放整条时间轴",
        stitchPause: "暂停",
        stitchRewind: "回到开头",
        stitchTip: "拖片段排顺序 · 拖两端修剪 · 在片段上按住左右拖定位",
        stitchDelete: "删除这一段",
        stitchDeleteLast: "至少留一段，不能再删了。",
        stitchAdd: "加入视频",
        stitchAddTitle: "加入视频",
        stitchAddHint: "再选几段接在后面，最多 {max} 段。",
        stitchAddEmpty: "没有找到视频。",
        stitchAddConfirm: "加入 {n} 段",
        stitchAddFull: "最多 {max} 段，已经放不下了。",
        stitchInTimeline: "已在时间轴",
        stitchSettings: "输出设置",
        stitchSettingsDone: "完成",
        stitchSize: "输出尺寸",
        stitchSizeAuto: "自动（跟随第一段）",
        stitchFit: "画面不一致时",
        stitchFitContain: "补黑边，保留全画面",
        stitchFitCover: "裁切填满",
        stitchFitStretch: "拉伸填满",
        stitchFps: "帧率",
        stitchFpsAuto: "自动（最高 {fps}）",
        stitchFpsHint: "素材帧率一致时建议用自动，24 帧最省时间。",
        stitchAudio: "保留声音",
        stitchCanvas: "画布 {w} × {h} · {fps} fps",
        stitchWorking: "拼接中",
        stitchDone: "拼接完成",
        stitchFailed: "拼接失败",
        stitchBuild: "拼接并保存",
        stitchExport: "导出工程",
        stitchExported: "工程文件已导出",
        stitchExportHint: "可导入 DaVinci Resolve、Premiere Pro、Final Cut",
        stitchPreview: "预览成片",
        stitchComingSoon: "即将上线",
        montage: "拼接成一张图",
        montageTitle: "拼接成一张图",
        montageSubtitle: "已选 {n} 张，按列表顺序排列。",
        montageLayout: "布局",
        montageAuto: "自动",
        montageRows: "指定行数",
        montageCols: "指定列数",
        montageCount: "行数 / 列数",
        montageCountHint: "自动：每行铺满宽度，最宽的那张独占一行。",
        montageEdge: "输出长边（像素）",
        montageEdgeHint: "留空按原图尺寸；填了会整体等比缩放。",
        montageEdgeAuto: "自动",
        montageBorder: "外边框（像素）",
        montageGap: "间隙（像素）",
        montageBackground: "背景色",
        montageTransparent: "透明背景（PNG）",
        montageFit: "单元格填充",
        montageFitContain: "完整显示，不裁切",
        montageFitCover: "每行统一裁切，边角齐平",
        montageTitles: "每格显示资产标题",
        montageMainTitle: "主标题",
        montageMainTitlePlaceholder: "留空则不显示",
        montageBuild: "生成",
        montageWorking: "正在拼接…",
        montageDone: "拼接完成",
        montageNeedTwo: "至少要选 2 张图片才能拼接。",
        montageTooMany: "最多拼 {max} 张，当前选了 {n} 张。",
        batchWorking: "处理中 {done}/{total}",
        batchDone: "已处理 {n} 个资产",
        batchPartly: "完成，{n} 个失败",
        batchRatingDone: "已把 {n} 个资产评为 ★{rating}",
        batchRatingCleared: "已清除 {n} 个资产的评分",
        assetInfo: "资产信息",
        fieldTitle: "标题",
        fieldDescription: "描述",
        fieldTags: "标签",
        fieldProjects: "所属项目",
        fieldGenDuration: "生成时长",
        genDurationShort: "耗时",
        fieldPath: "文件路径",
        notSetValue: "未填写",
        edit: "编辑",
        editorTitle: "编辑资产",
        editorHint:
            "标题与描述存在资产的自定义元数据里，标签会同步到 ComfyUI 的标签系统；发布到 CivitAI 时会自动读这三项。",
        lightboxKeys: "←→ / 滚轮 翻页 · 0-5 评分 · D 删除文件 · A 归档 · E 编辑 · M 加入项目 · F 移动",
        lbArchive: "归档",
        lbDelete: "删除",
        zoomOn: "放大",
        zoomOff: "还原",
        publishMissing: "发布入口没加载（Civitai 模块未就绪）",
        archived: "已归档",
    },
    en: {
        filter: "Waxa filter",
        all: "All",
        unrated: "Unrated",
        rating: "Rating",
        tags: "Tags",
        apply: "Filter",
        tagPlaceholder: "Tag, e.g. portrait",
        resultsTitle: "Waxa Manager",
        viewAssets: "Asset View",
        viewProjects: "Project View",
        viewTimeline: "Timeline View",
        viewTimelineHint: "Timeline view will be added in a future release",
        resultsTitleHome: "Back to the default view (clears search and filters)",
        compactFilters: "Filter panel",
        resultsHint:
            "Search the full library by rating, tags, metadata and workflow; sort by time, name or rating",
        stats: "{image} images · {video} videos · {audio} audio files in the library",
        loading: "Loading…",
        empty: "No matching assets",
        count: "{n} assets",
        copy: "Copy filename",
        copyShort: "Copy",
        copied: "Copied",
        save: "Save",
        cancel: "Cancel",
        close: "Close",
        tagTitle: "Waxa tags",
        tagHint: "Comma separated; system tags such as input / output / temp cannot be removed.",
        tagSaved: "Tags saved",
        ratingSaved: "Rating saved",
        ratingCleared: "Rating cleared",
        failed: "Operation failed",
        settings: "Settings",
        settingsTitle: "Settings",
        settingsHint: "Global preferences and publish targets get a tab each; changes apply at once.",
        tabGeneral: "General",
        tabPublish: "Publishing",
        hiddenTitle: "Hidden folders",
        outputOnlyTitle: "Show /output folder only",
        outputOnlyHint: "When checked, default lists and project pickers only show /output (excluding /temp and /input).",
        hiddenHint:
            "Checked folders (and their subfolders) disappear from the list and the counts; nothing is touched on disk. Lora previews belong here.",
        hiddenNone: "No folders hidden yet.",
        hiddenRemove: "Stop hiding",
        hiddenRoot: "Root",
        hiddenSave: "Save hidden list",
        hiddenSaved: "Hidden list saved, list refreshed",
        hiddenEmpty: "No subfolders here.",
        dupTitle: "Duplicate records",
        dupHint:
            "When one file lands in the library twice, the list already hides the extra copy. Merging folds its tags and rating into the record kept, then deletes the extra rows; files on disk are untouched, and ComfyUI's own asset panel gets clean too.",
        dupChecking: "Checking…",
        dupNone: "No duplicate records.",
        dupFound: "duplicate groups, ",
        dupRecords: "extra records",
        dupGroups: "duplicate groups",
        dupMerge: "Merge duplicates",
        dupConfirm: "Merge duplicate records? Only the extra rows go; files on disk stay.",
        dupMerging: "Merging…",
        dupMerged: "Merged",
        dupRetired: "record(s), retired",
        dupContents: "content row(s)",
        scanOutputTitle: "Output Directory Scan",
        scanOutputHint: "After manually moving, renaming, or deleting files in Output, trigger ComfyUI's background scan to sync.",
        scanOutputBtn: "Scan Output Changes",
        scanOutputStarted: "Started background scan for Output; the list will update shortly",
        scanOutputRunning: "An Output scan is already in progress",
        versionMenu: "Versions…",
        versionJoin: "Group as versions",
        versionLeave: "Remove from set",
        versionMixed: "Only assets of one kind can share a version set",
        versionNeedTwo: "Select at least two to start a version set",
        versionJoined: "{n} assets grouped; the newest one is now the main version",
        versionLeft: "{n} assets removed from their version set",
        versionLeaveMissing: "This record's version could not be read; reload and try again",
        versionMain: "Merge version sets",
        versionMainHint: "One tile per set; switch off to see every take",
        versionMany: "multi-take",
        projectMenu: "Projects…",
        projectAdd: "Add to project…",
        projectOnlyVideo: "Only video can go on a storyboard",
        projectTitle: "Add to project",
        projectSubtitle: "Add {n} selected asset(s) to a project timeline or project/episode library",
        projectPick: "Project",
        projectImportPosition: "Import to",
        projectEpisode: "Episode",
        projectTarget: "Destination",
        projectAssetScope: "Ownership (project-wide or one episode)",
        projectPublicScope: "Project-wide assets (visible to every episode)",
        projectEpisodeScope: "Episode only: {name}",
        projectNewScene: "(new scene at the end)",
        projectSceneCount: "{n} clips",
        projectDefaultEpisode: "Default episode",
        projectEmpty: "No projects yet — create one on the project page",
        projectOpen: "Open project",
        projectAddButton: "Add",
        projectAdded: "{n} clip(s) added",
        projectDuplicate: "Those are already in this scene",
        projectFailed: "Could not add",
        versionBadge: "v{n}",
        versionStrip: "Versions",
        versionMakeMain: "Make main",
        versionIsMain: "Main",
        versionSetNow: "Main take set",
        batchTitle: "Group by run",
        batchHint:
            "The images from one Run are takes of the same idea. ComfyUI stamps everything one execution produced with the same job id, so that is what this groups by: pick a main among the takes, and the grid shows one tile instead of four. Groups you labelled by hand are left alone.",
        batchAuto: "Group new runs automatically",
        batchChecking: "Checking…",
        batchNone: "Nothing to group",
        batchFound: "{g} group(s) · {n} asset(s)",
        batchAction: "Group now",
        batchConfirm:
            "Group these {g} group(s), {n} asset(s), by run? The newest take in each becomes the main one.",
        batchBusy: "Grouping…",
        batchDone: "Grouped {g} group(s) · {n} asset(s)",
        batchAutoOn: "New runs are grouped as they finish",
        batchAutoOff: "Automatic grouping is off; you can group any time",
        credsSaved: "Connected · edit",
        credsMissing: "Not connected · add credentials",
        credsHint: "Credentials fold away once saved; open this when you need a new token or URL.",
        selectAll: "Select all",
        publish: "Publish…",
        publishCivitai: "Publish to Civitai",
        publishPiclist: "Upload to PicList",
        publishCivitaiOff: "Enable and verify a token in Settings",
        publishPiclistOff: "Enable PicList in Settings",
        publishNoImage: "Nothing publishable in this selection",
        publishVideoUnsupported:
            "CivitAI's official API only accepts still images (PNG / JPEG / GIF / WebP / AVIF); upload videos on civitai.com",
        publishOneAtATime: "Civitai takes one image at a time; opened the first",
        settingsCivitai: "Civitai publishing",
        settingsCivitaiHint: "The Publish / Quick publish menu items and P in the lightbox; the token must verify first",
        civitaiKey: "Civitai API token",
        civitaiKeySaved: "Token saved — type a new one to replace it",
        civitaiKeyPlaceholder: "Paste an API token (Full access, incl. MediaWrite)",
        civitaiKeyHint: "Create one in your civitai.com account settings.",
        civitaiKeyLink: "Open account →",
        civitaiTest: "Verify token",
        civitaiTesting: "Verifying token…",
        civitaiOk: "Token works",
        civitaiFail: "Token check failed",
        enableNeedsTest: "Connection test did not pass, so the target stays off",
        settingsPiclist: "PicList upload",
        settingsPiclistHint:
            "Send assets straight to your local PicList (enable its upload API under Settings → Advanced)",
        piclistUrl: "PicList address",
        piclistKey: "Upload key (remote access only)",
        piclistPicbed: "Picbed ID (optional)",
        piclistConfig: "Config name (optional)",
        piclistTest: "Test connection",
        piclistTesting: "Contacting PicList…",
        piclistOk: "PicList is reachable",
        piclistFail: "Cannot reach PicList",
        piclistSaved: "Settings saved",
        upload: "Upload to PicList",
        uploading: "Uploading {n} file(s)…",
        uploaded: "Uploaded {n} file(s)",
        uploadCopied: "Image links copied",
        uploadDisabled: "Enable PicList upload in Settings first",
        uploadNoUrl: "PicList returned no links; check the picbed configuration",
        disabledTitle: "Assets are disabled",
        disabled:
            "Start ComfyUI with --enable-assets; otherwise assets have no persistent ID and cannot be rated or tagged.",
        protectedTitle: "Some tags are protected",
        noPreview: "No preview",
        refresh: "Refresh",
        loadMore: "Load more",
        open: "Open original",
        remove: "Clear",
        scanTitle: "Scanning existing assets",
        scanDetail:
            "The first run imports existing output / input files in the background; the count grows as it goes, no restart needed.",
        scanDone: "Asset scan finished",
        scanCount: "{n} assets indexed",
        scanning: "Scanning… {n} indexed",
        searchPlaceholder: "Search names, tags, titles, descriptions",
        searchTagPlaceholder: "Search by tag",
        sortGeneratedDesc: "Newest file",
        sortGeneratedAsc: "Oldest file",
        sortCreated: "Recently indexed",
        sortNameAsc: "Name A→Z",
        sortNameDesc: "Name Z→A",
        sortSize: "Largest first",
        sortRatingDesc: "Rating high→low",
        sortRatingAsc: "Rating low→high",
        sourceMedia: "Media",
        sourceMediaTitle: "Images/videos/audio in output + input + temp folders",
        sourceOutput: "Output",
        sourceInput: "Input",
        sourceTemp: "Temp",
        sourceAll: "Everything (incl. models)",
        hasMeta: "Has metadata",
        hasWorkflow: "Has workflow",
        hasPrompt: "Has prompt",
        indexStart:
            "Filtering by workflow needs a one-time index (~3–5 min, read-only, keeps working meanwhile)",
        indexProgress: "Indexing {done}/{total}",
        indexDone: "Index finished, {n} with workflow",
        indexFailed: "Index failed: {msg}",
        badgeWorkflow: "WF",
        badgePrompt: "P",
        unknownTime: "Unknown time",
        popout: "Open in a new window",
        popoutBlocked: "The browser blocked the popup; allow popups for this site",
        typeAll: "All",
        typeImage: "Images",
        typeVideo: "Videos",
        typeAudio: "Audio",
        searchByName: "File name",
        searchByTag: "Tag",
        filterButton: "Filters",
        filterTime: "Date range",
        filterClear: "Clear",
        filterApply: "Apply",
        filterActive: "{n} active",
        search: "Search",
        labelSort: "Sort: ",
        labelRating: "Rating: ",
        labelSource: "Scope: ",
        labelType: "Type: ",
        folderToggle: "Folders",
        folderAll: "All folders",
        folderIncludeSub: "Include subfolders",
        folderEmpty: "No subfolders",
        folderLoading: "Loading…",
        folderFiles: "{n} files",
        prevPage: "Prev",
        nextPage: "Next",
        lightboxOpen: "Open original",
        lightboxOf: "{i} / {n}",
        topbar: "Waxa Studio",
        topbarHint: "Open Waxa Studio in its own window",
        menuPreview: "Preview",
        menuOpenTab: "Open original in a new tab",
        menuLoadWorkflow: "Open as workflow in ComfyUI",
        menuNoWorkflow: "This file has no embedded workflow",
        workflowSent: "Sent to the ComfyUI tab",
        workflowNoneSelected: "No image or video in the selection to send from",
        workflowOneAtATime: "ComfyUI loads one workflow at a time; sent the first of the selection",
        workflowNeedsComfyUI:
            "The standalone manager cannot load workflows; open the assets panel inside ComfyUI and try again",
        menuCopyPrompt: "Copy prompt",
        menuExportWorkflow: "Export workflow",
        menuDelete: "Archive",
        menuDeleteFile: "Delete (file on disk too)",
        copyPromptEmpty: "No prompt found in this image",
        exportEmpty: "No workflow to export",
        deleteConfirm:
            "Archive this asset? Only the record is removed from the manager; the file stays on disk.",
        deleteFileConfirm:
            "Delete this asset and its file on disk? The file is removed permanently and cannot be recovered.",
        deleteFileShared:
            "Asset record deleted, but other assets still reference the same file, so it stays on disk.",
        deleteFileFailed: "Asset record deleted, but the file could not be removed: {reason}",
        deleteDone: "Deleted",
        genTitle: "Generation data",
        genCopyAll: "Copy all",
        genResources: "Resources used",
        genPrompt: "Prompt",
        genNegative: "Negative prompt",
        genOther: "Other metadata",
        genNone: "No readable generation data in this asset",
        genLoading: "Loading…",
        genCopied: "Copied",
        genNodeCount: "{n} nodes",
        networkRetry: "Network request failed, retrying…",
        organize: "Organise",
        organizeTitle: "Auto-organise output folder",
        organizeHint:
            "Move output images into subfolders by template. Tokens: <base model>, <date:yyyy-MM-dd>, <finetuned model name>, <title:optional>, <000x>, <seed>, <prompt:40>. A token marked :optional is dropped together with the adjacent - when empty.",
        organizeEnable: "Enable auto-organise (scan every 5 minutes)",
        organizeRootOnly: "Only organise the output root (protects every subfolder)",
        organizeTemplate: "Template",
        organizeProtected: "Protected folders (one per line, relative or absolute)",
        organizeProtectedPlaceholder: "e.g. old-versions, drafts (one per line)",
        organizeAge: "Only files older than (minutes)",
        organizeSave: "Save",
        organizePreview: "Preview",
        organizeRun: "Organise now",
        organizeSaved: "Organise settings saved",
        organizeSummary: "{candidates} candidates, {moved} moved, {skipped} skipped",
        organizeEmpty: "Nothing to organise",
        organizeRunning: "Organising…",
        organizeOff: "Auto-organise is off",
        menuPublish: "Publish to CivitAI…",
        menuQuickPublish: "Quick publish to CivitAI",
        quickPublishShort: "Quick publish",
        quickPublishHint: "Publish with the saved title, description and tags, without opening the editor",
        audioLabel: "Audio",
        selectTile: "Select (Shift for a range)",
        batchSelected: "{n} selected",
        batchRate: "Rate",
        batchRateClear: "Clear rating",
        batchTagPlaceholder: "Tags to add, comma separated",
        batchTagAdd: "Add tags",
        batchTagsDone: "Tagged {n} assets",
        batchRemove: "Archive",
        batchDeleteFile: "Delete with files",
        batchFiles: "File…",
        batchMove: "Move to folder…",
        batchMoveTitle: "Move assets",
        batchMoveSubtitle: "{n} selected",
        batchMoveFolder: "Target folder",
        batchMovePlaceholder: "e.g. 2026-12, portraits/picks; empty means the root",
        batchMoveHint:
            "Relative to each file's own root (output / input / temp); nothing crosses roots, and name clashes get a number.",
        batchMoveDone: "Moved {n} assets",
        batchMoveFailed: "{n} not moved",
        moveHere: "Move here",
        parentFolder: "Up",
        moveNoFolders: "No subfolders here — moving here is fine.",
        batchDownload: "Download as zip",
        batchDownloadStarting: "Packing {n} files…",
        batchDownloadFailed: "Packing failed",
        batchRemoveConfirm: "Archive {n} selected assets? Only the records go; files stay on disk.",
        batchDeleteConfirm:
            "Delete {n} assets and their files? The files are gone for good.",
        batchClear: "Clear selection",
        quickEdit: "Edit…",
        stitchVideo: "Join videos",
        stitchTitle: "Join videos",
        stitchSubtitle: "{n} clips · {time} out",
        stitchNeedTwo: "Pick at least two clips to join.",
        stitchTooMany: "At most {max} clips; {n} are selected.",
        stitchReorder: "Drag to reorder",
        stitchTrimHint: "Drag the two ends to trim in / out, drag the clip to reorder",
        stitchPreviewOf: "Preview {i} / {n}",
        stitchPlay: "Play the whole timeline",
        stitchPause: "Pause",
        stitchRewind: "Back to start",
        stitchTip: "Drag a clip to reorder · drag its ends to trim · press and drag on a clip to seek",
        stitchDelete: "Remove this clip",
        stitchDeleteLast: "Keep at least one clip.",
        stitchAdd: "Add clips",
        stitchAddTitle: "Add clips",
        stitchAddHint: "They land at the end. {max} clips at most.",
        stitchAddEmpty: "No videos found.",
        stitchAddConfirm: "Add {n}",
        stitchInTimeline: "already in the cut",
        stitchSettings: "Output settings",
        stitchSettingsDone: "Done",
        stitchSize: "Output size",
        stitchSizeAuto: "Auto (follow the first clip)",
        stitchFit: "When sizes differ",
        stitchFitContain: "Letterbox, keep the whole frame",
        stitchFitCover: "Crop to fill",
        stitchFitStretch: "Stretch to fill",
        stitchFps: "Frame rate",
        stitchFpsAuto: "Auto (max {fps})",
        stitchFpsHint: "Auto keeps a matching set untouched; 24 is the cheapest.",
        stitchAudio: "Keep the audio",
        stitchCanvas: "Canvas {w} × {h} · {fps} fps",
        stitchWorking: "Joining",
        stitchDone: "Joined",
        stitchFailed: "Join failed",
        stitchBuild: "Join and save",
        stitchExport: "Export project",
        stitchExported: "Project file exported",
        stitchExportHint: "Imports into DaVinci Resolve, Premiere Pro, Final Cut",
        stitchPreview: "Preview",
        stitchComingSoon: "coming soon",
        montage: "Stitch into one image",
        montageTitle: "Stitch into one image",
        montageSubtitle: "{n} selected, laid out in list order.",
        montageLayout: "Layout",
        montageAuto: "Auto",
        montageRows: "Fixed rows",
        montageCols: "Fixed columns",
        montageCount: "Rows / columns",
        montageCountHint: "Auto fills every row; the widest frame gets its own.",
        montageEdge: "Long edge (px)",
        montageEdgeHint: "Blank keeps the source size; otherwise the sheet scales to fit.",
        montageEdgeAuto: "Auto",
        montageBorder: "Outer border (px)",
        montageGap: "Gap (px)",
        montageBackground: "Background",
        montageTransparent: "Transparent background (PNG)",
        montageFit: "Cell fit",
        montageFitContain: "Show whole image, no crop",
        montageFitCover: "Crop each row to one shape",
        montageTitles: "Asset title under each cell",
        montageMainTitle: "Main title",
        montageMainTitlePlaceholder: "Leave blank to skip",
        montageBuild: "Build",
        montageWorking: "Stitching…",
        montageDone: "Sheet built",
        montageNeedTwo: "Pick at least 2 images to stitch.",
        montageTooMany: "Up to {max} images; {n} selected.",
        batchWorking: "Working {done}/{total}",
        batchDone: "Handled {n} assets",
        batchPartly: "Done, {n} failed",
        batchRatingDone: "Rated {n} assets ★{rating}",
        batchRatingCleared: "Cleared the rating of {n} assets",
        assetInfo: "Asset info",
        fieldTitle: "Title",
        fieldDescription: "Description",
        fieldTags: "Tags",
        fieldProjects: "Projects",
        fieldGenDuration: "Gen time",
        genDurationShort: "took",
        fieldPath: "File path",
        notSetValue: "Not set",
        edit: "Edit",
        editorTitle: "Edit asset",
        editorHint:
            "Title and description live in the asset's user metadata, tags sync to ComfyUI's tag system, and publishing to CivitAI reads all three back.",
        lightboxKeys:
            "←→ / wheel page · 0-5 rate · D delete file · A archive · E edit · M add to project · F move",
        lbArchive: "Archive",
        lbDelete: "Delete",
        zoomOn: "Enlarge",
        zoomOff: "Fit",
        publishMissing: "Publishing is not loaded (the Civitai module is missing)",
        archived: "Archived",
    },
};

function isChinese() {
    const configured = app?.ui?.settings?.getSettingValue?.("Comfy.Locale");
    const locale = String(configured || navigator.language || "").toLowerCase();
    return locale.startsWith("zh");
}

const T = isChinese() ? STRINGS.zh : STRINGS.en;

const state = {
    assetsEnabled: null,
    assetsCheckedAt: 0,
    scheduled: false,
    warnedDisabled: false,
    scanNotified: false,
    cache: new Map(),
    meta: new Map(),
    loading: new Set(),
    ratingBusy: new Set(),
    ratingQueued: new Map(),
    results: null,
    tagDialog: null,
    moveDialog: null,
    organizeDialog: null,
    organizeTimer: null,
    lastSeed: 0,
    lightbox: null,
    lightboxRefresh: null,
    cardMenu: null,
};

function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function actionIcon(pathD) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "18");
    svg.setAttribute("height", "18");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.8");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", pathD);
    svg.append(path);
    return svg;
}

function filterIcon() {
    return actionIcon("M3.5 5.5h17l-6.8 7.6v4.9l-3.4 2.4v-7.3L3.5 5.5z");
}

function folderIcon() {
    return actionIcon("M3.5 6a2 2 0 0 1 2-2h3.6l2.1 3h7.3a2 2 0 0 1 2 2v8.5a2 2 0 0 1-2 2H5.5a2 2 0 0 1-2-2V6z");
}

function stop(event) {
    event.preventDefault();
    event.stopPropagation();
}

// ------------------------------------------------------- publish target settings
//
// Which output targets exist at all is a user setting: Civitai is on because it
// predates the switch, PicList is off until someone configures it. The menu
// entries, the P / U shortcuts and the batch chip all read this one object.

const PUBLISH_SETTINGS_URL = "/waxa/publish/settings";
const GENERAL_SETTINGS_URL = "/waxa/settings/general";
const PICLIST_DEFAULT_URL = "http://127.0.0.1:36677";

async function loadPublishSettings(force = false) {
    if (state.publishSettings && !force) return state.publishSettings;
    let settings = null;
    try {
        settings = await apiJson(PUBLISH_SETTINGS_URL);
    } catch {
        // Absent routes mean an older backend; keep Civitai on, hide PicList.
        settings = null;
    }
    const piclist = settings?.piclist || {};
    state.publishSettings = {
        civitai: settings?.civitai?.enabled !== false,
        piclist: {
            enabled: Boolean(piclist.enabled),
            url: piclist.url || PICLIST_DEFAULT_URL,
            has_key: Boolean(piclist.has_key),
            key_masked: piclist.key_masked || "",
            picbed: piclist.picbed || "",
            config_name: piclist.config_name || "",
        },
    };
    // The Civitai dialog is a separate module and cannot import this one.
    window.waxaPublishSettings = state.publishSettings;
    document.dispatchEvent(new CustomEvent("waxa:publish-settings"));
    return state.publishSettings;
}

function piclistEnabled() {
    return Boolean(state.publishSettings?.piclist?.enabled);
}

function civitaiEnabled() {
    return state.publishSettings?.civitai !== false;
}

async function copyToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        return true;
    } catch {
        window.prompt(T.copy, text);
        return false;
    }
}

/** Upload assets to the local PicList and copy the resulting links. */
async function uploadToPiclist(assets) {
    const list = (assets || []).filter(Boolean);
    if (!list.length) return;
    if (!piclistEnabled()) {
        toast("warning", T.upload, T.uploadDisabled);
        return;
    }
    toast("info", T.upload, T.uploading.replace("{n}", String(list.length)));
    try {
        const payload = await apiJson("/waxa/publish/piclist/upload", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids: list.map((asset) => asset.id) }),
        });
        if (!payload?.ok) {
            toast("error", T.upload, payload?.message || String(payload?.error || ""));
            return;
        }
        const urls = payload.urls || [];
        const count = payload.uploaded || urls.length;
        if (!urls.length) {
            toast("warning", T.upload, T.uploadNoUrl);
            return;
        }
        const copied = await copyToClipboard(urls.join("\n"));
        toast(
            "success",
            T.uploaded.replace("{n}", String(count)),
            copied && urls.length === 1 ? `${urls[0]} · ${T.uploadCopied}` : urls[0],
        );
    } catch (error) {
        toast("error", T.upload, error.message || String(error));
    }
}


function fallbackToast(kind, title, description) {
    const box = element("div", "waxa-assets-toast");
    box.dataset.kind = kind;
    box.append(element("strong", "", title));
    if (description) box.append(element("span", "", description));
    document.body.append(box);
    window.setTimeout(() => box.remove(), 6500);
}

function toast(kind, title, description) {
    console[kind === "error" ? "error" : "info"](
        `Waxa assets: ${title}${description ? ` — ${description}` : ""}`,
    );
    try {
        const store = app?.extensionManager?.toast;
        if (typeof store?.add === "function") {
            store.add({
                severity: kind === "warning" ? "warn" : kind,
                summary: title,
                detail: description || "",
                life: 7000,
                closable: true,
            });
            return;
        }
        if (typeof store?.[kind] === "function") {
            store[kind](title, description ? { description } : undefined);
            return;
        }
    } catch (error) {
        console.warn("[waxa-assets] toast failed:", error);
    }
    fallbackToast(kind, title, description);
}

async function apiJson(path, options = {}) {
    // A request that never settles leaves a "loading" label on screen forever,
    // which reads as a broken panel rather than a slow network. Give every call
    // a deadline unless the caller brought its own signal.
    if (!options.signal && typeof AbortSignal !== "undefined" && AbortSignal.timeout) {
        options = { ...options, signal: AbortSignal.timeout(API_TIMEOUT_MS) };
    }
    let response;
    try {
        response = await api.fetchApi(path, options);
    } catch (error) {
        if (error?.name === "TimeoutError" || /signal timed out/i.test(String(error?.message || ""))) {
            throw new Error("请求超时（服务端索引正在同步或负载较高，请稍后重试）");
        }
        throw error;
    }
    if (!response.ok) {
        let message = `HTTP ${response.status}`;
        let payload = null;
        try {
            payload = await response.json();
            message =
                payload?.error?.message ||
                payload?.message ||
                payload?.error ||
                JSON.stringify(payload).slice(0, 300);
        } catch {
            // Keep the status text.
        }
        const error = new Error(message);
        error.status = response.status;
        error.payload = payload;
        throw error;
    }
    if (response.status === 204) return null;
    return response.json();
}

function warnDisabled() {
    if (state.warnedDisabled) return;
    state.warnedDisabled = true;
    toast("warning", T.disabledTitle, T.disabled);
}

// The standalone window (?waxa=assets) has no toast-only fallback: render a
// persistent panel with a retry action instead of a blank page.
function showAssetsUnavailable() {
    closeResults();
    const backdrop = element(
        "div",
        "waxa-assets-backdrop waxa-assets-standalone",
    );
    const card = element(
        "div",
        "waxa-assets-modal waxa-assets-standalone waxa-assets-unavailable",
    );
    const title = element("h2", "", T.disabledTitle);
    const desc = element("p", "", T.disabled);
    const retry = element("button", "waxa-assets-button primary", T.refresh);
    retry.type = "button";
    retry.addEventListener("click", () => {
        state.assetsEnabled = null;
        void openResults({ standalone: true });
    });
    card.append(title, desc, retry);
    backdrop.append(card);
    document.body.append(backdrop);
    state.results = { backdrop, cleanup: null };
}

async function checkAssets() {
    if (state.assetsEnabled === true) return true;
    // A negative probe is only cached briefly: the routes may not have been
    // registered yet when setup ran, and a stale false would hide everything.
    if (
        state.assetsEnabled === false &&
        Date.now() - state.assetsCheckedAt < 15000
    ) {
        return false;
    }
    state.assetsCheckedAt = Date.now();
    try {
        const response = await api.fetchApi("/assets?limit=1");
        state.assetsEnabled = response.ok;
        if (!response.ok) warnDisabled();
    } catch (error) {
        state.assetsEnabled = false;
        console.warn("[waxa-assets] asset check failed:", error);
    }
    return state.assetsEnabled;
}

async function seedStatus() {
    try {
        return await apiJson("/assets/seed/status");
    } catch {
        return null;
    }
}

/**
 * First run on a populated output directory: the seeder imports files in the
 * background, so an empty browser is expected for a while. Say so once, then
 * announce completion instead of leaving the user guessing.
 */
async function watchFirstScan() {
    if (state.scanNotified) return;
    const first = await seedStatus();
    if (!first || first.state !== "RUNNING") return;
    state.scanNotified = true;
    const indexed = Number(first.progress?.created || 0);
    toast("info", T.scanTitle, T.scanDetail);

    const timer = window.setInterval(async () => {
        const status = await seedStatus();
        if (!status) {
            window.clearInterval(timer);
            return;
        }
        if (status.state === "RUNNING") return;
        window.clearInterval(timer);
        if (status.state === "IDLE") {
            const total = Number(status.progress?.created || indexed);
            toast("success", T.scanDone, T.scanCount.replace("{n}", String(total)));
        }
    }, 15000);
}

async function loadAsset(id, force = false) {
    if (!force && state.cache.has(id)) return state.cache.get(id);
    if (state.loading.has(id)) return state.cache.get(id) || null;
    state.loading.add(id);
    try {
        const asset = await apiJson(`/assets/${encodeURIComponent(id)}`);
        state.cache.set(id, asset);
        return asset;
    } catch (error) {
        if (error.status === 503) {
            state.assetsEnabled = false;
            warnDisabled();
        }
        return null;
    } finally {
        state.loading.delete(id);
    }
}

/**
 * Generation data for one asset. ``light`` leaves the workflow graph behind:
 * a single graph can be several hundred kilobytes, and the lightbox opens one
 * after another while the finger swipes, so shipping them all would queue up
 * requests the panel never gets to show. The full copy is fetched on demand
 * (export / load into ComfyUI).
 */
async function loadAssetMeta(id, light = false) {
    if (!id) return null;
    const key = light ? `${id}:light` : id;
    if (state.meta.has(key)) return state.meta.get(key);
    try {
        const meta = await apiJson(
            `/waxa/assets/meta?id=${encodeURIComponent(id)}${light ? "&light=1" : ""}`,
        );
        state.meta.set(key, meta);
        return meta;
    } catch (error) {
        console.warn("[waxa-assets] meta failed:", error.message);
        return null;
    }
}

function ratingOf(asset) {
    const direct = Number(asset?.rating);
    if (Number.isFinite(direct) && direct >= 1 && direct <= 5) {
        return Math.round(direct);
    }
    const metadata = asset?.user_metadata || {};
    const raw = Number(metadata[RATING_META]);
    if (Number.isFinite(raw) && raw >= 1 && raw <= 5) {
        return Math.round(raw);
    }
    for (const tag of asset?.tags || []) {
        const match = /^waxa:rating:([1-5])$/.exec(tag);
        if (match) return Number(match[1]);
    }
    return 0;
}

function previewUrl(asset) {
    if (asset?.preview_url) {
        const url = String(asset.preview_url);
        return /^https?:\/\//i.test(url) ? url : api.apiURL(url);
    }
    if (asset?.id) {
        return api.apiURL(`/assets/${asset.id}/content?disposition=inline`);
    }
    return "";
}

function paintStars(wrap, rating) {
    const value = Number(rating) || 0;
    wrap.dataset.rating = String(value);
    [...wrap.children].forEach((button, index) => {
        button.classList.toggle("is-on", index < value);
    });
}

function buildStars(assetId, rating, onChange) {
    const wrap = element("div", "waxa-assets-stars");
    wrap.dataset.assetId = assetId;
    for (let index = 1; index <= 5; index += 1) {
        const button = element(
            "button",
            `waxa-assets-star${index <= rating ? " is-on" : ""}`,
            "★",
        );
        button.type = "button";
        button.title = `${index} / 5`;
        button.setAttribute("aria-label", `${index} / 5`);
        button.draggable = false;
        button.addEventListener("pointerdown", stop);
        button.addEventListener("click", (event) => {
            stop(event);
            const current = Number(wrap.dataset.rating || 0);
            onChange(current === index ? 0 : index);
        });
        wrap.append(button);
    }
    wrap.dataset.rating = String(rating || 0);
    return wrap;
}

/**
 * Repaint the result-grid stars for one asset.
 *
 * ``updateCardWidgets`` only reaches ComfyUI's native card overlays; the tiles
 * this extension renders carry their own star row, so they have to be painted
 * separately or a click looks like it did nothing until the next refetch.
 */
function updateTileStars(current, assetId, rating) {
    if (!current?.grid) return;
    const wrap = current.grid.querySelector(
        `.waxa-assets-tile[data-asset-id="${assetId}"] .waxa-assets-stars`,
    );
    if (wrap) paintStars(wrap, rating);
}

function rebuildCardStars(overlay, assetId, rating) {
    const host = overlay.querySelector(".waxa-assets-stars-host");
    if (!host) return;
    host.replaceChildren(
        buildStars(assetId, rating, (next) => {
            void changeRating(assetId, next);
        }),
    );
    overlay.dataset.loaded = "1";
}

function updateCardWidgets(assetId, rating) {
    for (const overlay of document.querySelectorAll(".waxa-assets-overlay")) {
        if (overlay.dataset.assetId !== assetId) continue;
        rebuildCardStars(overlay, assetId, rating);
    }
}

/**
 * The overlay is absolutely positioned; make sure its host establishes a
 * containing block. ComfyUI's card top is already `relative`, but the fallback
 * paths (plain `div.relative` / the card itself) may not be.
 */
function ensurePositioned(node) {
    if (!node || node === document.body) return;
    if (getComputedStyle(node).position === "static") {
        node.style.position = "relative";
    }
}

/**
 * Write one asset's rating: the metadata key is authoritative, the
 * `waxa:rating:N` tag mirrors it so the native filter can use it too.
 *
 * Split out of ``changeRating`` so a batch can reuse the same writes without
 * repainting and toasting once per asset.
 */
async function writeRating(assetId, nextRating) {
    // Fast atomic path: one single SQLite transaction via /waxa/assets/batch
    // instead of 4 sequential HTTP calls (GET + PUT + DELETE tags + POST tags).
    const batchRes = await apiJson("/waxa/assets/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            action: "rate",
            ids: [assetId],
            rating: nextRating,
        }),
    });
    if (!batchRes?.ok) {
        throw new Error(batchRes?.error || T.failed);
    }
    const cached = state.cache.get(assetId);
    if (cached) {
        const metadata = { ...(cached.user_metadata || {}) };
        if (nextRating > 0) metadata[RATING_META] = nextRating;
        else delete metadata[RATING_META];
        cached.user_metadata = metadata;
        cached.tags = (cached.tags || []).filter(
            (tag) => !tag.startsWith(RATING_PREFIX),
        );
        if (nextRating > 0) cached.tags.push(`${RATING_PREFIX}${nextRating}`);
        state.cache.set(assetId, cached);
        return cached;
    }
    return { id: assetId, rating: nextRating };
}

// ------------------------------------------------------------------- versions

/**
 * A version set is one idea at several points in time: ``waxa_version`` on each
 * asset names the set, its index in it, and which member is the main one.
 *
 * The relationship lives in the assets' own metadata rather than in a table of
 * its own, so a set follows its members through every other feature — rating,
 * tags, filtering, moving, archiving — and ComfyUI's own panel can see it too.
 * Writes go through the same ``PUT /assets/<id>`` path as ratings and titles.
 */
const VERSION_META = "waxa_version";

async function putAssetMetadata(assetId, metadata) {
    await apiJson(`/assets/${encodeURIComponent(assetId)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_metadata: metadata }),
    });
    const cached = state.cache.get(assetId);
    if (cached) cached.user_metadata = metadata;
}

function assetKindOf(asset) {
    const mime = String(asset?.mime_type || "").toLowerCase();
    for (const kind of ["video", "audio", "image"]) {
        if (mime.startsWith(`${kind}/`)) return kind;
    }
    return asset?.kind || "";
}

function versionOf(asset) {
    const raw = asset?.user_metadata?.[VERSION_META];
    if (!raw || typeof raw !== "object" || !raw.set) return null;
    return {
        set: String(raw.set),
        index: Number(raw.index) || 0,
        main: Boolean(raw.main),
    };
}

/**
 * Speak through the view that owns the grid.
 *
 * Each dialog builds its own `say()` bound to its own status row, but the
 * version code lives out here and only has the view object. Without this, a
 * join wrote the metadata and then threw on the undefined `say`: no message,
 * no refetch, and the grid looked untouched until a manual reload.
 */
function viewSay(current, kind, text) {
    const view = current || state.results;
    if (view && typeof view.say === "function") {
        view.say(kind, text);
        return;
    }
    if (view && view.status) {
        view.status.dataset.kind = kind;
        view.status.textContent = text;
        clearTimeout(view.status._waxaClearTimer);
        if (text) {
            view.status._waxaClearTimer = setTimeout(() => {
                if (view.status.textContent === text) {
                    view.status.textContent = "";
                    delete view.status.dataset.kind;
                }
            }, 3000);
        }
        return;
    }
    if (kind === "error") console.warn("[waxa-assets]", text);
}

/**
 * Bring the selection into one set: oldest take first, newest becomes main.
 *
 * A selection is not just loose files. The grid shows one tile per set, so
 * picking a "multi-take" tile plus a lone image means "add this image to that
 * set", and picking two such tiles means "unite these two sets". Both cases are
 * one question — what should the group contain afterwards — so the members are
 * collected first and only then numbered. Relabelling just what was clicked
 * would leave the untouched takes of the old set pointing at a set of one.
 */
async function joinVersionSet(current) {
    const ids = [...current.selected];
    if (ids.length < 2) {
        viewSay(current, "error", T.versionNeedTwo);
        return;
    }
    let picked = [];
    try {
        picked = (await Promise.all(ids.map((id) => loadAsset(id, true)))).filter(Boolean);
    } catch (error) {
        viewSay(current, "error", error.message || String(error));
        return;
    }
    if (picked.length < 2) {
        viewSay(current, "error", T.failed);
        return;
    }
    if (new Set(picked.map(assetKindOf)).size > 1) {
        viewSay(current, "error", T.versionMixed);
        return;
    }

    // Every set the selection touches, and every member of those sets. One
    // member is enough to ask for the rest.
    const setIds = new Set();
    for (const asset of picked) {
        const info = versionOf(asset);
        if (info) setIds.add(info.set);
    }
    const involved = new Map(picked.map((asset) => [asset.id, asset]));
    // A hand-picked main survives a fold-in: adding a newer take should not
    // silently demote the version someone decided was the good one. Uniting two
    // sets has two candidates and no answer, so that case falls back to newest.
    let keepMain = null;
    const single = setIds.size === 1;
    for (const setId of setIds) {
        const anchor = picked.find((asset) => versionOf(asset)?.set === setId);
        let rows = [];
        try {
            const payload = await apiJson(
                `/waxa/assets/versions?id=${encodeURIComponent(anchor.id)}`,
            );
            rows = payload?.versions || [];
        } catch {
            rows = [];
        }
        for (const row of rows) {
            if (!involved.has(row.id)) involved.set(row.id, null);
            if (single && row.version?.main) keepMain = row.id;
        }
    }

    // The rows above are previews; writing metadata needs the full records.
    const missing = [...involved.entries()].filter(([, asset]) => !asset).map(([id]) => id);
    if (missing.length) {
        try {
            const loaded = await Promise.all(missing.map((id) => loadAsset(id, true)));
            for (const asset of loaded) {
                if (asset) involved.set(asset.id, asset);
            }
        } catch (error) {
            viewSay(current, "error", error.message || String(error));
            return;
        }
    }
    const members = [...involved.values()].filter(Boolean);
    if (new Set(members.map(assetKindOf)).size > 1) {
        viewSay(current, "error", T.versionMixed);
        return;
    }

    /*
     * Folding into an existing set keeps its id, so nothing that already refers
     * to the group has to be told it moved. Uniting two sets keeps the older
     * one's id for the same reason; only a brand-new group gets a fresh id.
     */
    const ordered = [...members].sort((a, b) =>
        String(a.created_at || "").localeCompare(String(b.created_at || "")),
    );
    const target = (() => {
        for (const asset of ordered) {
            const info = versionOf(asset);
            if (info) return info.set;
        }
        return `vs-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
    })();

    let written = 0;
    const mainId =
        keepMain && involved.has(keepMain) ? keepMain : ordered[ordered.length - 1]?.id;
    let lastError = null;
    await Promise.all(
        ordered.map(async (asset, index) => {
            const metadata = { ...(asset.user_metadata || {}) };
            metadata[VERSION_META] = {
                set: target,
                index: index + 1,
                main: asset.id === mainId,
            };
            try {
                await putAssetMetadata(asset.id, metadata);
                written += 1;
            } catch (error) {
                lastError = error;
            }
        }),
    );
    if (lastError && !written) viewSay(current, "error", lastError.message || String(lastError));
    if (written) viewSay(current, "success", T.versionJoined.replace("{n}", String(written)));
    await refreshAfterVersionChange(current);
}

/** Detach the selection from its sets; the assets themselves stay put. */
async function leaveVersionSet(current) {
    const ids = [...current.selected];
    let cleared = 0;
    await Promise.all(
        ids.map(async (id) => {
            let asset = null;
            try {
                asset = await loadAsset(id, true);
            } catch {
                asset = null;
            }
            if (!asset || !versionOf(asset)) return;
            const metadata = { ...(asset.user_metadata || {}) };
            delete metadata[VERSION_META];
            try {
                await putAssetMetadata(id, metadata);
                cleared += 1;
            } catch {}
        }),
    );
    if (cleared) viewSay(current, "success", T.versionLeft.replace("{n}", String(cleared)));
    await refreshAfterVersionChange(current);
}

/**
 * Take one asset out of its set. Returns the id that inherited "main", if any.
 *
 * The set must not be left without a main member: merged view hides everything
 * but the main one, so removing the main take would make the whole set vanish
 * from the grid. The newest remaining take takes over.
 */
async function detachVersion(assetId, view) {
    let asset = null;
    try {
        asset = await loadAsset(assetId, true);
    } catch {
        asset = null;
    }
    const info = versionOf(asset);
    if (!asset || !info) {
        // The strip said "versioned" but the record disagrees: say so instead of
        // doing nothing, because a silent × reads as a broken button.
        viewSay(view, "error", T.versionLeaveMissing);
        return { ok: false, heirId: null };
    }

    let rows = [];
    try {
        const payload = await apiJson(
            `/waxa/assets/versions?id=${encodeURIComponent(assetId)}`,
        );
        rows = payload?.versions || [];
    } catch {
        rows = [];
    }

    const metadata = { ...(asset.user_metadata || {}) };
    delete metadata[VERSION_META];
    try {
        await putAssetMetadata(assetId, metadata);
    } catch (error) {
        viewSay(view, "error", error.message || String(error));
        return { ok: false, heirId: null };
    }

    let heirId = null;
    if (info.main) {
        const heir = rows
            .filter((row) => row.id !== assetId && row.kind && row.version)
            .sort((a, b) => b.version.index - a.version.index)[0];
        if (heir) {
            heirId = heir.id;
            try {
                const next = await loadAsset(heir.id, true);
                const nextMeta = { ...(next?.user_metadata || {}) };
                nextMeta[VERSION_META] = { ...versionOf(next), main: true };
                await putAssetMetadata(heir.id, nextMeta);
            } catch (error) {
                viewSay(view, "error", error.message || String(error));
            }
        }
    }
    return { ok: true, heirId };
}

async function refreshAfterVersionChange(current) {
    current.selected.clear();
    paintSelection(current);
    try {
        await current.fetchPage(current.page);
    } catch (error) {
        viewSay(current, "error", error.message || String(error));
    }
}

// --------------------------------------------------------------- batch grouping
//
// One Run is one job, and ComfyUI stamps every asset it produced with that job's
// id. Four images out of one batch are four takes of one idea, so they become a
// version set without anyone clicking through them: the sweep asks which jobs
// produced more than one asset and labels those groups.
//
// Only groups nobody has labelled are touched. Folding a batch into a set that
// already exists is a decision about which take wins, and that is not something
// a background sweep should make on its own.

const AUTO_BATCH_KEY = "waxa.autoBatch";
const BATCH_AUTO_WINDOW_MS = 15 * 60 * 1000;

/** Timestamps in the asset DB are UTC, without a zone marker. */
function utcStamp(offsetMs = 0) {
    return new Date(Date.now() + offsetMs).toISOString().slice(0, 19).replace("T", " ");
}

function autoBatchEnabled() {
    try {
        return window.localStorage.getItem(AUTO_BATCH_KEY) !== "0";
    } catch {
        return true;
    }
}

async function groupBatches({ since = null } = {}) {
    const params = new URLSearchParams();
    params.set("min", "2");
    if (since) params.set("since", since);
    const report = await apiJson(`/waxa/assets/batches?${params.toString()}`);
    const groups = (report?.groups || []).filter(
        (group) => group.open && (group.items || []).length >= 2,
    );
    let sets = 0;
    let written = 0;
    for (const group of groups) {
        const items = group.items;
        let touched = 0;
        for (const [index, item] of items.entries()) {
            const asset = await loadAsset(item.id, true);
            if (!asset || versionOf(asset)) continue;
            const metadata = { ...(asset.user_metadata || {}) };
            metadata[VERSION_META] = {
                set: group.suggest,
                index: index + 1,
                main: index === items.length - 1,
            };
            try {
                await putAssetMetadata(item.id, metadata);
                touched += 1;
            } catch (error) {
                console.warn("[waxa-assets] batch grouping failed:", error.message);
                break;
            }
        }
        if (touched) {
            sets += 1;
            written += touched;
        }
    }
    return { groups: sets, written, candidates: groups.length };
}

let batchSweepTimer = 0;

/** After a run finishes, give the asset index a moment, then group what landed. */
function scheduleAutoGroup() {
    if (!autoBatchEnabled()) return;
    window.clearTimeout(batchSweepTimer);
    batchSweepTimer = window.setTimeout(async () => {
        try {
            const result = await groupBatches({ since: utcStamp(-BATCH_AUTO_WINDOW_MS) });
            if (result.written && state.results?.reload) await state.results.reload(false);
        } catch (error) {
            console.warn("[waxa-assets] batch grouping skipped:", error.message);
        }
    }, 2500);
}

function installAutoBatch() {
    let liveTimer = 0;
    const scheduleLiveRefresh = (delayMs = 500) => {
        window.clearTimeout(liveTimer);
        liveTimer = window.setTimeout(() => {
            if (document.hidden) return;
            const active = document.activeElement;
            if (active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA")) {
                scheduleLiveRefresh(1200);
                return;
            }
            if (state.results?.reload) void state.results.reload(false);
        }, delayMs);
    };

    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) scheduleLiveRefresh(300);
    });

    // Opening the library is itself a signal: whatever finished recently and is
    // still unlabelled gets swept without the user asking for it.
    scheduleAutoGroup();
    if (comfyApi?.addEventListener) {
        comfyApi.addEventListener("execution_success", () => {
            scheduleAutoGroup();
            scheduleLiveRefresh(500);
        });
        return;
    }
    if (STANDALONE) {
        // Standalone port (e.g. 8199) has no ComfyUI /ws broadcast; poll cheap
        // /waxa/assets/stats so new ComfyUI outputs appear automatically.
        let lastTotal = null;
        window.setInterval(async () => {
            if (document.hidden || !state.results?.reload) return;
            const active = document.activeElement;
            if (active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA")) return;
            try {
                const stats = await apiJson("/waxa/assets/stats");
                const total = Number(stats?.total ?? -1);
                if (total >= 0) {
                    if (lastTotal !== null && total !== lastTotal) {
                        scheduleAutoGroup();
                        scheduleLiveRefresh(100);
                    }
                    lastTotal = total;
                }
            } catch {}
        }, 4000);
        return;
    }
    // The dedicated page has no ComfyUI shell. Note that execution_success is
    // unicast to the tab that queued the prompt, so we watch the broadcast queue
    // status instead: busy -> idle means a run just finished.
    const connect = () => {
        let socket = null;
        try {
            const scheme = window.location.protocol === "https:" ? "wss" : "ws";
            const clientId = `waxa-${Math.random().toString(16).slice(2)}`;
            socket = new WebSocket(`${scheme}://${window.location.host}/ws?clientId=${clientId}`);
        } catch {
            return;
        }
        let busy = false;
        socket.addEventListener("message", (event) => {
            if (typeof event.data !== "string") return; // preview frames are binary
            let payload = null;
            try {
                payload = JSON.parse(event.data);
            } catch {
                return;
            }
            if (payload?.type !== "status") return;
            const remaining = Number(payload?.data?.status?.exec_info?.queue_remaining || 0);
            if (remaining > 0) {
                busy = true;
            } else if (busy) {
                busy = false;
                scheduleAutoGroup();
                scheduleLiveRefresh(500);
            }
        });
        socket.addEventListener("close", () => {
            window.setTimeout(() => {
                if (!document.hidden) {
                    connect();
                    return;
                }
                const onVisible = () => {
                    if (!document.hidden) connect();
                };
                document.addEventListener("visibilitychange", onVisible, { once: true });
            }, 4000);
        });
    };
    connect();
}

async function changeRating(assetId, nextRating) {
    if (!assetId) return;
    if (state.ratingBusy.has(assetId)) {
        // Keep the latest rapid keypress instead of silently dropping it.
        state.ratingQueued.set(assetId, nextRating);
        return;
    }
    state.ratingBusy.add(assetId);
    try {
        const asset = await writeRating(assetId, nextRating);

        updateCardWidgets(assetId, nextRating);
        updateTileStars(state.results, assetId, nextRating);
        if (state.results) {
            // Keep the tile data in sync without rebuilding the whole grid.
            const tile = state.results.items?.find(
                (entry) => entry.id === assetId,
            );
            if (tile) {
                tile.rating = nextRating;
                tile.tags = asset.tags;
            }
            // Rating-dependent ordering/filtering can move the card or remove
            // it from the page; defer the refetch while the lightbox is open so
            // current.items does not shift out from under the user's cursor!
            const ratingDependent =
                state.results.sort?.startsWith("rating:") ||
                (state.results.rating && state.results.rating !== "all");
            if (ratingDependent) {
                if (state.lightbox) {
                    state.results.needsRatingRefresh = true;
                } else {
                    await state.results.fetchPage(1);
                }
            }
        }
        toast(
            "success",
            nextRating > 0 ? T.ratingSaved : T.ratingCleared,
            nextRating > 0 ? `★ ${nextRating}` : "",
        );
    } catch (error) {
        toast("error", T.failed, error.message || String(error));
        // A partial write (metadata saved, tag rejected) leaves the card out of
        // sync with the server; re-read it so the stars show the truth.
        const fresh = await loadAsset(assetId, true);
        if (fresh) {
            updateCardWidgets(assetId, ratingOf(fresh));
            updateTileStars(state.results, assetId, ratingOf(fresh));
            // The lightbox paints its stars from the tile item, so the truth has
            // to land there too or an optimistic paint would stay on screen.
            const tile = state.results?.items?.find(
                (entry) => entry.id === assetId,
            );
            if (tile) tile.rating = ratingOf(fresh);
        }
    } finally {
        state.ratingBusy.delete(assetId);
        if (state.ratingQueued.has(assetId)) {
            const queued = state.ratingQueued.get(assetId);
            state.ratingQueued.delete(assetId);
            void changeRating(assetId, queued);
        }
    }
}

async function injectCard(card) {
    const assetId = card.getAttribute("data-asset-id");
    if (!assetId || !UUID_RE.test(assetId)) return;
    // Our own result tiles also carry `data-asset-id`; injecting the native-card
    // overlay there painted a second star row on top of the tile's own rating.
    if (card.closest(".waxa-assets-masonry, .waxa-assets-modal")) return;
    // The sidebar grid and the modal use different card components; both put the
    // id on the card root. Skip a node that lives inside another asset card so a
    // nested wrapper never gets a second overlay.
    if (card.parentElement?.closest("[data-asset-id]")) return;
    if (!card.querySelector("img, video")) return;

    const imageBox =
        card.querySelector(".aspect-square") ||
        card.querySelector("div.relative") ||
        card;
    ensurePositioned(imageBox);

    // NOTE: the overlay lives inside the image box, not as a direct child of the
    // card. A `:scope >` lookup here re-created the overlay on every scan, and
    // each insert retriggered the MutationObserver — an infinite duplication
    // loop. Always look for any descendant, then collapse extras.
    const existing = card.querySelectorAll(".waxa-assets-overlay");
    let overlay = existing[0] || null;
    for (let index = 1; index < existing.length; index += 1) {
        existing[index].remove();
    }

    if (!overlay) {
        overlay = element("div", "waxa-assets-overlay");
        overlay.append(element("div", "waxa-assets-stars-host"));
        const rightGroup = element("div", "waxa-assets-overlay-right");
        const tagButton = element("button", "waxa-assets-tagbtn", "🏷");
        tagButton.type = "button";
        tagButton.title = T.tags;
        tagButton.setAttribute("aria-label", T.tags);
        tagButton.draggable = false;
        tagButton.addEventListener("pointerdown", stop);
        tagButton.addEventListener("click", (event) => {
            stop(event);
            void openTagEditor(overlay.dataset.assetId);
        });
        rightGroup.append(tagButton);
        overlay.append(rightGroup);
        imageBox.append(overlay);
    } else if (overlay.parentElement !== imageBox) {
        imageBox.append(overlay);
    }

    let durPill = imageBox.querySelector(":scope > .waxa-assets-dur-pill");
    if (!durPill) {
        durPill = element("span", "waxa-assets-dur-pill");
        durPill.hidden = true;
        imageBox.append(durPill);
    }

    if (
        overlay.dataset.assetId === assetId &&
        overlay.dataset.loaded === "1"
    ) {
        if (durPill.dataset.durLoaded !== "1") {
            scheduleSidebarDuration(assetId, imageBox, card);
        }
        return;
    }

    overlay.dataset.assetId = assetId;
    overlay.dataset.loaded = "0";
    scheduleSidebarDuration(assetId, imageBox, card);
    const asset = await loadAsset(assetId);
    if (!asset || overlay.dataset.assetId !== assetId) return;
    rebuildCardStars(overlay, assetId, ratingOf(asset));
}

const sidebarDurQueue = new Map();
let sidebarDurTimer = 0;

function scheduleSidebarDuration(assetId, imageBox, card) {
    sidebarDurQueue.set(assetId, { imageBox, card });
    window.clearTimeout(sidebarDurTimer);
    sidebarDurTimer = window.setTimeout(async () => {
        const batch = new Map(sidebarDurQueue);
        sidebarDurQueue.clear();
        const ids = [...batch.keys()];
        if (!ids.length) return;
        try {
            const res = await apiJson(
                `/waxa/assets/durations?ids=${encodeURIComponent(ids.join(","))}`,
            );
            const durations = res?.durations || {};
            for (const [id, entry] of batch.entries()) {
                const { imageBox: box, card: cardEl } = entry;
                const ov = box.querySelector(".waxa-assets-overlay");
                if (!ov || ov.dataset.assetId !== id) continue;
                const text = formatGenDuration(durations[id]);
                const pill = box.querySelector(":scope > .waxa-assets-dur-pill");
                if (pill) {
                    pill.dataset.durLoaded = "1";
                    if (text) {
                        pill.textContent = text;
                        pill.hidden = false;
                    } else {
                        pill.hidden = true;
                    }
                }
                if (text && cardEl && !cardEl.querySelector(".waxa-assets-sidebar-dur")) {
                    const spans = cardEl.querySelectorAll("span, div, p");
                    for (const el of spans) {
                        if (el.closest(".waxa-assets-overlay") || el.children.length > 0) continue;
                        const t = (el.textContent || "").trim();
                        if (/\b\d{2,5}\s*[×xX]\s*\d{2,5}\b/.test(t)) {
                            const durSpan = element("span", "waxa-assets-sidebar-dur", ` · ${text}`);
                            el.append(durSpan);
                            break;
                        }
                    }
                }
            }
        } catch {
            // Duration is optional; never break the card overlay.
        }
    }, 80);
}

function closeTagDialog() {
    if (!state.tagDialog) return;
    state.tagDialog.backdrop.remove();
    state.tagDialog = null;
}

function metaText(asset, key) {
    const value = asset?.user_metadata?.[key];
    return value == null ? "" : String(value);
}

/** Tags minus the synthetic rating ones, the way the editor and Civitai see them. */
function assetTags(asset) {
    return (asset?.tags || []).filter((tag) => !tag.startsWith(RATING_PREFIX));
}

function editorField(label, control, hint) {
    const field = element("label", "waxa-assets-field");
    field.append(element("span", "waxa-assets-field-label", label), control);
    if (hint) field.append(element("span", "waxa-assets-hint", hint));
    return field;
}

/** A right-aligned button row. Nodes go in as children, never as text. */
function actionsRow(...buttons) {
    const row = element("div", "waxa-assets-settingsactions");
    row.append(...buttons.filter(Boolean));
    return row;
}

function switchRow(label, hint, checked, onToggle) {
    const row = element("label", "waxa-assets-switchrow");
    const box = element("input");
    box.type = "checkbox";
    box.checked = checked;
    box.addEventListener("change", () => onToggle(box.checked, box));
    const text = element("span", "waxa-assets-switchtext");
    text.append(element("strong", "", label));
    if (hint) text.append(element("span", "waxa-assets-hint", hint));
    row.append(box, text);
    return row;
}

/**
 * Which publish targets exist. Both switches write straight through to the
 * backend, so the menus of any other open tab follow on the next open.
 */
async function openSettingsDialog() {
    await loadPublishSettings(true);
    const current = state.publishSettings;
    closeTagDialog();

    const backdrop = element("div", "waxa-assets-backdrop waxa-assets-elevated");
    const modal = element("div", "waxa-assets-modal waxa-assets-small");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");

    const header = element("header", "waxa-assets-header");
    const heading = element("div", "waxa-assets-heading");
    heading.append(
        element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
        element("h2", "", T.settingsTitle),
        element("p", "waxa-assets-subtitle", T.settingsHint),
    );
    const close = element("button", "waxa-assets-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", T.close);
    close.addEventListener("click", closeTagDialog);
    header.append(heading, close);

    const tabs = element("div", "waxa-assets-tabs");
    const generalTab = element("button", "waxa-assets-tab is-active", T.tabGeneral);
    generalTab.type = "button";
    const publishTab = element("button", "waxa-assets-tab", T.tabPublish);
    publishTab.type = "button";
    tabs.append(generalTab, publishTab);

    const body = element("div", "waxa-assets-body");
    const status = element("div", "waxa-assets-status");
    const footer = element("div", "waxa-assets-footer");

    const say = (kind, text) => {
        status.dataset.kind = kind;
        status.textContent = text;
    };

    const patch = async (payload) => {
        const saved = await apiJson(PUBLISH_SETTINGS_URL, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        state.publishSettings = null;
        await loadPublishSettings(true);
        return saved;
    };

    /** A collapsed group: credentials are noise once they already work. */
    const disclosure = (titleText, hint, buildFields, open = false) => {
        const box = element("details", "waxa-assets-disclosure");
        box.open = open;
        const summary = element("summary", "waxa-assets-disclosure-head", titleText);
        const inner = element("div", "waxa-assets-disclosure-body");
        if (hint) inner.append(element("p", "waxa-assets-hint", hint));
        inner.append(...buildFields());
        box.append(summary, inner);
        return box;
    };

    // ------------------------------------------------------------- general tab
    const generalPanel = element("div", "waxa-assets-settingspanel");

    // Appearance: Theme Mode (light / dark / system) + Accent Color
    const themeSelect = element("select", "waxa-assets-select");
    themeSelect.style.maxWidth = "180px";
    for (const [val, lbl] of [
        ["light", "浅色 (Apple)"],
        ["dark", "深色"],
        ["system", "跟随系统"],
    ]) {
        const opt = element("option", null, lbl);
        opt.value = val;
        themeSelect.append(opt);
    }
    themeSelect.value = getWaxaThemeMode();

    const swatches = element("div", "waxa-assets-theme-swatches");
    const colorInput = document.createElement("input");
    colorInput.type = "color";
    colorInput.value = getWaxaAccentColor();
    colorInput.title = "自定义主题色";
    colorInput.style.cssText = "width:26px;height:26px;padding:0;border:0;border-radius:999px;background:transparent;cursor:pointer;";

    const syncSwatchActive = (curColor) => {
        swatches.querySelectorAll(".waxa-assets-swatch").forEach((btn) => {
            btn.classList.toggle("is-active", btn.dataset.color?.toLowerCase() === curColor.toLowerCase());
        });
    };

    const setAccent = (hex) => {
        try {
            window.localStorage.setItem(WAXA_ACCENT_COLOR_KEY, hex);
        } catch {}
        colorInput.value = hex;
        syncSwatchActive(hex);
        applyWaxaTheme(getWaxaThemeMode(), hex);
    };

    for (const [hex, label] of WAXA_ACCENT_PRESETS) {
        const sw = element("button", "waxa-assets-swatch");
        sw.type = "button";
        sw.dataset.color = hex;
        sw.title = `${label} (${hex})`;
        sw.style.background = hex;
        sw.addEventListener("click", () => setAccent(hex));
        swatches.append(sw);
    }
    colorInput.addEventListener("input", () => setAccent(colorInput.value));
    swatches.append(colorInput);
    syncSwatchActive(getWaxaAccentColor());

    themeSelect.addEventListener("change", () => {
        const nextMode = themeSelect.value;
        try {
            window.localStorage.setItem(WAXA_THEME_MODE_KEY, nextMode);
        } catch {}
        applyWaxaTheme(nextMode, getWaxaAccentColor());
    });

    const pageSizeSelect = element("select", "waxa-assets-select");
    pageSizeSelect.style.maxWidth = "180px";
    for (const n of [50, 100, 200]) {
        const opt = element("option", null, `${n} 条 / 页`);
        opt.value = String(n);
        pageSizeSelect.append(opt);
    }
    pageSizeSelect.value = String(getPageSize());
    pageSizeSelect.addEventListener("change", () => {
        try {
            window.localStorage.setItem(WAXA_PAGE_SIZE_KEY, pageSizeSelect.value);
        } catch {}
        if (state.results?.fetchPage) void state.results.fetchPage(1);
    });

    const themeBox = element("div", "waxa-assets-settingsgroup");
    themeBox.append(
        actionsRow(element("span", "waxa-assets-hint", "界面外观"), themeSelect),
        actionsRow(element("span", "waxa-assets-hint", "主题强调色"), swatches),
        actionsRow(element("span", "waxa-assets-hint", "每页显示数量"), pageSizeSelect),
    );
    generalPanel.append(
        element("h3", "waxa-assets-sectionhead", "外观与主题"),
        themeBox,
    );

    let hiddenFolders = [];
    let outputOnly = false;
    try {
        const saved = await apiJson(GENERAL_SETTINGS_URL);
        hiddenFolders = Array.isArray(saved?.hidden_folders) ? saved.hidden_folders : [];
        outputOnly = Boolean(saved?.output_only);
    } catch {
        hiddenFolders = [];
        outputOnly = false;
    }

    const outputOnlyRow = element("label", "waxa-assets-toggle");
    const outputOnlyCheck = element("input");
    outputOnlyCheck.type = "checkbox";
    outputOnlyCheck.checked = outputOnly;
    outputOnlyRow.append(
        outputOnlyCheck,
        element("span", "waxa-assets-toggle-text", T.outputOnlyTitle),
    );
    const outputOnlyHintEl = element("p", "waxa-assets-hint", T.outputOnlyHint);
    outputOnlyCheck.addEventListener("change", async () => {
        outputOnlyCheck.disabled = true;
        try {
            await apiJson(GENERAL_SETTINGS_URL, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ output_only: outputOnlyCheck.checked }),
            });
            say("success", T.hiddenSaved);
            if (state.results?.reload) await state.results.reload(false);
        } catch (error) {
            outputOnlyCheck.checked = !outputOnlyCheck.checked;
            say("error", error.message || String(error));
        } finally {
            outputOnlyCheck.disabled = false;
        }
    });

    const chipsRow = element("div", "waxa-assets-hiddenchips");
    const renderChips = () => {
        chipsRow.replaceChildren();
        if (!hiddenFolders.length) {
            chipsRow.append(element("span", "waxa-assets-hint", T.hiddenNone));
            return;
        }
        for (const folder of [...hiddenFolders]) {
            const chip = element("span", "waxa-assets-hiddenchip");
            chip.append(element("span", "", folder));
            const remove = element("button", "waxa-assets-hiddenchip-x", "×");
            remove.type = "button";
            remove.setAttribute("aria-label", T.hiddenRemove);
            remove.addEventListener("click", () => {
                hiddenFolders = hiddenFolders.filter((item) => item !== folder);
                renderChips();
                void browseFolder(browsePath);
            });
            chip.append(remove);
            chipsRow.append(chip);
        }
    };
    renderChips();

    const rootSelect = buildSelect(
        [
            ["output", "output"],
            ["input", "input"],
            ["temp", "temp"],
        ],
        "output",
        (value) => {
            browsePath = { root: value, path: "" };
            void browseFolder(browsePath);
        },
    );

    const crumb = element("div", "waxa-assets-crumb");
    const folderList = element("div", "waxa-assets-folderlist");
    let browsePath = { root: "output", path: "" };

    const isHidden = (path) =>
        hiddenFolders.some((item) => path === item || path.startsWith(item + "/"));

    const toggleFolder = (path) => {
        const covering = hiddenFolders.find(
            (item) => item === path || path.startsWith(item + "/"),
        );
        if (covering) {
            hiddenFolders = hiddenFolders.filter((item) => item !== covering);
        } else {
            hiddenFolders = [
                ...hiddenFolders.filter((item) => !item.startsWith(path + "/")),
                path,
            ];
        }
        renderChips();
        void browseFolder(browsePath);
    };

    const browseFolder = async (target) => {
        browsePath = target;
        crumb.replaceChildren(element("span", "waxa-assets-crumb-root", target.root));
        const parts = target.path ? target.path.split("/") : [];
        let walked = "";
        for (const part of parts) {
            walked = walked ? `${walked}/${part}` : part;
            const step = element("button", "waxa-assets-crumb-step", part);
            step.type = "button";
            const here = walked;
            step.addEventListener("click", () =>
                void browseFolder({ root: target.root, path: here }),
            );
            crumb.append(element("span", "waxa-assets-crumb-sep", "/"), step);
        }
        folderList.replaceChildren(
            element("p", "waxa-assets-hint", T.loading),
        );
        try {
            const params = new URLSearchParams({
                root: target.root,
                path: target.path,
                all: "1",
            });
            const payload = await apiJson(`/waxa/assets/folders?${params.toString()}`);
            const rows = [];
            if (target.path) {
                const up = element("button", "waxa-assets-folderrow up", "‹  ..");
                up.type = "button";
                up.addEventListener("click", () => {
                    const parent = target.path.split("/").slice(0, -1).join("/");
                    void browseFolder({ root: target.root, path: parent });
                });
                rows.push(up);
            }
            for (const folder of payload?.folders || []) {
                const row = element("div", "waxa-assets-folderrow");
                const box = element("input");
                box.type = "checkbox";
                box.checked = isHidden(folder.path);
                box.addEventListener("change", () => toggleFolder(folder.path));
                const name = element("button", "waxa-assets-foldername", folder.name);
                name.type = "button";
                name.title = folder.path;
                name.addEventListener("click", () =>
                    void browseFolder({ root: target.root, path: folder.path }),
                );
                const count = element(
                    "span",
                    "waxa-assets-foldercount",
                    folder.files ? String(folder.files) : "",
                );
                const enter = folder.has_children
                    ? element("button", "waxa-assets-folderenter", "›")
                    : element("span", "waxa-assets-folderenter", "");
                if (folder.has_children) {
                    enter.type = "button";
                    enter.addEventListener("click", () =>
                        void browseFolder({ root: target.root, path: folder.path }),
                    );
                }
                row.append(box, name, count, enter);
                rows.push(row);
            }
            if (!rows.length) rows.push(element("p", "waxa-assets-hint", T.hiddenEmpty));
            folderList.replaceChildren(...rows);
        } catch (error) {
            folderList.replaceChildren(
                element("p", "waxa-assets-hint", error.message || String(error)),
            );
        }
    };

    const pickerHead = element("div", "waxa-assets-pickerhead");
    pickerHead.append(element("span", "", T.hiddenRoot), rootSelect);

    const pickerBox = element("div", "waxa-assets-settingsgroup");
    pickerBox.append(
        element("p", "waxa-assets-hint", T.hiddenHint),
        chipsRow,
        pickerHead,
        crumb,
        folderList,
    );

    const saveHidden = element("button", "waxa-assets-button primary", T.hiddenSave);
    saveHidden.type = "button";
    saveHidden.addEventListener("click", async () => {
        saveHidden.disabled = true;
        try {
            const saved = await apiJson(GENERAL_SETTINGS_URL, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ hidden_folders: hiddenFolders }),
            });
            hiddenFolders = Array.isArray(saved?.hidden_folders)
                ? saved.hidden_folders
                : hiddenFolders;
            renderChips();
            await browseFolder(browsePath);
            say("success", T.hiddenSaved);
            // The open browser is now showing rows that may have just vanished.
            if (state.results?.reload) await state.results.reload(false);
        } catch (error) {
            say("error", error.message || String(error));
        } finally {
            saveHidden.disabled = false;
        }
    });

    generalPanel.append(
        outputOnlyRow,
        outputOnlyHintEl,
        element("h3", "waxa-assets-sectionhead", T.hiddenTitle),
        pickerBox,
        actionsRow(saveHidden),
    );
    void browseFolder(browsePath);

    // ------------------------------------------------------------- maintenance
    // Hiding duplicates is automatic; folding them into one row is a decision,
    // so it sits here as an explicit action with the count in front of it.
    const dupStatus = element("span", "waxa-assets-hint", T.dupChecking);
    const dupButton = element("button", "waxa-assets-button", T.dupMerge);
    dupButton.type = "button";
    dupButton.disabled = true;

    const renderDup = (report) => {
        const groups = Number(report?.groups) || 0;
        const records = Number(report?.records) || 0;
        if (!groups || !records) {
            dupStatus.textContent = T.dupNone;
            dupButton.disabled = true;
            return;
        }
        dupStatus.textContent = `${groups} ${T.dupGroups} · ${records} ${T.dupRecords}`;
        dupButton.disabled = false;
    };

    const loadDup = async () => {
        try {
            renderDup(await apiJson("/waxa/assets/duplicates"));
        } catch (error) {
            dupStatus.textContent = error.message || String(error);
            dupButton.disabled = true;
        }
    };

    dupButton.addEventListener("click", async () => {
        if (!window.confirm(T.dupConfirm)) return;
        dupButton.disabled = true;
        dupButton.textContent = T.dupMerging;
        try {
            const result = await apiJson("/waxa/assets/duplicates/merge", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({}),
            });
            say(
                "success",
                `${T.dupMerged} ${result?.removed ?? 0} ${T.dupRetired} ${
                    result?.contents_retired ?? 0
                } ${T.dupContents}`,
            );
            await loadDup();
            if (state.results?.reload) await state.results.reload(false);
        } catch (error) {
            say("error", error.message || String(error));
            await loadDup();
        } finally {
            dupButton.textContent = T.dupMerge;
        }
    });

    const dupBox = element("div", "waxa-assets-settingsgroup");
    dupBox.append(
        element("p", "waxa-assets-hint", T.dupHint),
        actionsRow(dupStatus, dupButton),
    );

    const scanStatus = element("span", "waxa-assets-hint", "");
    const scanButton = element("button", "waxa-assets-button", T.scanOutputBtn);
    scanButton.type = "button";
    scanButton.addEventListener("click", async () => {
        scanButton.disabled = true;
        try {
            const res = await apiJson("/waxa/assets/scan", { method: "POST" });
            say("info", res?.started ? T.scanOutputStarted : T.scanOutputRunning);
            scanStatus.textContent = res?.started ? T.scanOutputStarted : T.scanOutputRunning;
            window.setTimeout(() => {
                if (state.results?.reload) void state.results.reload(false);
            }, 3000);
        } catch (error) {
            say("error", error.message || String(error));
        } finally {
            scanButton.disabled = false;
        }
    });
    const scanBox = element("div", "waxa-assets-settingsgroup");
    scanBox.append(
        element("p", "waxa-assets-hint", T.scanOutputHint),
        actionsRow(scanStatus, scanButton),
    );

    generalPanel.append(
        element("h3", "waxa-assets-sectionhead", T.scanOutputTitle),
        scanBox,
        element("h3", "waxa-assets-sectionhead", T.dupTitle),
        dupBox,
    );
    void loadDup();

    // ----------------------------------------------------------- batch grouping
    const batchStatus = element("span", "waxa-assets-hint", T.batchChecking);
    const batchButton = element("button", "waxa-assets-button", T.batchAction);
    batchButton.type = "button";
    batchButton.disabled = true;

    const autoRow = element("label", "waxa-assets-checkrow");
    const autoCheck = element("input");
    autoCheck.type = "checkbox";
    autoCheck.checked = autoBatchEnabled();
    autoRow.append(autoCheck, element("span", null, T.batchAuto));
    autoCheck.addEventListener("change", () => {
        try {
            window.localStorage.setItem(AUTO_BATCH_KEY, autoCheck.checked ? "1" : "0");
        } catch {
            // Storage disabled: the setting holds until reload.
        }
        say("info", autoCheck.checked ? T.batchAutoOn : T.batchAutoOff);
    });

    let batchReport = null;
    const renderBatch = (report) => {
        batchReport = report;
        const open = Number(report?.open_groups) || 0;
        const assets = (report?.groups || [])
            .filter((group) => group.open)
            .reduce((total, group) => total + (group.items || []).length, 0);
        if (!open) {
            batchStatus.textContent = T.batchNone;
            batchButton.disabled = true;
            return;
        }
        batchStatus.textContent = `${open} · ${assets}`;
        batchButton.disabled = false;
    };
    const loadBatches = async () => {
        try {
            renderBatch(await apiJson("/waxa/assets/batches?min=2"));
        } catch (error) {
            batchStatus.textContent = error.message || String(error);
            batchButton.disabled = true;
        }
    };

    batchButton.addEventListener("click", async () => {
        const open = Number(batchReport?.open_groups) || 0;
        const assets = (batchReport?.groups || [])
            .filter((group) => group.open)
            .reduce((total, group) => total + (group.items || []).length, 0);
        if (!open) return;
        if (
            !window.confirm(
                T.batchConfirm.replace("{g}", String(open)).replace("{n}", String(assets)),
            )
        ) {
            return;
        }
        batchButton.disabled = true;
        batchButton.textContent = T.batchBusy;
        try {
            const result = await groupBatches({});
            say(
                "success",
                T.batchDone
                    .replace("{g}", String(result.groups))
                    .replace("{n}", String(result.written)),
            );
            await loadBatches();
            if (state.results?.reload) await state.results.reload(false);
        } catch (error) {
            say("error", error.message || String(error));
            await loadBatches();
        } finally {
            batchButton.textContent = T.batchAction;
        }
    });

    const batchBox = element("div", "waxa-assets-settingsgroup");
    batchBox.append(
        element("p", "waxa-assets-hint", T.batchHint),
        actionsRow(batchStatus, batchButton),
        autoRow,
    );

    generalPanel.append(
        element("h3", "waxa-assets-sectionhead", T.batchTitle),
        batchBox,
    );
    void loadBatches();

    // ----------------------------------------------------------- organize
    const orgOpenBtn = element("button", "waxa-assets-button", T.organize);
    orgOpenBtn.type = "button";
    orgOpenBtn.addEventListener("click", () => void openOrganizeDialog());
    const orgBox = element("div", "waxa-assets-settingsgroup");
    orgBox.append(actionsRow(element("span", "waxa-assets-hint", T.organizeTitle), orgOpenBtn));
    generalPanel.append(
        element("h3", "waxa-assets-sectionhead", T.organize),
        orgBox,
    );

    // ------------------------------------------------------------- publish tab
    const publishPanel = element("div", "waxa-assets-settingspanel");
    publishPanel.hidden = true;

    let civitaiSettings = null;
    try {
        civitaiSettings = await apiJson("/waxa/civitai/settings");
    } catch {
        civitaiSettings = null;
    }
    const civitaiKey = element("input", "waxa-assets-input");
    civitaiKey.type = "password";
    civitaiKey.autocomplete = "off";
    civitaiKey.spellcheck = false;
    civitaiKey.value = "";
    civitaiKey.placeholder =
        civitaiSettings?.key_hint || civitaiSettings?.has_env_key
            ? T.civitaiKeySaved
            : T.civitaiKeyPlaceholder;

    const civitaiHint = element("p", "waxa-assets-hint", T.civitaiKeyHint);
    const civitaiLink = element("a", "waxa-civitai-link", ` ${T.civitaiKeyLink}`);
    civitaiLink.href = "https://civitai.com/user/account";
    civitaiLink.target = "_blank";
    civitaiLink.rel = "noreferrer";
    civitaiHint.append(civitaiLink);

    /** Save the typed token (if any), then ask Civitai whether it works. */
    const testCivitai = async () => {
        const typed = civitaiKey.value.trim();
        if (typed) {
            try {
                await apiJson("/waxa/civitai/settings", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ api_key: typed }),
                });
                civitaiKey.value = "";
                civitaiKey.placeholder = T.civitaiKeySaved;
            } catch (error) {
                say("error", error.message || String(error));
                return false;
            }
        }
        say("info", T.civitaiTesting);
        try {
            const result = await apiJson("/waxa/civitai/whoami", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({}),
            });
            if (result && result.verified === false) {
                say("error", `${T.civitaiFail} · ${result.warning || ""}`);
                return false;
            }
            const who = result?.username ? ` · ${result.username}` : "";
            say("success", `${T.civitaiOk}${who}`);
            return true;
        } catch (error) {
            say("error", `${T.civitaiFail} · ${error.message || String(error)}`);
            return false;
        }
    };

    const civitaiTest = element("button", "waxa-assets-button", T.civitaiTest);
    civitaiTest.type = "button";
    civitaiTest.addEventListener("click", async () => {
        civitaiTest.disabled = true;
        await testCivitai();
        civitaiTest.disabled = false;
    });

    const civitaiBox = disclosure(
        civitaiSettings?.has_key || civitaiSettings?.key_hint ? T.credsSaved : T.credsMissing,
        T.credsHint,
        () => [
            editorField(T.civitaiKey, civitaiKey),
            civitaiHint,
            actionsRow(civitaiTest),
        ],
    );

    const urlInput = element("input", "waxa-assets-input");
    urlInput.value = current.piclist.url;
    urlInput.placeholder = PICLIST_DEFAULT_URL;
    const keyInput = element("input", "waxa-assets-input");
    keyInput.type = "password";
    keyInput.value = "";
    keyInput.placeholder = current.piclist.key_masked || T.piclistKey;
    const picbedInput = element("input", "waxa-assets-input");
    picbedInput.value = current.piclist.picbed;
    picbedInput.placeholder = T.piclistPicbed;
    const configInput = element("input", "waxa-assets-input");
    configInput.value = current.piclist.config_name;
    configInput.placeholder = T.piclistConfig;

    const savePiclist = async () => {
        await patch({
            piclist: {
                url: urlInput.value.trim(),
                key: keyInput.value.trim(),
                picbed: picbedInput.value.trim(),
                config_name: configInput.value.trim(),
            },
        });
        keyInput.value = "";
    };

    const testPiclist = async () => {
        say("info", T.piclistTesting);
        try {
            await savePiclist();
            const result = await apiJson("/waxa/publish/piclist/heartbeat", {
                method: "POST",
            });
            if (!result?.ok) {
                say("error", `${T.piclistFail} · ${result?.message || ""}`);
                return false;
            }
            say("success", `${T.piclistOk} · ${result.url || urlInput.value}`);
            return true;
        } catch (error) {
            say("error", error.message || String(error));
            return false;
        }
    };

    const piclistTest = element("button", "waxa-assets-button", T.piclistTest);
    piclistTest.type = "button";
    piclistTest.addEventListener("click", async () => {
        piclistTest.disabled = true;
        await testPiclist();
        piclistTest.disabled = false;
    });
    const piclistSave = element("button", "waxa-assets-button", T.save);
    piclistSave.type = "button";
    piclistSave.addEventListener("click", async () => {
        try {
            await savePiclist();
            say("success", T.piclistSaved);
        } catch (error) {
            say("error", error.message || String(error));
        }
    });

    const piclistBox = disclosure(
        current.piclist.key_masked ? T.credsSaved : T.credsMissing,
        T.credsHint,
        () => [
            editorField(T.piclistUrl, urlInput),
            editorField(T.piclistKey, keyInput),
            editorField(T.piclistPicbed, picbedInput),
            editorField(T.piclistConfig, configInput),
            actionsRow(piclistTest, piclistSave),
        ],
    );

    // Turning a target on runs its connection test first: an entry that fails
    // on click is worse than no entry.
    const enableTarget = async (box, test, enablePayload) => {
        if (!box.checked) {
            await patch(enablePayload(false)).catch((error) =>
                say("error", error.message || String(error)),
            );
            return;
        }
        box.checked = false;
        const ok = await test();
        if (!ok) {
            say("error", T.enableNeedsTest);
            return;
        }
        box.checked = true;
        try {
            await patch(enablePayload(true));
            say("success", T.piclistSaved);
        } catch (error) {
            box.checked = false;
            say("error", error.message || String(error));
        }
    };

    const civitaiSwitch = switchRow(
        T.settingsCivitai,
        T.settingsCivitaiHint,
        civitaiEnabled(),
        (checked, box) =>
            void enableTarget(box, testCivitai, (enabled) => ({
                civitai: { enabled },
            })),
    );
    const piclistSwitch = switchRow(
        T.settingsPiclist,
        T.settingsPiclistHint,
        current.piclist.enabled,
        (checked, box) =>
            void enableTarget(box, testPiclist, (enabled) => ({
                piclist: { enabled },
            })),
    );

    publishPanel.append(
        element("h3", "waxa-assets-sectionhead", T.tabPublish),
        civitaiSwitch,
        civitaiBox,
        piclistSwitch,
        piclistBox,
    );

    // ------------------------------------------------------------------- shell
    const showTab = (publish) => {
        generalPanel.hidden = publish;
        publishPanel.hidden = !publish;
        generalTab.classList.toggle("is-active", !publish);
        publishTab.classList.toggle("is-active", publish);
        body.scrollTop = 0;
    };
    generalTab.addEventListener("click", () => showTab(false));
    publishTab.addEventListener("click", () => showTab(true));

    const done = element("button", "waxa-assets-button", T.close);
    done.type = "button";
    done.addEventListener("click", closeTagDialog);
    footer.append(done);

    body.append(generalPanel, publishPanel);
    modal.append(header, tabs, body, status, footer);
    backdrop.append(modal);
    backdrop.addEventListener("click", (event) => {
        if (event.target === backdrop) closeTagDialog();
    });
    document.body.append(backdrop);
    state.tagDialog = { backdrop };
}

// The Civitai dialog points here instead of carrying its own token field.
document.addEventListener("waxa:open-settings", () => {
    void openSettingsDialog();
});


/**
 * Title / description / tags in one dialog. The two text fields live in the
 * asset's user metadata (``waxa_title`` / ``waxa_description``); tags stay in
 * ComfyUI's own tag system so its filter keeps working.
 */
async function openTagEditor(assetId) {
    if (!assetId) return;
    const asset = await loadAsset(assetId);
    if (!asset) {
        toast("warning", T.disabledTitle, T.disabled);
        return;
    }
    closeTagDialog();

    // Elevated: this dialog is reachable from the lightbox (z-index 100001).
    const backdrop = element("div", "waxa-assets-backdrop waxa-assets-elevated");
    const modal = element("div", "waxa-assets-modal waxa-assets-small");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");

    const header = element("header", "waxa-assets-header");
    const heading = element("div", "waxa-assets-heading");
    heading.append(
        element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
        element("h2", "", T.editorTitle),
        element("p", "waxa-assets-subtitle", asset.name || asset.display_name || ""),
    );
    const close = element("button", "waxa-assets-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", T.close);
    close.addEventListener("click", closeTagDialog);
    header.append(heading, close);

    const body = element("div", "waxa-assets-body");
    const original = assetTags(asset);

    const titleInput = element("input", "waxa-assets-input");
    titleInput.value = metaText(asset, TITLE_META);
    titleInput.maxLength = 100;
    titleInput.placeholder = T.fieldTitle;
    const descInput = element("textarea", "waxa-assets-textarea");
    descInput.rows = 4;
    descInput.value = metaText(asset, DESCRIPTION_META);
    descInput.placeholder = T.fieldDescription;
    const textarea = element("textarea", "waxa-assets-textarea");
    textarea.rows = 3;
    textarea.value = original.join(", ");
    textarea.placeholder = T.tagPlaceholder;

    body.append(
        editorField(T.fieldTitle, titleInput),
        editorField(T.fieldDescription, descInput),
        editorField(T.fieldTags, textarea, T.tagHint),
        element("p", "waxa-assets-hint", T.editorHint),
    );

    const status = element("div", "waxa-assets-status");
    status.hidden = true;
    body.append(status);

    const footer = element("footer", "waxa-assets-footer");
    const cancel = element("button", "waxa-assets-button", T.cancel);
    cancel.type = "button";
    cancel.addEventListener("click", closeTagDialog);
    const save = element("button", "waxa-assets-button primary", T.save);
    save.type = "button";
    footer.append(cancel, save);

    modal.append(header, body, footer);
    backdrop.append(modal);
    document.body.append(backdrop);
    state.tagDialog = { backdrop, modal };

    const onKeyDown = (event) => {
        if (event.key === "Escape") {
            event.stopPropagation();
            closeTagDialog();
        }
    };
    modal.addEventListener("keydown", onKeyDown);
    backdrop.addEventListener("click", (event) => {
        if (event.target === backdrop) closeTagDialog();
    });

    save.addEventListener("click", async () => {
        if (save.disabled) return;
        save.disabled = true;
        save.textContent = T.loading;
        status.hidden = true;
        const next = parseTags(textarea.value);
        const added = next.filter((tag) => !original.includes(tag));
        const removed = original.filter((tag) => !next.includes(tag));
        try {
            const metadata = { ...(asset.user_metadata || {}) };
            const title = titleInput.value.trim();
            const description = descInput.value.trim();
            if (title) metadata[TITLE_META] = title;
            else delete metadata[TITLE_META];
            if (description) metadata[DESCRIPTION_META] = description;
            else delete metadata[DESCRIPTION_META];
            await apiJson(`/assets/${encodeURIComponent(assetId)}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ user_metadata: metadata }),
            });

            if (added.length) {
                await apiJson(`/assets/${encodeURIComponent(assetId)}/tags`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ tags: added }),
                });
            }
            let protectedTags = [];
            if (removed.length) {
                const result = await apiJson(
                    `/assets/${encodeURIComponent(assetId)}/tags`,
                    {
                        method: "DELETE",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ tags: removed }),
                    },
                );
                protectedTags = result?.protected || [];
            }
            await loadAsset(assetId, true);
            closeTagDialog();
            if (state.results) await state.results.reload();
            // The lightbox panel shows the same three fields; repaint it so the
            // edit is visible without closing and reopening the photo.
            if (state.lightboxRefresh) state.lightboxRefresh();
            if (protectedTags.length) {
                toast(
                    "warning",
                    T.protectedTitle,
                    protectedTags.join(", "),
                );
            } else {
                toast("success", T.tagSaved, "");
            }
        } catch (error) {
            status.hidden = false;
            status.dataset.kind = "error";
            status.textContent = error.message || String(error);
            save.disabled = false;
            save.textContent = T.save;
        }
    });
}

function closeResults() {
    if (!state.results) return;
    state.results.cleanup?.();
    state.results.backdrop.remove();
    state.results = null;
    closeLightbox();
    closeCardMenu();
}

const SORT_CHOICES = [
    ["generated:desc", () => T.sortGeneratedDesc],
    ["generated:asc", () => T.sortGeneratedAsc],
    ["created:desc", () => T.sortCreated],
    ["name:asc", () => T.sortNameAsc],
    ["name:desc", () => T.sortNameDesc],
    ["size:desc", () => T.sortSize],
    ["rating:desc", () => T.sortRatingDesc],
    ["rating:asc", () => T.sortRatingAsc],
];

const SOURCE_CHOICES = [
    ["media", () => T.sourceMedia],
    ["output", () => T.sourceOutput],
    ["input", () => T.sourceInput],
    ["temp", () => T.sourceTemp],
    ["all", () => T.sourceAll],
];

const RATING_CHOICES = [
    ["all", () => T.all],
    ["5", "★5"],
    ["4", "★4"],
    ["3", "★3"],
    ["2", "★2"],
    ["1", "★1"],
    ["none", () => T.unrated],
];

const TYPE_CHOICES = [
    ["all", () => T.typeAll],
    ["image", () => T.typeImage],
    ["video", () => T.typeVideo],
    ["audio", () => T.typeAudio],
];

const ASSET_CATEGORY_CHOICES = [
    ["all", "全部分类"],
    ["character", "角色"],
    ["prop", "物品"],
    ["scene", "场景"],
    ["storyboard_ref", "分镜参考"],
    ["style_ref", "风格参考"],
    ["poster", "海报"],
    ["none", "未分类"],
];

const ASSET_CATEGORY_LABELS = {
    character: "角色",
    prop: "物品",
    scene: "场景",
    storyboard_ref: "分镜参考",
    style_ref: "风格参考",
    poster: "海报",
    voice_ref: "音色参考",
    dialogue: "台词",
    bgm: "BGM",
    sfx: "音效",
};

const CONTENT_RATING_CHOICES = [
    ["all", "全部"],
    ["pg", "PG 全年龄"],
    ["r", "R 性暗示"],
    ["x", "X 裸露"],
    ["xxx", "XXX 露骨"],
    ["none", "未分级"],
];

const CONTENT_RATING_LABELS = {
    pg: "PG",
    r: "R",
    x: "X",
    xxx: "XXX",
};

const WAXA_PAGE_SIZE_KEY = "waxa_page_size";
function getPageSize() {
    try {
        const n = Number(window.localStorage.getItem(WAXA_PAGE_SIZE_KEY));
        if (n === 50 || n === 100 || n === 200) return n;
    } catch {}
    return 100;
}

function formatTime(ns) {
    const ms = Number(ns) / 1e6;
    if (!Number.isFinite(ms) || ms <= 0) return T.unknownTime;
    const date = new Date(ms);
    if (Number.isNaN(date.getTime()) || date.getFullYear() < 2000) {
        return T.unknownTime;
    }
    const pad = (value) => String(value).padStart(2, "0");
    return (
        `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
        `${pad(date.getHours())}:${pad(date.getMinutes())}`
    );
}

// Last-used filter state, persisted across sessions: the query fields plus the
// page you were on. The folder tree's expansion state is not stored.
const FILTER_STORAGE_KEY = "waxa-assets-filters-v1";

function loadSavedFilters() {
    try {
        const raw = localStorage.getItem(FILTER_STORAGE_KEY);
        return raw ? JSON.parse(raw) : {};
    } catch {
        return {};
    }
}

function saveSavedFilters(filters) {
    try {
        localStorage.setItem(FILTER_STORAGE_KEY, JSON.stringify(filters));
    } catch {
        // Private mode / quota: filtering still works for the session.
    }
}

function buildSelect(choices, value, onChange, prefix = "") {
    const select = element("select", "waxa-assets-select");
    for (const [optionValue, label] of choices) {
        const option = element(
            "option",
            "",
            `${prefix}${typeof label === "function" ? label() : label}`,
        );
        option.value = optionValue;
        select.append(option);
    }
    select.value = value;
    const syncTitle = () => {
        const selected = select.options[select.selectedIndex];
        if (selected) select.title = selected.textContent.trim();
    };
    syncTitle();
    select.addEventListener("change", () => {
        syncTitle();
        onChange(select.value);
    });
    return select;
}

function checkboxRow(label, checked, onChange) {
    const row = element("label", "waxa-assets-checkrow");
    const input = element("input");
    input.type = "checkbox";
    input.checked = Boolean(checked);
    input.addEventListener("change", () => onChange(input.checked));
    row.append(input, element("span", "", label));
    return row;
}

async function buildWorkflowIndex(statusEl, done) {
    try {
        await apiJson("/waxa/assets/index", { method: "POST" });
    } catch (error) {
        // 409 means another build is already running; polling covers both cases.
        console.info("[waxa-assets] index start:", error.message);
    }
    const paint = (status) => {
        if (!status || !statusEl.isConnected) return;
        statusEl.textContent = T.indexProgress
            .replace("{done}", String(status.scanned || 0))
            .replace("{total}", String(status.total || "?"));
    };
    paint(await apiJson("/waxa/assets/index/status").catch(() => null));
    let ticks = 0;
    const timer = window.setInterval(async () => {
        ticks += 1;
        if (!statusEl.isConnected || ticks > 900) {
            window.clearInterval(timer);
            return;
        }
        const status = await apiJson("/waxa/assets/index/status").catch(() => null);
        if (!status) return;
        if (status.state === "running") {
            paint(status);
            return;
        }
        window.clearInterval(timer);
        if (status.state === "done") {
            toast(
                "success",
                T.indexDone.replace("{n}", String(status.has_workflow)),
                "",
            );
            done();
        } else if (status.state === "error") {
            toast("error", T.indexFailed.replace("{msg}", status.error || ""), "");
        }
    }, 2000);
}

async function copyName(asset) {
    const name = asset.name || asset.id;
    try {
        await navigator.clipboard.writeText(name);
        toast("success", T.copied, name);
    } catch {
        window.prompt(T.copy, name);
    }
}

async function copyPrompt(asset) {
    const meta = await loadAssetMeta(asset.id);
    const text = meta?.prompt || "";
    if (!text) {
        toast("warning", T.menuCopyPrompt, T.copyPromptEmpty);
        return;
    }
    try {
        await navigator.clipboard.writeText(text);
        toast("success", T.copied, `${text.slice(0, 80)}${text.length > 80 ? "…" : ""}`);
    } catch {
        window.prompt(T.menuCopyPrompt, text);
    }
}

async function exportWorkflow(asset) {
    const meta = await loadAssetMeta(asset.id);
    if (!meta?.workflow) {
        toast("warning", T.menuExportWorkflow, T.exportEmpty);
        return;
    }
    let text = meta.workflow;
    try {
        text = JSON.stringify(JSON.parse(text), null, 2);
    } catch {
        // Keep the raw chunk; it is still a valid workflow for ComfyUI.
    }
    const blob = new Blob([text], { type: "application/json" });
    const link = element("a");
    link.href = URL.createObjectURL(blob);
    link.download = `${String(asset.name || "workflow").replace(/\.[^.]+$/, "")}.json`;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    toast("success", T.menuExportWorkflow, link.download);
}

/**
 * What the Civitai module needs from one asset. Title, description and tags
 * come from the manager's own fields whenever they are filled in, so a post
 * rarely has to be typed twice.
 */
function publishDescriptor(asset) {
    const fallbackTitle = String(asset?.name || "").replace(/\.[^.]+$/, "");
    const metadata = asset?.user_metadata || {};
    const sysTags = new Set(["input", "output", "temp", "models", "missing", "preview"]);
    return {
        filename: asset?.filename,
        type: asset?.source,
        subfolder: asset?.subfolder || "",
        title: String(metadata[TITLE_META] || "").trim() || fallbackTitle,
        description: String(metadata[DESCRIPTION_META] || "").trim(),
        // System tags exist only inside ComfyUI; posting them as Civitai tags
        // would just add noise.
        tags: assetTags(asset).filter((tag) => !sysTags.has(tag.toLowerCase())),
        // Only still images make sense here: the dialog renders an <img>.
        previewUrl: asset?.kind === "image" ? previewUrl(asset) : "",
    };
}

/**
 * Civitai takes one asset per post, so a multi-selection publishes the first
 * still and says so instead of quietly dropping the rest.
 */
async function publishSelectionToCivitai(current) {
    const civitai = window.waxaCivitai;
    if (!civitai) {
        toast("warning", T.publishCivitai, T.publishCivitaiOff);
        return;
    }
    const picked = selectedAssets(current).filter(
        (asset) =>
            asset.kind === "image" &&
            ["output", "input", "temp"].includes(asset.source),
    );
    if (!picked.length) {
        const hasVideo = selectedAssets(current).some(
            (asset) => asset.kind === "video",
        );
        toast(
            "warning",
            T.publishCivitai,
            hasVideo ? T.publishVideoUnsupported : T.publishNoImage,
        );
        return;
    }
    civitai.open(publishDescriptor(picked[0]));
    if (picked.length > 1) toast("info", T.publishCivitai, T.publishOneAtATime);
}

/**
 * A workflow replaces whatever graph is on the canvas, so a multi-selection
 * sends the first still or clip and says the rest were left alone — the same
 * one-at-a-time honesty as CivitAI publishing.
 *
 * Deliberately not filtered on `has_workflow`: that flag only says the search
 * index has looked at the file yet, and on a library that was never indexed it
 * is false for everything, real workflows included. Loading one whose file
 * truly has none fails on its own and says why.
 */
async function sendSelectionWorkflow(current) {
    const picked = selectedAssets(current).filter(
        (asset) => asset.kind === "image" || asset.kind === "video",
    );
    if (!picked.length) {
        toast("warning", T.menuLoadWorkflow, T.workflowNoneSelected);
        return;
    }
    if (picked.length > 1) {
        toast("info", T.menuLoadWorkflow, T.workflowOneAtATime);
    }
    await openAssetWorkflow(picked[0]);
}

async function deleteAsset(asset, current, deleteFile = false, options = {}) {
    if (!window.confirm(deleteFile ? T.deleteFileConfirm : T.deleteConfirm)) return false;
    try {
        const result = await apiJson("/waxa/assets/delete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: asset.id, delete_file: deleteFile }),
        });
        state.meta.delete(asset.id);
        state.cache.delete(asset.id);
        if (deleteFile && !result.file_removed) {
            if (result.reason === "content_shared") {
                toast("warning", T.deleteDone, T.deleteFileShared);
            } else if (result.reason) {
                toast(
                    "warning",
                    T.deleteDone,
                    T.deleteFileFailed.replace("{reason}", String(result.reason)),
                );
            } else {
                toast("success", T.deleteDone, asset.name || "");
            }
        } else {
            toast("success", deleteFile ? T.deleteDone : T.archived, asset.name || "");
        }
        if (options.closeLightbox) closeLightbox();
        // Stay on the page being browsed. Deleting from page 5 must not throw
        // the user back to page 1; if the page emptied out, fetchPage walks back
        // to the last real page on its own.
        void current?.reload?.(options.reset === true);
        return true;
    } catch (error) {
        toast("error", T.menuDelete, error.message || String(error));
        return false;
    }
}

// ----------------------------------------------------------------------- batch

const {
    batchRate,
    batchTag,
    batchDelete,
    batchArchive,
    batchWipe,
    batchMove,
    batchDownload,
} = createBatchActions({ apiJson, T, toast, state, parseTags, paintSelection });

/**
 * Folder picker for the batch move. Deliberately a plain drill-down over the
 * existing folder tree rather than a free-text path: a typo there would scatter
 * files, and a thumb on a phone cannot type a path anyway.
 */
/**
 * Folder picker for a move. `ids` overrides the batch selection so the detail
 * view can move the one asset on screen without touching what is ticked in the
 * grid; `after` runs on success (the detail view closes itself with it).
 */
async function openMoveDialog(current, ids = null, after = null) {
    const moving = ids ? [...ids] : [...current.selected];
    if (!moving.length) return;
    closeMoveDialog();

    const backdrop = element("div", "waxa-assets-backdrop waxa-assets-elevated");
    const modal = element("div", "waxa-assets-modal waxa-assets-small");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");

    const header = element("header", "waxa-assets-header");
    const heading = element("div", "waxa-assets-heading");
    heading.append(
        element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
        element("h2", "", T.batchMoveTitle),
        element(
            "p",
            "waxa-assets-subtitle",
            T.batchMoveSubtitle.replace("{n}", String(moving.length)),
        ),
    );
    const closeButton = element("button", "waxa-assets-close", "×");
    closeButton.type = "button";
    closeButton.setAttribute("aria-label", T.close);
    closeButton.addEventListener("click", closeMoveDialog);
    header.append(heading, closeButton);

    const body = element("div", "waxa-assets-body");
    const crumbs = element("div", "waxa-assets-move-path", "");
    const list = element("div", "waxa-assets-move-list");
    const status = element("div", "waxa-assets-status");
    status.hidden = true;
    body.append(
        element("p", "waxa-assets-move-label", T.batchMoveFolder),
        crumbs,
        list,
        element("p", "waxa-assets-hint", T.batchMoveHint),
        status,
    );

    const footer = element("footer", "waxa-assets-footer");
    const cancel = element("button", "waxa-assets-button", T.cancel);
    cancel.type = "button";
    cancel.addEventListener("click", closeMoveDialog);
    const confirm = element("button", "waxa-assets-button primary", T.batchMove);
    confirm.type = "button";
    confirm.textContent = T.moveHere || T.batchMove;
    footer.append(cancel, confirm);

    modal.append(header, body, footer);
    backdrop.append(modal);
    document.body.append(backdrop);
    state.moveDialog = { backdrop, modal };

    let rel = "";
    const render = async () => {
        crumbs.textContent = "/" + (rel || "");
        crumbs.title = rel;
        confirm.disabled = false;
        let data = { folders: [] };
        try {
            data = await apiJson(
                `/waxa/assets/folders?root=output&path=${encodeURIComponent(rel)}`,
            );
        } catch {
            data = { folders: [] };
        }
        list.replaceChildren();
        if (rel) {
            const up = element("button", "waxa-assets-chip", "‹ " + T.parentFolder);
            up.type = "button";
            up.addEventListener("click", () => {
                rel = rel.rpartition("/")[0];
                void render();
            });
            list.append(up);
        }
        const folders = Array.isArray(data.folders) ? data.folders : [];
        for (const folder of folders) {
            const chip = element("button", "waxa-assets-chip", folder.name);
            chip.type = "button";
            chip.title = folder.path || folder.name;
            chip.addEventListener("click", () => {
                rel = folder.path || folder.name;
                void render();
            });
            list.append(chip);
        }
        if (!folders.length) {
            list.append(element("p", "waxa-assets-move-empty", T.moveNoFolders));
        }
    };

    confirm.addEventListener("click", async () => {
        if (confirm.disabled) return;
        confirm.disabled = true;
        status.hidden = true;
        try {
            await batchMove(current, rel, moving);
            closeMoveDialog();
            if (after) after();
        } catch (error) {
            status.hidden = false;
            status.dataset.kind = "error";
            status.textContent = error.message || String(error);
            confirm.disabled = false;
        }
    });
    modal.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
            event.stopPropagation();
            closeMoveDialog();
        }
    });
    backdrop.addEventListener("click", (event) => {
        if (event.target === backdrop) closeMoveDialog();
    });
    await render();
}

function closeMoveDialog() {
    if (!state.moveDialog) return;
    state.moveDialog.backdrop.remove();
    state.moveDialog = null;
}

function closeProjectDialog() {
    if (!state.projectDialog) return;
    state.projectDialog.backdrop.remove();
    state.projectDialog = null;
}

/**
 * Put the selection on a project's storyboard.
 *
 * A clip is a window on a video, so only video assets make sense here — the
 * dialog says so instead of failing after the click. The scene list comes from
 * the project itself; picking nothing means "a new scene at the end", which is
 * what you want the first time and never again.
 *
 * `ids` lets a caller name its own assets instead of the grid's ticked tiles,
 * which is what the detail view needs: it has exactly one asset on screen and
 * no selection behind it. `after` runs once the clip is really added, so that
 * caller can close itself the way it does for the folder picker.
 */
async function openProjectDialog(current, ids = null, after = null) {
    const chosen = ids ? ids.map((id) => ({ id })) : selectedAssets(current);
    if (!chosen.length) {
        toast("info", T.projectTitle, T.emptySelection || "请先选择至少一个资产");
        return;
    }
    let list = [];
    try {
        const payload = await apiJson("/waxa/projects/list");
        // Most recently touched first: that is nearly always the one you mean.
        list = (payload?.projects || []).slice().sort((a, b) =>
            String(b.updated_at || "").localeCompare(String(a.updated_at || "")),
        );
    } catch (error) {
        toast("error", T.projectTitle, error.message || String(error));
        return;
    }
    if (!list.length) {
        toast("info", T.projectTitle, T.projectEmpty);
        return;
    }

    const backdrop = element("div", "waxa-assets-backdrop waxa-assets-elevated");
    const modal = element("div", "waxa-assets-modal waxa-assets-small");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    // Registered so the detail view knows an overlay is on top of it and keeps
    // its single-letter keys to itself while this one is open.
    state.projectDialog = { backdrop };

    const header = element("header", "waxa-assets-header");
    const heading = element("div", "waxa-assets-heading");
    heading.append(
        element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
        element("h2", "", T.projectTitle),
        element(
            "p",
            "waxa-assets-subtitle",
            T.projectSubtitle.replace("{n}", String(chosen.length)),
        ),
    );
    const closeButton = element("button", "waxa-assets-close", "×");
    closeButton.type = "button";
    closeButton.setAttribute("aria-label", T.close);

    const body = element("div", "waxa-assets-body");
    const projectSelect = element("select", "waxa-assets-select");
    projectSelect.dataset.role = "waxa-project";
    for (const item of list) {
        const option = element("option", null, item.name || T.untitledProject || T.projectTitle);
        option.value = item.id;
        projectSelect.append(option);
    }
    const targetSelect = element("select", "waxa-assets-select");
    for (const [val, lbl] of [
        ["shot", "分镜时间轴"],
        ["character", "项目资产 · 角色"],
        ["scene", "项目资产 · 场景"],
        ["prop", "项目资产 · 物品"],
        ["poster", "项目资产 · 海报"],
        ["storyboard_ref", "项目资产 · 分镜参考"],
        ["style_ref", "项目资产 · 风格参考"],
        ["bgm", "项目资产 · 音乐·BGM"],
        ["sfx", "项目资产 · 音效"],
        ["dialogue", "项目资产 · 台词"],
        ["voice_ref", "项目资产 · 音色参考"],
    ]) {
        const opt = element("option", null, lbl);
        opt.value = val;
        targetSelect.append(opt);
    }
    const episodeLabel = element("p", "waxa-assets-move-label", T.projectEpisode);
    const episodeSelect = element("select", "waxa-assets-select");
    episodeSelect.dataset.role = "waxa-episode";
    const destinationLabel = element("p", "waxa-assets-move-label", T.projectTarget);
    const destinationSelect = element("select", "waxa-assets-select");
    destinationSelect.dataset.role = "waxa-destination";
    const syncTargetVis = () => {
        const isShot = targetSelect.value === "shot";
        episodeLabel.hidden = !isShot;
        episodeSelect.hidden = !isShot;
        destinationLabel.textContent = isShot ? T.projectTarget : T.projectAssetScope;
        destinationLabel.hidden = false;
        destinationSelect.hidden = false;
    };
    episodeSelect.addEventListener("change", () => renderDestinationOptions());
    targetSelect.addEventListener("change", () => {
        syncTargetVis();
        renderDestinationOptions();
    });
    const status = element("div", "waxa-assets-status");
    status.hidden = true;
    body.append(
        element("p", "waxa-assets-move-label", T.projectPick),
        projectSelect,
        element("p", "waxa-assets-move-label", T.projectImportPosition),
        targetSelect,
        episodeLabel,
        episodeSelect,
        destinationLabel,
        destinationSelect,
        status,
    );
    syncTargetVis();

    const footer = element("footer", "waxa-assets-footer");
    const cancel = element("button", "waxa-assets-button", T.cancel);
    cancel.type = "button";
    const confirm = element("button", "waxa-assets-button primary", T.projectAddButton);
    confirm.type = "button";
    footer.append(cancel, confirm);

    const dismiss = () => {
        document.removeEventListener("keydown", onEscape, true);
        if (state.projectDialog?.backdrop === backdrop) state.projectDialog = null;
        backdrop.remove();
    };
    const onEscape = (event) => {
        if (event.key !== "Escape") return;
        if (state.projectDialog?.backdrop !== backdrop) return;
        event.preventDefault();
        event.stopPropagation();
        dismiss();
    };
    document.addEventListener("keydown", onEscape, true);
    header.append(heading, closeButton);
    closeButton.addEventListener("click", dismiss);
    cancel.addEventListener("click", dismiss);
    backdrop.addEventListener("click", (event) => {
        if (event.target === backdrop) dismiss();
    });

    let projectTree = { episodes: [], shots: [] };
    const episodeDisplayName = (episode, index) =>
        [episode.code, episode.title || episode.name]
            .filter(Boolean)
            .join(" ") || `${T.projectEpisode || "EP"} ${index + 1}`;
    const sceneNumber = (scene) => {
        const match = String(scene || "").match(/(\d+)/);
        return match ? Number(match[1]) || 0 : 0;
    };

    const fillEpisodeOptions = () => {
        episodeSelect.replaceChildren();
        const episodes = projectTree.episodes || [];
        if (!episodes.length) {
            const option = element("option", null, T.projectDefaultEpisode);
            option.value = "";
            episodeSelect.append(option);
            return;
        }
        for (const [index, episode] of episodes.entries()) {
            const option = element("option", null, episodeDisplayName(episode, index));
            option.value = episode.id;
            episodeSelect.append(option);
        }
    };

    const renderDestinationOptions = () => {
        const isShot = targetSelect.value === "shot";
        destinationSelect.replaceChildren();

        if (!isShot) {
            const publicOption = element("option", null, T.projectPublicScope);
            publicOption.value = "";
            destinationSelect.append(publicOption);
            for (const [index, episode] of (projectTree.episodes || []).entries()) {
                const option = element(
                    "option",
                    null,
                    T.projectEpisodeScope.replace("{name}", episodeDisplayName(episode, index)),
                );
                option.value = episode.id;
                destinationSelect.append(option);
            }
            return;
        }

        const episodeId = episodeSelect.value || "";
        const episodeShots = (projectTree.shots || []).filter((shot) =>
            (!episodeId || shot.episode_id === episodeId)
            && shot.lifecycle !== "archived"
            && (shot.act || "第一幕") !== "已归档",
        );

        // The timeline derives ACT/SCN groups from shot rows. For the
        // "new scene" choice, advance the scene number inside the last act.
        const endValue = { episode_id: episodeId };
        const lastShot = episodeShots[episodeShots.length - 1];
        if (lastShot) {
            const lastAct = (lastShot.act || "第一幕").trim() || "第一幕";
            let maxScene = 0;
            for (const shot of episodeShots) {
                if (((shot.act || "第一幕").trim() || "第一幕") === lastAct) {
                    maxScene = Math.max(maxScene, sceneNumber(shot.scene));
                }
            }
            Object.assign(endValue, {
                act: lastAct,
                scene: `SCN ${maxScene + 1}`,
                clip: 1,
            });
        }
        const endOption = element("option", null, T.projectNewScene);
        endOption.value = JSON.stringify(endValue);
        destinationSelect.append(endOption);

        const groups = new Map();
        for (const shot of episodeShots) {
            const act = (shot.act || "第一幕").trim() || "第一幕";
            const scene = (shot.scene || "SCN 1").trim() || "SCN 1";
            const key = JSON.stringify([act, scene]);
            if (!groups.has(key)) groups.set(key, { act, scene, count: 0 });
            groups.get(key).count += 1;
        }
        for (const group of groups.values()) {
            const countLabel = T.projectSceneCount.replace("{n}", String(group.count));
            const option = element(
                "option",
                null,
                `${group.act} · ${group.scene}（${countLabel}）`,
            );
            option.value = JSON.stringify({
                episode_id: episodeId,
                act: group.act,
                scene: group.scene,
                clip: group.count + 1,
            });
            destinationSelect.append(option);
        }
    };

    const loadProjectTree = async () => {
        episodeSelect.replaceChildren();
        destinationSelect.replaceChildren();
        try {
            projectTree = await apiJson(
                `/waxa/projects/get?id=${encodeURIComponent(projectSelect.value)}`,
            );
        } catch {
            // A project that cannot be read still accepts the fallback path.
            projectTree = { episodes: [], shots: [] };
        }
        fillEpisodeOptions();
        renderDestinationOptions();
    };

    projectSelect.addEventListener("change", () => void loadProjectTree());
    await loadProjectTree();

    confirm.addEventListener("click", async () => {
        if (confirm.disabled) return;
        confirm.disabled = true;
        status.hidden = true;
        const targetKind = targetSelect.value || "shot";
        const isShot = targetKind === "shot";
        let episodeId = "";
        let placement = {};
        if (isShot) {
            try {
                placement = JSON.parse(destinationSelect.value || "{}");
            } catch {
                placement = {};
            }
            episodeId = placement.episode_id || episodeSelect.value || "";
        } else {
            episodeId = destinationSelect.value || "";
        }
        const requestBody = {
            id: projectSelect.value,
            target_kind: targetKind,
            asset_ids: chosen.map((asset) => asset.id),
            episode_id: episodeId || undefined,
        };
        if (isShot && placement.act && placement.scene) {
            requestBody.act = placement.act;
            requestBody.scene = placement.scene;
            requestBody.clip = placement.clip || 1;
        }
        try {
            const result = await apiJson("/waxa/projects/clips", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(requestBody),
            });
            toast("ok", T.projectTitle, T.projectAdded.replace("{n}", String(result?.added || chosen.length)));
            dismiss();
            // The caller may be a view that has to step out once the asset has
            // really landed, the way the folder picker does.
            if (after) after();
        } catch (error) {
            const duplicate = error.message === "already_in_scene";
            status.hidden = false;
            status.dataset.kind = "error";
            status.textContent = duplicate
                ? T.projectDuplicate
                : error.message || T.projectFailed;
            confirm.disabled = false;
        }
    });

    modal.append(header, body, footer);
    backdrop.append(modal);
    document.body.append(backdrop);
}

/** Repaint every tile's checkbox plus the batch bar. */function paintSelection(current) {
    if (!current?.grid) return;
    for (const tile of current.grid.children) {
        const on = current.selected.has(tile.dataset.assetId);
        tile.classList.toggle("is-selected", on);
        const check = tile.querySelector(".waxa-assets-check");
        if (!check) continue;
        check.classList.toggle("is-on", on);
        check.setAttribute("aria-pressed", on ? "true" : "false");
        check.textContent = on ? "✓" : "";
    }
    current.grid.classList.toggle("has-selection", current.selected.size > 0);
    if (!current.batchBar) return;
    current.batchBar.hidden = current.selected.size === 0;
    if (current.batchCount) {
        current.batchCount.textContent = T.batchSelected.replace(
            "{n}",
            String(current.selected.size),
        );
    }
    // Quick edit holds both stitches: images and clips qualify.
    if (current.quickWrap) {
        const usable = hasEditEntry(current);
        current.quickWrap.hidden = !usable;
        if (!usable) current.closeMenus?.();
    }
    // Version grouping needs two takes of the same kind; detaching needs one
    // that actually belongs to a set.
    if (current.versionJoin) {
        const chosen = [...current.selected]
            .map((id) => current.items.find((asset) => asset.id === id))
            .filter(Boolean);
        const kinds = new Set(chosen.map((asset) => asset.kind));
        const sameKind = chosen.length > 0 && kinds.size === 1;
        current.versionJoin.disabled = !(sameKind && chosen.length >= 2);
        current.versionJoin.title = sameKind ? "" : T.versionMixed;
        current.versionLeave.disabled = !chosen.some((asset) => asset.version);
    }
}

/** Toggle one tile; Shift extends from the last clicked tile. */
function toggleSelection(current, index, event) {
    const asset = current.items[index];
    if (!asset) return;
    if (event?.shiftKey && current.anchorIndex != null) {
        const from = Math.min(current.anchorIndex, index);
        const to = Math.max(current.anchorIndex, index);
        for (let cursor = from; cursor <= to; cursor += 1) {
            if (current.items[cursor]) current.selected.add(current.items[cursor].id);
        }
    } else if (current.selected.has(asset.id)) {
        current.selected.delete(asset.id);
    } else {
        current.selected.add(asset.id);
    }
    current.anchorIndex = index;
    paintSelection(current);
}

const MARQUEE_MIN_DRAG = 5;

/**
 * Rubber-band selection over the grid, with Windows Explorer's modifiers:
 * a plain drag replaces the selection, Shift adds, Ctrl toggles, Alt replaces
 * (kept because that is what the hand expects there).
 *
 * The band lives in client coordinates on document.body, so scrolling under
 * the pointer cannot desynchronise it from the tiles' own client rects.
 */
function startMarquee(current, event) {
    if (event.button !== 0) return;
    // A finger dragging the grid means "scroll", never "rubber band". Browsers
    // only cancel the pointer once the pan wins, which is already after a few
    // moves, so a scroll would select a handful of tiles on the way past.
    if (event.pointerType && event.pointerType !== "mouse") return;
    const target = event.target;
    if (
        target?.closest(
            "button, a, input, select, textarea, label, .waxa-assets-check",
        )
    ) {
        return;
    }
    const base = new Set(current.selected);
    const mode =
        event.ctrlKey || event.metaKey
            ? "toggle"
            : event.shiftKey
              ? "add"
              : "replace";
    const origin = { x: event.clientX, y: event.clientY };
    let band = null;
    let active = false;

    const finish = (ev) => {
        window.removeEventListener("pointermove", move, true);
        window.removeEventListener("pointerup", finish, true);
        window.removeEventListener("pointercancel", finish, true);
        band?.remove();
        if (!active || ev?.type === "pointercancel") return;
        // The click that ends a drag must not open the lightbox.
        const swallow = (clickEvent) => {
            clickEvent.stopPropagation();
            clickEvent.preventDefault();
        };
        window.addEventListener("click", swallow, true);
        window.setTimeout(
            () => window.removeEventListener("click", swallow, true),
            120,
        );
    };

    const move = (ev) => {
        const rect = {
            left: Math.min(origin.x, ev.clientX),
            top: Math.min(origin.y, ev.clientY),
            right: Math.max(origin.x, ev.clientX),
            bottom: Math.max(origin.y, ev.clientY),
        };
        if (!active) {
            if (
                rect.right - rect.left < MARQUEE_MIN_DRAG &&
                rect.bottom - rect.top < MARQUEE_MIN_DRAG
            ) {
                return;
            }
            active = true;
            band = element("div", "waxa-assets-marquee");
            document.body.append(band);
        }
        band.style.left = `${rect.left}px`;
        band.style.top = `${rect.top}px`;
        band.style.width = `${rect.right - rect.left}px`;
        band.style.height = `${rect.bottom - rect.top}px`;

        const next = new Set(base);
        for (const tile of current.grid.children) {
            const box = tile.getBoundingClientRect();
            const hit =
                box.left < rect.right &&
                box.right > rect.left &&
                box.top < rect.bottom &&
                box.bottom > rect.top;
            if (!hit) continue;
            const id = tile.dataset.assetId;
            if (mode === "toggle") {
                if (base.has(id)) next.delete(id);
                else next.add(id);
            } else {
                next.add(id);
            }
        }
        current.selected = next;
        paintSelection(current);
    };

    window.addEventListener("pointermove", move, true);
    window.addEventListener("pointerup", finish, true);
    window.addEventListener("pointercancel", finish, true);
}

// ----------------------------------------------------------------------- lightbox

function formatGenDuration(seconds) {
    const val = Number(seconds);
    if (!Number.isFinite(val) || val < 0) return "";
    if (val < 60) return `${val.toFixed(1)}s`;
    const mins = Math.floor(val / 60);
    const rem = val - mins * 60;
    return `${mins}m ${rem.toFixed(0)}s`;
}

/** Inline-save a single user_metadata text field (title or description). */
async function saveInlineAssetMeta(asset, metaKey, rawValue) {
    const assetId = asset?.id;
    if (!assetId) return;
    const val = String(rawValue || "").trim();
    const metadata = { ...(asset.user_metadata || {}) };
    if (val) metadata[metaKey] = val;
    else delete metadata[metaKey];
    try {
        await apiJson(`/assets/${encodeURIComponent(assetId)}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_metadata: metadata }),
        });
        await loadAsset(assetId, true);
        if (state.results) await state.results.reload();
        if (state.lightboxRefresh) state.lightboxRefresh();
        toast("success", T.tagSaved, "");
    } catch (error) {
        toast("error", T.errorTitle || "保存失败", error.message || String(error));
        if (state.lightboxRefresh) state.lightboxRefresh();
    }
}

/** Inline-save tags (diff add/remove against current asset tags). */
async function saveInlineAssetTags(asset, rawText) {
    const assetId = asset?.id;
    if (!assetId) return;
    const original = assetTags(asset);
    const next = parseTags(rawText);
    const added = next.filter((tag) => !original.includes(tag));
    const removed = original.filter((tag) => !next.includes(tag));
    if (!added.length && !removed.length) {
        if (state.lightboxRefresh) state.lightboxRefresh();
        return;
    }
    try {
        if (added.length) {
            await apiJson(`/assets/${encodeURIComponent(assetId)}/tags`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ tags: added }),
            });
        }
        let protectedTags = [];
        if (removed.length) {
            const result = await apiJson(
                `/assets/${encodeURIComponent(assetId)}/tags`,
                {
                    method: "DELETE",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ tags: removed }),
                },
            );
            protectedTags = result?.protected || [];
        }
        await loadAsset(assetId, true);
        if (state.results) await state.results.reload();
        if (state.lightboxRefresh) state.lightboxRefresh();
        if (protectedTags.length) {
            toast("warning", T.protectedTitle, protectedTags.join(", "));
        } else {
            toast("success", T.tagSaved, "");
        }
    } catch (error) {
        toast("error", T.errorTitle || "保存失败", error.message || String(error));
        if (state.lightboxRefresh) state.lightboxRefresh();
    }
}

/** Title / description / tags / projects / generation duration, shown above generation data. */
function assetInfoBlock(asset, meta) {
    const section = element("section", "waxa-assets-info");
    const head = element("div", "waxa-assets-gen-head");
    head.append(element("h4", "", T.assetInfo));
    section.append(head);

    const makeInlineField = ({ value, metaKey, multiline, editKey }) => {
        const span = element(
            "span",
            value
                ? "waxa-assets-info-value waxa-inline-editable"
                : "waxa-assets-info-value is-empty waxa-inline-editable",
            value || T.notSetValue,
        );
        span.dataset.inlineEdit = editKey;
        span.title = multiline
            ? "点击编辑（失焦或 Ctrl+Enter 保存，Esc 取消）"
            : "点击编辑（回车或失焦保存，Esc 取消）";
        span.addEventListener("click", () => {
            if (span.dataset.editing === "1") return;
            span.dataset.editing = "1";
            const inp = document.createElement(multiline ? "textarea" : "input");
            inp.className = "waxa-inline-editor";
            if (multiline) inp.rows = 3;
            else inp.type = "text";
            inp.value = value;
            inp.placeholder = T.notSetValue;
            let done = false;
            const finish = (commit) => {
                if (done) return;
                done = true;
                const nextVal = inp.value.trim();
                if (commit && nextVal !== value) {
                    void saveInlineAssetMeta(asset, metaKey, nextVal);
                } else if (state.lightboxRefresh) {
                    state.lightboxRefresh();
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
            span.replaceWith(inp);
            inp.focus();
            if (!multiline) inp.select();
        });
        return span;
    };

    for (const [label, value, metaKey, multiline, editKey] of [
        [T.fieldTitle, metaText(asset, TITLE_META).trim(), TITLE_META, false, "title"],
        [T.fieldDescription, metaText(asset, DESCRIPTION_META).trim(), DESCRIPTION_META, true, "description"],
    ]) {
        const row = element("div", "waxa-assets-info-row");
        row.append(element("span", "waxa-assets-info-label", label));
        row.append(makeInlineField({ value, metaKey, multiline, editKey }));
        section.append(row);
    }

    const genDur = meta?.gen_duration ?? asset.gen_duration;
    if (genDur !== null && genDur !== undefined && Number(genDur) >= 0) {
        const durRow = element("div", "waxa-assets-info-row");
        durRow.append(element("span", "waxa-assets-info-label", T.fieldGenDuration));
        durRow.append(
            element("span", "waxa-assets-info-value", formatGenDuration(genDur)),
        );
        section.append(durRow);
    }

    const projects = Array.isArray(meta?.projects) ? meta.projects : [];
    const projRow = element("div", "waxa-assets-info-row");
    projRow.append(element("span", "waxa-assets-info-label", T.fieldProjects));
    const projWrap = element("div", "waxa-assets-info-tags");
    if (projects.length) {
        const navTo = (pid, eid = "") => {
            closeLightbox();
            if (state.results?.openProject) {
                state.results.openProject(pid, eid);
            } else {
                const epSuffix = eid ? `/ep/${encodeURIComponent(eid)}` : "";
                window.location.href = `/waxa/projects#/p/${encodeURIComponent(pid)}${epSuffix}`;
            }
        };
        for (const proj of projects) {
            const chip = element("button", "waxa-assets-project-chip", proj.title || proj.id);
            chip.type = "button";
            if (proj.refs?.length) chip.title = proj.refs.join(" · ");
            chip.addEventListener("click", () => navTo(proj.id));
            projWrap.append(chip);
            for (const ep of proj.episodes || []) {
                if (!ep?.id) continue;
                const epLabel = ep.title || ep.code || ep.id;
                const epChip = element("button", "waxa-assets-project-chip", epLabel);
                epChip.type = "button";
                epChip.title = `${proj.title || proj.id}${ep.code ? ` · ${ep.code}` : ""}${ep.title ? ` ${ep.title}` : ""}`;
                epChip.addEventListener("click", () => navTo(proj.id, ep.id));
                projWrap.append(epChip);
            }
        }
    } else {
        projWrap.append(element("span", "waxa-assets-info-value is-empty", T.notSetValue));
    }
    projRow.append(projWrap);
    section.append(projRow);

    const tagRow = element("div", "waxa-assets-info-row");
    tagRow.append(element("span", "waxa-assets-info-label", T.fieldTags));
    const tagWrap = element("div", "waxa-assets-info-tags");
    const tags = assetTags(asset);
    const startTagEdit = () => {
        if (tagWrap.dataset.editing === "1") return;
        tagWrap.dataset.editing = "1";
        const inp = document.createElement("input");
        inp.type = "text";
        inp.className = "waxa-inline-editor";
        inp.value = tags.join(", ");
        inp.placeholder = "多个标签用逗号分隔，回车保存";
        let done = false;
        const finish = (commit) => {
            if (done) return;
            done = true;
            if (commit) void saveInlineAssetTags(asset, inp.value);
            else if (state.lightboxRefresh) state.lightboxRefresh();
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
    };
    if (tags.length) {
        for (const tag of tags) {
            const btn = element("button", "waxa-assets-badge is-clickable", tag);
            btn.type = "button";
            btn.addEventListener("click", (ev) => {
                ev.stopPropagation();
                if (state.results?.filterByTag) {
                    closeLightbox();
                    state.results.filterByTag(tag);
                }
            });
            tagWrap.append(btn);
        }
        const addTagBtn = element("button", "waxa-inline-tag-add", "+");
        addTagBtn.type = "button";
        addTagBtn.title = "点击编辑标签";
        addTagBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            startTagEdit();
        });
        tagWrap.append(addTagBtn);
    } else {
        const emptyTag = element(
            "span",
            "waxa-assets-info-value is-empty waxa-inline-editable",
            T.notSetValue,
        );
        emptyTag.title = "点击添加标签";
        emptyTag.addEventListener("click", startTagEdit);
        tagWrap.append(emptyTag);
    }
    tagRow.append(tagWrap);
    section.append(tagRow);

    /*
     * The absolute path, so "where is this file" never needs a detour through
     * the OS. It is long by nature: the row wraps instead of truncating, and a
     * copy button makes it useful rather than just readable.
     */
    const fullPath =
        asset.path ||
        [asset.source, asset.subfolder, asset.filename].filter(Boolean).join("/");
    const pathRow = element("div", "waxa-assets-info-row");
    pathRow.append(element("span", "waxa-assets-info-label", T.fieldPath));
    const pathCell = element("div", "waxa-assets-info-path");
    const pathText = element(
        "span",
        fullPath ? "waxa-assets-path" : "waxa-assets-path is-empty",
        fullPath || T.notSetValue,
    );
    pathText.title = fullPath || "";
    pathCell.append(pathText);
    if (fullPath) {
        const copyPath = element("button", "waxa-assets-gen-copy", T.copyShort);
        copyPath.type = "button";
        copyPath.addEventListener("click", async () => {
            try {
                await navigator.clipboard.writeText(fullPath);
                toast("success", T.genCopied, "");
            } catch {
                window.prompt(T.fieldPath, fullPath);
            }
        });
        pathCell.append(copyPath);
    }
    pathRow.append(pathCell);
    section.append(pathRow);
    return section;
}

function releaseStageMedia(root) {
    if (!root) return;
    for (const media of root.querySelectorAll("video, audio")) {
        try {
            media.pause();
            media.removeAttribute("src");
            media.load();
        } catch {
            // Best-effort cleanup.
        }
    }
}

let suppressNextLbPopstate = false;

function closeLightbox(closeOpts) {
    state.lightboxRefresh = null;
    const lb = state.lightbox;
    if (!lb) return;
    document.removeEventListener("keydown", lb.onKey, true);
    lb.overlay.removeEventListener("wheel", lb.onWheel);
    releaseStageMedia(lb.overlay);
    lb.overlay.remove();
    state.lightbox = null;
    if (state.results?.needsRatingRefresh) {
        state.results.needsRatingRefresh = false;
        void state.results.fetchPage(state.results.page || 1);
    }
    // Balance the history entry we pushed when the lightbox opened. The popstate
    // it triggers re-enters this cleanup with viaHistory, so we do not call back()
    // again. A restored detail (boot ?asset=) has no pushed entry to balance.
    if (!closeOpts?.viaHistory && lb.pushed) {
        suppressNextLbPopstate = true;
        history.back();
    }
}

/** Keep the lightbox's asset id in the URL without adding a history entry. */
function syncLightboxUrl(assetId) {
    const url = new URL(window.location.href);
    if (assetId) url.searchParams.set("asset", assetId);
    else url.searchParams.delete("asset");
    window.history.replaceState({}, "", url.toString());
}

// Back/forward: a popped history entry means leave the open lightbox and return
// to the underlying asset list.
window.addEventListener("popstate", () => {
    if (suppressNextLbPopstate) {
        suppressNextLbPopstate = false;
        return;
    }
    if (state.lightbox) closeLightbox({ viaHistory: true });
});

async function paintLightboxInfo(box, asset, token, isCurrent) {
    box.replaceChildren(element("div", "waxa-assets-gen-loading", T.genLoading));
    const [meta, full] = await Promise.all([
        loadAssetMeta(asset.id, true),
        loadAsset(asset.id),
    ]);
    if (!isCurrent(token) || !box.isConnected) return;

    const usable = hasUsableGenMeta(meta);

    box.replaceChildren();
    // The editor writes into the asset, so the panel has to be able to ask for
    // a repaint once the dialog closes.
    state.lightboxRefresh = () => {
        void paintLightboxInfo(box, asset, token, isCurrent);
    };
    // /api/assets/<id> answers in its own vocabulary (loader_path,
    // is_immutable, …) and has no kind / source / subfolder, while the tile item
    // has no user_metadata. The panel needs both halves, so the tile wins.
    const panelAsset = { ...(full || {}), ...asset };
    box.append(assetInfoBlock(panelAsset, meta));

    // Same small-caps heading as 资产信息: both are the top level of the panel,
    // so they should not look like a title and a subtitle.
    const genHead = element("div", "waxa-assets-gen-head");
    genHead.append(element("h4", "", T.genTitle));
    const genActions = element("div", "waxa-assets-head-actions");
    const copyAll = element("button", "waxa-assets-gen-copy", T.genCopyAll);
    copyAll.type = "button";
    copyAll.disabled = !usable;
    copyAll.addEventListener("click", async () => {
        const text = formatMetaToText(meta, {
            resourcesTitle: T.genResources,
            promptTitle: T.genPrompt,
            negativeTitle: T.genNegative,
            nodeCountLabel: T.genNodeCount,
        });
        try {
            await navigator.clipboard.writeText(text);
            toast("success", T.genCopied, "");
        } catch {
            window.prompt(T.genTitle, text);
        }
    });
    genActions.append(copyAll);
    genHead.append(genActions);
    box.append(genHead);

    appendGenDataSections(box, meta, {
        resourcesTitle: T.genResources,
        promptTitle: T.genPrompt,
        negativeTitle: T.genNegative,
        otherTitle: T.genOther,
        emptyText: T.genNone,
        copyLabel: T.copyShort,
        nodeCountLabel: T.genNodeCount,
        onCopy: async (text, title) => {
            try {
                await navigator.clipboard.writeText(text);
                toast("success", T.genCopied, "");
            } catch {
                window.prompt(title, text);
            }
        },
        resourceTitle: (item) =>
            `筛选使用同一 ${item.type === "lora" ? "LoRA" : "Checkpoint"} 的资产`,
        onResourceClick: (item, cleanName) => {
            if (state.results?.filterByResource) {
                closeLightbox();
                state.results.filterByResource(cleanName, item.type);
            }
        },
    });
}

function openLightbox(current, index, opts = {}) {
    closeLightbox();
    const overlay = element("div", "waxa-assets-lightbox");
    const body = element("div", "waxa-assets-lightbox-body");
    const stage = element("div", "waxa-assets-lightbox-stage");
    const info = element("aside", "waxa-assets-lightbox-info");
    const prev = element("button", "waxa-assets-lightbox-nav", "‹");
    const next = element("button", "waxa-assets-lightbox-nav", "›");
    const close = element("button", "waxa-assets-lightbox-close", "×");
    prev.type = "button";
    next.type = "button";
    close.type = "button";
    close.setAttribute("aria-label", T.close);

    /*
     * The panel is three stacked pieces: a fixed head (which asset is this),
     * a scrolling body (what is saved about it), and a fixed foot with the
     * actions — publish / archive / delete stay put so they are always one
     * click away, however long the generation data is.
     */
    const detailHead = element("div", "waxa-assets-detail-head");
    const nameRow = element("div", "waxa-assets-detail-namerow");
    const detailName = element("div", "waxa-assets-detail-name");
    const counter = element("div", "waxa-assets-detail-counter");
    nameRow.append(detailName, counter);

    const actionRow = element("div", "waxa-assets-detail-actions");
    const stars = new Map();
    for (let n = 1; n <= 5; n += 1) {
        const star = element("button", "waxa-assets-detail-star", "★");
        star.type = "button";
        star.title = `${T.rating} ${n}`;
        star.addEventListener("click", async () => {
            const active = current.items[position];
            if (!active) return;
            const was = Number(active.rating) || 0;
            // Tapping the same star clears it, like the star row on a tile.
            await rate(active, was === n ? 0 : n);
        });
        stars.set(n, star);
        actionRow.append(star);
    }
    const original = element("a", "waxa-assets-detail-link", T.lightboxOpen);
    original.target = "_blank";
    original.rel = "noopener";
    actionRow.append(original);

    /*
     * A picture can be enlarged by tapping it, but a video has to keep its own
     * taps (play / pause), so the same state gets an explicit button on phones.
     * Hidden on desktop, where the two-column layout already gives it room.
     */
    const zoomToggle = element("button", "waxa-assets-detail-zoom");
    zoomToggle.type = "button";
    zoomToggle.textContent = T.zoomOn;
    zoomToggle.addEventListener("click", () => {
        const zoomed = body.classList.toggle("is-zoomed");
        zoomToggle.textContent = zoomed ? T.zoomOff : T.zoomOn;
    });
    actionRow.append(zoomToggle);

    const keys = [T.lightboxKeys];
    if (civitaiEnabled()) keys.push("P " + T.menuPublish);
    if (piclistEnabled()) keys.push("U " + T.upload);
    const keysLine = element(
        "div",
        "waxa-assets-detail-keys",
        keys.join(" · "),
    );

    detailHead.append(nameRow, actionRow);

    const panel = element("div", "waxa-assets-detail-scroll");

    const detailFoot = element("div", "waxa-assets-detail-foot");
    const footRow = element("div", "waxa-assets-detail-footrow");
    const civitai = window.waxaCivitai;
    let publish = null;
    if (civitai && civitaiEnabled()) {
        publish = element("button", "waxa-assets-detail-action is-primary");
        publish.type = "button";
        publish.title = T.quickPublishHint;
        // "快速发布到 CivitAI" does not fit a third of a phone's panel foot;
        // the target is already obvious there, so the label drops the name.
        publish.append(
            element("span", "waxa-assets-detail-long", T.menuQuickPublish),
            element("span", "waxa-assets-detail-short", T.quickPublishShort),
        );
        publish.addEventListener("click", async () => {
            const active = current.items[position];
            if (!active) return;
            // The native record carries the saved title / description / tags;
            // the tile item only knows the file. publishDescriptor needs both.
            const native = await loadAsset(active.id);
            const descriptor = publishDescriptor({ ...(native || {}), ...active });
            // The publish dialog and its toasts would paint under the lightbox.
            closeLightbox();
            civitai.quick(descriptor);
        });
        footRow.append(publish);
    }
    const archive = element("button", "waxa-assets-detail-action", T.lbArchive);
    archive.type = "button";
    archive.addEventListener("click", () => {
        const active = current.items[position];
        if (active) {
            void deleteAsset(active, current, false, {
                closeLightbox: true,
                reset: false,
            });
        }
    });
    const wipe = element(
        "button",
        "waxa-assets-detail-action is-danger",
        T.lbDelete,
    );
    wipe.type = "button";
    wipe.addEventListener("click", () => {
        const active = current.items[position];
        if (active) {
            void deleteAsset(active, current, true, {
                closeLightbox: true,
                reset: false,
            });
        }
    });
    footRow.append(archive, wipe);
    // The key hints sit under the buttons: they describe what the buttons and
    // the arrow keys do, in the same place the pointer already is.
    detailFoot.append(footRow, keysLine);

    /*
     * The takes of this asset, as a strip: same idea, different points in time.
     * A set is only worth showing once it has a second member, so the bar keeps
     * itself hidden otherwise.
     */
    const versionBar = element("div", "waxa-assets-versionbar");
    versionBar.hidden = true;
    let versionToken = 0;
    const showVersion = (row) => {
        if (!row || row.id === current.items[position]?.id) return;
        // The take is not on this page (the grid shows main versions only), so
        // it takes the current slot: the lightbox already paints from items.
        current.items[position] = { ...row, rating: 0, tags: [] };
        paint(0);
    };
    const makeMain = async (rows, targetId) => {
        for (const row of rows) {
            let asset = null;
            try {
                asset = await loadAsset(row.id, true);
            } catch {
                asset = null;
            }
            if (!asset) continue;
            const info = versionOf(asset);
            if (!info) continue;
            const main = row.id === targetId;
            if (info.main === main) continue;
            const metadata = { ...(asset.user_metadata || {}) };
            metadata[VERSION_META] = { ...info, main };
            try {
                await putAssetMetadata(row.id, metadata);
            } catch (error) {
                viewSay(current, "error", error.message || String(error));
                return;
            }
        }
        viewSay(current, "success", T.versionSetNow);
        paint(0);
    };
    /*
     * Removing a take from the strip. The strip is the only place a single take
     * of a set is reachable at all — the grid shows one tile per set — so this is
     * where the way out belongs.
     */
    const dropTake = async (assetId) => {
        const wasOnScreen = current.items[position]?.id === assetId;
        const result = await detachVersion(assetId, current);
        if (!result.ok) return;
        viewSay(current, "success", T.versionLeft.replace("{n}", "1"));
        if (wasOnScreen) {
            // What you were looking at just left the set; the take that inherited
            // "main" is what the grid will show, so show the same thing here.
            let next = null;
            if (result.heirId) {
                try {
                    next = await loadAsset(result.heirId, true);
                } catch {
                    next = null;
                }
            }
            if (next) {
                current.items[position] = { ...next, rating: 0, tags: [] };
                paint(0);
            } else {
                await paintVersions(current.items[position]);
            }
        } else {
            await paintVersions(current.items[position]);
        }
        if (current.fetchPage) await current.fetchPage(current.page);
    };
    const paintVersions = async (asset) => {
        versionToken += 1;
        const mine = versionToken;
        let payload = null;
        try {
            payload = await apiJson(
                `/waxa/assets/versions?id=${encodeURIComponent(asset.id)}`,
            );
        } catch {
            payload = null;
        }
        if (mine !== versionToken || !versionBar.isConnected) return;
        const rows = payload?.versions || [];
        if (rows.length < 2) {
            versionBar.hidden = true;
            versionBar.replaceChildren();
            return;
        }
        versionBar.hidden = false;
        const here = current.items[position]?.id;
        const chips = rows.map((row) => {
            const holder = element("div", "waxa-assets-versionchip-holder");
            const chip = element("button", "waxa-assets-versionchip");
            chip.type = "button";
            const label = T.versionBadge.replace("{n}", String(row.version.index));
            chip.title = `${row.name || row.id} · ${label}`;
            if (row.version.main) chip.dataset.main = "1";
            if (row.id === here) chip.dataset.current = "1";
            if (row.kind === "image" && row.preview_url) {
                const image = element("img");
                image.loading = "lazy";
                image.src = row.preview_url;
                image.alt = "";
                chip.append(image);
            } else {
                chip.append(
                    element("span", "waxa-assets-versionchip-glyph", row.kind === "video" ? "▶" : "♪"),
                );
            }
            chip.append(element("span", "waxa-assets-versionchip-index", String(row.version.index)));
            chip.addEventListener("click", () => showVersion(row));
            // Out of the set, right where the take is named: the grid shows one
            // tile per set, so this is the only place a single take is visible.
            const quit = element("button", "waxa-assets-versionchip-x", "×");
            quit.type = "button";
            quit.title = T.versionLeave;
            quit.setAttribute("aria-label", `${T.versionLeave}: ${row.name || row.id}`);
            quit.addEventListener("click", (event) => {
                event.stopPropagation();
                void dropTake(row.id);
            });
            holder.append(chip, quit);
            return holder;
        });
        const children = [element("span", "waxa-assets-versionbar-label", T.versionStrip), ...chips];
        const mineRow = rows.find((row) => row.id === here);
        if (mineRow && !mineRow.version.main) {
            const make = element("button", "waxa-assets-versionbar-main", T.versionMakeMain);
            make.type = "button";
            make.addEventListener("click", () => void makeMain(rows, mineRow.id));
            children.push(make);
        }
        versionBar.replaceChildren(...children);
    };

    info.append(detailHead, versionBar, panel, detailFoot);

    const syncDetail = () => {
        const asset = current.items[position];
        const rating = Number(asset?.rating) || 0;
        for (const [n, star] of stars) star.classList.toggle("is-on", n <= rating);
        if (publish) {
            publish.disabled =
                !asset ||
                asset.kind !== "image" ||
                !["output", "input", "temp"].includes(asset.source);
            // Say why instead of leaving a dead button: CivitAI's upload path
            // only accepts still formats, so video is not a switch we forgot.
            publish.title =
                asset?.kind === "video"
                    ? T.publishVideoUnsupported
                    : T.quickPublishHint;
        }
        archive.disabled = !asset;
        wipe.disabled = !asset;
        // Images fold on a tap; a video needs the button, audio needs neither.
        zoomToggle.hidden = !asset || asset.kind !== "video";
        zoomToggle.textContent = body.classList.contains("is-zoomed")
            ? T.zoomOff
            : T.zoomOn;
        // A zoom carried over from the previous asset would squeeze a player.
        if (body.classList.contains("is-zoomed") && asset && asset.kind === "audio") {
            body.classList.remove("is-zoomed");
        }
    };

    /*
     * The one place the lightbox writes a rating. Both entry points — the five
     * stars and the number keys — come through here, because the row used to
     * repaint in one path only and the keys left it stale until you closed the
     * panel. Paint first, write after: the round trip is not worth a lag.
     */
    const rate = async (asset, value) => {
        if (!asset) return;
        asset.rating = value;
        syncDetail();
        await changeRating(asset.id, value);
        // A rating-driven sort or filter refetches the page and swaps the items
        // under us, so repaint from whatever the list says now.
        const live = current.items[position];
        if (live && live.id === asset.id) {
            live.rating = Number(live.rating) || 0;
            syncDetail();
        }
    };

    let token = 0;
    const isCurrent = (value) => value === token;
    let position = Math.max(0, Math.min(index, current.items.length - 1));
    let displayedAsset = null;
    const paint = (slide = 0) => {
        const asset = current.items[position];
        if (!asset) return;
        displayedAsset = asset;
        token += 1;
        const url = previewUrl(asset);
        releaseStageMedia(stage);
        stage.replaceChildren();
        if (!url) {
            stage.append(element("div", "waxa-assets-no-preview", T.noPreview));
        } else if (asset.kind === "video") {
            const video = element("video");
            video.src = url;
            video.controls = true;
            video.autoplay = true;
            video.loop = true;
            stage.append(video);
        } else if (asset.kind === "audio") {
            const audio = element("audio");
            audio.src = url;
            audio.controls = true;
            audio.autoplay = true;
            audio.preload = "auto";
            audio.style.width = "min(480px, 90%)";
            audio.style.height = "54px";
            stage.append(audio);
            void audio.play().catch(() => {});
        } else {
            const image = element("img");
            image.src = url;
            image.alt = asset.name || "";
            stage.append(image);
        }
        // Flipping away while enlarged used to keep the old horizontal offset,
        // so the next picture opened already scrolled to its right end.
        stage.scrollLeft = 0;
        detailName.textContent = asset.name || "";
        detailName.title = asset.name || "";
        counter.textContent = T.lightboxOf
            .replace("{i}", String(position + 1))
            .replace("{n}", String(current.items.length));
        original.href = url || "#";
        original.hidden = !url;
        prev.disabled = position <= 0;
        next.disabled = position >= current.items.length - 1;
        // A step with no transition reads as "nothing happened, then the image
        // teleported". Re-triggering the animation per step gives the swipe a
        // direction to follow; the first paint stays still.
        if (slide) {
            body.classList.remove("is-slide-next", "is-slide-prev");
            void body.offsetWidth;
            body.classList.add(slide > 0 ? "is-slide-next" : "is-slide-prev");
        }
        syncDetail();
        void paintVersions(asset);
        void paintLightboxInfo(panel, asset, token, isCurrent);
    };

    const step = (delta) => {
        const target = position + delta;
        if (target < 0 || target >= current.items.length) return;
        position = target;
        paint(delta);
        const stepped = current.items[position];
        if (stepped) syncLightboxUrl(stepped.id);
    };
    prev.addEventListener("click", () => step(-1));
    next.addEventListener("click", () => step(1));

    // A phone has no arrow keys: a horizontal swipe does the same job. Vertical
    // drags are left alone so the info panel can still be scrolled with a thumb.
    let touchStart = null;
    let touchScroll = 0;
    let touchOnStage = false;
    let lastSwipeAt = 0;
    overlay.addEventListener(
        "touchstart",
        (event) => {
            const touch = event.changedTouches[0];
            touchStart = { x: touch.clientX, y: touch.clientY };
            touchScroll = stage.scrollLeft;
            // Only a drag that started on the picture can have panned it. A
            // thumb on the collapsed info bar is paging, always.
            touchOnStage = stage.contains(event.target);
        },
        { passive: true },
    );
    overlay.addEventListener(
        "touchend",
        (event) => {
            if (!touchStart) return;
            const touch = event.changedTouches[0];
            const dx = touch.clientX - touchStart.x;
            const dy = touch.clientY - touchStart.y;
            touchStart = null;
            if (Math.abs(dx) < 48 || Math.abs(dx) < Math.abs(dy) * 1.4) return;
            // Native controls keep their own drag gestures.
            if (event.target.closest?.("video[controls], audio[controls]")) return;
            /*
             * Enlarged, a 2.33:1 frame is three times wider than the screen: a
             * sideways drag there walks along the picture, and pages are only
             * flipped once it has run out (same rule as the desktop wheel).
             * That keeps detail readable without a second mode to explain.
             */
            const wide = stage.scrollWidth > stage.clientWidth + 4;
            if (wide && touchOnStage) {
                const panned = Math.abs(stage.scrollLeft - touchScroll) > 2;
                const atStart = stage.scrollLeft <= 2;
                const atEnd =
                    stage.scrollLeft + stage.clientWidth >= stage.scrollWidth - 2;
                const forward = dx < 0;
                if (panned || (forward ? !atEnd : !atStart)) return;
            }
            lastSwipeAt = Date.now();
            step(dx < 0 ? 1 : -1);
        },
        { passive: true },
    );
    close.addEventListener("click", closeLightbox);

    /*
     * Phone: the panel is stacked under the picture, which leaves the picture a
     * strip of a screen. Tapping the picture folds the panel down to its head
     * row — file name and counter stay visible, so it reads as "there is more
     * down here", not as "it is gone". Tapping again, or tapping that head,
     * brings the full panel back. Paging by swipe keeps working in both states.
     */
    const stacked = window.matchMedia("(max-width: 900px)");
    const canZoom = (target) => target === stage || target?.tagName === "IMG";
    // Audio has nothing to enlarge, and its player should keep every tap.
    const zoomable = () => {
        const kind = current.items[position]?.kind;
        return kind === "image" || kind === "video";
    };
    overlay.addEventListener("click", (event) => {
        if (event.target === overlay) {
            closeLightbox();
            return;
        }
        if (!stacked.matches || !zoomable()) return;
        // A finger that swiped is not a finger that tapped.
        if (Date.now() - lastSwipeAt < 350) return;
        const target = event.target;
        // Video and audio keep their own tap targets (play, scrub).
        if (target?.closest?.("video, audio")) return;
        if (body.classList.contains("is-zoomed")) {
            const onControl = target?.closest?.("button, a, input, select");
            if (onControl) return;
            if (canZoom(target) || info.contains(target)) {
                body.classList.remove("is-zoomed");
            }
            return;
        }
        if (canZoom(target)) body.classList.add("is-zoomed");
    });
    const onKey = (event) => {
        const node = event.target;
        const isTyping = Boolean(
            node &&
            (node.tagName === "INPUT" ||
                node.tagName === "TEXTAREA" ||
                node.tagName === "SELECT" ||
                node.isContentEditable),
        );
        if (event.key === "Escape") {
            if (isTyping && node.classList?.contains("waxa-inline-editor")) {
                return;
            }
            event.preventDefault();
            event.stopImmediatePropagation();
            // Whichever layer is on top takes the Escape: folder picker, then
            // the editor, then the detail view itself.
            if (state.moveDialog) {
                closeMoveDialog();
                return;
            }
            if (state.projectDialog) {
                closeProjectDialog();
                return;
            }
            if (!state.tagDialog) closeLightbox();
            return;
        }
        // Never steal keys from the editor dialog or from anything typed into.
        if (state.tagDialog || state.moveDialog || state.projectDialog) return;
        if (isTyping) {
            return;
        }
        if (event.key === "ArrowLeft") {
            event.preventDefault();
            event.stopImmediatePropagation();
            step(-1);
            return;
        }
        if (event.key === "ArrowRight") {
            event.preventDefault();
            event.stopImmediatePropagation();
            step(1);
            return;
        }
        // Everything below is a plain key, no modifier chords (Ctrl+D must stay
        // a bookmark, Cmd+P a print dialog).
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        const active = displayedAsset || current.items[position];
        if (!active) return;

        if (/^[0-5]$/.test(event.key)) {
            event.preventDefault();
            event.stopImmediatePropagation();
            void rate(active, Number(event.key));
            return;
        }
        const key = event.key.toLowerCase();
        if (key === "d" || event.key === "Delete" || event.key === "Backspace") {
            event.preventDefault();
            event.stopImmediatePropagation();
            void deleteAsset(active, current, true, {
                closeLightbox: true,
                reset: false,
            });
            return;
        }
        if (key === "a") {
            event.preventDefault();
            event.stopImmediatePropagation();
            void deleteAsset(active, current, false, {
                closeLightbox: true,
                reset: false,
            });
            return;
        }
        if (key === "e") {
            const target = panel.querySelector('[data-inline-edit="title"]');
            if (target) {
                event.preventDefault();
                event.stopImmediatePropagation();
                target.click();
            }
            return;
        }
        if (key === "m") {
            event.preventDefault();
            event.stopImmediatePropagation();
            // Same letter as the grid's batch bar: M means "move into a
            // project". The dialog sits above this view and closes it once the
            // clip has really been added.
            void openProjectDialog(current, [active.id], closeLightbox);
            return;
        }
        if (key === "f") {
            event.preventDefault();
            event.stopImmediatePropagation();
            // Moving rewrites the path, so the picture on screen is stale after
            // it: step out and let the grid repaint from the new location.
            void openMoveDialog(current, [active.id], closeLightbox);
            return;
        }
        if (key === "p") {
            event.preventDefault();
            event.stopImmediatePropagation();
            if (!civitaiEnabled()) return;
            const civitai = window.waxaCivitai;
            if (!civitai) {
                toast("warning", T.menuPublish, T.publishMissing);
                return;
            }
            void (async () => {
                const full = (await loadAsset(active.id)) || active;
                // The publish dialog paints below the lightbox, so step out of
                // it first instead of stacking two overlays.
                closeLightbox();
                civitai.open(publishDescriptor(full));
            })();
            return;
        }
        if (key === "u") {
            event.preventDefault();
            event.stopImmediatePropagation();
            void uploadToPiclist([active]);
        }
    };
    document.addEventListener("keydown", onKey, true);

    /*
     * Wheel = previous / next, so one hand can browse with the mouse while the
     * other rates with the number row. The panel keeps its own scrolling: a
     * wheel inside it only turns the page once the text has hit its end.
     */
    let wheelAt = 0;
    const onWheel = (event) => {
        if (event.ctrlKey || event.deltaY === 0) return;
        if (Math.abs(event.deltaY) < Math.abs(event.deltaX)) return;
        const scroller = event.target.closest?.(".waxa-assets-detail-scroll");
        if (scroller) {
            const down = event.deltaY > 0;
            const atEnd = down
                ? scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1
                : scroller.scrollTop <= 0;
            if (!atEnd) return;
        }
        event.preventDefault();
        const now = Date.now();
        if (now - wheelAt < WHEEL_STEP_MS) return;
        wheelAt = now;
        step(event.deltaY > 0 ? 1 : -1);
    };
    overlay.addEventListener("wheel", onWheel, { passive: false });

    body.append(stage, info);
    overlay.append(prev, body, next, close);
    document.body.append(overlay);

    const active = current.items[position];
    let pushed = false;
    if (active) {
        if (opts.restored) {
            syncLightboxUrl(active.id);
        } else {
            const url = new URL(window.location.href);
            url.searchParams.set("asset", active.id);
            history.pushState({ waxaLightbox: active.id }, "", url.toString());
            pushed = true;
        }
    }
    state.lightbox = { overlay, onKey, onWheel, pushed };
    paint();
}

// ----------------------------------------------------------------------- context menu

function closeCardMenu() {
    if (!state.cardMenu) return;
    state.cardMenu.remove();
    state.cardMenu = null;
}

/**
 * Loading an embedded workflow needs ComfyUI's graph. On its own page the
 * manager cannot reach it directly, so it asks any open ComfyUI tab over a
 * BroadcastChannel first; only when nobody answers does it fall back to a new
 * tab. Inside ComfyUI (the in-page dialog) it simply loads here.
 */
const WORKFLOW_CHANNEL_NAME = "waxa-assets";
const WORKFLOW_REPLY_TIMEOUT = 600;

function workflowChannel() {
    try {
        return new BroadcastChannel(WORKFLOW_CHANNEL_NAME);
    } catch {
        return null;
    }
}

/** Pull one asset's bytes and hand them to ComfyUI's own importer. */
async function loadAssetWorkflow(assetId) {
    const response = await api.fetchApi(`/assets/${assetId}/content`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    const asset = await apiJson(`/assets/${encodeURIComponent(assetId)}`);
    if (typeof app?.handleFile !== "function") {
        throw new Error(T.menuNoWorkflow);
    }
    await app.handleFile(
        new File([blob], asset?.name || "workflow.png", {
            type: blob.type || "image/png",
        }),
    );
}

/** Resolves true when a ComfyUI tab took the request. */
function sendWorkflowToComfyUI(assetId) {
    const channel = workflowChannel();
    if (!channel) return Promise.resolve(false);
    return new Promise((resolve) => {
        const finish = (accepted) => {
            window.clearTimeout(timer);
            channel.removeEventListener("message", onMessage);
            channel.close();
            resolve(accepted);
        };
        const onMessage = (event) => {
            if (
                event.data?.type === "waxa:workflow-accepted" &&
                event.data.assetId === assetId
            ) {
                finish(true);
            }
        };
        const timer = window.setTimeout(() => finish(false), WORKFLOW_REPLY_TIMEOUT);
        channel.addEventListener("message", onMessage);
        channel.postMessage({ type: "waxa:load-workflow", assetId });
    });
}

/** Answer workflow requests from the manager page (ComfyUI side only). */
function listenForWorkflowRequests() {
    const channel = workflowChannel();
    if (!channel) return;
    channel.addEventListener("message", (event) => {
        const data = event.data || {};
        if (data.type !== "waxa:load-workflow" || !data.assetId) return;
        channel.postMessage({
            type: "waxa:workflow-accepted",
            assetId: data.assetId,
        });
        void loadAssetWorkflow(data.assetId).catch((error) => {
            toast("error", T.menuLoadWorkflow, error.message || String(error));
        });
    });
}

async function openAssetWorkflow(asset) {
    if (app) {
        try {
            await loadAssetWorkflow(asset.id);
            // This dialog sits right on top of the graph, so step out of the way
            // once the workflow is on the canvas.
            closeResults();
        } catch (error) {
            toast("error", T.menuLoadWorkflow, error.message || String(error));
        }
        return;
    }
    if (await sendWorkflowToComfyUI(asset.id)) {
        toast("success", T.menuLoadWorkflow, T.workflowSent);
        return;
    }
    // No ComfyUI tab listening (closed, or a browser without BroadcastChannel).
    // The standalone manager has no graph to load, so opening a tab on its own
    // origin would only land on the project view: say so instead.
    if (STANDALONE) {
        toast("warning", T.menuLoadWorkflow, T.workflowNeedsComfyUI);
        return;
    }
    // On the ComfyUI origin, load it in a page of its own. It always targets the
    // app root, never this page's /waxa/assets path.
    const url = `${window.location.origin}/?waxa=workflow&asset=${encodeURIComponent(asset.id)}`;
    const win = window.open(url, "_blank");
    if (!win) toast("warning", T.menuLoadWorkflow, T.popoutBlocked);
}

async function loadPendingWorkflow() {
    const params = new URLSearchParams(window.location.search);
    if (params.get("waxa") !== "workflow") return;
    const assetId = params.get("asset");
    if (!assetId) return;

    const sleep = (ms) => new Promise((resolve) => window.setTimeout(resolve, ms));
    // This runs from the extension's setup hook, which may still be ahead of the
    // graph; poll briefly instead of failing on the first frame.
    for (let attempt = 0; attempt < 60; attempt += 1) {
        if (typeof app?.handleFile === "function" && app.graph) break;
        await sleep(500);
    }
    try {
        await loadAssetWorkflow(assetId);
    } catch (error) {
        toast("error", T.menuLoadWorkflow, error.message || String(error));
    }
}

async function setAssetsCategory(ids, category, current) {
    const cleanIds = [...new Set((ids || []).filter(Boolean))];
    if (!cleanIds.length) return;
    const response = await apiFetch("/waxa/assets/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "category", ids: cleanIds, category: category || "" }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data?.ok) {
        notify(data?.error || "设置分类失败", "error");
        return;
    }
    const label = category ? (ASSET_CATEGORY_LABELS[category] || category) : "未分类";
    notify(`已将 ${cleanIds.length} 项设为「${label}」`, "success");
    if (current) {
        for (const item of current.items || []) {
            if (cleanIds.includes(item.id)) item.category = category || "";
        }
        renderResultCards(current);
    }
}

async function setAssetsContentRating(ids, level, current) {
    const cleanIds = [...new Set((ids || []).filter(Boolean))];
    if (!cleanIds.length) return;
    const response = await apiFetch("/waxa/assets/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "content_rating", ids: cleanIds, content_rating: level || "" }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data?.ok) {
        notify(data?.error || "设置分级失败", "error");
        return;
    }
    const label = level ? (CONTENT_RATING_LABELS[level] || level.toUpperCase()) : "未分级";
    notify(`已将 ${cleanIds.length} 项设为分级「${label}」`, "success");
    if (current) {
        for (const item of current.items || []) {
            if (cleanIds.includes(item.id)) item.content_rating = level || "";
        }
        renderResultCards(current);
    }
}

function openContentRatingPickerDialog(ids, current) {
    const cleanIds = [...new Set((ids || []).filter(Boolean))];
    if (!cleanIds.length) return;
    const backdrop = element("div", "waxa-assets-backdrop waxa-assets-elevated");
    const modal = element("div", "waxa-assets-modal waxa-assets-small");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");

    const close = () => {
        window.removeEventListener("keydown", onKey);
        backdrop.remove();
    };
    const onKey = (ev) => {
        if (ev.key === "Escape") {
            ev.stopPropagation();
            close();
        }
    };
    window.addEventListener("keydown", onKey);

    const header = element("header", "waxa-assets-header");
    const heading = element("div", "waxa-assets-heading");
    heading.append(
        element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
        element("h2", "", `设置内容分级（${cleanIds.length} 项）`),
        element("p", "waxa-assets-subtitle", "参考 Civitai 分级：PG 全年龄 / R 轻度暗示 / X 裸露 / XXX 露骨。"),
    );
    const closeButton = element("button", "waxa-assets-close", "×");
    closeButton.type = "button";
    closeButton.setAttribute("aria-label", T.close);
    closeButton.addEventListener("click", close);
    header.append(heading, closeButton);

    const body = element("div", "waxa-assets-body");
    const grid = element("div", "");
    grid.style.cssText = "display:flex;flex-wrap:wrap;gap:8px;padding:4px 0;";
    for (const [val, label] of [
        ["pg", "PG · 全年龄"],
        ["r", "R · 性暗示"],
        ["x", "X · 裸露"],
        ["xxx", "XXX · 露骨"],
        ["", "清除分级"],
    ]) {
        const b = element("button", "waxa-assets-button", label);
        b.type = "button";
        b.addEventListener("click", async () => {
            close();
            await setAssetsContentRating(cleanIds, val, current);
        });
        grid.append(b);
    }
    body.append(grid);
    modal.append(header, body);
    backdrop.append(modal);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) close();
    });
    document.body.append(backdrop);
}

function openCategoryPickerDialog(ids, current) {
    const cleanIds = [...new Set((ids || []).filter(Boolean))];
    if (!cleanIds.length) return;
    const backdrop = element("div", "waxa-assets-backdrop waxa-assets-elevated");
    const modal = element("div", "waxa-assets-modal waxa-assets-small");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");

    const close = () => {
        window.removeEventListener("keydown", onKey);
        backdrop.remove();
    };
    const onKey = (ev) => {
        if (ev.key === "Escape") {
            ev.stopPropagation();
            close();
        }
    };
    window.addEventListener("keydown", onKey);

    const header = element("header", "waxa-assets-header");
    const heading = element("div", "waxa-assets-heading");
    heading.append(
        element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
        element("h2", "", `设置用途分类（${cleanIds.length} 项）`),
        element("p", "waxa-assets-subtitle", "为选中的资产设置固定用途分类，便于项目与工作流节点按分类检索引用。"),
    );
    const closeButton = element("button", "waxa-assets-close", "×");
    closeButton.type = "button";
    closeButton.setAttribute("aria-label", T.close);
    closeButton.addEventListener("click", close);
    header.append(heading, closeButton);

    const body = element("div", "waxa-assets-body");
    const grid = element("div", "");
    grid.style.cssText = "display:flex;flex-wrap:wrap;gap:8px;padding:4px 0;";
    for (const [val, label] of [
        ["character", "角色"],
        ["prop", "物品"],
        ["scene", "场景"],
        ["storyboard_ref", "分镜参考"],
        ["style_ref", "风格参考"],
        ["poster", "海报"],
        ["", "清除分类"],
    ]) {
        const b = element("button", "waxa-assets-button", label);
        b.type = "button";
        b.addEventListener("click", async () => {
            close();
            await setAssetsCategory(cleanIds, val, current);
        });
        grid.append(b);
    }
    body.append(grid);

    const footer = element("footer", "waxa-assets-footer");
    const cancelBtn = element("button", "waxa-assets-button", T.cancel);
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", close);
    footer.append(cancelBtn);

    modal.append(header, body, footer);
    backdrop.append(modal);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) close();
    });
    document.body.append(backdrop);
}

function openCardMenu(event, current, index, tile) {
    closeCardMenu();
    const asset = current.items[index];
    if (!asset) return;
    const menu = element("div", "waxa-assets-menu");
    menu.setAttribute("role", "menu");

    const add = (label, action, disabled = false) => {
        const item = element("button", "waxa-assets-menu-item", label);
        item.type = "button";
        item.disabled = disabled;
        item.addEventListener("click", () => {
            closeCardMenu();
            action();
        });
        menu.append(item);
    };
    const separator = () => menu.append(element("div", "waxa-assets-menu-sep"));

    add(T.menuPreview, () => openLightbox(current, index));
    const directUrl = previewUrl(asset);
    add(
        T.menuOpenTab,
        () => {
            if (directUrl) window.open(directUrl, "_blank", "noopener");
        },
        !directUrl,
    );
    separator();
    add(
        T.menuCopyPrompt,
        () => void copyPrompt(asset),
        !["image", "video"].includes(asset.kind),
    );
    if (asset.kind === "image" || asset.kind === "video") {
        add(
            T.menuLoadWorkflow,
            () => void openAssetWorkflow(asset),
            // Videos have no index flag; the loader reports back when the file
            // turns out to carry no workflow.
            asset.kind === "image" && asset.has_workflow === false,
        );
        if (asset.kind === "image") {
            add(
                T.menuExportWorkflow,
                () => void exportWorkflow(asset),
                asset.has_workflow === false,
            );
        }
    }
    const civitai = window.waxaCivitai;
    const publishable =
        asset.kind === "image" &&
        ["output", "input", "temp"].includes(asset.source);
    if (civitai && publishable && civitaiEnabled()) {
        separator();
        const descriptor = publishDescriptor(asset);
        add(T.menuPublish, () => civitai.open(descriptor));
        add(T.menuQuickPublish, () => civitai.quick(descriptor));
    }
    if (piclistEnabled()) {
        separator();
        add(T.upload, () => void uploadToPiclist([asset]));
    }
    separator();
    add(T.copy, () => void copyName(asset));
    add(T.tags, () => void openTagEditor(asset.id));
    add("设置用途分类…", () => openCategoryPickerDialog([asset.id], current));
    add("设置内容分级…", () => openContentRatingPickerDialog([asset.id], current));
    add("加入项目…", () => {
        current.selected.clear();
        current.selected.add(asset.id);
        paintSelection(current);
        void openProjectDialog(current);
    });
    separator();
    add(T.menuDelete, () => void deleteAsset(asset, current, false));
    add(T.menuDeleteFile, () => void deleteAsset(asset, current, true));
    menu.lastChild.classList.add("is-danger");
    menu.lastChild.previousElementSibling?.classList.add("is-danger");

    document.body.append(menu);
    const rect = menu.getBoundingClientRect();
    const left = Math.min(event.clientX, window.innerWidth - rect.width - 10);
    const top = Math.min(event.clientY, window.innerHeight - rect.height - 10);
    menu.style.left = `${Math.max(10, left)}px`;
    menu.style.top = `${Math.max(10, top)}px`;
    state.cardMenu = menu;
}

// ----------------------------------------------------------------------- tiles

const MASONRY_MIN_COLUMN = 220;
// A 390px phone with a 220px floor would get one full-bleed column; 148 lets two
// thumbnails sit side by side, which is how every phone gallery reads.
const MASONRY_MIN_COLUMN_PHONE = 148;
const MASONRY_PHONE_WIDTH = 560;
const MASONRY_GAP = 12;

/**
 * Row-major masonry.
 *
 * CSS columns fill top-to-bottom inside each column, so the newest asset sat at
 * the top of the first column and the "first row" was actually the first item
 * of every column. Placing each tile into the shortest column instead makes the
 * visual order left-to-right, then down: the first row is the newest page of
 * results, which is what the grid is supposed to mean.
 */
function layoutMasonry(current) {
    const grid = current?.grid;
    if (!grid || grid.hidden) return;
    const tiles = [...grid.children];
    if (!tiles.length) {
        grid.style.height = "";
        return;
    }
    const width = grid.clientWidth;
    if (!width) return;
    const phone = width <= MASONRY_PHONE_WIDTH;
    const minColumn = phone ? MASONRY_MIN_COLUMN_PHONE : MASONRY_MIN_COLUMN;
    let columns = Math.max(
        1,
        Math.floor((width + MASONRY_GAP) / (minColumn + MASONRY_GAP)),
    );
    // "大图" mobile preference: a single column on phones, widest tiles for
    // landscape images; desktop keeps the auto-fill packing.
    if (phone && getWaxaMobileLayout() === "large") columns = 1;
    const columnWidth = (width - MASONRY_GAP * (columns - 1)) / columns;
    for (const tile of tiles) {
        tile.style.width = `${columnWidth}px`;
    }
    // Widths are set for every tile before any height is read, so each pass
    // costs one layout instead of one per tile.
    const heights = new Array(columns).fill(0);
    for (const tile of tiles) {
        const height = tile.offsetHeight;
        let column = 0;
        for (let index = 1; index < columns; index += 1) {
            if (heights[index] < heights[column] - 0.5) column = index;
        }
        tile.style.transform = `translate(${column * (columnWidth + MASONRY_GAP)}px, ${
            heights[column]
        }px)`;
        heights[column] += height + MASONRY_GAP;
    }
    grid.style.height = `${Math.max(...heights) - MASONRY_GAP}px`;
}

/** Coalesce layout requests: lazy images finish in bursts. */
function scheduleMasonry(current) {
    if (!current || current.masonryFrame) return;
    current.masonryFrame = requestAnimationFrame(() => {
        current.masonryFrame = 0;
        layoutMasonry(current);
    });
}

function buildTile(asset, index, current) {
    const tile = element("article", "waxa-assets-tile");
    tile.dataset.assetId = asset.id;
    tile.dataset.index = String(index);

    const media = element("div", "waxa-assets-tile-media");
    const url = previewUrl(asset);
    if (!url) {
        media.append(element("div", "waxa-assets-no-preview", T.noPreview));
    } else if (asset.kind === "video") {
        const attachVideoFallback = () => {
            media.replaceChildren();
            const video = element("video");
            video.src = url;
            video.muted = true;
            video.preload = "metadata";
            video.playsInline = true;
            media.append(video);
            video.addEventListener("loadedmetadata", () => {
                const parts = [
                    formatTime(asset.mtime),
                    formatSize(asset.size),
                ];
                if (Number.isFinite(video.duration) && video.duration > 0) {
                    parts.push(formatDuration(video.duration));
                }
                if (video.videoWidth && video.videoHeight) {
                    parts.push(`${video.videoWidth}×${video.videoHeight}`);
                }
                metaLine.textContent = parts.filter(Boolean).join(" · ");
                scheduleMasonry(current);
            });
        };
        if (asset.id) {
            const thumb = element("img");
            thumb.loading = "lazy";
            thumb.decoding = "async";
            thumb.alt = asset.name || "";
            thumb.src = `/waxa/media/thumb?id=${encodeURIComponent(asset.id)}&w=320`;
            thumb.addEventListener("load", () => scheduleMasonry(current));
            thumb.addEventListener("error", attachVideoFallback, { once: true });
            media.append(thumb);
        } else {
            attachVideoFallback();
        }
    } else if (asset.kind === "audio") {
        const box = element("div", "waxa-assets-audio");
        box.append(element("span", "waxa-assets-audio-icon", "♪"));
        box.append(element("span", "", T.audioLabel));
        media.append(box);
    } else {
        const image = element("img");
        image.loading = "lazy";
        image.src = url;
        image.alt = asset.name || "";
        image.decoding = "async";
        // The tile's height is unknown until the picture decodes; re-flow the
        // masonry as they arrive so later rows stay packed.
        image.addEventListener("load", () => scheduleMasonry(current));
        image.addEventListener("error", () => scheduleMasonry(current));
        media.append(image);
    }
    media.addEventListener("click", () => openLightbox(current, index));
    // Selection lives in the corner of the media box: the tile itself still
    // opens the lightbox, the checkbox stops the event there.
    const check = element("button", "waxa-assets-check");
    check.type = "button";
    check.title = T.selectTile;
    check.setAttribute("aria-label", T.selectTile);
    check.setAttribute("aria-pressed", "false");
    check.draggable = false;
    check.addEventListener("pointerdown", stop);
    check.addEventListener("click", (event) => {
        stop(event);
        toggleSelection(current, index, event);
    });
    media.append(check);

    // Top-right "..." button — shares the exact same menu as right-click
    const moreBtn = element("button", "waxa-assets-more", "⋯");
    moreBtn.type = "button";
    moreBtn.title = "更多操作";
    moreBtn.addEventListener("pointerdown", (event) => event.stopPropagation());
    moreBtn.addEventListener("click", (event) => {
        stop(event);
        const rect = moreBtn.getBoundingClientRect();
        openCardMenu({ clientX: rect.right - 160, clientY: rect.bottom + 4 }, current, index, tile);
    });
    media.append(moreBtn);

    // Bottom-left corner of media: compact type/info tags (category / p / wf / vN)
    const cornerBadges = element("div", "waxa-assets-corner-bl");
    if (asset.category && ASSET_CATEGORY_LABELS[asset.category]) {
        const cBadge = element("span", "waxa-assets-badge", ASSET_CATEGORY_LABELS[asset.category]);
        cBadge.dataset.kind = "cat";
        cornerBadges.append(cBadge);
    }
    if (asset.has_workflow) {
        const badge = element("span", "waxa-assets-badge", T.badgeWorkflow);
        badge.dataset.kind = "wf";
        cornerBadges.append(badge);
    }
    if (asset.has_prompt) {
        const badge = element("span", "waxa-assets-badge", T.badgePrompt);
        badge.dataset.kind = "p";
        cornerBadges.append(badge);
    }
    if (asset.version) {
        const badge = element(
            "span",
            "waxa-assets-badge",
            T.versionBadge.replace("{n}", String(asset.version.index)),
        );
        badge.dataset.kind = "ver";
        if (asset.version.main) badge.dataset.main = "1";
        badge.title = asset.version.main ? T.versionIsMain : "";
        cornerBadges.append(badge);
    }
    if (cornerBadges.childElementCount) media.append(cornerBadges);

    tile.addEventListener("contextmenu", (event) => {
        stop(event);
        openCardMenu(event, current, index, tile);
    });
    tile.append(media);

    // Bottom info area: strictly 3 lines (Title/Filename, Time·Size·Duration, Stars)
    const info = element("div", "waxa-assets-tile-info");
    const displayTitle = (asset.title || "").trim() || asset.name || asset.id;
    const name = element("div", "waxa-assets-result-name", displayTitle);
    name.title = asset.title && asset.name ? `${asset.title} (${asset.name})` : displayTitle;
    info.append(name);
    const metaParts = [formatTime(asset.mtime), formatSize(asset.size)];
    const genDurText = formatGenDuration(asset.gen_duration);
    if (genDurText) metaParts.push(`${T.genDurationShort} ${genDurText}`);
    const metaLine = element(
        "div",
        "waxa-assets-result-meta",
        metaParts.filter(Boolean).join(" · "),
    );
    info.append(metaLine);

    info.append(
        buildStars(asset.id, ratingOf(asset), (next) => {
            void changeRating(asset.id, next);
        }),
    );
    tile.append(info);
    return tile;
}

function renderResultCards(current) {
    current.grid.replaceChildren();
    const empty = !current.items.length;
    current.emptyEl.hidden = !empty;
    current.grid.hidden = empty;
    if (empty) return;
    current.items.forEach((asset, index) => {
        current.grid.append(buildTile(asset, index, current));
    });
    scheduleMasonry(current);
}

// ----------------------------------------------------------------------- dialog

async function openResults(options = {}) {
    const standalone = Boolean(options.standalone);
    // The first probe runs during setup and may have happened before the server
    // finished registering the routes. Re-probe once when the user actually
    // asks for the view, so a stale `false` does not lock the feature out.
    if (state.assetsEnabled === false) state.assetsEnabled = null;
    if (!state.assetsEnabled && !(await checkAssets())) {
        if (standalone) showAssetsUnavailable();        else warnDisabled();
        return;
    }
    closeResults();

    // Menus and shortcuts depend on which publish targets the user enabled.
    await loadPublishSettings();

    const backdrop = element("div", "waxa-assets-backdrop");
    const modal = element("div", "waxa-assets-modal");
    if (standalone) {
        backdrop.classList.add("waxa-assets-standalone");
        modal.classList.add("waxa-assets-standalone");
    }
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");

    const header = element("header", STANDALONE ? "waxa-apple-head is-compact" : "waxa-assets-header");
    let subtitle = null;
    let viewSelect = null;
    let title = null;
    if (STANDALONE) {
        const titles = element("div", "waxa-apple-titles");
        const titleRow = element("div", "waxa-apple-title-row");
        title = element("h1", "waxa-apple-h1", "Assets");
        titleRow.append(title, element("span", "waxa-apple-sub", "资产管理"));
        subtitle = element("p", "waxa-apple-stats", T.resultsHint);
        titles.append(titleRow, subtitle);
        header.append(titles);
    } else {
        const heading = element("div", "waxa-assets-heading");
        subtitle = element("p", "waxa-assets-subtitle", T.resultsHint);
        const titleBar = element("div", "waxa-assets-titlebar");
        title = element("h2", "", T.resultsTitle);
        const viewSep = element("span", "waxa-view-sep", "|");
        viewSep.setAttribute("aria-hidden", "true");
        viewSelect = element("select", "waxa-view-select");
        viewSelect.setAttribute("aria-label", T.resultsTitle);
        for (const [val, label] of [
            ["assets", T.viewAssets],
            ["projects", T.viewProjects],
        ]) {
            const opt = element("option", "", label);
            opt.value = val;
            viewSelect.append(opt);
        }
        viewSelect.value = "assets";
        titleBar.append(title, viewSep, viewSelect);
        heading.append(
            element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
            titleBar,
            subtitle,
        );
        const close = element("button", "waxa-assets-close", "×");
        close.type = "button";
        close.setAttribute("aria-label", T.close);
        close.addEventListener("click", closeResults);
        const headerActions = element("div", "waxa-assets-header-actions");
        const settingsButton = element("button", "waxa-assets-close", "⚙");
        settingsButton.type = "button";
        settingsButton.title = T.settings;
        settingsButton.setAttribute("aria-label", T.settings);
        settingsButton.addEventListener("click", () => void openSettingsDialog());
        headerActions.append(settingsButton);
        const popout = element("button", "waxa-assets-close", "⤢");
        popout.type = "button";
        popout.title = T.popout;
        popout.setAttribute("aria-label", T.popout);
        popout.addEventListener("click", openStandaloneWindow);
        headerActions.append(popout, close);
        header.append(heading, headerActions);
    }
    if (new URLSearchParams(window.location.search).get("settings") === "1") {
        const cleanUrl = new URL(window.location.href);
        cleanUrl.searchParams.delete("settings");
        window.history.replaceState({}, "", cleanUrl.toString());
        queueMicrotask(() => void openSettingsDialog());
    }

    // Library totals, deliberately unfiltered: the header describes the shelf,
    // the pager describes the current filter.
    const refreshStats = async () => {
        try {
            const stats = await apiJson("/waxa/assets/stats");
            if (!stats || stats.error) return;
            subtitle.textContent = T.stats
                .replace("{image}", formatCount(stats.image))
                .replace("{video}", formatCount(stats.video))
                .replace("{audio}", formatCount(stats.audio));
        } catch {
            // Numbers are a nicety; the descriptive line can stay.
        }
    };
    void refreshStats();

    const toolbar = element("div", "waxa-assets-toolbar waxa-assets-toolbar-single");

    const search = element("input", "waxa-assets-input");
    search.placeholder = T.searchPlaceholder;
    search.setAttribute("enterkeyhint", "search");
    const searchGroup = element("div", "waxa-assets-searchgroup");
    const filterGroup = element("div", "waxa-assets-filtergroup");
    // One box, one query: it looks at filenames, tags, titles and descriptions
    // at once. A field selector cost a whole control's width and still made the
    // guess "which kind of thing was that word?" the user's job.
    const sortSelect = buildSelect(
        SORT_CHOICES,
        "generated:desc",
        (value) => {
            current.sort = value;
            void current.fetchPage(1);
        },
        T.labelSort,
    );
    const ratingSelect = buildSelect(
        RATING_CHOICES,
        "all",
        (value) => {
            current.rating = value;
            void current.fetchPage(1);
        },
        T.labelRating,
    );
    const sourceSelect = buildSelect(
        SOURCE_CHOICES,
        "media",
        (value) => {
            current.source = value;
            current.folder = "";
            // The folder tree is rooted at one of output/input/temp. Switching
            // scope to another root must reload it instead of leaving the old
            // tree visible. "all" has no folder filter, so the tree is left as-is.
            if (["output", "input", "temp"].includes(value)) {
                fs.root = value;
                folderRootSelect.value = value;
                fs.path = "";
                fs.cache.clear();
                fs.expanded.clear();
                if (!folderPanel.hidden) void paintFolders();
            }
            paintFolderPath();
            void current.fetchPage(1);
        },
        T.labelSource,
    );
    const mediaOption = [...sourceSelect.options].find((o) => o.value === "media");
    if (mediaOption) mediaOption.title = T.sourceMediaTitle;
    const typeSelect = buildSelect(
        TYPE_CHOICES,
        "all",
        (value) => {
            current.mediaType = value;
            void current.fetchPage(1);
        },
        T.labelType,
    );
    const categorySelect = buildSelect(
        ASSET_CATEGORY_CHOICES,
        "all",
        (value) => {
            current.category = value;
            void current.fetchPage(1);
        },
        "分类：",
    );
    const contentRatingSelect = buildSelect(
        CONTENT_RATING_CHOICES,
        "all",
        (value) => {
            current.contentRating = value;
            void current.fetchPage(1);
        },
        "分级：",
    );
    const colorFilter = createColorFilterControl({
        initialColor: "",
        initialAccuracy: 70,
        onChange: (nextColor, nextAcc) => {
            current.color = nextColor;
            current.colorAccuracy = nextAcc;
            void current.fetchPage(1);
        },
    });

    const filterWrap = element("div", "waxa-assets-filterwrap");
    const filterButton = element("button", "waxa-assets-chip", T.filterButton);
    filterButton.type = "button";
    const popover = element("div", "waxa-assets-popover");
    popover.hidden = true;

    const metaBox = checkboxRow(T.hasMeta, false, (on) => {
        current.meta = on;
    });
    // One idea rarely stays at one take: the tiles would otherwise repeat the
    // same face five times. On by default, and the detail page carries the rest.
    const versionBox = checkboxRow(T.versionMain, true, (on) => {
        current.versionMain = on;
    });
    versionBox.title = T.versionMainHint;
    const workflowBox = checkboxRow(T.hasWorkflow, false, (on) => {
        current.workflow = on;
    });
    const promptBox = checkboxRow(T.hasPrompt, false, (on) => {
        current.prompt = on;
    });

    const dateRow = element("div", "waxa-assets-popover-row");
    const afterInput = element("input", "waxa-assets-date");
    afterInput.type = "date";
    const beforeInput = element("input", "waxa-assets-date");
    beforeInput.type = "date";
    dateRow.append(
        element("span", "waxa-assets-popover-label", T.filterTime),
        afterInput,
        element("span", "waxa-assets-popover-dash", "–"),
        beforeInput,
    );

    const tagRow = element("div", "waxa-assets-popover-row");
    const tagInput = element("input", "waxa-assets-input");
    tagInput.placeholder = T.tagPlaceholder;
    // Native datalist completion for a single tag; comma-separated multi-tag
    // editing keeps the whole value as the query (browser limitation).
    const tagList = element("datalist", "waxa-assets-tag-list");
    tagList.id = "waxa-assets-tag-list";
    tagInput.setAttribute("list", tagList.id);
    tagRow.append(tagInput, tagList);
    void apiJson("/waxa/assets/tags?limit=300")
        .then((payload) => {
            const names = (payload?.tags || []).map((item) => item.name);
            tagList.replaceChildren(
                ...names.map((name) => {
                    const option = element("option");
                    option.value = name;
                    return option;
                }),
            );
        })
        .catch(() => {});
    popover.append(versionBox, metaBox, workflowBox, promptBox, dateRow, tagRow);

    const popoverActions = element("div", "waxa-assets-popover-actions");
    const clearFilters = element("button", "waxa-assets-button", T.filterClear);
    clearFilters.type = "button";
    const applyFilters = element("button", "waxa-assets-button primary", T.filterApply);
    applyFilters.type = "button";
    popoverActions.append(clearFilters, applyFilters);
    popover.append(popoverActions);

    const toolbarDivider = element("span", "waxa-assets-divider");
    const folderButton = element("button", "waxa-assets-chip");
    folderButton.type = "button";
    folderButton.setAttribute("aria-label", T.folderToggle);
    const folderLabel = element("span", "waxa-assets-chip-label", T.folderToggle);
    folderButton.append(folderIcon(), folderLabel);

    filterWrap.append(filterButton, popover);
    searchGroup.append(search);
    filterGroup.append(
        sortSelect,
        ratingSelect,
        sourceSelect,
        typeSelect,
        categorySelect,
        filterWrap,
        toolbarDivider,
        folderButton,
    );
    toolbar.append(searchGroup, filterGroup);

    // Narrow windows: the search field keeps the left side while the right side
    // becomes "sort & filter | organize / folders". Everything that
    // narrows the query (sort, rating, scope, type, metadata, dates, tags) goes
    // into that one panel, one labelled row each; organize and folders
    // stay on the toolbar because they are actions, not filters.
    const compactWrap = element("div", "waxa-assets-compactwrap");
    const compactButton = element("button", "waxa-assets-chip");
    compactButton.type = "button";
    compactButton.setAttribute("aria-label", T.compactFilters);
    compactButton.setAttribute("aria-expanded", "false");
    const compactBadge = element("span", "waxa-assets-chip-badge");
    compactBadge.hidden = true;
    compactButton.append(filterIcon(), compactBadge);
    const compactPanel = element("div", "waxa-assets-compactpanel");
    compactPanel.hidden = true;
    compactWrap.append(compactButton, compactPanel);
    compactWrap.hidden = true;
    toolbar.append(compactWrap);

    const WIDE_ORDER = [
        sortSelect,
        ratingSelect,
        sourceSelect,
        typeSelect,
        categorySelect,
        contentRatingSelect,
        colorFilter.element,
        filterWrap,
        toolbarDivider,
        folderButton,
    ];
    const COMPACT_ROWS = [
        [T.labelSort, () => sortSelect],
        [T.labelRating, () => ratingSelect],
        [T.labelSource, () => sourceSelect],
        [T.labelType, () => typeSelect],
        ["分类", () => categorySelect],
        ["分级", () => contentRatingSelect],
        ["颜色", () => colorFilter.element],
    ];

    // null until the first measurement: the initial call must actually build
    // the toolbar instead of being dismissed as "no change". A plain false here
    // left the compact button visible with an empty panel on wide screens.
    let compactMode = null;
    const setCompactToolbar = (compact) => {
        if (compact === compactMode) return;
        compactMode = compact;
        toolbar.classList.toggle("is-compact", compact);
        compactWrap.hidden = !compact;
        filterGroup.hidden = compact;
        if (compact) {
            // Chips first so the panel's DOM order matches the visual order.
            compactWrap.replaceChildren(compactButton);
            compactWrap.append(toolbarDivider, folderButton);
            compactPanel.replaceChildren();
            for (const [label, node] of COMPACT_ROWS) {
                const row = element("div", "waxa-assets-compact-row");
                row.append(element("span", "waxa-assets-compact-label", label));
                row.append(node());
                compactPanel.append(row);
            }
            // The advanced filters are the same widget as the wide popover,
            // re-hosted here instead of duplicated.
            compactPanel.append(popover);
            popover.hidden = false;
            filterWrap.hidden = true;
            compactWrap.append(compactPanel);
        } else {
            compactPanel.hidden = true;
            compactWrap.replaceChildren(compactButton, compactPanel);
            filterWrap.append(popover);
            popover.hidden = true;
            filterWrap.hidden = false;
            for (const node of WIDE_ORDER) filterGroup.append(node);
        }
    };

    compactButton.addEventListener("click", (event) => {
        stop(event);
        compactPanel.hidden = !compactPanel.hidden;
        compactButton.setAttribute(
            "aria-expanded",
            compactPanel.hidden ? "false" : "true",
        );
        compactButton.classList.toggle("is-active", !compactPanel.hidden);
    });

    // Measure the toolbar itself: the modal is capped at 1080px while the
    // standalone tab is full width, so viewport media queries would be wrong.
    const TOOLBAR_WIDE_MIN = 1180;
    const resizeObserver = new ResizeObserver(() => {
        setCompactToolbar(toolbar.clientWidth < TOOLBAR_WIDE_MIN);
    });
    resizeObserver.observe(toolbar);

    const status = element("div", "waxa-assets-status");
    const scroll = element("div", "waxa-assets-scroll");
    const grid = element("div", "waxa-assets-masonry");
    const emptyEl = element("div", "waxa-assets-empty", T.empty);
    emptyEl.hidden = true;
    scroll.append(grid, emptyEl);
    if (STANDALONE) {
        let lastTop = 0;
        let lastToggleAt = 0;
        scroll.addEventListener("scroll", () => {
            const cur = scroll.scrollTop || 0;
            const now = performance.now();
            if (now - lastToggleAt < 180) {
                lastTop = cur;
                return;
            }
            if (cur > lastTop + 10 && cur > 28 && !modal.classList.contains("is-header-hidden")) {
                modal.classList.add("is-header-hidden");
                lastToggleAt = now;
            } else if ((cur < lastTop - 10 || cur <= 8) && modal.classList.contains("is-header-hidden")) {
                modal.classList.remove("is-header-hidden");
                lastToggleAt = now;
            }
            lastTop = cur;
        }, { passive: true });
    }
    const browse = element("div", "waxa-assets-browse");
    const folderPanel = element("aside", "waxa-assets-folders");
    folderPanel.hidden = true;
    browse.append(scroll, folderPanel);

    // The header only earns its height at the top of the list: scrolling down
    // folds it away (leaving the toolbar), scrolling back up brings it in. A
    // threshold keeps a one-pixel jitter from flickering it.
    let lastScrollTop = 0;
    const HEAD_COLLAPSE_AFTER = 56;
    scroll.addEventListener(
        "scroll",
        () => {
            const top = scroll.scrollTop;
            if (top <= HEAD_COLLAPSE_AFTER) {
                modal.classList.remove("is-head-hidden");
            } else if (top > lastScrollTop + 6) {
                modal.classList.add("is-head-hidden");
            } else if (top < lastScrollTop - 6) {
                modal.classList.remove("is-head-hidden");
            }
            lastScrollTop = top;
        },
        { passive: true },
    );

    const footer = element("div", "waxa-assets-footer waxa-assets-results-footer");
    const pager = element("div", "waxa-assets-pager");
    const pagerCount = element("span", "waxa-assets-pagercount", "");
    const prevBtn = element("button", "waxa-assets-button", "‹ " + T.prevPage);
    const nextBtn = element("button", "waxa-assets-button", T.nextPage + " ›");
    const pageInput = element("input", "waxa-assets-pageinput");
    pageInput.type = "number";
    pageInput.min = "1";
    pageInput.value = "1";
    const pageTotal = element("span", "waxa-assets-pagetotal", "/ 1");
    prevBtn.type = "button";
    nextBtn.type = "button";
    pager.append(pagerCount, prevBtn, pageInput, pageTotal, nextBtn);
    footer.append(pager);

    // ------------------------------------------------------------- batch bar
    //
    // Sits directly under the toolbar and only shows up while something is
    // selected, so it never competes with the filters at rest.
    const batchBar = element("div", "waxa-assets-batchbar");
    batchBar.hidden = true;
    const batchCount = element("span", "waxa-assets-batchcount", "");
    const batchRating = buildSelect(
        batchRatingChoices(T),
        "",
        (value) => {
            if (!value) return;
            // Snap back to the neutral entry so the control never looks like a
            // statement about the current selection.
            batchRating.value = "";
            const first = batchRating.options[0];
            if (first) batchRating.title = first.textContent.trim();
            void batchRate(current, Number(value));
        },
        "",
    );
    // Digits rate the ticked tiles directly; the select is the visible form of
    // the same action, and its tooltip names the keys.
    batchRating.title = "0 – 5";
    const batchTagInput = element("input", "waxa-assets-input");
    batchTagInput.placeholder = T.batchTagPlaceholder;
    const batchTagButton = element("button", "waxa-assets-chip", T.batchTagAdd);
    batchTagButton.type = "button";
    const submitTags = () => {
        if (!batchTagInput.value.trim()) return;
        const value = batchTagInput.value;
        batchTagInput.value = "";
        void batchTag(current, value);
    };
    batchTagButton.addEventListener("click", submitTags);
    batchTagInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            submitTags();
        }
    });
    /**
     * A chip with a menu under it. The menu is position:fixed and placed from
     * the button's rect on open: the dialog clips its own overflow, so an
     * absolutely positioned menu inside the bar would never be seen.
     */
    const menuItem = (label, onSelect, hint, shortcut) => {
        const item = element("button", "waxa-assets-menu-item", label);
        item.type = "button";
        item.setAttribute("role", "menuitem");
        if (!onSelect) {
            item.disabled = true;
            if (hint) item.append(element("span", "waxa-assets-menu-hint", hint));
            return item;
        }
        // The key that fires this item, printed on its right edge: the batch
        // shortcuts stay discoverable instead of living only in a changelog.
        if (shortcut) item.append(element("span", "waxa-assets-kbd", shortcut));
        item.addEventListener("click", () => {
            onSelect();
        });
        return item;
    };

    const dropdowns = [];

    const makeDropdown = (label) => {
        const button = element("button", "waxa-assets-chip", label);
        button.type = "button";
        button.setAttribute("aria-haspopup", "menu");
        button.setAttribute("aria-expanded", "false");
        const menu = element("div", "waxa-assets-menu");
        menu.hidden = true;
        menu.setAttribute("role", "menu");
        const wrap = element("div", "waxa-assets-dropdown");
        wrap.hidden = true;
        wrap.append(button, menu);

        const close = () => {
            if (menu.hidden) return;
            menu.hidden = true;
            button.setAttribute("aria-expanded", "false");
            window.removeEventListener("scroll", onScroll, true);
            window.removeEventListener("resize", onScroll);
        };
        // The menu is fixed, so it has to be re-placed whenever anything scrolls
        // — including the batch bar panning itself under a thumb. Closing on any
        // scroll made the menu vanish the moment a phone tapped the chip.
        let placeFrame = 0;
        function onScroll() {
            if (menu.hidden || placeFrame) return;
            placeFrame = requestAnimationFrame(() => {
                placeFrame = 0;
                place();
            });
        }
        const place = () => {
            const rect = button.getBoundingClientRect();
            const width = menu.offsetWidth || 200;
            const height = menu.offsetHeight || 120;
            const left = Math.min(
                Math.max(8, rect.left),
                Math.max(8, window.innerWidth - width - 8),
            );
            let top = rect.bottom + 6;
            if (top + height > window.innerHeight - 8) {
                top = Math.max(8, rect.top - height - 6);
            }
            menu.style.left = `${Math.round(left)}px`;
            menu.style.top = `${Math.round(top)}px`;
        };
        const open = () => {
            for (const other of dropdowns) if (other !== api) other.close();
            menu.hidden = false;
            button.setAttribute("aria-expanded", "true");
            place();
            window.addEventListener("scroll", onScroll, true);
            window.addEventListener("resize", onScroll);
        };
        button.addEventListener("click", (event) => {
            event.stopPropagation();
            if (menu.hidden) open();
            else close();
        });
        const api = { wrap, button, menu, close };
        dropdowns.push(api);
        return api;
    };

    const quick = makeDropdown(T.quickEdit);
    quick.menu.append(
        menuItem(T.montageTitle, () => {
            quick.close();
            void openMontageDialog(current);
        }),
        menuItem(T.stitchVideo, () => {
            quick.close();
            void openStitchDialog(current);
        }, null, "S"),
    );

    const publish = makeDropdown(T.publish);
    const civitaiItem = menuItem(
        T.publishCivitai,
        civitaiEnabled()
            ? () => {
                  publish.close();
                  void publishSelectionToCivitai(current);
              }
            : null,
        T.publishCivitaiOff,
        "P",
    );
    const piclistItem = menuItem(
        T.publishPiclist,
        piclistEnabled()
            ? () => {
                  publish.close();
                  void uploadToPiclist(selectedAssets(current));
              }
            : null,
        T.publishPiclistOff,
        "U",
    );
    publish.menu.append(civitaiItem, piclistItem);
    publish.wrap.hidden = !civitaiEnabled() && !piclistEnabled();

    modal.addEventListener("click", (event) => {
        for (const dropdown of dropdowns) {
            if (dropdown.menu.hidden) continue;
            if (!dropdown.wrap.contains(event.target)) dropdown.close();
        }
    });
    /*
     * The file menu. Archive and delete used to be two permanent chips on the
     * bar, which made the destructive pair the most prominent thing there;
     * they belong one level down, next to the other file-level operations.
     */
    const files = makeDropdown(T.batchFiles);
    files.menu.append(
        menuItem(T.menuLoadWorkflow, () => {
            files.close();
            void sendSelectionWorkflow(current);
        }, null, "W"),
        menuItem(T.batchMove, () => {
            files.close();
            void openMoveDialog(current);
        }, null, "F"),
        menuItem(T.batchDownload, () => {
            files.close();
            batchDownload(current);
        }, null, "⇧D"),
        menuItem(T.batchRemove, () => {
            files.close();
            void batchDelete(current, false);
        }, null, "A"),
        menuItem(T.batchDeleteFile, () => {
            files.close();
            void batchDelete(current, true);
        }, null, "D"),
    );

    // makeDropdown starts hidden and nobody unhides it later: quick is shown by
    // paintSelection, publish below, and this one is never conditional at all.
    files.wrap.hidden = false;

    /*
     * Versions. Only assets of one kind can be takes of the same thing, so the
     * entries disable themselves rather than failing after the click: a mixed
     * selection has nothing sensible to group.
     */
    const versions = makeDropdown(T.versionMenu);
    const versionJoin = menuItem(T.versionJoin, () => {
        versions.close();
        void joinVersionSet(current);
    }, null, "V");
    const versionLeave = menuItem(T.versionLeave, () => {
        versions.close();
        void leaveVersionSet(current);
    });
    versions.menu.append(versionJoin, versionLeave);
    versions.wrap.hidden = false;

    /*
     * Projects. A video becomes a clip, and a clip is a window on a file, so
     * the menu stays one level deep: pick a project and a scene in the dialog.
     */
    const projects = makeDropdown(T.projectMenu);
    projects.menu.append(
        menuItem(T.projectAdd, () => {
            projects.close();
            void openProjectDialog(current);
        }, null, "M"),
        menuItem("设置用途分类…", () => {
            projects.close();
            openCategoryPickerDialog([...current.selected], current);
        }),
        menuItem("设置内容分级…", () => {
            projects.close();
            openContentRatingPickerDialog([...current.selected], current);
        }),
    );
    projects.wrap.hidden = false;

    const batchClear = element("button", "waxa-assets-chip", T.batchClear);
    batchClear.type = "button";
    batchClear.title = "Alt + A";
    batchClear.addEventListener("click", () => {
        current.selected.clear();
        paintSelection(current);
    });
    const batchTagGroup = element("div", "waxa-assets-batchgroup");
    batchTagGroup.append(batchTagInput, batchTagButton);
    const batchSelectAll = element("button", "waxa-assets-chip", T.selectAll);
    batchSelectAll.type = "button";
    batchSelectAll.title = "Ctrl / ⌘ + A";
    batchSelectAll.addEventListener("click", () => {
        for (const asset of current.items) current.selected.add(asset.id);
        paintSelection(current);
    });
    const closeMenus = () => {
        for (const dropdown of dropdowns) dropdown.close();
    };
    const menusOpen = () => dropdowns.some((dropdown) => !dropdown.menu.hidden);
    batchBar.append(
        batchCount,
        // Select all and clear selection are one control pair; keep them adjacent
        // so the inverse of what you just did is always next to it.
        batchSelectAll,
        batchClear,
        batchRating,
        batchTagGroup,
        quick.wrap,
        versions.wrap,
        projects.wrap,
        publish.wrap,
        files.wrap,
    );

    let projectFrame = null;
    let activeView = "assets";
    const switchView = (next, projectId = "", episodeId = "") => {
        if (next === "projects") {
            const targetHash = projectId
                ? (episodeId
                    ? `#/p/${encodeURIComponent(projectId)}/ep/${encodeURIComponent(episodeId)}`
                    : `#/p/${encodeURIComponent(projectId)}`)
                : "";
            if (STANDALONE) {
                window.location.href = `/waxa/projects${targetHash}`;
                return;
            }
            activeView = "projects";
            if (viewSelect) viewSelect.value = "projects";
            toolbar.hidden = true;
            batchBar.hidden = true;
            status.hidden = true;
            browse.hidden = true;
            footer.hidden = true;
            subtitle.hidden = true;
            const nextSrc = `/waxa/projects?embed=1${targetHash}`;
            if (!projectFrame) {
                projectFrame = element("iframe", "waxa-assets-project-frame");
                projectFrame.src = nextSrc;
                projectFrame.title = T.viewProjects;
                modal.append(projectFrame);
            } else if (projectId) {
                projectFrame.src = nextSrc;
            }
            projectFrame.hidden = false;
            return;
        }
        activeView = "assets";
        if (viewSelect) viewSelect.value = "assets";
        if (projectFrame) projectFrame.hidden = true;
        toolbar.hidden = false;
        browse.hidden = false;
        footer.hidden = false;
        subtitle.hidden = false;
        if (current.selected.size > 0) batchBar.hidden = false;
        scheduleMasonry(current);
    };
    if (viewSelect) viewSelect.addEventListener("change", () => switchView(viewSelect.value));

    // Project/episode scope chip: tells the user the grid is filtered and lets
    // them include project-public library assets or leave the scope.
    // Project/episode scope is read before the scope bar is built. It is only
    // meaningful on the dedicated page; the picker modal browses the whole
    // library, and scope is intentionally not part of persisted filters.
    const scope = options.standalone ? readScopeFromUrl() : null;
    let scopeBar = null;
    if (scope) {
        scopeBar = element("div", "waxa-assets-scope-bar");
        const label = scope.episodeId
            ? `单集资产 · ${scope.projectName ? `${scope.projectName} / ` : ""}${scope.episodeName || "当前单集"}`
            : `项目资产 · ${scope.projectName || "当前项目"}`;
        const text = element("span", "waxa-assets-scope-label", `🔗 ${label}`);
        scopeBar.append(text);
        if (scope.episodeId) {
            const publicLabel = element("label", "waxa-assets-scope-toggle");
            const checkbox = document.createElement("input");
            checkbox.type = "checkbox";
            checkbox.checked = scope.includePublic;
            checkbox.addEventListener("change", () => {
                window.location.href = scopeUrl(scope, { includePublic: checkbox.checked });
            });
            publicLabel.append(checkbox, document.createTextNode("包含项目公用资产"));
            scopeBar.append(publicLabel);
        }
        const exitBtn = element("button", "waxa-assets-scope-exit", "查看全部资产 ×");
        exitBtn.type = "button";
        exitBtn.addEventListener("click", () => {
            window.location.href = scopeUrl(scope, { clear: true });
        });
        scopeBar.append(exitBtn);
    }

    modal.append(header);
    if (scopeBar) modal.append(scopeBar);
    modal.append(toolbar, batchBar, status, browse, footer);
    backdrop.append(modal);
    document.body.append(backdrop);

    const savedFilters = loadSavedFilters();
    const current = {
        backdrop,
        modal,
        grid,
        scroll,
        emptyEl,
        status,
        scope,
        page: Math.max(1, Math.floor(Number(savedFilters.page) || 1)),
        // Explicit values from context menus (rating/tag/q) win over the
        // persisted session; everything else restores the last filter set.
        rating: options.rating ?? savedFilters.rating ?? "all",
        tag: options.tag || savedFilters.tag || "",
        q: options.q || savedFilters.q || "",
        sort: savedFilters.sort || "generated:desc",
        source: savedFilters.source || "media",
        folder: savedFilters.folder || "",
        folderRecursive: savedFilters.folderRecursive !== false,
        mediaType: savedFilters.mediaType || "all",
        category: savedFilters.category || "all",
        contentRating: savedFilters.contentRating || "all",
        color: savedFilters.color || "",
        colorAccuracy: Number.isFinite(Number(savedFilters.colorAccuracy))
            ? Number(savedFilters.colorAccuracy)
            : 70,
        versionMain: savedFilters.versionMain !== false,
        meta: Boolean(savedFilters.meta),
        workflow: Boolean(savedFilters.workflow),
        prompt: Boolean(savedFilters.prompt),
        after: savedFilters.after || "",
        before: savedFilters.before || "",
        items: [],
        total: 0,
        loading: false,
        selected: new Set(),
        anchorIndex: null,
        batchBar,
        batchCount,
        quickWrap: quick.wrap,
        versionJoin,
        versionLeave,
        closeMenus,
        menusOpen,
        fetchPage: null,
        refreshStats,
        reload: null,
        cleanup: null,
    };
    state.results = current;
    setCompactToolbar(toolbar.clientWidth < TOOLBAR_WIDE_MIN);
    current.compact = compactMode;

    // Column count follows the grid's own width: the folder sidebar and the
    // window both change it without a page-level media query noticing.
    const gridObserver = new ResizeObserver(() => scheduleMasonry(current));
    gridObserver.observe(grid);

    const updateFilterBadge = () => {
        let count = 0;
        // "Main versions only" is the default, so it only counts once switched off.
        if (!current.versionMain) count += 1;
        if (current.meta) count += 1;
        if (current.workflow) count += 1;
        if (current.prompt) count += 1;
        if (current.after || current.before) count += 1;
        if (current.tag) count += 1;
        if (current.resource) count += 1;
        filterButton.textContent = count
            ? `${T.filterButton} · ${T.filterActive.replace("{n}", String(count))}`
            : T.filterButton;
        filterButton.classList.toggle("is-active", count > 0);
        // The chip is hidden while the toolbar is compact, so the panel button
        // carries the same count in a badge; otherwise active filters become invisible.
        compactBadge.hidden = count === 0;
        compactBadge.textContent = String(count);
        compactButton.classList.toggle("has-filters", count > 0);
    };

    const persistFilters = () => {
        saveSavedFilters({
            q: current.q,
            sort: current.sort,
            rating: current.rating,
            source: current.source,
            folder: current.folder,
            folderRecursive: current.folderRecursive,
            mediaType: current.mediaType,
            category: current.category,
            contentRating: current.contentRating,
            color: current.color,
            colorAccuracy: current.colorAccuracy,
            versionMain: current.versionMain,
            meta: current.meta,
            workflow: current.workflow,
            prompt: current.prompt,
            after: current.after,
            before: current.before,
            tag: current.tag,
            page: current.page,
        });
    };

    const updatePager = () => {
        const pages = Math.max(1, Math.ceil((current.total || 0) / getPageSize()));
        pageInput.value = String(current.page);
        pageInput.max = String(pages);
        pageTotal.textContent = `/ ${pages}`;
        // The filtered total belongs next to the pager: it answers "how much of
        // the library am I looking at", which is a question about this page.
        pagerCount.textContent = T.count.replace("{n}", formatCount(current.total));
        prevBtn.disabled = current.page <= 1;
        nextBtn.disabled = current.page >= pages;
    };

    const goToPage = (value) => {
        const pages = Math.max(1, Math.ceil((current.total || 0) / getPageSize()));
        const page = Math.min(pages, Math.max(1, Number(value) || 1));
        if (page === current.page && current.items.length) return;
        void current.fetchPage(page);
    };

    const runFilters = () => {
        current.q = search.value.trim();
        current.tag = tagInput.value.trim();
        current.after = afterInput.value || "";
        current.before = beforeInput.value || "";
        // In compact mode the popover *is* the panel's body, so hiding it would
        // blank the panel; close the panel instead.
        if (compactMode) {
            compactPanel.hidden = true;
            compactButton.classList.remove("is-active");
            compactButton.setAttribute("aria-expanded", "false");
        } else {
            popover.hidden = true;
        }
        updateFilterBadge();
        void current.fetchPage(1);
    };

    filterButton.addEventListener("click", (event) => {
        stop(event);
        popover.hidden = !popover.hidden;
    });
    applyFilters.addEventListener("click", runFilters);

    /*
     * The title is the way home within the manager itself: clear the search box,
     * the metadata boxes, the dates, the tags and every pill, drop the folder
     * filter, page back to one. Nothing on disk is touched — this is the view
     * the manager opens with, not a reset of the library.
     */
    const resetView = () => {
        search.value = "";
        tagInput.value = "";
        afterInput.value = "";
        beforeInput.value = "";
        for (const box of [versionBox, metaBox, workflowBox, promptBox]) {
            const input = box.querySelector("input");
            if (input) input.checked = false;
        }
        versionBox.querySelector("input").checked = true;
        sortSelect.value = "generated:desc";
        ratingSelect.value = "all";
        sourceSelect.value = "media";
        typeSelect.value = "all";
        categorySelect.value = "all";
        contentRatingSelect.value = "all";
        colorFilter.setState("", 70);
        folderRootSelect.value = "output";
        Object.assign(current, {
            q: "",
            tag: "",
            resource: "",
            resourceType: "",
            rating: "all",
            sort: "generated:desc",
            source: "media",
            mediaType: "all",
            category: "all",
            contentRating: "all",
            color: "",
            colorAccuracy: 70,
            versionMain: true,
            meta: false,
            workflow: false,
            prompt: false,
            after: "",
            before: "",
            folder: "",
            folderRecursive: true,
            page: 1,
        });
        fs.root = "output";
        fs.path = "";
        fs.expanded.clear();
        fs.cache.clear();
        paintFolderPath();
        if (!folderPanel.hidden) void paintFolders();
        current.selected.clear();
        paintSelection(current);
        popover.hidden = true;
        compactPanel.hidden = true;
        compactButton.classList.remove("is-active");
        compactButton.setAttribute("aria-expanded", "false");
        scroll.scrollTop = 0;
        modal.classList.remove("is-head-hidden");
        updateFilterBadge();
        persistFilters();
        void current.fetchPage(1);
    };
    current.filterByTag = (tag) => {
        if (!tag) return;
        if (activeView !== "assets") switchView("assets");
        tagInput.value = tag;
        popover.hidden = true;
        compactPanel.hidden = true;
        compactButton.classList.remove("is-active");
        compactButton.setAttribute("aria-expanded", "false");
        runFilters();
    };
    current.filterByResource = (resourceName, resourceType = "") => {
        if (!resourceName) return;
        if (activeView !== "assets") switchView("assets");
        current.resource = resourceName;
        current.resourceType = resourceType || "";
        popover.hidden = true;
        compactPanel.hidden = true;
        compactButton.classList.remove("is-active");
        compactButton.setAttribute("aria-expanded", "false");
        updateFilterBadge();
        void current.fetchPage(1);
    };
    current.openProject = (projectId, episodeId = "") => {
        if (projectId) switchView("projects", projectId, episodeId);
    };

    title.classList.add("is-home");
    title.title = T.resultsTitleHome;
    title.tabIndex = 0;
    title.setAttribute("role", "button");
    title.addEventListener("click", resetView);
    title.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        resetView();
    });
    clearFilters.addEventListener("click", () => {
        versionBox.querySelector("input").checked = true;
        current.versionMain = true;
        metaBox.querySelector("input").checked = false;
        workflowBox.querySelector("input").checked = false;
        promptBox.querySelector("input").checked = false;
        current.meta = false;
        current.workflow = false;
        current.prompt = false;
        afterInput.value = "";
        beforeInput.value = "";
        tagInput.value = "";
        runFilters();
    });
    search.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            runFilters();
        }
    });
    tagInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            runFilters();
        }
    });
    const onMarqueeDown = (event) => startMarquee(current, event);
    scroll.addEventListener("pointerdown", onMarqueeDown);
    prevBtn.addEventListener("click", () => goToPage(current.page - 1));
    nextBtn.addEventListener("click", () => goToPage(current.page + 1));
    pageInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            goToPage(pageInput.value);
        }
    });
    pageInput.addEventListener("change", () => goToPage(pageInput.value));

    const onDocDown = (event) => {
        if (!compactMode && !popover.hidden && !filterWrap.contains(event.target)) {
            popover.hidden = true;
        }
        if (!compactPanel.hidden && !compactWrap.contains(event.target)) {
            compactPanel.hidden = true;
            compactButton.classList.remove("is-active");
            compactButton.setAttribute("aria-expanded", "false");
        }
        if (state.cardMenu && !event.target.closest(".waxa-assets-menu")) {
            closeCardMenu();
        }
    };
    document.addEventListener("pointerdown", onDocDown, true);

    /*
     * Batch shortcuts. The grid owns no text field, so a bare letter is free to
     * act on the ticked tiles — but only while this dialog is the one on screen
     * and no overlay sits above it. Letters follow the surfaces that already had
     * them: the timeline (A archive, D delete) and the detail view (P publish,
     * U upload, 0-5 rate). Two keys are list-only on purpose: M means "move into
     * a project" here, so the folder move takes the adjacent F that the detail
     * view does not use.
     */
    const selectAllTiles = () => {
        for (const asset of current.items) current.selected.add(asset.id);
        paintSelection(current);
    };
    const clearTiles = () => {
        current.selected.clear();
        paintSelection(current);
    };
    const batchKeyActions = {
        a: () => void batchArchive(current),
        d: () => void batchWipe(current),
        delete: () => void batchWipe(current),
        // Backspace deletes in the lightbox too; keep one key set everywhere.
        backspace: () => void batchWipe(current),
        m: () => void openProjectDialog(current),
        f: () => void openMoveDialog(current),
        v: () => void joinVersionSet(current),
        // Civitai takes one post per asset, so P publishes the first still of
        // the selection and says so; without it, the same key falls back to the
        // PicList upload rather than doing nothing.
        p: () =>
            civitaiEnabled()
                ? void publishSelectionToCivitai(current)
                : void uploadToPiclist(selectedAssets(current)),
        u: () => void uploadToPiclist(selectedAssets(current)),
        s: () => void openStitchDialog(current),
        // A graph replaces the canvas, so W sends one and says the rest stayed.
        w: () => void sendSelectionWorkflow(current),
    };
    const batchShortcutBlocked = () =>
        Boolean(
            state.results !== current ||
                state.lightbox ||
                state.tagDialog ||
                state.moveDialog ||
                state.projectDialog ||
                state.montageDialog ||
                state.stitchDialog ||
                state.organizeDialog ||
                state.cardMenu ||
                current.menusOpen?.(),
        );
    const onBatchKeyDown = (event) => {
        if (event.defaultPrevented || event.repeat) return;
        if (batchShortcutBlocked()) return;
        const node = event.target;
        if (
            node &&
            (node.tagName === "INPUT" ||
                node.tagName === "TEXTAREA" ||
                node.tagName === "SELECT" ||
                node.isContentEditable)
        ) {
            return;
        }
        const key = String(event.key || "");
        const lower = key.toLowerCase();
        const chord = event.ctrlKey || event.metaKey;

        if (chord && !event.altKey && !event.shiftKey && lower === "a") {
            event.preventDefault();
            selectAllTiles();
            return;
        }
        if (event.altKey && !chord && !event.shiftKey && lower === "a") {
            event.preventDefault();
            clearTiles();
            return;
        }
        if (event.shiftKey && !chord && !event.altKey && lower === "d") {
            event.preventDefault();
            event.stopPropagation();
            batchDownload(current);
            return;
        }
        // Everything below is a plain key; a chord belongs to the browser
        // (Ctrl+P print, Ctrl+S save page).
        if (chord || event.altKey || event.shiftKey) return;
        if (!current.selected.size) return;
        if (/^[0-5]$/.test(key)) {
            event.preventDefault();
            void batchRate(current, Number(key));
            return;
        }
        const action = batchKeyActions[lower];
        if (!action) return;
        event.preventDefault();
        action();
    };
    document.addEventListener("keydown", onBatchKeyDown, true);

    current.cleanup = () => {
        document.removeEventListener("keydown", onBatchKeyDown, true);
        document.removeEventListener("pointerdown", onDocDown, true);
        scroll.removeEventListener("pointerdown", onMarqueeDown);
        resizeObserver.disconnect();
        gridObserver.disconnect();
        if (current.masonryFrame) cancelAnimationFrame(current.masonryFrame);
        closeCardMenu();
    };

    // --------------------------------------------------------------- folders
    //
    // Lazy tree over the same three roots the query API filters by. Selecting a
    // folder narrows the grid; "include subfolders" decides whether the query
    // prefix is recursive or only matches files directly inside that folder.
    const fs = {
        open: false,
        root: "output",
        path: "",
        includeSub: true,
        expanded: new Set(),
        cache: new Map(),
    };

    const folderHead = element("div", "waxa-assets-folder-head");
    folderHead.append(element("h3", "", T.folderToggle));
    const folderClose = element("button", "waxa-assets-folder-close", "×");
    folderClose.type = "button";
    folderClose.setAttribute("aria-label", T.close);
    folderClose.addEventListener("click", () => toggleFolder(false));
    folderHead.append(folderClose);

    const folderControls = element("div", "waxa-assets-folder-controls");
    const folderRootSelect = buildSelect(
        [
            ["output", () => T.sourceOutput],
            ["input", () => T.sourceInput],
            ["temp", () => T.sourceTemp],
        ],
        "output",
        (value) => {
            fs.root = value;
            resetFolderRoot();
        },
        "",
    );
    folderRootSelect.classList.add("waxa-assets-folder-root");
    const folderSubBox = checkboxRow(T.folderIncludeSub, true, (on) => {
        fs.includeSub = on;
        if (current.folder) {
            current.folderRecursive = on;
            void current.fetchPage(1);
        }
    });
    folderControls.append(folderRootSelect, folderSubBox);

    const folderPathBar = element("div", "waxa-assets-folder-path");
    const folderTree = element("div", "waxa-assets-folder-tree");
    folderPanel.append(folderHead, folderControls, folderPathBar, folderTree);

    function toggleFolder(open) {
        fs.open = open === undefined ? !fs.open : open;
        folderPanel.hidden = !fs.open;
        folderButton.classList.toggle("is-active", fs.open);
        if (!fs.open) return;
        if (["output", "input", "temp"].includes(current.source)) {
            fs.root = current.source;
            folderRootSelect.value = fs.root;
        }
        paintFolderPath();
        void paintFolders();
    }

    function folderKey(path) {
        return `${fs.root}:${path}`;
    }

    async function folderPayload(path) {
        const key = folderKey(path);
        if (fs.cache.has(key)) return fs.cache.get(key);
        const params = new URLSearchParams({ root: fs.root, path });
        const payload = await apiJson(
            `/waxa/assets/folders?${params.toString()}`,
        ).catch(() => null);
        if (payload) fs.cache.set(key, payload);
        return payload;
    }

    function resetFolderRoot() {
        fs.path = "";
        fs.cache.clear();
        fs.expanded.clear();
        current.folder = "";
        if (current.source !== fs.root) {
            current.source = fs.root;
            sourceSelect.value = fs.root;
        }
        paintFolderPath();
        if (!folderPanel.hidden) void paintFolders();
        void current.fetchPage(1);
    }

    function selectFolder(path) {
        current.folder = path;
        current.folderRecursive = fs.includeSub;
        fs.path = path;
        if (current.source !== fs.root) {
            current.source = fs.root;
            sourceSelect.value = fs.root;
        }
        paintFolderPath();
        void paintFolders();
        void current.fetchPage(1);
    }

    function paintFolderPath() {
        folderPathBar.replaceChildren();
        const all = element("button", "waxa-assets-folder-crumb", T.folderAll);
        all.type = "button";
        all.classList.toggle("is-active", !current.folder);
        all.addEventListener("click", () => {
            current.folder = "";
            fs.path = "";
            paintFolderPath();
            void paintFolders();
            void current.fetchPage(1);
        });
        folderPathBar.append(all);
        let accumulated = "";
        for (const part of current.folder ? current.folder.split("/") : []) {
            accumulated = accumulated ? `${accumulated}/${part}` : part;
            const target = accumulated;
            const crumb = element("button", "waxa-assets-folder-crumb", part);
            crumb.type = "button";
            crumb.addEventListener("click", () => selectFolder(target));
            folderPathBar.append(crumb);
        }
    }

    function renderFolderLevel(host, payload, depth) {
        for (const folder of payload.folders || []) {
            const row = element("div", "waxa-assets-folder-row");
            row.style.paddingLeft = `${6 + depth * 14}px`;
            if (folder.path === current.folder) row.classList.add("is-active");
            const expanded = fs.expanded.has(folder.path);
            const twisty = element(
                "button",
                "waxa-assets-folder-twisty",
                folder.has_children ? (expanded ? "▾" : "▸") : "",
            );
            twisty.type = "button";
            twisty.disabled = !folder.has_children;
            if (folder.has_children) {
                twisty.addEventListener("click", async (event) => {
                    stop(event);
                    if (fs.expanded.has(folder.path)) {
                        fs.expanded.delete(folder.path);
                    } else {
                        fs.expanded.add(folder.path);
                        await folderPayload(folder.path);
                    }
                    void paintFolders();
                });
            }
            const name = element("button", "waxa-assets-folder-name", folder.name);
            name.type = "button";
            name.title = folder.path;
            name.addEventListener("click", () => selectFolder(folder.path));
            const count = element(
                "span",
                "waxa-assets-folder-count",
                T.folderFiles.replace("{n}", String(folder.files ?? 0)),
            );
            row.append(twisty, name, count);
            host.append(row);
            if (expanded) {
                const child = fs.cache.get(folderKey(folder.path));
                if (child) renderFolderLevel(host, child, depth + 1);
            }
        }
    }

    async function paintFolders() {
        const token = (fs.token = (fs.token || 0) + 1);
        folderTree.replaceChildren(
            element("div", "waxa-assets-folder-empty", T.folderLoading),
        );
        const payload = await folderPayload("");
        if (token !== fs.token) return;
        folderTree.replaceChildren();
        if (!payload || payload.error || !(payload.folders || []).length) {
            folderTree.append(
                element("div", "waxa-assets-folder-empty", T.folderEmpty),
            );
        } else {
            renderFolderLevel(folderTree, payload, 0);
        }
        paintFolderPath();
    }

    folderButton.addEventListener("click", () => toggleFolder());
    paintFolderPath();

    current.fetchPage = async (page = 1) => {
        // Last request wins: rapid filter/page changes must not be dropped and
        // a slow earlier response must not overwrite a newer one.
        const token = (current.token = (current.token || 0) + 1);
        current.loading = true;
        current.page = page;
        status.dataset.kind = "info";
        // Paging keeps the old grid on screen; only a cold load needs the hint,
        // and only then does the row cost a layout shift.
        status.textContent = current.items.length ? "" : T.loading;
        try {
            const pageSize = getPageSize();
            const params = new URLSearchParams();
            params.set("limit", String(pageSize));
            params.set("offset", String((page - 1) * pageSize));
            const [sortKey, order] = current.sort.split(":");
            params.set("sort", sortKey);
            params.set("order", order);
            params.set("source", current.source);
            params.set("media_type", current.mediaType);
            if (current.versionMain) params.set("version", "main");
            if (current.rating !== "all") params.set("rating", current.rating);
            if (current.category && current.category !== "all") params.set("category", current.category);
            if (current.contentRating && current.contentRating !== "all") {
                params.set("content_rating", current.contentRating);
            }
            if (current.color) {
                params.set("color", current.color);
                params.set("color_accuracy", String(current.colorAccuracy ?? 70));
            }
            if (current.q) params.set("q", current.q);
            if (current.tag) params.set("tags", current.tag);
            if (current.resource) {
                params.set("resource", current.resource);
                if (current.resourceType) params.set("resource_type", current.resourceType);
            }
            if (current.meta) params.set("has_meta", "1");
            if (current.workflow) params.set("has_workflow", "1");
            if (current.prompt) params.set("has_prompt", "1");
            if (current.after) params.set("after", current.after);
            if (current.before) params.set("before", current.before);
            if (current.folder) {
                params.set("folder", current.folder);
                params.set(
                    "folder_recursive",
                    current.folderRecursive ? "1" : "0",
                );
            }
            if (current.scope?.projectId) {
                params.set("scope_project_id", current.scope.projectId);
                if (current.scope.episodeId) {
                    params.set("scope_episode_id", current.scope.episodeId);
                }
                if (current.scope.includePublic) {
                    params.set("scope_include_public", "1");
                }
            }

            const url = `/waxa/assets/query?${params.toString()}`;
            let payload;
            try {
                payload = await apiJson(url);
            } catch (error) {
                // A server restart (or a transient network drop) surfaces as a
                // bare TypeError; one silent retry beats a scary red "Failed to
                // fetch" for a filter click.
                if (!(error instanceof TypeError)) throw error;
                status.textContent = T.networkRetry;
                await new Promise((resolve) => window.setTimeout(resolve, 800));
                payload = await apiJson(url);
            }
            if (token !== current.token) return;
            current.items = payload?.assets || [];
            if (payload?.total != null) current.total = Number(payload.total);
            // A restored page can point past the end after deletions; step back
            // to the last real page instead of showing an empty grid.
            const pages = Math.max(1, Math.ceil((current.total || 0) / getPageSize()));
            if (!current.items.length && page > pages) {
                return void current.fetchPage(pages);
            }
            // A new page replaces every tile, so a selection cannot survive it.
            current.selected.clear();
            current.anchorIndex = null;
            renderResultCards(current);
            paintSelection(current);
            updatePager();
            persistFilters();
            // The row only exists for messages now; the count moved into the
            // pager, where it sits next to what it describes.
            status.dataset.kind = "info";
            if (current.resource) {
                const lbl = current.resourceType === "lora" ? "LoRA" : "底模";
                const clearBtn = element("button", "waxa-assets-linkbtn", " × 清除");
                clearBtn.type = "button";
                clearBtn.addEventListener("click", () => {
                    current.resource = "";
                    current.resourceType = "";
                    updateFilterBadge();
                    void current.fetchPage(1);
                });
                status.replaceChildren(
                    document.createTextNode(`已按 ${lbl} 筛选：${current.resource}`),
                    clearBtn,
                );
            } else {
                status.textContent = "";
            }
        } catch (error) {
            if (token !== current.token) return;
            if (error.status === 409 && error.payload?.error === "index_missing") {
                status.dataset.kind = "info";
                status.textContent = T.indexStart;
                await buildWorkflowIndex(status, () => void current.fetchPage(1));
                return;
            }
            status.dataset.kind = "error";
            status.textContent = error.message || String(error);
            toast("error", T.failed, error.message || String(error));
        } finally {
            if (token === current.token) current.loading = false;
        }
    };
    current.reload = (reset = false) => {
        // Removals change the totals too, so keep the header sentence honest.
        void current.refreshStats?.();
        return current.fetchPage(reset ? 1 : current.page || 1);
    };

    const onKeyDown = (event) => {
        if (event.key !== "Escape") return;
        if (state.cardMenu) {
            closeCardMenu();
            return;
        }
        if (!compactMode && !popover.hidden) {
            popover.hidden = true;
            return;
        }
        if (!compactPanel.hidden) {
            compactPanel.hidden = true;
            compactButton.classList.remove("is-active");
            compactButton.setAttribute("aria-expanded", "false");
            return;
        }
        // Escape drops the selection before it closes the whole view.
        if (current.selected.size) {
            current.selected.clear();
            paintSelection(current);
            return;
        }
        // The dedicated page has nowhere to go back to; closing the dialog
        // would leave an empty document.
        if (standalone && STANDALONE) return;
        event.stopPropagation();
        closeResults();
    };
    modal.addEventListener("keydown", onKeyDown);
    backdrop.addEventListener("click", (event) => {
        if (event.target !== backdrop) return;
        if (standalone && STANDALONE) return;
        closeResults();
    });

    // Restore persisted filter values into the controls. Programmatic value
    // assignment does not fire "change", so the handlers (which reset folder
    // state etc.) are not triggered; we sync the folder root explicitly.
    search.value = current.q;
    sortSelect.value = current.sort;
    ratingSelect.value = current.rating;
    sourceSelect.value = current.source;
    typeSelect.value = current.mediaType;
    categorySelect.value = current.category || "all";
    contentRatingSelect.value = current.contentRating || "all";
    colorFilter.setState(current.color || "", current.colorAccuracy ?? 70);
    metaBox.querySelector("input").checked = current.meta;
    versionBox.querySelector("input").checked = current.versionMain;
    workflowBox.querySelector("input").checked = current.workflow;
    promptBox.querySelector("input").checked = current.prompt;
    afterInput.value = current.after;
    beforeInput.value = current.before;
    tagInput.value = current.tag;
    if (["output", "input", "temp"].includes(current.source)) {
        fs.root = current.source;
        folderRootSelect.value = current.source;
    }
    fs.path = current.folder || "";
    fs.includeSub = current.folderRecursive;
    folderSubBox.querySelector("input").checked = current.folderRecursive;
    paintFolderPath();

    updateFilterBadge();
    const targetAssetId = new URLSearchParams(window.location.search).get("asset");
    if (targetAssetId) {
        // Keep the ?asset= param in the URL so a refresh reopens the same detail;
        // this opening is a restore, so it does not push an extra history entry.
        void current.fetchPage(1).then(() => {
            const idx = current.items.findIndex((it) => it.id === targetAssetId);
            if (idx >= 0) openLightbox(current, idx, { restored: true });
        });
    } else {
        // Resume where the last session stopped; the page number is clamped by the
        // fetch itself if the library shrank in the meantime.
        void current.fetchPage(current.page);
    }
}

function closeOrganizeDialog() {
    if (!state.organizeDialog) return;
    state.organizeDialog.backdrop.remove();
    state.organizeDialog = null;
}

async function loadOrganizeConfig() {
    try {
        return await apiJson("/waxa/organize/config");
    } catch {
        return null;
    }
}

function organizeRequest(path, payload) {
    return apiJson(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
}

/**
 * Stitching selection. The sheet follows the order on screen, not the order the
 * ticks were made in: the grid is what the eye already sees.
 */
function montageChoices() {
    return [
        ["auto", T.montageAuto],
        ["rows", T.montageRows],
        ["cols", T.montageCols],
    ];
}

function selectedAssets(current) {
    if (!current) return [];
    return current.items.filter((asset) => current.selected.has(asset.id));
}

/** Stills only: a video in the selection cannot go into a sheet. */
function montageTargets(current) {
    return selectedAssets(current).filter((asset) => asset.kind !== "video" && asset.kind !== "audio");
}

/**
 * The entry stays visible as soon as anything is selected. Hiding it when the
 * count is off (one image, or eleven) just makes the feature look missing; the
 * dialog says why instead. Videos count too — the menu holds both stitches, and
 * a menu that vanishes on a video-only selection reads as a broken button.
 */
function hasEditEntry(current) {
    if (!current || !current.selected.size) return false;
    return (
        montageTargets(current).length > 0 || stitchTargets(current).length > 0
    );
}

function closeMontageDialog() {
    if (!state.montageDialog) return;
    state.montageDialog.backdrop.remove();
    state.montageDialog = null;
}

async function openMontageDialog(current) {
    const picked = montageTargets(current);
    if (picked.length < 2) {
        toast("info", T.montageNeedTwo, "");
        return;
    }
    if (picked.length > MONTAGE_MAX) {
        toast(
            "info",
            T.montageTooMany.replace("{max}", String(MONTAGE_MAX)).replace(
                "{n}",
                String(picked.length),
            ),
            "",
        );
        return;
    }
    closeMontageDialog();
    closeTagDialog();

    const backdrop = element("div", "waxa-assets-backdrop");
    const modal = element("div", "waxa-assets-modal waxa-assets-small");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");

    const header = element("header", "waxa-assets-header");
    const heading = element("div", "waxa-assets-heading");
    heading.append(
        element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
        element("h2", "", T.montageTitle),
        element(
            "p",
            "waxa-assets-subtitle",
            T.montageSubtitle.replace("{n}", String(picked.length)),
        ),
    );
    const close = element("button", "waxa-assets-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", T.close);
    close.addEventListener("click", closeMontageDialog);
    header.append(heading, close);

    const body = element("div", "waxa-assets-body waxa-assets-organize");
    const status = element("div", "waxa-assets-status");
    const footer = element("footer", "waxa-assets-footer");

    const say = (kind, text) => {
        status.dataset.kind = kind;
        status.textContent = text;
    };

    let mode = "auto";
    const modeSelect = buildSelect(montageChoices(), "auto", (value) => {
        mode = value || "auto";
        countInput.disabled = mode === "auto";
    });
    const countInput = element("input", "waxa-assets-input waxa-assets-ageinput");
    countInput.type = "number";
    countInput.min = "1";
    countInput.max = String(MONTAGE_MAX);
    countInput.value = "2";
    countInput.disabled = true;

    const gapInput = element("input", "waxa-assets-input waxa-assets-ageinput");
    gapInput.type = "number";
    gapInput.min = "0";
    gapInput.max = "200";
    gapInput.value = "0";

    // Long edge rather than a pixel budget: the sheet's shape depends on the
    // layout, so "6 MP" would leave people guessing what they actually get.
    const edgeInput = element("input", "waxa-assets-input waxa-assets-ageinput");
    edgeInput.type = "number";
    edgeInput.min = "512";
    edgeInput.max = String(MONTAGE_MAX_EDGE);
    edgeInput.step = "64";
    edgeInput.value = "";
    edgeInput.placeholder = T.montageEdgeAuto;

    const borderInput = element("input", "waxa-assets-input waxa-assets-ageinput");
    borderInput.type = "number";
    borderInput.min = "0";
    borderInput.max = "400";
    borderInput.value = "0";

    const colorInput = element("input", "waxa-assets-input");
    colorInput.type = "color";
    colorInput.value = "#ffffff";
    colorInput.className = "waxa-assets-colorinput";

    let transparent = false;
    const transparentBox = checkboxRow(T.montageTransparent, false, (value) => {
        transparent = value;
        colorInput.disabled = value;
    });

    let fit = "contain";
    const fitSelect = buildSelect(
        [
            ["contain", T.montageFitContain],
            ["cover", T.montageFitCover],
        ],
        "contain",
        (value) => {
            fit = value === "cover" ? "cover" : "contain";
        },
    );

    let titles = false;
    const titlesBox = checkboxRow(T.montageTitles, false, (value) => {
        titles = value;
    });
    const mainTitle = element("input", "waxa-assets-input");
    mainTitle.placeholder = T.montageMainTitlePlaceholder;
    mainTitle.maxLength = 80;

    body.append(
        editorField(T.montageLayout, modeSelect),
        editorField(T.montageCount, countInput, T.montageCountHint),
        editorField(T.montageEdge, edgeInput, T.montageEdgeHint),
        editorField(T.montageBorder, borderInput),
        editorField(T.montageGap, gapInput),
        editorField(T.montageBackground, colorInput),
        transparentBox,
        editorField(T.montageFit, fitSelect),
        titlesBox,
        editorField(T.montageMainTitle, mainTitle),
        status,
    );

    const cancel = element("button", "waxa-assets-button", T.cancel);
    cancel.type = "button";
    cancel.addEventListener("click", closeMontageDialog);
    const build = element("button", "waxa-assets-button primary", T.montageBuild);
    build.type = "button";
    footer.append(cancel, build);

    modal.append(header, body, footer);
    backdrop.append(modal);
    document.body.append(backdrop);
    state.montageDialog = { backdrop, modal };

    backdrop.addEventListener("click", (event) => {
        if (event.target === backdrop) closeMontageDialog();
    });

    build.addEventListener("click", async () => {
        if (build.disabled) return;
        build.disabled = true;
        build.textContent = T.montageWorking;
        say("info", T.montageWorking);
        try {
            const count = Math.max(1, Number(countInput.value) || 2);
            const result = await apiJson("/waxa/montage", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    ids: picked.map((asset) => asset.id),
                    layout: {
                        mode,
                        rows: mode === "rows" ? count : 0,
                        cols: mode === "cols" ? count : 0,
                    },
                    gap: Math.max(0, Number(gapInput.value) || 0),
                    border: Math.max(0, Number(borderInput.value) || 0),
                    long_edge: Math.max(0, Number(edgeInput.value) || 0),
                    background: colorInput.value || "#ffffff",
                    transparent,
                    fit,
                    titles,
                    main_title: mainTitle.value.trim(),
                }),
            });
            const size = `${result.width} × ${result.height}`;
            toast("success", T.montageDone, `${result.filename} · ${size}`);
            if (result.notes?.length) {
                console.info("[waxa-assets] montage notes:", result.notes);
            }
            closeMontageDialog();
            // The sheet is registered as an asset, so the totals move.
            void current?.refreshStats?.();
            void current?.reload?.();
        } catch (error) {
            say("error", error.message || String(error));
        } finally {
            build.disabled = false;
            build.textContent = T.montageBuild;
        }
    });
}

// ------------------------------------------------------------------ video stitch

/*
 * The editor plays the trimmed sequence straight from the original files; the
 * server only learns about the cuts when a file is asked for. Trimming therefore
 * costs no round trip, and the preview stays as fast as the local disk.
 */
const STITCH_MAX = 20;
const STITCH_MIN_CLIP = 0.2;
const STITCH_MAX_EDGE = 3840;

function stitchTargets(current) {
    return selectedAssets(current).filter((asset) => asset.kind === "video");
}

/** One clip on the timeline, from the probe facts about its file. */
function clipFrom(asset, info) {
    return {
        asset,
        id: asset.id,
        name: info.name || asset.name || "",
        duration: info.duration,
        width: info.width || 0,
        height: info.height || 0,
        fps: info.fps || 24,
        hasAudio: Boolean(info.has_audio),
        in: 0,
        out: info.duration,
    };
}

/** 0:03.2 — the timeline only needs seconds at a glance. */
function clockText(seconds) {
    const value = Math.max(0, Number(seconds) || 0);
    const minutes = Math.floor(value / 60);
    const rest = value - minutes * 60;
    return `${minutes}:${rest.toFixed(1).padStart(4, "0")}`;
}

function closeStitchDialog() {
    const open = state.stitchDialog;
    if (!open) return;
    state.stitchDialog = null;
    open.destroy();
}

async function openStitchDialog(current) {
    const selection = stitchTargets(current);
    if (selection.length < 2) {
        toast("info", T.stitchNeedTwo, "");
        return;
    }
    if (selection.length > STITCH_MAX) {
        toast(
            "info",
            T.stitchTooMany
                .replace("{max}", String(STITCH_MAX))
                .replace("{n}", String(selection.length)),
            "",
        );
        return;
    }
    closeStitchDialog();
    closeMontageDialog();
    closeTagDialog();

    let probed = null;
    try {
        probed = await apiJson("/waxa/video/probe", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids: selection.map((asset) => asset.id) }),
        });
    } catch (error) {
        toast("error", T.stitchTitle, error.message || String(error));
        return;
    }

    const facts = new Map((probed?.clips || []).map((clip) => [clip.id, clip]));
    const clips = [];
    for (const asset of selection) {
        const info = facts.get(asset.id);
        if (!info || !(info.duration > 0)) continue;
        clips.push(clipFrom(asset, info));
    }
    if (clips.length < 2) {
        toast("info", T.stitchNeedTwo, "");
        return;
    }

    const backdrop = element("div", "waxa-assets-backdrop");
    const modal = element("div", "waxa-assets-modal waxa-assets-stitch");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");

    const header = element("header", "waxa-assets-header");
    const heading = element("div", "waxa-assets-heading");
    const subtitle = element("p", "waxa-assets-subtitle");
    heading.append(
        element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
        element("h2", "", T.stitchTitle),
        subtitle,
    );
    const closeButton = element("button", "waxa-assets-close", "×");
    closeButton.type = "button";
    closeButton.setAttribute("aria-label", T.close);
    closeButton.addEventListener("click", closeStitchDialog);
    header.append(heading, closeButton);

    const stage = element("div", "waxa-stitch-stage");
    const video = element("video", "waxa-stitch-video");
    // No native controls: their scrub bar is the length of one source file,
    // which reads as a lie about where we are in the cut.
    video.controls = false;
    video.playsInline = true;
    video.preload = "auto";
    const badge = element("div", "waxa-stitch-badge");
    stage.append(video, badge);

    const transport = element("div", "waxa-stitch-transport");
    const playButton = element("button", "waxa-stitch-play", "▶");
    playButton.type = "button";
    playButton.title = T.stitchPlay;
    playButton.setAttribute("aria-label", T.stitchPlay);
    const rewindButton = element("button", "waxa-stitch-rewind", "⏮");
    rewindButton.type = "button";
    rewindButton.title = T.stitchRewind;
    rewindButton.setAttribute("aria-label", T.stitchRewind);
    const clock = element("span", "waxa-stitch-clock");
    const tip = element("span", "waxa-stitch-tip", T.stitchTip);
    transport.append(playButton, rewindButton, clock, tip);

    const edit = element("div", "waxa-stitch-edit");
    const track = element("div", "waxa-stitch-track");
    const list = element("div", "waxa-stitch-clips");
    track.append(list);
    const settings = element("div", "waxa-stitch-settings");
    settings.hidden = true;
    edit.append(track, settings);

    /*
     * The sheet covers the strip, and on a short window the strip is all the
     * room there is — which left the form as a letterbox slit with the picture
     * still owning the screen. Opening it therefore gives the stage back some
     * height (CSS `.is-settings`), so the form is what you are looking at.
     */
    const setSettingsOpen = (open) => {
        settings.hidden = !open;
        modal.classList.toggle("is-settings", open);
    };

    const status = element("div", "waxa-stitch-status");
    status.hidden = true;
    const footer = element("footer", "waxa-assets-footer");

    const view = { clips, index: 0 };
    const rows = [];
    let sizeChoice = 0;
    let fitChoice = "contain";
    let fpsChoice = 0;
    let keepAudio = clips.some((clip) => clip.hasAudio);

    const say = (kind, text) => {
        status.hidden = !text;
        status.dataset.kind = kind;
        status.textContent = text;
    };

    // ---------------------------------------------------------------- preview

    let loadedIndex = -1;
    let switching = false;
    let chaining = false;
    let sequenceOn = false;
    let seekTimer = 0;
    let seekToken = 0;
    let raf = 0;

    /*
     * Seeking is the whole point of this preview and it is easy to get wrong:
     * assigning currentTime to a element that has no frames yet is silently
     * dropped (or accepted then thrown away when the new media finishes
     * loading), and waiting for "loadedmetadata" that already fired waits
     * forever. So: retry until the playhead really stays where we put it, and
     * let a newer seek cancel the older one.
     */
    const seekVideo = (time, done) => {
        const token = (seekToken += 1);
        const startedAt = performance.now();
        const attempt = () => {
            if (token !== seekToken || !video.isConnected) return;
            const duration = Number.isFinite(video.duration) ? video.duration : time + 1;
            const target = Math.max(0, Math.min(time, duration - 0.02));
            if (video.readyState >= 2 && video.seekable.length) {
                try {
                    video.currentTime = target;
                } catch {
                    /* not seekable after all; the retry below covers it */
                }
                // Read it back a beat later: right after the assignment the
                // element can still report the old position.
                window.setTimeout(() => {
                    if (token !== seekToken || !video.isConnected) return;
                    if (Math.abs(video.currentTime - target) < 0.35) {
                        done?.();
                        return;
                    }
                    retry();
                }, 80);
                return;
            }
            retry();
        };
        const retry = () => {
            if (token !== seekToken) return;
            if (performance.now() - startedAt > 8000) {
                done?.();
                return;
            }
            window.setTimeout(attempt, 100);
        };
        attempt();
    };

    const loadClip = (index) => {
        const clip = view.clips[index];
        if (!clip) return;
        if (loadedIndex === index) return;
        loadedIndex = index;
        video.src = previewUrl(clip.asset);
    };

    // A file that will not decode must not poison the row: forget it so the
    // next interaction loads it again.
    video.addEventListener("error", () => {
        loadedIndex = -1;
    });

    const paintBadge = () => {
        badge.textContent = T.stitchPreviewOf
            .replace("{i}", String(view.index + 1))
            .replace("{n}", String(view.clips.length));
    };

    const spanOf = (clip) => Math.max(0, clip.out - clip.in);
    const totalSpan = () =>
        view.clips.reduce((sum, clip) => sum + spanOf(clip), 0);
    const startOf = (index) => {
        let sum = 0;
        for (let i = 0; i < index && i < view.clips.length; i += 1) {
            sum += spanOf(view.clips[i]);
        }
        return sum;
    };

    // Where we are in the cut, not in the file under the element.
    const playheadTime = () => {
        const clip = view.clips[view.index];
        if (!clip) return 0;
        const local = Math.min(Math.max(video.currentTime - clip.in, 0), spanOf(clip));
        return startOf(view.index) + local;
    };

    const paintClock = () => {
        clock.textContent = `${clockText(playheadTime())} / ${clockText(totalSpan())}`;
    };

    const seekPreview = (index, time) => {
        window.clearTimeout(seekTimer);
        seekTimer = window.setTimeout(() => {
            loadClip(index);
            seekVideo(time);
            view.index = index;
            paintBadge();
            paintAll();
        }, 60);
    };

    const stopSequence = () => {
        sequenceOn = false;
        video.pause();
        setPlayIcon(false);
        paintAll();
    };

    const setPlayIcon = (playing) => {
        playButton.textContent = playing ? "⏸" : "▶";
        playButton.title = playing ? T.stitchPause : T.stitchPlay;
        playButton.setAttribute(
            "aria-label",
            playing ? T.stitchPause : T.stitchPlay,
        );
    };

    const playFrom = (index, startTime) => {
        if (index >= view.clips.length) {
            stopSequence();
            return;
        }
        const clip = view.clips[index];
        const changed = loadedIndex !== index;
        view.index = index;
        paintBadge();
        paintAll();
        switching = true;
        chaining = true;
        if (changed) {
            // Pausing here would otherwise read as "the user stopped the preview".
            video.pause();
            loadClip(index);
        }
        seekVideo(startTime ?? clip.in + 0.001, () => {
            chaining = false;
            const started = video.play();
            if (started?.catch) started.catch(() => {});
            window.setTimeout(() => {
                switching = false;
            }, 150);
        });
    };

    /*
     * ▶ starts wherever the playhead is — pressing a clip, or dragging across
     * the strip, is how you choose the spot. No hidden "restart at the top"
     * rule: ⏮ is that, and it says so.
     */
    const togglePlay = () => {
        if (!video.paused) {
            sequenceOn = false;
            video.pause();
            setPlayIcon(false);
            return;
        }
        const clip = view.clips[view.index];
        if (!clip) return;
        const loading = loadedIndex !== view.index || video.readyState < 1;
        if (loading) {
            playFrom(view.index, clip.in + 0.001);
            return;
        }
        const local = video.currentTime;
        if (local >= clip.out - 0.05) {
            const next = view.index + 1;
            if (next < view.clips.length) {
                playFrom(next, view.clips[next].in + 0.001);
                return;
            }
            playFrom(0, view.clips[0].in + 0.001);
            return;
        }
        if (local < clip.in - 0.05) {
            playFrom(view.index, clip.in + 0.001);
            return;
        }
        sequenceOn = true;
        const started = video.play();
        if (started?.catch) started.catch(() => {});
    };

    const rewind = () => {
        const clip = view.clips[0];
        if (!clip) return;
        sequenceOn = false;
        video.pause();
        setPlayIcon(false);
        view.index = 0;
        paintBadge();
        loadClip(0);
        seekVideo(clip.in + 0.001);
        paintAll();
    };

    video.addEventListener("play", () => {
        // playFrom already put the playhead exactly at the in point.
        sequenceOn = true;
        setPlayIcon(true);
        startTick();
        if (switching) return;
        const clip = view.clips[view.index];
        if (!clip) return;
        if (video.currentTime < clip.in - 0.05 || video.currentTime >= clip.out - 0.05) {
            switching = true;
            seekVideo(clip.in + 0.001);
            window.setTimeout(() => {
                switching = false;
            }, 150);
        }
    });

    video.addEventListener("pause", () => {
        // Pausing on purpose ends the sequence; a pause we issued while hopping
        // to the next clip does not, and neither does one already undone by a
        // restart in the same tick.
        if (video.paused === false) return;
        if (switching || chaining) return;
        sequenceOn = false;
        setPlayIcon(false);
        paintAll();
    });

    video.addEventListener("timeupdate", () => {
        paintClock();
        paintPlayhead();
        if (!sequenceOn) return;
        const clip = view.clips[view.index];
        if (!clip) return;
        if (video.currentTime < clip.out - 0.04) return;
        const next = view.index + 1;
        if (next < view.clips.length) playFrom(next, view.clips[next].in + 0.001);
        else {
            // Back to the first frame, so the next ▶ shows the whole cut.
            stopSequence();
            rewind();
            startTick();
        }
    });

    // A seek that lands while nothing is playing still has to move the line.
    video.addEventListener("seeked", () => {
        paintPlayhead();
        paintClock();
    });

    // currentTime only reports at ~4 Hz; the playhead should not stutter.
    const startTick = () => {
        window.cancelAnimationFrame(raf);
        const step = () => {
            if (!video.isConnected) return;
            paintPlayhead();
            paintClock();
            if (video.paused) return;
            followCurrent();
            raf = window.requestAnimationFrame(step);
        };
        raf = window.requestAnimationFrame(step);
    };

    playButton.addEventListener("click", togglePlay);
    rewindButton.addEventListener("click", rewind);

    // --------------------------------------------------------------- timeline

    /*
     * A storyboard, not a list: clips sit left to right like every editor's
     * timeline, because "which one comes first" is the question this window
     * exists to answer. Width follows the trimmed length, so the strip reads as
     * the finished film; while a trim is being dragged the block widens back to
     * its source so the part being thrown away stays visible.
     */
    const MIN_CLIP_PX = 84;
    const MAX_CLIP_PX = 420;

    const scalePx = () => {
        const longest = Math.max(1, ...view.clips.map((clip) => clip.duration));
        // A phone shows about two clips at a time; that is what makes the strip
        // scrollable instead of one block filling the whole width.
        const phone = window.matchMedia("(max-width: 560px)").matches;
        const room = phone ? 150 : 320;
        return Math.min(phone ? 64 : 110, Math.max(phone ? 9 : 14, room / longest));
    };

    const paintClip = (index) => {
        const entry = rows[index];
        const clip = view.clips[index];
        if (!entry || !clip) return;
        const source = entry.trimming;
        const start = source ? 0 : clip.in;
        const length = Math.max(0.01, source ? clip.duration : spanOf(clip));
        const width = Math.max(
            MIN_CLIP_PX,
            Math.min(MAX_CLIP_PX, length * scalePx()),
        );
        entry.el.style.width = `${width.toFixed(1)}px`;
        entry.window = { start, length };
        const left = ((clip.in - start) / length) * 100;
        const right = ((clip.out - start) / length) * 100;
        entry.range.style.left = `${left.toFixed(3)}%`;
        entry.range.style.width = `${Math.max(0.4, right - left).toFixed(3)}%`;
        entry.timing.textContent = `${clockText(spanOf(clip))} / ${clockText(clip.duration)}`;
        entry.el.classList.toggle("is-source", source);
        entry.el.classList.toggle("is-current", index === view.index);
    };

    const paintAll = () => {
        view.clips.forEach((_, index) => paintClip(index));
        paintPlayhead();
    };

    const paintPlayhead = () => {
        const entry = rows[view.index];
        const clip = view.clips[view.index];
        if (!entry?.window || !clip) return;
        const { start, length } = entry.window;
        const time = Math.min(Math.max(video.currentTime, start), start + length);
        entry.playhead.style.left = `${(((time - start) / length) * 100).toFixed(3)}%`;
    };

    const paintSubtitle = () => {
        subtitle.textContent = T.stitchSubtitle
            .replace("{n}", String(view.clips.length))
            .replace("{time}", clockText(totalSpan()));
    };

    // Keep the playing clip on screen when the strip is wider than the phone.
    let followTimer = 0;
    const followCurrent = () => {
        if (followTimer) return;
        followTimer = window.setTimeout(() => {
            followTimer = 0;
            const entry = rows[view.index];
            if (!entry) return;
            const left = entry.el.offsetLeft;
            const right = left + entry.el.offsetWidth;
            const seenLeft = track.scrollLeft;
            const seenRight = seenLeft + track.clientWidth;
            if (left < seenLeft || right > seenRight) {
                track.scrollTo({
                    left: Math.max(0, left - 12),
                    behavior: "smooth",
                });
            }
        }, 120);
    };

    /** Fraction of the way into the block at this x, as a source time. */
    const timeAt = (index, clientX) => {
        const entry = rows[index];
        const clip = view.clips[index];
        if (!entry?.window || !clip) return null;
        const rect = entry.body.getBoundingClientRect();
        if (!rect.width) return null;
        const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
        const raw = entry.window.start + ratio * entry.window.length;
        return Math.min(clip.out, Math.max(clip.in, raw));
    };

    /** The block under this x, or the nearest one when the pointer is past the end. */
    const blockAt = (clientX) => {
        let best = -1;
        let bestGap = Infinity;
        rows.forEach((row, index) => {
            const rect = row.body.getBoundingClientRect();
            const gap =
                clientX < rect.left
                    ? rect.left - clientX
                    : clientX > rect.right
                      ? clientX - rect.right
                      : 0;
            if (gap < bestGap) {
                bestGap = gap;
                best = index;
            }
        });
        return best;
    };

    const scrubTo = (clientX) => {
        const index = blockAt(clientX);
        if (index < 0) return;
        const time = timeAt(index, clientX);
        if (time === null) return;
        sequenceOn = false;
        if (!video.paused) {
            video.pause();
            setPlayIcon(false);
        }
        view.index = index;
        paintBadge();
        loadClip(index);
        seekPreview(index, time);
    };

    // Dragging on a clip is a scrub, the way it is on any editor's ruler.
    const beginScrub = (event, index) => {
        if (event.button && event.button !== 0) return;
        event.preventDefault();
        scrubTo(event.clientX);
        const move = (moveEvent) => scrubTo(moveEvent.clientX);
        const finish = () => {
            window.removeEventListener("pointermove", move);
            window.removeEventListener("pointerup", finish);
            window.removeEventListener("pointercancel", finish);
            paintAll();
            paintClock();
        };
        window.addEventListener("pointermove", move, { signal: pointerAC.signal });
        window.addEventListener("pointerup", finish, { signal: pointerAC.signal });
        window.addEventListener("pointercancel", finish, { signal: pointerAC.signal });
    };

    const beginTrim = (event, index, side) => {
        event.preventDefault();
        event.stopPropagation();
        const entry = rows[index];
        const clip = view.clips[index];
        if (!entry || !clip) return;
        video.pause();
        sequenceOn = false;
        setPlayIcon(false);
        entry.trimming = true;
        entry.el.classList.add("is-trimming");
        paintClip(index);
        const rect = entry.body.getBoundingClientRect();
        if (!rect.width) {
            entry.trimming = false;
            paintClip(index);
            return;
        }
        const perPx = clip.duration / rect.width;

        const move = (moveEvent) => {
            const time = Math.min(
                clip.duration,
                Math.max(0, (moveEvent.clientX - rect.left) * perPx),
            );
            if (side === "in") {
                clip.in = Math.max(0, Math.min(clip.out - STITCH_MIN_CLIP, time));
            } else {
                clip.out = Math.min(
                    clip.duration,
                    Math.max(clip.in + STITCH_MIN_CLIP, time),
                );
            }
            paintClip(index);
            paintSubtitle();
            paintClock();
            seekPreview(
                index,
                side === "in" ? clip.in : Math.max(clip.in, clip.out - 0.05),
            );
        };
        const finish = () => {
            window.removeEventListener("pointermove", move);
            window.removeEventListener("pointerup", finish);
            window.removeEventListener("pointercancel", finish);
            entry.trimming = false;
            entry.el.classList.remove("is-trimming");
            paintClip(index);
            paintSubtitle();
            paintAll();
            paintClock();
        };
        window.addEventListener("pointermove", move, { signal: pointerAC.signal });
        window.addEventListener("pointerup", finish, { signal: pointerAC.signal });
        window.addEventListener("pointercancel", finish, { signal: pointerAC.signal });
    };

    /*
     * Reorder lives on the clip's header, not its body: the body is the scrub
     * surface, because "put the playhead here" is the gesture you make far more
     * often and it should not need a threshold to disambiguate.
     */
    const beginReorder = (event, index) => {
        if (event.button && event.button !== 0) return;
        const entry = rows[index];
        if (!entry) return;
        event.preventDefault();
        const startX = event.clientX;
        let moved = false;
        let drop = index;

        const move = (moveEvent) => {
            if (!moved) {
                if (Math.abs(moveEvent.clientX - startX) < 6) return;
                moved = true;
                sequenceOn = false;
                video.pause();
                setPlayIcon(false);
                entry.el.classList.add("is-lifted");
            }
            drop = rows.length;
            for (let i = 0; i < rows.length; i += 1) {
                const rect = rows[i].el.getBoundingClientRect();
                if (moveEvent.clientX < rect.left + rect.width / 2) {
                    drop = i;
                    break;
                }
            }
            rows.forEach((row, i) =>
                row.el.classList.toggle("is-drop", i === drop && i !== index),
            );
            followDrag(moveEvent.clientX);
        };
        const finish = () => {
            window.removeEventListener("pointermove", move);
            window.removeEventListener("pointerup", finish);
            window.removeEventListener("pointercancel", finish);
            rows.forEach((row) => row.el.classList.remove("is-drop", "is-lifted"));
            if (!moved) return;
            if (drop === index || drop === index + 1) return;
            const activeId = view.clips[view.index]?.id;
            const [movedClip] = view.clips.splice(index, 1);
            view.clips.splice(drop > index ? drop - 1 : drop, 0, movedClip);
            view.index = Math.max(
                0,
                view.clips.findIndex((clip) => clip.id === activeId),
            );
            renderList();
            paintBadge();
        };
        window.addEventListener("pointermove", move, { signal: pointerAC.signal });
        window.addEventListener("pointerup", finish, { signal: pointerAC.signal });
        window.addEventListener("pointercancel", finish, { signal: pointerAC.signal });
    };

    const removeClip = (index) => {
        if (view.clips.length <= 1) {
            toast("info", T.stitchDeleteLast, "");
            return;
        }
        sequenceOn = false;
        video.pause();
        setPlayIcon(false);
        view.clips.splice(index, 1);
        view.index = Math.min(index, view.clips.length - 1);
        // Indexes shifted, so whatever is loaded is no longer "clip n".
        loadedIndex = -1;
        const clip = view.clips[view.index];
        renderList();
        paintBadge();
        loadClip(view.index);
        seekVideo(clip.in + 0.001);
        updateActions();
    };

    // Auto-scroll while dragging near either edge of the strip.
    const followDrag = (clientX) => {
        const rect = track.getBoundingClientRect();
        if (clientX > rect.right - 48) track.scrollLeft += 14;
        else if (clientX < rect.left + 48) track.scrollLeft -= 14;
    };

    const addTileWrap = element("div", "waxa-stitch-clip is-add");
    const addTile = element("button", "waxa-stitch-add");
    addTile.type = "button";
    addTile.addEventListener("click", () => openPicker());
    addTileWrap.append(element("div", "waxa-stitch-clip-head"), addTile);

    /*
     * One frame per clip, painted into the block's background. Done through a
     * canvas rather than a live <video> because twenty decoders is a lot of
     * memory on a phone for something that never plays here.
     */
    const thumbs = new Map();
    const applyThumb = (node, url) => {
        if (!node?.isConnected) return;
        node.style.backgroundImage = `url("${url}")`;
        node.classList.add("has-thumb");
    };
    // A frame is fetched once per asset, but renders are cheap and happen more
    // often than that; when one lands it has to be spread to whichever block is
    // on screen by then.
    const applyThumbEverywhere = (assetId, url) => {
        for (const node of list.querySelectorAll(".waxa-stitch-clip-body")) {
            if (node.dataset.clipId === assetId) applyThumb(node, url);
        }
    };
    const pointerAC = new AbortController();
    const activeProbes = new Set();
    let dialogClosed = false;

    const paintThumb = (asset, node) => {
        if (dialogClosed) return;
        const cached = thumbs.get(asset.id);
        if (cached) {
            applyThumb(node, cached);
            return;
        }
        const probe = document.createElement("video");
        probe.muted = true;
        probe.playsInline = true;
        probe.preload = "auto";
        probe.src = previewUrl(asset);

        let finished = false;
        let tries = 0;
        let timer = 0;
        const stop = () => {
            if (finished) return;
            finished = true;
            window.clearTimeout(timer);
            activeProbes.delete(stop);
            probe.removeAttribute("src");
            probe.load();
        };
        activeProbes.add(stop);
        const draw = () => {
            if (finished || dialogClosed) {
                stop();
                return;
            }
            const canvas = document.createElement("canvas");
            const width = 220;
            const ratio =
                (probe.videoHeight || 9) / Math.max(1, probe.videoWidth || 16);
            canvas.width = width;
            canvas.height = Math.max(1, Math.round(width * ratio));
            try {
                canvas
                    .getContext("2d")
                    .drawImage(probe, 0, 0, canvas.width, canvas.height);
                const url = canvas.toDataURL("image/jpeg", 0.72);
                thumbs.set(asset.id, url);
                applyThumb(node, url);
                applyThumbEverywhere(asset.id, url);
            } catch {
                /* cross-origin or decoder hiccup: the stripes stay */
            }
            stop();
        };
        const tick = () => {
            if (finished || dialogClosed) {
                stop();
                return;
            }
            tries += 1;
            if (probe.readyState >= 2) {
                if (tries === 1) {
                    try {
                        probe.currentTime = Math.min(
                            0.2,
                            (probe.duration || 1) / 3,
                        );
                    } catch {
                        /* keeps frame zero */
                    }
                    timer = window.setTimeout(draw, 260);
                    return;
                }
                draw();
                return;
            }
            if (tries > 120) {
                stop();
                return;
            }
            timer = window.setTimeout(tick, 60);
        };
        probe.addEventListener("error", stop);
        timer = window.setTimeout(tick, 40);
    };

    function renderList() {
        rows.length = 0;
        list.replaceChildren();
        view.clips.forEach((clip, index) => {
            const el = element("div", "waxa-stitch-clip");
            el.dataset.index = String(index);

            const head = element("div", "waxa-stitch-clip-head");
            head.title = T.stitchReorder;
            const order = element("span", "waxa-stitch-order", String(index + 1));
            const timing = element("span", "waxa-stitch-timing");
            const close = element("button", "waxa-stitch-remove", "×");
            close.type = "button";
            close.title = T.stitchDelete;
            close.setAttribute("aria-label", T.stitchDelete);
            close.addEventListener("pointerdown", (event) => event.stopPropagation());
            close.addEventListener("click", (event) => {
                event.stopPropagation();
                removeClip(index);
            });
            head.append(order, timing, close);
            head.addEventListener("pointerdown", (event) => beginReorder(event, index));

            const body = element("div", "waxa-stitch-clip-body");
            body.dataset.clipId = clip.id;
            const range = element("div", "waxa-stitch-range");
            const playhead = element("div", "waxa-stitch-playhead");
            const inHandle = element("button", "waxa-stitch-handle is-in");
            inHandle.type = "button";
            inHandle.setAttribute("aria-label", T.stitchTrimHint);
            const outHandle = element("button", "waxa-stitch-handle is-out");
            outHandle.type = "button";
            outHandle.setAttribute("aria-label", T.stitchTrimHint);
            inHandle.addEventListener("pointerdown", (event) =>
                beginTrim(event, index, "in"),
            );
            outHandle.addEventListener("pointerdown", (event) =>
                beginTrim(event, index, "out"),
            );
            body.append(range, playhead, inHandle, outHandle);
            body.addEventListener("pointerdown", (event) => beginScrub(event, index));

            const name = element("div", "waxa-stitch-name", clip.name || "");
            name.title = clip.name || "";

            el.append(head, body, name);
            list.append(el);
            paintThumb(clip.asset, body);
            rows.push({ el, body, range, playhead, timing, trimming: false, window: null });
        });

        // Always the last thing in the strip, so "add" is where the film ends.
        addTileWrap.hidden = view.clips.length >= STITCH_MAX;
        addTile.textContent = `＋ ${T.stitchAdd}`;
        list.append(addTileWrap);

        paintAll();
        paintSubtitle();
        paintClock();
    }

    // ------------------------------------------------------------ add clips

    const picker = element("div", "waxa-stitch-picker");
    picker.hidden = true;
    const pickerBox = element("div", "waxa-stitch-pickerbox");
    const pickerHead = element("div", "waxa-stitch-pickerhead");
    const pickerClose = element("button", "waxa-assets-close", "×");
    pickerClose.type = "button";
    pickerClose.setAttribute("aria-label", T.close);
    pickerClose.addEventListener("click", () => {
        picker.hidden = true;
    });
    pickerHead.append(
        element(
            "strong",
            "",
            T.stitchAddHint.replace("{max}", String(STITCH_MAX)),
        ),
        pickerClose,
    );
    const pickerSearch = element("input", "waxa-stitch-pickersearch");
    pickerSearch.type = "search";
    pickerSearch.placeholder = T.searchPlaceholder;
    const pickerGrid = element("div", "waxa-stitch-pickergrid");
    const pickerFoot = element("div", "waxa-stitch-pickerfoot");
    const pickerCancel = element("button", "waxa-assets-button", T.cancel);
    pickerCancel.type = "button";
    pickerCancel.addEventListener("click", () => {
        picker.hidden = true;
    });
    const pickerConfirm = element("button", "waxa-assets-button primary");
    pickerConfirm.type = "button";
    pickerFoot.append(pickerCancel, pickerConfirm);
    pickerBox.append(pickerHead, pickerSearch, pickerGrid, pickerFoot);
    picker.append(pickerBox);

    const picked = new Map();
    let pickerToken = 0;

    const paintPickFoot = () => {
        pickerConfirm.textContent = T.stitchAddConfirm.replace(
            "{n}",
            String(picked.size),
        );
        pickerConfirm.disabled = picked.size === 0;
    };

    const paintPicker = async (query) => {
        const token = (pickerToken += 1);
        pickerGrid.replaceChildren(element("p", "waxa-stitch-pickempty", "…"));
        const params = new URLSearchParams({
            limit: "30",
            offset: "0",
            media_type: "video",
            sort: "created",
            order: "desc",
        });
        if (query) params.set("q", query);
        let payload = null;
        try {
            payload = await apiJson(`/waxa/assets/query?${params.toString()}`);
        } catch (error) {
            if (token !== pickerToken) return;
            pickerGrid.replaceChildren(
                element("p", "waxa-stitch-pickempty", error.message || String(error)),
            );
            return;
        }
        if (token !== pickerToken) return;
        const items = (payload?.assets || []).filter(
            (asset) => asset.kind === "video",
        );
        if (!items.length) {
            pickerGrid.replaceChildren(
                element("p", "waxa-stitch-pickempty", T.stitchAddEmpty),
            );
            return;
        }
        pickerGrid.replaceChildren();
        for (const asset of items) {
            pickerGrid.append(buildPickTile(asset));
        }
    };

    const buildPickTile = (asset) => {
        const inTimeline = view.clips.some((clip) => clip.id === asset.id);
        const tile = element("button", "waxa-stitch-pick");
        tile.type = "button";
        const media = element("video", "waxa-stitch-pickmedia");
        media.muted = true;
        media.playsInline = true;
        media.preload = "metadata";
        media.src = previewUrl(asset);
        const name = element(
            "span",
            "waxa-stitch-pickname",
            inTimeline
                ? `${asset.name || ""} · ${T.stitchInTimeline}`
                : asset.name || asset.title || "",
        );
        tile.append(media, name);
        if (inTimeline) {
            tile.classList.add("is-present");
            tile.disabled = true;
            return tile;
        }
        tile.addEventListener("click", () => {
            if (picked.has(asset.id)) picked.delete(asset.id);
            else picked.set(asset.id, asset);
            tile.classList.toggle("is-picked", picked.has(asset.id));
            paintPickFoot();
        });
        return tile;
    };

    function openPicker() {
        picked.clear();
        pickerSearch.value = "";
        picker.hidden = false;
        paintPickFoot();
        void paintPicker("");
        window.setTimeout(() => pickerSearch.focus(), 30);
    }

    let searchTimer = 0;
    pickerSearch.addEventListener("input", () => {
        window.clearTimeout(searchTimer);
        searchTimer = window.setTimeout(() => {
            void paintPicker(pickerSearch.value.trim());
        }, 220);
    });

    pickerConfirm.addEventListener("click", async () => {
        if (!picked.size || pickerConfirm.disabled) return;
        const room = STITCH_MAX - view.clips.length;
        if (room <= 0) {
            toast("info", T.stitchAddFull.replace("{max}", String(STITCH_MAX)), "");
            return;
        }
        const ids = [...picked.keys()].slice(0, room);
        pickerConfirm.disabled = true;
        try {
            const probed = await apiJson("/waxa/video/probe", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ ids }),
            });
            const factsById = new Map(
                (probed?.clips || []).map((info) => [info.id, info]),
            );
            const firstNew = view.clips.length;
            for (const id of ids) {
                const asset = picked.get(id);
                const info = factsById.get(id);
                if (!asset || !info || !(info.duration > 0)) continue;
                view.clips.push(clipFrom(asset, info));
            }
            if (view.clips.length === firstNew) {
                pickerConfirm.disabled = false;
                return;
            }
            picked.clear();
            picker.hidden = true;
            view.index = Math.min(firstNew, view.clips.length - 1);
            renderList();
            paintBadge();
            updateActions();
            loadClip(view.index);
            seekVideo(view.clips[view.index].in + 0.001);
            window.setTimeout(followCurrent, 120);
        } catch (error) {
            toast("error", T.stitchAddTitle, error.message || String(error));
        }
        pickerConfirm.disabled = false;
        paintPickFoot();
    });

    // --------------------------------------------------------------- settings

    const canvasLine = element("div", "waxa-stitch-canvas");
    const paintCanvas = () => {
        const first = view.clips[0];
        let width = first.width || 1280;
        let height = first.height || 720;
        if (sizeChoice) {
            const scale = sizeChoice / height;
            width *= scale;
            height = sizeChoice;
        }
        const longest = Math.max(width, height);
        if (longest > STITCH_MAX_EDGE) {
            const scale = STITCH_MAX_EDGE / longest;
            width *= scale;
            height *= scale;
        }
        const fps = Math.min(
            60,
            fpsChoice || Math.max(...view.clips.map((clip) => clip.fps || 24)),
        );
        const even = (value) => Math.max(2, Math.round(value / 2) * 2);
        canvasLine.textContent = T.stitchCanvas
            .replace("{w}", String(even(width)))
            .replace("{h}", String(even(height)))
            .replace("{fps}", String(Math.round(fps * 100) / 100));
    };

    const maxFps = Math.max(...clips.map((clip) => clip.fps || 24));
    const sizeSelect = buildSelect(
        [
            ["0", T.stitchSizeAuto],
            ["480", "480p"],
            ["720", "720p"],
            ["1080", "1080p"],
        ],
        "0",
        (value) => {
            sizeChoice = Number(value) || 0;
            paintCanvas();
        },
    );
    const fitSelect = buildSelect(
        [
            ["contain", T.stitchFitContain],
            ["cover", T.stitchFitCover],
            ["stretch", T.stitchFitStretch],
        ],
        "contain",
        (value) => {
            fitChoice = value;
        },
    );
    const fpsSelect = buildSelect(
        [
            ["0", T.stitchFpsAuto.replace("{fps}", String(maxFps))],
            ["24", "24 fps"],
            ["30", "30 fps"],
        ],
        "0",
        (value) => {
            fpsChoice = Number(value) || 0;
            paintCanvas();
        },
    );
    const audioBox = checkboxRow(T.stitchAudio, keepAudio, (value) => {
        keepAudio = value;
    });
    const settingsDone = element("button", "waxa-assets-button", T.stitchSettingsDone);
    settingsDone.type = "button";
    settingsDone.addEventListener("click", () => setSettingsOpen(false));

    const audioField = element("div", "waxa-assets-field");
    audioField.append(
        element("span", "waxa-assets-field-label", T.stitchAudio),
        audioBox,
    );

    const form = element("div", "waxa-stitch-form");
    form.append(
        editorField(T.stitchSize, sizeSelect),
        editorField(T.stitchFit, fitSelect),
        editorField(T.stitchFps, fpsSelect),
        audioField,
    );

    settings.append(
        form,
        element("p", "waxa-stitch-fpshint waxa-assets-hint", T.stitchFpsHint),
        canvasLine,
        actionsRow(settingsDone),
    );

    const settingsButton = element("button", "waxa-assets-button", T.stitchSettings);
    settingsButton.type = "button";
    settingsButton.addEventListener("click", () => setSettingsOpen(true));

    const exportButton = element("button", "waxa-assets-button", T.stitchExport);
    exportButton.type = "button";
    exportButton.title = T.stitchExportHint;

    const buildButton = element("button", "waxa-assets-button primary", T.stitchBuild);
    buildButton.type = "button";

    const updateActions = () => {
        const ready = view.clips.length >= 2;
        buildButton.disabled = !ready;
        exportButton.disabled = !ready;
        buildButton.title = ready ? "" : T.stitchNeedTwo;
        exportButton.title = ready ? T.stitchExportHint : T.stitchNeedTwo;
    };
    updateActions();

    footer.append(settingsButton, exportButton, buildButton);
    modal.append(header, stage, transport, edit, status, footer, picker);
    backdrop.append(modal);
    document.body.append(backdrop);

    const plan = () => ({
        clips: view.clips.map((clip) => ({
            id: clip.id,
            in: Math.round(clip.in * 1000) / 1000,
            out: Math.round(clip.out * 1000) / 1000,
        })),
        height: sizeChoice,
        fit: fitChoice,
        fps: fpsChoice,
        audio: keepAudio,
    });

    let pollTimer = 0;
    const destroy = () => {
        dialogClosed = true;
        pointerAC.abort();
        for (const stopProbe of [...activeProbes]) stopProbe();
        window.clearTimeout(pollTimer);
        window.clearTimeout(seekTimer);
        window.clearTimeout(followTimer);
        window.cancelAnimationFrame(raf);
        video.pause();
        video.removeAttribute("src");
        video.load();
        backdrop.remove();
    };

    state.stitchDialog = { backdrop, destroy };

    backdrop.addEventListener("click", (event) => {
        if (event.target === backdrop) closeStitchDialog();
    });

    exportButton.addEventListener("click", async () => {
        if (exportButton.disabled) return;
        exportButton.disabled = true;
        say("info", T.stitchWorking);
        try {
            const result = await apiJson("/waxa/video/project", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(plan()),
            });
            const link = document.createElement("a");
            link.href = api.apiURL(result.url);
            link.download = result.filename;
            document.body.append(link);
            link.click();
            link.remove();
            say("info", `${T.stitchExported} · ${result.filename}`);
            toast("success", T.stitchExported, result.filename);
        } catch (error) {
            say("error", error.message || String(error));
        } finally {
            exportButton.disabled = false;
        }
    });

    buildButton.addEventListener("click", async () => {
        if (buildButton.disabled) return;
        buildButton.disabled = true;
        const original = buildButton.textContent;
        say("info", T.stitchWorking);
        try {
            const started = await apiJson("/waxa/video/stitch", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(plan()),
            });
            const poll = async () => {
                let data = null;
                try {
                    data = await apiJson(
                        `/waxa/video/progress?job=${encodeURIComponent(started.job)}`,
                    );
                } catch (error) {
                    buildButton.disabled = false;
                    buildButton.textContent = original;
                    say("error", error.message || String(error));
                    return;
                }
                if (data.state === "running") {
                    buildButton.textContent = `${T.stitchWorking} ${data.percent || 0}%`;
                    say("info", `${T.stitchWorking} ${data.percent || 0}%`);
                    pollTimer = window.setTimeout(poll, 700);
                    return;
                }
                buildButton.disabled = false;
                buildButton.textContent = original;
                if (data.state === "done" && data.result) {
                    const note = `${data.result.filename} · ${started.width} × ${started.height}`;
                    toast("success", T.stitchDone, note);
                    closeStitchDialog();
                    void current?.refreshStats?.();
                    void current?.reload?.();
                    return;
                }
                say("error", `${T.stitchFailed}：${data.message || ""}`);
            };
            pollTimer = window.setTimeout(poll, 500);
        } catch (error) {
            buildButton.disabled = false;
            buildButton.textContent = original;
            say("error", error.message || String(error));
        }
    });

    renderList();
    paintCanvas();
    paintBadge();
    loadClip(0);
    seekVideo(view.clips[0].in);
}

function renderOrganizeResult(status, result) {
    status.hidden = false;
    status.dataset.kind = "info";
    const lines = [
        T.organizeSummary
            .replace("{candidates}", String(result.candidates ?? 0))
            .replace("{moved}", String(result.moved ?? 0))
            .replace("{skipped}", String(result.skipped ?? 0)),
    ];
    const moves = result.moves || [];
    if (!moves.length) {
        lines.push(T.organizeEmpty);
    } else {
        lines.push("");
        for (const move of moves.slice(0, 20)) {
            lines.push(`${move.from}  →  ${move.to}`);
        }
    }
    status.textContent = lines.join("\n");
}

async function openOrganizeDialog() {
    closeOrganizeDialog();
    const config =
        (await loadOrganizeConfig()) || {
            enabled: false,
            root_only: false,
            template: "",
            protected: [],
            min_age_minutes: 2,
        };

    const backdrop = element("div", "waxa-assets-backdrop");
    const modal = element("div", "waxa-assets-modal waxa-assets-small");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");

    const header = element("header", "waxa-assets-header");
    const heading = element("div", "waxa-assets-heading");
    heading.append(
        element("span", "waxa-assets-kicker", `Waxa · v${PLUGIN_VERSION}`),
        element("h2", "", T.organizeTitle),
    );
    const close = element("button", "waxa-assets-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", T.close);
    close.addEventListener("click", closeOrganizeDialog);
    header.append(heading, close);

    const body = element("div", "waxa-assets-body waxa-assets-organize");
    let enabled = Boolean(config.enabled);
    const enableBox = checkboxRow(T.organizeEnable, enabled, (value) => {
        enabled = value;
    });
    let rootOnly = Boolean(config.root_only);
    const rootOnlyBox = checkboxRow(T.organizeRootOnly, rootOnly, (value) => {
        rootOnly = value;
    });

    const template = element("input", "waxa-assets-input");
    template.value = config.template || "";
    const age = element("input", "waxa-assets-input waxa-assets-ageinput");
    age.type = "number";
    age.min = "0";
    age.value = String(config.min_age_minutes ?? 2);
    const protectedBox = element("textarea", "waxa-assets-textarea");
    protectedBox.rows = 3;
    protectedBox.value = (config.protected || []).join("\n");
    protectedBox.placeholder = T.organizeProtectedPlaceholder;

    const field = (label, control) => {
        const wrap = element("label", "waxa-assets-field");
        wrap.append(element("span", "waxa-assets-field-label", label), control);
        return wrap;
    };

    body.append(
        enableBox,
        rootOnlyBox,
        field(T.organizeTemplate, template),
        element("p", "waxa-assets-hint", T.organizeHint),
        field(T.organizeAge, age),
        field(T.organizeProtected, protectedBox),
    );

    const status = element("div", "waxa-assets-status waxa-assets-organize-result");
    status.hidden = true;
    body.append(status);

    const footer = element("footer", "waxa-assets-footer");
    const save = element("button", "waxa-assets-button", T.organizeSave);
    const preview = element("button", "waxa-assets-button", T.organizePreview);
    const run = element("button", "waxa-assets-button primary", T.organizeRun);
    save.type = "button";
    preview.type = "button";
    run.type = "button";
    footer.append(save, preview, run);

    modal.append(header, body, footer);
    backdrop.append(modal);
    document.body.append(backdrop);
    state.organizeDialog = { backdrop, modal };

    const payload = () => ({
        enabled,
        root_only: rootOnly,
        template: template.value.trim(),
        protected: protectedBox.value
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean),
        min_age_minutes: Number(age.value) || 0,
    });

    const busy = async (button, task) => {
        const label = button.textContent;
        button.disabled = true;
        button.textContent = T.organizeRunning;
        try {
            await task();
        } catch (error) {
            status.hidden = false;
            status.dataset.kind = "error";
            status.textContent = error.message || String(error);
        } finally {
            button.disabled = false;
            button.textContent = label;
        }
    };

    save.addEventListener("click", () =>
        busy(save, async () => {
            state.organize = await organizeRequest(
                "/waxa/organize/config",
                payload(),
            );
            toast("success", T.organizeSaved, "");
        }),
    );
    preview.addEventListener("click", () =>
        busy(preview, async () => {
            await organizeRequest("/waxa/organize/config", payload());
            status.hidden = false;
            status.dataset.kind = "info";
            status.textContent = T.organizeRunning;
            const result = await organizeRequest("/waxa/organize/run", {
                dry_run: true,
                limit: 5,
            });
            renderOrganizeResult(status, result);
        }),
    );
    run.addEventListener("click", () =>
        busy(run, async () => {
            await organizeRequest("/waxa/organize/config", payload());
            status.hidden = false;
            status.dataset.kind = "info";
            status.textContent = T.organizeRunning;
            const result = await organizeRequest("/waxa/organize/run", {
                dry_run: false,
                limit: 50,
            });
            renderOrganizeResult(status, result);
            if (state.results) void state.results.reload(true);
        }),
    );
    backdrop.addEventListener("click", (event) => {
        if (event.target === backdrop) closeOrganizeDialog();
    });
}

// The legacy in-ComfyUI standalone view is exactly /?waxa=assets - nothing
// else may opt a tab into it. A sessionStorage flag and a window name used to
// as well, but both leak: new tabs inherit a copy of the opener's storage and a
// tab keeps its name across navigations, so a normal workspace tab could get
// dragged back into the manager and become unusable.
function standaloneRequested() {
    return new URLSearchParams(window.location.search).get("waxa") === "assets";
}

/** Give the standalone tab its own title, tab icon and address. */
function applyStandaloneShell() {
    document.title = T.resultsTitle;
    const href = "/waxa/static/waxa-nav-home-fill.svg";
    let icon = document.querySelector('link[data-waxa-standalone-icon="1"]');
    if (!icon) {
        icon = document.createElement("link");
        icon.rel = "icon";
        icon.dataset.waxaStandaloneIcon = "1";
        document.head.append(icon);
    }
    icon.href = href;
    // Deliberately cosmetic: title and tab icon only. Rewriting the address
    // here is what turned ordinary workspace tabs into ?waxa=assets.
}

/** Where the asset manager lives when it is not a dialog inside ComfyUI. */
function standalonePageUrl() {
    if (STANDALONE) return window.location.href;
    return `${window.location.origin}/waxa/assets`;
}

function openStandaloneWindow() {
    // A real page on the same origin: it paints in well under a second and a
    // refresh reloads only this view, never ComfyUI's single page app.
    const win = window.open(standalonePageUrl(), "_blank");
    if (!win) {
        // Popup blocked: fall back to the in-page view instead of doing nothing.
        toast("warning", T.popout, T.popoutBlocked);
        void openResults({});
        return;
    }
    try {
        win.focus();
    } catch {
        // Focusing a tab opened by a background gesture may be refused.
    }
}

/**
 * The standalone window has no other entry point once the asset browser dialog
 * is closed, so put a launcher in ComfyUI's own top bar. The new frontend
 * renders that bar with Vue and replaces nodes on re-render, which is why this
 * runs from the same periodic scan as the card overlays and keys off an id.
 */
function ensureTopbarButton() {
    if (document.getElementById(TOPBAR_ID)) return;
    const legacy = app?.ui?.menuContainer;
    const host =
        document.querySelector('[data-testid="action-bar-buttons"]') ||
        (legacy?.isConnected && legacy.getBoundingClientRect().width > 0
            ? legacy
            : null);
    if (!host) return;

    const button = element("button", "waxa-assets-launch");
    button.id = TOPBAR_ID;
    button.type = "button";
    button.title = T.topbarHint;
    button.setAttribute("aria-label", T.topbarHint);
    const icon = element("span", "waxa-assets-launch-icon");
    button.append(icon, element("span", "waxa-assets-launch-label", T.topbar));
    button.addEventListener("click", (event) => {
        stop(event);
        openStandaloneWindow();
    });
    host.append(button);
}

function ensureEntry() {
    // Two card implementations (AssetCard in the modal, MediaAssetCard in the
    // Assets sidebar) and no shared component id, so the entry point hangs off
    // "an asset card is on screen" instead of a specific dialog element.
    const firstCard = document.querySelector("[data-asset-id]");
    const hasCards = Boolean(firstCard && firstCard.getClientRects().length);
    const existing = document.querySelector(".waxa-assets-fab");
    if (!hasCards) {
        if (existing) existing.remove();
        return;
    }
    if (existing) return;

    const fab = element("button", "waxa-assets-fab", T.filter);
    fab.type = "button";
    fab.title = T.resultsHint;
    fab.addEventListener("click", (event) => {
        stop(event);
        void openResults({});
    });
    document.body.append(fab);
}

function scan() {
    ensureEntry();
    if (state.assetsEnabled !== true) {
        void checkAssets().then((ok) => {
            if (ok) scheduleScan();
        });
        return;
    }
    ensureTopbarButton();
    const cards = document.querySelectorAll("[data-asset-id]");
    for (const card of cards) {
        void injectCard(card);
    }
}

function scheduleScan() {
    if (state.scheduled) return;
    state.scheduled = true;
    requestAnimationFrame(() => {
        requestAnimationFrame(() => {
            state.scheduled = false;
            scan();
        });
    });
}

let escapeKeyInstalled = false;

function installEscapeKey() {
    if (escapeKeyInstalled) return;
    escapeKeyInstalled = true;
    document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        if (state.results?.menusOpen?.()) {
            state.results.closeMenus();
        } else if (state.cardMenu) closeCardMenu();
        else if (state.stitchDialog) closeStitchDialog();
        else if (state.montageDialog) closeMontageDialog();
        else if (state.tagDialog) closeTagDialog();
        else if (state.projectDialog) closeProjectDialog();
        else if (state.organizeDialog) closeOrganizeDialog();
        else if (state.results) closeResults();
    });
}

function isOwnMutation(mutations) {
    for (const m of mutations) {
        const target = m.target instanceof Element ? m.target : m.target?.parentElement;
        if (!target) return false;
        if (
            !target.closest(
                ".waxa-assets-backdrop, .waxa-assets-lightbox, .waxa-assets-toast, .waxa-assets-menu",
            )
        ) {
            return false;
        }
    }
    return true;
}

function installHooks() {
    new MutationObserver((mutations) => {
        if (!isOwnMutation(mutations)) scheduleScan();
    }).observe(document.body, {
        childList: true,
        subtree: true,
    });
    window.setInterval(scheduleScan, 3000);
    installEscapeKey();
}

/** True only on the dedicated page, never inside ComfyUI's workspace. */
function onStandalonePage() {
    return /\/waxa\/assets\/?$/.test(window.location.pathname);
}

/** Parse project/episode inclusion scope from the page URL. */
function readScopeFromUrl() {
    try {
        const params = new URLSearchParams(window.location.search);
        const projectId = (params.get("scope_project_id") || "").trim();
        if (!projectId) return null;
        return {
            projectId,
            episodeId: (params.get("scope_episode_id") || "").trim(),
            includePublic: params.get("scope_public") === "1",
            projectName: (params.get("pn") || "").trim(),
            episodeName: (params.get("en") || "").trim(),
        };
    } catch {
        return null;
    }
}

/** Rebuild the current URL with scope toggles, preserving unrelated filters. */
function scopeUrl(scope, { includePublic, clear } = {}) {
    const url = new URL(window.location.href);
    if (clear) {
        ["scope_project_id", "scope_episode_id", "scope_public", "pn", "en"].forEach(
            (key) => url.searchParams.delete(key),
        );
        return url.toString();
    }
    url.searchParams.set("scope_project_id", scope.projectId);
    if (scope.episodeId) url.searchParams.set("scope_episode_id", scope.episodeId);
    else url.searchParams.delete("scope_episode_id");
    if (includePublic) url.searchParams.set("scope_public", "1");
    else url.searchParams.delete("scope_public");
    if (scope.projectName) url.searchParams.set("pn", scope.projectName);
    if (scope.episodeName) url.searchParams.set("en", scope.episodeName);
    return url.toString();
}

/** Boot the asset manager as a page of its own (served at /waxa/assets). */
export async function bootStandalone() {
    // Belt and braces: whatever loads this module must never turn the workspace
    // into the manager. Only the page at /waxa/assets may call this.
    if (!onStandalonePage()) return;
    console.info(`[waxa-assets] v${PLUGIN_VERSION} standalone`);
    const stylesheet = document.createElement("link");
    stylesheet.rel = "stylesheet";
    stylesheet.href = new URL(`./waxa_assets_v026.css?v=${PLUGIN_VERSION}`, import.meta.url).href;
    document.head.append(stylesheet);
    installEscapeKey();
    applyStandaloneShell();
    try {
        const shell = await import(`./waxa_shell_v080.js?v=${PLUGIN_VERSION}`);
        shell.mountWaxaSidebar({
            active: "assets",
            onSettings: () => void openSettingsDialog(),
        });
    } catch (err) {
        console.warn("[waxa-assets] shell rail unavailable:", err);
    }
    const enabled = await checkAssets();
    if (!enabled) {
        showAssetsUnavailable();
        return;
    }
    // Generation happens in another tab; this page learns about it over the
    // websocket so a batch turns into a set without a reload here.
    installAutoBatch();
    void openResults({ standalone: true });
}

if (app) {
    app.registerExtension({
        name: EXTENSION_NAME,
        async nodeCreated(node) {
            const cls = node?.comfyClass;
            if (cls !== "WaxaSaveImageToProject" && cls !== "WaxaSaveVideoToProject") return;
            const widget = node.widgets?.find((w) => w.name === "project");
            if (!widget) return;
            const refreshChoices = async () => {
                try {
                    const data = await apiJson("/waxa/projects/choices");
                    if (Array.isArray(data?.choices) && data.choices.length) {
                        widget.options.values = data.choices;
                    }
                } catch {
                    // Keep existing choices when offline.
                }
            };
            void refreshChoices();
        },
        async setup() {
            console.info(`[waxa-assets] v${PLUGIN_VERSION} loaded`);
            try {
                // Written by 0.3.2 to keep a standalone tab standalone; it also
                // survived into ordinary tabs and hijacked them, so drop it.
                sessionStorage.removeItem("waxa-standalone");
            } catch {
                // Storage disabled.
            }
            const stylesheet = document.createElement("link");
            stylesheet.rel = "stylesheet";
            stylesheet.href = new URL(`./waxa_assets_v026.css?v=${PLUGIN_VERSION}`, import.meta.url).href;
            document.head.append(stylesheet);
            installHooks();
            installAutoBatch();
            // Lets the manager page hand a workflow to this tab instead of
            // opening yet another one.
            listenForWorkflowRequests();
            const enabled = await checkAssets();
            void loadPendingWorkflow();
            const standalone = standaloneRequested();
            if (standalone) {
                applyStandaloneShell();
                // The SPA router may rewrite the address right after boot; re-apply
                // once the dust settles so a refresh keeps opening this view.
                window.setTimeout(applyStandaloneShell, 800);
            }
            if (enabled) {
                scheduleScan();
                void watchFirstScan();
                // A named tab or /?waxa=assets turns the page into the dedicated
                // asset manager; refresh keeps both.
                if (standalone) void openResults({ standalone: true });
            } else if (standalone) {
                showAssetsUnavailable();
            }
        },
    });
}
