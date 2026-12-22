// Admin -> Reviewing -> Progress and Pooling (choosing the finalists) and Judging -> Progress and Pooling
// (the finalists' delivery to the judges, and how far the judges have got).
import { Fragment, useEffect, useState } from 'react'
import { usePlace } from './place.js'
import { NotificationPanel } from './AdminExtras.jsx'

const JSON_HEADERS = { 'Content-Type': 'application/json' }
const msgColor = (msg) => (msg.startsWith('Error') ? 'var(--danger)' : 'var(--ok)')
const box = { border: '1px solid var(--border)', borderRadius: 8, padding: 12, maxWidth: 800 }
const FINALIST_BADGE = { marginLeft: 6, background: 'var(--badge-bg)', borderRadius: 10, padding: '1px 8px', fontSize: 12 }

function ScoreCell({ f }) {
  return f.average === null ? <span style={{ color: 'var(--faint)' }}>—</span> : <>{f.average.toFixed(2)}</>
}

function RankingTable({ films, openId, setOpenId, removed, onToggleRemove }) {
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
        <thead><tr><th>rank</th><th>film</th><th>average</th><th>reviews</th><th></th>{onToggleRemove && <th></th>}</tr></thead>
        <tbody>
          {films.map((f) => (
            <Fragment key={f.identifier}>
              <tr style={removed?.has(f.identifier) ? { opacity: 0.45, textDecoration: 'line-through' } : undefined}>
                <td>{f.rank ?? '—'}</td>
                <td>{f.title}{f.creator && <span style={{ color: 'var(--muted)' }}> by {f.creator}</span>}{f.in_judges_pool && <span style={FINALIST_BADGE}>finalist</span>}{f.added_by_hand && <span style={FINALIST_BADGE}>added by hand</span>}</td>
                <td><ScoreCell f={f} /></td>
                <td>{f.reviews}</td>
                <td>{setOpenId && <button style={{ fontSize: 12 }} onClick={() => setOpenId(openId === f.identifier ? null : f.identifier)}>{openId === f.identifier ? 'Hide details' : 'Details'}</button>}</td>
                {onToggleRemove && <td><button style={{ fontSize: 12 }} onClick={() => onToggleRemove(f.identifier)}>{removed?.has(f.identifier) ? 'Put back' : 'Remove'}</button></td>}
              </tr>
              {openId === f.identifier && (
                <tr><td colSpan={onToggleRemove ? 6 : 5} style={{ whiteSpace: 'pre-wrap', background: 'var(--surface-alt)', fontSize: 13 }}>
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

// Search every film by title, creator or identifier. `note(f)` says why a film can't be added (or null);
// `onAdd(f)` is called for the others.
function FilmSearch({ apiJson, note, onAdd }) {
  const [query, setQuery] = useState('')
  const [found, setFound] = useState(null)      // GET /api/admin/results/films?q=
  useEffect(() => {
    if (!query.trim()) { setFound(null); return undefined }
    let live = true
    const t = setTimeout(async () => {
      const { ok, data } = await apiJson(`/api/admin/results/films?q=${encodeURIComponent(query.trim())}`)
      if (live) setFound(ok ? data.rows : [])
    }, 200)
    return () => { live = false; clearTimeout(t) }
  }, [query])
  return (
    <div>
      <input type="search" placeholder="Search title, creator or identifier" value={query} onChange={(e) => setQuery(e.target.value)} style={{ width: 260 }} aria-label="Search films to add" />
      {found && (
        <ul style={{ listStyle: 'none', margin: '6px 0 0', padding: 0, maxWidth: 560 }}>
          {found.slice(0, 8).map((f) => {
            const why = note(f)
            return (
              <li key={f.identifier} style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '3px 0', borderBottom: '1px solid var(--border-soft)' }}>
                <span style={{ flex: 1 }}>{f.title}{f.creator && <span style={{ color: 'var(--muted)' }}> by {f.creator}</span>}</span>
                <span style={{ color: 'var(--muted-2)' }}>{f.rank ? `#${f.rank}` : 'no rank'}</span>
                {why ? <span style={{ color: 'var(--muted)' }}>{why}</span> : <button style={{ fontSize: 12 }} onClick={() => onAdd(f)}>Add</button>}
              </li>
            )
          })}
          {found.length === 0 && <li style={{ color: 'var(--muted)' }}>No film matches.</li>}
          {found.length > 8 && <li style={{ color: 'var(--muted)' }}>{found.length - 8} more match: keep typing to narrow it down.</li>}
        </ul>
      )}
    </div>
  )
}

// Reviewing -> Progress and Pooling: choose the finalists from the reviewers' ranking.
export function FinalistsChooser({ apiJson, onDataChanged }) {
  const { link, api } = usePlace()
  const [rank, setRank] = useState(null)       // { films, overall }
  const [pool, setPool] = useState(null)       // { exists, films, judges }
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [count, setCount] = useState('')
  const [preview, setPreview] = useState(null) // ok preview, or { blocked: {...} }
  const [confirming, setConfirming] = useState(false)
  const [openId, setOpenId] = useState(null)
  const [removed, setRemoved] = useState(() => new Set())   // identifiers of top films the admin took out of the draft
  const [added, setAdded] = useState([])        // films the admin added by hand: { identifier, title, creator, rank, average, reviews }
  const [panelKey, setPanelKey] = useState(0)

  async function load() {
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
    setMsg(''); setConfirming(false); setPreview(null); setRemoved(new Set())
    const { ok, status, data } = await apiJson(`/api/admin/judges-pool/preview?count=${encodeURIComponent(n)}`)
    if (ok) setPreview(data)
    else if (status === 409) setPreview({ blocked: data })
    else setMsg(`Error: ${data?.error || 'Could not preview'}`)
  }

  // Show the draft straight away (the top films for the saved number, or why it can't be made yet) instead of
  // waiting for a click on Preview, so the remove buttons and the add-by-hand search are in plain view.
  const [autoPreviewed, setAutoPreviewed] = useState(false)
  useEffect(() => {
    if (!rank || !pool || pool.exists || !count || autoPreviewed) return
    setAutoPreviewed(true)
    runPreview(count)
  }, [rank, pool, count])

  function toggleRemove(identifier) {
    setRemoved((s) => { const n = new Set(s); if (n.has(identifier)) n.delete(identifier); else n.add(identifier); return n })
  }

  async function confirmPool() {
    setBusy(true); setMsg('')
    const top = new Set((preview?.films || []).map((f) => f.identifier))
    const body = { count: Number(count), add: added.filter((f) => !top.has(f.identifier)).map((f) => f.identifier), remove: [...removed] }
    const { ok, data } = await apiJson('/api/admin/judges-pool', { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify(body) })
    setBusy(false); setConfirming(false)
    if (!ok) { setMsg(`Error: ${data?.error || 'Could not set the finalists'}`); return }
    const extra = [data.added.length ? `${data.added.length} added by hand` : '', data.removed.length ? `${data.removed.length} removed` : ''].filter(Boolean).join(', ')
    setMsg(`The finalists are set: ${data.count} films${extra ? ` (${extra})` : ''}. Reviewing is now closed. Next, give them to the judges on Judging.`)
    setPanelKey((k) => k + 1)
    setPreview(null); setAdded([]); setRemoved(new Set())
    await load(); onDataChanged()
  }

  async function editNow(body) {
    setBusy(true); setMsg('')
    const { ok, data } = await apiJson('/api/admin/judges-pool', { method: 'PATCH', headers: JSON_HEADERS, body: JSON.stringify(body) })
    setBusy(false)
    if (!ok) setMsg(`Error: ${data?.error || 'Could not change the finalists'}`)
    else setMsg(`Finalists changed: ${data.count} films now${data.added.length ? `, ${data.added.length} added by hand` : ''}${data.removed.length ? `, ${data.removed.length} removed` : ''}.`)
    await load(); onDataChanged()
  }

  if (!rank || !pool) return error ? <div style={{ color: 'var(--danger)' }}>{error}</div> : <p style={{ color: 'var(--muted)' }}>Loading…</p>

  const o = rank.overall
  const blocked = preview?.blocked
  const topIds = new Set((preview?.films || []).map((f) => f.identifier))
  const finalCount = (preview?.films?.length || 0) - removed.size + added.filter((f) => !topIds.has(f.identifier)).length

  return (
    <div id="finalists" style={{ display: 'flex', flexDirection: 'column', gap: 18, marginTop: 24 }}>
      <div style={box}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>Finalists</div>
        {msg && <div style={{ fontSize: 13, marginBottom: 8, color: msgColor(msg) }}>{msg}</div>}

        {pool.exists ? (
          <>
            <div style={{ fontSize: 13, marginBottom: 8 }}>
              {pool.films.length} films are finalists. Every judge rates all of them and never sees any scores.
              {' '}Give them to the judges, send the judges their email and see their progress on <a href={link('#/admin/judging')}>Judging</a>.
              {' '}To choose again, use <a href={link('#/admin/data')}>Clear the finalists</a> under Exports and safety.
            </div>
            {pool.judges.every((j) => j.films === 0) ? (
              <>
                <div style={{ fontSize: 13, marginBottom: 6, color: 'var(--muted-2)' }}>
                  The judges don't have these films yet, so you can still take films out or add one by hand (any film, including those below the cut-off).
                </div>
                <RankingTable films={pool.films} openId={openId} setOpenId={setOpenId} onToggleRemove={pool.films.length > 1 && !busy ? (id) => editNow({ remove: [id] }) : undefined} />
                <div style={{ marginTop: 12, fontSize: 13 }}>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>Add a film by hand</div>
                  <FilmSearch apiJson={apiJson}
                    note={(f) => (pool.films.some((x) => x.identifier === f.identifier) ? 'already a finalist' : null)}
                    onAdd={(f) => editNow({ add: [f.identifier] })} />
                </div>
              </>
            ) : (
              <>
                <div style={{ fontSize: 13, marginBottom: 6, color: 'var(--muted-2)' }}>The judges have been given these films, so the list is fixed.</div>
                <RankingTable films={pool.films} openId={openId} setOpenId={setOpenId} />
              </>
            )}
          </>
        ) : (
          <>
            <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 8 }}>
              The top films by the reviewers' average score become the finalists. Preview the list first; nothing is applied until you confirm.
              The number starts at the setting on <a href={link('#/admin/settings')}>Settings</a>.
              Below the list you can take films out and <strong>search all films to add one by hand</strong>, including films below the cut-off.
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
                    {preview.tie.message} It can't be confirmed as it is. Choose one of the valid numbers nearby, and add the tied films by hand if you want them:{' '}
                    {[preview.tie.nearest_valid_counts.lower, preview.tie.nearest_valid_counts.higher].filter((n) => n !== null).map((n) => (
                      <button key={n} style={{ fontSize: 12, marginRight: 6 }} onClick={() => { setCount(String(n)); runPreview(n) }}>{n}</button>
                    ))}
                    {preview.tie.nearest_valid_counts.lower === null && preview.tie.nearest_valid_counts.higher === null && 'none'}
                  </div>
                )}
                <div style={{ fontSize: 13, marginBottom: 4 }}>The {preview.count} highest-scoring films (take any out with <em>Remove</em>):</div>
                <RankingTable films={preview.films} openId={openId} setOpenId={setOpenId} removed={removed} onToggleRemove={toggleRemove} />
                <div style={{ marginTop: 12, fontSize: 13 }}>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>Add a film by hand</div>
                  <FilmSearch apiJson={apiJson}
                    note={(f) => (preview.films.some((x) => x.identifier === f.identifier) ? `already in the top ${preview.count}` : added.some((x) => x.identifier === f.identifier) ? 'added' : null)}
                    onAdd={(f) => setAdded((a) => [...a, f])} />
                  {added.length > 0 && (
                    <div style={{ marginTop: 8 }}>
                      <div style={{ fontWeight: 600, marginBottom: 2 }}>Added by hand ({added.length})</div>
                      <ul style={{ margin: 0, paddingLeft: 18 }}>
                        {added.map((f) => (
                          <li key={f.identifier}>{f.title}{f.creator && <span style={{ color: 'var(--muted)' }}> by {f.creator}</span>}{' '}
                            <button style={{ fontSize: 12 }} onClick={() => setAdded((a) => a.filter((x) => x.identifier !== f.identifier))}>Take out</button></li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
                {preview.valid && (
                  <div style={{ marginTop: 10 }}>
                    {!confirming
                      ? <button className="btn-primary" onClick={() => setConfirming(true)} disabled={finalCount < 1}>Confirm {finalCount} finalists…</button>
                      : <div style={{ fontSize: 13 }}>Make these {finalCount} films the finalists?
                          <div style={{ fontSize: 12, color: 'var(--muted-2)', margin: '4px 0' }}>This does not give the films to the judges and does not email anyone: both are separate steps on Judging.</div>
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
        The ranked tables, with the average in each category, every rating and comment, and downloads, are on <a href={link('#/admin/results')}>Results and Rankings</a>.
        {' '}{o.fully_reviewed} of {o.films} films are fully reviewed.
      </div>
    </div>
  )
}

// Judging -> Progress and Pooling: how far the judges have got, and getting the finalists to them.
export function JudgingProgress({ apiJson }) {
  const { link, api } = usePlace()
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
    return <p style={{ color: 'var(--muted)' }}>There are no finalists yet. Choose them on <a href={link('#/admin/progress')}>Progress and Pooling</a> under Reviewing.</p>
  }
  const missing = pool.judges.some((j) => j.films < pool.films.length)    // some judge doesn't hold every finalist yet
  const holders = pool.judges.some((j) => j.films > 0)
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
          <button className={missing ? 'btn-primary' : undefined} onClick={assignAgain}>Give the finalists to the judges</button>
          <span style={{ fontSize: 13, color: 'var(--muted-2)', alignSelf: 'center' }}>
            {missing ? 'The judges only get their films when you press this.' : 'Every judge has all the finalists. Press it again after adding a judge on the People page.'}
          </span>
        </div>
      </div>

      {!holders && <div style={{ fontSize: 13, color: 'var(--muted-2)' }}>The judges can be emailed their films once they have been given them.</div>}
      <NotificationPanel apiJson={apiJson} kind="judges_ready" title="Email the judges" refreshKey={panelKey}
        blurb="“Films to judge”: each judge's own sign-in link and the finalist films (alphabetical, no scores), sent separately to each of them. Nothing is sent until you press the button." unsentLabel="Email the judges their films" />

      {jres?.complete && <NotificationPanel apiJson={apiJson} kind="judges_done" title="Email to admins: the judges have finished"
        blurb="Sent automatically when the last judge rated the last film: every admin gets the judges' table and their own sign-in link." unsentLabel="Send it now" />}

      <div style={{ fontSize: 14 }}>
        The judges' ranking and every judge rating are on <a href={link('#/admin/judging-results')}>Results and Rankings</a> under Judging.
      </div>
    </div>
  )
}
