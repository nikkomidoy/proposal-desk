import { useState, type FormEvent } from 'react';
import { api, type Overview } from './api';

interface Props {
  overview: Overview;
  run: (action: () => Promise<void>) => Promise<void>;
}

/** What still needs doing before the assistant can work. Renders nothing once set up. */
export function Setup({ overview, run }: Props) {
  const { upwork } = overview;
  const [account, setAccount] = useState('');
  const [connecting, setConnecting] = useState(false);
  const [signInUrl, setSignInUrl] = useState('');
  const [pasted, setPasted] = useState('');

  async function connect() {
    setConnecting(true);
    await run(async () => {
      const { url, paste } = await api<{ url: string; paste: boolean }>('upwork/connect', 'POST');
      if (paste) setSignInUrl(url);
      else window.location.assign(url);
    });
    setConnecting(false);
  }

  async function finish(event: FormEvent) {
    event.preventDefault();
    setConnecting(true);
    await run(async () => {
      await api('upwork/finish', 'POST', { url: pasted });
      setSignInUrl('');
    });
    setPasted('');
    setConnecting(false);
  }

  const failed = overview.last_scan?.status === 'failed' && overview.last_scan.message;

  return (
    <>
      {signInUrl && (
        <form className="notice sign-in" onSubmit={finish}>
          <ol>
            <li>
              <a href={signInUrl} target="_blank" rel="noreferrer">
                Sign in on Upwork
              </a>{' '}
              and approve access.
            </li>
            <li>
              Your browser then shows a page that cannot be reached. That is expected: copy its whole
              address.
            </li>
            <li>
              <label htmlFor="pasted">Paste it here within a few minutes:</label>
              <input
                id="pasted"
                value={pasted}
                onChange={(e) => setPasted(e.target.value)}
                placeholder="http://localhost:53682/…"
                autoComplete="off"
                required
              />
            </li>
          </ol>
          <button className="primary" disabled={connecting}>
            {connecting ? 'Connecting…' : 'Finish connecting'}
          </button>
        </form>
      )}
      {!signInUrl && !upwork.signed_in && (
        <div className="notice">
          <p>
            <strong>Connect Upwork.</strong> You sign in on upwork.com; your password never comes
            here. {upwork.error}
          </p>
          <button className="primary" disabled={connecting} onClick={connect}>
            {connecting ? 'Opening Upwork…' : 'Connect Upwork'}
          </button>
        </div>
      )}
      {!signInUrl && upwork.signed_in && !upwork.ready && (
        <div className="notice">
          {upwork.accounts.length ? (
            <>
              <label>
                <strong>Which Upwork account should be used?</strong>{' '}
                <select value={account} onChange={(e) => setAccount(e.target.value)}>
                  <option value="">Choose…</option>
                  {upwork.accounts.map((a) => (
                    <option key={a.org_uid} value={a.org_uid}>
                      {a.label}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="primary"
                disabled={!account}
                onClick={() => run(() => api('upwork/account', 'POST', { org_uid: account }))}
              >
                Use this account
              </button>
            </>
          ) : (
            <>
              <p>{upwork.error || 'No Upwork account was found.'}</p>
              <button disabled={connecting} onClick={connect}>
                Connect again
              </button>
            </>
          )}
        </div>
      )}
      {!overview.claude_ready && (
        <p className="notice">
          <strong>Claude is not set up.</strong> Set ANTHROPIC_API_KEY on the server to score jobs
          and write proposals.
        </p>
      )}
      {!overview.profile_ready && (
        <p className="notice">
          <strong>Describe your experience.</strong> Proposals only use facts from{' '}
          <a href="/admin/desk/freelancerprofile/">your profile</a>.
        </p>
      )}
      {!overview.has_searches && (
        <p className="notice">
          <strong>No searches are on.</strong> <a href="/admin/desk/savedsearch/">Add one</a> to
          find jobs.
        </p>
      )}
      {upwork.ready && failed && (
        <p className="notice error">
          <strong>The last search had problems.</strong> {failed}
        </p>
      )}
    </>
  );
}
