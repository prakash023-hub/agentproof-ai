export async function request(path, token, options = {}) {
  const response = await fetch(`/api${path}`, {
    ...options,
    headers: { ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      Authorization: `Bearer ${token}`, ...options.headers },
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail || response.statusText);
    throw new Error(detail);
  }
  return response;
}
export async function json(path, token, body) {
  const response = await request(path, token, body === undefined ? {} : { method: 'POST', body: JSON.stringify(body) });
  return response.json();
}
export function canApprove(plan, reviewed, reviewer, confirmation) {
  return plan?.status === 'verified' && reviewed && reviewer.trim().length >= 2 && confirmation === 'APPROVE';
}
