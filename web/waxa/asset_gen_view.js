// Shared Generation Data view renderer used by both /assets and /studio lightboxes.
// Keeping this in one module guarantees identical Checkpoint/LoRA, prompt, and param rendering.

import { cleanModelName } from "./asset_format.js";

function el(tag, className = "", text = "") {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
}

export function hasUsableGenMeta(meta) {
    return Boolean(
        meta?.prompt ||
            meta?.resources?.length ||
            Number(meta?.params?.steps) > 0 ||
            meta?.has_workflow ||
            meta?.params?.duration ||
            meta?.params?.fps ||
            meta?.params?.width ||
            meta?.params?.seed != null,
    );
}

export function buildParamChips(meta, { nodeCountLabel = "{n} 节点" } = {}) {
    const chips = [];
    const params = meta?.params || {};
    const add = (label, value) => {
        if (value !== undefined && value !== null && value !== "") {
            chips.push([label, String(value)]);
        }
    };
    add("Steps", params.steps);
    add("CFG", params.cfg);
    add("Seed", params.seed);
    add("Sampler", params.sampler_name);
    add("Scheduler", params.scheduler);
    if (params.width && params.height) {
        add("Size", `${params.width} × ${params.height}`);
    }
    if (params.duration) add("Duration", `${params.duration}s`);
    add("FPS", params.fps);
    add("Frames", params.frames);
    add("Denoise", params.denoise);
    add("Clip skip", params.clip_skip);
    if (meta?.node_count) {
        add("Graph", String(nodeCountLabel).replace("{n}", String(meta.node_count)));
    }
    return chips;
}

export function formatMetaToText(
    meta,
    {
        resourcesTitle = "模型与 LoRA",
        promptTitle = "正向提示词",
        negativeTitle = "负向提示词",
        nodeCountLabel = "{n} 节点",
    } = {},
) {
    const lines = [];
    if (meta?.resources?.length) {
        lines.push(`${resourcesTitle}:`);
        for (const item of meta.resources) {
            const weight = item.weight != null ? ` @ ${item.weight}` : "";
            lines.push(`  ${item.type}: ${cleanModelName(item.name)}${weight}`);
        }
        lines.push("");
    }
    if (meta?.prompt) lines.push(`${promptTitle}: ${meta.prompt}`, "");
    if (meta?.negative_prompt) {
        lines.push(`${negativeTitle}: ${meta.negative_prompt}`, "");
    }
    const chips = buildParamChips(meta, { nodeCountLabel });
    if (chips.length) {
        lines.push(chips.map(([key, value]) => `${key}: ${value}`).join(", "));
    }
    return lines.join("\n");
}

function buildTextSection(title, text, { copyLabel = "复制", onCopy } = {}) {
    const section = el("section", "waxa-assets-gen-section");
    const head = el("div", "waxa-assets-gen-head");
    head.append(el("h4", "", title));
    if (onCopy) {
        const button = el("button", "waxa-assets-gen-copy", copyLabel);
        button.type = "button";
        button.addEventListener("click", () => void onCopy(text, title));
        head.append(button);
    }
    section.append(head);
    section.append(el("p", "waxa-assets-gen-text", text));
    return section;
}

/**
 * Append the standardized Generation Data sections (Resources, Prompts, Params)
 * into ``container`` using ``.waxa-assets-gen-*`` classes.
 */
export function appendGenDataSections(
    container,
    meta,
    {
        resourcesTitle = "模型与 LoRA",
        promptTitle = "正向提示词",
        negativeTitle = "负向提示词",
        otherTitle = "其他参数",
        emptyText = "未检测到生成数据",
        copyLabel = "复制",
        nodeCountLabel = "{n} 节点",
        onCopy = null,
        onResourceClick = null,
        resourceTitle = null,
    } = {},
) {
    if (!hasUsableGenMeta(meta)) {
        container.append(el("p", "waxa-assets-gen-empty", emptyText));
        return;
    }

    if (meta.resources?.length) {
        const section = el("section", "waxa-assets-gen-section");
        const head = el("div", "waxa-assets-gen-head");
        head.append(el("h4", "", resourcesTitle));
        section.append(head);
        for (const item of meta.resources) {
            const cleanName = cleanModelName(item.name);
            const badgeText = item.type === "lora" ? "LoRA" : "Checkpoint";
            const clickable = typeof onResourceClick === "function";
            const row = el("div", clickable ? "waxa-assets-gen-res is-clickable" : "waxa-assets-gen-res");
            if (clickable) {
                row.tabIndex = 0;
                row.setAttribute("role", "button");
                row.title =
                    typeof resourceTitle === "function"
                        ? resourceTitle(item, cleanName, badgeText)
                        : `点击操作：${cleanName}`;
                const trigger = () => onResourceClick(item, cleanName);
                row.addEventListener("click", trigger);
                row.addEventListener("keydown", (event) => {
                    if (event.key !== "Enter" && event.key !== " ") return;
                    event.preventDefault();
                    trigger();
                });
            }
            row.append(
                el("span", "waxa-assets-gen-badge", badgeText),
                el("span", "waxa-assets-gen-name", cleanName),
            );
            if (item.weight != null) {
                row.append(el("span", "waxa-assets-gen-weight", String(item.weight)));
            }
            section.append(row);
        }
        container.append(section);
    }

    if (meta.prompt) {
        container.append(buildTextSection(promptTitle, meta.prompt, { copyLabel, onCopy }));
    }
    if (meta.negative_prompt) {
        container.append(buildTextSection(negativeTitle, meta.negative_prompt, { copyLabel, onCopy }));
    }

    const chips = buildParamChips(meta, { nodeCountLabel });
    if (chips.length) {
        const section = el("section", "waxa-assets-gen-section");
        const head = el("div", "waxa-assets-gen-head");
        head.append(el("h4", "", otherTitle));
        section.append(head);
        const wrap = el("div", "waxa-assets-gen-chips");
        for (const [label, value] of chips) {
            const chip = el("span", "waxa-assets-gen-chip");
            chip.append(el("b", "", `${label}: `), document.createTextNode(value));
            wrap.append(chip);
        }
        section.append(wrap);
        container.append(section);
    }
}
