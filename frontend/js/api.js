/**
 * PartBox V2.0 REST API 客户端
 */

const GUEST_TOKEN_KEY = "partbox_guest_token";
const USER_TOKEN_KEY = "partbox_auth_token";
const ADMIN_ACT_AS_KEY = "partbox_admin_act_as";

export function getAuthToken() {
  return sessionStorage.getItem(GUEST_TOKEN_KEY) || localStorage.getItem(USER_TOKEN_KEY) || "";
}

export function isGuestMode() {
  return Boolean(sessionStorage.getItem(GUEST_TOKEN_KEY));
}

export function getActAsUserId() {
  if (isGuestMode()) return "";
  return sessionStorage.getItem(ADMIN_ACT_AS_KEY) || "";
}

export function setActAsUserId(uid) {
  if (uid) sessionStorage.setItem(ADMIN_ACT_AS_KEY, uid);
  else sessionStorage.removeItem(ADMIN_ACT_AS_KEY);
}

export function clearActAsUserId() {
  sessionStorage.removeItem(ADMIN_ACT_AS_KEY);
}

export function setUserToken(token) {
  sessionStorage.removeItem(GUEST_TOKEN_KEY);
  if (token) localStorage.setItem(USER_TOKEN_KEY, token);
}

export function setGuestToken(token) {
  sessionStorage.removeItem(ADMIN_ACT_AS_KEY);
  if (token) sessionStorage.setItem(GUEST_TOKEN_KEY, token);
}

export function clearAllTokens() {
  sessionStorage.removeItem(GUEST_TOKEN_KEY);
  sessionStorage.removeItem(ADMIN_ACT_AS_KEY);
  localStorage.removeItem(USER_TOKEN_KEY);
}

export function withAuthToken(url) {
  const token = getAuthToken();
  if (!token || !url) return url;
  const sep = url.includes("?") ? "&" : "?";
  let out = `${url}${sep}token=${encodeURIComponent(token)}`;
  const actAs = getActAsUserId();
  if (actAs) {
    out += `&act_as=${encodeURIComponent(actAs)}`;
  }
  return out;
}

async function request(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (!(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const token = getAuthToken();
  if (token && !headers.Authorization) {
    headers.Authorization = `Bearer ${token}`;
  }
  const actAs = getActAsUserId();
  if (actAs && !headers["X-PartBox-Act-As"]) {
    headers["X-PartBox-Act-As"] = actAs;
  }
  const resp = await fetch(url, {
    ...options,
    headers,
  });
  if (!resp.ok) {
    let msg = `请求失败 (${resp.status})`;
    try {
      const err = await resp.json();
      if (err && err.detail) msg = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
    } catch {
      // ignore json parse error
    }
    if (resp.status === 401 && !url.startsWith("/api/auth/")) {
      window.dispatchEvent(new CustomEvent("partbox:unauthorized", { detail: { message: msg } }));
    }
    throw new Error(msg);
  }
  if (resp.status === 204) return null;
  return resp.json();
}

export const api = {
  getMe: () => request("/api/auth/me"),
  login: (data) => request("/api/auth/login", { method: "POST", body: JSON.stringify(data) }),
  register: (data) => request("/api/auth/register", { method: "POST", body: JSON.stringify(data) }),
  logout: () => request("/api/auth/logout", { method: "POST" }),
  updateProfile: (data) => request("/api/auth/profile", { method: "PATCH", body: JSON.stringify(data) }),
  changePassword: (data) => request("/api/auth/change-password", { method: "POST", body: JSON.stringify(data) }),
  startGuest: () => request("/api/auth/guest", { method: "POST" }),
  cleanupGuest: (token) =>
    request(`/api/auth/guest-cleanup?token=${encodeURIComponent(token || "")}`, { method: "POST" }),

  getDashboard: (userId, scope) =>
    request(`/api/dashboard?user_id=${encodeURIComponent(userId)}&scope=${encodeURIComponent(scope)}`),

  listUsers: () => request("/api/users"),
  createUser: (data) => request("/api/users", { method: "POST", body: JSON.stringify(data) }),
  getUserNetwork: (userId) => request(`/api/users/${userId}/network`),
  createTeam: (data) => request("/api/teams", { method: "POST", body: JSON.stringify(data) }),
  updateTeam: (teamId, data) => request(`/api/teams/${teamId}`, { method: "PATCH", body: JSON.stringify(data) }),
  joinTeam: (data) => request("/api/teams/join", { method: "POST", body: JSON.stringify(data) }),
  addTeamMember: (teamId, actor_id, user_id) =>
    request(`/api/teams/${teamId}/members`, { method: "POST", body: JSON.stringify({ actor_id, user_id }) }),
  removeTeamMember: (teamId, targetUserId, actorId) =>
    request(`/api/teams/${teamId}/members/${targetUserId}?actor_id=${encodeURIComponent(actorId)}`, { method: "DELETE" }),
  transferTeamLeader: (teamId, actor_id, new_leader_id) =>
    request(`/api/teams/${teamId}/transfer-leader`, { method: "POST", body: JSON.stringify({ actor_id, new_leader_id }) }),
  disbandTeam: (teamId, actorId) =>
    request(`/api/teams/${teamId}?actor_id=${encodeURIComponent(actorId)}`, { method: "DELETE" }),

  listGroups: () => request("/api/groups"),
  createGroup: (data) => request("/api/groups", { method: "POST", body: JSON.stringify(data) }),
  updateGroup: (id, data) => request(`/api/groups/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  reorderGroups: (groupIds) => request("/api/groups/reorder", { method: "PUT", body: JSON.stringify({ group_ids: groupIds }) }),
  deleteGroup: (id) => request(`/api/groups/${id}`, { method: "DELETE" }),

  listParts: (params = {}) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.group_id) qs.set("group_id", params.group_id);
    if (params.user_id) qs.set("user_id", params.user_id);
    if (params.scope) qs.set("scope", params.scope);
    if (params.only_available) qs.set("only_available", "true");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request(`/api/parts${suffix}`);
  },
  createPart: (data) => request("/api/parts", { method: "POST", body: JSON.stringify(data) }),
  updatePart: (id, data) => request(`/api/parts/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  deletePart: (id) => request(`/api/parts/${id}`, { method: "DELETE" }),
  createKit: (data) => request("/api/parts/by-kit", { method: "POST", body: JSON.stringify(data) }),
  updateKit: (kitName, data) =>
    request("/api/parts/by-kit", { method: "PATCH", body: JSON.stringify({ kit_name: kitName, ...data }) }),
  updateKitPrice: (kitName, totalPrice) =>
    request("/api/parts/by-kit/price", { method: "PATCH", body: JSON.stringify({ kit_name: kitName, total_price: totalPrice }) }),
  deleteKit: (kitName) => request(`/api/parts/by-kit?kit_name=${encodeURIComponent(kitName)}`, { method: "DELETE" }),
  adjustStock: (id, data) => request(`/api/parts/${id}/stock`, { method: "POST", body: JSON.stringify(data) }),

  listManuals: (partId) => request(`/api/parts/${partId}/manuals`),
  uploadManual: async (partId, file, title = "", uploadedBy = "usr_me") => {
    const qs = new URLSearchParams({
      filename: file.name,
      title: title || "",
      uploaded_by: uploadedBy || "usr_me",
    });
    const headers = { "Content-Type": file.type || "application/octet-stream" };
    const token = getAuthToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const actAs = getActAsUserId();
    if (actAs) headers["X-PartBox-Act-As"] = actAs;
    const resp = await fetch(`/api/parts/${partId}/manuals?${qs.toString()}`, {
      method: "POST",
      headers,
      body: file,
    });
    if (!resp.ok) {
      let msg = `上传失败 (${resp.status})`;
      try {
        const err = await resp.json();
        if (err && err.detail) msg = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
      } catch {
        // ignore json parse error
      }
      throw new Error(msg);
    }
    return resp.json();
  },
  deleteManual: (manualId, actorId = "usr_me") =>
    request(`/api/manuals/${manualId}?actor_id=${encodeURIComponent(actorId)}`, { method: "DELETE" }),

  listAssetLogs: (changeType = "") => {
    const suffix = changeType ? `?change_type=${encodeURIComponent(changeType)}` : "";
    return request(`/api/asset-logs${suffix}`);
  },

  lookupLcsc: (q) => request(`/api/lcsc/price?q=${encodeURIComponent(q)}&online=true`),
  aiLookupPrice: (data) => request("/api/price/ai-lookup", { method: "POST", body: JSON.stringify(data) }),

  parseImport: (raw_text) => request("/api/import/parse", { method: "POST", body: JSON.stringify({ raw_text }) }),
  listKits: () => request("/api/import/kits"),
  resolveKit: (data) => request("/api/import/kit-resolve", { method: "POST", body: JSON.stringify(data) }),
  commitImport: (data) => request("/api/import/commit", { method: "POST", body: JSON.stringify(data) }),

  listProjects: () => request("/api/projects"),
  createProject: (data) => request("/api/projects", { method: "POST", body: JSON.stringify(data) }),
  getProjectDetail: (id) => request(`/api/projects/${id}`),
  deleteProject: (id) => request(`/api/projects/${id}`, { method: "DELETE" }),
  addBomItem: (projectId, data) => request(`/api/projects/${projectId}/bom`, { method: "POST", body: JSON.stringify(data) }),
  deleteBomItem: (itemId) => request(`/api/projects/bom/${itemId}`, { method: "DELETE" }),
  assembleProject: (projectId, actor_id) =>
    request(`/api/projects/${projectId}/assemble`, { method: "POST", body: JSON.stringify({ allow_partial: true, actor_id }) }),
  disassembleProject: (projectId, actor_id) =>
    request(`/api/projects/${projectId}/disassemble?actor_id=${encodeURIComponent(actor_id)}`, { method: "POST" }),

  getSettings: () => request("/api/settings"),
  updateSettings: (data) => request("/api/settings", { method: "PUT", body: JSON.stringify(data) }),
  createAiModel: (data) => request("/api/settings/models", { method: "POST", body: JSON.stringify(data) }),
  updateAiModel: (id, data) => request(`/api/settings/models/${id}`, { method: "PUT", body: JSON.stringify(data) }),
  activateAiModel: (id) => request(`/api/settings/models/${id}/activate`, { method: "POST" }),
  deleteAiModel: (id) => request(`/api/settings/models/${id}`, { method: "DELETE" }),
  aiReview: (data) => request("/api/ai/review", { method: "POST", body: JSON.stringify(data) }),
  aiInspire: (data) => request("/api/ai/inspire", { method: "POST", body: JSON.stringify(data) }),
  adoptProject: (data) => request("/api/ai/adopt-project", { method: "POST", body: JSON.stringify(data) }),

  getMcpConfig: () => request("/api/mcp/config"),
  testMcpTool: (name, args) => request("/api/mcp/test", { method: "POST", body: JSON.stringify({ name, arguments: args }) }),

  getUndoStatus: () => request("/api/undo/status"),
  undo: () => request("/api/undo", { method: "POST" }),

  adminListUsers: () => request("/api/admin/users"),
  adminSwitchableMembers: () => request("/api/admin/switchable-members"),
  adminUpdateUser: (userId, data) => request(`/api/admin/users/${encodeURIComponent(userId)}`, { method: "PATCH", body: JSON.stringify(data) }),
  adminDeleteUser: (userId) => request(`/api/admin/users/${encodeURIComponent(userId)}`, { method: "DELETE" }),
};
