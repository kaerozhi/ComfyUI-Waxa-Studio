/** Pure display/parsing helpers shared by the asset manager and batch tools. */

const RATING_PREFIX = "waxa:rating:";

export function cleanModelName(name) {
    const base = String(name || "").split(/[\\/]/).pop() || "";
    return base.replace(/\.(safetensors|ckpt|pt|pth|bin|gguf)$/i, "");
}

export function parseTags(value) {
    const seen = new Set();
    const tags = [];
    for (const raw of String(value || "").split(/[,，]/)) {
        const tag = raw.trim();
        if (!tag || tag.startsWith(RATING_PREFIX) || seen.has(tag)) continue;
        seen.add(tag);
        tags.push(tag);
    }
    return tags;
}

/** 80883 -> "80,883": six-digit totals are unreadable without separators. */
export function formatCount(value) {
    const number = Number(value || 0);
    return Number.isFinite(number) ? number.toLocaleString() : "0";
}

export function formatSize(bytes) {
    const value = Number(bytes);
    if (!Number.isFinite(value) || value <= 0) return "";
    if (value >= 1024 * 1024 * 1024) return `${(value / 1073741824).toFixed(2)} GB`;
    if (value >= 1024 * 1024) return `${(value / 1048576).toFixed(1)} MB`;
    return `${Math.max(1, Math.round(value / 1024))} KB`;
}

export function formatDuration(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return hours > 0
        ? `${hours}:${pad(minutes)}:${pad(secs)}`
        : `${minutes}:${pad(secs)}`;
}
