// Adds the CSRF marker to Waxa writes and returns to the login page when a
// device session expires.  The marker is opt-in through <html data-waxa-auth-client="1">
// so ComfyUI's extension loader can import this file without hijacking its own
// fetch handling or redirecting a running workflow away from the canvas.
(function () {
    if (document.documentElement.dataset.waxaAuthClient !== "1") return;
    if (window.__waxaAuthFetchInstalled) return;
    window.__waxaAuthFetchInstalled = true;

    const nativeFetch = window.fetch.bind(window);
    const safeMethods = new Set(["GET", "HEAD", "OPTIONS"]);
    let redirecting = false;

    window.fetch = function waxaAuthFetch(input, init) {
        let url;
        try {
            if (typeof input === "string" || input instanceof URL) {
                url = new URL(String(input), window.location.href);
            } else if (input && typeof input.url === "string") {
                url = new URL(input.url, window.location.href);
            } else {
                return nativeFetch(input, init);
            }
        } catch {
            return nativeFetch(input, init);
        }

        if (
            url.origin !== window.location.origin ||
            !(url.pathname === "/waxa" || url.pathname.startsWith("/waxa/"))
        ) {
            return nativeFetch(input, init);
        }

        // Request objects are uncommon in this UI.  Leave them untouched rather
        // than risking a body/duplex mismatch; browser Origin/Fetch-Metadata
        // checks still protect same-origin calls that take that path.
        if (typeof input !== "string" && !(input instanceof URL)) {
            return nativeFetch(input, init);
        }

        const method = String((init && init.method) || "GET").toUpperCase();
        const safe = safeMethods.has(method);
        let requestInit = init || {};
        if (!safe) {
            const headers = new Headers(requestInit.headers || {});
            if (!headers.has("X-Waxa-CSRF")) headers.set("X-Waxa-CSRF", "1");
            requestInit = { ...requestInit, headers };
        }

        return nativeFetch(input, requestInit).then((response) => {
            if (
                response.status === 401 &&
                !redirecting &&
                !url.pathname.startsWith("/waxa/auth")
            ) {
                redirecting = true;
                const next = window.location.pathname + window.location.search;
                window.location.replace(
                    `/waxa/auth?next=${encodeURIComponent(next || "/waxa")}`,
                );
            }
            return response;
        });
    };
})();
