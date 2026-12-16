// Entry point for the page served at /waxa/assets.
//
// ComfyUI imports every top-level .js in a node's web directory as an
// extension, so this file also runs inside the normal workspace. It must be
// completely inert there: an earlier version opened the manager full screen and
// rewrote the address to ?waxa=assets, which made the main page unusable.
//
// The flag tells the shared module to skip ComfyUI's app shell, which is what
// makes a refresh on this page cheap; it is set only on the page itself.
import { PLUGIN_VERSION } from "./waxa/version.js";

if (/\/waxa\/assets\/?$/.test(window.location.pathname)) {
    window.__WAXA_STANDALONE__ = true;

    const assets = await import(`./waxa_assets_v026.js?v=${PLUGIN_VERSION}`);

    // Publishing hangs off the manager's context menu through
    // window.waxaCivitai; outside the extension host it needs its stylesheet
    // added by hand.
    try {
        const stylesheet = document.createElement("link");
        stylesheet.rel = "stylesheet";
        stylesheet.href = new URL(`./civitai_v025.css?v=${PLUGIN_VERSION}`, import.meta.url).href;
        document.head.append(stylesheet);
        await import(`./civitai_publish_v025.js?v=${PLUGIN_VERSION}`);
    } catch (error) {
        console.warn("[waxa-assets] Civitai publish unavailable:", error);
    }

    await assets.bootStandalone();
}
