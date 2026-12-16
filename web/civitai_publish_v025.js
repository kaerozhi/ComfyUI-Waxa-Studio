// Loaded both by ComfyUI and by the standalone manager page at /waxa/assets,
// where the app shell is absent: imports stay conditional and ``api`` falls
// back to plain fetch.
import { PLUGIN_VERSION } from "./waxa/version.js";

const STANDALONE = window.__WAXA_STANDALONE__ === true;

let app = null;
let comfyApi = null;
if (!STANDALONE) {
    ({ app } = await import("../../scripts/app.js"));
    ({ api: comfyApi } = await import("../../scripts/api.js"));
}

function isServerRootPath(url) {
    return (
        url.startsWith("/api") ||
        url.startsWith("/waxa/") ||
        url === "/waxa" ||
        url.startsWith("/view")
    );
}

const api = {
    fetchApi: (path, options) => {
        if (comfyApi?.fetchApi) return comfyApi.fetchApi(path, options);
        const url = String(path ?? "");
        // Server-provided paths sometimes arrive already rooted at /waxa or
        // /view. Only bare asset paths need the standalone /api prefix.
        return window.fetch(
            isServerRootPath(url) ? url : `/api${url}`,
            options,
        );
    },
    apiURL: (path) => {
        if (comfyApi?.apiURL) return comfyApi.apiURL(path);
        const url = String(path ?? "");
        if (/^https?:\/\//i.test(url)) return url;
        return isServerRootPath(url) ? url : `/api${url}`;
    },
};

const EXTENSION_NAME = "Waxa.CivitaiPublish";
const API_BASE = "/waxa/civitai";
const MENU_MARK = "waxaCivitai";

const STRINGS = {
    zh: {
        publish: "发布到 Civitai",
        quickPublish: "快速发布到 Civitai",
        quickHint: "用已保存的标签和元数据开关直接发布，不打开编辑窗口",
        quickStarted: "正在后台发布…",
        quickSuccess: "已发布到 Civitai",
        quickDraft: "已保存为 Civitai 草稿",
        quickFailed: "快速发布失败",
        quickNoKey: "还没有配置 Civitai API Key",
        quickNoKeyDetail: "已打开发布窗口，填好 Key 后就能用「快速发布」。",
        dialogTitle: "发布到 Civitai",
        dialogKicker: "Civitai MCP",
        close: "关闭",
        cancel: "取消",
        publishButton: "发布",
        publishing: "发布中…",
        apiKey: "API Key",
        getKey: "获取 Key",
        keySaved: "已保存，留空则继续使用",
        keyMissing: "还没有配置 Token，请到资产管理器的设置里填写并验证。",
        openSettings: "打开设置…",
        keyPlaceholder: "粘贴 Civitai API Key",
        keyHint: "Key 只保存在本机 user/default/comfyui-waxa-tools/civitai.json；登录 civitai.com 的网页会话不能代替它。",
        test: "测试连接",
        testing: "测试中…",
        testFailed: "连接测试失败",
        checkingBackend: "正在检查本机后端…",
        backendDown: "本机 ComfyUI 后端没有响应（扩展路由未加载或版本不匹配），不是 Civitai 的问题。请完全退出并重启 ComfyUI，再 Ctrl+F5 强制刷新。",
        backendOk: "本机后端 v{v} 正常",
        backendUnknown: "后端未响应",
        staleVersion: "前端 v{js} 与后端 v{py} 版本不一致：说明 ComfyUI 还在跑旧代码。请完全退出并重启 ComfyUI，再 Ctrl+F5 强制刷新。",
        connecting: "正在连接 Civitai… {s} 秒",
        testTimeout: "连接 Civitai 超时（{s} 秒），没有收到回复。请检查网络/代理，或在「高级」里填写代理。",
        publishTimeout: "发布请求超过 5 分钟没有响应。请按 F12 看 /waxa/civitai/publish 请求的状态；如果本机代理不可用，请在「高级」里改代理。",
        title: "标题",
        detail: "描述",
        optional: "可选",
        tags: "标签",
        tagsHint: "用逗号分隔，例如：comfyui, portrait",
        optionsTitle: "图片元数据",
        embedMetadata: "生成参数",
        embedPrompt: "提示词",
        embedWorkflow: "工作流",
        optionsHint: "三项都写入 PNG 元数据：参数=模型/种子/步数/CFG，提示词=正/负向，工作流=可在 ComfyUI 里拖回。非 PNG 图片不会写入。",
        embeddedLabel: "已嵌入",
        embedded: { metadata: "参数", prompt: "提示词", workflow: "工作流" },
        advanced: "高级",
        modelVersion: "模型版本 ID",
        modelVersionHint: "想把这张图挂到某个 LoRA/底模的版本下时填写；留空则不关联。",
        proxy: "代理",
        proxyAuto: "留空自动（系统代理优先）",
        proxyHint: "留空时先跟随系统 HTTP(S)_PROXY，连接失败会自动尝试直连；填 none 强制直连。",
        publishNow: "立即发布",
        draftHint: "取消勾选则存为草稿，之后可在 Civitai 上手动发布。",
        asset: "图片",
        uploadStage: "正在上传图片…",
        postStage: "正在创建帖子…",
        success: "已发布到 Civitai",
        successDraft: "已保存为 Civitai 草稿",
        openPost: "打开帖子",
        processing: "图片仍在审核/处理中，处理完成前不会公开显示。",
        missingKey: "请先填写 Civitai API Key。",
        keyOk: "连接正常",
        keyOkDetail: "账号 @{username}",
        keyUnverified: "无法验证 Key（Civitai 的 whoami 接口已下线）。这通常不代表 Key 无效，可直接发布试一次。",
        keyNotOnboarded: "Key 有效，但账号还没完成 onboarding；发帖会被 Civitai 拒绝。",
        keyMuted: "Key 有效，但账号被静音；发帖会被 Civitai 拒绝。",
        cannotResolve: "无法从这张卡片的预览地址解析出文件名。请切到网格视图后再试。",
        failed: "发布失败",
        unknown: "未知错误",
        typeOutput: "生成结果",
        typeInput: "导入文件",
        typeTemp: "临时文件",
        note: "提示",
        remember: "记住这个 Key",
        noPreview: "没有预览",
    },
    en: {
        publish: "Publish to Civitai",
        quickPublish: "Quick publish to Civitai",
        quickHint: "Publish immediately with the saved tags and metadata switches, without opening the editor",
        quickStarted: "Publishing in the background…",
        quickSuccess: "Published to Civitai",
        quickDraft: "Saved as a Civitai draft",
        quickFailed: "Quick publish failed",
        quickNoKey: "No Civitai API key configured yet",
        quickNoKeyDetail: "The publish window is open — after saving a key, use Quick publish.",
        dialogTitle: "Publish to Civitai",
        dialogKicker: "Civitai MCP",
        close: "Close",
        cancel: "Cancel",
        publishButton: "Publish",
        publishing: "Publishing…",
        apiKey: "API Key",
        getKey: "Get a key",
        keySaved: "Saved — leave blank to keep it",
        keyMissing: "No token yet. Add and verify one in the asset manager's settings.",
        openSettings: "Open settings…",
        keyPlaceholder: "Paste your Civitai API key",
        keyHint: "The key stays in user/default/comfyui-waxa-tools/civitai.json on this machine. A civitai.com browser session cannot replace it.",
        test: "Test connection",
        testing: "Testing…",
        testFailed: "Connection test failed",
        checkingBackend: "Checking the local backend…",
        backendDown: "The local ComfyUI backend did not answer (extension routes missing or version mismatch). This is not Civitai. Fully quit and restart ComfyUI, then hard-refresh with Ctrl+F5.",
        backendOk: "Local backend v{v} ready",
        backendUnknown: "backend unreachable",
        staleVersion: "Frontend v{js} does not match backend v{py}: ComfyUI is still running old code. Fully quit and restart ComfyUI, then hard-refresh with Ctrl+F5.",
        connecting: "Connecting to Civitai… {s}s",
        testTimeout: "Civitai did not answer within {s}s. Check your network/proxy, or set one under Advanced.",
        publishTimeout: "The publish request got no answer within 5 minutes. Check /waxa/civitai/publish in DevTools; if your local proxy is down, change it under Advanced.",
        title: "Title",
        detail: "Description",
        optional: "optional",
        tags: "Tags",
        tagsHint: "Comma separated, e.g. comfyui, portrait",
        optionsTitle: "Image metadata",
        embedMetadata: "Generation data",
        embedPrompt: "Prompt",
        embedWorkflow: "Workflow",
        optionsHint: "Written into the PNG: generation data (model/seed/steps/CFG), prompt (positive/negative), workflow (drag back into ComfyUI). Non-PNG images are uploaded as-is.",
        embeddedLabel: "Embedded",
        embedded: { metadata: "data", prompt: "prompt", workflow: "workflow" },
        advanced: "Advanced",
        modelVersion: "Model version ID",
        modelVersionHint: "Attach the post to a LoRA/checkpoint version. Leave blank to skip.",
        proxy: "Proxy",
        proxyAuto: "Blank = auto (system proxy first)",
        proxyHint: "Blank follows HTTP(S)_PROXY and falls back to a direct connection. Use none to force direct.",
        publishNow: "Publish immediately",
        draftHint: "Uncheck to save a draft you can publish on Civitai later.",
        asset: "Image",
        uploadStage: "Uploading image…",
        postStage: "Creating post…",
        success: "Published to Civitai",
        successDraft: "Saved as a Civitai draft",
        openPost: "Open post",
        processing: "The image is still being scanned and will stay hidden until it finishes.",
        missingKey: "Enter a Civitai API key first.",
        keyOk: "Connection works",
        keyOkDetail: "Account @{username}",
        keyUnverified: "Could not verify the key (Civitai's whoami endpoint is offline). That usually does not mean the key is bad — try publishing once.",
        keyNotOnboarded: "The key works, but the account has not finished onboarding, so Civitai will reject posts.",
        keyMuted: "The key works, but the account is muted, so Civitai will reject posts.",
        cannotResolve: "Could not read a filename from this card's preview URL. Try the grid view.",
        failed: "Publish failed",
        unknown: "Unknown error",
        typeOutput: "Generated",
        typeInput: "Imported",
        typeTemp: "Temporary",
        note: "Note",
        remember: "Remember this key",
        noPreview: "No preview",
    },
};

function isChinese() {
    const configured = app?.ui?.settings?.getSettingValue?.("Comfy.Locale");
    const locale = String(configured || navigator.language || "").toLowerCase();
    return locale.startsWith("zh");
}

const T = isChinese() ? STRINGS.zh : STRINGS.en;

function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function fallbackToast(kind, title, description) {
    // ComfyUI builds without extensionManager.toast still need visible
    // feedback; quick publish has no dialog to show the result in.
    const box = element("div", "waxa-civitai-toast");
    box.dataset.kind = kind;
    box.append(element("strong", "", title));
    if (description) box.append(element("span", "", description));
    document.body.append(box);
    window.setTimeout(() => box.remove(), 7000);
}

function toast(kind, title, description) {
    console[kind === "error" ? "error" : "info"](
        `Civitai: ${title}${description ? ` — ${description}` : ""}`,
    );
    try {
        const store = app?.extensionManager?.toast;
        if (typeof store?.add === "function") {
            store.add({
                severity: kind === "warning" ? "warn" : kind,
                summary: title,
                detail: description || "",
                life: 8000,
                closable: true,
            });
            return;
        }
        if (typeof store?.[kind] === "function") {
            store[kind](title, description ? { description } : undefined);
            return;
        }
    } catch (error) {
        console.warn("[waxa] toast failed:", error);
    }
    fallbackToast(kind, title, description);
}

function uiError(message, code) {
    const error = new Error(message);
    if (code) error.code = code;
    return error;
}

// Backstop for the UI: reject even if fetch/AbortController never settles.
function hardTimeout(promise, ms, message) {
    return new Promise((resolve, reject) => {
        const timer = window.setTimeout(() => {
            reject(uiError(message, "client_timeout"));
        }, ms);
        promise.then(
            (value) => {
                window.clearTimeout(timer);
                resolve(value);
            },
            (error) => {
                window.clearTimeout(timer);
                reject(error);
            },
        );
    });
}

async function requestJson(path, options = {}) {
    const { timeoutMs = 0, ...init } = options;
    const controller = timeoutMs ? new AbortController() : null;
    const timer = controller
        ? window.setTimeout(() => controller.abort(), timeoutMs)
        : 0;
    try {
        const response = await api.fetchApi(path, {
            cache: "no-store",
            ...init,
            signal: controller?.signal,
            headers: {
                "Content-Type": "application/json",
                ...(init.headers || {}),
            },
        });
        const text = await response.text();
        let data = {};
        if (text) {
            try {
                data = JSON.parse(text);
            } catch {
                data = { error: text };
            }
        }
        if (!response.ok || data?.error) {
            const error = new Error(data?.error || `HTTP ${response.status}`);
            error.code = data?.code;
            error.status = response.status;
            throw error;
        }
        return data;
    } catch (error) {
        // ComfyUI's fetchApi aborts with a "TimeoutError" DOMException; older
        // frontends only produce "AbortError" from the signal we pass in.
        if (
            error?.name === "AbortError" ||
            error?.name === "TimeoutError" ||
            error?.code === "client_timeout"
        ) {
            const timeout = new Error(
                T.testTimeout.replace("{s}", String(Math.round(timeoutMs / 1000))),
            );
            timeout.code = "client_timeout";
            throw timeout;
        }
        throw error;
    } finally {
        if (timer) window.clearTimeout(timer);
    }
}

function stripExtension(name) {
    return String(name || "")
        .replace(/\.[A-Za-z0-9]{1,8}$/, "")
        .replace(/_\d{5}_?$/, "");
}

function assetTypeLabel(type) {
    if (type === "input") return T.typeInput;
    if (type === "temp") return T.typeTemp;
    return T.typeOutput;
}

// --------------------------------------------------------------------- menu hook

const state = {
    lastRow: null,
    scheduled: false,
    dialog: null,
    settings: null,
    backendVersion: "",
};

// One injection per menu opening. The value is the timestamp captured by the
// pointer/context-menu event, so re-opening the same menu (new timestamp)
// injects again, while the observer's own callback does not loop.
const injectedMenus = new WeakMap();
let menuHooksInstalled = false;

// Civitai is one of several output targets now, and the manager's settings
// dialog can turn it off. Everything below (native menu items, the asset
// window's items, P in the lightbox) reads this one flag.
let civitaiEnabled = true;

async function refreshCivitaiEnabled() {
    try {
        const settings = await requestJson("/waxa/publish/settings", {
            timeoutMs: 4000,
        });
        civitaiEnabled = settings?.civitai?.enabled !== false;
    } catch {
        // No such route on an older backend: keep the old behaviour.
        civitaiEnabled = true;
    }
}

function findAssetRow(target) {
    if (!(target instanceof Element)) return null;

    const direct =
        target.closest("[data-asset-id]") ||
        target.closest('[role="button"]');
    if (direct?.querySelector?.('img[src*="/view?"], video[src*="/view?"]')) {
        return direct;
    }

    // The list view has no data-asset-id, and the contextmenu target may be a
    // text span inside the row. Climb a few ancestors and take the first
    // reasonably sized container that owns a /view? media element.
    let node = target;
    for (let depth = 0; node && depth < 7; depth += 1, node = node.parentElement) {
        if (!(node instanceof Element)) break;
        if (node.querySelector?.('img[src*="/view?"], video[src*="/view?"]')) {
            const rect = node.getBoundingClientRect();
            if (rect.width > 0 && rect.width < 900) return node;
        }
    }
    return null;
}

function mediaFromRow(row) {
    if (!row) return null;
    return row.querySelector(
        'img[src*="/view?"], video[src*="/view?"], source[src*="/view?"]',
    );
}

function readAsset(row) {
    const media = mediaFromRow(row);
    if (!media) return null;
    const raw =
        media.currentSrc ||
        media.getAttribute("src") ||
        media.getAttribute("href") ||
        "";
    if (!raw) return null;

    let url;
    try {
        url = new URL(raw, window.location.origin);
    } catch {
        return null;
    }
    const filename = url.searchParams.get("filename");
    if (!filename) return null;
    if (!/\.(?:png|jpe?g|gif|webp|avif)$/i.test(filename)) return null;

    const type = url.searchParams.get("type") || "output";
    const subfolder = url.searchParams.get("subfolder") || "";
    const alt = media.getAttribute("alt") || filename;
    return {
        filename,
        type,
        subfolder,
        title: stripExtension(alt),
        previewUrl: raw,
    };
}

function looksLikeAssetMenu(menu) {
    if (
        menu.querySelector(
            '[class*="lucide--trash-2"], [class*="lucide--download"], ' +
                '[class*="comfy--workflow"], [class*="lucide--zoom-in"]',
        )
    ) {
        return true;
    }
    const text = menu.textContent || "";
    return [
        "Download",
        "下载",
        "Inspect",
        "检查",
        "Copy job ID",
        "复制任务 ID",
        "Insert as node",
        "插入",
        "Delete",
        "删除",
    ].some((hint) => text.includes(hint));
}

function menuScore(menu) {
    const rect = menu.getBoundingClientRect();
    const anchor = state.lastRow;
    if (!anchor) return rect.top;
    if (Number.isFinite(anchor.x) && Number.isFinite(anchor.y)) {
        const dx = Math.max(rect.left - anchor.x, 0, anchor.x - rect.right);
        const dy = Math.max(rect.top - anchor.y, 0, anchor.y - rect.bottom);
        return -(dx * dx + dy * dy);
    }
    const rowRect = anchor.row.getBoundingClientRect();
    const dx = Math.max(rect.left - rowRect.right, 0, rowRect.left - rect.right);
    const dy = Math.max(rect.top - rowRect.bottom, 0, rowRect.top - rect.bottom);
    return -(dx * dx + dy * dy);
}

function closeNativeMenu(menu) {
    for (const target of [document, menu]) {
        target.dispatchEvent(
            new KeyboardEvent("keydown", {
                key: "Escape",
                code: "Escape",
                keyCode: 27,
                which: 27,
                bubbles: true,
                cancelable: true,
            }),
        );
    }
}

function buildActionItem(iconClass, labelText, hint, onActivate) {
    const item = element("div");
    item.dataset[MENU_MARK] = "1";
    item.setAttribute("role", "menuitem");
    item.setAttribute("tabindex", "0");
    item.className =
        "flex min-h-8 cursor-default items-center gap-2 rounded-md px-3 py-1.5 text-sm outline-none";
    if (hint) item.title = hint;

    const icon = element("i", `pi ${iconClass}`);
    icon.setAttribute("aria-hidden", "true");
    icon.style.fontSize = "14px";
    const label = element("span", "min-w-0 flex-1");
    label.append(element("span", "block truncate", labelText));
    item.append(icon, label);

    const highlight = () => item.classList.add("bg-accent");
    const unhighlight = () => item.classList.remove("bg-accent");
    item.addEventListener("mouseenter", highlight);
    item.addEventListener("mouseleave", unhighlight);

    const activate = (event) => {
        event.preventDefault();
        event.stopPropagation();
        unhighlight();
        onActivate();
    };
    item.addEventListener("click", activate);
    item.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") activate(event);
    });
    return item;
}

function buildMenuItem(asset, menu) {
    return buildActionItem("pi-cloud-upload", T.publish, "", () => {
        closeNativeMenu(menu);
        void openPublishDialog(asset);
    });
}

function buildQuickMenuItem(asset, menu) {
    return buildActionItem("pi-bolt", T.quickPublish, T.quickHint, () => {
        closeNativeMenu(menu);
        void quickPublish(asset);
    });
}

function injectIntoOpenMenu() {
    const anchor = state.lastRow;
    if (!anchor || Date.now() - anchor.at > 4000) return;

    const menus = [...document.querySelectorAll('[role="menu"]')].filter(
        (menu) => {
            // The Waxa asset browser draws its own menu and already has both
            // CivitAI entries; injecting here is what produced duplicates.
            if (menu.classList.contains("waxa-assets-menu")) return false;
            const rect = menu.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
        },
    );
    if (!menus.length) return;

    const menu = menus.sort((a, b) => menuScore(b) - menuScore(a))[0];
    if (!looksLikeAssetMenu(menu)) return;

    const injectionToken = String(anchor.at);
    if (injectedMenus.get(menu) === injectionToken) return;

    const asset = readAsset(anchor.row);
    if (!asset) return;

    // Prepending our own item is itself a DOM mutation. The observer would
    // otherwise inject again and again in a loop.
    injectedMenus.set(menu, injectionToken);

    // dataset.waxaCivitai becomes data-waxa-civitai; the camelCase selector
    // form never matched, so reused menu nodes could keep stale items.
    for (const old of menu.querySelectorAll("[data-waxa-civitai]")) {
        old.remove();
    }
    const separator = element("div", "my-1 h-px bg-border/50");
    separator.dataset[MENU_MARK] = "1";
    menu.prepend(
        buildMenuItem(asset, menu),
        buildQuickMenuItem(asset, menu),
        separator,
    );
}

function scheduleInjection() {
    if (!civitaiEnabled) return;
    if (state.scheduled) return;
    state.scheduled = true;
    requestAnimationFrame(() => {
        requestAnimationFrame(() => {
            state.scheduled = false;
            injectIntoOpenMenu();
        });
    });
}

function rememberRow(row, point) {
    if (!row) return;
    state.lastRow = {
        row,
        at: Date.now(),
        x: point?.clientX,
        y: point?.clientY,
    };
}

function installMenuHooks() {
    if (menuHooksInstalled) return;
    menuHooksInstalled = true;

    document.addEventListener(
        "pointerdown",
        (event) => {
            const row = findAssetRow(event.target);
            if (row) rememberRow(row, event);
        },
        true,
    );

    document.addEventListener(
        "contextmenu",
        (event) => {
            const row = findAssetRow(event.target);
            if (!row) return;
            rememberRow(row, event);
            scheduleInjection();
        },
        true,
    );

    document.addEventListener(
        "click",
        (event) => {
            const button = event.target?.closest?.("button[aria-label]");
            if (!button) return;
            const label = String(button.getAttribute("aria-label") || "");
            if (!/more options|更多选项|更多操作/i.test(label)) return;
            const row = findAssetRow(button);
            if (!row) return;
            rememberRow(row, event);
            scheduleInjection();
        },
        true,
    );

    // The menu is teleported into <body> after the contextmenu handler runs.
    // A mutation observer catches both right-click and the ellipsis button.
    new MutationObserver(() => {
        if (state.lastRow && Date.now() - state.lastRow.at < 4000) {
            scheduleInjection();
        }
    }).observe(document.body, { childList: true, subtree: true });
}

// ------------------------------------------------------------------------ dialog

function hasConfiguredKey(settings) {
    return Boolean(settings?.has_key || settings?.has_env_key);
}

// One-click publish with the saved defaults. Deliberately does not open the
// dialog: the toast reports the outcome and the full result goes to console.
async function quickPublish(asset) {
    if (!civitaiEnabled) return;
    let settings;
    try {
        settings = await requestJson(`${API_BASE}/settings`, { timeoutMs: 5000 });
    } catch (error) {
        toast("error", T.quickFailed, error.message || T.unknown);
        return;
    }
    if (settings.version !== PLUGIN_VERSION) {
        toast(
            "error",
            T.quickFailed,
            T.staleVersion
                .replace("{js}", PLUGIN_VERSION)
                .replace("{py}", settings.version || "?"),
        );
        return;
    }
    if (!hasConfiguredKey(settings)) {
        toast("warning", T.quickNoKey, T.quickNoKeyDetail);
        // The only reason to interrupt here: the key lives in the dialog.
        void openPublishDialog(asset);
        return;
    }

    state.settings = settings;
    const name = asset.title || asset.filename;
    toast("info", T.quickStarted, name);
    try {
        const result = await hardTimeout(
            requestJson(`${API_BASE}/publish`, {
                method: "POST",
                timeoutMs: 300000,
                body: JSON.stringify({
                    filename: asset.filename,
                    type: asset.type,
                    subfolder: asset.subfolder,
                    title: asset.title || "",
                    detail: asset.description || "",
                    tags: Array.isArray(asset.tags) && asset.tags.length
                        ? asset.tags
                        : settings.default_tags || [],
                    publish: settings.publish_immediately !== false,
                    embed_metadata: settings.embed_metadata !== false,
                    embed_prompt: settings.embed_prompt !== false,
                    embed_workflow: settings.embed_workflow === true,
                }),
            }),
            305000,
            T.publishTimeout,
        );
        console.info("[waxa] quick publish:", result);
        toast(
            "success",
            result.published ? T.quickSuccess : T.quickDraft,
            result.post_url || name,
        );
    } catch (error) {
        console.error("[waxa] quick publish failed:", error);
        toast("error", T.quickFailed, error.message || T.unknown);
        if (error.code === "missing_api_key") {
            void openPublishDialog(asset);
        }
    }
}

function closeDialog() {
    if (!state.dialog) return;
    // The token hint listener belongs to this dialog instance; a stale one would
    // keep writing into removed nodes.
    globalThis.document.removeEventListener(
        "waxa:publish-settings",
        state.dialog.onSettings,
    );
    for (const id of state.dialog.intervals || []) window.clearInterval(id);
    for (const id of state.dialog.timeouts || []) window.clearTimeout(id);
    state.dialog.backdrop.remove();
    state.dialog = null;
}

function setStatus(status, message, kind = "info") {
    // Callers pass the status *element* (see dialogStatus()). Passing the
    // dialog object here used to throw before the request was even sent.
    if (!status) return;
    status.hidden = !message;
    status.textContent = message || "";
    status.dataset.kind = kind;
    if (message) {
        // The status box sits at the bottom of a scrollable modal, below the
        // fold on small windows. Without this, a test result can be invisible.
        try {
            status.scrollIntoView({ block: "nearest", inline: "nearest" });
        } catch {
            // Detached node (dialog closed mid-request) — nothing to scroll.
        }
    }
}

function field(labelText, control, hint) {
    const wrapper = element("label", "waxa-civitai-field");
    const label = element("span", "waxa-civitai-label", labelText);
    wrapper.append(label, control);
    if (hint) wrapper.append(element("span", "waxa-civitai-hint", hint));
    return wrapper;
}

function parseTags(value) {
    return String(value || "")
        .split(/[,，]/)
        .map((tag) => tag.trim().replace(/^#/, "").trim())
        .filter(Boolean);
}

function debounce(fn, wait) {
    let timer = 0;
    return (...args) => {
        window.clearTimeout(timer);
        timer = window.setTimeout(() => fn(...args), wait);
    };
}

let openDialogToken = 0;

async function openPublishDialog(asset) {
    if (!civitaiEnabled) return;
    const token = ++openDialogToken;
    closeDialog();

    try {
        state.settings = await requestJson(`${API_BASE}/settings`, {
            timeoutMs: 8000,
        });
        state.backendVersion = String(state.settings.version || "");
    } catch (error) {
        state.settings = {
            has_key: false,
            key_hint: "",
            default_tags: [],
            publish_immediately: true,
        };
        state.backendVersion = "";
    }
    if (token !== openDialogToken) return;
    closeDialog();

    const backdrop = element("div", "waxa-civitai-backdrop");
    const dialog = element("div", "waxa-civitai-modal");
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-labelledby", "waxa-civitai-title");

    const header = element("header", "waxa-civitai-header");
    const heading = element("div", "waxa-civitai-heading");
    const backendLabel = state.backendVersion
        ? `backend v${state.backendVersion}`
        : T.backendUnknown;
    const kicker = element(
        "span",
        "waxa-civitai-kicker",
        `${T.dialogKicker} · v${PLUGIN_VERSION} · ${backendLabel}`,
    );
    if (!state.backendVersion || state.backendVersion !== PLUGIN_VERSION) {
        kicker.style.color = "#ffb4b4";
    }
    heading.append(
        kicker,
        Object.assign(element("h2", "", T.dialogTitle), {
            id: "waxa-civitai-title",
        }),
    );
    const close = element("button", "waxa-civitai-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", T.close);
    close.addEventListener("click", closeDialog);
    header.append(heading, close);

    const body = element("div", "waxa-civitai-body");

    const assetBox = element("div", "waxa-civitai-asset");
    const thumb = element("img", "waxa-civitai-thumb");
    thumb.alt = asset.title || asset.filename;
    if (asset.previewUrl) thumb.src = asset.previewUrl;
    else thumb.remove();
    const assetMeta = element("div", "waxa-civitai-asset-meta");
    assetMeta.append(
        element("strong", "", asset.title || asset.filename),
        element(
            "span",
            "",
            [
                assetTypeLabel(asset.type),
                asset.subfolder ? `· ${asset.subfolder}` : "",
                asset.filename,
            ]
                .filter(Boolean)
                .join(" "),
        ),
    );
    assetBox.append(thumb, assetMeta);
    body.append(assetBox);

    // The token lives in the asset manager's settings dialog, together with the
    // other publish targets. This dialog only offers to open it when the token
    // is missing, and re-tests the saved key on demand.
    const keyRow = element("div", "waxa-civitai-key-row");
    const testButton = element("button", "waxa-civitai-button secondary", T.test);
    testButton.type = "button";
    keyRow.append(testButton);

    const keyField = element("div", "waxa-civitai-field");
    const keyLabel = element("span", "waxa-civitai-label");
    keyLabel.append(element("span", "", T.apiKey));
    const keyLink = element("a", "waxa-civitai-link", T.getKey);
    keyLink.href = "https://civitai.com/user/account";
    keyLink.target = "_blank";
    keyLink.rel = "noreferrer";
    keyLabel.append(keyLink);
    const settingsLink = element("button", "waxa-civitai-link", T.openSettings);
    settingsLink.type = "button";
    settingsLink.addEventListener("click", () => {
        document.dispatchEvent(new CustomEvent("waxa:open-settings"));
    });
    const keyHint = element(
        "span",
        "waxa-civitai-hint",
        state.settings.has_key
            ? `${T.keySaved} (${state.settings.key_hint})`
            : T.keyMissing,
    );
    const paintKeyState = () => {
        const has = hasConfiguredKey(state.settings);
        keyHint.textContent = has
            ? `${T.keySaved} (${state.settings.key_hint})`
            : T.keyMissing;
        settingsLink.hidden = has;
    };
    paintKeyState();
    keyField.append(keyLabel, keyHint, keyRow, settingsLink);
    body.append(keyField);

    // Coming back from the settings dialog: pick up a token saved there.
    const onSettings = async () => {
        try {
            state.settings = await requestJson(`${API_BASE}/settings`, {
                timeoutMs: 8000,
            });
            paintKeyState();
        } catch {
            // Keep the old hint if the backend does not answer.
        }
    };
    document.addEventListener("waxa:publish-settings", onSettings);

    const titleInput = element("input", "waxa-civitai-input");
    titleInput.value = asset.title || stripExtension(asset.filename);
    titleInput.maxLength = 100;
    body.append(field(T.title, titleInput));

    const detailInput = element("textarea", "waxa-civitai-input waxa-civitai-textarea");
    detailInput.rows = 4;
    // The asset manager stores a description per asset; use it instead of
    // asking for the same text again.
    detailInput.value = asset.description || "";
    body.append(field(T.detail, detailInput, T.optional));

    const tagsInput = element("input", "waxa-civitai-input");
    // Per-asset tags (minus the manager's rating tags) win over the defaults.
    const presetTags = Array.isArray(asset.tags) && asset.tags.length
        ? asset.tags
        : state.settings.default_tags || [];
    tagsInput.value = presetTags.join(", ");
    body.append(field(T.tags, tagsInput, T.tagsHint));

    const options = element("div", "waxa-civitai-options");
    options.append(element("span", "waxa-civitai-label", T.optionsTitle));
    const optionGrid = element("div", "waxa-civitai-option-grid");
    const embedInputs = {};
    for (const [key, label, fallback] of [
        ["embed_metadata", T.embedMetadata, true],
        ["embed_prompt", T.embedPrompt, true],
        ["embed_workflow", T.embedWorkflow, false],
    ]) {
        const row = element("label", "waxa-civitai-check");
        const input = element("input");
        input.type = "checkbox";
        input.checked =
            state.settings[key] === undefined
                ? fallback
                : state.settings[key] === true;
        row.append(input, element("span", "", label));
        optionGrid.append(row);
        embedInputs[key] = input;
    }
    options.append(optionGrid, element("span", "waxa-civitai-hint", T.optionsHint));
    body.append(options);

    const advanced = element("details", "waxa-civitai-advanced");
    const summary = element("summary", "", T.advanced);
    const versionInput = element("input", "waxa-civitai-input");
    versionInput.type = "number";
    versionInput.min = "1";
    versionInput.placeholder = "123456";
    const proxyInput = element("input", "waxa-civitai-input");
    proxyInput.value = state.settings.proxy || "";
    proxyInput.placeholder = state.settings.env_proxy
        ? `${T.proxyAuto} — ${state.settings.env_proxy}`
        : T.proxyAuto;
    advanced.append(
        summary,
        field(T.modelVersion, versionInput, T.modelVersionHint),
        field(T.proxy, proxyInput, T.proxyHint),
    );
    body.append(advanced);

    const persistSettings = debounce(() => {
        void requestJson(`${API_BASE}/settings`, {
            method: "POST",
            timeoutMs: 8000,
            body: JSON.stringify({
                proxy: proxyInput.value.trim(),
                embed_metadata: embedInputs.embed_metadata.checked,
                embed_prompt: embedInputs.embed_prompt.checked,
                embed_workflow: embedInputs.embed_workflow.checked,
                // Read lazily: these inputs are created below, but the
                // debounced callback only runs after the dialog is built.
                publish_immediately: publishInput.checked,
                default_tags: parseTags(tagsInput.value),
            }),
        })
            .then((saved) => {
                state.settings = saved;
            })
            .catch(() => {
                // The switches still apply to this publish request.
            });
    }, 350);
    for (const input of Object.values(embedInputs)) {
        input.addEventListener("change", persistSettings);
    }
    proxyInput.addEventListener("change", persistSettings);
    tagsInput.addEventListener("change", persistSettings);

    const publishRow = element("label", "waxa-civitai-check");
    const publishInput = element("input");
    publishInput.type = "checkbox";
    publishInput.checked = state.settings.publish_immediately !== false;
    publishInput.addEventListener("change", persistSettings);
    publishRow.append(publishInput, element("span", "", T.publishNow));
    body.append(publishRow, element("span", "waxa-civitai-hint", T.draftHint));

    const status = element("div", "waxa-civitai-status");
    status.hidden = true;
    body.append(status);

    const footer = element("footer", "waxa-civitai-footer");
    const cancel = element("button", "waxa-civitai-button", T.cancel);
    cancel.type = "button";
    cancel.addEventListener("click", closeDialog);
    const publishButton = element("button", "waxa-civitai-button primary", T.publishButton);
    publishButton.type = "button";
    footer.append(cancel, publishButton);

    dialog.append(header, body, footer);
    backdrop.append(dialog);
    document.body.append(backdrop);
    const intervals = new Set();
    const timeouts = new Set();
    state.dialog = {
        backdrop,
        dialog,
        status,
        publishButton,
        cancel,
        testButton,
        onSettings,
        intervals,
        timeouts,
    };

    const onKeyDown = (event) => {
        if (event.key === "Escape") {
            event.stopPropagation();
            closeDialog();
        }
    };
    dialog.addEventListener("keydown", onKeyDown);
    backdrop.addEventListener("click", (event) => {
        if (event.target === backdrop) closeDialog();
    });

    if (state.settings.has_key) {
        titleInput.focus();
        titleInput.select();
    } else {
        settingsLink.focus();
    }

    testButton.addEventListener("click", async () => {
        if (testButton.disabled) return;
        if (!hasConfiguredKey(state.settings)) {
            setStatus(dialogStatus(), T.missingKey, "error");
            settingsLink.focus();
            return;
        }
        testButton.disabled = true;
        testButton.textContent = T.testing;
        let ticker = 0;
        try {
            // Layer 1: is this page talking to the new local backend at all?
            // A stale JS/Python install must not look like a Civitai timeout.
            setStatus(dialogStatus(), T.checkingBackend, "info");
            let ping;
            try {
                ping = await hardTimeout(
                    requestJson(`${API_BASE}/settings`, { timeoutMs: 4000 }),
                    5000,
                    T.backendDown,
                );
            } catch (error) {
                throw uiError(
                    `${T.backendDown}\n\n${error.message || error}`,
                    "backend_unreachable",
                );
            }
            const backendVersion = String(ping?.version || "");
            console.info(
                `[waxa] civitai test: backend=${backendVersion || "unknown"} ` +
                    `frontend=${PLUGIN_VERSION}`,
            );
            if (backendVersion !== PLUGIN_VERSION) {
                throw uiError(
                    T.staleVersion
                        .replace("{js}", PLUGIN_VERSION)
                        .replace("{py}", backendVersion || "?"),
                    "version_mismatch",
                );
            }

            // Layer 2: the Civitai MCP call itself.
            const startedAt = Date.now();
            let seconds = 0;
            const prefix = `${T.backendOk.replace("{v}", backendVersion)} · `;
            const paint = () => {
                setStatus(
                    dialogStatus(),
                    prefix + T.connecting.replace("{s}", String(seconds)),
                    "info",
                );
            };
            paint();
            ticker = window.setInterval(() => {
                seconds = Math.floor((Date.now() - startedAt) / 1000);
                paint();
            }, 1000);
            intervals.add(ticker);

            const result = await hardTimeout(
                requestJson(`${API_BASE}/whoami`, {
                    method: "POST",
                    timeoutMs: 19000,
                    body: JSON.stringify({
                        proxy: proxyInput.value.trim(),
                    }),
                }),
                21000,
                T.testTimeout.replace("{s}", "21"),
            );
            if (result.verified === false) {
                setStatus(
                    dialogStatus(),
                    result.warning || T.keyUnverified,
                    "warning",
                );
            } else if (result.isOnboarded === false) {
                setStatus(dialogStatus(), T.keyNotOnboarded, "warning");
            } else if (result.isMuted === true) {
                setStatus(dialogStatus(), T.keyMuted, "warning");
            } else {
                const username = result.username || "?";
                setStatus(
                    dialogStatus(),
                    `${T.keyOk} — ${T.keyOkDetail.replace("{username}", username)}`,
                    "success",
                );
            }
            // Remember the options the user just tested with.
            try {
                state.settings = await requestJson(`${API_BASE}/settings`, {
                    method: "POST",
                    timeoutMs: 8000,
                    body: JSON.stringify({
                        proxy: proxyInput.value.trim(),
                        embed_metadata: embedInputs.embed_metadata.checked,
                        embed_prompt: embedInputs.embed_prompt.checked,
                        embed_workflow: embedInputs.embed_workflow.checked,
                    }),
                });
            } catch {
                // Testing still succeeded even if the settings could not be saved.
            }
        } catch (error) {
            console.warn("[waxa] civitai connection test failed:", error);
            setStatus(dialogStatus(), error.message || T.unknown, "error");
            toast("error", T.testFailed, error.message || T.unknown);
        } finally {
            window.clearInterval(ticker);
            intervals.delete(ticker);
            testButton.disabled = false;
            testButton.textContent = T.test;
        }
    });

    function dialogStatus() {
        return state.dialog?.status || status;
    }

    publishButton.addEventListener("click", async () => {
        if (publishButton.disabled) return;
        if (!hasConfiguredKey(state.settings)) {
            setStatus(dialogStatus(), T.missingKey, "error");
            settingsLink.focus();
            return;
        }
        if (state.backendVersion && state.backendVersion !== PLUGIN_VERSION) {
            setStatus(
                dialogStatus(),
                T.staleVersion
                    .replace("{js}", PLUGIN_VERSION)
                    .replace("{py}", state.backendVersion),
                "error",
            );
            return;
        }

        publishButton.disabled = true;
        publishButton.textContent = T.publishing;
        cancel.disabled = true;
        testButton.disabled = true;

        const payload = {
            filename: asset.filename,
            type: asset.type,
            subfolder: asset.subfolder,
            title: titleInput.value.trim(),
            detail: detailInput.value,
            tags: parseTags(tagsInput.value),
            publish: publishInput.checked,
            model_version_id: versionInput.value
                ? Number(versionInput.value)
                : undefined,
            proxy: proxyInput.value.trim() || undefined,
            embed_metadata: embedInputs.embed_metadata.checked,
            embed_prompt: embedInputs.embed_prompt.checked,
            embed_workflow: embedInputs.embed_workflow.checked,
        };

        let stageText = T.uploadStage;
        setStatus(dialogStatus(), stageText, "info");
        const startedAt = Date.now();
        const ticker = window.setInterval(() => {
            const seconds = Math.floor((Date.now() - startedAt) / 1000);
            setStatus(dialogStatus(), `${stageText} (${seconds}s)`, "info");
        }, 1000);
        intervals.add(ticker);
        const stageTimer = window.setTimeout(() => {
            stageText = T.postStage;
        }, 1200);
        timeouts.add(stageTimer);

        try {
            const result = await hardTimeout(
                requestJson(`${API_BASE}/publish`, {
                    method: "POST",
                    timeoutMs: 300000,
                    body: JSON.stringify(payload),
                }),
                305000,
                T.publishTimeout,
            );
            window.clearTimeout(stageTimer);
            window.clearInterval(ticker);
            timeouts.delete(stageTimer);
            intervals.delete(ticker);

            try {
                state.settings = await requestJson(`${API_BASE}/settings`, {
                    method: "POST",
                    timeoutMs: 8000,
                    body: JSON.stringify({
                        proxy: proxyInput.value.trim(),
                        embed_metadata: embedInputs.embed_metadata.checked,
                        embed_prompt: embedInputs.embed_prompt.checked,
                        embed_workflow: embedInputs.embed_workflow.checked,
                    }),
                });
            } catch {
                // A failed save must not hide a successful publish.
            }

            const statusEl = dialogStatus();
            statusEl.hidden = false;
            statusEl.dataset.kind = "success";
            statusEl.replaceChildren();
            statusEl.append(
                element(
                    "div",
                    "waxa-civitai-status-title",
                    payload.publish ? T.success : T.successDraft,
                ),
            );
            if (result.note) {
                statusEl.append(
                    element("div", "waxa-civitai-status-note", `${T.note}: ${result.note}`),
                );
            }
            if (result.processing_image_ids?.length) {
                statusEl.append(
                    element("div", "waxa-civitai-status-note", T.processing),
                );
            }
            if (result.embedded?.length) {
                const labels = result.embedded
                    .map((key) => T.embedded[key] || key)
                    .join(" · ");
                statusEl.append(
                    element(
                        "div",
                        "waxa-civitai-status-note",
                        `${T.embeddedLabel}: ${labels}`,
                    ),
                );
            }
            if (result.post_url) {
                try {
                    const parsed = new URL(result.post_url, window.location.origin);
                    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
                        const link = element("a", "waxa-civitai-link", T.openPost);
                        link.href = parsed.href;
                        link.target = "_blank";
                        link.rel = "noreferrer";
                        statusEl.append(link);
                    }
                } catch {
                    // Ignore malformed external URL.
                }
            }

            publishButton.remove();
            cancel.textContent = T.close;
            cancel.disabled = false;
            testButton.disabled = false;
        } catch (error) {
            window.clearTimeout(stageTimer);
            window.clearInterval(ticker);
            timeouts.delete(stageTimer);
            intervals.delete(ticker);
            const statusEl = dialogStatus();
            setStatus(statusEl, error.message || T.unknown, "error");
            toast("error", T.failed, error.message || T.unknown);
            if (error.code === "missing_api_key" || error.status === 401) {
                settingsLink.focus();
            }
            publishButton.disabled = false;
            publishButton.textContent = T.publishButton;
            cancel.disabled = false;
            testButton.disabled = false;
        }
    });
}

// ----------------------------------------------------------------------- extension

// Cross-extension hook: the Waxa asset window draws its own cards, so the
// native right-click menu never fires there. Expose the same publish flow with
// a plain asset descriptor {filename, type, subfolder, title}.
window.waxaCivitai = {
    open(asset) {
        if (!asset?.filename) return false;
        void openPublishDialog(asset);
        return true;
    },
    quick(asset) {
        if (!asset?.filename) return false;
        void quickPublish(asset);
        return true;
    },
};

if (app) {
    app.registerExtension({
        name: EXTENSION_NAME,
        async setup() {
            console.info(`[waxa] Civitai publish extension v${PLUGIN_VERSION} loaded`);
            const stylesheet = document.createElement("link");
            stylesheet.rel = "stylesheet";
            stylesheet.href = new URL("./civitai_v025.css", import.meta.url).href;
            document.head.append(stylesheet);
            await refreshCivitaiEnabled();
            // The manager's settings dialog flips the flag mid-session.
            document.addEventListener(
                "waxa:publish-settings",
                () => void refreshCivitaiEnabled(),
            );
            installMenuHooks();
        },
    });
}
