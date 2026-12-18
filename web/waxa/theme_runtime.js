/** Shared dark/light + accent theme runtime for the Waxa frontend modules. */

export const WAXA_THEME_MODE_KEY = "waxa_theme_mode";
export const WAXA_ACCENT_COLOR_KEY = "waxa_accent_color";
export const WAXA_MOBILE_LAYOUT_KEY = "waxa.mobile.asset_layout";
export const WAXA_ACCENT_PRESETS = [
    ["#007aff", "Apple 蓝"],
    ["#f34718", "榴花红"],
    ["#008e59", "翡翠绿"],
    ["#e59500", "琥珀金"],
    ["#8944ab", "极光紫"],
];

export function getWaxaThemeMode() {
    try {
        const value = window.localStorage.getItem(WAXA_THEME_MODE_KEY);
        if (value === "light" || value === "dark" || value === "system") {
            return value;
        }
    } catch {
        // Storage can be unavailable in private modes; use the default.
    }
    return "dark";
}

/** Mobile asset-grid preference: "compact" (default two-column) or "large" (single column). */
export function getWaxaMobileLayout() {
    try {
        const value = window.localStorage.getItem(WAXA_MOBILE_LAYOUT_KEY);
        return value === "large" ? "large" : "compact";
    } catch {
        return "compact";
    }
}

export function getWaxaAccentColor() {
    try {
        const value = window.localStorage.getItem(WAXA_ACCENT_COLOR_KEY);
        if (value && /^#[0-9a-fA-F]{6}$/.test(value)) return value;
    } catch {
        // Fall through to the default accent.
    }
    return "#007aff";
}

export function applyWaxaTheme(
    mode = getWaxaThemeMode(),
    accent = getWaxaAccentColor(),
) {
    const resolved =
        mode === "system"
            ? window.matchMedia?.("(prefers-color-scheme: dark)")?.matches
                ? "dark"
                : "light"
            : mode;
    document.documentElement.setAttribute("data-waxa-theme", resolved);
    document.documentElement.style.setProperty("--waxa-accent", accent);
    document.documentElement.style.setProperty("--waxa-prj-accent", accent);
    document.documentElement.style.setProperty("--waxa-prj-accent-dim", accent);
    document.documentElement.style.setProperty("--waxa-prj-accent-rgb", hexToRgb(accent));
    const match = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(accent);
    if (match) {
        document.documentElement.style.setProperty(
            "--waxa-accent-rgb",
            `${parseInt(match[1], 16)}, ${parseInt(match[2], 16)}, ${parseInt(match[3], 16)}`,
        );
    }
}

function hexToRgb(hex) {
    const match = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(hex || ""));
    if (!match) return "0, 122, 255";
    return `${parseInt(match[1], 16)}, ${parseInt(match[2], 16)}, ${parseInt(match[3], 16)}`;
}

/** Apply the saved mobile asset-grid layout class to the document root. */
export function applyWaxaMobileLayout() {
    document.documentElement.setAttribute(
        "data-waxa-mobile-layout",
        getWaxaMobileLayout(),
    );
}

/** Apply the saved theme now and follow OS changes while mode is "system". */
export function installWaxaThemeRuntime() {
    applyWaxaTheme();
    applyWaxaMobileLayout();
    try {
        window
            .matchMedia?.("(prefers-color-scheme: dark)")
            ?.addEventListener?.("change", () => {
                if (getWaxaThemeMode() === "system") {
                    applyWaxaTheme("system", getWaxaAccentColor());
                }
            });
    } catch {
        // Older embedded browsers may not expose matchMedia events.
    }
}
