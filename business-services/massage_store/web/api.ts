const API_BASE = "/api/v1/biz/massage_store";

export interface Store {
  id: string;
  name: string;
  address: string;
  manager_user_id: string | null;
  drawer_id: string;
  status: string;
  created_at?: string;
  updated_at?: string;
}

export interface Device {
  id: string;
  store_id: string;
  store_name?: string | null;
  code: string;
  model: string;
  serial_no: string;
  status: "normal" | "fault" | "repairing" | "disabled";
  installed_at: string | null;
  note: string;
}

export interface Ticket {
  id: string;
  device_id: string;
  device_code?: string | null;
  device_model?: string | null;
  store_id: string;
  store_name?: string | null;
  reporter_user_id: string;
  assignee_user_id: string | null;
  title: string;
  description: string;
  photo_asset_ids: string[];
  ai_suggestion: string | null;
  status: "open" | "assigned" | "resolved" | "closed";
  resolution: string | null;
  closed_at: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface InspectionItem {
  key: string;
  label?: string;
  passed?: boolean;
  note?: string;
}

export interface Inspection {
  id: string;
  store_id: string;
  store_name?: string | null;
  inspector_user_id: string;
  kind: string;
  kind_label?: string;
  items_json: InspectionItem[];
  photo_asset_ids: string[];
  passed: boolean;
  created_at?: string;
}

export interface InspectionTemplate {
  kind: "open" | "close" | "hygiene" | "device";
  label: string;
  items: { key: string; label: string }[];
}

export interface Therapist {
  id: string;
  store_id: string;
  store_name?: string | null;
  name: string;
  user_id: string | null;
  certificates_json: Record<string, string>[];
  hired_at: string | null;
  active: boolean;
}

export interface Dashboard {
  store_count: number;
  device_total: number;
  fault_device_count: number;
  fault_rate: number;
  top_fault_models: { model: string; ticket_count: number }[];
  open_ticket_count: number;
  avg_repair_hours: number | null;
  inspection_pass_rate_7d: number | null;
  inspection_pass_rate_30d: number | null;
  inspection_total_7d: number;
  inspection_total_30d: number;
  missed_today: { store_id: string; store_name: string; missing_kinds: string[] }[];
  generated_at: string;
}

export interface DeviceDetail {
  device: Device;
  store: Store;
  recent_tickets: Ticket[];
  scan_path: string;
}

async function request<T>(token: string, path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers ?? {});
  headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!resp.ok) {
    if (resp.status === 401 && typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("ms:auth-expired"));
    }
    let message = `请求失败 (${resp.status})`;
    try {
      const data = await resp.json();
      if (typeof data?.detail === "string") message = data.detail;
      else if (Array.isArray(data?.detail) && data.detail[0]?.msg) message = String(data.detail[0].msg);
    } catch {
      // ignore non-json error bodies
    }
    throw new Error(message);
  }
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const bizApi = {
  listStores: (token: string) => request<Store[]>(token, "/stores"),
  createStore: (token: string, payload: Record<string, unknown>) =>
    request<Store>(token, "/stores", { method: "POST", body: JSON.stringify(payload) }),
  updateStore: (token: string, id: string, payload: Record<string, unknown>) =>
    request<Store>(token, `/stores/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),

  listDevices: (token: string, storeId?: string) => request<Device[]>(token, `/devices${qs({ store_id: storeId })}`),
  createDevice: (token: string, payload: Record<string, unknown>) =>
    request<Device>(token, "/devices", { method: "POST", body: JSON.stringify(payload) }),
  updateDevice: (token: string, id: string, payload: Record<string, unknown>) =>
    request<Device>(token, `/devices/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  getDeviceByCode: (token: string, code: string) =>
    request<DeviceDetail>(token, `/devices/by-code/${encodeURIComponent(code)}`),

  listTickets: (token: string, params: { status?: string; store_id?: string; device_id?: string } = {}) =>
    request<Ticket[]>(token, `/tickets${qs(params)}`),
  createTicket: (token: string, payload: Record<string, unknown>) =>
    request<Ticket>(token, "/tickets", { method: "POST", body: JSON.stringify(payload) }),
  assignTicket: (token: string, id: string, assigneeUserId?: string) =>
    request<Ticket>(token, `/tickets/${id}/assign`, {
      method: "POST",
      body: JSON.stringify(assigneeUserId ? { assignee_user_id: assigneeUserId } : {}),
    }),
  resolveTicket: (token: string, id: string, resolution: string) =>
    request<Ticket>(token, `/tickets/${id}/resolve`, { method: "POST", body: JSON.stringify({ resolution }) }),
  closeTicket: (token: string, id: string) =>
    request<Ticket>(token, `/tickets/${id}/close`, { method: "POST", body: JSON.stringify({}) }),

  listTemplates: (token: string) => request<{ templates: InspectionTemplate[] }>(token, "/inspections/templates"),
  listInspections: (token: string, params: { store_id?: string; kind?: string } = {}) =>
    request<Inspection[]>(token, `/inspections${qs(params)}`),
  createInspection: (token: string, payload: Record<string, unknown>) =>
    request<Inspection>(token, "/inspections", { method: "POST", body: JSON.stringify(payload) }),

  listTherapists: (token: string, params: { store_id?: string; active?: boolean } = {}) =>
    request<Therapist[]>(token, `/therapists${qs(params)}`),
  createTherapist: (token: string, payload: Record<string, unknown>) =>
    request<Therapist>(token, "/therapists", { method: "POST", body: JSON.stringify(payload) }),
  updateTherapist: (token: string, id: string, payload: Record<string, unknown>) =>
    request<Therapist>(token, `/therapists/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),

  getDashboard: (token: string) => request<Dashboard>(token, "/dashboard"),

  uploadPhoto: async (token: string, drawerId: string, file: File): Promise<string> => {
    const form = new FormData();
    form.append("file", file);
    form.append("commit_message", "门店现场照片");
    form.append("notify_mode", "silent");
    const resp = await fetch(`/api/v1/drawers/${encodeURIComponent(drawerId)}/assets`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: form,
    });
    if (!resp.ok) {
      let message = `上传失败 (${resp.status})`;
      try {
        const data = await resp.json();
        if (typeof data?.detail === "string") message = data.detail;
      } catch {
        // ignore non-json error bodies
      }
      throw new Error(message);
    }
    const asset = (await resp.json()) as { id: string };
    return asset.id;
  },
};
