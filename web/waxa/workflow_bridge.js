/**
 * Shared "load an asset's embedded workflow into ComfyUI" bridge.
 *
 * The asset grid has its own copy of this logic; the project timeline and
 * other surfaces only have an asset id, so keep the transport here:
 *
 *  1. Inside a ComfyUI graph page (`window.app.handleFile`) load directly.
 *  2. Otherwise ask an open same-origin ComfyUI asset tab over BroadcastChannel.
 *  3. On the ComfyUI origin with no listening tab, open a graph tab that loads
 *     the workflow from `?waxa=workflow&asset=...` on boot.
 *  4. The standalone manager on its own port has no graph and cannot reach a
 *     ComfyUI tab cross-origin, so it gets a guidance toast instead of a dead
 *     tab.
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

function isStandaloneManager() {
    if (window.__WAXA_STANDALONE__ === true) return true;
    // The standalone process defaults to 8199; keep the fallback honest even
    // when the project page did not set the global flag.
    try {
        return window.location.port === "8199";
    } catch {
        return false;
    }
}

async function loadWorkflowLocally(assetId) {
    const id = encodeURIComponent(String(assetId));
    const [contentRes, metaRes] = await Promise.all([
        fetch(`/api/assets/${id}/content`),
        fetch(`/api/assets/${id}`).catch(() => null),
    ]);
    if (!contentRes.ok) throw new Error(`HTTP ${contentRes.status}`);
    const blob = await contentRes.blob();
    let filename = "workflow.png";
    try {
        if (metaRes && metaRes.ok) {
            const meta = await metaRes.json();
            if (meta?.name) filename = String(meta.name);
        }
    } catch {
        /* name is cosmetic */
    }
    if (typeof window.app?.handleFile !== "function") {
        throw new Error("当前页面没有 ComfyUI 画布");
    }
    await window.app.handleFile(
        new File([blob], filename, { type: blob.type || "image/png" }),
    );
}

/** Resolves true when a same-origin ComfyUI tab accepted the request. */
function requestWorkflowInComfyUITab(assetId) {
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

/**
 * @param {string} assetId
 * @param {{ flash?: (message: string, kind?: string) => void }} [hooks]
 * @returns {Promise<boolean>} whether the workflow was handed off
 */
export async function sendAssetWorkflowToComfyUI(assetId, hooks = {}) {
    const flash = typeof hooks.flash === "function" ? hooks.flash : () => {};
    const id = String(assetId || "").trim();
    if (!id) {
        flash("该片段没有关联资产，无法加载工作流", "error");
        return false;
    }
    try {
        if (typeof window.app?.handleFile === "function") {
            await loadWorkflowLocally(id);
            flash("工作流已载入 ComfyUI 画布", "success");
            return true;
        }
        if (await requestWorkflowInComfyUITab(id)) {
            flash("已发送到打开的 ComfyUI 页面", "success");
            return true;
        }
        if (isStandaloneManager()) {
            flash("独立管理页无法载入工作流，请在 ComfyUI 页面打开项目时间轴后再试", "error");
            return false;
        }
        const url = `${window.location.origin}/?waxa=workflow&asset=${encodeURIComponent(id)}`;
        const win = window.open(url, "_blank");
        if (!win) {
            flash("浏览器拦截了新标签页，请允许弹出窗口", "error");
            return false;
        }
        return true;
    } catch (error) {
        flash(error?.message || "工作流载入失败", "error");
        return false;
    }
}
