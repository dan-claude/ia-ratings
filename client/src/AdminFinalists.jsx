// Admin -> Reviewing -> Progress and Pooling (choosing the finalists) and Judging -> Progress and Pooling
// (the finalists' delivery to the judges, and how far the judges have got).
import { Fragment, useEffect, useState } from 'react'
import { NotificationPanel } from './AdminExtras.jsx'

const JSON_HEADERS = { 'Content-Type': 'application/json' }
const msgColor = (msg) => (msg.startsWith('Error') ? 'var(--danger)' : 'var(--ok)')
const box = { border: '1px solid var(--border)', borderRadius: 8, padding: 12, maxWidth: 800 }
const FINALIST_BADGE = { marginLeft: 6, background: 'var(--badge-bg)', borderRadius: 10, padding: '1px 8px', fontSize: 12 }

function ScoreCell({ f }) {
  return f.average === null ? <span style={{ color: 'var(--faint)' }}>—</span> : <>{f.average.toFixed(2)}</>
}

function RankingTable({ films, openId, setOpenId }) {
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
        <thead><tr><th>rank</th><th>film</th><th>average</th><th>reviews</th><th></th></tr></thead>
        <tbody>
          {films.map((f) => (
            <Fragment key={f.identifier}>
              <tr>
                <td>{f.rank ?? '—'}</td>
                <td>{f.title}{f.creator && <span style={{ color: 'var(--muted)' }}> by {f.creator}</span>}{f.in_judges_pool && <span style={FINALIST_BADGE}>finalist</span>}</td>
                <td><ScoreCell f={f} /></td>
                <td>{f.reviews}</td>
                <td>{setOpenId && <button style={{ fontSize: 12 }} onClick={() => setOpenId(openId === f.identifier ? null : f.identifier)}>{openId === f.identifier ? 'Hide details' : 'Details'}</button>}</td>
              </tr>
              {openId === f.identifier && (
                <tr><td colSpan={5} style={{ whiteSpace: 'pre-wrap', background: 'var(--surface-alt)', fontSize: 13 }}>
                  <div><strong>Archive.org:</strong> <a href={`https://archive.org/details/${f.identifier}`} target="_blank" rel="noreferrer">{f.identifier}</a></div>
                  {f.description && <div style={{ marginTop: 6 }}><strong>Description</strong>{'\n'}{f.description}</div>}
                  {f.public_domain_works && <div style={{ marginTop: 6 }}><strong>Public domain works used</strong>{'\n'}{f.public_domain_works}</div>}
                  {f.ai_disclosure && <div style={{ marginTop: 6 }}><strong>AI disclosure</strong>{'\n'}{f.ai_disclosure}</div>}
                </td></tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// Reviewing -> Progress and Pooling: choose the finalists from the reviewers' ranking.
export function FinalistsChooser({ apiJson, onDataChanged }) {
  const [rank, setRank] = useState(null)       // { films, overall }
  const [pool, setPool] = useState(null)       // { exists, films, judges }
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [count, setCount] = useState('')
  const [preview, setPreview] = useState(null) // ok preview, or { blocked: {...} }
  const [confirming, setConfirming] = useState(false)
  const [openId, setOpenId] = useState(null)
  const [mailInfo, setMailInfo] = useState(null)   // GET /api/admin/email
  const [emailThem, setEmailThem] = useState(null) // "email each judge" tick-box (null = on when email is set up)
  const [panelKey, setPanelKey] = useState(0)

  async function load() {
    const m = await apiJson('/api/admin/email')
    if (m.ok) setMailInfo(m.data)
    setError('')
    const [r, p, s] = await Promise.all([apiJson('/api/admin/rankings'), apiJson('/api/admin/judges-pool'), apiJson('/api/admin/settings')])
    if (r.ok && p.ok) {
      setRank(r.data); setPool(p.data)
      const wanted = s.ok ? s.data.finalist_count : 20
      setCount((c) => c || String(Math.min(wanted, r.data.films.length || wanted)))
    } else setError((!r.ok ? r.data?.error : p.data?.error) || 'Could not load the rankings')
  }
  useEffect(() => { load() }, [])

  async function runPreview(n = count) {
    setMsg(''); setConfirming(false); setPreview(null)
    const { ok, status, data } = await apiJson(`/api/admin/judges-pool/preview?count=${encodeURIComponent(n)}`)
    if (ok) setPreview(data)
    else if (status === 409) setPreview({ blocked: data })
    else setMsg(`Error: ${data?.error || 'Could not preview'}`)
  }

  async function confirmPool() {
    setBusy(true); setMsg('')
    const { ok, data } = await apiJson('/api/admin/judges-pool', {
      method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ count: Number(count), email: emailThem ?? !!mailInfo?.configured }),
    })
    setBusy(false); setConfirming(false)
    if (!ok) { setMsg(`Error: ${data?.error || 'Could not set the finalists'}`); return }
    const sent = data.emails?.queued ? ` Emails to ${data.emails.queued} judges are being sent.` : data.emails?.skipped === 'not_configured' ? ' Email is not set up, so no emails were sent.' : ''
    setMsg(`The finalists are set: ${data.count} films, given to ${data.judges} judge${data.judges === 1 ? '' : 's'}.${sent}`)
    setPanelKey((k) => k + 1)
    setPreview(null)
    await load(); onDataChanged()
  }

  if (!rank || !pool) return error ? <div style={{ color: 'var(--danger)' }}>{error}</div> : <p style={{ color: 'var(--muted)' }}>Loading…</p>

  const o = rank.overall
  const blocked = preview?.blocked

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18, marginTop: 24 }}>
      <div style={box}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>Finalists</div>
        {msg && <div style={{ fontSize: 13, marginBottom: 8, color: msgColor(msg) }}>{msg}</div>}

        {pool.exists ? (
          <div style={{ fontSize: 13 }}>
            {pool.films.length} films are finalists. Every judge rates all of them and never sees any scores.
            {' '}See the judges' progress, and send them their films, on <a href="#/admin/judging">Judging</a>.
            {' '}To choose again, use <a href="#/admin/data">Clear the finalists</a> under Exports and safety.
          </div>
        ) : (
          <>
            <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 8 }}>
              The top films by the reviewers' average score become the finalists. Preview the list first; nothing is applied until you confirm.
              The number starts at the setting on <a href="#/admin/settings">Settings</a>.
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <label style={{ fontSize: 13 }}>Number of films{' '}
                <input type="number" min="1" max={rank.films.length} value={count} onChange={(e) => { setCount(e.target.value); setPreview(null) }} style={{ width: 70 }} />
              </label>
              <button onClick={() => runPreview()} disabled={!count}>Preview</button>
            </div>

            {blocked && (
              <div role="status" style={{ marginTop: 10, border: '1px solid var(--warn-border)', background: 'var(--warn-bg)', borderRadius: 6, padding: '8px 10px', fontSize: 13 }}>
                {blocked.error}
                {blocked.missing && blocked.missing.length > 0 && (
                  <ul style={{ margin: '6px 0 0', paddingLeft: 18 }}>
                    {blocked.missing.map((m) => <li key={m.identifier}>{m.title}: {m.rated} of {m.needed} reviews rated</li>)}
                  </ul>
                )}
              </div>
            )}

            {preview && !blocked && (
              <div style={{ marginTop: 10 }}>
                {!preview.valid && (
                  <div role="alert" style={{ marginBottom: 8, border: '1px solid var(--danger-border)', background: 'var(--danger-bg)', borderRadius: 6, padding: '8px 10px', fontSize: 13 }}>
                    {preview.tie.message} It can't be confirmed. Valid numbers nearby:{' '}
                    {[preview.tie.nearest_valid_counts.lower, preview.tie.nearest_valid_counts.higher].filter((n) => n !== null).map((n) => (
                      <button key={n} style={{ fontSize: 12, marginRight: 6 }} onClick={() => { setCount(String(n)); runPreview(n) }}>{n}</button>
                    ))}
                    {preview.tie.nearest_valid_counts.lower === null && preview.tie.nearest_valid_counts.higher === null && 'none'}
                  </div>
                )}
                <div style={{ fontSize: 13, marginBottom: 4 }}>The {preview.count} highest-scoring films:</div>
                <RankingTable films={preview.films} openId={openId} setOpenId={setOpenId} />
                {preview.valid && (
                  <div style={{ marginTop: 10 }}>
                    {!confirming
                      ? <button className="btn-primary" onClick={() => setConfirming(true)}>Confirm {preview.count} finalists…</button>
                      : <div style={{ fontSize: 13 }}>Make these {preview.count} films the finalists and give them to every judge?
                          <label style={{ display: 'block', margin: '6px 0' }} title={mailInfo?.configured ? undefined : 'Email is not set up (see the People page)'}>
                            <input type="checkbox" checked={emailThem ?? !!mailInfo?.configured} disabled={!mailInfo?.configured} onChange={(e) => setEmailThem(e.target.checked)} />{' '}
                            <strong>Email each judge</strong> a sign-in link and the list of films to judge
                            <div style={{ fontSize: 12, color: 'var(--muted-2)', marginLeft: 22 }}>The list is alphabetical and shows <strong>no scores</strong>, so judges aren't told the ratings.</div>
                          </label>
                          <div role="status" style={{ margin: '6px 0 8px', padding: '6px 10px', border: '1px solid var(--warn-border)', background: 'var(--warn-bg)', borderRadius: 6 }}>
                            <strong>Confirming also locks the reviewers' scores.</strong> The finalists are chosen from them, so reviewers can no longer change their scores (judges still can). Clearing the finalists unlocks them again.
                          </div>
                          <button className="btn-primary" onClick={confirmPool} disabled={busy}>{busy ? 'Working…' : 'Yes, confirm'}</button>{' '}
                          <button onClick={() => setConfirming(false)} disabled={busy}>Cancel</button></div>}
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>

      {o.films > 0 && o.fully_reviewed === o.films && <NotificationPanel apiJson={apiJson} kind="all_reviewed" title="Email to admins: all films reviewed"
        blurb="Sent automatically when the last film got its last review: every admin gets the ranked table with the average in each category, and their own sign-in link." unsentLabel="Send it now" refreshKey={panelKey} />}

      <div style={{ fontSize: 14 }}>
        The ranked tables, with the average in each category, every rating and comment, and downloads, are on <a href="#/admin/results">Results and Rankings</a>.
        {' '}{o.fully_reviewed} of {o.films} films are fully reviewed.
      </div>
    </div>
  )
}

// Judging -> Progress and Pooling: how far the judges have got, and getting the finalists to them.
export function JudgingProgress({ apiJson }) {
  const [pool, setPool] = useState(null)       // { exists, films, judges }
  const [jres, setJres] = useState(null)       // the judges' own ranking (for "complete")
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [panelKey, setPanelKey] = useState(0)

  async function load() {
    const p = await apiJson('/api/admin/judges-pool')
    if (!p.ok) { setError(p.data?.error || 'Could not load the finalists'); return }
    setError(''); setPool(p.data)
    if (p.data.exists) { const j = await apiJson('/api/admin/judges-pool/results'); setJres(j.ok ? j.data : null) } else setJres(null)
  }
  useEffect(() => { load() }, [])

  async function assignAgain() {
    setMsg('')
    const { ok, data } = await apiJson('/api/admin/judges-pool/assign', { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({}) })
    setMsg(ok ? `Done: ${data.assigned} new film${data.assigned === 1 ? '' : 's'} given to ${data.judges} judge${data.judges === 1 ? '' : 's'}.` : `Error: ${data?.error || 'Failed'}`)
    setPanelKey((k) => k + 1)
    await load()
  }

  if (!pool) return error ? <div style={{ color: 'var(--danger)' }}>{error}</div> : <p style={{ color: 'var(--muted)' }}>Loading…</p>
  if (!pool.exists) {
    return <p style={{ color: 'var(--muted)' }}>There are no finalists yet. Choose them on <a href="#/admin/progress">Progress and Pooling</a> under Reviewing.</p>
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div style={box}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>Judges' progress</div>
        {msg && <div style={{ fontSize: 13, marginBottom: 8, color: msgColor(msg) }}>{msg}</div>}
        <div style={{ fontSize: 13, marginBottom: 8 }}>
          {pool.films.length} finalists. Every judge rates all of them and never sees any scores.
        </div>
        <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13, marginBottom: 8 }}>
          <thead><tr><th>judge</th><th>films</th><th>not opened</th><th>opened</th><th>rated</th></tr></thead>
          <tbody>
            {pool.judges.map((j) => <tr key={j.id}><td style={{ wordBreak: 'break-all' }}>{j.email}</td><td>{j.films}</td><td>{j.assigned}</td><td>{j.seen}</td><td>{j.rated}</td></tr>)}
            {pool.judges.length === 0 && <tr><td colSpan={5} style={{ color: 'var(--warn)' }}>No user has the judge role yet (People page).</td></tr>}
          </tbody>
        </table>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button onClick={assignAgain}>Give the finalists to all judges again</button>
          <span style={{ fontSize: 13, color: 'var(--muted-2)', alignSelf: 'center' }}>Use it after adding a judge on the People page.</span>
        </div>
      </div>

      <NotificationPanel apiJson={apiJson} kind="judges_ready" title="Emails to judges" refreshKey={panelKey}
        blurb="“Films to judge”: each judge's own link and the finalist films (alphabetical, no scores)." unsentLabel="Send the films now" />

      {jres?.complete && <NotificationPanel apiJson={apiJson} kind="judges_done" title="Email to admins: the judges have finished"
        blurb="Sent automatically when the last judge rated the last film: every admin gets the judges' table and their own sign-in link." unsentLabel="Send it now" />}

      <div style={{ fontSize: 14 }}>
        The judges' ranking and every judge rating are on <a href="#/admin/judging-results">Results and Rankings</a> under Judging.
      </div>
    </div>
  )
}
