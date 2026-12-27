/**
 * Tiny typed-by-convention REST client for the Krikbuzz Live API.
 *
 * In development Vite proxies /api and /ws to FastAPI. In production FastAPI
 * serves this bundle, so relative URLs hit the same origin. For split hosting
 * (e.g. frontend on Vercel + backend on Render) set VITE_API_BASE_URL and
 * VITE_WS_BASE_URL at build time.
 */

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '');
const WS_BASE = (import.meta.env.VITE_WS_BASE_URL || '').replace(/\/+$/, '');

export class ApiError extends Error {
  constructor(message, { status = 0, data = null, network = false } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.data = data;
    this.network = network;
  }
}

function extractMessage(status, data) {
  const detail = data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => (typeof item === 'string' ? item : item?.msg))
      .filter(Boolean)
      .map((text) => text.replace(/^Value error,\s*/i, ''));
    if (parts.length) return parts.join(' ');
  }
  if (status === 429) return 'Too many requests. Please slow down and try again.';
  if (status === 401) return 'Please log in to continue.';
  if (status === 403) return "You don't have permission to do that.";
  if (status === 404) return 'That resource was not found.';
  if (status === 422) return 'Please check the information you entered.';
  if (status === 0) return 'Cannot reach the server. Check your connection and try again.';
  return `Request failed (HTTP ${status}). Please try again.`;
}

async function request(path, { method = 'GET', body, token, signal } = {}) {
  const headers = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = `Bearer ${token}`;

  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch (error) {
    if (error?.name === 'AbortError') throw error;
    throw new ApiError(extractMessage(0, null), { status: 0, network: true });
  }

  const raw = await response.text();
  let data = null;
  if (raw) {
    try {
      data = JSON.parse(raw);
    } catch {
      data = null;
    }
  }
  if (!response.ok) {
    throw new ApiError(extractMessage(response.status, data), { status: response.status, data });
  }
  return data;
}

export function buildWsUrl(matchId, since) {
  let base = WS_BASE;
  if (!base) {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    base = `${protocol}//${window.location.host}`;
  }
  const params = new URLSearchParams({ matchId, since: String(Math.max(0, Number(since) || 0)) });
  return `${base}/ws?${params.toString()}`;
}

export const api = {
  health: () => request('/api/health'),
  meta: (options) => request('/api/meta', options),
  signup: (payload) => request('/api/auth/signup', { method: 'POST', body: payload }),
  login: (payload) => request('/api/auth/login', { method: 'POST', body: payload }),
  me: (token, options) => request('/api/auth/me', { token, ...options }),
  matches: (options) => request('/api/matches', options),
  match: (matchId, options) => request(`/api/matches/${encodeURIComponent(matchId)}`, options),
  balls: (matchId, since = 0, options) =>
    request(`/api/matches/${encodeURIComponent(matchId)}/balls?since=${since}`, options),
  leaderboard: (matchId, options) =>
    request(`/api/matches/${encodeURIComponent(matchId)}/leaderboard`, options),
  chatHistory: (matchId, limit = 50, options) =>
    request(`/api/matches/${encodeURIComponent(matchId)}/chat?limit=${limit}`, options),
  ask: (matchId, question) =>
    request(`/api/matches/${encodeURIComponent(matchId)}/ask`, {
      method: 'POST',
      body: { question },
    }),
  myPredictions: (matchId, token, options) =>
    request(`/api/matches/${encodeURIComponent(matchId)}/predictions/me`, { token, ...options }),
  predict: (matchId, payload, token) =>
    request(`/api/matches/${encodeURIComponent(matchId)}/predictions`, {
      method: 'POST',
      body: payload,
      token,
    }),
  sendChat: (matchId, text, token) =>
    request(`/api/matches/${encodeURIComponent(matchId)}/chat`, {
      method: 'POST',
      body: { text },
      token,
    }),
};
