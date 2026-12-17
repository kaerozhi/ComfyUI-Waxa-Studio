// Shared Pinterest-style left navigation rail (pure frog-themed icons), Create dialog & Tools (v0.8.0)
import { PLUGIN_VERSION } from "./waxa/version.js";

let shellMounted = false;
let shellOptions = {};

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
}

function ensureShellCss() {
    if (document.querySelector('link[data-waxa-shell-css]')) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = `/waxa/static/waxa_shell_v080.css?v=${PLUGIN_VERSION}`;
    link.dataset.waxaShellCss = "1";
    document.head.append(link);
}

async function apiPost(url, data) {
    const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data || {}),
    });
    return await res.json();
}

export async function openToolsDialog() {
    document.querySelector(".waxa-shell-backdrop[data-kind='tools']")?.remove();
    const backdrop = el("div", "waxa-shell-backdrop");
    backdrop.dataset.kind = "tools";

    const dialog = el("div", "waxa-shell-dialog");
    const head = el("div", "waxa-shell-head");
    head.append(el("h3", "waxa-shell-title", "Tools · 工具与后端状态"));
    const closeBtn = el("button", "waxa-shell-close", "×");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => backdrop.remove());
    head.append(closeBtn);
    dialog.append(head);

    const grid = el("div", "waxa-tools-grid");

    const addTool = (title, desc, btnText, onClick) => {
        const card = el("div", "waxa-tool-card");
        card.append(el("h4", "", title), el("p", "", desc));
        if (btnText) {
            const btn = el("button", "waxa-shell-btn", btnText);
            btn.type = "button";
            btn.style.alignSelf = "flex-start";
            btn.style.marginTop = "4px";
            btn.addEventListener("click", onClick);
            card.append(btn);
        }
        grid.append(card);
    };

    addTool("AI 模型与 API 接口", "配置 OpenAI / DeepSeek / 通义千问 / Ollama 等大模型接入。", "前往设置", () => {
        window.location.href = "/waxa/settings?tab=api";
    });

    addTool("目录扫描刷新", "立即扫描本地输出目录并同步最新生成的文件。", "立即扫描", async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        btn.textContent = "扫描中…";
        try {
            await apiPost("/waxa/assets/scan", {});
            btn.textContent = "扫描完成";
        } catch {
            btn.textContent = "扫描失败";
        }
    });

    addTool("生产后端与 MCP", "查看当前连接的 ComfyUI / 外部推理服务状态。", "检测连通性", async (ev) => {
        const btn = ev.currentTarget;
        try {
            const res = await fetch("/waxa/providers").then((r) => r.json());
            const names = (res?.providers || []).map((p) => `${p.name}(${p.status || "ready"})`).join(" / ");
            btn.textContent = names || "已就绪";
        } catch {
            btn.textContent = "检测失败";
        }
    });

    addTool("文件夹与重复清理", "管理隐藏目录、重复资产合并与同批归组。", "前往设置", () => {
        window.location.href = "/waxa/settings?tab=folders";
    });

    dialog.append(grid);
    backdrop.append(dialog);
    backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.remove();
    });
    document.body.append(backdrop);
}

export function mountWaxaSidebar(options = {}) {
    shellOptions = { ...shellOptions, ...options };
    if (shellMounted) return;
    shellMounted = true;
    ensureShellCss();
    document.body.classList.add("waxa-has-rail");

    const path = window.location.pathname;
    const active =
        options.active ||
        (path.startsWith("/waxa/settings")
            ? "settings"
            : path.startsWith("/waxa/tools")
              ? "tools"
              : path.startsWith("/waxa/assets")
                ? "assets"
                : path.startsWith("/waxa/projects")
                  ? "studio"
                  : "home");

    const rail = el("aside", "waxa-rail");
    rail.setAttribute("aria-label", "Waxa 主导航");

    const top = el("div", "waxa-rail-top");
    const bottom = el("div", "waxa-rail-bottom");

    const railIcon = () => {
        const icon = el("span", "waxa-rail-icon");
        icon.setAttribute("aria-hidden", "true");
        return icon;
    };

    const makeLink = (key, title, href, extraClass = "") => {
        const a = el(
            "a",
            `waxa-rail-item is-${key}${active === key ? " is-active" : ""}${extraClass ? " " + extraClass : ""}`,
        );
        a.href = href;
        a.title = title;
        a.setAttribute("aria-label", title);
        a.append(railIcon());
        return a;
    };

    const makeBtn = (key, title, onClick, extraClass = "") => {
        const btn = el(
            "button",
            `waxa-rail-item is-${key}${active === key ? " is-active" : ""}${extraClass ? " " + extraClass : ""}`,
        );
        btn.type = "button";
        btn.title = title;
        btn.setAttribute("aria-label", title);
        btn.append(railIcon());
        btn.addEventListener("click", onClick);
        return btn;
    };

    top.append(
        makeLink("home", "Waxa Studio · 首页", "/waxa", "is-logo"),
        makeLink("assets", "Assets · 资产管理", "/waxa/assets"),
        makeLink("studio", "Studio · 项目工作台", "/waxa/projects"),
        makeLink("tools", "Tools · 工具箱", "/waxa/tools"),
    );

    bottom.append(
        makeLink("settings", "Settings · 系统设置", "/waxa/settings"),
    );

    rail.append(top, bottom);
    document.body.prepend(rail);

    // Mobile horizontal top bar: hide on scroll down, reveal on scroll up
    const lastScrollByEl = new WeakMap();
    const setHidden = (hide) => {
        rail.classList.toggle("is-mobile-hidden", hide);
        document.body.classList.toggle("waxa-rail-hidden", hide);
    };
    const onScrollCapture = (ev) => {
        if (window.innerWidth > 720) {
            if (rail.classList.contains("is-mobile-hidden")) setHidden(false);
            return;
        }
        const t = ev.target === document ? (document.scrollingElement || document.documentElement) : ev.target;
        if (!t || typeof t.scrollTop !== "number") return;
        const cur = Math.max(0, t.scrollTop || 0);
        const prev = lastScrollByEl.get(t);
        lastScrollByEl.set(t, cur);
        if (prev === undefined) return;
        const delta = cur - prev;
        if (cur <= 12 || delta < -6) {
            setHidden(false);
        } else if (delta > 8 && cur > 40) {
            setHidden(true);
        }
    };
    document.addEventListener("scroll", onScrollCapture, { passive: true, capture: true });
    window.addEventListener("resize", () => {
        if (window.innerWidth > 720) setHidden(false);
    });
}
