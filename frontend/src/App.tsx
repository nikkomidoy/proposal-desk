import { useCallback, useEffect, useState } from 'react';
import { api, type JobStatus, type JobSummary, type Overview } from './api';
import { JobView } from './JobView';
import { Setup } from './Setup';

const TABS: { status: JobStatus; label: string }[] = [
  { status: 'new', label: 'New' },
  { status: 'shortlisted', label: 'Shortlisted' },
  { status: 'applied', label: 'Applied' },
  { status: 'dismissed', label: 'Dismissed' },
];

const EMPTY: Record<JobStatus, string> = {
  new: 'No new jobs. Find jobs now, or paste a job link above.',
  shortlisted: 'Shortlist a job to keep it here.',
  applied: 'Jobs you apply to appear here.',
  dismissed: 'Nothing dismissed.',
};

/** The open job lives in the URL hash, so reload and Back work. */
function useSelectedJob(): [number | null, (id: number | null) => void] {
  const read = () => Number(window.location.hash.match(/^#\/jobs\/(\d+)$/)?.[1]) || null;
  const [id, setId] = useState(read);
  useEffect(() => {
    const update = () => setId(read());
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);
  return [id, (next) => (window.location.hash = next ? `/jobs/${next}` : '/')];
}

export function App() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [tab, setTab] = useState<JobStatus>('new');
  const [jobs, setJobs] = useState<JobSummary[] | null>(null);
  const [selected, select] = useSelectedJob();
  const [link, setLink] = useState('');
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    try {
      const [nextOverview, nextJobs] = await Promise.all([
        api<Overview>('overview'),
        api<JobSummary[]>(`jobs?status=${tab}`),
      ]);
      setOverview(nextOverview);
      setJobs(nextJobs);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [tab]);

  const scanning =
    overview?.last_scan?.status === 'queued' || overview?.last_scan?.status === 'running';
  const working =
    scanning || !!jobs?.some((j) => j.proposal_status === 'drafting' || isScoring(j, overview));

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), working ? 3000 : 30000);
    return () => clearInterval(timer);
  }, [refresh, working]);

  async function run(action: () => Promise<void>) {
    setError('');
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    }
    await refresh();
  }

  async function addJob() {
    setAdding(true);
    await run(async () => {
      const job = await api<JobSummary>('jobs', 'POST', { url: link });
      setLink('');
      select(job.id);
    });
    setAdding(false);
  }

  if (!overview) return <p className="loading">{error || 'Loading…'}</p>;

  return (
    <div className="app">
      <header>
        <h1>Proposal Desk</h1>
        <p className="scan-status">{scanText(overview)}</p>
        <button
          className="primary"
          disabled={scanning || !overview.upwork.ready}
          onClick={() => run(() => api('scan', 'POST'))}
        >
          {scanning ? 'Looking for jobs…' : 'Find jobs now'}
        </button>
        <a href="/admin/">Admin</a>
      </header>

      <Setup overview={overview} run={run} />
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      <main className={selected ? 'has-selection' : ''}>
        <section className="list" aria-label="Jobs">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void addJob();
            }}
          >
            <input
              type="text"
              aria-label="Upwork job link"
              placeholder="Paste an Upwork job link"
              value={link}
              onChange={(e) => setLink(e.target.value)}
            />
            <button disabled={!link.trim() || adding || !overview.upwork.ready}>
              {adding ? 'Adding…' : 'Add'}
            </button>
          </form>
          <nav aria-label="Job lists">
            {TABS.map(({ status, label }) => (
              <button
                key={status}
                aria-current={tab === status ? 'page' : undefined}
                onClick={() => {
                  if (status === tab) return;
                  setTab(status);
                  setJobs(null);
                }}
              >
                {label} <span>{overview.counts[status] ?? 0}</span>
              </button>
            ))}
          </nav>
          {jobs?.length === 0 && <p className="empty">{EMPTY[tab]}</p>}
          <ul>
            {jobs?.map((job) => (
              <li key={job.id}>
                <a
                  href={`#/jobs/${job.id}`}
                  aria-current={job.id === selected ? 'true' : undefined}
                >
                  <Score job={job} scoring={isScoring(job, overview)} />
                  <span className="job-text">
                    <strong>{job.title}</strong>
                    <small>
                      {[
                        job.budget || job.job_type,
                        job.connects_cost !== null && `${job.connects_cost} Connects`,
                        job.proposals && `${job.proposals} proposals`,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </small>
                    {proposalLabel(job) && <small className="stage">{proposalLabel(job)}</small>}
                  </span>
                </a>
              </li>
            ))}
          </ul>
        </section>
        <section className="detail" aria-label="Job details">
          {selected ? (
            <JobView key={selected} id={selected} onChange={refresh} onClose={() => select(null)} />
          ) : (
            <p className="empty">Choose a job to see the match and the proposal.</p>
          )}
        </section>
      </main>
    </div>
  );
}

/** Jobs are scored in the background; without Claude they stay unscored. */
function isScoring(job: JobSummary, overview: Overview | null): boolean {
  return (
    job.status === 'new' &&
    job.fit_score === null &&
    !job.fit_error &&
    job.can_apply !== false &&
    !!overview?.claude_ready
  );
}

function Score({ job, scoring }: { job: JobSummary; scoring: boolean }) {
  if (job.fit_score === null) {
    return (
      <span className="score" title={job.fit_error || (scoring ? 'Scoring' : 'Not scored')}>
        {scoring ? '…' : '–'}
      </span>
    );
  }
  return (
    <span className={`score ${job.fit_verdict}`} title="Match score out of 100">
      {job.fit_score}
    </span>
  );
}

function proposalLabel(job: JobSummary): string {
  switch (job.proposal_status) {
    case 'drafting':
      return 'Writing proposal…';
    case 'draft':
      return 'Draft ready to review';
    case 'previewed':
      return 'Previewed, not sent';
    case 'submitting':
    case 'unknown':
      return 'Check submission';
    default:
      return job.can_apply === false ? 'Upwork says you can’t apply' : '';
  }
}

function scanText({ last_scan: scan }: Overview): string {
  if (!scan) return 'No searches run yet';
  if (scan.status === 'queued' || scan.status === 'running') return 'Search in progress';
  const when = new Date(scan.created_at).toLocaleString([], {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
  return `Last search ${when}: ${scan.jobs_new} new of ${scan.jobs_seen}`;
}
