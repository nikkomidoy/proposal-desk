import { useCallback, useEffect, useState } from 'react';
import { api, type ApiError, type Job, type JobStatus } from './api';
import { ProposalEditor } from './ProposalEditor';

interface Props {
  id: number;
  onChange: () => Promise<void>;
  onClose: () => void;
}

export function JobView({ id, onChange, onClose }: Props) {
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState('');
  const [proposalError, setProposalError] = useState<ApiError | null>(null);
  const [waiting, setWaiting] = useState(false);

  const load = useCallback(async () => {
    try {
      const next = await api<Job>(`jobs/${id}`);
      setJob(next);
      if (next.fit_score !== null || next.fit_error) setWaiting(false);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);

  const busy = waiting || job?.proposal?.status === 'drafting';
  useEffect(() => {
    void load();
    if (!busy) return;
    const timer = setInterval(() => void load(), 3000);
    return () => clearInterval(timer);
  }, [load, busy]);

  async function act(action: () => Promise<unknown>) {
    setError('');
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    }
    await Promise.all([load(), onChange()]);
  }

  if (!job) return <p className="empty">{error || 'Loading…'}</p>;

  const move = (status: JobStatus) => act(() => api(`jobs/${id}`, 'PATCH', { status }));
  const facts = [
    job.budget,
    job.job_type,
    job.connects_cost !== null && `${job.connects_cost} Connects to apply`,
    job.proposals && `${job.proposals} proposals`,
  ].filter(Boolean);

  return (
    <article>
      <button className="back" onClick={onClose}>
        ← All jobs
      </button>
      <h2>{job.title}</h2>
      <p className="facts">{facts.join(' · ')}</p>
      <div className="actions">
        {job.url && (
          <a className="button" href={job.url} target="_blank" rel="noreferrer">
            Open on Upwork
          </a>
        )}
        {job.status === 'new' && <button onClick={() => move('shortlisted')}>Shortlist</button>}
        {job.status !== 'applied' && job.status !== 'dismissed' && (
          <button onClick={() => move('dismissed')}>Dismiss</button>
        )}
        {(job.status === 'dismissed' || job.status === 'shortlisted') && (
          <button onClick={() => move('new')}>Move to New</button>
        )}
      </div>
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      <section>
        <h3>Match</h3>
        {job.fit_score !== null ? (
          <>
            <p>
              <span className={`score ${job.fit_verdict}`}>{job.fit_score}</span> {job.fit_summary}
            </p>
            <div className="columns">
              <Points title="In your favour" items={job.fit_strengths} />
              <Points title="Watch out for" items={job.fit_concerns} />
            </div>
          </>
        ) : (
          <p>{job.fit_error || (waiting ? 'Scoring…' : 'Not scored yet.')}</p>
        )}
        {!waiting && job.status !== 'applied' && (
          <button
            className="quiet"
            onClick={() => {
              setWaiting(true);
              void act(() => api(`jobs/${id}/evaluate`, 'POST'));
            }}
          >
            Score again
          </button>
        )}
      </section>

      <section>
        <h3>Proposal</h3>
        <ProposalEditor
          // A new server version (redraft, preview) replaces the text being edited.
          key={`${job.proposal?.id}-${job.proposal?.updated_at}`}
          job={job}
          reload={() => act(async () => {})}
          error={proposalError}
          setError={setProposalError}
        />
      </section>

      <section>
        <h3>Job post</h3>
        {job.skills.length > 0 && <p className="facts">{job.skills.join(', ')}</p>}
        <p className="description">{job.description || 'No description.'}</p>
        <Client record={job.client} />
      </section>
    </article>
  );
}

function Points({ title, items }: { title: string; items: string[] }) {
  if (!items.length) return null;
  return (
    <div>
      <h4>{title}</h4>
      <ul>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}

function Client({ record }: { record: Record<string, unknown> }) {
  const rows = Object.entries(record).filter(
    ([, v]) => typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean',
  );
  if (!rows.length) return null;
  return (
    <>
      <h4>Client</h4>
      <dl>
        {rows.map(([key, value]) => (
          <div key={key}>
            <dt>{humanize(key)}</dt>
            <dd>{typeof value === 'boolean' ? (value ? 'Yes' : 'No') : String(value)}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}

function humanize(key: string): string {
  const text = key.replace(/_/g, ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}
