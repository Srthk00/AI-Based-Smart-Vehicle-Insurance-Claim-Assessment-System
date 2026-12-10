import { Claim, PartPricingResponse, ActivePolicy } from '../types';

// In dev, Vite's proxy (see vite.config.ts) forwards '/api' to localhost:8000, so
// the relative path works with no env var needed. In production (frontend and
// backend deployed separately), set VITE_API_BASE_URL to the backend's full URL,
// e.g. VITE_API_BASE_URL=https://your-api.onrender.com
const API_ROOT = import.meta.env.VITE_API_BASE_URL || '';
const API_BASE = `${API_ROOT}/api/v1`;

export interface HealthStatus {
  status: 'healthy' | 'degraded' | string;
  service?: string;
  version?: string;
}

export async function fetchHealth(): Promise<{ ok: boolean; latencyMs: number; data?: HealthStatus }> {
  const start = performance.now();
  const res = await fetch(`${API_ROOT}/health`);
  const latencyMs = Math.round(performance.now() - start);
  if (!res.ok) {
    return { ok: false, latencyMs };
  }
  const data: HealthStatus = await res.json();
  return { ok: true, latencyMs, data };
}

export async function fetchActivePolicies(): Promise<ActivePolicy[]> {
  const res = await fetch(`${API_BASE}/policies`);
  if (!res.ok) throw new Error('Failed to fetch active policies');
  return res.json();
}

export async function fetchClaims(statusFilter?: string): Promise<Claim[]> {
  const url = statusFilter ? `${API_BASE}/claims/?status_filter=${statusFilter}` : `${API_BASE}/claims/`;
  const res = await fetch(url);
  if (!res.ok) throw new Error('Failed to fetch claims');
  return res.json();
}

export async function fetchClaimDetail(claimId: string): Promise<Claim> {
  const res = await fetch(`${API_BASE}/claims/${claimId}`);
  if (!res.ok) throw new Error('Failed to fetch claim detail');
  return res.json();
}

export async function submitClaimMultipart(formData: FormData): Promise<any> {
  const res = await fetch(`${API_BASE}/claims/submit-multipart`, {
    method: 'POST',
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Submission failed' }));
    throw new Error(err.detail || 'Submission failed');
  }
  return res.json();
}

export async function submitClaimJson(payload: any): Promise<any> {
  const res = await fetch(`${API_BASE}/claims/submit`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error('Failed to submit claim');
  return res.json();
}

export async function recordOverride(
  claimId: string,
  surveyorId: string,
  reason: string,
  updatedLineItems: any[],
  decision?: string
): Promise<any> {
  const res = await fetch(`${API_BASE}/claims/${claimId}/override`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
    body: JSON.stringify({
      surveyor_id: surveyorId,
      reason,
      updated_line_items: updatedLineItems,
      decision,
    }),
  });
  if (!res.ok) throw new Error('Failed to save override');
  return res.json();
}

export async function finalizeDecision(
  claimId: string,
  surveyorId: string,
  action: 'APPROVED' | 'REJECTED',
  remarks: string
): Promise<any> {
  const res = await fetch(`${API_BASE}/claims/${claimId}/decision`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
    body: JSON.stringify({
      surveyor_id: surveyorId,
      action,
      remarks,
    }),
  });
  if (!res.ok) throw new Error('Failed to finalize decision');
  return res.json();
}

function getAuthHeaders(): Record<string, string> {
  const token = localStorage.getItem('autoclaim_token');
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function loginSurveyor(username: string, password: string): Promise<{ access_token: string; username: string; role: string }> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) throw new Error('Invalid surveyor credentials');
  const data = await res.json();
  localStorage.setItem('autoclaim_token', data.access_token);
  localStorage.setItem('autoclaim_user', JSON.stringify({ username: data.username, role: data.role }));
  return data;
}

export function logoutSurveyor(): void {
  localStorage.removeItem('autoclaim_token');
  localStorage.removeItem('autoclaim_user');
}

export function getStorageFileUrl(key?: string): string {
  if (!key) return '';
  return `${API_BASE}/files/${key}`;
}

export async function fetchPartPricing(partCode: string, tierName: string): Promise<PartPricingResponse> {
  const url = `${API_BASE}/rates/part-pricing?part_code=${encodeURIComponent(partCode)}&tier_name=${encodeURIComponent(tierName)}`;
  const res = await fetch(url);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Failed to fetch part pricing' }));
    throw new Error(err.detail || 'Failed to fetch part pricing');
  }
  return res.json();
}
