/**
 * Background refresher for the project workspace.
 *
 * Polling asks for the small summary first and only downloads the full
 * project when its revision signature changed.  Editors keep typing while a
 * remote node saves a clip, so the full payload is fetched once per actual
 * change instead of on every timer tick.
 */
export function installLiveSync({
    call,
    state,
    loadList,
    paint,
    currentShots,
    projectGetUrl = (id) => `/waxa/projects/get?id=${encodeURIComponent(id)}`,
}) {
    let timer = 0;
    let inFlight = false;
    let lastSignature = "";
    let lastProjectId = "";

    const isUserBusy = () => {
        if (document.querySelector(".waxa-studio-modal-back, .waxa-studio-sheet-back")) return true;
        if (state.playingSeq) return true;
        const active = document.activeElement;
        if (active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA")) return true;
        const vid = document.querySelector(".waxa-studio-preview video");
        if (vid && !vid.paused) return true;
        return false;
    };

    const summarySignature = (summary) =>
        String(
            summary?.signature ||
                `${summary?.updated_at || ""}:${summary?.counts?.shots || 0}:${
                    summary?.counts?.assets || 0
                }:${summary?.counts?.episodes || 0}`,
        );

    const runSync = async () => {
        if (document.hidden || inFlight) return;
        if (isUserBusy()) {
            scheduleSync(1500);
            return;
        }
        inFlight = true;
        try {
            if (state.project?.id) {
                const id = String(state.project.id);
                const summary = await call(
                    `/waxa/projects/summary?id=${encodeURIComponent(id)}`,
                );
                if (String(state.project?.id || "") !== id) return;
                const nextSignature = summarySignature(summary);
                if (lastProjectId !== id) {
                    lastProjectId = id;
                    lastSignature =
                        state.project.signature || nextSignature;
                } else if (
                    state.project.signature &&
                    state.project.signature !== lastSignature
                ) {
                    // reloadProject() after a local edit already installed the
                    // newest full payload. Adopt its signature so the next
                    // timer tick does not fetch the same project once more.
                    lastSignature = state.project.signature;
                }
                if (nextSignature === lastSignature) return;
                const nextProj = await call(projectGetUrl(id));
                if (String(state.project?.id || "") !== id || isUserBusy()) return;
                lastSignature = nextProj.signature || nextSignature;
                state.project = nextProj;
                const eps = nextProj.episodes || [];
                if (!eps.some((e) => e.id === state.episodeId)) {
                    state.episodeId = eps[0]?.id || null;
                }
                const shots = currentShots();
                if (!shots.some((s) => s.id === state.selectedShotId)) {
                    state.selectedShotId = shots[0]?.id || null;
                }
                paint();
            } else {
                const prevCount = state.projects.length;
                const prevTop = state.projects[0]?.updated_at || "";
                await loadList();
                const nextTop = state.projects[0]?.updated_at || "";
                if (
                    (state.projects.length !== prevCount ||
                        nextTop !== prevTop) &&
                    !isUserBusy()
                ) {
                    paint();
                }
            }
        } catch {
            // Silent background sync; ignore transient errors.
        } finally {
            inFlight = false;
        }
    };

    const scheduleSync = (delayMs = 600) => {
        window.clearTimeout(timer);
        timer = window.setTimeout(() => void runSync(), delayMs);
    };

    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) scheduleSync(350);
    });
    window.addEventListener("focus", () => scheduleSync(350));

    const connect = () => {
        let socket = null;
        try {
            const scheme = window.location.protocol === "https:" ? "wss" : "ws";
            const clientId = `waxa-studio-${Math.random().toString(16).slice(2)}`;
            socket = new WebSocket(
                `${scheme}://${window.location.host}/ws?clientId=${clientId}`,
            );
        } catch {
            return;
        }
        let busy = false;
        socket.addEventListener("message", (event) => {
            if (typeof event.data !== "string") return;
            let payload = null;
            try {
                payload = JSON.parse(event.data);
            } catch {
                return;
            }
            if (payload?.type === "status") {
                const remaining = Number(
                    payload?.data?.status?.exec_info?.queue_remaining || 0,
                );
                if (remaining > 0) {
                    busy = true;
                } else if (busy) {
                    busy = false;
                    scheduleSync(600);
                }
            } else if (
                payload?.type === "executed" ||
                payload?.type === "execution_success"
            ) {
                scheduleSync(600);
            }
        });
        socket.addEventListener("close", () => {
            window.setTimeout(() => {
                if (!document.hidden) {
                    connect();
                    return;
                }
                document.addEventListener(
                    "visibilitychange",
                    () => {
                        if (!document.hidden) connect();
                    },
                    { once: true },
                );
            }, 4000);
        });
    };
    connect();
}
