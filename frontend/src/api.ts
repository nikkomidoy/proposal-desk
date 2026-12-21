export type JobStatus = 'new' | 'shortlisted' | 'dismissed' | 'applied';
export type ProposalStatus =
  'drafting' | 'draft' | 'previewed' | 'submitting' | 'submitted' | 'unknown';

export interface Answer {
  question: string;
  answer: string;
}

export interface Proposal {
  id: number;
  status: ProposalStatus;
  cover_letter: string;
  answers: Answer[];
  bid_amount: string | null;
  bid_rationale: string;
  review_notes: string[];
  preview: Record<string, unknown>;
  preview_id: string;
  error: string;
  submitted_at: string | null;
  updated_at: string;
}

export interface JobSummary {
  id: number;
  status: JobStatus;
  title: string;
  url: string;
  job_type: string;
  budget: string;
  skills: string[];
  proposals: string;
  connects_cost: number | null;
  can_apply: boolean | null;
  posted: string;
  fit_score: number | null;
  fit_verdict: string;
  fit_summary: string;
  fit_error: string;
  proposal_status: ProposalStatus | null;
}

export interface Job extends JobSummary {
  description: string;
  client: Record<string, unknown>;
  screening_questions: string[];
  fit_strengths: string[];
  fit_concerns: string[];
  proposal: Proposal | null;
}

export interface Overview {
  user: string;
  upwork: {
    signed_in: boolean;
    ready: boolean;
    account: string;
    accounts: { org_uid: string; label: string }[];
    error: string;
  };
  claude_ready: boolean;
  profile_ready: boolean;
  has_searches: boolean;
  counts: Partial<Record<JobStatus, number>>;
  last_scan: {
    status: 'queued' | 'running' | 'done' | 'failed';
    created_at: string;
    jobs_seen: number;
    jobs_new: number;
    message: string;
  } | null;
}

export class ApiError extends Error {
  needsPolicyAck: boolean;
  constructor(message: string, needsPolicyAck = false) {
    super(message);
    this.needsPolicyAck = needsPolicyAck;
  }
}

function csrfToken(): string {
  return document.cookie.match(/(?:^|; )csrftoken=([^;]+)/)?.[1] ?? '';
}

/** DRF errors are either {detail} or {field: [messages]}. */
function errorText(body: unknown): string {
  if (typeof body === 'string') return body;
  if (Array.isArray(body)) return body.map(errorText).filter(Boolean).join(' ');
  if (body && typeof body === 'object') {
    const { detail, ...fields } = body as Record<string, unknown>;
    return typeof detail === 'string' ? detail : errorText(Object.values(detail ? body : fields));
  }
  return '';
}

export async function api<T = void>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch(`/api/${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let data: unknown;
  try {
    data = text ? JSON.parse(text) : undefined;
  } catch {
    data = undefined;
  }
  if (response.status === 403 && /credentials/i.test(errorText(data))) {
    window.location.assign('/admin/login/?next=/');
  }
  if (!response.ok) {
    const flagged = (data as { needs_policy_ack?: boolean } | undefined)?.needs_policy_ack;
    throw new ApiError(
      errorText(data) || `Something went wrong (HTTP ${response.status}).`,
      flagged,
    );
  }
  return data as T;
}
