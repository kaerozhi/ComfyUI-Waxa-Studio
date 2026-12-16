/** Pure helpers for the project workspace. */

export function safeExternalHttpUrl(value) {
    try {
        const parsed = new URL(String(value || ""));
        return parsed.protocol === "http:" || parsed.protocol === "https:"
            ? parsed.href
            : "";
    } catch {
        return "";
    }
}

const CN_DIGITS = "零一二三四五六七八九";

export function toCnNum(n) {
    if (n <= 0) return "一";
    if (n < 10) return CN_DIGITS[n];
    if (n === 10) return "十";
    if (n < 20) return `十${CN_DIGITS[n - 10]}`;
    if (n < 100) {
        const t = Math.floor(n / 10);
        const o = n % 10;
        return `${CN_DIGITS[t]}十${o ? CN_DIGITS[o] : ""}`;
    }
    return String(n);
}

export function parseActNum(raw) {
    const vals = { 零: 0, 一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 };
    const text = String(raw || "").trim();
    const mCn = text.match(/^第([零一二三四五六七八九十\d]+)幕$/);
    if (mCn) {
        const tok = mCn[1];
        if (/^\d+$/.test(tok)) return Number(tok);
        if (tok === "十") return 10;
        if (tok.includes("十")) {
            const [l, r] = tok.split("十");
            return (l ? vals[l] || 1 : 1) * 10 + (r ? vals[r] || 0 : 0);
        }
        if (tok.length === 1 && tok in vals) return vals[tok];
    }
    const mEn = text.match(/(\d+)/);
    return mEn ? Number(mEn[1]) : 1;
}

export function nextActLabel(existingActs) {
    let maxN = 0;
    for (const raw of existingActs) {
        if (String(raw || "").trim()) {
            maxN = Math.max(maxN, parseActNum(raw));
        }
    }
    return `第${toCnNum(Math.max(1, maxN + 1))}幕`;
}

export function mediaThumbUrl(media) {
    if (!media || media.missing) return "";
    if (media.kind === "video") return media.thumb_url || "";
    return media.url || "";
}

export function mediaKindShortCode(media, fallbackType = "") {
    const kind = String(media?.kind || "").toLowerCase();
    if (kind === "image") return "p";
    if (kind === "video") return "v";
    if (kind === "audio") return "a";
    if (["bgm", "sfx", "dialogue", "voice_ref"].includes(fallbackType)) return "a";
    if (fallbackType === "text" || fallbackType === "note") return "t";
    return "";
}
