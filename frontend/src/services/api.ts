import { Claim, PartPricingResponse, ActivePolicy, AuthUser, UserRole } from '../types';

const API_ROOT = import.meta.env.VITE_API_BASE_URL || '';
const API_BASE = `${API_ROOT}/api/v1`;

export interface HealthStatus {
  status: 'healthy' | 'degraded' | string;
  service?: string;
  version?: string;
}

export function getAuthHeaders(): Record<string, string> {
  const token = localStorage.getItem('autoclaim_token');
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export function getStoredUser(): AuthUser | null {
  try {
    const raw = localStorage.getItem('autoclaim_user');
    return raw ? (JSON.parse(raw) as AuthUser) : null;
  } catch {
    return null;
  }
}

export function clearAuthStorage(): void {
  localStorage.removeItem('autoclaim_token');
  localStorage.removeItem('autoclaim_user');
}

async function authFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const headers: Record<string, string> = {
    ...(init.headers as Record<string, string> | undefined),
    ...getAuthHeaders(),
  };
  const res = await fetch(input, { ...init, headers });
  if (res.status === 401) {
    clearAuthStorage();
    window.dispatchEvent(new Event('autoclaim:unauthorized'));
  }
  return res;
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

export async function loginUser(email: string, password: string): Promise<{ access_token: string; user: AuthUser }> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Invalid email or password' }));
    throw new Error(err.detail || 'Invalid email or password');
  }
  const data = await res.json();
  localStorage.setItem('autoclaim_token', data.access_token);
  localStorage.setItem('autoclaim_user', JSON.stringify(data.user));
  return data;
}

export async function registerUser(
  name: string,
  email: string,
  password: string
): Promise<{ access_token: string; user: AuthUser }> {
  const res = await fetch(`${API_BASE}/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, email, password }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Registration failed' }));
    throw new Error(err.detail || 'Registration failed');
  }
  const data = await res.json();
  localStorage.setItem('autoclaim_token', data.access_token);
  localStorage.setItem('autoclaim_user', JSON.stringify(data.user));
  return data;
}

export async function logoutUser(): Promise<void> {
  try {
    await authFetch(`${API_BASE}/auth/logout`, { method: 'POST' });
  } catch {
    // ignore network errors on logout
  } finally {
    clearAuthStorage();
  }
}

export async function fetchMe(): Promise<AuthUser> {
  const res = await authFetch(`${API_BASE}/auth/me`);
  if (!res.ok) {
    throw new Error('Session expired');
  }
  const data = await res.json();
  const user: AuthUser = {
    id: data.id,
    name: data.name,
    email: data.email,
    role: data.role,
    is_active: data.is_active,
  };
  localStorage.setItem('autoclaim_user', JSON.stringify(user));
  return user;
}

export async function fetchActivePolicies(): Promise<ActivePolicy[]> {
  const res = await authFetch(`${API_BASE}/policies`);
  if (!res.ok) throw new Error('Failed to fetch active policies');
  return res.json();
}

export async function fetchClaims(statusFilter?: string): Promise<Claim[]> {
  const url = statusFilter ? `${API_BASE}/claims/?status_filter=${statusFilter}` : `${API_BASE}/claims/`;
  const res = await authFetch(url);
  if (!res.ok) throw new Error('Failed to fetch claims');
  return res.json();
}

export async function fetchClaimDetail(claimId: string): Promise<Claim> {
  const res = await authFetch(`${API_BASE}/claims/${claimId}`);
  if (!res.ok) throw new Error('Failed to fetch claim detail');
  return res.json();
}

export async function submitClaimMultipart(formData: FormData): Promise<any> {
  const res = await authFetch(`${API_BASE}/claims/submit-multipart`, {
    method: 'POST',
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Submission failed' }));
    throw new Error(err.detail || 'Submission failed');
  }
  return res.json();
}

export async function recordOverride(
  claimId: string,
  surveyorId: string,
  reason: string,
  updatedLineItems: any[],
  decision?: string
): Promise<any> {
  const res = await authFetch(`${API_BASE}/claims/${claimId}/override`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      surveyor_id: surveyorId,
      reason,
      updated_line_items: updatedLineItems,
      decision,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Failed to save override' }));
    throw new Error(err.detail || 'Failed to save override');
  }
  return res.json();
}

export async function rejectClaim(claimId: string, reason: string): Promise<any> {
  const res = await authFetch(`${API_BASE}/claims/${claimId}/reject`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Failed to reject claim' }));
    throw new Error(err.detail || 'Failed to reject claim');
  }
  return res.json();
}

export async function authorizeClaim(claimId: string, remarks?: string): Promise<any> {
  const res = await authFetch(`${API_BASE}/claims/${claimId}/authorize`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ remarks }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Failed to authorize claim' }));
    throw new Error(err.detail || 'Failed to authorize claim');
  }
  return res.json();
}

export async function assignClaim(
  claimId: string,
  payload: { assigned_middle_man_id?: string; assigned_surveyer_id?: string; next_status?: string }
): Promise<any> {
  const res = await authFetch(`${API_BASE}/claims/${claimId}/assign`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Failed to assign claim' }));
    throw new Error(err.detail || 'Failed to assign claim');
  }
  return res.json();
}

export async function submitSurveyReport(claimId: string, surveyReport: string, notes?: string): Promise<any> {
  const res = await authFetch(`${API_BASE}/claims/${claimId}/survey`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ survey_report: surveyReport, notes }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Failed to submit survey' }));
    throw new Error(err.detail || 'Failed to submit survey');
  }
  return res.json();
}

export async function fetchUsers(): Promise<AuthUser[]> {
  const res = await authFetch(`${API_BASE}/users`);
  if (!res.ok) throw new Error('Failed to fetch users');
  return res.json();
}

export async function createUser(payload: {
  name: string;
  email: string;
  password: string;
  role: UserRole;
}): Promise<AuthUser> {
  const res = await authFetch(`${API_BASE}/users`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Failed to create user' }));
    throw new Error(err.detail || 'Failed to create user');
  }
  return res.json();
}

export async function updateUserRole(userId: string, role: UserRole): Promise<AuthUser> {
  const res = await authFetch(`${API_BASE}/users/${userId}/role`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ role }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Failed to update role' }));
    throw new Error(err.detail || 'Failed to update role');
  }
  return res.json();
}

export function getStorageFileUrl(key?: string): string {
  if (!key) return '';
  return `${API_BASE}/files/${key}`;
}

export async function fetchPartPricing(partCode: string, tierName: string): Promise<PartPricingResponse> {
  const url = `${API_BASE}/rates/part-pricing?part_code=${encodeURIComponent(partCode)}&tier_name=${encodeURIComponent(tierName)}`;
  const res = await authFetch(url);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Failed to fetch part pricing' }));
    throw new Error(err.detail || 'Failed to fetch part pricing');
  }
  return res.json();
}
