import { useState } from 'react';
import { api, ApiError, type Answer, type Job, type Proposal } from './api';

const MAX_LETTER = 5000;

interface Props {
  job: Job;
  reload: () => Promise<void>;
  // Kept by the parent: this editor remounts whenever the server's version changes.
  error: ApiError | null;
  setError: (error: ApiError | null) => void;
}

export function ProposalEditor({ job, reload, error, setError }: Props) {
  const proposal = job.proposal;
  const [letter, setLetter] = useState(proposal?.cover_letter ?? '');
  const [answers, setAnswers] = useState<Answer[]>(proposal?.answers ?? []);
  const [bid, setBid] = useState(proposal?.bid_amount ?? '');
  const [instructions, setInstructions] = useState('');
  const [busy, setBusy] = useState('');

  async function act(label: string, action: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError((e as Error).message));
    }
    await reload();
    setBusy('');
  }

  const redraft = () =>
    act('draft', async () => {
      if (dirty) await save();
      await api(`jobs/${job.id}/draft`, 'POST', { instructions });
    });

  if (!proposal) {
    return (
      <>
        <ErrorNote error={error} />
        <button className="primary" disabled={!!busy || job.status === 'applied'} onClick={redraft}>
          Write a proposal
        </button>
      </>
    );
  }
  if (proposal.status === 'drafting') return <p role="status">Claude is writing…</p>;
  if (proposal.status === 'submitted') return <Sent proposal={proposal} />;

  const dirty =
    letter !== proposal.cover_letter ||
    bid !== (proposal.bid_amount ?? '') ||
    JSON.stringify(answers) !== JSON.stringify(proposal.answers);

  const save = () =>
    api(`proposals/${proposal.id}`, 'PATCH', {
      cover_letter: letter,
      answers,
      bid_amount: bid === '' ? null : bid,
    });

  if (proposal.status === 'unknown' || proposal.status === 'submitting') {
    return (
      <>
        <p className="notice error">
          {proposal.error || 'This proposal was being submitted.'} Check before trying again.
        </p>
        <ErrorNote error={error} />
        <button
          className="primary"
          disabled={!!busy}
          onClick={() => act('check', () => api(`proposals/${proposal.id}/check`, 'POST'))}
        >
          {busy ? 'Checking…' : 'Check with Upwork'}
        </button>
      </>
    );
  }

  return (
    <div className="editor">
      {proposal.error && <p className="notice error">{proposal.error}</p>}
      {proposal.review_notes.length > 0 && (
        <div className="notice">
          <div>
            <strong>Check before sending</strong>
            <ul>
              {proposal.review_notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          </div>
        </div>
      )}
      <fieldset disabled={!!busy}>
        <label>
          Cover letter
          <textarea
            rows={14}
            maxLength={MAX_LETTER}
            value={letter}
            onChange={(e) => setLetter(e.target.value)}
          />
        </label>
        <small>
          {letter.length} of {MAX_LETTER} characters
        </small>
        {answers.map((item, index) => (
          <label key={item.question}>
            {item.question}
            <textarea
              rows={4}
              value={item.answer}
              onChange={(e) =>
                setAnswers(
                  answers.map((a, i) => (i === index ? { ...a, answer: e.target.value } : a)),
                )
              }
            />
          </label>
        ))}
        <label>
          Your bid, USD {job.job_type === 'hourly' ? 'per hour' : 'total'}
          <input
            className="bid"
            type="number"
            min="1"
            step="0.01"
            value={bid}
            onChange={(e) => setBid(e.target.value)}
          />
        </label>
        {proposal.bid_rationale && <small>{proposal.bid_rationale}</small>}

        <div className="actions">
          {dirty && <button onClick={() => act('save', save)}>Save</button>}
          <button
            className={proposal.status === 'previewed' && !dirty ? '' : 'primary'}
            onClick={() =>
              act('preview', async () => {
                if (dirty) await save();
                await api(`proposals/${proposal.id}/preview`, 'POST');
              })
            }
          >
            {busy === 'preview' ? 'Asking Upwork…' : 'Preview on Upwork'}
          </button>
          <CopyButton text={letter} />
        </div>
        <small>Previewing is free and the client doesn’t see it.</small>

        <div className="revise">
          <input
            type="text"
            aria-label="Ask Claude for a change"
            placeholder="Ask for a change, e.g. shorter, mention my AWS work"
            value={instructions}
            onChange={(e) => setInstructions(e.target.value)}
          />
          <button onClick={redraft}>Rewrite</button>
        </div>
      </fieldset>
      <ErrorNote error={error} />
      {proposal.status === 'previewed' && !dirty && (
        <Preview
          proposal={proposal}
          busy={busy === 'submit'}
          submit={() =>
            act('submit', () =>
              api(`proposals/${proposal.id}/submit`, 'POST', { preview_id: proposal.preview_id }),
            )
          }
        />
      )}
    </div>
  );
}

function Preview({
  proposal,
  busy,
  submit,
}: {
  proposal: Proposal;
  busy: boolean;
  submit: () => void;
}) {
  const cost = find(proposal.preview, 'connects_cost');
  const balance = find(proposal.preview, 'connects_balance');
  const blocked = find(proposal.preview, 'can_apply') === false;
  const unmet = find(proposal.preview, 'unmet_preferred_qualifications');
  const known = typeof cost === 'number' || typeof cost === 'string';
  return (
    <div className="preview" aria-label="Upwork preview">
      <h4>Upwork is ready to send this</h4>
      <p>
        {known ? `Costs ${cost} Connects.` : 'Upwork did not state the Connects cost.'}
        {typeof balance === 'number' && ` You have ${balance}.`}
      </p>
      {Array.isArray(unmet) && unmet.length > 0 && (
        <p>
          You don’t meet some of the client’s preferences:{' '}
          {unmet.map((u) => (typeof u === 'string' ? u : JSON.stringify(u))).join(', ')}
        </p>
      )}
      <details>
        <summary>Everything Upwork returned</summary>
        <pre>{JSON.stringify(proposal.preview, null, 2)}</pre>
      </details>
      {blocked ? (
        <p className="notice error">Upwork says this account can’t apply to this job.</p>
      ) : (
        <button className="send" disabled={busy} onClick={submit}>
          {busy ? 'Submitting…' : known ? `Submit and spend ${cost} Connects` : 'Submit proposal'}
        </button>
      )}
    </div>
  );
}

function Sent({ proposal }: { proposal: Proposal }) {
  return (
    <>
      <p>
        Sent {proposal.submitted_at && new Date(proposal.submitted_at).toLocaleString()} with a bid
        of ${proposal.bid_amount}.
      </p>
      <p className="description">{proposal.cover_letter}</p>
      {proposal.answers.map((a) => (
        <div key={a.question}>
          <h4>{a.question}</h4>
          <p className="description">{a.answer}</p>
        </div>
      ))}
    </>
  );
}

function ErrorNote({ error }: { error: ApiError | null }) {
  const [done, setDone] = useState(false);
  if (!error) return null;
  return (
    <div className="notice error" role="alert">
      <p>{error.message}</p>
      {error.needsPolicyAck &&
        (done ? (
          <p>Acknowledged. Try again.</p>
        ) : (
          <button
            onClick={async () => {
              await api('upwork/acknowledge-policy', 'POST');
              setDone(true);
            }}
          >
            I have read this policy and accept it
          </button>
        ))}
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      onClick={async () => {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      }}
    >
      {copied ? 'Copied' : 'Copy letter'}
    </button>
  );
}

/** First value stored under `key` at any depth: the preview's nesting is Upwork's to change. */
function find(value: unknown, key: string): unknown {
  if (!value || typeof value !== 'object') return undefined;
  if (!Array.isArray(value) && key in value) return (value as Record<string, unknown>)[key];
  for (const inner of Object.values(value)) {
    const found = find(inner, key);
    if (found !== undefined) return found;
  }
  return undefined;
}
