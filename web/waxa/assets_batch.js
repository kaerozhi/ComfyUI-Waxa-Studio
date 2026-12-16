/**
 * Batch actions for the asset manager.
 *
 * Rating, tagging and deletion collapse into one `/waxa/assets/batch` request;
 * the previous implementation awaited one request per selected asset, which
 * made a page of selections notably slower and hammered the SQLite write lock.
 */

export function batchRatingChoices(T) {
    return [
        ["", () => T.batchRate],
        ["0", () => T.batchRateClear],
        ["5", "★5"],
        ["4", "★4"],
        ["3", "★3"],
        ["2", "★2"],
        ["1", "★1"],
    ];
}

export function createBatchActions({
    apiJson,
    T,
    toast,
    state,
    parseTags,
    paintSelection,
}) {
    const missingIds = (ids, result) => {
        const missing = new Set(result?.missing || []);
        return ids.filter((id) => missing.has(id)).length;
    };

    async function batchRate(current, rating) {
        const ids = [...current.selected];
        if (!ids.length) return;
        current.status.dataset.kind = "info";
        current.status.textContent = T.batchWorking
            .replace("{done}", "0")
            .replace("{total}", String(ids.length));
        let updated = 0;
        let failed = 0;
        try {
            const result = await apiJson("/waxa/assets/batch", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ action: "rate", ids, rating }),
            });
            updated = Number(result?.updated_count) || 0;
            failed = Math.max(0, ids.length - updated);
        } catch (error) {
            failed = ids.length;
            console.warn("Waxa assets: batch rating failed", error);
        }
        current.selected.clear();
        const title = (rating > 0 ? T.batchRatingDone : T.batchRatingCleared)
            .replace("{n}", String(updated))
            .replace("{rating}", String(rating));
        toast(
            failed ? "warning" : "success",
            title,
            failed ? T.batchPartly.replace("{n}", String(failed)) : "",
        );
        await current.fetchPage(current.page || 1);
    }

    async function batchTag(current, value) {
        const tags = parseTags(value);
        if (!tags.length) return;
        const ids = [...current.selected];
        if (!ids.length) return;
        current.status.dataset.kind = "info";
        current.status.textContent = T.batchWorking
            .replace("{done}", "0")
            .replace("{total}", String(ids.length));
        let processed = 0;
        let failed = 0;
        try {
            const result = await apiJson("/waxa/assets/batch", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ action: "tag_add", ids, tags }),
            });
            const missing = missingIds(ids, result);
            processed = Math.max(0, ids.length - missing);
            failed = Math.max(0, ids.length - processed);
        } catch (error) {
            failed = ids.length;
            console.warn("Waxa assets: batch tagging failed", error);
        }
        current.selected.clear();
        toast(
            failed ? "warning" : "success",
            T.batchTagsDone.replace("{n}", String(processed)),
            failed
                ? [tags.join(", "), T.batchPartly.replace("{n}", String(failed))]
                      .filter(Boolean)
                      .join(" · ")
                : tags.join(", "),
        );
        await current.fetchPage(current.page || 1);
    }

    async function batchDelete(current, deleteFile) {
        const ids = [...current.selected];
        if (!ids.length) return;
        const question = (
            deleteFile ? T.batchDeleteConfirm : T.batchRemoveConfirm
        ).replace("{n}", String(ids.length));
        if (!window.confirm(question)) return;
        current.status.dataset.kind = "info";
        current.status.textContent = T.batchWorking
            .replace("{done}", "0")
            .replace("{total}", String(ids.length));
        let deleted = 0;
        let failed = 0;
        let shared = 0;
        try {
            const result = await apiJson("/waxa/assets/batch", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    action: "delete",
                    ids,
                    delete_file: Boolean(deleteFile),
                }),
            });
            deleted = Number(result?.deleted_count) || 0;
            failed = Number(result?.failed_count) || 0;
            shared = Number(result?.shared_count) || 0;
            for (const id of result?.deleted || ids) {
                state.meta.delete(id);
                state.cache.delete(id);
            }
        } catch (error) {
            failed = ids.length;
            console.warn("Waxa assets: batch delete failed", error);
        }
        current.selected.clear();
        const detail = shared
            ? [
                  T.deleteFileShared,
                  failed ? T.batchPartly.replace("{n}", String(failed)) : "",
              ]
                  .filter(Boolean)
                  .join(" · ")
            : failed
              ? T.batchPartly.replace("{n}", String(failed))
              : "";
        toast(
            failed ? "warning" : "success",
            T.batchDone.replace("{n}", String(deleted)),
            detail,
        );
        await current.fetchPage(current.page || 1);
    }

    async function batchArchive(current) {
        await batchDelete(current, false);
    }

    async function batchWipe(current) {
        await batchDelete(current, true);
    }

    /**
     * Move the selection under each file's own media root: output stays in
     * output and temp stays in temp, so mixed selections never cross roots.
     */
    async function batchMove(current, folder, ids = null) {
        const targets = ids ? [...ids] : [...current.selected];
        if (!targets.length) return 0;
        current.status.dataset.kind = "info";
        current.status.textContent = T.batchWorking
            .replace("{done}", "0")
            .replace("{total}", String(targets.length));
        const result = await apiJson("/waxa/assets/move", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids: targets, folder }),
        });
        if (!ids) current.selected.clear();
        const moved = Number(result.moved) || 0;
        const failed = Number(result.failed) || 0;
        toast(
            failed ? "warning" : "success",
            T.batchMoveDone.replace("{n}", String(moved)),
            failed ? T.batchMoveFailed.replace("{n}", String(failed)) : "",
        );
        const keep = ids ? new Set(current.selected) : null;
        if (keep) for (const id of targets) keep.delete(id);
        await current.fetchPage(current.page || 1);
        if (keep && keep.size) {
            current.selected = keep;
            paintSelection(current);
        }
        return moved;
    }

    /** Download the selection as one zip; the browser owns the transfer. */
    function batchDownload(current) {
        const ids = [...current.selected];
        if (!ids.length) return;
        current.status.dataset.kind = "info";
        current.status.textContent = T.batchDownloadStarting.replace(
            "{n}",
            String(ids.length),
        );
        const link = document.createElement("a");
        link.href = `/waxa/assets/download?ids=${ids.map(encodeURIComponent).join(",")}`;
        link.rel = "noopener";
        document.body.append(link);
        link.click();
        link.remove();
        toast("success", T.batchDownload, "");
    }

    return {
        batchRate,
        batchTag,
        batchDelete,
        batchArchive,
        batchWipe,
        batchMove,
        batchDownload,
    };
}
