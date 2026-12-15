/**
 * PartBox v3.4 前端主控：个人/小队共享硬件池、套装折叠、自托管 PDF.js 手册预览、装配拆机复用、AI 硬件顾问、双工具 MCP 接入
 */

import {
  api,
  clearActAsUserId,
  clearAllTokens,
  getActAsUserId,
  getAuthToken,
  isGuestMode,
  setActAsUserId,
  setGuestToken,
  setUserToken,
  withAuthToken,
} from "./api.js?v=20261215z8";

const el = (id) => document.getElementById(id);

function makeIcon(iconId) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "ui-icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", `#${iconId}`);
  svg.appendChild(use);
  return svg;
}

function setIconText(node, iconId, text) {
  if (!node) return;
  node.replaceChildren(makeIcon(iconId), document.createTextNode(text));
}

const state = {
  view: "inventory",
  scope: "team",   // team | mine
  activeUserId: "usr_me",
  authenticated: false,
  authMode: null,
  currentUser: null,
  realUser: null,
  isAdmin: false,
  switchableMembers: [],
  adminUsers: [],
  selectedGroupId: "",
  users: [],
  groups: [],
  parts: [],
  allPoolParts: [],
  projects: [],
  currentProjectId: null,
  currentProjectDetail: null,
  editingPartId: null,
  editingPart: null,
  manualPart: null,
  activeManualId: null,
  actionPart: null,
  parsedItems: [],
  pendingPartFiles: [],
  pendingManualFiles: [],
  pricingPart: null,
  aiSettings: null,
  editingAiModelId: null,
  lastMcpConfigText: "",
  kitPresets: [],
  selectedKitId: "",
  resolvedKitName: "",
  groupByKit: localStorage.getItem("partbox_group_by_kit") !== "0",
  expandedKits: new Set(),
};

function showToast(msg) {
  const box = el("toast-container");
  const item = document.createElement("div");
  item.className = "toast";
  item.textContent = msg;
  box.appendChild(item);

  if (typeof box.showPopover === "function") {
    try {
      if (box.matches(":popover-open")) box.hidePopover();
      box.showPopover();
    } catch {
      // ignore popover state error
    }
  }
  if (typeof document.ariaNotify === "function") {
    try {
      document.ariaNotify(msg);
    } catch {
      // ignore ariaNotify error
    }
  }

  setTimeout(() => {
    item.remove();
    if (!box.childElementCount && typeof box.hidePopover === "function") {
      try {
        if (box.matches(":popover-open")) box.hidePopover();
      } catch {
        // ignore popover state error
      }
    }
  }, 2800);
}

/**
 * 兼容 HTTP（非安全上下文）与原生 <dialog> Top Layer 的可靠复制工具
 */
async function copyTextToClipboard(text, successMsg = "已复制到剪贴板") {
  const value = String(text ?? "");
  if (!value) {
    showToast("没有可复制的内容");
    return false;
  }

  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(value);
      if (successMsg) showToast(successMsg);
      return true;
    } catch {
      // fallback below
    }
  }

  const host = document.querySelector("dialog[open]") || document.body;
  const ta = document.createElement("textarea");
  ta.value = value;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.top = "-9999px";
  ta.style.left = "-9999px";
  ta.style.opacity = "0";
  host.appendChild(ta);

  let ok = false;
  try {
    ta.focus({ preventScroll: true });
    ta.select();
    ta.setSelectionRange(0, value.length);
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  } finally {
    ta.remove();
  }

  if (ok) {
    if (successMsg) showToast(successMsg);
  } else {
    showToast("浏览器限制了自动复制，请手动选中复制");
  }
  return ok;
}

/**
 * 遵循 Modern Web Guidance：原生 <dialog closedby="any"> 降级兼容 + returnValue 复位
 */
function setupDialogs() {
  for (const dlg of document.querySelectorAll("dialog")) {
    dlg.addEventListener("close", () => {
      dlg.returnValue = "";
    });
  }
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dlg of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dlg.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dlg); });
      dlg.addEventListener("pointerup", (e) => { if (pressedOutside && outside(e, dlg)) dlg.close(); });
    }
  }
}

function makeChip(text, extraClass = "") {
  const span = document.createElement("span");
  span.className = `chip${extraClass ? " " + extraClass : ""}`;
  span.textContent = text;
  return span;
}

function askConfirm({ title, message, confirmText = "确认", tone = "primary" }) {
  const dlg = el("confirm-dialog");
  const okBtn = el("btn-confirm-ok");
  if (!dlg || !okBtn) {
    return Promise.resolve(window.confirm(message || title || "确认执行此操作吗？"));
  }
  el("confirm-title").textContent = title || "确认操作";
  el("confirm-message").textContent = message || "确定要执行此操作吗？";
  okBtn.textContent = confirmText;
  const toneClass = {
    danger: "btn btn-danger",
    emerald: "btn btn-emerald",
    indigo: "btn btn-indigo",
    primary: "btn btn-primary",
  }[tone] || "btn btn-primary";
  okBtn.className = toneClass;

  return new Promise((resolve) => {
    let confirmed = false;
    const onOk = () => {
      confirmed = true;
      dlg.close("ok");
    };
    const onClose = () => {
      okBtn.removeEventListener("click", onOk);
      resolve(confirmed);
    };
    okBtn.addEventListener("click", onOk, { once: true });
    dlg.addEventListener("close", onClose, { once: true });
    dlg.showModal();
  });
}

function switchView(viewName) {
  state.view = viewName;
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  ["inventory", "projects", "advisor", "team", "logs"].forEach((v) => {
    el(`view-${v}`).classList.toggle("hidden", v !== viewName);
  });
  if (viewName === "inventory") refreshInventory();
  else if (viewName === "projects") refreshProjectsView();
  else if (viewName === "advisor") refreshAdvisorBadge();
  else if (viewName === "team") refreshTeamView();
  else if (viewName === "logs") refreshLogsView();
}

function syncSelectOptions() {
  // 分组下拉（编辑物料弹窗）
  const gSel = el("p-group");
  const prevG = gSel.value;
  gSel.replaceChildren();
  const g0 = document.createElement("option");
  g0.value = "";
  g0.textContent = "未分组";
  gSel.appendChild(g0);
  for (const g of state.groups) {
    const opt = document.createElement("option");
    opt.value = g.id;
    opt.textContent = g.name;
    gSel.appendChild(opt);
  }
  gSel.value = prevG;
}

function renderGroupPills() {
  const box = el("group-pills");
  box.replaceChildren();

  const mkPill = (id, label) => {
    const pill = document.createElement("span");
    pill.className = `group-pill${state.selectedGroupId === id ? " active" : ""}`;
    const txt = document.createElement("span");
    txt.textContent = label;
    pill.appendChild(txt);
    pill.addEventListener("click", () => {
      state.selectedGroupId = id;
      state.groupByKit = id === "";
      const cb = el("inv-group-by-kit");
      if (cb) cb.checked = state.groupByKit;
      renderGroupPills();
      refreshPartsTable();
    });
    return pill;
  };

  box.appendChild(mkPill("", "全部"));
  for (const g of state.groups) {
    box.appendChild(mkPill(g.id, `${g.name} (${g.part_count})`));
  }
}

function renderGroupManageList() {
  const box = el("group-manage-list");
  if (!box) return;
  box.replaceChildren();
  if (!state.groups.length) {
    const empty = document.createElement("div");
    empty.className = "subtitle";
    empty.textContent = "暂无自定义分组，请在上方输入名称新建。";
    box.appendChild(empty);
    return;
  }

  let draggedId = null;

  for (const g of state.groups) {
    const row = document.createElement("div");
    row.className = "group-manage-row";
    row.draggable = true;
    row.dataset.groupId = g.id;

    const left = document.createElement("div");
    left.className = "member-actions";
    const handle = document.createElement("span");
    handle.className = "group-drag-handle";
    handle.textContent = "☰";
    handle.title = "拖动调整顺序";
    const nameEl = document.createElement("strong");
    nameEl.textContent = g.name;
    const cnt = makeChip(`${g.part_count} 项`, "chip-loc");
    left.append(handle, nameEl, cnt);

    const btnDel = document.createElement("button");
    btnDel.type = "button";
    btnDel.className = "btn-mini btn-danger-mini";
    btnDel.textContent = "删除";
    btnDel.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      if (!(await askConfirm({
        title: "删除自定义分组",
        message: `确定删除分组「${g.name}」吗？组内硬件不会被删除，仅会变为「未分组」（可按 Ctrl+Z 撤回）。`,
        confirmText: "确认删除",
        tone: "danger",
      }))) return;
      try {
        await api.deleteGroup(g.id);
        if (state.selectedGroupId === g.id) {
          state.selectedGroupId = "";
          state.groupByKit = true;
          const cb = el("inv-group-by-kit");
          if (cb) cb.checked = true;
        }
        showToast(`已删除分组「${g.name}」`);
        await refreshInventory();
        renderGroupManageList();
      } catch (err) {
        showToast(err.message);
      }
    });

    row.addEventListener("dragstart", (ev) => {
      draggedId = g.id;
      row.classList.add("is-dragging");
      if (ev.dataTransfer) {
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", g.id);
      }
    });
    row.addEventListener("dragend", () => {
      row.classList.remove("is-dragging");
      box.querySelectorAll(".group-manage-row").forEach((r) => r.classList.remove("drag-over"));
      draggedId = null;
    });
    row.addEventListener("dragover", (ev) => {
      ev.preventDefault();
      if (draggedId && draggedId !== g.id) {
        row.classList.add("drag-over");
      }
    });
    row.addEventListener("dragleave", () => {
      row.classList.remove("drag-over");
    });
    row.addEventListener("drop", async (ev) => {
      ev.preventDefault();
      row.classList.remove("drag-over");
      const fromId = draggedId || ev.dataTransfer?.getData("text/plain");
      if (!fromId || fromId === g.id) return;
      const fromIdx = state.groups.findIndex((x) => x.id === fromId);
      const toIdx = state.groups.findIndex((x) => x.id === g.id);
      if (fromIdx < 0 || toIdx < 0) return;
      const [moved] = state.groups.splice(fromIdx, 1);
      state.groups.splice(toIdx, 0, moved);
      renderGroupManageList();
      renderGroupPills();
      syncSelectOptions();
      try {
        await api.reorderGroups(state.groups.map((x) => x.id));
        showToast("已更新分组顺序");
      } catch (err) {
        showToast(err.message);
        await refreshInventory();
        renderGroupManageList();
      }
    });

    row.append(left, btnDel);
    box.appendChild(row);
  }
}

async function refreshDashboardKPI() {
  const [mine, team] = await Promise.all([
    api.getDashboard(state.activeUserId, "mine"),
    api.getDashboard(state.activeUserId, "team"),
  ]);
  const strip = el("kpi-strip");
  strip.replaceChildren();

  const cards = [
    {
      icon: "ic-box",
      label: "硬件资产总览",
      highlight: true,
      rows: [
        { tag: "自己", val: `${mine.total_skus} 种 · ${mine.total_items} 件（空闲 ${mine.available_items}）` },
        { tag: "团队", val: `${team.total_skus} 种 · ${team.total_items} 件（空闲 ${team.available_items}）`, isTeam: true },
      ],
      sub: `共 ${team.group_count} 个自定义分组 · 队友共享 ${team.shared_team_skus} 种`,
    },
    {
      icon: "ic-wrench",
      label: "项目装配占用",
      rows: [
        { tag: "自己", val: `${mine.in_use_items} 件占用` },
        { tag: "团队", val: `${team.in_use_items} 件占用`, isTeam: true },
      ],
      sub: `进行中项目 ${team.active_projects_count} 个（拆机即释放）`,
    },
    {
      icon: "ic-wallet",
      label: "资产池估算总值",
      rows: [
        { tag: "自己", val: `¥${Number(mine.total_value || 0).toFixed(2)}` },
        { tag: "团队", val: `¥${Number(team.total_value || 0).toFixed(2)}`, isTeam: true },
      ],
      sub: "按实付 / 参考价汇总",
    },
  ];

  for (const c of cards) {
    const div = document.createElement("div");
    div.className = `kpi-card${c.highlight ? " highlight" : ""}`;
    const l = document.createElement("div");
    l.className = "kpi-label";
    setIconText(l, c.icon, c.label);

    const rowsBox = document.createElement("div");
    rowsBox.className = "kpi-split-rows";
    for (const r of c.rows) {
      const row = document.createElement("div");
      row.className = `kpi-split-row${r.isTeam ? " is-team" : ""}`;
      const tag = document.createElement("span");
      tag.className = "kpi-split-tag";
      tag.textContent = r.tag;
      const val = document.createElement("span");
      val.className = "kpi-split-val";
      val.textContent = r.val;
      row.append(tag, val);
      rowsBox.appendChild(row);
    }

    const s = document.createElement("div");
    s.className = "kpi-sub";
    s.style.marginTop = "8px";
    s.textContent = c.sub;
    div.append(l, rowsBox, s);
    strip.appendChild(div);
  }
}

function buildPartRow(p, isKitChild = false) {
  const tr = document.createElement("tr");
  if (isKitChild) tr.className = "kit-child-row";

  // 1. 名称 / 型号 / 立创编号
  const tdName = document.createElement("td");
  const mainTitle = document.createElement("div");
  mainTitle.className = "part-name-main";
  mainTitle.textContent = p.name;
  tdName.appendChild(mainTitle);

  const subRow = document.createElement("div");
  subRow.className = "tag-row";
  if (p.model) subRow.appendChild(makeChip(p.model));
  if (p.lcsc_code) {
    const a = document.createElement("a");
    a.className = "chip chip-indigo";
    a.href = `https://so.szlcsc.com/global.html?k=${encodeURIComponent(p.lcsc_code)}`;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = `立创 ${p.lcsc_code} ↗`;
    subRow.appendChild(a);
  }
  if (!isKitChild && p.kit_name) {
    subRow.appendChild(makeChip(p.kit_name, "chip-loc"));
  }
  if (subRow.childNodes.length) tdName.appendChild(subRow);

  // 2. 自定义分组
  const tdGrp = document.createElement("td");
  tdGrp.appendChild(makeChip(p.group_name || "未分组"));

  // 3. 物主
  const tdOwner = document.createElement("td");
  const isMine = p.owner_id === state.activeUserId;
  const ownerLabel = isMine ? `我 (${p.owner_name || "当前视角"})` : (p.owner_name || "队友");
  tdOwner.appendChild(makeChip(ownerLabel, isMine ? "chip-loc" : "chip-ok"));

  // 4. 空闲 / 总数（无低库存预警，展示项目占用）
  const tdAvail = document.createElement("td");
  const availLine = document.createElement("div");
  availLine.style.fontWeight = "700";
  availLine.textContent = `空闲 ${p.available_qty} / 共 ${p.quantity}`;
  tdAvail.appendChild(availLine);
  if (p.active_projects && p.active_projects.length) {
    const occ = document.createElement("div");
    occ.className = "tag-row";
    occ.appendChild(makeChip(`占用: ${p.active_projects.join("、")}`, "chip-warn"));
    tdAvail.appendChild(occ);
  } else if (p.available_qty > 0) {
    const ok = document.createElement("div");
    ok.className = "tag-row";
    ok.appendChild(makeChip("可随时复用", "chip-ok"));
    tdAvail.appendChild(ok);
  }

  // 6. 价格（套装子件不单独显示单价，总价在套装折叠行汇总；散件直接显示实付/参考价）
  const tdPrice = document.createElement("td");
  if (isKitChild) {
    tdPrice.appendChild(makeChip("含于套装", "chip-loc"));
  } else {
    const prText = document.createElement("div");
    prText.style.fontWeight = "600";
    prText.textContent = `¥${p.unit_price.toFixed(2)}`;
    tdPrice.appendChild(prText);
  }

  // 7. 资料手册（本地上传 PDF/引脚图 + 在线链接 + 简短要点）
  const tdPin = document.createElement("td");
  tdPin.className = "pinout-cell";
  const manRow = document.createElement("div");
  manRow.className = "tag-row";
  manRow.style.marginTop = "0";

  const isOwner = p.owner_id === state.activeUserId;
  if (p.manual_count > 0 || isOwner) {
    const btnMan = document.createElement("button");
    btnMan.type = "button";
    btnMan.className = p.manual_count > 0 ? "btn-mini chip-indigo" : "btn-mini";
    setIconText(btnMan, p.manual_count > 0 ? "ic-book" : "ic-upload", p.manual_count > 0 ? `手册 (${p.manual_count})` : "上传手册");
    btnMan.addEventListener("click", () => openManualDialog(p));
    manRow.appendChild(btnMan);
  } else {
    manRow.appendChild(makeChip("暂无手册"));
  }
  tdPin.appendChild(manRow);

  // 8. 操作（仅物主本人可编辑，删除与调整数量收拢在编辑弹窗内；队友只读）
  const tdAct = document.createElement("td");
  tdAct.className = "col-actions";
  const grp = document.createElement("div");
  grp.className = "action-group";

  if (isOwner) {
    const btnEdit = document.createElement("button");
    btnEdit.type = "button";
    btnEdit.className = "btn-mini";
    btnEdit.textContent = "编辑";
    btnEdit.addEventListener("click", () => openPartDialog(p));
    grp.appendChild(btnEdit);
  } else {
    grp.appendChild(makeChip("队友只读", "chip-loc"));
  }
  tdAct.appendChild(grp);

  tr.append(tdName, tdGrp, tdOwner, tdAvail, tdPrice, tdPin, tdAct);
  return tr;
}

function renderPartsTableRows() {
  const parts = state.parts || [];
  const tbody = el("parts-tbody");
  tbody.replaceChildren();
  el("parts-empty").classList.toggle("hidden", parts.length > 0);
  if (!parts.length) return;

  const hasAnyKit = parts.some((p) => Boolean((p.kit_name || "").trim()));
  if (!state.groupByKit || !hasAnyKit) {
    for (const p of parts) {
      tbody.appendChild(buildPartRow(p, false));
    }
    return;
  }

  const standalone = [];
  const kitMap = new Map();
  for (const p of parts) {
    const kn = (p.kit_name || "").trim();
    if (!kn) {
      standalone.push(p);
    } else {
      const kitKey = `${kn}__${p.owner_id || ""}`;
      if (!kitMap.has(kitKey)) {
        kitMap.set(kitKey, {
          key: kitKey,
          kitName: kn,
          ownerId: p.owner_id || "",
          ownerName: p.owner_name || "队友",
          parts: [],
        });
      }
      kitMap.get(kitKey).parts.push(p);
    }
  }

  for (const p of standalone) {
    tbody.appendChild(buildPartRow(p, false));
  }

  const searching = Boolean(el("inv-search").value.trim());
  for (const group of kitMap.values()) {
    const { key: kitKey, kitName, ownerId, ownerName, parts: kitParts } = group;
    const isExpanded = searching || state.expandedKits.has(kitKey);
    const totalQty = kitParts.reduce((acc, p) => acc + (Number(p.quantity) || 0), 0);
    const availQty = kitParts.reduce((acc, p) => acc + (Number(p.available_qty) || 0), 0);
    const totalVal = kitParts.reduce((acc, p) => acc + (Number(p.quantity) || 0) * (Number(p.unit_price) || 0), 0);
    const manualSum = kitParts.reduce((acc, p) => acc + (Number(p.manual_count) || 0), 0);
    const isMine = ownerId === state.activeUserId;

    const headerTr = document.createElement("tr");
    headerTr.className = "kit-group-row";

    // 1. 套装名称
    const tdName = document.createElement("td");
    const nameWrap = document.createElement("div");
    nameWrap.className = "kit-group-left";
    const chev = document.createElement("span");
    chev.className = "kit-chevron";
    chev.textContent = isExpanded ? "▼" : "▶";
    const title = document.createElement("strong");
    title.textContent = kitName;
    nameWrap.append(chev, title, makeChip(`${kitParts.length} 种`, "chip-indigo"));
    tdName.appendChild(nameWrap);

    // 2. 分组列
    const tdGrp = document.createElement("td");
    tdGrp.appendChild(makeChip("套装汇总", "chip-indigo"));

    // 3. 物主列
    const tdOwner = document.createElement("td");
    const ownerLabel = isMine ? `我 (${ownerName || "当前视角"})` : (ownerName || "队友");
    tdOwner.appendChild(makeChip(ownerLabel, isMine ? "chip-loc" : "chip-ok"));

    // 4. 空闲 / 总数列
    const tdAvail = document.createElement("td");
    const availLine = document.createElement("div");
    availLine.style.fontWeight = "700";
    availLine.textContent = `空闲 ${availQty} / 共 ${totalQty}`;
    tdAvail.appendChild(availLine);
    const availSub = document.createElement("div");
    availSub.className = "tag-row";
    availSub.appendChild(makeChip(availQty > 0 ? "可随时复用" : "全部占用中", availQty > 0 ? "chip-ok" : "chip-warn"));
    tdAvail.appendChild(availSub);

    // 5. 套装总价列（仅展示总价，修改统一在右侧「编辑」弹窗中完成）
    const tdPrice = document.createElement("td");
    const priceVal = document.createElement("div");
    priceVal.style.fontWeight = "700";
    priceVal.textContent = `总价 ¥${totalVal.toFixed(2)}`;
    tdPrice.appendChild(priceVal);

    // 6. 硬件手册列
    const tdMan = document.createElement("td");
    if (manualSum > 0) {
      const chip = makeChip("", "chip-indigo");
      chip.style.display = "inline-flex";
      chip.style.alignItems = "center";
      chip.style.gap = "4px";
      setIconText(chip, "ic-book", `${manualSum} 份手册`);
      tdMan.appendChild(chip);
    } else {
      tdMan.appendChild(makeChip("暂无手册", "chip-loc"));
    }

    // 7. 操作列（与单件行保持一致：仅物主显示「编辑」，点击行本身即可展开/收起）
    const tdAct = document.createElement("td");
    tdAct.className = "col-actions";
    const actGrp = document.createElement("div");
    actGrp.className = "action-group";

    if (isMine) {
      const btnEditKit = document.createElement("button");
      btnEditKit.type = "button";
      btnEditKit.className = "btn-mini";
      btnEditKit.textContent = "编辑";
      btnEditKit.addEventListener("click", (ev) => {
        ev.stopPropagation();
        state.editingKit = { key: kitKey, kitName, partCount: kitParts.length, totalQty, totalVal };
        el("kit-edit-dlg-desc").textContent = `包含 ${kitParts.length} 种硬件（共 ${totalQty} 件）；修改总价将按比例分摊到套装内各硬件。`;
        el("kit-edit-name-input").value = kitName;
        el("kit-edit-price-input").value = totalVal.toFixed(2);
        el("kit-edit-dialog").showModal();
      });
      actGrp.appendChild(btnEditKit);
    } else {
      actGrp.appendChild(makeChip("队友只读", "chip-loc"));
    }
    tdAct.appendChild(actGrp);

    headerTr.append(tdName, tdGrp, tdOwner, tdAvail, tdPrice, tdMan, tdAct);
    headerTr.addEventListener("click", () => {
      if (state.expandedKits.has(kitKey)) state.expandedKits.delete(kitKey);
      else state.expandedKits.add(kitKey);
      renderPartsTableRows();
    });

    tbody.appendChild(headerTr);
    if (isExpanded) {
      for (const p of kitParts) {
        tbody.appendChild(buildPartRow(p, true));
      }
    }
  }
}

async function refreshPartsTable() {
  const parts = await api.listParts({
    q: el("inv-search").value.trim(),
    group_id: state.selectedGroupId,
    user_id: state.activeUserId,
    scope: state.scope,
    only_available: el("inv-avail-only").checked,
  });
  state.parts = parts;
  renderPartsTableRows();
}

async function refreshInventory() {
  const [groups, pool] = await Promise.all([
    api.listGroups(),
    api.listParts({ user_id: state.activeUserId, scope: "team" }),
  ]);
  state.groups = groups;
  state.allPoolParts = pool;
  syncSelectOptions();
  renderGroupPills();
  await Promise.all([refreshDashboardKPI(), refreshPartsTable(), refreshUndoState()]);
}

async function refreshUndoState() {
  const btn = el("btn-undo");
  if (!btn) return;
  try {
    const s = await api.getUndoStatus();
    btn.disabled = !s.can_undo;
    btn.textContent = s.can_undo ? `↩ 撤回 (${s.undo_count})` : "↩ 撤回";
    btn.title = s.can_undo ? `撤回：${s.next_label} (Ctrl+Z)` : "暂无可撤回的操作 (Ctrl+Z)";
  } catch {
    // ignore background undo status error
  }
}

async function performUndo() {
  const btn = el("btn-undo");
  if (btn) btn.disabled = true;
  try {
    const res = await api.undo();
    if (state.view === "inventory") await refreshInventory();
    else if (state.view === "projects") await refreshProjectsView();
    else if (state.view === "team") await refreshTeamView();
    else if (state.view === "logs") await refreshLogsView();
    else await refreshUndoState();

    if (el("manual-dialog")?.open && state.manualPart) {
      await reloadManualList();
    }
    showToast(`已撤回：${res.undone_label}`);
  } catch (err) {
    showToast(err.message);
    await refreshUndoState();
  }
}

// ---------- 项目装配与一键拆机 ----------

async function refreshProjectsView() {
  state.projects = await api.listProjects();
  state.allPoolParts = await api.listParts({ user_id: state.activeUserId, scope: "team" });

  const ul = el("project-list");
  ul.replaceChildren();
  const statusMap = { planning: "备料中", active: "装配调试中", disassembled: "已拆机归库" };

  for (const prj of state.projects) {
    const li = document.createElement("li");
    li.className = `project-item${state.currentProjectId === prj.id ? " active" : ""}`;
    const title = document.createElement("div");
    title.className = "project-item-title";
    title.textContent = prj.name;

    const meta = document.createElement("div");
    meta.className = "project-item-meta";
    const left = document.createElement("span");
    left.textContent = `${statusMap[prj.status] || prj.status} · ${prj.bom_count}项`;
    const right = document.createElement("span");
    right.textContent = prj.shortage_count > 0 ? `缺${prj.shortage_count}项` : "全齐";
    right.style.color = prj.shortage_count > 0 ? "var(--rose)" : "var(--emerald)";
    meta.append(left, right);
    li.append(title, meta);
    li.addEventListener("click", () => loadProjectDetail(prj.id));
    ul.appendChild(li);
  }

  if (!state.projects.length) {
    state.currentProjectId = null;
    el("project-empty").classList.remove("hidden");
    el("project-content").classList.add("hidden");
    return;
  }
  const targetId = state.projects.some((p) => p.id === state.currentProjectId) ? state.currentProjectId : state.projects[0].id;
  await loadProjectDetail(targetId);
  await refreshUndoState();
}

async function loadProjectDetail(projectId) {
  state.currentProjectId = projectId;
  document.querySelectorAll(".project-item").forEach((li, idx) => {
    li.classList.toggle("active", state.projects[idx]?.id === projectId);
  });

  const detail = await api.getProjectDetail(projectId);
  state.currentProjectDetail = detail;
  el("project-empty").classList.add("hidden");
  el("project-content").classList.remove("hidden");

  el("proj-title").textContent = detail.project.name;
  el("proj-desc").textContent = detail.project.description || "暂无项目说明";
  const stText = { planning: "规划备料中", active: "装配调试中（占用硬件）", disassembled: "已完结拆机（硬件已归库）" };
  el("proj-status-badge").textContent = stText[detail.project.status] || detail.project.status;

  const s = detail.summary;
  const strip = el("bom-summary-strip");
  strip.replaceChildren();
  const cards = [
    { label: "BOM 需求种数", value: `${s.total_required_types} 种`, sub: `已装配占用 ${s.assembled_types} 种` },
    { label: "空闲可复用", value: `${s.reusable_types} 种`, sub: "可直接一键装配" },
    { label: "缺口 / 未入库", value: `${s.shortage_types} 种`, sub: s.shortage_types > 0 ? "需补购或先拆旧项目" : "全部硬件齐备", alert: s.shortage_types > 0 },
    { label: "缺口立创预估", value: `¥${s.estimated_restock_cost.toFixed(2)}`, sub: "仅计算未满足部分" },
  ];
  for (const c of cards) {
    const div = document.createElement("div");
    div.className = `kpi-card${c.alert ? " alert" : ""}`;
    const l = document.createElement("div"); l.className = "kpi-label"; l.textContent = c.label;
    const v = document.createElement("div"); v.className = "kpi-value"; v.textContent = c.value;
    const sub = document.createElement("div"); sub.className = "kpi-sub"; sub.textContent = c.sub;
    div.append(l, v, sub);
    strip.appendChild(div);
  }

  const tbody = el("bom-tbody");
  tbody.replaceChildren();
  el("bom-empty").classList.toggle("hidden", detail.items.length > 0);
  const badgeMap = {
    assembled: ["已装配占用", "chip-ok"],
    reusable: ["空闲可复用", "chip-loc"],
    shortage: ["空闲不足", "chip-warn"],
    missing: ["未入库", "chip-danger"],
  };

  for (const it of detail.items) {
    const tr = document.createElement("tr");

    const tdName = document.createElement("td");
    const nMain = document.createElement("div");
    nMain.className = "part-name-main";
    nMain.textContent = it.part_name;
    tdName.appendChild(nMain);
    const sub = document.createElement("div");
    sub.className = "tag-row";
    if (it.model_spec) sub.appendChild(makeChip(it.model_spec));
    if (it.lcsc_code) {
      const a = document.createElement("a");
      a.className = "chip chip-indigo";
      a.href = `https://so.szlcsc.com/global.html?k=${encodeURIComponent(it.lcsc_code)}`;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = `${it.lcsc_code} ↗`;
      sub.appendChild(a);
    }
    if (sub.childNodes.length) tdName.appendChild(sub);

    const tdSt = document.createElement("td");
    const [bText, bCls] = badgeMap[it.status] || ["未知", ""];
    tdSt.appendChild(makeChip(bText, bCls));

    const tdOwner = document.createElement("td");
    if (it.owner_name) {
      tdOwner.appendChild(makeChip(it.owner_name, "chip-loc"));
    } else {
      tdOwner.textContent = "—";
    }

    const tdReq = document.createElement("td");
    tdReq.textContent = `需 ${it.required_qty} / 已装 ${it.allocated_qty}`;

    const tdAvail = document.createElement("td");
    tdAvail.textContent = it.part_id ? `闲 ${it.available_qty} / 共 ${it.total_stock_qty}` : "未建档";

    const tdShort = document.createElement("td");
    if (it.shortage_qty > 0) {
      tdShort.appendChild(makeChip(`缺 ${it.shortage_qty} (¥${it.shortage_cost.toFixed(2)})`, "chip-danger"));
    } else {
      tdShort.textContent = "无需购买";
    }

    const tdNote = document.createElement("td");
    tdNote.className = "pinout-cell";
    tdNote.textContent = it.note || "—";

    const tdAct = document.createElement("td");
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-mini";
    delBtn.textContent = "移除";
    delBtn.addEventListener("click", async () => {
      if (!(await askConfirm({
        title: "移除 BOM 物料",
        message: `确定从当前项目 BOM 中移除「${it.part_name}」吗？`,
        confirmText: "确认移除",
        tone: "danger",
      }))) return;
      await api.deleteBomItem(it.id);
      await refreshProjectsView();
    });
    tdAct.appendChild(delBtn);

    tr.append(tdName, tdSt, tdOwner, tdReq, tdAvail, tdShort, tdNote, tdAct);
    tbody.appendChild(tr);
  }
}

// ---------- AI 硬件复用审查 & 灵感顾问 ----------

async function refreshAdvisorBadge() {
  const s = await api.getSettings();
  const badge = el("adv-engine-badge");
  if (s.ai_mode !== "offline" && s.has_api_key) {
    badge.textContent = `在线大模型就绪 · ${s.model}`;
    badge.className = "chip chip-ok";
  } else {
    badge.textContent = "本地硬件智能匹配引擎（零配置就绪）";
    badge.className = "chip chip-loc";
  }
}

function renderReviewResult(res) {
  const box = el("adv-review-result");
  box.replaceChildren();
  box.classList.remove("hidden");

  const card = document.createElement("div");
  card.className = "card-panel";

  const head = document.createElement("div");
  head.className = "section-header-row";
  const hTitle = document.createElement("h2");
  hTitle.textContent = `审查结果：${res.suggested_project_name}（${res.provider}）`;
  const btnAdopt = document.createElement("button");
  btnAdopt.type = "button";
  btnAdopt.className = "btn btn-emerald";
  setIconText(btnAdopt, "ic-rocket", "一键生成项目 BOM");
  btnAdopt.addEventListener("click", async () => {
    const items = [
      ...res.reusable_parts.map((r) => ({
        part_id: r.part_id,
        part_name: r.part_name,
        model_spec: r.model || "",
        lcsc_code: r.lcsc_code || "",
        required_qty: r.required_qty || 1,
        estimated_price: r.unit_price || 0,
        note: `${r.role || "复用"} (${r.reuse_status})`,
      })),
      ...res.missing_parts.map((m) => ({
        part_id: null,
        part_name: m.part_name,
        model_spec: m.model_spec || "",
        lcsc_code: m.lcsc_code || "",
        required_qty: m.required_qty || 1,
        estimated_price: m.estimated_price || 0,
        note: m.reason || "待补采购",
      })),
    ];
    const created = await api.adoptProject({
      name: res.suggested_project_name,
      description: res.summary,
      owner_id: state.activeUserId,
      log_id: res.log_id,
      items,
    });
    state.currentProjectId = created.project_id;
    showToast(`已生成项目「${created.name}」`);
    switchView("projects");
  });
  head.append(hTitle, btnAdopt);

  const summary = document.createElement("p");
  summary.className = "subtitle";
  summary.textContent = res.summary;
  card.append(head, summary);

  if (res.warnings && res.warnings.length) {
    for (const w of res.warnings) {
      const warnDiv = document.createElement("div");
      warnDiv.className = "chip chip-warn";
      warnDiv.style.display = "block";
      warnDiv.style.marginTop = "8px";
      warnDiv.textContent = `注意：${w}`;
      card.appendChild(warnDiv);
    }
  }

  // 可复用器件表
  const hReuse = document.createElement("h3");
  hReuse.className = "sub-heading";
  hReuse.textContent = `可直接复用或拆机复用的现有硬件 (${res.reusable_parts.length})`;
  card.appendChild(hReuse);
  const ulReuse = document.createElement("ul");
  ulReuse.className = "simple-list";
  for (const r of res.reusable_parts) {
    const li = document.createElement("li");
    const top = document.createElement("div");
    top.style.display = "flex";
    top.style.justifyContent = "space-between";
    const left = document.createElement("strong");
    left.textContent = `${r.part_name} (${r.model || "-"})`;
    const right = makeChip(r.reuse_status, r.available_qty > 0 ? "chip-ok" : "chip-warn");
    top.append(left, right);
    const meta = document.createElement("div");
    meta.className = "subtitle";
    meta.textContent = `职责: ${r.role} · 物主: ${r.owner_name} · 空闲 ${r.available_qty}`;
    li.append(top, meta);
    ulReuse.appendChild(li);
  }
  card.appendChild(ulReuse);

  // 缺少硬件表
  const hMiss = document.createElement("h3");
  hMiss.className = "sub-heading";
  hMiss.textContent = `需要补充购买的硬件 (${res.missing_parts.length}) · 预估 ¥${res.estimated_missing_cost.toFixed(2)}`;
  card.appendChild(hMiss);
  if (!res.missing_parts.length) {
    const ok = document.createElement("p");
    ok.className = "subtitle";
    ok.textContent = "现有硬件已完全覆盖全部需求，无需额外采购！";
    card.appendChild(ok);
  } else {
    const ulMiss = document.createElement("ul");
    ulMiss.className = "simple-list";
    for (const m of res.missing_parts) {
      const li = document.createElement("li");
      const top = document.createElement("div");
      top.style.display = "flex";
      top.style.justifyContent = "space-between";
      const left = document.createElement("strong");
      left.textContent = `${m.part_name} × ${m.required_qty}（参考 ¥${Number(m.estimated_price).toFixed(2)}/件）`;
      const link = document.createElement("a");
      link.className = "chip chip-indigo";
      link.href = m.lcsc_url || `https://so.szlcsc.com/global.html?k=${encodeURIComponent(m.model_spec || m.part_name)}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = m.lcsc_code ? `立创 ${m.lcsc_code} ↗` : "去立创搜价 ↗";
      top.append(left, link);
      const reason = document.createElement("div");
      reason.className = "subtitle";
      reason.textContent = m.reason;
      li.append(top, reason);
      ulMiss.appendChild(li);
    }
    card.appendChild(ulMiss);
  }

  box.appendChild(card);
}

function renderInspireResults(res) {
  const box = el("adv-inspire-result");
  box.replaceChildren();
  for (const idea of res.ideas || []) {
    const card = document.createElement("div");
    card.className = "idea-card";

    const tagRow = document.createElement("div");
    tagRow.className = "tag-row";
    tagRow.appendChild(makeChip(idea.difficulty || "推荐", "chip-loc"));
    tagRow.appendChild(makeChip(idea.extra_cost === 0 ? "¥0 零新增成本" : `预计补料 ¥${Number(idea.extra_cost).toFixed(2)}`, idea.extra_cost === 0 ? "chip-ok" : "chip-warn"));

    const title = document.createElement("h3");
    title.textContent = idea.title;
    const pitch = document.createElement("p");
    pitch.className = "subtitle";
    pitch.textContent = idea.pitch;

    const reuseTitle = document.createElement("div");
    reuseTitle.style.fontSize = "12px";
    reuseTitle.style.fontWeight = "600";
    reuseTitle.textContent = `复用硬件 (${(idea.reused_parts || []).length} 种)：`;
    const reuseTags = document.createElement("div");
    reuseTags.className = "tag-row";
    for (const rp of idea.reused_parts || []) {
      reuseTags.appendChild(makeChip(`${rp.part_name} (${rp.owner_name})`));
    }

    const missTitle = document.createElement("div");
    missTitle.style.fontSize = "12px";
    missTitle.style.fontWeight = "600";
    missTitle.textContent = (idea.missing_parts || []).length
      ? `需补硬件：${idea.missing_parts.map((m) => `${m.part_name}(¥${m.estimated_price})`).join("、")}`
      : "需补硬件：无（直接利用现有空闲硬件）";

    const btnAdopt = document.createElement("button");
    btnAdopt.type = "button";
    btnAdopt.className = "btn btn-primary";
    btnAdopt.style.marginTop = "auto";
    setIconText(btnAdopt, "ic-rocket", "采纳此灵感并创建项目 BOM");
    btnAdopt.addEventListener("click", async () => {
      const items = [
        ...(idea.reused_parts || []).map((r) => ({
          part_id: r.part_id,
          part_name: r.part_name,
          model_spec: r.model || "",
          required_qty: 1,
          estimated_price: r.unit_price || 0,
          note: "现有硬件复用",
        })),
        ...(idea.missing_parts || []).map((m) => ({
          part_id: null,
          part_name: m.part_name,
          model_spec: m.model_spec || "",
          lcsc_code: m.lcsc_code || "",
          required_qty: m.required_qty || 1,
          estimated_price: m.estimated_price || 0,
          note: m.reason || "待采购",
        })),
      ];
      const created = await api.adoptProject({
        name: idea.title,
        description: idea.pitch,
        owner_id: state.activeUserId,
        log_id: res.log_id,
        items,
      });
      state.currentProjectId = created.project_id;
      showToast(`已立项「${created.name}」`);
      switchView("projects");
    });

    card.append(tagRow, title, pitch, reuseTitle, reuseTags, missTitle, btnAdopt);
    box.appendChild(card);
  }
}

// ---------- 三人电赛小队视图 ----------

async function refreshTeamView() {
  const net = await api.getUserNetwork(state.activeUserId);
  if (state.isAdmin) {
    await refreshAdminSwitchableMembers();
  }

  const tBox = el("teams-container");
  tBox.replaceChildren();
  if (!net.teams.length) {
    const emptyTeam = document.createElement("div");
    emptyTeam.className = "subtitle";
    emptyTeam.style.marginTop = "12px";
    emptyTeam.textContent = "你当前暂未加入任何小队，可输入邀请码加入或点击右上角「+ 创建新小队」。";
    tBox.appendChild(emptyTeam);
  }
  for (const t of net.teams) {
    const isLeader = t.my_role === "leader";
    const div = document.createElement("div");
    div.className = "team-box";

    const head = document.createElement("div");
    head.className = "section-header-row";
    const tName = document.createElement("strong");
    tName.textContent = `${t.name}（${t.members.length} 人）`;

    const headActions = document.createElement("div");
    headActions.className = "team-head-actions";

    const inv = document.createElement("button");
    inv.type = "button";
    inv.className = "btn-mini chip-indigo";
    inv.title = "点击复制小队邀请码";
    inv.replaceChildren(document.createTextNode(`邀请码: ${t.invite_code}`), makeIcon("ic-copy"));
    inv.addEventListener("click", () => {
      copyTextToClipboard(t.invite_code, `已复制小队邀请码 ${t.invite_code}`);
    });
    headActions.appendChild(inv);

    const btnLeave = document.createElement("button");
    btnLeave.type = "button";
    btnLeave.className = "btn-mini";
    btnLeave.textContent = "退出小队";
    btnLeave.addEventListener("click", async () => {
      const leaveMsg = t.members.length <= 1
        ? `你是「${t.name}」最后一位成员，退出后小队将自动解散，确定退出吗？`
        : (isLeader
          ? `你是「${t.name}」队长，退出后队长权限将自动顺延给下一位队友，确定退出吗？`
          : `确定退出小队「${t.name}」吗？退出后你的共享硬件将不再出现在该小队池中。`);
      if (!(await askConfirm({
        title: "退出小队",
        message: leaveMsg,
        confirmText: "确认退出",
        tone: "danger",
      }))) return;
      try {
        const res = await api.removeTeamMember(t.id, state.activeUserId, state.activeUserId);
        showToast(res.message);
        await refreshTeamView();
      } catch (err) {
        showToast(err.message);
      }
    });
    headActions.appendChild(btnLeave);

    if (isLeader) {
      const btnEditTeam = document.createElement("button");
      btnEditTeam.type = "button";
      btnEditTeam.className = "btn-mini";
      btnEditTeam.textContent = "编辑";
      btnEditTeam.addEventListener("click", () => {
        state.editingTeamId = t.id;
        el("team-dlg-title").textContent = "编辑小队信息";
        el("team-name-input").value = t.name || "";
        el("team-desc-input").value = t.description || "";
        el("btn-confirm-team").textContent = "保存修改";
        el("team-dialog").showModal();
      });
      headActions.appendChild(btnEditTeam);

      const btnDisband = document.createElement("button");
      btnDisband.type = "button";
      btnDisband.className = "btn-mini chip-danger";
      btnDisband.textContent = "解散小队";
      btnDisband.addEventListener("click", async () => {
        if (!(await askConfirm({
          title: "解散小队",
          message: `确定解散小队「${t.name}」吗？所有成员都会被移出且无法恢复。`,
          confirmText: "确认解散",
          tone: "danger",
        }))) return;
        try {
          await api.disbandTeam(t.id, state.activeUserId);
          showToast(`已解散小队「${t.name}」`);
          await refreshTeamView();
        } catch (err) {
          showToast(err.message);
        }
      });
      headActions.appendChild(btnDisband);
    }

    head.append(tName, headActions);

    const desc = document.createElement("div");
    desc.className = "subtitle";
    desc.textContent = t.description;

    const ul = document.createElement("ul");
    ul.className = "simple-list";
    ul.style.marginTop = "8px";
    for (const m of t.members) {
      const li = document.createElement("li");
      const r = document.createElement("div");
      r.className = "member-row";

      const ml = document.createElement("div");
      ml.style.display = "flex";
      ml.style.alignItems = "center";
      ml.style.gap = "6px";
      const roleBadge = m.team_role === "leader"
        ? (() => {
            const c = makeChip("", "chip-indigo");
            c.style.display = "inline-flex";
            c.style.alignItems = "center";
            c.style.gap = "4px";
            setIconText(c, "ic-crown", "队长");
            return c;
          })()
        : makeChip("成员");
      const isMe = m.id === state.activeUserId;
      const nameSpan = document.createElement("span");
      nameSpan.textContent = `${m.name} · ${m.role_tag}`;
      if (isMe) {
        nameSpan.style.color = "#2563eb";
        nameSpan.style.fontWeight = "600";
        const meTag = document.createElement("span");
        meTag.style.color = "#2563eb";
        meTag.style.fontWeight = "700";
        meTag.textContent = "（我）";
        nameSpan.appendChild(meTag);
      }
      ml.append(roleBadge, nameSpan);

      const mrGroup = document.createElement("div");
      mrGroup.className = "member-actions";
      mrGroup.appendChild(makeChip(`贡献 ${m.shared_parts_count} 种 / ${m.shared_qty} 件`, "chip-loc"));

      if (isLeader && m.id !== state.activeUserId) {
        const btnTransfer = document.createElement("button");
        btnTransfer.type = "button";
        btnTransfer.className = "btn-mini";
        btnTransfer.textContent = "设队长";
        btnTransfer.addEventListener("click", async () => {
          if (!(await askConfirm({
            title: "转让队长权限",
            message: `确定将「${t.name}」的队长权限转让给「${m.name}」吗？转让后你将变为普通成员。`,
            confirmText: "确认转让",
            tone: "primary",
          }))) return;
          try {
            const res = await api.transferTeamLeader(t.id, state.activeUserId, m.id);
            showToast(res.message);
            await refreshTeamView();
          } catch (err) {
            showToast(err.message);
          }
        });

        const btnKick = document.createElement("button");
        btnKick.type = "button";
        btnKick.className = "btn-mini chip-danger";
        btnKick.textContent = "踢出";
        btnKick.addEventListener("click", async () => {
          if (!(await askConfirm({
            title: "踢出队友",
            message: `确定将「${m.name}」移出小队「${t.name}」吗？`,
            confirmText: "确认踢出",
            tone: "danger",
          }))) return;
          try {
            const res = await api.removeTeamMember(t.id, m.id, state.activeUserId);
            showToast(res.message);
            await refreshTeamView();
          } catch (err) {
            showToast(err.message);
          }
        });
        mrGroup.append(btnTransfer, btnKick);
      }

      r.append(ml, mrGroup);
      li.appendChild(r);
      ul.appendChild(li);
    }

    div.append(head, desc, ul);
    tBox.appendChild(div);
  }

  const lanBox = el("lan-box");
  lanBox.replaceChildren();
  const siteUrl = window.location.origin;
  const lanRow = document.createElement("div");
  lanRow.className = "member-row";
  const lanText = document.createElement("span");
  lanText.style.display = "inline-flex";
  lanText.style.alignItems = "center";
  lanText.style.gap = "6px";
  setIconText(lanText, "ic-globe", `在线协作地址：把 ${siteUrl} 发给队友，注册独立账号并输入小队邀请码即可共享硬件池与团队 AI 模型`);
  const lanActions = document.createElement("div");
  lanActions.className = "member-actions";
  const btnCopySite = document.createElement("button");
  btnCopySite.type = "button";
  btnCopySite.className = "btn-mini";
  setIconText(btnCopySite, "ic-copy", "复制链接");
  btnCopySite.addEventListener("click", () => {
    copyTextToClipboard(siteUrl, `已复制在线协作地址 ${siteUrl}`);
  });
  lanActions.appendChild(btnCopySite);
  lanRow.append(lanText, lanActions);
  lanBox.appendChild(lanRow);
  await refreshUndoState();
}

// ---------- 资产动态流水 ----------

async function refreshLogsView() {
  const logs = await api.listAssetLogs(el("log-type-filter").value);
  const tbody = el("logs-tbody");
  tbody.replaceChildren();
  el("logs-empty").classList.toggle("hidden", logs.length > 0);

  const map = {
    in: ["入库积累", "chip-ok"],
    assemble: ["装配占用", "chip-loc"],
    disassemble: ["拆机归库", "chip-indigo"],
    borrow: ["队友借出", "chip-warn"],
    return: ["归还物主", "chip-ok"],
    scrap: ["损耗报废", "chip-danger"],
    adjust: ["盘点校准", "chip"],
  };

  for (const lg of logs) {
    const tr = document.createElement("tr");
    const tdTime = document.createElement("td");
    tdTime.textContent = lg.created_at.slice(0, 19).replace("T", " ");

    const tdActor = document.createElement("td");
    tdActor.textContent = lg.actor_name || "系统";

    const tdPart = document.createElement("td");
    const pn = document.createElement("div");
    pn.className = "part-name-main";
    pn.textContent = lg.part_name;
    tdPart.appendChild(pn);

    const tdType = document.createElement("td");
    const [lbl, cls] = map[lg.change_type] || [lg.change_type, ""];
    tdType.appendChild(makeChip(lbl, cls));

    const tdDelta = document.createElement("td");
    tdDelta.textContent = lg.delta === 0 ? `总量不变 (${lg.after_qty})` : `${lg.delta > 0 ? "+" : ""}${lg.delta} (${lg.before_qty}→${lg.after_qty})`;

    const tdNote = document.createElement("td");
    tdNote.textContent = lg.project_name ? `[${lg.project_name}] ${lg.note}` : lg.note;

    tr.append(tdTime, tdActor, tdPart, tdType, tdDelta, tdNote);
    tbody.appendChild(tr);
  }
  await refreshUndoState();
}

// ---------- 弹窗操作 ----------

function appendKitCreateRow(initial = {}) {
  const box = el("kit-create-rows");
  const wrap = document.createElement("div");
  wrap.className = "kit-create-item-row kit-create-item-card";
  wrap._pendingFiles = [];

  const row1 = document.createElement("div");
  row1.className = "toolbar-row";

  const inpName = document.createElement("input");
  inpName.type = "text";
  inpName.className = "field-input";
  inpName.dataset.field = "name";
  inpName.placeholder = "硬件名称 *（如：STM32核心板）";
  inpName.maxLength = 120;
  inpName.style.flex = "2";
  inpName.value = initial.name || "";

  const inpModel = document.createElement("input");
  inpModel.type = "text";
  inpModel.className = "field-input";
  inpModel.dataset.field = "model";
  inpModel.placeholder = "规格型号（选填）";
  inpModel.maxLength = 80;
  inpModel.style.flex = "1.2";
  inpModel.value = initial.model || "";

  const inpLcsc = document.createElement("input");
  inpLcsc.type = "text";
  inpLcsc.className = "field-input";
  inpLcsc.dataset.field = "lcsc_code";
  inpLcsc.placeholder = "立创编号（选填，如 C8734）";
  inpLcsc.maxLength = 32;
  inpLcsc.style.flex = "1";
  inpLcsc.value = initial.lcsc_code || "";

  const btnRm = document.createElement("button");
  btnRm.type = "button";
  btnRm.className = "btn-mini";
  btnRm.textContent = "✕";
  btnRm.title = "移除此硬件";
  btnRm.addEventListener("click", () => wrap.remove());

  row1.append(inpName, inpModel, inpLcsc, btnRm);

  const row2 = document.createElement("div");
  row2.className = "toolbar-row";

  const selGrp = document.createElement("select");
  selGrp.className = "field-input";
  selGrp.dataset.field = "group_id";
  selGrp.style.flex = "1.2";
  const opt0 = document.createElement("option");
  opt0.value = "";
  opt0.textContent = "自定义分组：未分组";
  selGrp.appendChild(opt0);
  for (const g of state.groups || []) {
    const opt = document.createElement("option");
    opt.value = g.id;
    opt.textContent = g.name;
    selGrp.appendChild(opt);
  }
  if (initial.group_id) selGrp.value = initial.group_id;

  const qtyWrap = document.createElement("label");
  qtyWrap.style.display = "inline-flex";
  qtyWrap.style.alignItems = "center";
  qtyWrap.style.gap = "4px";
  qtyWrap.style.fontSize = "12px";
  qtyWrap.style.color = "var(--text-muted)";
  qtyWrap.textContent = "数量";
  const inpQty = document.createElement("input");
  inpQty.type = "number";
  inpQty.className = "field-input";
  inpQty.dataset.field = "quantity";
  inpQty.min = "1";
  inpQty.value = String(initial.quantity || 1);
  inpQty.style.width = "64px";
  qtyWrap.appendChild(inpQty);

  const priceWrap = document.createElement("label");
  priceWrap.style.display = "inline-flex";
  priceWrap.style.alignItems = "center";
  priceWrap.style.gap = "4px";
  priceWrap.style.fontSize = "12px";
  priceWrap.style.color = "var(--text-muted)";
  priceWrap.textContent = "单价 ¥";
  const inpPrice = document.createElement("input");
  inpPrice.type = "number";
  inpPrice.className = "field-input";
  inpPrice.dataset.field = "unit_price";
  inpPrice.min = "0";
  inpPrice.step = "0.01";
  inpPrice.value = String(initial.unit_price || 0);
  inpPrice.placeholder = "0";
  inpPrice.title = "参考单价（选填；填了套装总价时按此比例分摊，留 0 则按件数均摊）";
  inpPrice.style.width = "84px";
  priceWrap.appendChild(inpPrice);

  const fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.multiple = true;
  fileInput.accept = ".pdf,.png,.jpg,.jpeg,.webp,.gif,.md,.txt";
  fileInput.className = "hidden";

  const fileChips = document.createElement("div");
  fileChips.className = "tag-row hidden";
  fileChips.style.marginTop = "0";

  const btnManual = document.createElement("button");
  btnManual.type = "button";
  btnManual.className = "btn-mini";
  setIconText(btnManual, "ic-paperclip", "上传手册");
  btnManual.title = "为此硬件选择 PDF / 图片数据手册（可多选）";

  const refreshRowFiles = () => {
    const files = wrap._pendingFiles;
    setIconText(btnManual, files.length ? "ic-book" : "ic-paperclip", files.length ? `手册 (${files.length})` : "上传手册");
    btnManual.className = files.length ? "btn-mini chip-indigo" : "btn-mini";
    fileChips.replaceChildren();
    fileChips.classList.toggle("hidden", !files.length);
    files.forEach((f, idx) => {
      const chip = document.createElement("span");
      chip.className = "chip chip-loc";
      chip.textContent = `${f.name} `;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "group-del";
      rm.textContent = "✕";
      rm.title = "移除此手册";
      rm.addEventListener("click", () => {
        files.splice(idx, 1);
        refreshRowFiles();
      });
      chip.appendChild(rm);
      fileChips.appendChild(chip);
    });
  };

  btnManual.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    if (fileInput.files && fileInput.files.length) {
      appendPendingFiles(wrap._pendingFiles, fileInput.files);
      fileInput.value = "";
      refreshRowFiles();
    }
  });

  row2.append(selGrp, qtyWrap, priceWrap, btnManual, fileInput);
  wrap.append(row1, row2, fileChips);
  box.appendChild(wrap);
}

async function openKitCreateDialog() {
  el("kit-create-name").value = "";
  el("kit-create-price").value = "0";
  el("kit-create-shared").checked = true;
  el("kit-create-rows").replaceChildren();
  appendKitCreateRow();

  const myParts = await api.listParts({ user_id: state.activeUserId, scope: "mine" });
  const standalone = (myParts || []).filter((p) => !(p.kit_name || "").trim());
  const attachSec = el("kit-attach-section");
  const attachList = el("kit-attach-list");
  attachList.replaceChildren();

  const updateCount = () => {
    const n = attachList.querySelectorAll('input[type="checkbox"]:checked').length;
    el("kit-attach-count").textContent = `已选 ${n} 项`;
  };

  if (!standalone.length) {
    attachSec.classList.add("hidden");
  } else {
    attachSec.classList.remove("hidden");
    for (const p of standalone) {
      const lbl = document.createElement("label");
      lbl.className = "toggle-chip";
      lbl.style.justifyContent = "flex-start";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.value = p.id;
      cb.addEventListener("change", updateCount);
      const txt = document.createElement("span");
      txt.textContent = `${p.name}${p.model ? ` (${p.model})` : ""} · 共 ${p.quantity} 件`;
      lbl.append(cb, txt);
      attachList.appendChild(lbl);
    }
    updateCount();
  }

  el("kit-create-dialog").showModal();
}

function openPartDialog(part = null) {
  state.editingPartId = part ? part.id : null;
  state.editingPart = part || null;
  el("part-dialog-title").textContent = part ? "编辑硬件信息" : "入库新硬件";
  el("p-name").value = part ? part.name : "";
  el("p-model").value = part ? part.model : "";
  el("p-lcsc").value = part ? part.lcsc_code : "";
  el("p-group").value = part && part.group_id ? part.group_id : "";
  el("p-qty").value = part ? part.quantity : 1;
  el("p-price").value = part ? part.unit_price : 0;
  el("p-kit-name").value = part ? (part.kit_name || "") : "";
  const kitOpts = el("kit-name-options");
  if (kitOpts) {
    kitOpts.replaceChildren();
    const uniqueKits = Array.from(new Set((state.allPoolParts || []).map((x) => (x.kit_name || "").trim()).filter(Boolean)));
    for (const kn of uniqueKits) {
      const opt = document.createElement("option");
      opt.value = kn;
      kitOpts.appendChild(opt);
    }
  }
  el("p-shared").checked = part ? part.shared : true;
  state.pendingPartFiles = [];
  el("p-manual-file").value = "";
  renderPendingFileQueue("p-manual-queue", state.pendingPartFiles);

  const canUploadManual = !part || part.owner_id === state.activeUserId;
  el("p-manual-upload-controls").classList.toggle("hidden", !canUploadManual);
  el("part-edit-extra-actions").classList.toggle("hidden", !part);

  const existRow = el("p-manual-existing-row");
  if (part) {
    existRow.classList.remove("hidden");
    el("p-manual-existing-text").textContent = part.manual_count > 0
      ? `当前已上传 ${part.manual_count} 份本地手册`
      : "当前暂未上传本地手册";
    setIconText(
      el("btn-part-open-manuals"),
      "ic-book",
      canUploadManual ? "查看 / 管理已上传手册" : "查看 / 下载手册"
    );
  } else {
    existRow.classList.add("hidden");
  }
  el("part-dialog").showModal();
}

function formatFileSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function appendPendingFiles(list, fileList) {
  if (!fileList?.length) return;
  const existing = new Set(list.map((f) => `${f.name}:${f.size}:${f.lastModified}`));
  for (const f of fileList) {
    const key = `${f.name}:${f.size}:${f.lastModified}`;
    if (!existing.has(key)) {
      existing.add(key);
      list.push(f);
    }
  }
}

function renderPendingFileQueue(containerId, list) {
  const box = el(containerId);
  box.replaceChildren();
  if (!list.length) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  list.forEach((file, idx) => {
    const pill = document.createElement("span");
    pill.className = "group-pill";
    const label = document.createElement("span");
    label.textContent = `${file.name} (${formatFileSize(file.size)})`;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "group-del";
    btn.title = "移除此文件";
    btn.textContent = "✕";
    btn.addEventListener("click", () => {
      list.splice(idx, 1);
      renderPendingFileQueue(containerId, list);
    });
    pill.append(label, btn);
    box.appendChild(pill);
  });
}

async function uploadManualQueue({ partId, queueKey, queueElId, button, buttonPrefix, customTitle = "" }) {
  const files = [...state[queueKey]];
  let lastUploaded = null;
  let uploadedCount = 0;
  for (let i = 0; i < files.length; i += 1) {
    button.textContent = `${buttonPrefix} (${i + 1}/${files.length})…`;
    const title = !customTitle ? "" : (files.length === 1 ? customTitle : `${customTitle} (${i + 1})`);
    try {
      lastUploaded = await api.uploadManual(partId, files[i], title, state.activeUserId);
      uploadedCount += 1;
    } catch (err) {
      state[queueKey] = files.slice(i);
      renderPendingFileQueue(queueElId, state[queueKey]);
      return { ok: false, uploadedCount, lastUploaded, error: err };
    }
  }
  state[queueKey] = [];
  renderPendingFileQueue(queueElId, state[queueKey]);
  return { ok: true, uploadedCount, lastUploaded };
}

let pdfJsLoaderPromise = null;
let pdfRenderJobSeq = 0;

function loadPdfJs() {
  if (!pdfJsLoaderPromise) {
    pdfJsLoaderPromise = import("/static/vendor/pdfjs/pdf.min.mjs").then((lib) => {
      lib.GlobalWorkerOptions.workerSrc = "/static/vendor/pdfjs/pdf.worker.min.mjs";
      return lib;
    });
  }
  return pdfJsLoaderPromise;
}

async function renderPdfWithPdfJs(container, manual) {
  const myJob = ++pdfRenderJobSeq;

  const toolbar = document.createElement("div");
  toolbar.className = "pdf-toolbar";

  const statusSpan = document.createElement("span");
  statusSpan.textContent = "正在加载 PDF 手册…";

  const ctrl = document.createElement("div");
  ctrl.className = "pdf-toolbar-controls";

  const btnZoomOut = document.createElement("button");
  btnZoomOut.type = "button";
  btnZoomOut.className = "btn-mini";
  btnZoomOut.textContent = "−";
  btnZoomOut.title = "缩小";

  const zoomLabel = document.createElement("span");
  zoomLabel.style.minWidth = "44px";
  zoomLabel.style.textAlign = "center";
  zoomLabel.textContent = "100%";

  const btnZoomIn = document.createElement("button");
  btnZoomIn.type = "button";
  btnZoomIn.className = "btn-mini";
  btnZoomIn.textContent = "+";
  btnZoomIn.title = "放大";

  const btnFit = document.createElement("button");
  btnFit.type = "button";
  btnFit.className = "btn-mini";
  btnFit.textContent = "适应宽度";

  ctrl.append(btnZoomOut, zoomLabel, btnZoomIn, btnFit);
  toolbar.append(statusSpan, ctrl);

  const viewportEl = document.createElement("div");
  viewportEl.className = "pdf-canvas-viewport";
  const loadingMsg = document.createElement("div");
  loadingMsg.className = "pdf-status-msg";
  loadingMsg.textContent = "正在读取 PDF 文件并渲染画布…";
  viewportEl.appendChild(loadingMsg);

  container.append(toolbar, viewportEl);

  try {
    const [pdfjsLib, resp] = await Promise.all([
      loadPdfJs(),
      fetch(withAuthToken(manual.url)),
    ]);
    if (myJob !== pdfRenderJobSeq) return;
    if (!resp.ok) {
      throw new Error(`服务器返回 ${resp.status}`);
    }
    const buf = await resp.arrayBuffer();
    if (myJob !== pdfRenderJobSeq) return;

    const pdfDoc = await pdfjsLib.getDocument({
      data: new Uint8Array(buf),
      cMapUrl: "/static/vendor/pdfjs/cmaps/",
      cMapPacked: true,
    }).promise;
    if (myJob !== pdfRenderJobSeq) {
      pdfDoc.destroy();
      return;
    }

    let zoomFactor = 1.0;
    let renderPassSeq = 0;

    const renderAllPages = async () => {
      const pass = ++renderPassSeq;
      zoomLabel.textContent = `${Math.round(zoomFactor * 100)}%`;
      statusSpan.textContent = `共 ${pdfDoc.numPages} 页 · 渲染中…`;
      viewportEl.replaceChildren();

      const availWidth = Math.max(320, (viewportEl.clientWidth || 720) - 28);
      const dpr = Math.min(window.devicePixelRatio || 1, 2);

      for (let pageNum = 1; pageNum <= pdfDoc.numPages; pageNum += 1) {
        if (myJob !== pdfRenderJobSeq || pass !== renderPassSeq) return;
        const page = await pdfDoc.getPage(pageNum);
        if (myJob !== pdfRenderJobSeq || pass !== renderPassSeq) return;

        const baseVp = page.getViewport({ scale: 1 });
        const fitScale = availWidth / baseVp.width;
        const cssScale = Math.max(0.4, Math.min(4.0, fitScale * zoomFactor));
        const renderVp = page.getViewport({ scale: cssScale * dpr });

        const wrap = document.createElement("div");
        wrap.className = "pdf-page-wrap";

        const canvas = document.createElement("canvas");
        canvas.className = "pdf-page-canvas";
        canvas.width = Math.floor(renderVp.width);
        canvas.height = Math.floor(renderVp.height);
        canvas.style.width = `${Math.floor(renderVp.width / dpr)}px`;
        canvas.style.height = `${Math.floor(renderVp.height / dpr)}px`;

        const cap = document.createElement("div");
        cap.className = "pdf-page-caption";
        cap.textContent = `第 ${pageNum} / ${pdfDoc.numPages} 页`;

        wrap.append(canvas, cap);
        viewportEl.appendChild(wrap);

        const ctx = canvas.getContext("2d", { alpha: false });
        await page.render({ canvasContext: ctx, viewport: renderVp }).promise;
      }

      if (myJob === pdfRenderJobSeq && pass === renderPassSeq) {
        statusSpan.textContent = `共 ${pdfDoc.numPages} 页 · 内置画布预览（支持滚轮翻页与缩放）`;
      }
    };

    btnZoomOut.addEventListener("click", () => {
      zoomFactor = Math.max(0.5, +(zoomFactor - 0.2).toFixed(2));
      renderAllPages();
    });
    btnZoomIn.addEventListener("click", () => {
      zoomFactor = Math.min(2.6, +(zoomFactor + 0.2).toFixed(2));
      renderAllPages();
    });
    btnFit.addEventListener("click", () => {
      zoomFactor = 1.0;
      renderAllPages();
    });

    await renderAllPages();
  } catch (err) {
    if (myJob !== pdfRenderJobSeq) return;
    statusSpan.textContent = `画布渲染失败：${err.message || err}`;
    viewportEl.replaceChildren();
    const fallback = document.createElement("div");
    fallback.className = "pdf-status-msg";
    fallback.textContent = "内置 PDF 画布渲染失败，请点击上方「新标签页打开」或「下载原文件」查看。";
    viewportEl.appendChild(fallback);
  }
}

async function previewManual(manual) {
  state.activeManualId = manual.id;
  document.querySelectorAll(".manual-item").forEach((elItem) => {
    elItem.classList.toggle("active", elItem.dataset.manualId === manual.id);
  });

  const box = el("man-preview-box");
  box.classList.remove("hidden");
  box.replaceChildren();

  const bar = document.createElement("div");
  bar.className = "section-header-row";
  bar.style.marginBottom = "8px";
  const label = document.createElement("strong");
  label.textContent = `预览：${manual.title}（${manual.filename}）`;
  const actions = document.createElement("div");
  actions.style.display = "flex";
  actions.style.gap = "6px";
  const openTab = document.createElement("a");
  openTab.className = "btn-mini";
  openTab.href = withAuthToken(manual.url);
  openTab.target = "_blank";
  openTab.rel = "noopener noreferrer";
  openTab.textContent = "新标签页打开 ↗";
  const dl = document.createElement("a");
  dl.className = "btn-mini";
  dl.href = withAuthToken(`${manual.url}?download=1`);
  dl.textContent = "下载原文件";
  actions.append(openTab, dl);
  bar.append(label, actions);
  box.appendChild(bar);

  const ct = (manual.content_type || "").toLowerCase();
  const ext = (manual.filename.split(".").pop() || "").toLowerCase();
  if (ct.includes("pdf") || ext === "pdf") {
    await renderPdfWithPdfJs(box, manual);
  } else if (ct.startsWith("image/") || ["png", "jpg", "jpeg", "webp", "gif"].includes(ext)) {
    pdfRenderJobSeq += 1;
    const img = document.createElement("img");
    img.className = "manual-img-preview";
    img.src = withAuthToken(manual.url);
    img.alt = manual.title;
    box.appendChild(img);
  } else {
    pdfRenderJobSeq += 1;
    const pre = document.createElement("pre");
    pre.className = "code-pre";
    pre.style.maxHeight = "360px";
    pre.textContent = "正在读取文件内容…";
    box.appendChild(pre);
    try {
      const resp = await fetch(withAuthToken(manual.url));
      pre.textContent = await resp.text();
    } catch {
      pre.textContent = "无法在线预览，请点击上方「下载原文件」查看。";
    }
  }
}

async function reloadManualList(autoPreviewId = null) {
  if (!state.manualPart) return;
  const isOwner = state.manualPart.owner_id === state.activeUserId;
  const manuals = await api.listManuals(state.manualPart.id);
  const list = el("man-list");
  list.replaceChildren();

  if (!manuals.length) {
    const empty = document.createElement("div");
    empty.className = "subtitle";
    empty.textContent = isOwner
      ? "暂未上传本地手册文件，可在上方选择 PDF / 引脚图上传。"
      : "物主暂未上传本地手册文件。";
    list.appendChild(empty);
    el("man-preview-box").classList.add("hidden");
    el("man-preview-box").replaceChildren();
    state.activeManualId = null;
    return;
  }

  for (const m of manuals) {
    const row = document.createElement("div");
    row.className = `manual-item${state.activeManualId === m.id ? " active" : ""}`;
    row.dataset.manualId = m.id;
    row.tabIndex = 0;
    row.title = "点击预览该手册";
    row.addEventListener("click", () => previewManual(m));
    row.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        previewManual(m);
      }
    });

    const left = document.createElement("div");
    const t = document.createElement("strong");
    t.textContent = m.title;
    const sub = document.createElement("div");
    sub.className = "subtitle";
    sub.textContent = `${m.filename} · ${formatFileSize(m.file_size)}${m.uploaded_by_name ? ` · 上传人: ${m.uploaded_by_name}` : ""}`;
    left.append(t, sub);

    const right = document.createElement("div");
    right.className = "action-group";

    const aDl = document.createElement("a");
    aDl.className = "btn-mini";
    aDl.href = withAuthToken(`${m.url}?download=1`);
    aDl.textContent = "下载";
    aDl.addEventListener("click", (ev) => ev.stopPropagation());

    right.append(aDl);
    if (isOwner) {
      const btnDel = document.createElement("button");
      btnDel.type = "button";
      btnDel.className = "btn-mini";
      btnDel.textContent = "删";
      btnDel.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        if (!(await askConfirm({
          title: "删除本地手册",
          message: `确定删除手册「${m.title}」（${m.filename}）吗？磁盘上的文件也将同步删除。`,
          confirmText: "确认删除",
          tone: "danger",
        }))) return;
        try {
          await api.deleteManual(m.id, state.activeUserId);
          if (state.activeManualId === m.id) {
            state.activeManualId = null;
            el("man-preview-box").classList.add("hidden");
          }
          showToast(`已删除手册「${m.title}」`);
          await reloadManualList();
          await refreshInventory();
        } catch (err) {
          showToast(err.message);
        }
      });
      right.appendChild(btnDel);
    }
    row.append(left, right);
    list.appendChild(row);
  }

  const target = autoPreviewId
    ? manuals.find((x) => x.id === autoPreviewId)
    : manuals.find((x) => x.id === state.activeManualId) || manuals[0];
  if (target) await previewManual(target);
}

async function openManualDialog(part) {
  state.manualPart = part;
  state.activeManualId = null;
  const isOwner = part.owner_id === state.activeUserId;
  el("manual-dlg-title").textContent = `硬件手册 — ${part.name}`;
  el("man-upload-panel").classList.toggle("hidden", !isOwner);
  const notice = el("man-readonly-notice");
  if (isOwner) {
    notice.classList.add("hidden");
    notice.textContent = "";
  } else {
    notice.textContent = `当前为队友「${part.owner_name || "队友"}」的硬件，仅支持在线预览与下载；上传和删除仅限物主本人。`;
    notice.classList.remove("hidden");
  }
  state.pendingManualFiles = [];
  el("man-file-input").value = "";
  el("man-file-title").value = "";
  renderPendingFileQueue("man-file-queue", state.pendingManualFiles);
  el("man-preview-box").classList.add("hidden");
  el("man-preview-box").replaceChildren();
  el("manual-dialog").showModal();
  await reloadManualList();
}

function openActionDialog(part) {
  state.actionPart = part;
  el("action-part-label").textContent = `${part.name}（总数 ${part.quantity} · 空闲 ${part.available_qty}）`;
  el("act-mode").value = "in";
  el("act-amount").value = 1;
  el("act-note").value = "";
  el("action-dialog").showModal();
}

function bindEvents() {
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  document.querySelectorAll("[data-scope]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.scope = btn.dataset.scope;
      document.querySelectorAll("[data-scope]").forEach((b) => b.classList.toggle("active", b === btn));
      await refreshInventory();
    });
  });

  let searchTimer = null;
  el("inv-search").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(refreshPartsTable, 180);
  });
  el("inv-avail-only").addEventListener("change", refreshPartsTable);
  const kitToggle = el("inv-group-by-kit");
  if (kitToggle) {
    kitToggle.checked = state.groupByKit;
    kitToggle.addEventListener("change", () => {
      state.groupByKit = kitToggle.checked;
      localStorage.setItem("partbox_group_by_kit", state.groupByKit ? "1" : "0");
      renderPartsTableRows();
    });
  }

  window.addEventListener("keydown", (ev) => {
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (ev.key === "/") {
      ev.preventDefault();
      if (state.view !== "inventory") switchView("inventory");
      el("inv-search").focus();
    } else if ((ev.ctrlKey || ev.metaKey) && !ev.shiftKey && ev.key.toLowerCase() === "z") {
      const btn = el("btn-undo");
      if (btn && !btn.disabled) {
        ev.preventDefault();
        performUndo();
      }
    }
  });

  el("btn-undo").addEventListener("click", performUndo);

  // 新增/编辑硬件 & 新建套装
  el("btn-open-new-kit").addEventListener("click", openKitCreateDialog);
  el("btn-kit-add-row").addEventListener("click", () => appendKitCreateRow());
  el("btn-confirm-kit-create").addEventListener("click", async () => {
    const kitName = el("kit-create-name").value.trim();
    if (!kitName) return showToast("请输入套装名称");
    const totalPrice = Math.max(0, parseFloat(el("kit-create-price").value || "0") || 0);
    const shared = el("kit-create-shared").checked;

    const existing_part_ids = Array.from(
      el("kit-attach-list").querySelectorAll('input[type="checkbox"]:checked')
    ).map((cb) => cb.value);

    const new_items = [];
    const rowManualQueues = [];
    for (const row of el("kit-create-rows").querySelectorAll(".kit-create-item-row")) {
      const getVal = (field) => {
        const node = row.querySelector(`[data-field="${field}"]`);
        return node ? node.value : "";
      };
      const name = getVal("name").trim();
      if (!name) continue;
      new_items.push({
        name,
        model: getVal("model").trim(),
        lcsc_code: getVal("lcsc_code").trim(),
        quantity: Math.max(1, parseInt(getVal("quantity") || "1", 10)),
        unit_price: Math.max(0, parseFloat(getVal("unit_price") || "0") || 0),
        group_id: getVal("group_id"),
      });
      rowManualQueues.push(row._pendingFiles || []);
    }

    if (!existing_part_ids.length && !new_items.length) {
      return showToast("请至少填写 1 项新硬件或勾选已有硬件");
    }

    const btn = el("btn-confirm-kit-create");
    btn.disabled = true;
    btn.textContent = "创建中…";
    try {
      const res = await api.createKit({
        kit_name: kitName,
        total_price: totalPrice,
        shared,
        existing_part_ids,
        new_items,
      });

      const createdIds = res.created_part_ids || [];
      let uploadedCount = 0;
      for (let i = 0; i < createdIds.length; i++) {
        const files = rowManualQueues[i] || [];
        for (const f of files) {
          try {
            await api.uploadManual(createdIds[i], f, "", state.activeUserId);
            uploadedCount += 1;
          } catch {
            // continue uploading remaining manuals
          }
        }
      }

      el("kit-create-dialog").close();
      state.selectedGroupId = "";
      state.groupByKit = true;
      const gcb = el("inv-group-by-kit");
      if (gcb) gcb.checked = true;
      const manNote = uploadedCount ? `，同步上传 ${uploadedCount} 份手册` : "";
      showToast(`已创建套装「${res.kit_name}」（新增 ${res.created_count} 项，打包已有 ${res.attached_count} 项${manNote}）`);
      await refreshInventory();
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "创建套装";
    }
  });
  el("btn-open-new-part").addEventListener("click", () => openPartDialog(null));

  el("btn-part-open-manuals").addEventListener("click", () => {
    const target = state.editingPart;
    if (!target) return;
    el("part-dialog").close();
    openManualDialog(target);
  });

  el("btn-save-part").addEventListener("click", async () => {
    const name = el("p-name").value.trim();
    if (!name) return showToast("请输入硬件名称");
    const payload = {
      name,
      model: el("p-model").value.trim(),
      lcsc_code: el("p-lcsc").value.trim(),
      group_id: el("p-group").value || null,
      owner_id: state.activeUserId,
      shared: el("p-shared").checked,
      quantity: Math.max(0, parseInt(el("p-qty").value || "0", 10)),
      unit_price: Math.max(0, parseFloat(el("p-price").value || "0")),
      kit_name: el("p-kit-name").value.trim(),
    };
    const saveBtn = el("btn-save-part");
    const wasEditing = Boolean(state.editingPartId);
    saveBtn.disabled = true;
    saveBtn.textContent = "保存中…";
    try {
      let saved;
      if (wasEditing) {
        if (!payload.group_id) payload.clear_group = true;
        saved = await api.updatePart(state.editingPartId, payload);
      } else {
        saved = await api.createPart(payload);
      }
      state.editingPartId = saved.id;
      state.editingPart = saved;
      appendPendingFiles(state.pendingPartFiles, el("p-manual-file").files);
      el("p-manual-file").value = "";
      if (state.pendingPartFiles.length) {
        const up = await uploadManualQueue({
          partId: saved.id,
          queueKey: "pendingPartFiles",
          queueElId: "p-manual-queue",
          button: saveBtn,
          buttonPrefix: "上传手册",
        });
        if (!up.ok) {
          await refreshInventory();
          throw up.error;
        }
        showToast(`${wasEditing ? "已更新硬件信息" : "硬件入库成功"}，已上传 ${up.uploadedCount} 份手册`);
      } else {
        showToast(wasEditing ? "已更新硬件信息" : "硬件入库成功");
      }
      el("part-dialog").close();
      await refreshInventory();
    } catch (err) {
      showToast(err.message);
    } finally {
      saveBtn.disabled = false;
      saveBtn.textContent = "保存硬件";
    }
  });

  // 硬件手册多文件累积选择队列
  el("p-manual-file").addEventListener("change", (ev) => {
    appendPendingFiles(state.pendingPartFiles, ev.target.files);
    ev.target.value = "";
    renderPendingFileQueue("p-manual-queue", state.pendingPartFiles);
  });
  el("man-file-input").addEventListener("change", (ev) => {
    appendPendingFiles(state.pendingManualFiles, ev.target.files);
    ev.target.value = "";
    renderPendingFileQueue("man-file-queue", state.pendingManualFiles);
  });

  // 手册中心弹窗操作（上传本地手册）
  el("btn-upload-manual").addEventListener("click", async () => {
    if (!state.manualPart) return;
    appendPendingFiles(state.pendingManualFiles, el("man-file-input").files);
    el("man-file-input").value = "";
    if (!state.pendingManualFiles.length) {
      return showToast("请先选择要上传的本地手册或引脚图（可多选）");
    }
    const btn = el("btn-upload-manual");
    const customTitle = el("man-file-title").value.trim();
    btn.disabled = true;
    btn.textContent = "上传中…";
    try {
      const up = await uploadManualQueue({
        partId: state.manualPart.id,
        queueKey: "pendingManualFiles",
        queueElId: "man-file-queue",
        button: btn,
        buttonPrefix: "上传中",
        customTitle,
      });
      if (!up.ok) {
        if (up.uploadedCount > 0) {
          await reloadManualList(up.lastUploaded?.id);
          await refreshInventory();
        }
        throw up.error;
      }
      el("man-file-title").value = "";
      showToast(
        up.uploadedCount === 1
          ? `已上传手册「${up.lastUploaded.title}」`
          : `已批量上传 ${up.uploadedCount} 份手册`
      );
      await reloadManualList(up.lastUploaded?.id);
      await refreshInventory();
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "上传文件";
    }
  });

  // 数量调整弹窗
  el("btn-confirm-action").addEventListener("click", async () => {
    const mode = el("act-mode").value;
    const note = el("act-note").value.trim();
    try {
      await api.adjustStock(state.actionPart.id, {
        change_type: mode,
        amount: Math.max(0, parseInt(el("act-amount").value || "0", 10)),
        actor_id: state.activeUserId,
        note,
      });
      el("action-dialog").close();
      showToast("操作已完成");
      await refreshInventory();
    } catch (err) {
      showToast(err.message);
    }
  });

  // 编辑自定义分组（新建、拖拽排序、删除）
  el("btn-open-new-group").addEventListener("click", () => {
    el("grp-name").value = "";
    renderGroupManageList();
    el("group-dialog").showModal();
  });
  const submitNewGroup = async () => {
    const name = el("grp-name").value.trim();
    if (!name) return showToast("请输入分组名");
    try {
      await api.createGroup({ name, icon: "" });
      el("grp-name").value = "";
      showToast(`已创建自定义分组「${name}」`);
      await refreshInventory();
      renderGroupManageList();
    } catch (err) {
      showToast(err.message);
    }
  };
  el("btn-confirm-group").addEventListener("click", submitNewGroup);
  el("grp-name").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      submitNewGroup();
    }
  });

  // 项目装配 & 一键拆机
  el("btn-open-new-project").addEventListener("click", () => {
    el("prj-name").value = "";
    el("prj-desc").value = "";
    el("project-dialog").showModal();
  });
  el("btn-confirm-project").addEventListener("click", async () => {
    const name = el("prj-name").value.trim();
    if (!name) return showToast("请填写项目名称");
    const prj = await api.createProject({ name, status: el("prj-status").value, description: el("prj-desc").value.trim(), owner_id: state.activeUserId });
    state.currentProjectId = prj.id;
    el("project-dialog").close();
    await refreshProjectsView();
  });
  el("btn-delete-project").addEventListener("click", async () => {
    if (!state.currentProjectId || !state.currentProjectDetail) return;
    const prjName = state.currentProjectDetail.project.name;
    if (!(await askConfirm({
      title: "删除项目",
      message: `确定删除项目「${prjName}」吗？该项目锁定的装配占用将释放，且项目和 BOM 记录无法恢复。`,
      confirmText: "确认删除",
      tone: "danger",
    }))) return;
    await api.deleteProject(state.currentProjectId);
    state.currentProjectId = null;
    showToast(`已删除项目「${prjName}」`);
    await refreshProjectsView();
  });

  el("btn-add-bom").addEventListener("click", async () => {
    if (!state.allPoolParts.length) state.allPoolParts = await api.listParts({ user_id: state.activeUserId, scope: "team" });
    const sel = el("bom-part-select");
    sel.replaceChildren();
    const o0 = document.createElement("option");
    o0.value = "";
    o0.textContent = "—— 手动填未建档器件 ——";
    sel.appendChild(o0);
    for (const p of state.allPoolParts) {
      const o = document.createElement("option");
      o.value = p.id;
      o.textContent = `${p.name}（闲${p.available_qty}/共${p.quantity} · 物主:${p.owner_name}）`;
      sel.appendChild(o);
    }
    el("bom-name").value = "";
    el("bom-spec").value = "";
    el("bom-lcsc").value = "";
    el("bom-qty").value = 1;
    el("bom-price").value = 0;
    el("bom-note").value = "";
    el("bom-dialog").showModal();
  });
  el("bom-part-select").addEventListener("change", (ev) => {
    const p = state.allPoolParts.find((x) => x.id === ev.target.value);
    if (p) {
      el("bom-name").value = p.name;
      el("bom-spec").value = p.model || "";
      el("bom-lcsc").value = p.lcsc_code || "";
      el("bom-price").value = p.unit_price || 0;
    }
  });
  el("btn-confirm-bom").addEventListener("click", async () => {
    const name = el("bom-name").value.trim();
    if (!name) return showToast("请输入器件名称");
    await api.addBomItem(state.currentProjectId, {
      part_id: el("bom-part-select").value || null,
      part_name: name,
      model_spec: el("bom-spec").value.trim(),
      lcsc_code: el("bom-lcsc").value.trim(),
      required_qty: Math.max(1, parseInt(el("bom-qty").value || "1", 10)),
      estimated_price: Math.max(0, parseFloat(el("bom-price").value || "0")),
      note: el("bom-note").value.trim(),
    });
    el("bom-dialog").close();
    await refreshProjectsView();
  });

  el("btn-assemble-bom").addEventListener("click", async () => {
    if (!state.currentProjectId || !state.currentProjectDetail) return;
    const prjName = state.currentProjectDetail.project.name;
    if (!(await askConfirm({
      title: "确认一键装配占用",
      message: `将按项目「${prjName}」BOM 自动锁定空闲硬件为本项目占用中（总库存不减少，做完随时可拆机释放）。确定执行装配吗？`,
      confirmText: "确认装配",
      tone: "emerald",
    }))) return;
    const res = await api.assembleProject(state.currentProjectId, state.activeUserId);
    showToast(`装配完成：已锁定 ${res.assembled_items.length} 种空闲硬件（总库存不减少）`);
    await refreshProjectsView();
  });
  el("btn-disassemble-bom").addEventListener("click", async () => {
    if (!state.currentProjectId || !state.currentProjectDetail) return;
    const prjName = state.currentProjectDetail.project.name;
    if (!(await askConfirm({
      title: "确认完结并拆机回库",
      message: `确定将项目「${prjName}」完结拆机吗？本项目占用的全部硬件将全量释放回空闲复用池。`,
      confirmText: "确认拆机回库",
      tone: "indigo",
    }))) return;
    const res = await api.disassembleProject(state.currentProjectId, state.activeUserId);
    showToast(`拆机完成：已释放 ${res.released_items.length} 种硬件回空闲复用池`);
    await refreshProjectsView();
  });

  const downloadShortage = (fmt) => {
    if (!state.currentProjectId || !state.currentProjectDetail) return;
    const a = document.createElement("a");
    a.href = withAuthToken(`/api/projects/${state.currentProjectId}/export-shortage?format=${fmt}`);
    a.download = `${state.currentProjectDetail.project.name}-缺料采购单.${fmt}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };
  el("btn-export-md").addEventListener("click", () => downloadShortage("md"));
  el("btn-export-csv").addEventListener("click", () => downloadShortage("csv"));

  // AI 顾问子标签与调用
  document.querySelectorAll("[data-advisor-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.advisorTab;
      document.querySelectorAll("[data-advisor-tab]").forEach((b) => b.classList.toggle("active", b === btn));
      el("adv-panel-review").classList.toggle("hidden", tab !== "review");
      el("adv-panel-inspire").classList.toggle("hidden", tab !== "inspire");
    });
  });
  el("btn-fill-review-demo").addEventListener("click", () => {
    el("adv-review-input").value = "我要做一个电赛视觉追踪小车，需要主控、视觉矩形识别、陀螺仪姿态闭环、双路编码器电机驱动、八路灰度巡线、OLED 显示状态以及电源降压模块。";
  });
  el("btn-run-review").addEventListener("click", async () => {
    const goal = el("adv-review-input").value.trim();
    if (!goal) return showToast("请先输入你想做的项目需求");
    const btn = el("btn-run-review");
    btn.disabled = true;
    btn.textContent = "审查推理中…";
    try {
      const res = await api.aiReview({ project_goal: goal, user_id: state.activeUserId, scope: el("adv-scope").value });
      renderReviewResult(res);
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      setIconText(btn, "ic-sparkles", "开始审查硬件复用");
    }
  });
  el("btn-run-inspire").addEventListener("click", async () => {
    const btn = el("btn-run-inspire");
    btn.disabled = true;
    btn.textContent = "组合方案中…";
    try {
      const res = await api.aiInspire({ preference: el("adv-inspire-pref").value.trim(), user_id: state.activeUserId, scope: el("adv-scope").value });
      renderInspireResults(res);
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      setIconText(btn, "ic-lightbulb", "基于现有硬件生成灵感");
    }
  });

  // 协作小队
  el("btn-join-team").addEventListener("click", async () => {
    const code = el("team-invite-input").value.trim();
    if (!code) return showToast("请输入小队邀请码");
    try {
      const res = await api.joinTeam({ invite_code: code, user_id: state.activeUserId });
      el("team-invite-input").value = "";
      showToast(res.message);
      await refreshTeamView();
    } catch (err) {
      showToast(err.message);
    }
  });
  el("btn-open-new-team").addEventListener("click", () => {
    state.editingTeamId = null;
    el("team-dlg-title").textContent = "创建新协作小队";
    el("team-name-input").value = "";
    el("team-desc-input").value = "";
    el("btn-confirm-team").textContent = "创建小队";
    el("team-dialog").showModal();
  });
  el("btn-confirm-team").addEventListener("click", async () => {
    const name = el("team-name-input").value.trim();
    const description = el("team-desc-input").value.trim();
    if (!name) return showToast("请输入小队名称");
    try {
      if (state.editingTeamId) {
        const res = await api.updateTeam(state.editingTeamId, { name, description, actor_id: state.activeUserId });
        state.editingTeamId = null;
        el("team-dialog").close();
        showToast(res.message || "小队信息已更新");
      } else {
        const t = await api.createTeam({ name, description, created_by: state.activeUserId });
        el("team-dialog").close();
        showToast(`小队创建成功，邀请码：${t.invite_code}`);
      }
      await refreshTeamView();
    } catch (err) {
      showToast(err.message);
    }
  });

  // AI 与 MCP 设置弹窗
  document.querySelectorAll("[data-settings-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchSettingsTab(btn.dataset.settingsTab));
  });
  el("btn-new-ai-model").addEventListener("click", () => {
    state.aiModelFormMode = "create";
    loadAiModelIntoForm(null);
    renderAiSettingsPanel(state.aiSettings || { models: [] }, true);
    el("set-model-name").focus();
  });
  el("btn-cancel-ai-model").addEventListener("click", () => {
    state.aiModelFormMode = "closed";
    state.editingAiModelId = null;
    renderAiSettingsPanel(state.aiSettings || { models: [] }, true);
  });
  el("btn-open-settings").addEventListener("click", () => openSettingsDialog("ai"));
  el("btn-save-settings").addEventListener("click", async () => {
    const name = el("set-model-name").value.trim();
    const base = el("set-base-url").value.trim();
    const model = el("set-model").value.trim();
    const key = el("set-api-key").value.trim();
    if (!base) return showToast("请输入 API Base URL");
    if (!model) return showToast("请输入模型名称");

    try {
      let updated;
      const sharedWithTeam = el("set-model-shared").checked;
      if (state.aiModelFormMode !== "edit" || !state.editingAiModelId) {
        updated = await api.createAiModel({
          name,
          api_base_url: base,
          model,
          api_key: key,
          shared_with_team: sharedWithTeam,
          activate: true,
        });
        state.aiModelFormMode = "closed";
        state.editingAiModelId = null;
        renderAiSettingsPanel(updated, true);
        showToast(`已添加并启用模型「${name || model}」`);
      } else {
        const payload = { name, api_base_url: base, model, shared_with_team: sharedWithTeam };
        if (key) payload.api_key = key;
        updated = await api.updateAiModel(state.editingAiModelId, payload);
        state.aiModelFormMode = "closed";
        state.editingAiModelId = null;
        renderAiSettingsPanel(updated, true);
        showToast(`已保存模型配置「${name || model}」`);
      }
      if (state.view === "advisor") refreshAdvisorBadge();
    } catch (err) {
      showToast(err.message);
    }
  });

  // MCP 配置复制 & 沙盒测试（位于 AI 设置内）
  el("btn-copy-mcp").addEventListener("click", () => {
    copyTextToClipboard(state.lastMcpConfigText, "已复制 MCP 客户端配置 JSON");
  });
  el("btn-test-mcp").addEventListener("click", async () => {
    const out = await api.testMcpTool("read_hardware_inventory", {
      only_available: true,
      include_team: true,
      include_manuals: true,
    });
    const pre = el("mcp-test-output");
    pre.textContent = JSON.stringify(out, null, 2);
    pre.classList.remove("hidden");
  });

  el("log-type-filter").addEventListener("change", refreshLogsView);
}

function renderAuthTopbar() {
  const pill = el("auth-user-pill");
  const lbl = el("auth-user-label");
  const adminWrap = el("admin-act-as-wrap");
  const adminSel = el("admin-act-as-select");
  const adminBadge = el("admin-act-as-badge");
  const btnCycle = el("btn-admin-cycle-user");
  const btnAdmin = el("btn-open-admin");
  const btnAuth = el("btn-open-auth");

  if (!state.authenticated || !state.currentUser) {
    pill.classList.remove("hidden");
    lbl.textContent = "未登录";
    adminWrap.classList.add("hidden");
    btnAdmin.classList.add("hidden");
    btnAuth.classList.remove("hidden");
    return;
  }

  if (state.authMode === "guest") {
    pill.classList.remove("hidden");
    setIconText(lbl, "ic-flask", "访客体验");
    adminWrap.classList.add("hidden");
    btnAdmin.classList.add("hidden");
    btnAuth.classList.remove("hidden");
    return;
  }

  if (state.isAdmin && state.realUser) {
    pill.classList.remove("hidden");
    const realUname = state.realUser.username ? ` (@${state.realUser.username})` : "";
    setIconText(lbl, "ic-user", `${state.realUser.name}${realUname}`);
    adminWrap.classList.remove("hidden");
    btnAdmin.classList.remove("hidden");

    const members = state.switchableMembers.length ? state.switchableMembers : [state.realUser];
    adminSel.replaceChildren();
    for (const m of members) {
      const opt = document.createElement("option");
      opt.value = m.id;
      const uname = m.username ? ` (@${m.username})` : "";
      const selfTag = m.id === state.realUser.id ? " [管理员]" : "";
      opt.textContent = `${m.name}${uname}${selfTag}`;
      adminSel.appendChild(opt);
    }
    const validIds = new Set(members.map((m) => m.id));
    if (!validIds.has(state.activeUserId)) {
      state.activeUserId = state.realUser.id;
      state.currentUser = state.realUser;
      clearActAsUserId();
    }
    adminSel.value = state.activeUserId;
    const isImpersonating = state.activeUserId !== state.realUser.id;
    adminWrap.classList.toggle("is-impersonating", isImpersonating);
    setIconText(adminBadge, "ic-shield", isImpersonating ? "调试视角" : "视角");
    if (btnCycle) {
      btnCycle.classList.toggle("hidden", members.length <= 1);
    }
    btnAuth.classList.add("hidden");
    return;
  }

  pill.classList.remove("hidden");
  adminWrap.classList.add("hidden");
  btnAdmin.classList.add("hidden");
  const uname = state.currentUser.username ? ` (@${state.currentUser.username})` : "";
  setIconText(lbl, "ic-user", `${state.currentUser.name}${uname}`);
  btnAuth.classList.add("hidden");
}

function openProfileDialog() {
  if (!state.authenticated || !state.currentUser) {
    openAuthDialog(false);
    return;
  }
  const u = state.realUser || state.currentUser;
  const isGuest = state.authMode === "guest";
  const avatar = el("profile-avatar");
  if (isGuest) {
    avatar.replaceChildren(makeIcon("ic-flask"));
  } else {
    avatar.textContent = (u.name || u.username || "U").slice(0, 1).toUpperCase();
  }
  avatar.style.background = isGuest ? "#64748b" : (u.avatar_color || "#4f46e5");
  el("profile-name").textContent = isGuest ? "免注册访客体验" : (u.name || u.username || "当前用户");

  const badge = el("profile-role-badge");
  if (isGuest) {
    badge.textContent = "临时沙盒";
    badge.className = "chip chip-warn";
  } else if (state.isAdmin) {
    badge.textContent = "系统管理员";
    badge.className = "chip chip-rose";
  } else {
    badge.textContent = u.role_tag || "成员";
    badge.className = "chip chip-indigo";
  }

  el("profile-username").textContent = isGuest
    ? "临时体验会话 · 关闭网页自动清空"
    : `账号：@${u.username || u.id}${u.role_tag ? ` · 分工：${u.role_tag}` : ""}`;

  el("profile-info-section").classList.toggle("hidden", isGuest);
  el("profile-pwd-section").classList.toggle("hidden", isGuest);
  el("profile-guest-section").classList.toggle("hidden", !isGuest);
  if (!isGuest) {
    el("profile-edit-username").value = u.username || "";
    el("profile-edit-name").value = u.name || "";
    el("profile-edit-role").value = u.role_tag || "";
  }
  el("pwd-old").value = "";
  el("pwd-new").value = "";
  el("btn-logout").textContent = isGuest ? "结束体验并清空数据" : "退出登录";
  el("profile-dialog").showModal();
}

async function cycleAdminPerspective() {
  if (!state.isAdmin || !state.realUser) return;
  const members = state.switchableMembers || [];
  const nonAdmin = members.filter((m) => m.id !== state.realUser.id);
  const pool = nonAdmin.length ? nonAdmin : members;
  if (!pool.length) return;
  const curIdx = pool.findIndex((m) => m.id === state.activeUserId);
  const next = pool[(curIdx + 1) % pool.length];
  await switchAdminPerspective(next.id);
}

async function refreshAdminSwitchableMembers() {
  if (!state.isAdmin) return;
  try {
    const res = await api.adminSwitchableMembers();
    state.switchableMembers = res.members || [];
    renderAuthTopbar();
  } catch {
    // ignore background refresh error
  }
}

function resetAdvisorViewState() {
  const rev = el("adv-review-result");
  if (rev) {
    rev.replaceChildren();
    rev.classList.add("hidden");
  }
  const ins = el("adv-inspire-result");
  if (ins) {
    ins.replaceChildren();
    ins.classList.add("hidden");
  }
  const goal = el("adv-review-input");
  if (goal) goal.value = "";
  const pref = el("adv-inspire-pref");
  if (pref) pref.value = "";
}

async function switchAdminPerspective(targetUserId) {
  if (!state.isAdmin || !state.realUser) return;
  const members = state.switchableMembers || [];
  const matched = members.find((m) => m.id === targetUserId) || (targetUserId === state.realUser.id ? state.realUser : null);
  if (!matched) {
    showToast("目标账号不存在或不可切换");
    renderAuthTopbar();
    return;
  }
  if (matched.id === state.realUser.id) {
    clearActAsUserId();
  } else {
    setActAsUserId(matched.id);
  }
  state.activeUserId = matched.id;
  state.currentUser = matched;
  state.currentProjectId = null;
  resetAdvisorViewState();
  renderAuthTopbar();
  await switchView(state.view);
  showToast(
    matched.id === state.realUser.id
      ? `已切回管理员视角（${matched.name}）`
      : `已切换至调试视角：${matched.name}${matched.username ? ` (@${matched.username})` : ""}`
  );
}

function renderAdminUsersTable() {
  const tbody = el("admin-users-tbody");
  const q = (el("admin-user-search").value || "").trim().toLowerCase();
  const list = (state.adminUsers || []).filter((u) => {
    if (!q) return true;
    const text = `${u.username} ${u.name} ${u.role_tag} ${(u.teams || []).join(" ")}`.toLowerCase();
    return text.includes(q);
  });

  el("admin-users-summary").textContent = `共 ${(state.adminUsers || []).length} 个账号（显示 ${list.length} 个）`;
  el("admin-users-empty").classList.toggle("hidden", list.length > 0);
  tbody.replaceChildren();

  for (const u of list) {
    const tr = document.createElement("tr");

    const tdUser = document.createElement("td");
    const unameEl = document.createElement("strong");
    unameEl.textContent = u.username || u.id;
    tdUser.appendChild(unameEl);
    if (u.is_admin) {
      tdUser.appendChild(document.createTextNode(" "));
      tdUser.appendChild(makeChip("管理员", "chip-rose"));
    }
    if (u.is_self) {
      tdUser.appendChild(document.createTextNode(" "));
      tdUser.appendChild(makeChip("当前登录", "chip-indigo"));
    }

    const tdPwd = document.createElement("td");
    const pwdCode = document.createElement("code");
    pwdCode.className = "pwd-code";
    pwdCode.textContent = u.password_plain === "" ? "(空密码)" : u.password_plain;
    tdPwd.appendChild(pwdCode);

    const tdProfile = document.createElement("td");
    tdProfile.textContent = `${u.name} · ${u.role_tag || "成员"}`;

    const tdTeams = document.createElement("td");
    tdTeams.textContent = u.teams && u.teams.length ? u.teams.join("、") : "未加入小队";

    const tdStats = document.createElement("td");
    tdStats.textContent = `硬件 ${u.parts_count} · 手册 ${u.manuals_count} · 模型 ${u.models_count}`;

    const tdAct = document.createElement("td");
    tdAct.className = "col-actions";
    const actGroup = document.createElement("div");
    actGroup.className = "action-group";

    if (u.can_switch) {
      const btnSw = document.createElement("button");
      btnSw.type = "button";
      btnSw.className = u.id === state.activeUserId ? "btn-mini chip-ok" : "btn-mini";
      btnSw.textContent = u.id === state.activeUserId ? "当前视角" : "切换视角";
      btnSw.disabled = u.id === state.activeUserId;
      btnSw.addEventListener("click", async () => {
        el("admin-dialog").close();
        await switchAdminPerspective(u.id);
      });
      actGroup.appendChild(btnSw);
    }

    const btnEditUser = document.createElement("button");
    btnEditUser.type = "button";
    btnEditUser.className = "btn-mini";
    btnEditUser.textContent = "编辑";
    btnEditUser.addEventListener("click", () => {
      state.editingAdminUserId = u.id;
      el("adm-edit-username").value = u.username || "";
      el("adm-edit-password").value = u.password_plain ?? "";
      el("adm-edit-name").value = u.name || "";
      el("adm-edit-role").value = u.role_tag || "";
      el("admin-edit-user-dialog").showModal();
    });
    actGroup.appendChild(btnEditUser);

    if (!u.is_admin && !u.is_self) {
      const btnDel = document.createElement("button");
      btnDel.type = "button";
      btnDel.className = "btn-mini btn-danger-mini";
      btnDel.textContent = "删除账号";
      btnDel.addEventListener("click", async () => {
        if (!(await askConfirm({
          title: "删除用户账号",
          message: `确定永久删除账号「${u.name}」(@${u.username || u.id}) 吗？该账号名下的硬件（${u.parts_count}）、手册（${u.manuals_count}）和模型（${u.models_count}）也将被清理。`,
          confirmText: "确认删除账号",
          tone: "danger",
        }))) return;
        try {
          const res = await api.adminDeleteUser(u.id);
          if (state.activeUserId === u.id && state.realUser) {
            clearActAsUserId();
            state.activeUserId = state.realUser.id;
            state.currentUser = state.realUser;
          }
          await Promise.all([refreshAdminDialogData(), refreshAdminSwitchableMembers()]);
          await switchView(state.view);
          showToast(res.message || "账号已删除");
        } catch (err) {
          showToast(err.message);
        }
      });
      actGroup.appendChild(btnDel);
    }

    tdAct.appendChild(actGroup);
    tr.append(tdUser, tdPwd, tdProfile, tdTeams, tdStats, tdAct);
    tbody.appendChild(tr);
  }
}

async function refreshAdminDialogData() {
  const res = await api.adminListUsers();
  state.adminUsers = res.users || [];
  renderAdminUsersTable();
}

async function openAdminDialog() {
  try {
    await refreshAdminDialogData();
    el("admin-dialog").showModal();
  } catch (err) {
    showToast(err.message);
  }
}

function switchAuthTab(tab) {
  document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
    const active = btn.dataset.authTab === tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  el("auth-panel-login").classList.toggle("hidden", tab !== "login");
  el("auth-panel-register").classList.toggle("hidden", tab !== "register");
}

function openAuthDialog(allowClose = false) {
  el("btn-auth-close").classList.toggle("hidden", !allowClose);
  switchAuthTab("login");
  const dlg = el("auth-dialog");
  if (!dlg.open) dlg.showModal();
  el("login-username").focus();
}

async function enterAuthenticatedSession(authRes, { showTour = false } = {}) {
  state.authenticated = true;
  state.authMode = authRes.mode;
  state.realUser = authRes.user;
  state.isAdmin = Boolean(authRes.mode === "user" && authRes.user?.is_admin);
  state.switchableMembers = authRes.switchable_members || [];
  if (state.isAdmin && authRes.acting_as) {
    state.currentUser = authRes.acting_as;
    state.activeUserId = authRes.acting_as.id;
    if (authRes.acting_as.id !== authRes.user.id) {
      setActAsUserId(authRes.acting_as.id);
    }
  } else {
    clearActAsUserId();
    state.currentUser = authRes.user;
    state.activeUserId = authRes.user.id;
  }
  state.currentProjectId = null;
  resetAdvisorViewState();
  renderAuthTopbar();
  const dlg = el("auth-dialog");
  if (dlg.open) dlg.close();
  await switchView("inventory");
  if (showTour) {
    setTimeout(() => startFeatureTour(), 180);
  }
}

function switchSettingsTab(tab) {
  document.querySelectorAll("[data-settings-tab]").forEach((btn) => {
    const active = btn.dataset.settingsTab === tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  el("settings-tab-ai").classList.toggle("hidden", tab !== "ai");
  el("settings-tab-mcp").classList.toggle("hidden", tab !== "mcp");
}

function loadAiModelIntoForm(modelObj) {
  const card = el("ai-model-form-card");
  if (modelObj && modelObj.is_mine) {
    state.aiModelFormMode = "edit";
    state.editingAiModelId = modelObj.id;
    el("ai-model-form-title").textContent = `编辑模型：${modelObj.name}`;
    el("set-model-name").value = modelObj.name || "";
    el("set-base-url").value = modelObj.api_base_url || "";
    el("set-model").value = modelObj.model || "";
    el("set-api-key").value = "";
    el("set-model-shared").checked = Boolean(modelObj.shared_with_team);
    el("set-key-status").textContent = modelObj.has_api_key
      ? `当前已保存密钥：${modelObj.api_key_masked}（编辑时留空保留原密钥）`
      : "当前未填 API Key，请填写有效 Key。";
    el("btn-save-settings").textContent = "保存修改";
    card.classList.remove("hidden");
  } else {
    state.aiModelFormMode = "create";
    state.editingAiModelId = null;
    el("ai-model-form-title").textContent = "新增模型配置";
    el("set-model-name").value = "";
    el("set-base-url").value = "";
    el("set-model").value = "";
    el("set-api-key").value = "";
    el("set-model-shared").checked = true;
    el("set-key-status").textContent = "保存后将加入上方「已保存的模型配置」列表并自动启用。";
    el("btn-save-settings").textContent = "添加并启用模型";
    card.classList.remove("hidden");
  }
}

function renderAiSettingsPanel(settingsData, keepForm = false) {
  state.aiSettings = settingsData;
  const models = settingsData.models || [];
  el("ai-models-count").textContent = String(models.length);

  if (!keepForm) {
    if (!models.length) {
      loadAiModelIntoForm(null);
    } else {
      state.aiModelFormMode = "closed";
      state.editingAiModelId = null;
      el("ai-model-form-card").classList.add("hidden");
    }
  } else if (state.aiModelFormMode === "closed") {
    el("ai-model-form-card").classList.add("hidden");
  } else if (state.aiModelFormMode === "edit" && state.editingAiModelId) {
    const refreshed = models.find((m) => m.id === state.editingAiModelId && m.is_mine) || null;
    if (refreshed) loadAiModelIntoForm(refreshed);
    else {
      state.aiModelFormMode = "closed";
      state.editingAiModelId = null;
      el("ai-model-form-card").classList.add("hidden");
    }
  }

  const list = el("ai-models-list");
  list.replaceChildren();
  if (!models.length) {
    const emptyLi = document.createElement("li");
    emptyLi.className = "subtitle";
    emptyLi.textContent = "暂无已保存的模型，请在下方填写并添加新模型，当前自动使用本地硬件匹配引擎。";
    list.appendChild(emptyLi);
    return;
  }

  for (const m of models) {
    const li = document.createElement("li");
    const row = document.createElement("div");
    row.className = "member-row";

    const left = document.createElement("div");
    left.className = "member-actions";
    const nm = document.createElement("strong");
    nm.textContent = m.name;
    left.appendChild(nm);
    if (m.is_active) left.appendChild(makeChip("当前使用", "chip-ok"));
    if (m.is_mine && m.id === state.editingAiModelId) left.appendChild(makeChip("正在编辑", "chip-indigo"));
    if (!m.is_mine) left.appendChild(makeChip(`队友「${m.owner_name || "队友"}」共享`, "chip-loc"));
    else if (m.shared_with_team) left.appendChild(makeChip("共享给队友", "chip-loc"));

    const actions = document.createElement("div");
    actions.className = "action-group";
    if (!m.is_active) {
      const btnUse = document.createElement("button");
      btnUse.type = "button";
      btnUse.className = "btn-mini chip-ok";
      btnUse.textContent = "启用";
      btnUse.addEventListener("click", async () => {
        try {
          const updated = await api.activateAiModel(m.id);
          renderAiSettingsPanel(updated, false);
          if (state.view === "advisor") refreshAdvisorBadge();
          showToast(`已启用模型「${m.name}」`);
        } catch (err) {
          showToast(err.message);
        }
      });
      actions.appendChild(btnUse);
    }

    if (m.is_mine) {
      const btnEdit = document.createElement("button");
      btnEdit.type = "button";
      btnEdit.className = "btn-mini";
      btnEdit.textContent = "编辑";
      btnEdit.addEventListener("click", () => {
        loadAiModelIntoForm(m);
        renderAiSettingsPanel(state.aiSettings, true);
      });
      actions.appendChild(btnEdit);

      const btnDel = document.createElement("button");
      btnDel.type = "button";
      btnDel.className = "btn-mini btn-danger-mini";
      btnDel.textContent = "删除";
      btnDel.addEventListener("click", async () => {
        if (!(await askConfirm({
          title: "删除模型配置",
          message: `确定删除已保存的模型「${m.name}」(${m.model}) 吗？`,
          confirmText: "确认删除",
          tone: "danger",
        }))) return;
        try {
          const wasEditing = state.editingAiModelId === m.id;
          if (wasEditing) state.editingAiModelId = null;
          const updated = await api.deleteAiModel(m.id);
          renderAiSettingsPanel(updated, !wasEditing && state.editingAiModelId !== null);
          if (state.view === "advisor") refreshAdvisorBadge();
          showToast(`已删除模型「${m.name}」`);
        } catch (err) {
          showToast(err.message);
        }
      });
      actions.appendChild(btnDel);
    }

    row.append(left, actions);
    const sub = document.createElement("div");
    sub.className = "subtitle";
    sub.textContent = `${m.model} · ${m.api_base_url} · ${m.has_api_key ? `密钥 ${m.api_key_masked}` : "未填 API Key"}`;
    li.append(row, sub);
    list.appendChild(li);
  }
}

async function openSettingsDialog(initialTab = "ai", { nonModal = false } = {}) {
  const [s, cfg] = await Promise.all([api.getSettings(), api.getMcpConfig()]);
  renderAiSettingsPanel(s, false);

  let configText = cfg.config_json;
  try {
    const parsedCfg = JSON.parse(cfg.config_json);
    const envObj = parsedCfg?.mcpServers?.partbox?.env;
    if (envObj && window.location?.origin?.startsWith("http")) {
      envObj.PARTBOX_REMOTE_URL = window.location.origin;
      configText = JSON.stringify(parsedCfg, null, 2);
    }
  } catch {
    // keep raw config_json
  }
  state.lastMcpConfigText = configText;
  el("mcp-config-pre").textContent = configText;
  const list = el("mcp-tools-list");
  list.replaceChildren();
  for (const tool of cfg.tools) {
    const card = document.createElement("div");
    card.className = "mcp-tool-card";
    const nm = document.createElement("strong");
    nm.textContent = tool.name;
    const d = document.createElement("div");
    d.className = "subtitle";
    d.textContent = tool.description;
    card.append(nm, d);
    list.appendChild(card);
  }
  el("mcp-test-output").classList.add("hidden");
  switchSettingsTab(initialTab);
  const dlg = el("settings-dialog");
  if (nonModal) {
    if (dlg.open && !dlg.classList.contains("dialog-tour-preview")) {
      dlg.close();
    }
    dlg.classList.add("dialog-tour-preview");
    if (!dlg.open) dlg.show();
  } else {
    if (dlg.open && dlg.classList.contains("dialog-tour-preview")) {
      dlg.close();
    }
    dlg.classList.remove("dialog-tour-preview");
    if (!dlg.open) dlg.showModal();
  }
}

const FEATURE_TOUR_STEPS = [
  {
    view: "inventory",
    selector: ".brand",
    title: "欢迎来到 PartBox v3.4 功能指引",
    desc: "PartBox 是面向电赛与嵌入式开发的硬件复用资产池。接下来带你一步步体验核心功能，并在讲解 AI 与 MCP 时直接展开详细页面演示。",
    tip: "提示：支持键盘快捷操作，按 → / Enter 下一步，← 上一步，Esc 跳过。",
  },
  {
    view: "inventory",
    selector: "#btn-open-new-part",
    title: "1. 入库硬件（单件登记 + 上传手册）",
    desc: "点击「+ 入库硬件」即可登记开发板、传感器或模块：填写名称、型号、实付单价、自定义分组和所属套装名，还能一次多选上传 PDF / 图片数据手册。",
    tip: "提示：成套导入本地资料夹或订单清单时，可直接用 MCP 让 AI Agent 引导整理并推送到 VPS。",
  },
  {
    view: "inventory",
    selector: "#subview-list",
    title: "2. 编辑硬件与按套装折叠",
    desc: "同一套装的模块会自动折叠汇总显示总价与物主，点击套装整行即可展开/收起明细。点击任意散件或套装右侧的「编辑」，即可统一修改名称、单价/总价、调整数量或删除。",
    tip: "提示：误删硬件、误删整套或改错数量，按 Ctrl+Z 或点顶栏「撤回」即可恢复（含已上传手册）。",
  },
  {
    view: "projects",
    selector: "#btn-open-new-project",
    title: "3. 项目装配（锁定占用硬件）",
    desc: "在「项目装配 & 拆机」中点击「+ 新建项目」录入方案 BOM 清单，点击「装配」即可锁定占用空闲硬件，避免多人或多项目重复规划同一块板子。",
    tip: "提示：在「AI 硬件顾问」里生成的方案也可一键采纳转为项目 BOM。",
  },
  {
    view: "projects",
    selector: "#project-detail-pane",
    title: "4. 一键拆机归库（硬件循环复用）",
    desc: "电赛或原型调试完成后，在项目详情页点击「一键拆机」，项目占用的全部硬件瞬间释放回空闲资产池，供下一次项目直接复用。",
    tip: "提示：核心循环是 不断入库积累 → 装配占用 → 一键拆机归库复用。",
  },
  {
    view: "advisor",
    selector: "#view-advisor",
    title: "5. AI 硬件顾问（复用审查 & 创意灵感）",
    desc: "已为你展开「AI 硬件顾问」详细页：输入想做的项目即可审查团队现有硬件复用率与核心缺料（自动过滤杜邦线/铜柱等耗材），也可让 AI 基于现有硬件激发灵感并一键立项。",
    tip: "提示：支持在「AI & MCP」中配置 DeepSeek / 通义千问 / Gemini / Ollama 等多模型并与队友共享。",
  },
  {
    view: "inventory",
    settingsTab: "ai",
    selector: "#settings-dialog",
    title: "6. AI 模型配置详情页",
    desc: "已为你展开「AI 模型配置」详细页：可添加多个 OpenAI 兼容模型并随时切换，勾选共享后同队队友可直接使用而不会暴露你的明文 API Key。",
    tip: "提示：点右上角「+ 添加新模型」或条目右侧「编辑」即可展开表单，逻辑清晰不混淆。",
  },
  {
    view: "inventory",
    settingsTab: "mcp",
    selector: "#settings-dialog",
    title: "7. MCP 接入详情页（双核心工具）",
    desc: "已为你展开「MCP 接入与调试」详细页：上方 JSON 已自动匹配你的账号与当前网址，一键复制粘贴到 Cursor / Claude / Codex 即可启用 2 个核心工具，下方可直接点沙盒测试。",
    tip: "提示：read_hardware_inventory 供写代码 Agent 查硬件与手册；ingest_hardware_to_vps 扫本地文档并引导提问后推送到 VPS。",
  },
  {
    view: "team",
    selector: "#view-team",
    title: "8. 电赛小队共享（三人互联协同）",
    desc: "在「电赛小队」创建小队并把邀请码发给队友，入队后自动共享硬件池、在线预览下载彼此的数据手册以及共享团队 AI 模型；未入队账号彼此完全隔离。",
    tip: "提示：队友硬件支持查看与下载手册（队友只读），仅物主本人可编辑或删除自己的硬件与手册。",
  },
];

let tourIndex = -1;

function showTourLayerTop() {
  const layer = el("tour-layer");
  if (!layer) return;
  layer.classList.remove("hidden");
  if (typeof layer.showPopover === "function") {
    try {
      if (layer.matches(":popover-open")) layer.hidePopover();
      layer.showPopover();
    } catch {
      // ignore popover state error
    }
  }
}

function hideTourLayer() {
  const layer = el("tour-layer");
  if (!layer) return;
  if (typeof layer.hidePopover === "function") {
    try {
      if (layer.matches(":popover-open")) layer.hidePopover();
    } catch {
      // ignore
    }
  }
  layer.classList.add("hidden");
}

function positionTourElements() {
  const layer = el("tour-layer");
  if (!layer || layer.classList.contains("hidden") || tourIndex < 0) return;
  const step = FEATURE_TOUR_STEPS[tourIndex];
  const spot = el("tour-spotlight");
  const backdrop = el("tour-backdrop");
  const pop = el("tour-popover");

  const target = step.selector ? document.querySelector(step.selector) : null;
  const rect = target ? target.getBoundingClientRect() : null;
  const hasVisibleRect = rect && rect.width > 0 && rect.height > 0;

  if (hasVisibleRect) {
    const pad = 6;
    const visTop = Math.max(8, rect.top - pad);
    const visLeft = Math.max(8, rect.left - pad);
    const visRight = Math.min(window.innerWidth - 8, rect.right + pad);
    const visBottom = Math.min(window.innerHeight - 8, rect.bottom + pad);
    const width = Math.max(24, visRight - visLeft);
    const height = Math.max(24, visBottom - visTop);
    spot.style.top = `${visTop}px`;
    spot.style.left = `${visLeft}px`;
    spot.style.width = `${width}px`;
    spot.style.height = `${height}px`;
    spot.classList.remove("hidden");
    backdrop.classList.add("hidden");

    const pw = pop.offsetWidth || 360;
    const ph = pop.offsetHeight || 220;
    let pLeft = Math.max(12, Math.min(visLeft, window.innerWidth - pw - 12));
    let pTop = visTop + height + 14;
    if (pTop + ph > window.innerHeight - 12) {
      pTop = Math.max(12, visTop - ph - 14);
    }
    if (pTop + ph > window.innerHeight - 12 || (pTop < visBottom && pTop + ph > visTop && width > window.innerWidth * 0.55)) {
      // 若高亮区域较大（如整个列表/详细页/弹窗），将气泡靠右下角悬浮，避免遮挡主区域或溢出视口
      pTop = Math.max(12, window.innerHeight - ph - 20);
      pLeft = Math.max(12, window.innerWidth - pw - 20);
    }
    pop.style.top = `${pTop}px`;
    pop.style.left = `${pLeft}px`;
  } else {
    spot.classList.add("hidden");
    backdrop.classList.remove("hidden");
    const pw = pop.offsetWidth || 360;
    const ph = pop.offsetHeight || 220;
    pop.style.top = `${Math.max(12, Math.round((window.innerHeight - ph) / 2))}px`;
    pop.style.left = `${Math.max(12, Math.round((window.innerWidth - pw) / 2))}px`;
  }
}

async function renderTourStep() {
  if (tourIndex < 0 || tourIndex >= FEATURE_TOUR_STEPS.length) {
    await endFeatureTour();
    return;
  }
  const step = FEATURE_TOUR_STEPS[tourIndex];
  const settingsDlg = el("settings-dialog");

  try {
    if (step.settingsTab) {
      if (step.view && state.view !== step.view) {
        await switchView(step.view);
      }
      await openSettingsDialog(step.settingsTab, { nonModal: true });
    } else {
      if (settingsDlg && settingsDlg.open) {
        settingsDlg.close();
        settingsDlg.classList.remove("dialog-tour-preview");
      }
      if (step.view && state.view !== step.view) {
        await switchView(step.view);
      }
    }
  } catch {
    // keep tour interactive even if a background refresh fails
  }

  el("tour-step-badge").textContent = `第 ${tourIndex + 1} / ${FEATURE_TOUR_STEPS.length} 步`;
  el("tour-title").textContent = step.title;
  el("tour-desc").textContent = step.desc;
  el("tour-tip").textContent = step.tip || "";
  el("btn-tour-prev").disabled = tourIndex === 0;
  el("btn-tour-next").textContent = tourIndex === FEATURE_TOUR_STEPS.length - 1 ? "✓ 完成指引" : "下一步 →";

  const dots = el("tour-dots");
  dots.replaceChildren();
  for (let i = 0; i < FEATURE_TOUR_STEPS.length; i++) {
    const d = document.createElement("span");
    d.className = `tour-dot${i === tourIndex ? " active" : ""}`;
    dots.appendChild(d);
  }

  // 在打开/切换 <dialog> 之后重新置顶 popover，保证引导层始终在 Top Layer 最上方
  showTourLayerTop();
  if (step.settingsTab) {
    const dlgEl = el("settings-dialog");
    if (dlgEl) dlgEl.scrollTop = 0;
  } else {
    window.scrollTo({ top: 0, behavior: "instant" });
  }
  requestAnimationFrame(() => positionTourElements());
  setTimeout(positionTourElements, 180);
}

async function startFeatureTour() {
  if (!state.authenticated) return;
  tourIndex = 0;
  await renderTourStep();
}

async function endFeatureTour() {
  tourIndex = -1;
  hideTourLayer();
  const settingsDlg = el("settings-dialog");
  if (settingsDlg) {
    if (settingsDlg.open) settingsDlg.close();
    settingsDlg.classList.remove("dialog-tour-preview");
  }
  if (state.view !== "inventory") {
    await switchView("inventory");
  }
}

function bindAuthEvents() {
  const dlg = el("auth-dialog");
  dlg.addEventListener("cancel", (ev) => {
    if (!state.authenticated) ev.preventDefault();
  });

  document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchAuthTab(btn.dataset.authTab));
  });

  el("auth-user-pill").addEventListener("click", openProfileDialog);
  el("btn-admin-cycle-user").addEventListener("click", cycleAdminPerspective);
  el("admin-act-as-select").addEventListener("change", (ev) => {
    switchAdminPerspective(ev.target.value);
  });
  el("btn-open-admin").addEventListener("click", openAdminDialog);
  el("btn-admin-refresh").addEventListener("click", refreshAdminDialogData);
  el("admin-user-search").addEventListener("input", renderAdminUsersTable);

  el("btn-open-auth").addEventListener("click", () => openAuthDialog(Boolean(state.authenticated)));
  el("btn-profile-go-auth").addEventListener("click", () => {
    el("profile-dialog").close();
    openAuthDialog(true);
  });

  el("btn-replay-tour").addEventListener("click", () => {
    el("profile-dialog").close();
    startFeatureTour();
  });
  el("btn-tour-skip").addEventListener("click", () => endFeatureTour());
  el("btn-tour-prev").addEventListener("click", () => {
    if (tourIndex > 0) {
      tourIndex -= 1;
      renderTourStep();
    }
  });
  el("btn-tour-next").addEventListener("click", () => {
    if (tourIndex < FEATURE_TOUR_STEPS.length - 1) {
      tourIndex += 1;
      renderTourStep();
    } else {
      endFeatureTour();
    }
  });
  window.addEventListener("resize", positionTourElements);
  window.addEventListener("scroll", positionTourElements, true);
  document.addEventListener("keydown", (ev) => {
    if (tourIndex < 0) return;
    if (ev.key === "Escape") {
      ev.preventDefault();
      endFeatureTour();
    } else if (ev.key === "ArrowRight" || ev.key === "Enter") {
      ev.preventDefault();
      if (tourIndex < FEATURE_TOUR_STEPS.length - 1) {
        tourIndex += 1;
        renderTourStep();
      } else {
        endFeatureTour();
      }
    } else if (ev.key === "ArrowLeft" && tourIndex > 0) {
      ev.preventDefault();
      tourIndex -= 1;
      renderTourStep();
    }
  });

  el("btn-login-submit").addEventListener("click", async () => {
    const username = el("login-username").value.trim();
    const password = el("login-password").value;
    if (!username) return showToast("请输入账号名");
    try {
      clearActAsUserId();
      const res = await api.login({ username, password });
      setUserToken(res.token);
      el("login-password").value = "";
      showToast(`欢迎回来，${res.user.name}`);
      await enterAuthenticatedSession(res, { showTour: true });
    } catch (err) {
      showToast(err.message);
    }
  });

  el("btn-register-submit").addEventListener("click", async () => {
    const username = el("reg-username").value.trim();
    const password = el("reg-password").value;
    const name = el("reg-name").value.trim();
    const role_tag = el("reg-role").value.trim() || "硬件开发";
    if (!username) return showToast("请输入账号名");
    try {
      clearActAsUserId();
      const res = await api.register({ username, password, name, role_tag });
      setUserToken(res.token);
      el("reg-password").value = "";
      showToast(`账号「${username}」注册成功，已自动登录`);
      await enterAuthenticatedSession(res, { showTour: true });
    } catch (err) {
      showToast(err.message);
    }
  });

  el("btn-guest-start").addEventListener("click", async () => {
    try {
      const res = await api.startGuest();
      setGuestToken(res.token);
      showToast("已进入免注册体验沙盒（关闭网页即清空数据）");
      await enterAuthenticatedSession(res, { showTour: true });
    } catch (err) {
      showToast(err.message);
    }
  });

  el("btn-logout").addEventListener("click", async () => {
    const wasGuest = isGuestMode();
    const displayName = state.realUser?.name || state.currentUser?.name || "";
    if (!(await askConfirm({
      title: wasGuest ? "结束体验并清空数据" : "退出登录",
      message: wasGuest
        ? "确定结束本次免注册体验吗？当前沙盒内的临时数据将被立即清空。"
        : `确定退出当前账号「${displayName}」吗？`,
      confirmText: wasGuest ? "清空并退出" : "退出登录",
      tone: wasGuest ? "danger" : "primary",
    }))) return;
    try {
      await api.logout();
    } catch {
      // ignore logout network error
    }
    clearAllTokens();
    state.authenticated = false;
    state.authMode = null;
    state.currentUser = null;
    state.realUser = null;
    state.isAdmin = false;
    state.switchableMembers = [];
    state.adminUsers = [];
    const pdlg = el("profile-dialog");
    if (pdlg && pdlg.open) pdlg.close();
    renderAuthTopbar();
    openAuthDialog(false);
  });

  el("btn-save-profile").addEventListener("click", async () => {
    const username = el("profile-edit-username").value.trim();
    const name = el("profile-edit-name").value.trim();
    const role_tag = el("profile-edit-role").value.trim();
    if (!username) return showToast("账号名不能为空");
    try {
      const res = await api.updateProfile({ username, name, role_tag });
      const updated = res.user;
      if (state.realUser && state.realUser.id === updated.id) {
        state.realUser = updated;
      }
      if (state.currentUser && state.currentUser.id === updated.id) {
        state.currentUser = updated;
      }
      if (state.isAdmin) {
        await refreshAdminSwitchableMembers();
      } else {
        renderAuthTopbar();
      }
      el("profile-name").textContent = updated.name || updated.username;
      el("profile-username").textContent = `账号：@${updated.username}${updated.role_tag ? ` · 分工：${updated.role_tag}` : ""}`;
      await switchView(state.view);
      showToast(res.message || "账号资料已更新");
    } catch (err) {
      showToast(err.message);
    }
  });

  el("btn-adm-save-user").addEventListener("click", async () => {
    const uid = state.editingAdminUserId;
    if (!uid) return;
    const username = el("adm-edit-username").value.trim();
    const password = el("adm-edit-password").value;
    const name = el("adm-edit-name").value.trim();
    const role_tag = el("adm-edit-role").value.trim();
    if (!username) return showToast("账号名不能为空");
    try {
      const res = await api.adminUpdateUser(uid, { username, password, name, role_tag });
      el("admin-edit-user-dialog").close();
      if (state.realUser && state.realUser.id === uid) {
        state.realUser = { ...state.realUser, username: res.username, name: res.name, role_tag: res.role_tag };
      }
      if (state.currentUser && state.currentUser.id === uid) {
        state.currentUser = { ...state.currentUser, username: res.username, name: res.name, role_tag: res.role_tag };
      }
      await Promise.all([refreshAdminDialogData(), refreshAdminSwitchableMembers()]);
      await switchView(state.view);
      showToast(res.message || "账号已更新");
    } catch (err) {
      showToast(err.message);
    }
  });

  el("btn-part-adjust-qty").addEventListener("click", () => {
    const target = state.editingPart;
    if (!target) return;
    el("part-dialog").close();
    openActionDialog(target);
  });

  el("btn-part-delete").addEventListener("click", async () => {
    const target = state.editingPart;
    if (!target) return;
    if (!(await askConfirm({
      title: "移除硬件资产",
      message: `确定从资产库移除「${target.name}」吗？关联的本地手册和记录也会一并清除（可按 Ctrl+Z 撤回）。`,
      confirmText: "确认移除",
      tone: "danger",
    }))) return;
    try {
      await api.deletePart(target.id);
      el("part-dialog").close();
      showToast(`已移除「${target.name}」`);
      await refreshInventory();
    } catch (err) {
      showToast(err.message);
    }
  });

  el("btn-confirm-pwd").addEventListener("click", async () => {
    try {
      const res = await api.changePassword({
        old_password: el("pwd-old").value,
        new_password: el("pwd-new").value,
      });
      el("pwd-old").value = "";
      el("pwd-new").value = "";
      el("profile-dialog").close();
      showToast(res.message || "密码已修改");
    } catch (err) {
      showToast(err.message);
    }
  });

  el("btn-confirm-kit-edit").addEventListener("click", async () => {
    const target = state.editingKit;
    if (!target) return;
    const newKitName = el("kit-edit-name-input").value.trim();
    if (!newKitName) return showToast("套装名称不能为空");
    const val = parseFloat(el("kit-edit-price-input").value.trim());
    if (Number.isNaN(val) || val < 0) return showToast("请输入有效的非负金额");
    try {
      const res = await api.updateKit(target.kitName, {
        new_kit_name: newKitName,
        total_price: val,
      });
      if (state.expandedKits.has(target.key) && newKitName !== target.kitName) {
        state.expandedKits.delete(target.key);
        state.expandedKits.add(`${newKitName}__${state.activeUserId || ""}`);
      }
      el("kit-edit-dialog").close();
      showToast(`已更新套装「${res.kit_name}」（总价 ¥${Number(res.total_price).toFixed(2)}）`);
      await refreshInventory();
    } catch (err) {
      showToast(err.message);
    }
  });

  el("btn-kit-add-part").addEventListener("click", () => {
    const target = state.editingKit;
    if (!target) return;
    el("kit-edit-dialog").close();
    openPartDialog(null);
    el("p-kit-name").value = target.kitName;
  });

  el("btn-kit-delete").addEventListener("click", async () => {
    const target = state.editingKit;
    if (!target) return;
    if (!(await askConfirm({
      title: "删除整个套装",
      message: `确定删除套装「${target.kitName}」下的全部 ${target.partCount} 种硬件（共 ${target.totalQty} 件）及关联手册吗？删除后可按 Ctrl+Z 撤回。`,
      confirmText: "确认删除整套",
      tone: "danger",
    }))) return;
    try {
      const res = await api.deleteKit(target.kitName);
      state.expandedKits.delete(target.key);
      el("kit-edit-dialog").close();
      showToast(`已删除套装「${target.kitName}」（共 ${res.deleted_count} 项）`);
      await refreshInventory();
    } catch (err) {
      showToast(err.message);
    }
  });

  window.addEventListener("partbox:unauthorized", () => {
    if (!state.authenticated) return;
    clearAllTokens();
    state.authenticated = false;
    state.authMode = null;
    state.currentUser = null;
    state.realUser = null;
    state.isAdmin = false;
    state.switchableMembers = [];
    state.adminUsers = [];
    renderAuthTopbar();
    openAuthDialog(false);
    showToast("登录状态已过期，请重新登录或开启体验");
  });
}

async function bootstrap() {
  setupDialogs();
  bindEvents();
  bindAuthEvents();
  renderAuthTopbar();

  if (getAuthToken()) {
    try {
      const me = await api.getMe();
      if (me.authenticated && me.user) {
        await enterAuthenticatedSession(me);
        return;
      }
    } catch {
      // fall through to auth gate
    }
    clearAllTokens();
    renderAuthTopbar();
  }
  openAuthDialog(false);
}

bootstrap().catch((err) => {
  console.error(err);
  showToast(`加载失败: ${err.message}`);
});
