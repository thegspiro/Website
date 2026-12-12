// Calls to the portal API. Every call sends X-Requested-With, which the API
// requires; calls that change something also send the session's CSRF token.

export class ApiError extends Error {
  readonly status: number;
  readonly problems: { field: string; message: string }[];

  constructor(status: number, message: string, problems: { field: string; message: string }[] = []) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.problems = problems;
  }
}

let csrfToken = '';

export function setCsrfToken(token: string): void {
  csrfToken = token;
}

// `csrfToken` sends a given token for this one call instead of the shared
// one, without changing what later calls send.
export async function api<T>(
  path: string,
  init: { method?: string; body?: unknown; csrfToken?: string } = {}
): Promise<T> {
  const method = init.method ?? 'GET';
  const headers: Record<string, string> = { 'X-Requested-With': 'logbook-portal', Accept: 'application/json' };
  if (method !== 'GET') {
    headers['Content-Type'] = 'application/json';
    const token = init.csrfToken ?? csrfToken;
    if (token) headers['X-CSRF-Token'] = token;
  }
  let response: Response;
  try {
    response = await fetch(`/api/portal${path}`, {
      method,
      headers,
      credentials: 'same-origin',
      body: method === 'GET' ? undefined : JSON.stringify(init.body ?? {}),
    });
  } catch {
    throw new ApiError(0, 'Could not reach the server. Check your connection and try again.');
  }
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const body = (data ?? {}) as { detail?: unknown; problems?: unknown };
    const message = typeof body.detail === 'string' ? body.detail : 'Something went wrong. Try again.';
    const problems = Array.isArray(body.problems) ? (body.problems as { field: string; message: string }[]) : [];
    throw new ApiError(response.status, message, problems);
  }
  return data as T;
}

export interface Me {
  user: { id: number; name: string; email: string; role: string; is_primary: boolean };
  department: { id: number; name: string };
  csrf_token: string;
}

export interface TicketSummary {
  id: number;
  subject: string;
  status: TicketStatus;
  created_at: string;
  last_activity_at: string;
}

export interface TicketMessage {
  id: number;
  author_type: 'customer' | 'admin';
  author_name: string;
  body: string;
  created_at: string;
}

export interface DepartmentInfo {
  department: { name: string; department_type: string; location: string; hosting: string };
  plan: { name: string; renews_on: string | null; minutes_bought: number; minutes_used: number };
  contacts: { id: number; name: string; role: string; email: string; phone: string; is_primary: boolean }[];
}

export interface InviteDetails {
  name: string;
  email: string;
  department: string;
  secret: string;
  otpauth_uri: string;
  qr_svg: string;
  min_password_length: number;
}

export type TicketStatus = 'new' | 'waiting_on_us' | 'waiting_on_customer' | 'resolved' | 'closed';

// Customer-facing names; the admin pages use the support team's view.
export const STATUS_LABELS: Record<TicketStatus, string> = {
  new: 'Received',
  waiting_on_us: 'With support',
  waiting_on_customer: 'Waiting on you',
  resolved: 'Resolved',
  closed: 'Closed',
};

export function formatWhen(iso: string): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return '';
  return when.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

export type QuoteStatus = 'sent' | 'accepted' | 'declined' | 'withdrawn';

export interface QuoteSummary {
  id: number;
  title: string;
  status: QuoteStatus;
  total_cents: number;
  valid_until: string | null;
  expired: boolean;
  sent_at: string | null;
  decided_at: string | null;
}

export interface QuoteDetail {
  quote: QuoteSummary & { note: string; version: string };
  items: { description: string; kind: 'service' | 'hours'; quantity: string; unit_cents: number; line_cents: number }[];
}

export const QUOTE_STATUS_LABELS: Record<QuoteStatus, string> = {
  sent: 'Waiting for your answer',
  accepted: 'Accepted',
  declined: 'Declined',
  withdrawn: 'Withdrawn',
};

/** Whole cents as dollars: 123450 -> "$1,234.50". */
export function money(cents: number): string {
  return (cents / 100).toLocaleString('en-US', { style: 'currency', currency: 'USD' });
}
