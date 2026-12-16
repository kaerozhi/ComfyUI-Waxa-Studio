// Standalone login / QR confirmation pages plus the embedded Access Security
// panel used by Settings.  The embedded panel deliberately uses the same
// .waxa-settings-card / .waxa-shell-btn classes as every other settings tab so
// it follows light/dark and the user's accent colour.

const root = document.getElementById("waxa-auth-root");
const page = document.body.dataset.waxaAuthPage || "login";
let redirecting = false;

function applyStandaloneTheme() {
    let mode = "dark";
    let accent = "#007aff";
    try {
        const m = window.localStorage.getItem("waxa_theme_mode");
        if (m === "light" || m === "dark" || m === "system") mode = m;
        const c = window.localStorage.getItem("waxa_accent_color");
        if (c && /^#[0-9a-fA-F]{6}$/.test(c)) accent = c;
    } catch {}
    const resolved =
        mode === "system"
            ? window.matchMedia?.("(prefers-color-scheme: dark)")?.matches
                ? "dark"
                : "light"
            : mode;
    document.documentElement.setAttribute("data-waxa-theme", resolved);
    document.documentElement.style.setProperty("--waxa-accent", accent);
}

if (root) applyStandaloneTheme();

function node(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined && text !== null) item.textContent = String(text);
    return item;
}

function card(title, description) {
    const box = node("section", "waxa-auth-card");
    const brand = node("div", "waxa-auth-brand");
    brand.append(node("span", "waxa-auth-mark", "W"), node("span", "", "Waxa Studio"));
    box.append(brand, node("h1", "waxa-auth-title", title));
    if (description) box.append(node("p", "waxa-auth-lead", description));
    return box;
}

function deviceLabel() {
    const ua = navigator.userAgent || "";
    if (/Android|iPhone|iPad|iPod|Mobile/i.test(ua)) return "手机浏览器";
    if (/Macintosh/i.test(ua)) return "Mac 浏览器";
    if (/Windows/i.test(ua)) return "Windows 浏览器";
    return "浏览器";
}

function timeText(epochSeconds) {
    if (!epochSeconds) return "—";
    try {
        return new Date(epochSeconds * 1000).toLocaleString("zh-CN", {
            month: "2-digit",
            day: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
        });
    } catch {
        return "—";
    }
}

async function api(path, options = {}) {
    const method = options.method || "GET";
    const headers = { Accept: "application/json" };
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    if (method !== "GET" && method !== "HEAD") headers["X-Waxa-CSRF"] = "1";
    const response = await fetch(path, {
        method,
        headers,
        credentials: "same-origin",
        cache: "no-store",
        body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
    let data = {};
    try {
        data = await response.json();
    } catch {
        data = {};
    }
    if (!response.ok) {
        const error = new Error(data.message || data.error || `HTTP ${response.status}`);
        error.status = response.status;
        error.code = data.code || data.error || "request_failed";
        if (response.status === 401 && !root && !redirecting) {
            redirecting = true;
            window.location.replace(
                `/waxa/auth?next=${encodeURIComponent("/waxa/settings?tab=security")}`,
            );
        }
        throw error;
    }
    return data;
}

async function copyText(text, button) {
    try {
        await navigator.clipboard.writeText(text);
    } catch {
        const area = document.createElement("textarea");
        area.value = text;
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.append(area);
        area.select();
        document.execCommand("copy");
        area.remove();
    }
    const label = button.textContent;
    button.textContent = "已复制";
    window.setTimeout(() => {
        button.textContent = label;
    }, 1400);
}

function showError(container, message) {
    container.textContent = message || "";
    container.hidden = !message;
}

function setMessage(container, text, isError = false) {
    container.textContent = text || "";
    container.hidden = !text;
    container.classList.toggle("is-error", Boolean(text && isError));
}

function initLogin() {
    const box = card(
        "验证访问",
        "输入启动终端显示的 8 位安全认证码。无需用户名；验证通过后这台设备 30 天内免登录，持续使用会自动续期。",
    );
    const form = node("form", "waxa-auth-form");
    const label = node("label", "waxa-auth-label", "安全认证码");
    const input = node("input", "waxa-auth-code");
    input.type = "text";
    input.name = "code";
    input.placeholder = "XXXX-XXXX";
    input.autocomplete = "one-time-code";
    input.autocapitalize = "characters";
    input.spellcheck = false;
    input.maxLength = 9;
    input.required = true;
    input.addEventListener("input", () => {
        const raw = input.value.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 8);
        input.value = raw.length > 4 ? `${raw.slice(0, 4)}-${raw.slice(4)}` : raw;
    });
    label.append(input);
    const submit = node("button", "waxa-auth-button is-primary", "验证并进入");
    submit.type = "submit";
    const error = node("div", "waxa-auth-error");
    error.hidden = true;
    form.append(label, submit, error);
    box.append(form);

    const hint = node("div", "waxa-auth-hint");
    hint.append(
        node("strong", "", "手机登录"),
        node("span", "", "首次请先用安全码登录这台设备，再在「访问安全」中生成一次性二维码；手机相机扫码后点确认即可。"),
    );
    box.append(hint);
    root.replaceChildren(box);
    input.focus();

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        showError(error, "");
        const code = input.value.trim();
        if (code.replace(/[^A-Z0-9]/gi, "").length !== 8) {
            showError(error, "请输入完整的 8 位安全认证码。");
            input.focus();
            return;
        }
        submit.disabled = true;
        submit.textContent = "验证中…";
        try {
            const next = new URLSearchParams(window.location.search).get("next") || "/waxa";
            const result = await api("/waxa/auth/login", {
                method: "POST",
                body: { code, label: deviceLabel(), next },
            });
            window.location.replace(result.next || "/waxa");
        } catch (err) {
            showError(error, err.message || "验证失败，请重试。");
            submit.disabled = false;
            submit.textContent = "验证并进入";
            input.select();
        }
    });
}

function initPair() {
    const token = new URLSearchParams(window.location.search).get("token") || "";
    const box = card("确认手机登录", "这张二维码由已登录的 Waxa 设备生成，仅可使用一次且在 2 分钟内有效。");
    if (!token) {
        const error = node("div", "waxa-auth-error", "二维码内容不完整，请回到已登录设备重新生成。");
        box.append(error);
        root.replaceChildren(box);
        return;
    }
    const button = node("button", "waxa-auth-button is-primary", "确认登录");
    button.type = "button";
    const error = node("div", "waxa-auth-error");
    error.hidden = true;
    box.append(button, error);
    root.replaceChildren(box);

    button.addEventListener("click", async () => {
        button.disabled = true;
        button.textContent = "正在确认…";
        showError(error, "");
        try {
            await api("/waxa/auth/pair", {
                method: "POST",
                body: { token, label: deviceLabel() },
            });
            window.location.replace("/waxa");
        } catch (err) {
            showError(error, err.message || "二维码已失效，请重新生成。");
            button.disabled = false;
            button.textContent = "确认登录";
        }
    });
}

function settingsCard(title, description) {
    const box = node("section", "waxa-settings-card");
    box.append(node("h3", "", title));
    if (description) box.append(node("p", "waxa-security-note", description));
    return box;
}

async function confirmRegenerate(message) {
    try {
        const mod = await import("./studio_dialogs.js");
        if (typeof mod.openConfirmModal === "function") {
            return await mod.openConfirmModal({
                title: "重新生成安全认证码",
                message,
                confirmLabel: "重新生成",
                danger: true,
            });
        }
    } catch {}
    return window.confirm(message);
}

export function mountSecurityPanel(host) {
    if (!host) return;
    host.replaceChildren();
    host.classList.add("waxa-security-embed");

    // Security code
    const codeCard = settingsCard(
        "安全认证码",
        "本机访问无需认证。其他设备首次访问时输入此码即可登录；只有已登录设备或本机可以查看、复制或重新生成。",
    );
    const codeRow = node("div", "waxa-create-bar");
    const codeValue = node("code", "waxa-security-code", "••••-••••");
    const reveal = node("button", "waxa-shell-btn", "显示");
    reveal.type = "button";
    const copy = node("button", "waxa-shell-btn", "复制");
    copy.type = "button";
    const regen = node("button", "waxa-shell-btn is-danger", "重新生成");
    regen.type = "button";
    codeRow.append(codeValue, reveal, copy, regen);
    const codeMsg = node("div", "waxa-security-message");
    codeMsg.hidden = true;
    codeCard.append(codeRow, codeMsg);

    let currentCode = "";
    let codeVisible = false;
    async function loadCode() {
        try {
            const result = await api("/waxa/auth/code");
            currentCode = result.code || "";
            codeValue.textContent = codeVisible ? currentCode || "••••-••••" : "••••-••••";
        } catch (err) {
            setMessage(codeMsg, err.message || "无法读取安全认证码。", true);
        }
    }

    // QR pairing
    const qrCard = settingsCard(
        "手机扫码登录",
        "生成后，用手机相机扫描二维码，在打开的页面点一次「确认登录」。不需要输入安全码。",
    );
    const qrButton = node("button", "waxa-shell-btn is-primary", "生成一次性二维码");
    qrButton.type = "button";
    const qrStatus = node("div", "waxa-security-message");
    qrStatus.hidden = true;
    const qrBox = node("div", "waxa-security-qrbox");
    qrBox.hidden = true;
    const qrImage = node("img", "waxa-security-qr");
    qrImage.alt = "Waxa Studio 手机登录二维码";
    const qrSide = node("div", "waxa-security-qrside");
    const qrUrlEl = node("code", "waxa-security-qrurl");
    qrSide.append(
        node("p", "waxa-security-note", "二维码只可使用一次，2 分钟后自动失效。"),
        qrUrlEl,
    );
    qrBox.append(qrImage, qrSide);
    qrCard.append(qrButton, qrStatus, qrBox);

    let qrTimer = 0;
    function clearQr(message = "", isError = false) {
        window.clearTimeout(qrTimer);
        qrTimer = 0;
        qrBox.hidden = true;
        qrImage.removeAttribute("src");
        qrUrlEl.textContent = "";
        if (message) setMessage(qrStatus, message, isError);
    }

    // Devices
    const devicesCard = node("section", "waxa-settings-card");
    const devicesHead = node("div", "waxa-security-sectionhead");
    devicesHead.append(node("h3", "", "已登录设备"));
    const deviceActions = node("div", "waxa-security-actions");
    const revokeOthers = node("button", "waxa-shell-btn", "退出其他设备");
    revokeOthers.type = "button";
    const logout = node("button", "waxa-shell-btn is-danger", "退出当前设备");
    logout.type = "button";
    deviceActions.append(revokeOthers, logout);
    devicesHead.append(deviceActions);
    const localNote = node(
        "div",
        "waxa-security-message",
        "当前正在本机访问，无需安全码。下面是已通过安全码或扫码登录的远程设备。",
    );
    localNote.hidden = true;
    const sessionList = node("div", "waxa-security-sessions");
    const sessionMsg = node("div", "waxa-security-message");
    sessionMsg.hidden = true;
    devicesCard.append(devicesHead, localNote, sessionMsg, sessionList);

    let isLocalMode = false;
    async function loadSessions() {
        try {
            const result = await api("/waxa/auth/sessions");
            isLocalMode = Boolean(result.local);
            localNote.hidden = !isLocalMode;
            logout.hidden = isLocalMode;
            revokeOthers.textContent = isLocalMode ? "退出所有远程设备" : "退出其他设备";
            sessionList.replaceChildren();
            const sessions = result.sessions || [];
            if (!sessions.length) {
                sessionList.append(node("p", "waxa-security-note", "暂无已登录设备。"));
            }
            for (const session of sessions) {
                const row = node("div", `waxa-security-session${session.current ? " is-current" : ""}`);
                const info = node("div", "waxa-security-session-info");
                const nameRow = node("div", "waxa-security-session-name");
                nameRow.append(node("strong", "", session.label || "浏览器"));
                if (session.current) nameRow.append(node("span", "waxa-security-badge", "当前设备"));
                const meta = [
                    session.ip || "未知地址",
                    `登录于 ${timeText(session.created_at)}`,
                    `有效期至 ${timeText(session.expires_at)}`,
                ].join(" · ");
                info.append(nameRow, node("span", "waxa-security-session-meta", meta));
                const revoke = node("button", "waxa-shell-btn is-small", session.current ? "退出" : "撤销");
                revoke.type = "button";
                revoke.addEventListener("click", async () => {
                    revoke.disabled = true;
                    setMessage(sessionMsg, "");
                    try {
                        const done = await api("/waxa/auth/sessions/revoke", {
                            method: "POST",
                            body: { id: session.id },
                        });
                        if (done.current) {
                            window.location.replace("/waxa/auth");
                            return;
                        }
                        await loadSessions();
                    } catch (err) {
                        setMessage(sessionMsg, err.message || "撤销失败。", true);
                        revoke.disabled = false;
                    }
                });
                row.append(info, revoke);
                sessionList.append(row);
            }
        } catch (err) {
            setMessage(sessionMsg, err.message || "无法读取登录设备。", true);
        }
    }

    reveal.addEventListener("click", async () => {
        codeVisible = !codeVisible;
        if (codeVisible && !currentCode) await loadCode();
        codeValue.textContent = codeVisible ? currentCode || "••••-••••" : "••••-••••";
        reveal.textContent = codeVisible ? "隐藏" : "显示";
    });
    copy.addEventListener("click", async () => {
        if (!currentCode) await loadCode();
        if (currentCode) await copyText(currentCode, copy);
    });
    regen.addEventListener("click", async () => {
        const ok = await confirmRegenerate(
            isLocalMode
                ? "重新生成后，所有已登录设备都会退出（本机仍免认证）。继续吗？"
                : "重新生成后，其他已登录设备会全部退出，当前设备保持登录。继续吗？",
        );
        if (!ok) return;
        regen.disabled = true;
        setMessage(codeMsg, "");
        try {
            const result = await api("/waxa/auth/code/regenerate", { method: "POST", body: {} });
            currentCode = result.code || "";
            codeVisible = true;
            codeValue.textContent = currentCode;
            reveal.textContent = "隐藏";
            setMessage(codeMsg, "安全认证码已更新，其他设备已退出。");
            await loadSessions();
            clearQr("安全码已更新，旧二维码已失效。", true);
        } catch (err) {
            setMessage(codeMsg, err.message || "重新生成失败。", true);
        } finally {
            regen.disabled = false;
        }
    });
    qrButton.addEventListener("click", async () => {
        qrButton.disabled = true;
        qrButton.textContent = "生成中…";
        setMessage(qrStatus, "");
        clearQr("");
        try {
            const result = await api("/waxa/auth/qr", { method: "POST", body: {} });
            qrImage.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(result.svg)}`;
            qrUrlEl.textContent = result.url;
            qrBox.hidden = false;
            setMessage(qrStatus, "等待手机扫码…");
            qrTimer = window.setTimeout(() => {
                if (!host.isConnected) return;
                clearQr("二维码已过期，请重新生成。", true);
            }, Math.max(10, Number(result.expires_in) || 120) * 1000);
        } catch (err) {
            setMessage(qrStatus, err.message || "二维码生成失败，请改用安全认证码。", true);
        } finally {
            qrButton.disabled = false;
            qrButton.textContent = "生成一次性二维码";
        }
    });
    revokeOthers.addEventListener("click", async () => {
        revokeOthers.disabled = true;
        setMessage(sessionMsg, "");
        try {
            const result = await api("/waxa/auth/sessions/revoke-others", { method: "POST", body: {} });
            const removed = Number(result.removed) || 0;
            if (isLocalMode) {
                setMessage(
                    sessionMsg,
                    removed ? `已退出 ${removed} 台已登录设备。` : "没有已登录设备。",
                );
            } else {
                setMessage(
                    sessionMsg,
                    removed ? `已退出 ${removed} 台其他设备。` : "没有其他已登录设备。",
                );
            }
            await loadSessions();
        } catch (err) {
            setMessage(sessionMsg, err.message || "操作失败。", true);
        } finally {
            revokeOthers.disabled = false;
        }
    });
    logout.addEventListener("click", async () => {
        logout.disabled = true;
        try {
            await api("/waxa/auth/logout", { method: "POST", body: {} });
        } catch {
            // Clearing the cookie is best-effort if the server is already gone.
        }
        window.location.replace("/waxa/auth");
    });

    host.append(codeCard, qrCard, devicesCard);
    void loadCode();
    void loadSessions();
}

if (root) {
    if (page === "pair") initPair();
    else initLogin();
}
