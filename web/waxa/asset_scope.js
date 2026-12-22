/**
 * Open the global asset manager restricted to a project/episode scope.
 *
 * The scoped view is the same grid as /waxa/assets (all batch actions,
 * shortcuts, versions, download, workflow handoff); the studio "设定" grids
 * keep their grouping/category/audio concepts and link here for bulk work.
 */
export function scopedAssetsUrl({
    projectId,
    projectName = "",
    episodeId = "",
    episodeName = "",
    includePublic = false,
} = {}) {
    const params = new URLSearchParams();
    params.set("scope_project_id", String(projectId || ""));
    if (episodeId) params.set("scope_episode_id", String(episodeId));
    if (includePublic && episodeId) params.set("scope_public", "1");
    if (projectName) params.set("pn", projectName);
    if (episodeName) params.set("en", episodeName);
    return `/waxa/assets?${params.toString()}`;
}

export function openScopedAssets(hooks, scope) {
    const url = scopedAssetsUrl(scope);
    const win = window.open(url, "_blank", "noopener");
    if (!win && typeof hooks?.flash === "function") {
        hooks.flash("浏览器拦截了新标签页，请允许弹出窗口", "error");
    }
    return url;
}
