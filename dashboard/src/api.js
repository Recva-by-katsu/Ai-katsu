// KATSU AI API client — talks to FastAPI backend via /v1
const BASE = import.meta.env.VITE_API_BASE || '';

function token() {
  return localStorage.getItem('katsu_token') || '';
}

export async function api(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...options.headers };
  const t = token();
  if (t) headers['Authorization'] = `Bearer ${t}`;
  const res = await fetch(`${BASE}${path}`, { ...options, headers });
  const text = await res.text();
  let data;
  try { data = JSON.parse(text); } catch { data = text; }
  if (!res.ok) {
    const msg = data?.detail || data?.message || `Request failed (${res.status})`;
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
  }
  return data;
}

export async function apiUpload(path, formData) {
  const headers = {};
  const t = token();
  if (t) headers['Authorization'] = `Bearer ${t}`;
  const res = await fetch(`${BASE}${path}`, { method: 'POST', headers, body: formData });
  const data = await res.json();
  if (!res.ok) throw new Error(data?.detail || `Upload failed (${res.status})`);
  return data;
}

export const auth = {
  login: (email, password) => api('/v1/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) }),
  me: () => api('/v1/auth/me'),
};

// Authenticated file download (exports, JSON dumps).
export async function downloadFile(path, filename) {
  const headers = {};
  const t = token();
  if (t) headers['Authorization'] = `Bearer ${t}`;
  const res = await fetch(`${BASE}${path}`, { headers });
  if (!res.ok) throw new Error(`Download failed (${res.status})`);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename || 'katsu-export.json';
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

// Consume authenticated progress without buffering the entire render response.
export async function apiStream(path, onEvent, signal) {
  const res = await fetch(`${BASE}${path}`, {
    method: 'POST', signal,
    headers: { Authorization: `Bearer ${token()}` },
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.detail || `Render request failed (${res.status})`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  let terminal = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      pending += decoder.decode(value, { stream: !done });
      const lines = pending.split('\n');
      pending = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        onEvent(event);
        if (event.type === 'done' || event.type === 'error') terminal = true;
      }
      if (pending.length > 16384) throw new Error('Progress event too large');
      if (done) break;
    }
    if (!terminal) throw new Error('Render stream ended without a result. Refresh status; do not auto-retry.');
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
