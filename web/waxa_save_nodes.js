import { app } from "../../scripts/app.js";

const TARGET_NODES = new Set([
  "WaxaSaveImageToProject",
  "WaxaSaveVideoToProject",
  "WaxaSaveAudioToProject",
]);
const HIDDEN_MANAGED_WIDGETS = [
  "embed_workflow",
  "link_to_project",
  "project",
  "episode",
  "act",
  "scene",
  "clip",
  "clip_mode",
  "save_to_project_dir",
  "title",
  "description",
  "tags",
];
const NEW_PROJECT = "+ 新项目";
const AUTO_EPISODE = "<自动 (最新编辑单集)>";
const NEW_EPISODE = "+ 新单集";
const STASH = "__waxaHideStash";
const WRAPPER_INSET = 20;

function ensureStyles() {
  if (document.getElementById("waxa-save-nodes-style")) return;
  const style = document.createElement("style");
  style.id = "waxa-save-nodes-style";
  style.textContent = `
    .waxa-node-wrap {
      position: relative;
      z-index: 1;
      display: flex;
      flex-direction: column;
      gap: 8px;
      padding: 2px 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 12px;
      color: #e4e4e7;
      box-sizing: border-box;
      width: 100%;
      height: auto !important;
      pointer-events: auto;
    }
    .waxa-card {
      flex-shrink: 0;
      background: rgba(24, 24, 28, 0.88);
      border: 1px solid rgba(255, 255, 255, 0.1);
      border-radius: 10px;
      overflow: hidden;
      pointer-events: auto;
    }
    .waxa-card-hdr {
      display: flex;
      align-items: center;
      justify-content: space-between;
      height: 30px;
      padding: 0 10px;
      background: rgba(255, 255, 255, 0.04);
      cursor: pointer;
      user-select: none;
      font-weight: 600;
      font-size: 12px;
      color: #f4f4f5;
      pointer-events: auto;
    }
    .waxa-card-hdr:hover {
      background: rgba(255, 255, 255, 0.07);
    }
    .waxa-card-chevron {
      font-size: 10px;
      color: #a1a1aa;
      transition: transform 0.15s ease;
    }
    .waxa-card.collapsed .waxa-card-chevron {
      transform: rotate(-90deg);
    }
    .waxa-card-body {
      padding: 8px 10px;
      display: flex;
      flex-direction: column;
      gap: 6px;
      border-top: 1px solid rgba(255, 255, 255, 0.06);
    }
    .waxa-card.collapsed .waxa-card-body {
      display: none;
    }
    .waxa-row {
      display: grid;
      grid-template-columns: minmax(60px, 28%) 1fr;
      align-items: center;
      gap: 8px;
      height: 26px;
      pointer-events: auto;
    }
    .waxa-lbl {
      color: #a1a1aa;
      font-size: 11px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      user-select: none;
    }
    .waxa-ctl {
      min-width: 0;
      display: flex;
      align-items: center;
      gap: 6px;
      height: 100%;
    }
    .waxa-inp, .waxa-sel {
      width: 100%;
      height: 26px;
      box-sizing: border-box;
      background: rgba(12, 12, 15, 0.9);
      border: 1px solid rgba(255, 255, 255, 0.12);
      border-radius: 6px;
      color: #f4f4f5;
      padding: 0 8px;
      font-size: 12px;
      outline: none;
      pointer-events: auto;
    }
    .waxa-inp:focus, .waxa-sel:focus {
      border-color: #007aff;
    }
    .waxa-tri {
      display: grid;
      grid-template-columns: 1fr auto 1fr auto 1fr;
      align-items: center;
      gap: 4px;
      width: 100%;
    }
    .waxa-tri .waxa-inp {
      text-align: center;
      padding: 0 4px;
    }
    .waxa-tri-sep {
      color: #71717a;
      font-weight: 600;
      user-select: none;
    }
    .waxa-seg {
      display: grid;
      grid-auto-flow: column;
      grid-auto-columns: 1fr;
      width: 100%;
      height: 26px;
      box-sizing: border-box;
      background: rgba(12, 12, 15, 0.9);
      border: 1px solid rgba(255, 255, 255, 0.12);
      border-radius: 6px;
      padding: 2px;
      gap: 2px;
    }
    .waxa-seg-btn {
      border: none;
      background: transparent;
      color: #a1a1aa;
      font-size: 11px;
      font-weight: 600;
      padding: 0 4px;
      border-radius: 4px;
      cursor: pointer;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      pointer-events: auto;
    }
    .waxa-seg-btn:hover:not(.active) {
      color: #f4f4f5;
      background: rgba(255, 255, 255, 0.06);
    }
    .waxa-seg-btn.active {
      background: #007aff;
      color: #ffffff;
    }
    .waxa-hr {
      border: none;
      border-top: 1px solid rgba(255, 255, 255, 0.1);
      margin: 3px 0;
    }
    .waxa-proj-bar {
      flex-shrink: 0;
      display: flex;
      align-items: center;
      justify-content: space-between;
      height: 32px;
      box-sizing: border-box;
      padding: 0 10px;
      background: rgba(24, 24, 28, 0.88);
      border: 1px solid rgba(255, 255, 255, 0.1);
      border-radius: 10px;
      cursor: pointer;
      user-select: none;
      pointer-events: auto;
    }
    .waxa-proj-bar:hover {
      border-color: rgba(0, 122, 255, 0.6);
    }
    .waxa-proj-bar-lbl {
      font-weight: 600;
      font-size: 12px;
      color: #f4f4f5;
    }
    .waxa-switch {
      position: relative;
      width: 36px;
      height: 20px;
      background: rgba(255, 255, 255, 0.18);
      border-radius: 999px;
      cursor: pointer;
      transition: background 0.15s ease;
      border: none;
      padding: 0;
      pointer-events: auto;
      flex-shrink: 0;
    }
    .waxa-switch.on {
      background: #007aff;
    }
    .waxa-switch::after {
      content: "";
      position: absolute;
      top: 2px;
      left: 2px;
      width: 16px;
      height: 16px;
      border-radius: 50%;
      background: #ffffff;
      transition: transform 0.15s ease;
    }
    .waxa-switch.on::after {
      transform: translateX(16px);
    }
  `;
  document.head.appendChild(style);
}

function getWidget(node, name) {
  return node.widgets?.find((w) => w.name === name) || null;
}

// Mirror the built-in Save Image node: browser tokens such as
// %date:yyyy-MM-dd% and %Node.widget% are filled by the core frontend
// (applyTextReplacements) when the prompt is serialized for the queue.
// Without this hook the raw token reaches the backend unchanged.
function installPrefixTokenHook(node) {
  const widget = getWidget(node, "filename_prefix");
  if (!widget || widget.__waxaTokenSerialize) return;
  widget.__waxaTokenSerialize = true;
  widget.serializeValue = () => {
    try {
      const replace = window.comfyAPI?.utils?.applyTextReplacements;
      if (typeof replace === "function") {
        const ctx = window.comfyAPI?.app?.app || app;
        return replace(ctx, widget.value);
      }
    } catch (err) {
      console.error("[WaxaSaveNodes] prefix token expansion failed:", err?.message);
    }
    return widget.value;
  };
}

function safeSet(obj, key, val) {
  try {
    obj[key] = val;
  } catch {
    // ignore read-only properties in strict mode
  }
}

function hideInputsInDef(nodeData, names) {
  const groups = nodeData?.input;
  if (!groups || typeof groups !== "object") return;
  for (const name of names) {
    for (const group of ["required", "optional"]) {
      const spec = groups[group]?.[name];
      if (!Array.isArray(spec)) continue;
      const options = spec[1] && typeof spec[1] === "object" ? spec[1] : {};
      try {
        options.hidden = true;
        if (spec[1] !== options) spec[1] = options;
      } catch {
        try {
          groups[group][name] = [spec[0], { ...options, hidden: true }, ...spec.slice(2)];
        } catch {
          // frozen
        }
      }
    }
  }
}

function hideWidget(widget) {
  if (!widget) return;
  if (widget[STASH]) {
    if (widget.options) safeSet(widget.options, "hidden", true);
    return;
  }
  let options = widget.options ?? {};
  safeSet(widget, STASH, true);
  safeSet(widget, "hidden", true);
  safeSet(options, "hidden", true);
  try {
    Object.defineProperty(widget, "options", {
      configurable: true,
      enumerable: true,
      get: () => options,
      set: (next) => {
        options = next ?? {};
        safeSet(options, "hidden", true);
      },
    });
  } catch {
    safeSet(widget, "options", options);
  }
  safeSet(widget, "computeSize", () => [0, -4]);
  safeSet(widget, "computeLayoutSize", () => ({ minWidth: 0, minHeight: 0 }));
  safeSet(widget, "draw", () => {});
}

function hideManagedWidgets(node) {
  for (const name of HIDDEN_MANAGED_WIDGETS) {
    hideWidget(getWidget(node, name));
  }
}

function keepDomWidgetWidthAuto(widget) {
  if (!widget) return widget;
  try {
    Object.defineProperty(widget, "width", {
      get: () => undefined,
      set: () => {},
      configurable: true,
    });
  } catch {
    // ignore
  }
  return widget;
}

function extractProjectId(choice) {
  const m = String(choice || "").match(/\[(proj_[a-f0-9]+)\]$/);
  return m ? m[1] : "";
}

async function promptText(title, placeholder = "") {
  const dialog = app?.extensionManager?.dialog;
  if (dialog && typeof dialog.prompt === "function") {
    try {
      return await dialog.prompt({ title, message: placeholder, defaultValue: "" });
    } catch {
      // fall back
    }
  }
  return window.prompt(title, "");
}

function buildPanel(node) {
  if (node.__waxaDomBuilt) return;
  node.__waxaDomBuilt = true;

  ensureStyles();
  hideManagedWidgets(node);

  const root = document.createElement("div");
  root.className = "waxa-node-wrap";

  for (const evtName of ["pointerdown", "mousedown"]) {
    root.addEventListener(evtName, (e) => {
      if (e.target.closest("button, input, select, textarea, .waxa-card-hdr, .waxa-proj-bar")) {
        e.stopPropagation();
      }
    });
  }

  // Group 1: 基础设置 (embed_workflow)
  const sysCard = document.createElement("div");
  sysCard.className = "waxa-card";
  sysCard.innerHTML = `
    <div class="waxa-card-hdr">
      <span>基础设置</span>
      <span class="waxa-card-chevron">▾</span>
    </div>
    <div class="waxa-card-body"></div>
  `;
  const sysBody = sysCard.querySelector(".waxa-card-body");

  const embedSeg = makeSegmented([
    { value: false, label: "关" },
    { value: true, label: "开" },
  ]);
  sysBody.appendChild(makeRow("嵌入工作流", embedSeg.el));

  // Toggle bar above Project Group
  const projBar = document.createElement("div");
  projBar.className = "waxa-proj-bar";
  const projBarLbl = document.createElement("span");
  projBarLbl.className = "waxa-proj-bar-lbl";
  projBarLbl.textContent = "保存到项目";
  const linkSwitch = document.createElement("button");
  linkSwitch.type = "button";
  linkSwitch.className = "waxa-switch";
  projBar.append(projBarLbl, linkSwitch);

  // Group 2: 项目设置
  const projCard = document.createElement("div");
  projCard.className = "waxa-card";
  projCard.innerHTML = `
    <div class="waxa-card-hdr">
      <span>项目设置</span>
      <span class="waxa-card-chevron">▾</span>
    </div>
    <div class="waxa-card-body"></div>
  `;
  const projBody = projCard.querySelector(".waxa-card-body");

  const projSel = document.createElement("select");
  projSel.className = "waxa-sel";
  projBody.appendChild(makeRow("项目", projSel));

  const epSel = document.createElement("select");
  epSel.className = "waxa-sel";
  projBody.appendChild(makeRow("单集", epSel));

  const triWrap = document.createElement("div");
  triWrap.className = "waxa-tri";
  const actInp = document.createElement("input");
  actInp.className = "waxa-inp";
  actInp.placeholder = "幕";
  const sceneInp = document.createElement("input");
  sceneInp.className = "waxa-inp";
  sceneInp.placeholder = "场";
  const clipInp = document.createElement("input");
  clipInp.className = "waxa-inp";
  clipInp.placeholder = "镜";
  const sep1 = document.createElement("span");
  sep1.className = "waxa-tri-sep";
  sep1.textContent = "·";
  const sep2 = document.createElement("span");
  sep2.className = "waxa-tri-sep";
  sep2.textContent = "·";
  triWrap.append(actInp, sep1, sceneInp, sep2, clipInp);
  projBody.appendChild(makeRow("幕 · 场 · 镜", triWrap));

  const clipModeSeg = makeSegmented([
    { value: "update", label: "更新 (新版本)" },
    { value: "insert", label: "插入 (后移)" },
  ]);
  projBody.appendChild(makeRow("定位方式", clipModeSeg.el));

  const saveDirSeg = makeSegmented([
    { value: false, label: "默认前缀" },
    { value: true, label: "按项目路径" },
  ]);
  projBody.appendChild(makeRow("保存路径", saveDirSeg.el));

  const hr = document.createElement("hr");
  hr.className = "waxa-hr";
  projBody.appendChild(hr);

  const titleInp = document.createElement("input");
  titleInp.className = "waxa-inp";
  titleInp.placeholder = "可选分镜标题";
  projBody.appendChild(makeRow("标题", titleInp));

  root.append(sysCard, projBar, projCard);

  function makeRow(label, control) {
    const row = document.createElement("div");
    row.className = "waxa-row";
    const lbl = document.createElement("span");
    lbl.className = "waxa-lbl";
    lbl.textContent = label;
    const ctl = document.createElement("div");
    ctl.className = "waxa-ctl";
    ctl.appendChild(control);
    row.append(lbl, ctl);
    return row;
  }

  function makeSegmented(items) {
    const el = document.createElement("div");
    el.className = "waxa-seg";
    let current = items[0].value;
    let onChange = null;
    const btns = items.map((item) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "waxa-seg-btn";
      b.textContent = item.label;
      b.addEventListener("click", (e) => {
        e.stopPropagation();
        setValue(item.value);
        if (onChange) onChange(item.value);
      });
      el.appendChild(b);
      return { btn: b, value: item.value };
    });
    function setValue(v) {
      current = v;
      for (const item of btns) {
        item.btn.classList.toggle("active", item.value === v);
      }
    }
    setValue(items[0].value);
    return {
      el,
      setValue,
      getValue: () => current,
      onChange(fn) {
        onChange = fn;
      },
    };
  }

  function calcContentHeight() {
    const sysH = sysCard.classList.contains("collapsed") ? 32 : 76;
    const barH = 32;
    const linked = Boolean(getWidget(node, "link_to_project")?.value);
    let projH = 0;
    if (linked) {
      projH = projCard.classList.contains("collapsed") ? 32 : 244;
    }
    const gaps = linked ? 16 : 8;
    return sysH + barH + projH + gaps + 6;
  }

  const domWidget = node.addDOMWidget("waxa_panel", "waxa_panel", root, {
    serialize: false,
    hideOnZoom: false,
    getMinHeight: () => calcContentHeight() + WRAPPER_INSET,
  });
  keepDomWidgetWidthAuto(domWidget);
  safeSet(domWidget, "serialize", false);
  safeSet(domWidget, "computeSize", (w) => [
    Math.max(320, Number(w || node.size?.[0] || 320)),
    calcContentHeight() + WRAPPER_INSET,
  ]);
  if (domWidget.options) {
    safeSet(domWidget.options, "minNodeSize", [320, 60]);
  }

  function resizeNode() {
    try {
      const measured = root.scrollHeight > 20 ? root.scrollHeight : calcContentHeight();
      const h = Math.max(calcContentHeight(), measured) + WRAPPER_INSET;
      safeSet(domWidget, "computeSize", (w) => [Math.max(320, Number(w || node.size?.[0] || 320)), h]);
      const computed = node.computeSize?.([Math.max(320, node.size?.[0] || 320), 0]);
      if (computed && Array.isArray(computed)) {
        node.setSize?.([Math.max(320, node.size?.[0] || 320, computed[0]), computed[1]]);
      }
      node.setDirtyCanvas?.(true, true);
    } catch (err) {
      console.warn("[waxa-save-nodes] resizeNode skipped:", err);
    }
  }

  if (typeof ResizeObserver === "function") {
    new ResizeObserver(() => {
      if (root.scrollHeight > 20) resizeNode();
    }).observe(root);
  }

  sysCard.querySelector(".waxa-card-hdr").addEventListener("click", (e) => {
    e.stopPropagation();
    sysCard.classList.toggle("collapsed");
    resizeNode();
  });
  projCard.querySelector(".waxa-card-hdr").addEventListener("click", (e) => {
    e.stopPropagation();
    projCard.classList.toggle("collapsed");
    resizeNode();
  });

  function populateSelect(sel, choices, currentVal) {
    sel.innerHTML = "";
    for (const c of choices) {
      const opt = document.createElement("option");
      opt.value = c;
      opt.textContent = c;
      sel.appendChild(opt);
    }
    if (currentVal && choices.includes(currentVal)) {
      sel.value = currentVal;
    } else if (choices.length) {
      sel.value = choices[0];
    }
  }

  function syncFromWidgets() {
    hideManagedWidgets(node);
    const linked = Boolean(getWidget(node, "link_to_project")?.value);
    const saveDir = Boolean(getWidget(node, "save_to_project_dir")?.value);

    const prefixW = getWidget(node, "filename_prefix");
    if (prefixW) {
      safeSet(prefixW, "disabled", linked && saveDir);
    }

    const embedW = getWidget(node, "embed_workflow");
    embedSeg.setValue(embedW ? Boolean(embedW.value) : true);

    linkSwitch.classList.toggle("on", linked);
    projCard.style.display = linked ? "" : "none";

    const projW = getWidget(node, "project");
    if (projW && Array.isArray(projW.options?.values) && projSel.options.length === 0) {
      populateSelect(projSel, projW.options.values, projW.value);
    }
    const epW = getWidget(node, "episode");
    if (epW && Array.isArray(epW.options?.values) && epSel.options.length === 0) {
      populateSelect(epSel, epW.options.values, epW.value);
    }

    actInp.value = String(getWidget(node, "act")?.value ?? "");
    sceneInp.value = String(getWidget(node, "scene")?.value ?? "");
    clipInp.value = String(getWidget(node, "clip")?.value ?? "");
    clipModeSeg.setValue(getWidget(node, "clip_mode")?.value === "insert" ? "insert" : "update");
    saveDirSeg.setValue(saveDir);

    titleInp.value = String(getWidget(node, "title")?.value ?? "");

    resizeNode();
  }

  function bindText(inp, widgetName) {
    inp.addEventListener("input", () => {
      const w = getWidget(node, widgetName);
      if (w) safeSet(w, "value", inp.value);
    });
  }

  bindText(actInp, "act");
  bindText(sceneInp, "scene");
  bindText(clipInp, "clip");
  bindText(titleInp, "title");

  embedSeg.onChange((v) => {
    const w = getWidget(node, "embed_workflow");
    if (w) safeSet(w, "value", Boolean(v));
  });

  clipModeSeg.onChange((v) => {
    const w = getWidget(node, "clip_mode");
    if (w) safeSet(w, "value", v);
  });

  saveDirSeg.onChange((v) => {
    const w = getWidget(node, "save_to_project_dir");
    if (w) safeSet(w, "value", Boolean(v));
    syncFromWidgets();
  });

  projBar.addEventListener("click", (e) => {
    e.stopPropagation();
    const w = getWidget(node, "link_to_project");
    if (!w) return;
    safeSet(w, "value", !Boolean(w.value));
    if (w.value) {
      projCard.classList.remove("collapsed");
      refreshProjectChoices().then(() => refreshEpisodeChoices());
    }
    syncFromWidgets();
  });

  async function refreshProjectChoices(preferred = null) {
    const w = getWidget(node, "project");
    if (!w) return;
    try {
      const resp = await fetch("/waxa/projects/choices", { cache: "no-store" });
      if (!resp.ok) return;
      const data = await resp.json();
      const choices = Array.isArray(data?.choices) && data.choices.length ? data.choices : [NEW_PROJECT];
      if (w.options) safeSet(w.options, "values", choices);
      if (preferred && choices.includes(preferred)) {
        safeSet(w, "value", preferred);
      } else if (!choices.includes(w.value)) {
        safeSet(w, "value", choices[0]);
      }
      populateSelect(projSel, choices, w.value);
      if (w.value && w.value !== NEW_PROJECT) {
        node.__waxaLastProject = w.value;
      }
    } catch {
      // ignore
    }
  }

  async function refreshEpisodeChoices(preferred = null) {
    const projW = getWidget(node, "project");
    const epW = getWidget(node, "episode");
    if (!epW) return;
    const projVal = projW?.value || "";
    let choices = [AUTO_EPISODE, NEW_EPISODE];
    if (projVal && projVal !== NEW_PROJECT) {
      try {
        const resp = await fetch(`/waxa/projects/episode_choices?project=${encodeURIComponent(projVal)}`, {
          cache: "no-store",
        });
        if (resp.ok) {
          const data = await resp.json();
          if (Array.isArray(data?.choices) && data.choices.length) {
            choices = data.choices;
          }
        }
      } catch {
        // ignore
      }
    }
    if (epW.options) safeSet(epW.options, "values", choices);
    if (preferred && choices.includes(preferred)) {
      safeSet(epW, "value", preferred);
    } else if (!choices.includes(epW.value)) {
      safeSet(epW, "value", AUTO_EPISODE);
    }
    populateSelect(epSel, choices, epW.value);
    if (epW.value && epW.value !== NEW_EPISODE) {
      node.__waxaLastEpisode = epW.value;
    }
  }

  projSel.addEventListener("change", async () => {
    const w = getWidget(node, "project");
    const val = projSel.value;
    if (val === NEW_PROJECT) {
      const name = await promptText("请输入新项目名称：", "");
      const trimmed = String(name || "").trim();
      if (!trimmed) {
        const fallback = node.__waxaLastProject || (w?.options?.values?.[0] ?? NEW_PROJECT);
        if (w) safeSet(w, "value", fallback);
        projSel.value = fallback;
        return;
      }
      try {
        const resp = await fetch("/waxa/projects/create", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: trimmed }),
        });
        if (resp.ok) {
          const created = await resp.json();
          const label = `${created.title} [${created.id}]`;
          await refreshProjectChoices(label);
          await refreshEpisodeChoices();
          return;
        }
      } catch {
        // ignore
      }
      const fallback = node.__waxaLastProject || NEW_PROJECT;
      if (w) safeSet(w, "value", fallback);
      projSel.value = fallback;
      return;
    }
    if (w) safeSet(w, "value", val);
    node.__waxaLastProject = val;
    await refreshEpisodeChoices();
  });

  epSel.addEventListener("change", async () => {
    const projW = getWidget(node, "project");
    const epW = getWidget(node, "episode");
    const val = epSel.value;
    if (val === NEW_EPISODE) {
      const projectId = extractProjectId(projW?.value);
      if (!projectId) {
        window.alert("请先选择或创建一个项目。");
        const fallback = node.__waxaLastEpisode || AUTO_EPISODE;
        if (epW) safeSet(epW, "value", fallback);
        epSel.value = fallback;
        return;
      }
      const name = await promptText("请输入新单集名称（如：第二集 或 EP02）：", "");
      const trimmed = String(name || "").trim();
      if (!trimmed) {
        const fallback = node.__waxaLastEpisode || AUTO_EPISODE;
        if (epW) safeSet(epW, "value", fallback);
        epSel.value = fallback;
        return;
      }
      try {
        const resp = await fetch("/waxa/projects/episodes", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ project_id: projectId, action: "create", title: trimmed }),
        });
        if (resp.ok) {
          const data = await resp.json();
          const ep = data?.episode;
          const label = ep
            ? `${ep.code && ep.title && !ep.title.includes(ep.code) ? `${ep.code} · ${ep.title}` : ep.title || ep.code} [${ep.id}]`
            : null;
          await refreshEpisodeChoices(label);
          return;
        }
      } catch {
        // ignore
      }
      const fallback = node.__waxaLastEpisode || AUTO_EPISODE;
      if (epW) safeSet(epW, "value", fallback);
      epSel.value = fallback;
      return;
    }
    if (epW) safeSet(epW, "value", val);
    node.__waxaLastEpisode = val;
  });

  const origOnConfigure = node.onConfigure;
  node.onConfigure = function (...args) {
    const ret = origOnConfigure ? origOnConfigure.apply(this, args) : undefined;
    syncFromWidgets();
    refreshProjectChoices(getWidget(node, "project")?.value).then(() =>
      refreshEpisodeChoices(getWidget(node, "episode")?.value)
    );
    return ret;
  };

  syncFromWidgets();
  refreshProjectChoices().then(() => refreshEpisodeChoices());
}

function hideWidgetSafe(node, name) {
  const w = getWidget(node, name);
  if (!w) return;
  w.type = "hidden";
  w.computeSize = () => [0, -4];
  if (w.inputEl) w.inputEl.style.display = "none";
}

function attachLoadProjectAssetHooks(node, { mediaKind = "image" } = {}) {
  if (node.__waxaAssetHooks) return;
  node.__waxaAssetHooks = true;
  const projW = getWidget(node, "project");
  const selW = getWidget(node, "selection_json");
  if (!projW || !selW) return;
  hideWidgetSafe(node, "selection_json");

  const isAudio = mediaKind === "audio";
  const isVideo = mediaKind === "video";
  const outputType = isAudio ? "AUDIO" : "IMAGE";
  const acceptAttr = isAudio ? "audio/*" : (isVideo ? "video/*" : "image/*");
  const CATEGORIES = isAudio
    ? [["voice_ref", "音色参考"], ["dialogue", "台词"], ["bgm", "音乐·BGM"], ["sfx", "音效"]]
    : isVideo
    ? [["scene", "场景视频"], ["character", "角色动作"], ["style_ref", "风格参考"]]
    : [["character", "角色"], ["scene", "场景"], ["prop", "物品"], ["poster", "海报"], ["storyboard_ref", "分镜参考"], ["style_ref", "风格参考"]];
  const normalizeCatType = (rawType) => (rawType === "style" ? "style_ref" : rawType);
  const fallbackCat = CATEGORIES[CATEGORIES.length - 1][0];

  let allItems = [];
  const parseState = () => {
    try {
      const obj = JSON.parse(String(selW.value || "{}"));
      const selected = Array.isArray(obj?.selected)
        ? obj.selected.map((s) => (s && s.type === "style" ? { ...s, type: "style_ref" } : s))
        : [];
      const merge_categories = (obj?.merge_categories && typeof obj.merge_categories === "object") ? { ...obj.merge_categories } : {};
      if (merge_categories.style && !merge_categories.style_ref) merge_categories.style_ref = true;
      return {
        selected,
        merge_categories,
        episode_id: String(obj?.episode_id || ""),
      };
    } catch {
      return { selected: [], merge_categories: {}, episode_id: "" };
    }
  };
  let state = parseState();

  const saveState = () => {
    selW.value = JSON.stringify(state);
    selW.callback?.(selW.value);
    syncOutputs();
  };

  const computeDesiredOutputs = () => {
    const slots = [];
    if (!isAudio && !isVideo) {
      const byCat = new Map(CATEGORIES.map(([k]) => [k, []]));
      for (const it of state.selected) {
        const normType = normalizeCatType(it.type);
        const cat = byCat.has(normType) ? normType : fallbackCat;
        byCat.get(cat).push(it);
      }
      for (const [cat, label] of CATEGORIES) {
        const list = byCat.get(cat) || [];
        if (!list.length) continue;
        if (state.merge_categories[cat]) {
          slots.push({ name: `${label}(拼合·${list.length}张)`, type: outputType });
        } else {
          for (const it of list) {
            slots.push({ name: `${label}·${it.name || it.id}`, type: outputType });
          }
        }
      }
    } else {
      for (const it of state.selected) {
        const catLabel = CATEGORIES.find(([k]) => k === normalizeCatType(it.type))?.[1] || "";
        slots.push({ name: catLabel ? `${catLabel}·${it.name || it.id}` : (it.name || it.id), type: outputType });
      }
    }
    return slots;
  };

  const maxW = getWidget(node, "max_megapixels");
  if (maxW && Array.isArray(maxW.options?.values) && !maxW.options.values.includes(maxW.value)) {
    maxW.value = maxW.options.values[0];
  }

  const maxSlots = isAudio ? 4 : (isVideo ? 2 : 9);
  const slotPrefix = isAudio ? "ref_audio" : (isVideo ? "ref_video" : "ref_image");

  const syncOutputs = () => {
    const desired = computeDesiredOutputs();
    const allSlots = [];
    for (let i = 0; i < maxSlots; i++) {
      if (i < desired.length) {
        allSlots.push({ name: desired[i].name, type: outputType });
      } else {
        allSlots.push({ name: `${slotPrefix}_${i} (空)`, type: outputType });
      }
    }
    if (isVideo) {
      for (let i = 0; i < maxSlots; i++) {
        if (i < desired.length) {
          allSlots.push({ name: `${desired[i].name} (音轨)`, type: "AUDIO" });
        } else {
          allSlots.push({ name: `ref_video_audio_${i} (空)`, type: "AUDIO" });
        }
      }
      for (let i = 0; i < maxSlots; i++) {
        if (i < desired.length) {
          allSlots.push({ name: `${desired[i].name} (VIDEO)`, type: "VIDEO" });
        } else {
          allSlots.push({ name: `video_${i} (空)`, type: "VIDEO" });
        }
      }
    }
    allSlots.push({ name: "project_name", type: "STRING" });
    if (!node.outputs) node.outputs = [];
    while (node.outputs.length > allSlots.length) {
      node.removeOutput(node.outputs.length - 1);
    }
    for (let i = 0; i < allSlots.length; i++) {
      if (i < node.outputs.length) {
        node.outputs[i].name = allSlots[i].name;
        node.outputs[i].type = allSlots[i].type;
        delete node.outputs[i].localized_name;
      } else {
        node.addOutput(allSlots[i].name, allSlots[i].type);
      }
    }
    node.setDirtyCanvas?.(true, true);
  };

  const root = document.createElement("div");
  root.style.cssText =
    "display:flex;flex-direction:column;gap:8px;padding:8px;font-family:system-ui,-apple-system,sans-serif;font-size:12px;color:#e5e7eb;box-sizing:border-box;width:100%;max-height:540px;overflow-y:auto;background:#18181b;border-radius:8px;border:1px solid #2e2e36;";

  const ALL_ASSETS_CHOICE = "无项目（全部资产）";
  const isAllAssetsScope = (pVal) =>
    pVal === ALL_ASSETS_CHOICE || pVal === "__none__" || pVal === "__all__";

  const scopeBar = document.createElement("div");
  scopeBar.style.cssText =
    "display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:6px 8px;background:#222228;border-radius:6px;border:1px solid #32323c;";
  const scopeLabel = document.createElement("span");
  scopeLabel.textContent = "归属";
  scopeLabel.style.cssText = "color:#a1a1aa;font-size:11px;white-space:nowrap;";
  const episodeSel = document.createElement("select");
  episodeSel.style.cssText =
    "min-width:120px;flex:1;height:26px;border-radius:5px;border:1px solid #3f3f46;background:#18181b;color:#e5e7eb;padding:0 6px;font-size:11.5px;";
  const searchInput = document.createElement("input");
  searchInput.type = "search";
  searchInput.placeholder = "搜索资产（关键词 / 标签）…";
  searchInput.style.cssText =
    "min-width:150px;flex:1.2;height:26px;border-radius:5px;border:1px solid #3f3f46;background:#18181b;color:#e5e7eb;padding:0 8px;font-size:11.5px;";
  scopeBar.append(scopeLabel, episodeSel, searchInput);
  root.appendChild(scopeBar);

  let cardScale = 100;
  const topBar = document.createElement("div");
  topBar.style.cssText =
    "display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;padding:6px 8px;background:#222228;border-radius:6px;border:1px solid #32323c;";

  const statusLine = document.createElement("span");
  statusLine.style.cssText = "font-size:11.5px;color:#9ca3af;";

  const topBtns = document.createElement("div");
  topBtns.style.cssText = "display:flex;align-items:center;gap:6px;";

  const mkMiniBtn = (txt, title, danger = false) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = txt;
    if (title) b.title = title;
    b.style.cssText =
      `border:1px solid ${danger ? "#7f1d1d" : "#3f3f46"};background:${danger ? "rgba(127,29,29,0.25)" : "#27272e"};` +
      `color:${danger ? "#fca5a5" : "#e5e7eb"};border-radius:5px;padding:2px 8px;font-size:11px;cursor:pointer;`;
    return b;
  };
  const refreshBtn = mkMiniBtn("↻ 刷新", "刷新项目资产列表");
  const zoomOutBtn = mkMiniBtn("－", "缩小卡片");
  const zoomLbl = document.createElement("span");
  zoomLbl.style.cssText = "font-size:11px;color:#cbd5e1;min-width:34px;text-align:center;";
  zoomLbl.textContent = "100%";
  const zoomInBtn = mkMiniBtn("＋", "放大卡片");
  const clearBtn = mkMiniBtn("全部取消", "取消全部已激活资产", true);

  topBtns.append(refreshBtn, zoomOutBtn, zoomLbl, zoomInBtn, clearBtn);
  topBar.append(statusLine, topBtns);
  root.appendChild(topBar);

  const catsWrap = document.createElement("div");
  catsWrap.style.cssText = "display:flex;flex-direction:column;gap:8px;";
  root.appendChild(catsWrap);

  const effectiveProject = () => {
    const ovInput = (node.inputs || []).find((inp) => inp.name === "project_override");
    if (ovInput && ovInput.link != null && app.graph) {
      const link = app.graph.links?.[ovInput.link];
      const upNode = link ? app.graph.getNodeById?.(link.origin_id) : null;
      const upProj = upNode ? getWidget(upNode, "project")?.value : null;
      if (upProj && String(upProj).trim() && String(upProj) !== "<none>") {
        return String(upProj);
      }
    }
    return String(projW.value || "");
  };

  const uploadFilesToCategory = async (files, catKey) => {
    const pVal = effectiveProject();
    if (!pVal || pVal === "<none>" || isAllAssetsScope(pVal)) {
      statusLine.textContent = "请先选择一个 Waxa 项目后再拖入参考文件";
      return;
    }
    for (const file of Array.from(files || [])) {
      const fd = new FormData();
      fd.append("project", pVal);
      fd.append("episode_id", state.episode_id || "");
      fd.append("type", catKey);
      fd.append("file", file);
      statusLine.textContent = `正在上传 ${file.name}…`;
      try {
        const res = await fetch("/waxa/projects/upload_studio_asset", { method: "POST", body: fd });
        const data = await res.json();
        if (res.ok && data?.item) {
          const it = data.item;
          allItems.push(it);
          if (!state.selected.some((s) => s.id === it.id)) {
            state.selected.push({ id: it.id, type: it.type, name: it.name });
          }
          saveState();
        }
      } catch {}
    }
    renderPanel();
  };

  const renderCard = (it, isOn, slotName, onToggle) => {
    const minW = Math.round(126 * (cardScale / 100));
    const thumbH = Math.round(86 * (cardScale / 100));
    const card = document.createElement("div");
    card.style.cssText =
      `display:flex;flex-direction:column;border-radius:6px;overflow:hidden;cursor:pointer;transition:border-color .15s,opacity .15s;` +
      `border:1px solid ${isOn ? "#3b82f6" : "#34343d"};` +
      `background:${isOn ? "#1f2937" : "#202026"};` +
      `opacity:${isOn ? "1" : "0.72"};min-width:${minW}px;`;

    const thumbBox = document.createElement("div");
    thumbBox.style.cssText =
      `width:100%;height:${thumbH}px;background:#121216;display:flex;align-items:center;justify-content:center;overflow:hidden;position:relative;`;
    const thumbUrl = it.media?.thumb_url || (it.media?.kind === "image" ? it.media?.url : "");
    if (thumbUrl) {
      const im = document.createElement("img");
      im.src = thumbUrl;
      im.loading = "lazy";
      im.style.cssText = "width:100%;height:100%;object-fit:contain;";
      thumbBox.appendChild(im);
    } else {
      const ph = document.createElement("span");
      ph.style.cssText = "font-size:11px;color:#6b7280;";
      ph.textContent = isAudio ? "AUDIO" : (isVideo ? "VIDEO" : "IMG");
      thumbBox.appendChild(ph);
    }
    if (it.episode_id) {
      const badge = document.createElement("span");
      badge.textContent = "单集";
      badge.title = "仅当前单集可见";
      badge.style.cssText =
        "position:absolute;left:4px;top:4px;padding:1px 5px;border-radius:999px;background:rgba(37,99,235,0.82);color:#fff;font-size:9.5px;line-height:1.4;";
      thumbBox.appendChild(badge);
    }
    card.appendChild(thumbBox);

    const body = document.createElement("div");
    body.style.cssText = "padding:5px 6px;display:flex;flex-direction:column;gap:2px;";
    const nm = document.createElement("div");
    nm.style.cssText = "font-size:11.5px;font-weight:600;color:#f3f4f6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
    nm.textContent = it.name || it.id;
    nm.title = `${it.episode_id ? "单集资产" : "项目公用资产"} · ${it.name || it.id}`;
    body.appendChild(nm);

    const sub = document.createElement("div");
    sub.style.cssText = `font-size:10.5px;color:${isOn ? "#60a5fa" : "#9ca3af"};white-space:nowrap;overflow:hidden;text-overflow:ellipsis;`;
    sub.textContent = isOn ? `→ ${slotName}` : "未激活 · 不占槽位";
    body.appendChild(sub);
    card.appendChild(body);

    const actRow = document.createElement("div");
    actRow.style.cssText = "padding:4px 6px 6px;border-top:1px solid #2e2e36;display:flex;gap:4px;";
    const actBtn = document.createElement("button");
    actBtn.type = "button";
    actBtn.textContent = isOn ? "⊘ 取消槽位" : "↩ 激活输出";
    actBtn.style.cssText =
      `width:100%;border:1px solid ${isOn ? "#475569" : "#3b82f6"};background:${isOn ? "#27272e" : "rgba(59,130,246,0.18)"};` +
      `color:${isOn ? "#cbd5e1" : "#93c5fd"};border-radius:4px;padding:2px 4px;font-size:10.5px;cursor:pointer;`;
    actBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      onToggle();
    });
    actRow.appendChild(actBtn);
    card.appendChild(actRow);

    card.addEventListener("click", onToggle);
    return card;
  };

  const renderPanel = () => {
    catsWrap.innerHTML = "";
    const selSet = new Set(state.selected.map((s) => s.id));
    const slots = computeDesiredOutputs();
    statusLine.textContent = `素材 ${allItems.length} · 已激活 ${state.selected.length} · 占用 ${slots.length} 个${outputType}槽位`;

    const minW = Math.round(126 * (cardScale / 100));
    const qText = String(searchInput.value || "").trim().toLowerCase();
    const allMode = isAllAssetsScope(effectiveProject());
    const visibleItems = (!allMode && qText)
      ? allItems.filter((it) => `${it.name || ""} ${it.type_label || ""} ${it.id || ""}`.toLowerCase().includes(qText))
      : allItems;

    for (const [catKey, catLabel] of CATEGORIES) {
      const items = visibleItems.filter((it) => {
        const normType = normalizeCatType(it.type);
        return (CATEGORIES.some(([k]) => k === normType) ? normType : fallbackCat) === catKey;
      });
      if ((allMode || qText) && !items.length) continue;
      const box = document.createElement("div");
      box.style.cssText =
        "border:1px solid #2e2e36;border-radius:8px;padding:8px;background:#1e1e24;transition:border-color .15s,background .15s;";

      box.addEventListener("dragover", (e) => {
        e.preventDefault();
        e.stopPropagation();
        box.style.borderColor = "#60a5fa";
        box.style.background = "rgba(59,130,246,0.10)";
      });
      box.addEventListener("dragleave", () => {
        box.style.borderColor = "#2e2e36";
        box.style.background = "#1e1e24";
      });
      box.addEventListener("drop", (e) => {
        e.preventDefault();
        e.stopPropagation();
        box.style.borderColor = "#2e2e36";
        box.style.background = "#1e1e24";
        if (e.dataTransfer?.files?.length) {
          void uploadFilesToCategory(e.dataTransfer.files, catKey);
        }
      });

      const head = document.createElement("div");
      head.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;";
      const activeItems = items.filter((it) => selSet.has(it.id));
      const inactiveItems = items.filter((it) => !selSet.has(it.id));

      const title = document.createElement("span");
      title.style.cssText = "font-weight:600;color:#f3f4f6;font-size:12px;";
      title.textContent = `${catLabel}  (${activeItems.length}/${items.length})`;
      head.appendChild(title);

      const rightCtrl = document.createElement("div");
      rightCtrl.style.cssText = "display:flex;align-items:center;gap:8px;";
      if (!isAudio && !isVideo) {
        const mergeLbl = document.createElement("label");
        mergeLbl.style.cssText = "display:inline-flex;align-items:center;gap:4px;font-size:11px;color:#cbd5e1;cursor:pointer;";
        const mergeCb = document.createElement("input");
        mergeCb.type = "checkbox";
        mergeCb.checked = Boolean(state.merge_categories[catKey]);
        mergeCb.addEventListener("change", () => {
          state.merge_categories[catKey] = mergeCb.checked;
          saveState();
          renderPanel();
        });
        mergeLbl.append(mergeCb, document.createTextNode("拼合参考图"));
        rightCtrl.appendChild(mergeLbl);
      }

      const upBtn = document.createElement("button");
      upBtn.type = "button";
      upBtn.textContent = "+ 添加/拖入参考";
      upBtn.style.cssText =
        "border:1px solid #3b82f6;background:rgba(29,78,216,0.35);color:#ffffff;border-radius:5px;padding:2px 8px;font-size:11px;cursor:pointer;";
      const fileInp = document.createElement("input");
      fileInp.type = "file";
      fileInp.multiple = true;
      fileInp.accept = acceptAttr;
      fileInp.style.display = "none";
      fileInp.addEventListener("change", () => {
        if (fileInp.files?.length) void uploadFilesToCategory(fileInp.files, catKey);
        fileInp.value = "";
      });
      upBtn.addEventListener("click", () => fileInp.click());
      rightCtrl.append(upBtn, fileInp);
      head.appendChild(rightCtrl);
      box.appendChild(head);

      if (!items.length) {
        const empty = document.createElement("div");
        empty.style.cssText = "font-size:11px;color:#6b7280;padding:8px;text-align:center;border:1px dashed #34343d;border-radius:6px;";
        empty.textContent = "暂无资产 · 可直接拖放文件到此处同步上传至项目";
        box.appendChild(empty);
      } else {
        const grid = document.createElement("div");
        grid.style.cssText = `display:grid;grid-template-columns:repeat(auto-fill,minmax(${minW}px,1fr));gap:8px;`;
        const isMergedCat = !isAudio && !isVideo && Boolean(state.merge_categories[catKey]);
        for (const it of [...activeItems, ...inactiveItems]) {
          const isOn = selSet.has(it.id);
          const slotLabel = isMergedCat ? `${catLabel}(拼合)` : `${catLabel}·${it.name || it.id}`;
          grid.appendChild(
            renderCard(it, isOn, slotLabel, () => {
              if (selSet.has(it.id)) {
                state.selected = state.selected.filter((s) => s.id !== it.id);
              } else {
                state.selected.push({ id: it.id, type: it.type, name: it.name });
              }
              saveState();
              renderPanel();
            })
          );
        }
        box.appendChild(grid);
      }
      catsWrap.appendChild(box);
    }
  };

  refreshBtn.addEventListener("click", () => void refreshProjects());
  zoomOutBtn.addEventListener("click", () => {
    cardScale = Math.max(70, cardScale - 15);
    zoomLbl.textContent = `${cardScale}%`;
    renderPanel();
  });
  zoomInBtn.addEventListener("click", () => {
    cardScale = Math.min(160, cardScale + 15);
    zoomLbl.textContent = `${cardScale}%`;
    renderPanel();
  });
  clearBtn.addEventListener("click", () => {
    state.selected = [];
    saveState();
    renderPanel();
  });

  node.addDOMWidget("waxa_ref_picker", "waxa_ref_picker", root, {
    getValue: () => selW.value,
    setValue: (v) => {
      selW.value = v;
      state = parseState();
      syncOutputs();
      renderPanel();
    },
  });

  const episodeDisplayName = (ep) => {
    const code = String(ep?.code || "").trim();
    const title = String(ep?.title || "").trim();
    if (code && title && !title.includes(code)) return `${code} · ${title}`;
    return title || code || String(ep?.id || "");
  };

  const refreshEpisodes = async () => {
    const pVal = effectiveProject();
    episodeSel.replaceChildren();
    const publicOpt = document.createElement("option");
    publicOpt.value = "";
    publicOpt.textContent = isAllAssetsScope(pVal) ? "全部资产库（不限项目）" : "项目公用资产";
    episodeSel.appendChild(publicOpt);

    if (!pVal || pVal === "<none>" || isAllAssetsScope(pVal)) {
      episodeSel.disabled = true;
      episodeSel.value = "";
      return;
    }
    episodeSel.disabled = false;

    let episodes = [];
    let loaded = false;
    try {
      const res = await fetch(
        `/waxa/projects/episode_choices?structured=1&project=${encodeURIComponent(pVal)}`,
        { cache: "no-store" }
      );
      if (res.ok) {
        loaded = true;
        const data = await res.json();
        if (Array.isArray(data?.items)) {
          episodes = data.items;
        } else if (Array.isArray(data?.choices)) {
          episodes = data.choices.map((choice) => {
            const id = String(choice).match(/\[(ep_[a-f0-9]+)\]$/)?.[1] || "";
            return id ? { id, title: String(choice).replace(/\s*\[[^\]]+\]$/, "") } : null;
          }).filter(Boolean);
        }
      }
    } catch {}

    for (const ep of episodes) {
      if (!ep?.id) continue;
      const opt = document.createElement("option");
      opt.value = ep.id;
      opt.textContent = `仅单集：${episodeDisplayName(ep)}`;
      episodeSel.appendChild(opt);
    }

    const hasCurrent = Array.from(episodeSel.options).some((o) => o.value === state.episode_id);
    if (loaded && state.episode_id && !hasCurrent) {
      state.episode_id = "";
      state.selected = [];
      saveState();
    }
    episodeSel.value = state.episode_id || "";
  };

  const refreshAssets = async () => {
    try {
      const pVal = effectiveProject();
      const params = new URLSearchParams({
        structured: "1",
        media_kind: mediaKind,
        project: pVal,
        episode_id: state.episode_id || "",
      });
      const q = String(searchInput.value || "").trim();
      if (isAllAssetsScope(pVal) && q) params.set("q", q);
      const res = await fetch(`/waxa/projects/asset_choices?${params.toString()}`);
      if (!res.ok) return;
      const data = await res.json();
      allItems = Array.isArray(data?.items) ? data.items : [];
      syncOutputs();
      renderPanel();
    } catch {}
  };

  let searchTimer = 0;
  searchInput.addEventListener("input", () => {
    window.clearTimeout(searchTimer);
    if (isAllAssetsScope(effectiveProject())) {
      searchTimer = window.setTimeout(() => void refreshAssets(), 240);
    } else {
      renderPanel();
    }
  });

  const refreshScope = async () => {
    await refreshEpisodes();
    await refreshAssets();
  };

  const refreshProjects = async () => {
    try {
      const res = await fetch("/waxa/projects/choices");
      if (!res.ok) return;
      const data = await res.json();
      const opts = (Array.isArray(data?.choices) ? data.choices : []).filter((c) => c !== NEW_PROJECT && c !== "<none>");
      if (!opts.includes(ALL_ASSETS_CHOICE)) opts.push(ALL_ASSETS_CHOICE);
      projW.options.values = opts;
      if (!opts.includes(projW.value)) projW.value = opts[0];
      await refreshScope();
    } catch {}
  };

  episodeSel.addEventListener("change", () => {
    state.episode_id = episodeSel.value;
    state.selected = [];
    saveState();
    void refreshAssets();
  });

  let scopeProject = null;
  const origProjCb = projW.callback;
  projW.callback = function (...args) {
    const r = origProjCb ? origProjCb.apply(this, args) : undefined;
    state.episode_id = "";
    state.selected = [];
    saveState();
    scopeProject = effectiveProject();
    void refreshScope();
    return r;
  };
  const origConn = node.onConnectionsChange;
  node.onConnectionsChange = function (...args) {
    const r = origConn ? origConn.apply(this, args) : undefined;
    const nextProject = effectiveProject();
    if (nextProject !== scopeProject) {
      scopeProject = nextProject;
      state.episode_id = "";
      state.selected = [];
      saveState();
      void refreshScope();
    } else {
      void refreshAssets();
    }
    return r;
  };
  const origConfigure = node.onConfigure;
  node.onConfigure = function (...args) {
    const r = origConfigure ? origConfigure.apply(this, args) : undefined;
    state = parseState();
    void refreshProjects().then(() => {
      scopeProject = effectiveProject();
    });
    return r;
  };
  syncOutputs();
  renderPanel();
  void refreshProjects().then(() => {
    scopeProject = effectiveProject();
  });
}

app.registerExtension({
  name: "Waxa.SaveProjectNodes",
  beforeRegisterNodeDef(nodeType, nodeData) {
    if (
      nodeData?.name === "WaxaLoadProjectAsset" ||
      nodeData?.name === "WaxaLoadProjectAudio" ||
      nodeData?.name === "WaxaLoadProjectVideo"
    ) {
      const mediaKind =
        nodeData.name === "WaxaLoadProjectAudio"
          ? "audio"
          : (nodeData.name === "WaxaLoadProjectVideo" ? "video" : "image");
      const origOnNodeCreated = nodeType.prototype.onNodeCreated;
      nodeType.prototype.onNodeCreated = function () {
        const ret = origOnNodeCreated ? origOnNodeCreated.apply(this, arguments) : undefined;
        attachLoadProjectAssetHooks(this, { mediaKind });
        return ret;
      };
      return;
    }
    if (!TARGET_NODES.has(nodeData?.name)) return;
    hideInputsInDef(nodeData, HIDDEN_MANAGED_WIDGETS);
    const origOnNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const ret = origOnNodeCreated ? origOnNodeCreated.apply(this, arguments) : undefined;
      try {
        buildPanel(this);
        installPrefixTokenHook(this);
      } catch (err) {
        console.error("[WaxaSaveNodes] onNodeCreated error:", err?.message, err?.stack);
      }
      return ret;
    };
  },
  nodeCreated(node) {
    if (TARGET_NODES.has(node.comfyClass)) {
      try {
        buildPanel(node);
        installPrefixTokenHook(node);
      } catch (err) {
        console.error("[WaxaSaveNodes] nodeCreated error:", err?.message, err?.stack);
      }
    }
  },
});
