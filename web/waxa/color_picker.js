// Shared Eagle-style Color Filter Popover (2D HSV canvas + Hue bar + 14 swatches + HEX + accuracy slider).

const PRESET_SWATCHES = [
    // Row 1: clear, achromatic (B&W/gray), black, white, gray, brown, pink
    { kind: "clear", label: "清除颜色筛选" },
    { kind: "achromatic", value: "achromatic", label: "黑白灰 / 无彩色" },
    { kind: "hex", value: "#18181B", label: "黑色" },
    { kind: "hex", value: "#E4E4E7", label: "白色" },
    { kind: "hex", value: "#7D7F85", label: "灰色" },
    { kind: "hex", value: "#8B6F4E", label: "棕色" },
    { kind: "hex", value: "#B96B84", label: "粉色" },
    // Row 2: red, orange, yellow, green, teal, blue, purple
    { kind: "hex", value: "#C43B2E", label: "红色" },
    { kind: "hex", value: "#D48A45", label: "橙色" },
    { kind: "hex", value: "#D5B34A", label: "黄色" },
    { kind: "hex", value: "#5A9B68", label: "绿色" },
    { kind: "hex", value: "#5AA09C", label: "青色" },
    { kind: "hex", value: "#3E70C4", label: "蓝色" },
    { kind: "hex", value: "#614DB8", label: "紫色" },
];

function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
}

function hsvToRgb(h, s, v) {
    const c = v * s;
    const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
    const m = v - c;
    let r = 0, g = 0, b = 0;
    if (h < 60) [r, g, b] = [c, x, 0];
    else if (h < 120) [r, g, b] = [x, c, 0];
    else if (h < 180) [r, g, b] = [0, c, x];
    else if (h < 240) [r, g, b] = [0, x, c];
    else if (h < 300) [r, g, b] = [x, 0, c];
    else [r, g, b] = [c, 0, x];
    return [
        Math.round((r + m) * 255),
        Math.round((g + m) * 255),
        Math.round((b + m) * 255),
    ];
}

function rgbToHsv(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    const max = Math.max(r, g, b);
    const min = Math.min(r, g, b);
    const d = max - min;
    let h = 0;
    if (d !== 0) {
        if (max === r) h = 60 * (((g - b) / d) % 6);
        else if (max === g) h = 60 * ((b - r) / d + 2);
        else h = 60 * ((r - g) / d + 4);
    }
    if (h < 0) h += 360;
    const s = max === 0 ? 0 : d / max;
    return [h, s, max];
}

function hexToRgb(hex) {
    const s = String(hex || "").trim().replace(/^#/, "");
    if (!/^[0-9a-fA-F]{6}$/.test(s)) return null;
    return [
        parseInt(s.slice(0, 2), 16),
        parseInt(s.slice(2, 4), 16),
        parseInt(s.slice(4, 6), 16),
    ];
}

function rgbToHex(r, g, b) {
    const p = (n) => clamp(Math.round(n), 0, 255).toString(16).padStart(2, "0").toUpperCase();
    return `#${p(r)}${p(g)}${p(b)}`;
}

/**
 * Create a toolbar trigger + floating Eagle-style color picker popover.
 *
 * @param {object} opts
 * @param {string} opts.initialColor - "" | "achromatic" | "#RRGGBB"
 * @param {number} opts.initialAccuracy - 0..100 (default 70)
 * @param {(color: string, accuracy: number) => void} opts.onChange
 */
export function createColorFilterControl({
    initialColor = "",
    initialAccuracy = 70,
    onChange,
}) {
    let color = String(initialColor || "");
    let accuracy = clamp(Number(initialAccuracy) || 70, 0, 100);
    let h = 207, s = 0.48, v = 0.36; // default #30495C
    const initRgb = hexToRgb(color);
    if (initRgb) [h, s, v] = rgbToHsv(...initRgb);

    let popover = null;
    let emitTimer = null;

    const wrap = document.createElement("div");
    wrap.className = "waxa-color-filter-wrap";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "waxa-assets-chip waxa-color-trigger";
    const dot = document.createElement("span");
    dot.className = "waxa-color-dot";
    const label = document.createElement("span");
    label.textContent = "颜色";
    const clearX = document.createElement("span");
    clearX.className = "waxa-color-clearx";
    clearX.textContent = "×";
    clearX.title = "清除颜色筛选";
    clearX.hidden = true;
    btn.append(dot, label, clearX);
    wrap.append(btn);

    const syncTrigger = () => {
        btn.classList.toggle("is-active", Boolean(color));
        clearX.hidden = !color;
        if (!color) {
            dot.style.background =
                "conic-gradient(#ef4444, #f59e0b, #10b981, #3b82f6, #8b5cf6, #ef4444)";
            dot.classList.remove("is-achromatic");
        } else if (color === "achromatic") {
            dot.style.background = "linear-gradient(135deg, #18181b 50%, #e4e4e7 50%)";
            dot.classList.add("is-achromatic");
        } else {
            dot.style.background = color;
            dot.classList.remove("is-achromatic");
        }
    };

    const scheduleEmit = (immediate = false) => {
        if (emitTimer) clearTimeout(emitTimer);
        if (immediate) {
            onChange?.(color, accuracy);
        } else {
            emitTimer = setTimeout(() => onChange?.(color, accuracy), 180);
        }
    };

    clearX.addEventListener("click", (ev) => {
        ev.stopPropagation();
        color = "";
        syncTrigger();
        scheduleEmit(true);
        closePopover();
    });

    const closePopover = () => {
        if (!popover) return;
        document.removeEventListener("mousedown", onOutsideClick, true);
        document.removeEventListener("keydown", onEsc, true);
        popover.remove();
        popover = null;
    };

    const onOutsideClick = (ev) => {
        if (!popover) return;
        if (popover.contains(ev.target) || btn.contains(ev.target)) return;
        closePopover();
    };

    const onEsc = (ev) => {
        if (ev.key === "Escape") closePopover();
    };

    const openPopover = () => {
        if (popover) {
            closePopover();
            return;
        }
        popover = document.createElement("div");
        popover.className = "waxa-color-popover";

        // Top row: 2D SV square + vertical Hue bar
        const topRow = document.createElement("div");
        topRow.className = "waxa-color-top";

        const svBox = document.createElement("div");
        svBox.className = "waxa-color-sv";
        const svCursor = document.createElement("div");
        svCursor.className = "waxa-color-sv-cursor";
        svBox.append(svCursor);

        const hueBar = document.createElement("div");
        hueBar.className = "waxa-color-hue";
        const hueCursor = document.createElement("div");
        hueCursor.className = "waxa-color-hue-cursor";
        hueBar.append(hueCursor);

        topRow.append(svBox, hueBar);

        // 14 preset swatches (2 rows × 7)
        const swatchGrid = document.createElement("div");
        swatchGrid.className = "waxa-color-swatches";

        // HEX input row
        const hexRow = document.createElement("div");
        hexRow.className = "waxa-color-hexrow";
        const hexPreview = document.createElement("span");
        hexPreview.className = "waxa-color-hexpreview";
        const hexInput = document.createElement("input");
        hexInput.type = "text";
        hexInput.className = "waxa-color-hexinput";
        hexInput.maxLength = 7;
        hexInput.placeholder = "#30495C";
        const nativeColorWrap = document.createElement("label");
        nativeColorWrap.className = "waxa-color-wheelbtn";
        nativeColorWrap.title = "系统取色器";
        const nativeInput = document.createElement("input");
        nativeInput.type = "color";
        nativeInput.className = "waxa-color-native";
        nativeColorWrap.append(nativeInput);
        hexRow.append(hexPreview, hexInput, nativeColorWrap);

        // Accuracy slider row
        const accRow = document.createElement("div");
        accRow.className = "waxa-color-accrow";
        const accLabel = document.createElement("span");
        accLabel.className = "waxa-color-acclabel";
        accLabel.textContent = "准确度：";
        const accRange = document.createElement("input");
        accRange.type = "range";
        accRange.min = "0";
        accRange.max = "100";
        accRange.step = "1";
        accRange.value = String(accuracy);
        accRange.className = "waxa-color-range";
        accRow.append(accLabel, accRange);

        const syncControls = () => {
            const pureHue = rgbToHex(...hsvToRgb(h, 1, 1));
            svBox.style.backgroundColor = pureHue;
            svCursor.style.left = `${s * 100}%`;
            svCursor.style.top = `${(1 - v) * 100}%`;
            hueCursor.style.top = `${(h / 360) * 100}%`;
            const activeHex = color && color !== "achromatic" ? color : rgbToHex(...hsvToRgb(h, s, v));
            hexPreview.style.background =
                color === "achromatic"
                    ? "linear-gradient(135deg, #18181b 50%, #e4e4e7 50%)"
                    : activeHex;
            if (document.activeElement !== hexInput) {
                hexInput.value = color === "achromatic" ? "黑白灰" : (color || activeHex);
            }
            if (/^#[0-9A-F]{6}$/i.test(activeHex)) {
                nativeInput.value = activeHex.toLowerCase();
            }
            accRange.value = String(accuracy);
            syncTrigger();
        };

        const applyFromHsv = (immediate = false) => {
            color = rgbToHex(...hsvToRgb(h, s, v));
            syncControls();
            scheduleEmit(immediate);
        };

        const bindDrag = (target, onMove) => {
            const handle = (ev) => {
                const rect = target.getBoundingClientRect();
                const rx = clamp((ev.clientX - rect.left) / Math.max(1, rect.width), 0, 1);
                const ry = clamp((ev.clientY - rect.top) / Math.max(1, rect.height), 0, 1);
                onMove(rx, ry);
            };
            target.addEventListener("pointerdown", (ev) => {
                ev.preventDefault();
                target.setPointerCapture?.(ev.pointerId);
                handle(ev);
                const move = (e) => handle(e);
                const up = () => {
                    window.removeEventListener("pointermove", move);
                    window.removeEventListener("pointerup", up);
                };
                window.addEventListener("pointermove", move);
                window.addEventListener("pointerup", up);
            });
        };

        bindDrag(svBox, (rx, ry) => {
            s = rx;
            v = 1 - ry;
            applyFromHsv(false);
        });

        bindDrag(hueBar, (_rx, ry) => {
            h = ry * 360;
            applyFromHsv(false);
        });

        for (const sw of PRESET_SWATCHES) {
            const b = document.createElement("button");
            b.type = "button";
            b.className = `waxa-color-swatch is-${sw.kind}`;
            b.title = sw.label;
            if (sw.kind === "hex") b.style.background = sw.value;
            b.addEventListener("click", () => {
                if (sw.kind === "clear") {
                    color = "";
                    syncControls();
                    scheduleEmit(true);
                } else if (sw.kind === "achromatic") {
                    color = "achromatic";
                    syncControls();
                    scheduleEmit(true);
                } else {
                    color = sw.value;
                    const rgb = hexToRgb(sw.value);
                    if (rgb) [h, s, v] = rgbToHsv(...rgb);
                    syncControls();
                    scheduleEmit(true);
                }
            });
            swatchGrid.append(b);
        }

        hexInput.addEventListener("change", () => {
            const raw = hexInput.value.trim();
            if (!raw) {
                color = "";
                syncControls();
                scheduleEmit(true);
                return;
            }
            const norm = raw.startsWith("#") ? raw.toUpperCase() : `#${raw.toUpperCase()}`;
            const rgb = hexToRgb(norm);
            if (rgb) {
                color = norm;
                [h, s, v] = rgbToHsv(...rgb);
                syncControls();
                scheduleEmit(true);
            } else {
                syncControls();
            }
        });

        nativeInput.addEventListener("input", () => {
            const norm = nativeInput.value.toUpperCase();
            const rgb = hexToRgb(norm);
            if (rgb) {
                color = norm;
                [h, s, v] = rgbToHsv(...rgb);
                syncControls();
                scheduleEmit(false);
            }
        });

        accRange.addEventListener("input", () => {
            accuracy = clamp(Number(accRange.value) || 70, 0, 100);
            if (color) scheduleEmit(false);
        });

        popover.append(topRow, swatchGrid, hexRow, accRow);
        document.body.append(popover);

        // Position below trigger, clamped inside viewport
        const rect = btn.getBoundingClientRect();
        const pw = 276;
        const ph = 330;
        const left = clamp(rect.left, 8, Math.max(8, window.innerWidth - pw - 8));
        const top =
            rect.bottom + 6 + ph <= window.innerHeight
                ? rect.bottom + 6
                : Math.max(8, rect.top - ph - 6);
        popover.style.left = `${left}px`;
        popover.style.top = `${top}px`;

        syncControls();
        document.addEventListener("mousedown", onOutsideClick, true);
        document.addEventListener("keydown", onEsc, true);
    };

    btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openPopover();
    });

    syncTrigger();

    return {
        element: wrap,
        setState(nextColor, nextAccuracy) {
            color = String(nextColor || "");
            if (nextAccuracy != null) accuracy = clamp(Number(nextAccuracy) || 70, 0, 100);
            const rgb = hexToRgb(color);
            if (rgb) [h, s, v] = rgbToHsv(...rgb);
            syncTrigger();
        },
        getState() {
            return { color, accuracy };
        },
        close: closePopover,
    };
}
