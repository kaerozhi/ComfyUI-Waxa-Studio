/**
 * Shared UI version.  Standalone pages inject the value via a meta tag;
 * ComfyUI extension pages fall back to the version checked by CI against
 * waxa_version.py.
 */
export const PLUGIN_VERSION =
    document.querySelector('meta[name="waxa-version"]')?.getAttribute("content") ||
    "0.8.10";
