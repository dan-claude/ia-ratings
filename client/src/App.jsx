import { Fragment, useEffect, useRef, useState } from 'react'
import { ActivityTab, BackupEmailCard, ClearPoolControl, DangerCard, FilmCheck, NotificationPanel, OverviewTab, ResetAllControl, ResetDistributionControl, RestoreReport, SettingsTab } from './AdminExtras.jsx'
import { JudgingResultsTab, ResultsTab } from './AdminResults.jsx'
import { FinalistsChooser, JudgingProgress } from './AdminFinalists.jsx'
import { PartyPeople, PlaceBanner, PlaceSwitcher, WatchPartiesTab } from './PartyAdmin.jsx'
import { MAIN, PlaceContext, apiFor, hashFor, splitHash, usePlace } from './place.js'

function linkifyText(text) {
  // Splitting on a pattern with one capture group puts every link at an odd position, so nothing has to be tested again
  // (a global regex with .test() remembers where it stopped and misjudged some parts).
  const parts = text.split(/(https?:\/\/[^\s]+)/)
  return parts.map((part, i) => {
    if (i % 2 === 0) return part
    // L3: Validate URL before rendering as a link — guard against javascript:/data: schemes.
    try {
      const parsed = new URL(part)
      if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return part
    } catch {
      return part
    }
    return <a key={i} href={part} target="_blank" rel="noreferrer">{part}</a>
  })
}

// The spreadsheet columns an import can use (key, label, required).
const IMPORT_FIELDS = [
  ['link', 'Archive.org link', true],
  ['title', 'Title', false],
  ['creator', 'Creator (the “by” credit)', false],
  ['description', 'Description', false],
  ['public_domain_works', 'Public domain works used', false],
  ['ai_disclosure', 'AI disclosure', false],
  ['eligible', 'Eligible (yes/no)', false],
]

function blankMapping() {
  return Object.fromEntries(IMPORT_FIELDS.map(([key]) => [key, null]))
}

// A date input value (YYYY-MM-DD, local) `days` from now.
function dateInDays(days) {
  const d = new Date(Date.now() + days * 86400000)
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

// Sign-in links are built from the address the admin is using; the server only knows the path.
function fullLinkUrl(link) {
  return `${window.location.origin}${link.path}`
}

function describeLink(link) {
  if (!link) return 'no link'
  const when = new Date(link.expires_at).toLocaleDateString()
  const used = link.use_count > 0 && link.last_used_at ? `, used ${link.use_count} time${link.use_count === 1 ? '' : 's'} (last ${new Date(link.last_used_at).toLocaleDateString()})` : ', never used'
  return (link.state === 'expired' ? `expired ${when}` : `active until ${when}`) + used
}

// The last one-time link that was emailed to a person: waiting for its first use, used, or expired.
// What each automatic email is called on the People page.
const NOTIFICATION_LABEL = { reviewers_ready: 'Films ready', all_reviewed: 'All films reviewed', judges_ready: 'Films to judge', judges_done: 'Judges done', restored: 'Restore notice' }

function describeEmailLink(e) {
  if (!e) return ''
  const when = new Date(e.sent_at).toLocaleDateString()
  if (e.reusable) {
    const until = e.expires_at ? new Date(e.expires_at).toLocaleDateString() : ''
    const uses = `used ${e.use_count} time${e.use_count === 1 ? '' : 's'}`
    if (e.state === 'cancelled') return `emailed reusable link replaced by a newer one (sent ${when}, ${uses})`
    if (e.state === 'expired') return `emailed reusable link expired ${until} (sent ${when}, ${uses})`
    return `emailed reusable link, works until ${until} (sent ${when}, ${e.use_count ? uses : 'not used yet'})`
  }
  if (e.state === 'used') return `emailed link used (sent ${when})`
  if (e.state === 'expired') return `emailed link expired unused (sent ${when})`
  return `emailed link sent ${when}, not used yet`
}

// ---------------------------------------------------------------------------
// AdminPanel
// ---------------------------------------------------------------------------

function describeJob(st) {
  if (!st) return ''
  const lengths = st.kind === 'lengths' || st.phase === 'lengths'        // looking up film running times, not titles
  if (st.kind === 'check') {
    if (st.state === 'running') return st.total ? `Checking the films with archive.org… ${st.done} of ${st.total}` : 'Checking the films with archive.org…'
    if (st.state === 'done') return `Check finished ${new Date(st.finished_at * 1000).toLocaleString()} (${st.processed} films checked).`
    if (st.state === 'error') return `The last check failed: ${st.error}`
  }
  if (st.state === 'running') {
    const what = lengths ? 'film lengths' : 'film titles'
    return st.total ? `Looking up ${what} on archive.org… ${st.done} of ${st.total}` : `Looking up ${what} on archive.org…`
  }
  if (st.state === 'done') {
    return st.kind === 'lengths'
      ? `Length lookup finished ${new Date(st.finished_at * 1000).toLocaleString()} — ${st.processed} lengths found.`
      : `Title lookup finished ${new Date(st.finished_at * 1000).toLocaleString()} — ${st.processed} titles found (film lengths looked up too).`
  }
  if (st.state === 'error') return `Last ${st.kind === 'lengths' ? 'length' : 'title'} lookup failed: ${st.error}`
  return ''
}

// ---------------------------------------------------------------------------
// Reviews: handing films out to reviewers, and how far reviewing has got
// ---------------------------------------------------------------------------

// What people read for each stored status (the stored values and the API stay assigned / seen / rated).
const STATUS_LABEL = { assigned: 'not opened', seen: 'opened', rated: 'rated' }

const STATUS_STYLE = {
  assigned: { background: 'var(--border-soft)', color: 'var(--text-2)' },
  seen: { background: 'var(--chip-seen-bg)', color: 'var(--chip-seen-fg)' },
  rated: { background: 'var(--chip-rated-bg)', color: 'var(--chip-rated-fg)' },
}

function StatusChip({ status, label }) {
  return <span style={{ ...STATUS_STYLE[status], borderRadius: 10, padding: '1px 8px', fontSize: 12 }}>{label || STATUS_LABEL[status] || status}</span>
}

function ReviewsTab({ apiJson, onDataChanged }) {
  const place = usePlace()
  const { link } = place
  const [data, setData] = useState(null)   // { overall, people, films }
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmDistribute, setConfirmDistribute] = useState(false)
  const [openPerson, setOpenPerson] = useState(null)   // person id whose films are shown
  const [onlyNeeding, setOnlyNeeding] = useState(false)
  const [addChoice, setAddChoice] = useState({})       // film identifier -> user id chosen in its "add" select
  const [panelKey, setPanelKey] = useState(0)          // bumped after handing out, so the emails panel looks again
  const [moreOpen, setMoreOpen] = useState(false)      // "Hand out to more reviewers" is open
  const [moreChoice, setMoreChoice] = useState('')     // a number as text, or 'everyone'

  async function load() {
    setError('')
    const { ok, data: d } = await apiJson('/api/admin/progress')
    if (ok) setData(d)
    else setError(d?.error || 'Could not load progress')
  }
  useEffect(() => { load() }, [])

  async function distribute() {
    setBusy(true); setMsg('')
    const { ok, data: d } = await apiJson('/api/admin/distribute', { method: 'POST' })
    setBusy(false); setConfirmDistribute(false)
    if (!ok) { setMsg(`Error: ${d?.error || 'Could not hand out the films'}`); return }
    setMsg(`Handed out ${d.films} films to ${d.reviewers} reviewers (${d.assignments} reviews; each reviewer has ${d.per_reviewer.min === d.per_reviewer.max ? d.per_reviewer.min : `${d.per_reviewer.min}–${d.per_reviewer.max}`} films). Nobody has been emailed yet: use the button below when you are ready.`)
    setPanelKey((k) => k + 1)
    await load(); onDataChanged()
  }

  async function handOutMore(wanted) {
    setBusy(true); setMsg('')
    const { ok, data: d } = await apiJson('/api/admin/distribute/more', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reviews_per_film: wanted }) })
    setBusy(false)
    if (!ok) { setMsg(`Error: ${d?.error || 'Could not hand the films out to more reviewers'}`); return }
    setMoreOpen(false); setMoreChoice('')
    setMsg(`Every film now goes to ${d.reviews_per_film} reviewers: ${d.added} more reviews were handed out. Nobody has been emailed. People who were already emailed their films are not told about the extra ones: use "Send to everyone again" below if you want to.`)
    setPanelKey((k) => k + 1)
    await load(); onDataChanged()
  }

  async function addAssignment(film) {
    const uid = Number(addChoice[film.identifier])
    if (!uid) return
    setMsg('')
    const { ok, data: d } = await apiJson('/api/admin/assignments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user_id: uid, identifier: film.identifier }),
    })
    if (!ok) { setMsg(`Error: ${d?.error || 'Could not assign'}`); return }
    setAddChoice({ ...addChoice, [film.identifier]: '' })
    await load()
  }

  async function removeAssignment(film, a) {
    setMsg('')
    const { ok, data: d } = await apiJson(`/api/admin/assignments/${a.user_id}/${encodeURIComponent(film.identifier)}${a.round ? `?round=${a.round}` : ''}`, { method: 'DELETE' })
    if (!ok) { setMsg(`Error: ${d?.error || 'Could not remove'}`); return }
    await load()
  }

  if (!data) return error ? <div style={{ color: 'var(--danger)' }}>{error}</div> : <p style={{ color: 'var(--muted)' }}>Loading…</p>

  const o = data.overall
  const isReviewing = (p) => p.roles.includes('reviewer') || p.roles.includes('participant')       // a participant is handed films like a reviewer
  const raters = data.people.filter((p) => isReviewing(p) || p.roles.includes('judge'))
  const person = data.people.find((p) => p.id === openPerson)
  const personFilms = person
    ? data.films.flatMap((f) => f.assignees.filter((x) => x.user_id === person.id).map((a) => ({ f, a })))
    : []
  const films = onlyNeeding ? data.films.filter((f) => !f.fully_reviewed) : data.films

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div role="status" style={{ border: '1px solid var(--info-border)', background: 'var(--info-bg)', borderRadius: 8, padding: '10px 14px', maxWidth: 700 }}>
        <div style={{ fontSize: 15 }}>
          <strong>{o.fully_reviewed}</strong> of <strong>{o.films}</strong> films fully reviewed; <strong>{o.needing_reviews}</strong> still need at least one review.
        </div>
        <div style={{ fontSize: 12, color: 'var(--muted-2)', marginTop: 4 }}>
          A film is fully reviewed when {o.reviews_per_film} reviewers have rated it. Reviews handed out: {o.assignments.assigned + o.assignments.seen + o.assignments.rated}
          {' '}({o.assignments.assigned} not opened, {o.assignments.seen} opened, {o.assignments.rated} rated).
        </div>
        <button onClick={load} style={{ fontSize: 12, marginTop: 6 }}>↻ Update</button>
        {o.films > 0 && o.fully_reviewed === o.films && (
          <button onClick={() => document.getElementById('finalists')?.scrollIntoView({ behavior: 'smooth', block: 'start' })} className="btn-primary" style={{ fontSize: 12, marginTop: 6, marginLeft: 8 }}>
            Every film is reviewed: choose the finalists ↓
          </button>
        )}
      </div>

      {msg && <div style={{ fontSize: 13, color: msg.startsWith('Error') ? 'var(--danger)' : 'var(--ok)' }}>{msg}</div>}

      {!o.distributed ? (
        <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 12, maxWidth: 700 }}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Hand out the films</div>
          <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 8 }}>
            Gives every film to {o.reviews_per_film} different reviewers, chosen at random and spread evenly (change the number under <a href={link('#/admin/settings')}>Settings</a>). It runs once; after that you can hand the films out to more reviewers, or reset to start over.
            Handing out does not email anyone: the reviewers are emailed with a separate button afterwards.
          </div>
          {!confirmDistribute ? (
            <button className="btn-primary" onClick={() => setConfirmDistribute(true)} disabled={o.films === 0}>Hand out the films…</button>
          ) : (
            <div>
              <div style={{ fontSize: 13, marginBottom: 6 }}>Hand out {o.films} films to the {raters.filter(isReviewing).length} reviewers now?</div>
              <button className="btn-primary" onClick={distribute} disabled={busy}>{busy ? 'Working…' : 'Yes, hand them out'}</button>{' '}
              <button onClick={() => setConfirmDistribute(false)} disabled={busy}>Cancel</button>
            </div>
          )}
        </div>
      ) : (
        <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 12, maxWidth: 700 }}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Films have been handed out</div>
          <div style={{ fontSize: 13, color: 'var(--muted-2)' }}>Every film goes to {o.reviews_per_film} reviewers. To start over, use <a href={link('#/admin/data')}>Reset distribution</a> under {place.isMain ? 'Exports and safety' : 'Exports'}.</div>
          {!data.films.some((f) => f.in_judges_pool) && (() => {
            const reviewerCount = raters.filter(isReviewing).length
            const options = []
            for (let n = o.reviews_per_film + 1; n <= reviewerCount; n++) options.push(n)
            const wanted = moreChoice === 'everyone' ? 'everyone' : Number(moreChoice)
            return (
              <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--border)' }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>Hand out to more reviewers</div>
                <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 8 }}>
                  Gives every film to more reviewers (nobody loses a film, and nothing already rated changes). You can do this until the finalists are chosen;
                  new reviewers you have added since are used too. It sends no email.
                </div>
                {options.length === 0 ? (
                  <div style={{ fontSize: 13 }}>Every reviewer already has every film, or there are no more reviewers to give them to. Add reviewers on the People page first.</div>
                ) : !moreOpen ? (
                  <button onClick={() => { setMoreOpen(true); setMoreChoice(String(options[0])) }}>Hand out to more reviewers…</button>
                ) : (
                  <div style={{ fontSize: 13 }}>
                    Every film should go to{' '}
                    <select value={moreChoice} onChange={(e) => setMoreChoice(e.target.value)} aria-label="Reviewers per film">
                      {options.map((n) => <option key={n} value={String(n)}>{n} reviewers</option>)}
                      <option value="everyone">everyone ({reviewerCount} reviewers)</option>
                    </select>{' '}
                    <button className="btn-primary" onClick={() => handOutMore(wanted)} disabled={busy}>{busy ? 'Working…' : 'Hand out'}</button>{' '}
                    <button onClick={() => setMoreOpen(false)} disabled={busy}>Cancel</button>
                  </div>
                )}
              </div>
            )
          })()}
        </div>
      )}

      {o.distributed && <NotificationPanel apiJson={apiJson} kind="reviewers_ready" title="Email the reviewers" refreshKey={panelKey}
        blurb="“Your films are ready to review”: each reviewer's own sign-in link and film list, sent separately to each of them. Nothing is sent until you press the button." unsentLabel="Email the reviewers their films" />}

      <div>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>People</div>
        {raters.length === 0 ? <p style={{ color: 'var(--muted)', margin: 0 }}>No reviewers or judges yet (People page).</p> : (
          <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
            <thead><tr><th>person</th><th>roles</th><th>not opened</th><th>opened</th><th>rated</th><th>total</th><th></th></tr></thead>
            <tbody>
              {data.people.map((p) => (
                <tr key={p.id}>
                  <td style={{ wordBreak: 'break-all' }}>{p.email}</td>
                  <td>{p.roles.join(', ') || '—'}</td>
                  <td>{p.assigned}</td><td>{p.seen}</td><td>{p.rated}</td><td>{p.total}</td>
                  <td>{p.total > 0 && <button style={{ fontSize: 12 }} onClick={() => setOpenPerson(openPerson === p.id ? null : p.id)}>{openPerson === p.id ? 'Hide films' : 'Show films'}</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {person && (
          <div style={{ marginTop: 10, border: '1px solid var(--border)', borderRadius: 8, padding: 10, maxWidth: 700 }}>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>Films for {person.email}</div>
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
              {personFilms.map(({ f, a }) => <li key={`${f.identifier}:${a.round}`}>{f.title}{a.round === 'judges' && <span style={{ color: 'var(--muted)' }}> (judging)</span>} <StatusChip status={a.status} /></li>)}
            </ul>
          </div>
        )}
      </div>

      <div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 6 }}>
          <span style={{ fontWeight: 600 }}>Films</span>
          <label style={{ fontSize: 13 }}><input type="checkbox" checked={onlyNeeding} onChange={(e) => setOnlyNeeding(e.target.checked)} /> Only films that still need reviews ({o.needing_reviews})</label>
        </div>
        {films.length === 0 ? <p style={{ color: 'var(--muted)', margin: 0 }}>{o.films === 0 ? 'No films yet (Import tab).' : 'Every film is fully reviewed.'}</p> : (
          <div style={{ overflowX: 'auto' }}>
            <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
              <thead><tr><th>film</th><th>reviews</th><th>reviewers</th><th>add by hand</th></tr></thead>
              <tbody>
                {films.map((f) => {
                  const free = raters.filter((p) => !f.assignees.some((a) => a.user_id === p.id))
                  return (
                    <tr key={f.identifier}>
                      <td>{f.title}{f.creator && <span style={{ color: 'var(--muted)' }}> by {f.creator}</span>}</td>
                      <td style={{ whiteSpace: 'nowrap' }}>{f.rated} / {o.reviews_per_film}{f.fully_reviewed ? ' ✓' : ''}</td>
                      <td>
                        {f.assignees.length === 0 ? <span style={{ color: 'var(--faint)' }}>—</span> : f.assignees.map((a) => (
                          <div key={a.user_id} style={{ whiteSpace: 'nowrap' }}>
                            {a.email} <StatusChip status={a.status} />
                            {a.status !== 'rated' && <button style={{ fontSize: 11, marginLeft: 4 }} title="Take this film off their list" aria-label={`Remove ${f.title} from ${a.email}`} onClick={() => removeAssignment(f, a)}>✕</button>}
                          </div>
                        ))}
                      </td>
                      <td style={{ whiteSpace: 'nowrap' }}>
                        <select value={addChoice[f.identifier] || ''} onChange={(e) => setAddChoice({ ...addChoice, [f.identifier]: e.target.value })} aria-label={`Person to give ${f.title} to`} style={{ maxWidth: 170 }}>
                          <option value="">— person —</option>
                          {free.map((p) => <option key={p.id} value={p.id}>{p.email} ({p.roles.filter((r) => r !== 'admin').join('/')})</option>)}
                        </select>{' '}
                        <button style={{ fontSize: 12 }} disabled={!addChoice[f.identifier]} onClick={() => addAssignment(f)}>Add</button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}

// onDataChanged: called after an import or when the DB is emptied, so the
// rating view can reload.
// page: which admin page the URL asks for (overview, films, people, settings, progress, results, judging, judging-results, data).
function AdminPanel({ apiJson, onDataChanged, meId, page }) {
  const place = usePlace()
  const { link, api } = place
  const siteView = place.isMain                      // the main contest's pages: the site admin's own (films, accounts, backups, ...)
  // Does this place have a judging round? (The main contest always does; a watch party's host can switch it off.)
  // null = a party's answer has not arrived yet (pages that depend on it wait, instead of guessing "on" and asking for finalists
  // a party without judging refuses)
  const [judgingOn, setJudgingOn] = useState(siteView ? true : null)
  useEffect(() => {
    if (siteView) return
    apiJson('/api/admin/settings').then(({ ok, data }) => { setJudgingOn(ok ? !!data.judging_enabled : true) })
  }, [])
  const siteTabs = ['overview', 'films', 'people', 'settings', 'progress', 'results', 'judging', 'judging-results', 'data', 'activity', 'parties']
  const hostTabs = ['overview', 'people', 'settings', 'progress', 'results', ...(judgingOn ? ['judging', 'judging-results'] : []), 'data', 'activity']
  const tab = (siteView ? siteTabs : hostTabs).includes(page) ? page : 'overview'

  // Background job state (the title lookup after an import; status comes from the server, so it survives a page reload)
  const [jobStatus, setJobStatus] = useState(null)   // { state, kind, phase, done, total, processed, error, film_count, ... }
  const prevJobState = useRef(null)

  // Spreadsheet (CSV) import state
  const [impFile, setImpFile] = useState('')          // file name, for display
  const [impCsv, setImpCsv] = useState('')            // CSV text
  const [impPreview, setImpPreview] = useState(null)  // { headers, row_count, sample_rows }
  const [impMap, setImpMap] = useState(blankMapping())
  const [impPlan, setImpPlan] = useState(null)        // dry-run result
  const [impOnExisting, setImpOnExisting] = useState('')  // '' | 'skip' | 'update' — admin must choose if any exist
  const [impLookup, setImpLookup] = useState(true)
  const [impBusy, setImpBusy] = useState(false)
  const [impMsg, setImpMsg] = useState('')
  const [impResult, setImpResult] = useState(null)

  // Empty-database state
  const [emptyOpen, setEmptyOpen] = useState(false)
  const [emptyConfirmText, setEmptyConfirmText] = useState('')
  const [emptying, setEmptying] = useState(false)
  const [emptyMsg, setEmptyMsg] = useState('')

  // Backup/restore state
  const [backupStatus, setBackupStatus] = useState('')
  const [restoreStatus, setRestoreStatus] = useState('')
  const [restorePending, setRestorePending] = useState(null)  // parsed JSON waiting for confirm
  const [restoring, setRestoring] = useState(false)
  const [restoreEmail, setRestoreEmail] = useState(null)      // the "email everyone" tick-box (null = on when email is set up)
  const [restoreResult, setRestoreResult] = useState(null)    // the response of the last restore: report, report_error, emails

  // DB browser state
  const [tables, setTables] = useState(null)   // { tableName: rowCount }
  const [selTable, setSelTable] = useState('')
  const [rows, setRows] = useState(null)
  const [orderBy, setOrderBy] = useState('')
  const [limit, setLimit] = useState('100')
  const [dbError, setDbError] = useState('')
  const [dbLoading, setDbLoading] = useState(false)

  // Users state
  const [users, setUsers] = useState(null)
  const [usersLoading, setUsersLoading] = useState(false)
  const [usersError, setUsersError] = useState('')
  const [actionMsg, setActionMsg] = useState('')
  const [userFilter, setUserFilter] = useState('all')   // all | admin | reviewer | judge | none
  const [openUser, setOpenUser] = useState(null)         // id of the person whose link controls are open
  const [invEmail, setInvEmail] = useState('')
  const [invRoles, setInvRoles] = useState({ admin: false, reviewer: true, judge: false })
  const [invExpiry, setInvExpiry] = useState(dateInDays(7))
  const [invBusy, setInvBusy] = useState(false)
  const [newLink, setNewLink] = useState(null)      // { email, url, expires_at } — shown once, never stored
  const [rowExpiry, setRowExpiry] = useState({})    // user id -> date text for that row's link controls
  const [copied, setCopied] = useState(false)
  const [emailInfo, setEmailInfo] = useState(null)   // GET /api/admin/email: { configured, from, missing, link_days }
  const [invMode, setInvMode] = useState('none')    // what happens when a person is added: 'none' (nothing) | 'email' | 'link'
  const [emailBusy, setEmailBusy] = useState('')     // '' | 'test' | a user id while its link is being emailed
  const [siteSet, setSiteSet] = useState(null)         // the site settings (link choices and Defaults), once loaded
  const defaultsApplied = useRef(false)
  const [invLinkType, setInvLinkType] = useState('')   // link type for an emailed invite: '' = as the site setting says
  const [invLinkDays, setInvLinkDays] = useState('')
  const [emailChoice, setEmailChoice] = useState({})   // user id -> { type, days } picked for one "Email link"
  const [showRemoved, setShowRemoved] = useState(false)  // list the people who were removed (kept because they have ratings) instead

  async function loadTables() {
    setDbLoading(true)
    setDbError('')
    const { ok, data } = await apiJson('/api/admin/db/tables')
    setDbLoading(false)
    if (ok) setTables(data)
    else setDbError(data?.error || 'Failed to load tables')
  }

  async function loadRows(table, opts = {}) {
    const t = table || selTable
    if (!t) return
    setDbLoading(true)
    setDbError('')
    setRows(null)
    const params = new URLSearchParams()
    const o = opts.orderBy !== undefined ? opts.orderBy : orderBy
    const l = opts.limit   !== undefined ? opts.limit   : limit
    if (o) params.set('order_by', o)
    if (l) params.set('limit',    l)
    const { ok, data } = await apiJson(`/api/admin/db/${t}?${params}`)
    setDbLoading(false)
    if (ok) setRows(data)
    else setDbError(data?.error || 'Failed to load rows')
  }

  async function loadUsers() {
    setUsersLoading(true)
    setUsersError('')
    const { ok, data } = await apiJson(showRemoved ? '/api/admin/users?removed=1' : '/api/admin/users')
    setUsersLoading(false)
    if (ok) setUsers(data)
    else setUsersError(data?.error || 'Failed to load users')
    const mail = await apiJson('/api/admin/email')
    if (mail.ok) setEmailInfo(mail.data)
    const st = await apiJson('/api/admin/site-settings')
    if (st.ok) setSiteSet(st.data)
  }

  // The first time the site settings arrive, the Add person form starts from the Defaults (role ticked, what happens, link life).
  useEffect(() => {
    if (!siteSet || defaultsApplied.current) return
    defaultsApplied.current = true
    setInvRoles({ admin: false, reviewer: siteSet.site_first_role_main === 'reviewer', judge: siteSet.site_first_role_main === 'judge' })
    setInvMode({ nothing: 'none', email: 'email', show_link: 'link' }[siteSet.site_add_action] || 'none')
    setInvExpiry(dateInDays(siteSet.site_reusable_link_days))
  }, [siteSet])
  const reusableDays = siteSet?.site_reusable_link_days ?? 7
  useEffect(() => { if (users !== null) loadUsers() }, [showRemoved])   // switch between the people and the removed people

  // Send one person's failed automatic email again.
  async function retryNotification(u, kind) {
    setActionMsg('')
    const { ok, data } = await apiJson(`/api/admin/notifications/${kind}/send`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ only: 'failed', user_ids: [u.id] }),
    })
    setActionMsg(ok ? `Trying again to email ${u.email}.` : `Error: ${data?.error || 'Could not send'}`)
    loadUsers()
  }

  // While automatic emails are still going out, refresh the list so each moves from "sending…" to sent.
  useEffect(() => {
    if (!users?.some((u) => (u.emails || []).some((e) => e.status === 'waiting'))) return undefined
    const t = setTimeout(loadUsers, 2000)
    return () => clearTimeout(t)
  }, [users])

  async function sendTestEmail() {
    setEmailBusy('test'); setActionMsg('')
    const { ok, data } = await apiJson('/api/admin/email/test', { method: 'POST' })
    setEmailBusy('')
    setActionMsg(ok ? `Test message sent to ${data.to}. Check that inbox (and spam).` : `Error: ${data?.error || 'Could not send the test message'}`)
  }

  // `choice` is { type, days } picked for this one send (from the person's Manage panel); none = the site settings decide.
  async function emailLink(u, choice) {
    setEmailBusy(u.id); setActionMsg(''); setNewLink(null)
    const body = choice ? { link_type: choice.type || undefined, link_days: choice.days ? Number(choice.days) : undefined } : {}
    const { ok, data } = await apiJson(`/api/admin/users/${u.id}/email-link`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    setEmailBusy('')
    setActionMsg(ok
      ? (data.reusable
        ? `A reusable sign-in link was emailed to ${data.to}. It can be used again and again until ${new Date(data.expires_at).toLocaleDateString()}.`
        : `A one-time sign-in link was emailed to ${data.to}. It works once and expires ${new Date(data.expires_at).toLocaleDateString()}.`)
      : `Error: ${data?.error || 'Could not email the link'}`)
    loadUsers()
  }

  async function setRole(user, role, on) {
    setActionMsg('')
    const current = [user.is_admin ? 'admin' : null, user.is_reviewer ? 'reviewer' : null, user.is_judge ? 'judge' : null].filter(Boolean)
    const roles = on ? [...new Set([...current, role])] : current.filter((r) => r !== role)
    const { ok, data } = await apiJson(`/api/admin/users/${user.id}/roles`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ roles }),
    })
    if (ok) {
      setActionMsg(`Roles for user ${user.id} updated: ${data.roles.length ? data.roles.join(', ') : 'none'}.`)
    } else {
      setActionMsg(data?.error || 'Action failed')
    }
    loadUsers()
  }

  async function sendInvite(e, restore = false) {
    e?.preventDefault?.()
    setInvBusy(true); setActionMsg(''); setNewLink(null); setCopied(false)
    const roles = Object.keys(invRoles).filter((r) => invRoles[r])
    const body = invMode === 'email' ? { email: invEmail, roles, send_email: true, link_type: invLinkType || undefined, link_days: invLinkDays ? Number(invLinkDays) : undefined }
      : invMode === 'link' ? { email: invEmail, roles, show_link: true, expires_at: invExpiry || null }
        : { email: invEmail, roles }
    const { ok, data } = await apiJson('/api/admin/users', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(restore ? { ...body, restore: true } : body),
    })
    setInvBusy(false)
    if (!ok && data?.code === 'archived_person') {
      // The address belongs to someone who was removed but kept (they have ratings). Bringing them back is the admin's call.
      if (window.confirm(`${data.email} was removed on ${new Date(data.archived_at).toLocaleDateString()}. Their ratings were kept.\n\nAdd them back? The same account returns with its ratings and holds only the roles you ticked now.`)) return sendInvite(null, true)
      return
    }
    if (!ok) { setActionMsg(`Error: ${data?.error || 'Could not add that person'}`); return }
    setInvEmail('')
    if (invMode === 'email') {
      setActionMsg(data.email.sent
        ? `Added ${data.user.email} and emailed them a sign-in link. ${data.email.reusable ? 'It can be used again and again until' : 'It works once and expires'} ${new Date(data.email.expires_at).toLocaleDateString()}.`
        : `Error: ${data.user.email} was added, but the email could not be sent: ${data.email.error} Use "Email link" in the list to try again.`)
    } else if (invMode === 'link') {
      setNewLink({ email: data.user.email, url: fullLinkUrl(data.link), expires_at: data.link.expires_at })
    } else {
      setActionMsg(`${data.restored ? 'Brought back' : 'Added'} ${data.user.email}${data.user.roles.length ? ` (${data.user.roles.join(', ')})` : ''}. Nothing was sent.`)
    }
    loadUsers()
  }

  function expiryFor(u) { return rowExpiry[u.id] ?? dateInDays(reusableDays) }

  async function issueLink(u) {
    setActionMsg(''); setNewLink(null); setCopied(false)
    const { ok, data } = await apiJson(`/api/admin/users/${u.id}/login-link`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expires_at: expiryFor(u) }),
    })
    if (!ok) { setActionMsg(`Error: ${data?.error || 'Could not create a link'}`); return }
    setNewLink({ email: u.email, url: fullLinkUrl(data.link), expires_at: data.link.expires_at })
    loadUsers()
  }

  async function removePerson(u) {
    const note = u.roles.length || u.watch_parties ? ` They hold ${[...u.roles, u.watch_parties ? `${u.watch_parties} watch ${u.watch_parties === 1 ? 'party role' : 'party roles'}` : ''].filter(Boolean).join(' and ')}, which end now.` : ''
    if (!window.confirm(`Remove ${u.email}?\n\nThey are signed out everywhere, their links stop working, they lose every role in every place and are never emailed again.${note}\n\nIf they never held or rated a film the account is deleted. If they did, it is kept (hidden, unable to sign in) so the results do not change, and adding the same address again brings it back.`)) return
    setActionMsg(''); setNewLink(null)
    const { ok, data } = await apiJson(`/api/admin/users/${u.id}`, { method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm: u.email }) })
    if (!ok) { setActionMsg(`Error: ${data?.error || 'Could not remove that person'}`); return }
    setActionMsg(data.result === 'deleted' ? `${u.email} was removed and the account deleted.` : `${u.email} was removed. They have ratings, so the account is kept hidden and cannot sign in; adding the address again brings it back.`)
    loadUsers()
  }

  async function cancelLink(u) {
    setActionMsg(''); setNewLink(null)
    const { ok, data } = await apiJson(`/api/admin/users/${u.id}/login-link`, { method: 'DELETE' })
    if (!ok) { setActionMsg(`Error: ${data?.error || 'Could not cancel the link'}`); return }
    setActionMsg(`Link cancelled for ${u.email}; they are logged out.`)
    loadUsers()
  }

  async function changeExpiry(u) {
    setActionMsg('')
    const { ok, data } = await apiJson(`/api/admin/users/${u.id}/login-link`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expires_at: expiryFor(u) }),
    })
    if (!ok) { setActionMsg(`Error: ${data?.error || 'Could not change the expiry'}`); return }
    setActionMsg(`Link for ${u.email} now expires ${new Date(data.expires_at).toLocaleDateString()}.`)
    loadUsers()
  }

  async function copyLink() {
    try { await navigator.clipboard.writeText(newLink.url); setCopied(true) } catch { setCopied(false) }
  }

  async function downloadBackup() {
    setBackupStatus('Preparing backup…')
    try {
      const res = await fetch('/api/admin/db/backup', { credentials: 'include' })
      if (!res.ok) {
        const d = await res.json().catch(() => ({}))
        setBackupStatus(`Error: ${d.error || res.statusText}`)
        return
      }
      const blob = await res.blob()
      const disposition = res.headers.get('Content-Disposition') || ''
      const match = disposition.match(/filename="([^"]+)"/)
      const filename = match ? match[1] : 'ia_ratings_backup.json'
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url; a.download = filename; a.click()
      URL.revokeObjectURL(url)
      setBackupStatus(`Downloaded ${filename}`)
    } catch (e) {
      setBackupStatus(`Error: ${e.message}`)
    }
  }

  function handleRestoreFile(e) {
    setRestoreStatus('')
    setRestorePending(null)
    const file = e.target.files[0]
    if (!file) return
    const reader = new FileReader()
    reader.onload = (ev) => {
      try {
        const parsed = JSON.parse(ev.target.result)
        if (parsed.app !== 'ia_ratings') {
          setRestoreStatus('Error: not an ia_ratings backup file')
          return
        }
        setRestorePending(parsed)
        setRestoreStatus('')
        setRestoreResult(null)
        apiJson('/api/admin/email').then((m) => { if (m.ok) setEmailInfo(m.data) })
      } catch {
        setRestoreStatus('Error: could not parse JSON')
      }
    }
    reader.readAsText(file)
    e.target.value = ''  // reset so same file can be re-selected
  }

  async function confirmRestore() {
    if (!restorePending) return
    setRestoring(true)
    setRestoreStatus('Restoring…')
    const { ok, data } = await apiJson(`/api/admin/db/restore?email=${restoreEmail ?? !!emailInfo?.configured}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(restorePending),
    })
    setRestoring(false)
    setRestorePending(null)
    if (ok) {
      const counts = Object.entries(data.restored || {}).map(([t, n]) => `${t}: ${n}`).join(', ')
      setRestoreStatus(`Restored from ${data.exported_at} — ${counts}`)
      setRestoreResult(data)
      // Invalidate cached DB browser data
      setTables(null); setRows(null); setUsers(null)
    } else {
      setRestoreStatus(`Error: ${data?.error || 'Restore failed'}`)
    }
  }

  function resetImport() {
    setImpFile(''); setImpCsv(''); setImpPreview(null); setImpPlan(null)
    setImpMap(blankMapping())
    setImpOnExisting('')
  }

  function handleImportFile(e) {
    const file = e.target.files[0]
    e.target.value = ''   // allow re-selecting the same file
    if (!file) return
    setImpMsg(''); setImpResult(null); resetImport()
    const reader = new FileReader()
    reader.onload = async (ev) => {
      const text = String(ev.target.result || '')
      const { ok, data } = await apiJson('/api/admin/import/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ csv_text: text }),
      })
      if (!ok) { setImpMsg(`Error: ${data?.error || 'Could not read that file'}`); return }
      setImpFile(file.name)
      setImpCsv(text)
      setImpPreview(data)
      setImpMap({ ...data.suggested_mapping })
    }
    reader.onerror = () => setImpMsg('Error: could not read that file')
    reader.readAsText(file)
  }

  function importBody(extra = {}) {
    return JSON.stringify({ csv_text: impCsv, mapping: impMap, ...extra })
  }

  async function runImport() {
    setImpBusy(true); setImpMsg('')
    const { ok, data } = await apiJson('/api/admin/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: importBody({
        on_existing: impOnExisting || 'skip',
        lookup_titles: impLookup,
      }),
    })
    setImpBusy(false)
    if (!ok) { setImpMsg(`Error: ${data?.error || 'Import failed'}`); return }
    setImpResult({ result: data.result, skipped: data.skipped, file: impFile })
    resetImport()
    setTables(null); setRows(null)
    await loadJobStatus()    // starts progress polling if a title lookup was started
    onDataChanged()
  }

  async function loadJobStatus() {
    const { ok, data } = await apiJson('/api/admin/jobs/status')
    if (ok) setJobStatus(data)
  }

  async function startLengthLookup() {
    await apiJson('/api/admin/films/lengths', { method: 'POST' })
    await loadJobStatus()
  }

  async function emptyDatabase() {
    setEmptying(true)
    setEmptyMsg('')
    const { ok, data } = await apiJson('/api/admin/db/empty', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirm: 'EMPTY' }),
    })
    setEmptying(false)
    if (ok) {
      const d = data.deleted || {}
      setEmptyMsg(`Emptied: ${d.films ?? 0} films deleted.`)
      setEmptyOpen(false)
      setEmptyConfirmText('')
      setTables(null); setRows(null)   // invalidate cached DB browser data
      await loadJobStatus()
      onDataChanged()
    } else {
      setEmptyMsg(`Error: ${data?.error || 'Could not empty the database'}`)
    }
  }

  // Re-check the import (dry run) whenever the file or the column mapping changes.
  useEffect(() => {
    if (!impCsv || impMap.link === null) { setImpPlan(null); return }
    let cancelled = false
    const t = setTimeout(async () => {
      const { ok, data } = await apiJson('/api/admin/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: importBody({ dry_run: true }),
      })
      if (cancelled) return
      if (ok) { setImpPlan(data); setImpMsg('') } else { setImpPlan(null); setImpMsg(`Error: ${data?.error || 'Could not check the import'}`) }
    }, 250)
    return () => { cancelled = true; clearTimeout(t) }
  }, [impCsv, impMap])

  // Load the job status once, then poll while a job is running.
  useEffect(() => { if (siteView) loadJobStatus() }, [])
  // The import's "look up titles and running times" box starts from the Defaults in Settings.
  useEffect(() => {
    if (siteView) apiJson('/api/admin/site-settings').then(({ ok, data }) => { if (ok) setImpLookup(!!data.site_import_lookup) })
  }, [])
  useEffect(() => {
    if (jobStatus?.state !== 'running') return
    const id = setInterval(loadJobStatus, 1500)
    return () => clearInterval(id)
  }, [jobStatus?.state])
  // When a job we were watching completes, refresh the rating view.
  useEffect(() => {
    const cur = jobStatus?.state
    if (prevJobState.current === 'running' && cur && cur !== 'running') onDataChanged()
    prevJobState.current = cur
  }, [jobStatus?.state])

  useEffect(() => {
    if (!siteView) return
    if (tab === 'data'   && tables === null) loadTables()
    if (tab === 'people' && users  === null) loadUsers()
  }, [tab])

  const cols = rows && rows.length > 0 ? Object.keys(rows[0]) : []

  const SITE_NAV = [
    ['overview', 'Overview', null],
    ['films', 'Films', 'Set up'],
    ['people', 'People', null],
    ['parties', 'Watch parties', null],
    ['settings', 'Settings', null],
    ['progress', 'Progress and Pooling', 'Reviewing'],
    ['results', 'Results and Rankings', null],
    ['judging', 'Progress and Pooling', 'Judging'],
    ['judging-results', 'Results and Rankings', null],
    ['data', 'Exports and safety', 'Data'],
    ['activity', 'Activity', null],
  ]
  // A watch party's host gets the same pages, cut down to their party (no films, accounts, backups or database).
  const HOST_NAV = [
    ['overview', 'Overview', null],
    ['people', 'People', 'Set up'],
    ['settings', 'Settings', null],
    ['progress', 'Progress and Pooling', 'Reviewing'],
    ['results', 'Results and Rankings', null],
    ...(judgingOn ? [['judging', 'Progress and Pooling', 'Judging'], ['judging-results', 'Results and Rankings', null]] : []),
    ['data', 'Exports', 'Data'],
    ['activity', 'Activity', null],
  ]
  const NAV = siteView ? SITE_NAV : HOST_NAV
  const PAGE_INTRO = {
    films: ['Films', 'Import adds or updates films from the spreadsheet.'],
    parties: ['Watch parties', 'Create watch parties and choose who runs each. Each has its own people, films handed out, finalists and results.'],
    people: siteView ? ['People', 'Invite people, set roles, and manage sign-in links.']
      : ['People', `Add the people who take part in ${place.name} and choose what each does. They sign in with a one-time link emailed to them.`],
    settings: siteView ? ['Settings', 'Choices that apply to the whole site.'] : ['Settings', `Choices for ${place.name}.`],
    progress: ['Reviewing: Progress and Pooling', 'Hand the films out, see who still owes reviews, and choose the finalists.'],
    results: ['Reviewing: Results and Rankings', "The films ranked by the reviewers' average, and every reviewing score and comment, as tables you can search, sort and download."],
    judging: ['Judging: Progress and Pooling', 'Get the finalists to the judges and see how far they have got.'],
    'judging-results': ['Judging: Results and Rankings', "The finalists ranked by the judges' average, and every judge's scores and comments."],
    activity: siteView ? ['Activity', 'Who did what, and when: sign-ins and every privileged action on the whole site.'] : ['Activity', `Who did what in ${place.name}, and when.`],
    data: siteView ? ['Exports and safety', "Downloads, backups, and the actions that can't be undone."]
      : ['Exports', `Downloads for ${place.name}, and the actions that can't be undone.`],
  }

  return (
    <div className="admin-shell">
      <nav className="admin-nav" aria-label="Admin pages">
        {NAV.map(([id, label, group]) => (
          <Fragment key={id}>
            {group && <div className="admin-nav-group">{group}</div>}
            <a href={link(`#/admin${id === 'overview' ? '' : '/' + id}`)} className={tab === id ? 'on' : ''} aria-current={tab === id ? 'page' : undefined}>{label}</a>
          </Fragment>
        ))}
      </nav>

      <div className="admin-main">
        {PAGE_INTRO[tab] && (
          <>
            <h2 className="admin-title">{PAGE_INTRO[tab][0]}</h2>
            <p className="admin-sub">{PAGE_INTRO[tab][1]}</p>
          </>
        )}

        {/* ── Overview ── */}
        {tab === 'overview' && judgingOn !== null && <OverviewTab key={String(judgingOn)} apiJson={apiJson} judgingOn={judgingOn} />}

        {/* ── Reviews ── */}
        {tab === 'progress' && <><ReviewsTab apiJson={apiJson} onDataChanged={onDataChanged} />{judgingOn && <FinalistsChooser apiJson={apiJson} onDataChanged={onDataChanged} />}</>}

        {/* ── Judging ── */}
        {tab === 'judging' && <JudgingProgress apiJson={apiJson} />}
        {tab === 'judging-results' && <JudgingResultsTab apiJson={apiJson} />}

        {/* ── Settings ── */}
        {tab === 'activity' && <ActivityTab apiJson={apiJson} />}
        {tab === 'settings' && <SettingsTab apiJson={apiJson} onChanged={(st) => setJudgingOn(!!st.judging_enabled)} />}
        {tab === 'parties' && siteView && <WatchPartiesTab apiJson={apiJson} />}
        {tab === 'people' && !siteView && <PartyPeople key={String(judgingOn)} apiJson={apiJson} meId={meId} judgingOn={judgingOn !== false} />}

        {/* ── Results: the films and every rating as tables ── */}
        {tab === 'results' && <ResultsTab apiJson={apiJson} />}

        {/* ── Films: count, background job, import ── */}
        {tab === 'films' && siteView && (() => {
          const running = jobStatus?.state === 'running'
          return (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginBottom: 14 }}>
              <div style={{ fontSize: 14 }}>
                Films in the database: <strong>{jobStatus ? jobStatus.film_count : '…'}</strong>
              </div>
              {jobStatus && jobStatus.film_count > 0 && (
                <div style={{ fontSize: 14, display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                  <span>Film running times known: <strong>{jobStatus.lengths_known}</strong> of {jobStatus.film_count}</span>
                  {jobStatus.lengths_known < jobStatus.film_count && (
                    <button onClick={startLengthLookup} disabled={running} title="Asks archive.org for the running time of every film that has none">Look up the missing ones</button>
                  )}
                  <span style={{ fontSize: 12, color: 'var(--muted-2)' }}>Used for the "time left" figure reviewers and judges see (see Settings).</span>
                </div>
              )}
              {jobStatus && jobStatus.film_count > 0 && <FilmCheck apiJson={apiJson} jobStatus={jobStatus} onStart={loadJobStatus} />}
              {jobStatus && jobStatus.state !== 'idle' && (
                <div role="status" style={{ fontSize: 13, color: jobStatus.state === 'error' ? 'var(--danger)' : running ? 'var(--muted)' : 'var(--ok)' }}>
                  {running && <progress style={{ width: 320, display: 'block', marginBottom: 6 }} {...(jobStatus.total ? { value: jobStatus.done, max: jobStatus.total } : {})} aria-label="Background job progress" />}
                  {describeJob(jobStatus)}
                </div>
              )}
            </div>
          )
        })()}

        {/* ── Import from spreadsheet ── */}
        {tab === 'films' && siteView && (() => {
          const running = jobStatus?.state === 'running'
          const headers = impPreview?.headers || []
          const colLabel = (i) => `${i + 1}. ${(headers[i] || '(no header)').slice(0, 60)}`
          const setCol = (key) => (e) => setImpMap({ ...impMap, [key]: e.target.value === '' ? null : Number(e.target.value) })
          const sum = impPlan?.summary
          const needChoice = sum && sum.existing > 0 && !impOnExisting
          const canImport = !!sum && sum.new + sum.existing > 0 && !needChoice && !impBusy && !running
          const select = (key, optional) => (
            <select value={impMap[key] ?? ''} onChange={setCol(key)}>
              <option value="">{optional ? '— none —' : '— choose a column —'}</option>
              {headers.map((_, i) => <option key={i} value={i}>{colLabel(i)}</option>)}
            </select>
          )
          return (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14, maxWidth: 760 }}>
              <p style={{ margin: 0, fontSize: 13, color: 'var(--muted-2)' }}>
                Add films from a spreadsheet exported as <strong>CSV</strong>.
                Only rows with an <strong>archive.org</strong> link are imported; other rows (YouTube links, free text, blanks) are skipped. If you map the <strong>Eligible</strong> column, rows that say <em>yes</em> or are <em>blank</em> are imported; <em>no</em> rows are skipped, and so are rows whose answer is neither (for example "maybe"), which are listed so you can look at them.
              </p>

              {running && <div role="status" style={{ fontSize: 13, color: 'var(--muted)' }}>{describeJob(jobStatus)}</div>}

              <div>
                <input type="file" accept=".csv,text/csv" onChange={handleImportFile} disabled={impBusy} />
                {impFile && <span style={{ marginLeft: 8, fontSize: 13 }}>{impFile} — {impPreview.row_count} rows</span>}
              </div>
              {impMsg && <div style={{ fontSize: 13, color: impMsg.startsWith('Error') ? 'var(--danger)' : 'var(--ok)' }}>{impMsg}</div>}

              {impPreview && (
                <>
                  <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 12 }}>
                    <div style={{ fontWeight: 600, marginBottom: 8 }}>Which column is which?</div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', gap: '8px 12px', alignItems: 'center', fontSize: 14 }}>
                      {IMPORT_FIELDS.map(([key, label, required]) => (
                        <Fragment key={key}>
                          <label>{label}{required && <span style={{ color: 'var(--danger)' }}> *</span>}</label>{select(key, !required)}
                        </Fragment>
                      ))}
                    </div>
                  </div>

                  <div style={{ overflowX: 'auto' }}>
                    <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 4 }}>First rows of your file:</div>
                    <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 12 }}>
                      <thead><tr>{headers.map((h, i) => <th key={i}>{colLabel(i)}</th>)}</tr></thead>
                      <tbody>
                        {impPreview.sample_rows.map((r, ri) => (
                          <tr key={ri}>{r.map((c, ci) => (
                            <td key={ci} style={{ maxWidth: 180, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c}</td>
                          ))}</tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {sum && (
                    <div style={{ border: '1px solid var(--info-border)', background: 'var(--info-bg)', borderRadius: 8, padding: 12, fontSize: 14 }}>
                      <div>
                        Of <strong>{sum.rows}</strong> rows: <strong>{sum.new}</strong> new film{sum.new === 1 ? '' : 's'}
                        {sum.existing > 0 && <>, <strong>{sum.existing}</strong> already in the database</>}
                        , <strong>{sum.skipped}</strong> skipped{sum.ineligible > 0 && <> (<strong>{sum.ineligible}</strong> not eligible)</>}.
                      </div>
                      {impPlan.samples.length > 0 && (
                        <ul style={{ margin: '8px 0 0', paddingLeft: 18, fontSize: 13 }}>
                          {impPlan.samples.map(f => (
                            <li key={f.row}>
                              <strong>{f.title || <em>(title will be looked up)</em>}</strong>{f.creator && <> by {f.creator}</>} — {f.identifier}
                              {f.exists && <span style={{ color: 'var(--warn)' }}> (already in the database)</span>}
                            </li>
                          ))}
                        </ul>
                      )}

                      {sum.ineligible_in_database > 0 && (
                        <div style={{ marginTop: 8, padding: '8px 10px', border: '1px solid var(--warn-border)', background: 'var(--warn-bg)', borderRadius: 6, fontSize: 13 }}>
                          {sum.ineligible_in_database} film{sum.ineligible_in_database === 1 ? ' is' : 's are'} already in the database but now marked not eligible in this
                          spreadsheet. An import never removes films, so {sum.ineligible_in_database === 1 ? 'it stays' : 'they stay'} in the database
                          (delete the film database and re-import if they must go).
                        </div>
                      )}

                      {impPlan.skipped.length > 0 && (
                        <details style={{ marginTop: 8, fontSize: 13 }}>
                          <summary>{sum.skipped} skipped row{sum.skipped === 1 ? '' : 's'}</summary>
                          <ul style={{ margin: '6px 0 0', paddingLeft: 18 }}>
                            {impPlan.skipped.map(r => <li key={r.row}>Row {r.row}: {r.reason}</li>)}
                            {sum.skipped > impPlan.skipped.length && <li>…and {sum.skipped - impPlan.skipped.length} more</li>}
                          </ul>
                        </details>
                      )}

                      {sum.existing > 0 && (
                        <fieldset style={{ marginTop: 10, border: '1px solid var(--warn-border)', background: 'var(--warn-bg)', borderRadius: 6 }}>
                          <legend style={{ fontSize: 13 }}>{sum.existing} film{sum.existing === 1 ? ' is' : 's are'} already in the database — what should happen to {sum.existing === 1 ? 'it' : 'them'}?</legend>
                          <label style={{ display: 'block', fontSize: 13 }}>
                            <input type="radio" name="on-existing" checked={impOnExisting === 'skip'} onChange={() => setImpOnExisting('skip')} />
                            {' '}Skip them (keep what is stored)
                          </label>
                          <label style={{ display: 'block', fontSize: 13 }}>
                            <input type="radio" name="on-existing" checked={impOnExisting === 'update'} onChange={() => setImpOnExisting('update')} />
                            {' '}Update them from the spreadsheet (blank cells never erase stored data)
                          </label>
                        </fieldset>
                      )}

                      <label style={{ display: 'block', marginTop: 10, fontSize: 13 }}>
                        <input type="checkbox" checked={impLookup} onChange={e => setImpLookup(e.target.checked)} />
                        {' '}Look up missing titles on archive.org (runs in the background; otherwise the identifier is used as the title)
                      </label>

                      <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
                        <button className="btn-primary" onClick={runImport} disabled={!canImport}>
                          {impBusy ? 'Importing…' : `Import ${sum.new + (impOnExisting === 'update' ? sum.existing : 0)} film${sum.new + (impOnExisting === 'update' ? sum.existing : 0) === 1 ? '' : 's'}`}
                        </button>
                        <button onClick={() => { resetImport(); setImpMsg('') }} disabled={impBusy}>Cancel</button>
                      </div>
                      {needChoice && <div style={{ fontSize: 12, color: 'var(--warn)', marginTop: 6 }}>Choose what to do with the existing films to continue.</div>}
                    </div>
                  )}
                </>
              )}

              {impResult && (
                <div role="status" style={{ border: '1px solid var(--ok-border)', background: 'var(--ok-bg)', borderRadius: 8, padding: 12, fontSize: 14 }}>
                  Imported from <strong>{impResult.file}</strong>: {impResult.result.added} added
                  {impResult.result.updated > 0 && `, ${impResult.result.updated} updated`}
                  {impResult.result.skipped_existing > 0 && `, ${impResult.result.skipped_existing} existing left as they were`}
                  {`, ${impResult.result.skipped_invalid} skipped (no archive.org link).`}
                  {impResult.result.title_lookup_started && ' Looking up titles in the background — progress shows above and under Actions.'}
                </div>
              )}
            </div>
          )
        })()}

        {/* ── Users ── */}
        {tab === 'people' && siteView && (
          <div>
            {emailInfo && (
              <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', fontSize: 13, marginBottom: 10 }}>
                <span style={{ color: emailInfo.configured ? 'var(--ok)' : 'var(--warn)' }}>
                  {emailInfo.configured
                    ? `Email is set up${emailInfo.from ? ` (sends from ${emailInfo.from})` : ' (development: messages are printed in the server log)'}.`
                    : `Email is not set up: ${emailInfo.missing.join('; ')} must be set on the server.`}
                </span>
                {emailInfo.configured && <button style={{ fontSize: 12 }} onClick={sendTestEmail} disabled={emailBusy === 'test'}>{emailBusy === 'test' ? 'Sending…' : 'Send a test email to me'}</button>}
              </div>
            )}
            <form onSubmit={sendInvite} style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 12, marginBottom: 14, maxWidth: 640 }}>
              <div style={{ fontWeight: 600, marginBottom: 6 }}>Add a person</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' }}>
                <input
                  type="email" required placeholder="email address" value={invEmail}
                  onChange={(e) => setInvEmail(e.target.value)} style={{ width: 240 }} aria-label="Email address to invite"
                />
                {['admin', 'reviewer', 'judge'].map((r) => (
                  <label key={r} style={{ fontSize: 13 }}>
                    <input type="checkbox" checked={invRoles[r]} onChange={(e) => setInvRoles({ ...invRoles, [r]: e.target.checked })} /> {r[0].toUpperCase() + r.slice(1)}
                  </label>
                ))}
                <button className="btn-primary" type="submit" disabled={invBusy || !invEmail.trim()}>{invBusy ? 'Adding…' : 'Add person'}</button>
              </div>
              <div role="radiogroup" aria-label="After adding" style={{ marginTop: 8, fontSize: 13 }}>
                <div style={{ fontWeight: 600, marginBottom: 2 }}>After adding</div>
                <label style={{ display: 'block', margin: '3px 0' }}>
                  <input type="radio" name="after-adding" checked={invMode === 'none'} onChange={() => setInvMode('none')} />{' '}
                  <strong>Just add the account.</strong> Send nothing now.
                  <div style={{ fontSize: 12, color: 'var(--muted-2)', marginLeft: 22 }}>Nobody is emailed just because they were added. Reviewers are emailed their films from Progress and Pooling (Reviewing) once the films are handed out, and judges from Progress and Pooling (Judging).</div>
                </label>
                <label style={{ display: 'block', margin: '3px 0' }} title={emailInfo?.configured ? undefined : 'Email is not set up (see above)'}>
                  <input type="radio" name="after-adding" checked={invMode === 'email'} disabled={!emailInfo?.configured} onChange={() => setInvMode('email')} />{' '}
                  Email them a sign-in link now
                  <span style={{ color: 'var(--muted-2)' }}> ({(invLinkType || siteSet?.site_email_link_type || 'one_time') === 'reusable' && !invRoles.admin ? 'reusable' : 'works once'}, {invLinkDays || siteSet?.site_email_link_days || emailInfo?.link_days || 7} days)</span>
                  {invMode === 'email' && (
                    <span style={{ marginLeft: 8 }}>
                      <select value={invLinkType} onChange={(e) => setInvLinkType(e.target.value)} aria-label="Link type" disabled={invRoles.admin}>
                        <option value="">as in Settings</option><option value="one_time">one-time</option><option value="reusable">reusable</option>
                      </select>{' '}
                      <select value={invLinkDays} onChange={(e) => setInvLinkDays(e.target.value)} aria-label="Link life in days">
                        <option value="">as in Settings</option>{[1, 2, 3, 4, 5, 6, 7].map((n) => <option key={n} value={n}>{n} day{n === 1 ? '' : 's'}</option>)}
                      </select>
                      {invRoles.admin && <span style={{ fontSize: 12, color: 'var(--muted-2)' }}> administrators always get one-time links</span>}
                    </span>
                  )}
                </label>
                <label style={{ display: 'block', margin: '3px 0' }}>
                  <input type="radio" name="after-adding" checked={invMode === 'link'} onChange={() => setInvMode('link')} />{' '}
                  Show me a link to copy and pass on
                  {invMode === 'link' && <span style={{ color: 'var(--muted-2)' }}> (valid until{' '}
                    <input type="date" required value={invExpiry} min={dateInDays(1)} onChange={(e) => setInvExpiry(e.target.value)} />)</span>}
                </label>
              </div>
            </form>

            {newLink && (
              <div role="status" style={{ border: '1px solid var(--ok-border)', background: 'var(--ok-bg)', borderRadius: 8, padding: 12, marginBottom: 14, maxWidth: 760 }}>
                <div style={{ fontSize: 13, marginBottom: 6 }}>
                  Sign-in link for <strong>{newLink.email}</strong> (valid until {new Date(newLink.expires_at).toLocaleDateString()}).
                  <strong> Copy it now — it can't be shown again.</strong> If it is lost, create a new link.
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <input readOnly value={newLink.url} onFocus={(e) => e.target.select()} style={{ flex: 1, fontFamily: 'monospace', fontSize: 12 }} aria-label="Sign-in link" />
                  <button type="button" onClick={copyLink}>{copied ? 'Copied' : 'Copy'}</button>
                  <button type="button" onClick={() => setNewLink(null)}>Done</button>
                </div>
              </div>
            )}

            {actionMsg && <div style={{ marginBottom: 8, color: actionMsg.startsWith('Error') ? 'var(--danger)' : 'var(--ok)', fontSize: 13 }}>{actionMsg}</div>}
            {usersError && <div style={{ color: 'var(--danger)', marginBottom: 8 }}>{usersError}</div>}
            <button onClick={() => { setActionMsg(''); loadUsers() }} disabled={usersLoading} style={{ marginBottom: 10, fontSize: 12 }}>
              {usersLoading ? 'Loading…' : '↻ Update'}
            </button>{' '}
            <button onClick={() => setShowRemoved(!showRemoved)} aria-pressed={showRemoved} style={{ marginBottom: 10, fontSize: 12 }}>{showRemoved ? '← Back to the people' : 'Show removed people'}</button>
            {showRemoved && users && (
              <div style={{ marginBottom: 14 }}>
                <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 6 }}>
                  People who were removed but kept because they hold or rated films: their ratings are still in the results. They can't sign in and are never emailed.
                  To bring one back, add their email address again above.
                </div>
                {users.length === 0 ? <p style={{ color: 'var(--muted)' }}>Nobody has been removed.</p> : (
                  <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
                    <thead><tr><th>email</th><th>removed</th></tr></thead>
                    <tbody>{users.map((u) => <tr key={u.id}><td style={{ wordBreak: 'break-all' }}>{u.email}</td><td>{new Date(u.archived_at).toLocaleDateString()}</td></tr>)}</tbody>
                  </table>
                )}
              </div>
            )}
            {users && !showRemoved && (() => {
              const FILTERS = [
                ['all', 'All', () => true],
                ['reviewer', 'Reviewers', (u) => u.is_reviewer],
                ['judge', 'Judges', (u) => u.is_judge],
                ['admin', 'Admins', (u) => u.is_admin],
                ['none', 'No role', (u) => u.roles.length === 0 && !(u.watch_parties > 0)],
                ['parties', 'Only in watch parties', (u) => u.roles.length === 0 && u.watch_parties > 0],
              ]
              const active = FILTERS.find(([k]) => k === userFilter) || FILTERS[0]
              const shown = users.filter(active[2])
              return (
              <div style={{ overflowX: 'auto' }}>
                <div role="group" aria-label="Filter people by role" style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
                  {FILTERS.map(([k, label, fn]) => (
                    <button key={k} onClick={() => setUserFilter(k)} aria-pressed={userFilter === k}
                      style={{ fontSize: 12, borderRadius: 12, background: userFilter === k ? 'var(--selected-bg)' : '', fontWeight: userFilter === k ? 600 : 400, color: k === 'none' && users.some((u) => u.roles.length === 0 && !(u.watch_parties > 0)) ? 'var(--warn)' : '' }}>
                      {label} {users.filter(fn).length}
                    </button>
                  ))}
                </div>
                <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
                  <thead>
                    <tr>
                      <th>id</th>
                      <th>email</th>
                      <th>roles</th>
                      <th>sign-in link</th>
                      <th>emails</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map(u => (
                      <tr key={u.id}>
                        <td>{u.id}</td>
                        <td style={{ wordBreak: 'break-all' }}>{u.email}</td>
                        <td style={{ whiteSpace: 'nowrap' }}>
                          {[['admin', 'is_admin', 'Admin'], ['reviewer', 'is_reviewer', 'Reviewer'], ['judge', 'is_judge', 'Judge']].map(([role, col, label]) => {
                            const own = role === 'admin' && u.id === meId && !!u[col]
                            return (
                              <label key={role} style={{ marginRight: 12 }} title={own ? "You can't remove your own admin role" : undefined}>
                                <input
                                  type="checkbox"
                                  checked={!!u[col]}
                                  disabled={own}
                                  onChange={(e) => setRole(u, role, e.target.checked)}
                                  aria-label={`${label} role for ${u.email}`}
                                /> {label}
                              </label>
                            )
                          })}
                        </td>
                        <td>
                          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: openUser === u.id ? 4 : 0 }}>
                            <span style={{ color: u.link?.state === 'active' ? 'var(--ok)' : 'var(--warn)' }}>{describeLink(u.link)}</span>
                            <button style={{ fontSize: 12 }} onClick={() => setOpenUser(openUser === u.id ? null : u.id)} aria-expanded={openUser === u.id}>{openUser === u.id ? 'Close' : 'Manage'}</button>
                            <button style={{ fontSize: 12 }} onClick={() => emailLink(u, null)} disabled={!emailInfo?.configured || emailBusy === u.id}
                              title={emailInfo?.configured ? 'Email this person a new sign-in link, as the Settings say (their existing link and logins are not affected)' : 'Email is not set up'}>
                              {emailBusy === u.id ? 'Sending…' : 'Email link'}
                            </button>
                          </div>
                          {u.email_link && <div style={{ fontSize: 12, color: 'var(--muted)', marginBottom: openUser === u.id ? 4 : 0 }}>{describeEmailLink(u.email_link)}</div>}
                          {openUser === u.id && <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginBottom: 6 }}>
                            <span style={{ fontSize: 12 }}>Email a link that is</span>
                            <select value={emailChoice[u.id]?.type || ''} disabled={u.is_admin} aria-label={`Link type for ${u.email}`}
                              onChange={(e) => setEmailChoice({ ...emailChoice, [u.id]: { ...emailChoice[u.id], type: e.target.value } })}>
                              <option value="">as in Settings</option><option value="one_time">one-time</option><option value="reusable">reusable</option>
                            </select>
                            <select value={emailChoice[u.id]?.days || ''} aria-label={`Link life for ${u.email}`}
                              onChange={(e) => setEmailChoice({ ...emailChoice, [u.id]: { ...emailChoice[u.id], days: e.target.value } })}>
                              <option value="">as in Settings</option>{[1, 2, 3, 4, 5, 6, 7].map((n) => <option key={n} value={n}>{n} day{n === 1 ? '' : 's'}</option>)}
                            </select>
                            <button style={{ fontSize: 12 }} disabled={!emailInfo?.configured || emailBusy === u.id} onClick={() => emailLink(u, emailChoice[u.id] || {})}>Email it</button>
                            {u.is_admin && <span style={{ fontSize: 12, color: 'var(--muted-2)' }}>administrators always get one-time links</span>}
                          </div>}
                          {openUser === u.id && <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                            <input
                              type="date" value={expiryFor(u)} min={dateInDays(1)}
                              onChange={(e) => setRowExpiry({ ...rowExpiry, [u.id]: e.target.value })}
                              aria-label={`Expiry date for ${u.email}`}
                            />
                            <button style={{ fontSize: 12 }} onClick={() => issueLink(u)}>New link</button>
                            {u.link && <button style={{ fontSize: 12 }} onClick={() => changeExpiry(u)}>Set expiry</button>}
                            {u.link && <button style={{ fontSize: 12, color: 'var(--danger)' }} onClick={() => cancelLink(u)}>Cancel link</button>}
                            {u.id !== meId && <button style={{ fontSize: 12, color: 'var(--danger)' }} onClick={() => removePerson(u)} title="Sign them out, end their links and roles, and remove them from every list">Remove person…</button>}
                          </div>}
                        </td>
                        <td style={{ fontSize: 12 }}>
                          {(u.emails || []).length === 0 ? <span style={{ color: 'var(--muted)' }}>Nothing sent</span> : u.emails.map((e) => (
                            <div key={e.kind} style={{ marginBottom: 2 }}>
                              {NOTIFICATION_LABEL[e.kind] || e.kind}:{' '}
                              {e.status === 'sent' && <span style={{ color: 'var(--ok)' }}>sent {new Date(e.sent_at).toLocaleDateString()}</span>}
                              {e.status === 'waiting' && <span style={{ color: 'var(--muted)' }}>sending…</span>}
                              {e.status === 'failed' && <>
                                <span style={{ color: 'var(--danger)' }} title={e.error || ''}>failed</span>{' '}
                                <button style={{ fontSize: 11 }} onClick={() => retryNotification(u, e.kind)} title={e.error || 'Try again'}>Retry</button>
                              </>}
                            </div>
                          ))}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {shown.length === 0 && <p style={{ color: 'var(--muted)' }}>Nobody matches this filter.</p>}
                <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 6 }}>
                  {shown.length} of {users.length} user{users.length !== 1 ? 's' : ''}. A new or cancelled link also logs that person out everywhere.
                </div>
              </div>
              )
            })()}
          </div>
        )}

        {/* ── Exports and safety ── */}
        {tab === 'data' && (
          <div style={{ marginBottom: 18 }}>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>Exports</div>
            <div style={{ display: 'flex', gap: 18, flexWrap: 'wrap', fontSize: 14 }}>
              <a href={api('/api/admin/ratings.csv')}>⬇ ratings.csv (every rating)</a>
              <a href={api('/api/admin/rankings.csv')}>⬇ rankings.csv (films by the reviewers' average)</a>
              {judgingOn && <a href={api('/api/admin/judges-pool/results.csv')}>⬇ judges_results.csv (the finalists by the judges' average; once the finalists are set)</a>}
            </div>
          </div>
        )}

        {/* ── Backup / Restore ── */}
        {tab === 'data' && siteView && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>

            {/* Download */}
            <div>
              <div style={{ fontWeight: 600, marginBottom: 6 }}>Download backup</div>
              <p style={{ margin: '0 0 8px', fontSize: 13, color: 'var(--muted-2)' }}>
                Exports all tables (users, films, assignments, ratings, etc.) as a single
                versioned JSON file. The filename includes the UTC timestamp.
              </p>
              <button onClick={downloadBackup}>⬇ Download backup</button>
              {backupStatus && (
                <div style={{ marginTop: 8, fontSize: 13, color: backupStatus.startsWith('Error') ? 'var(--danger)' : 'var(--ok)' }}>
                  {backupStatus}
                </div>
              )}
            </div>

            <hr style={{ border: 0, borderTop: '1px solid var(--border-soft)' }} />

            {/* Emailed backups (each admin's own) */}
            <BackupEmailCard apiJson={apiJson} />

            <hr style={{ border: 0, borderTop: '1px solid var(--border-soft)' }} />

            {/* Restore */}
            <div>
              <div style={{ fontWeight: 600, marginBottom: 6 }}>Restore from backup</div>
              <p style={{ margin: '0 0 8px', fontSize: 13, color: 'var(--muted-2)' }}>
                Select a <code>.json</code> backup file. You'll be asked to confirm before
                any data is overwritten.
              </p>
              <input type="file" accept=".json,application/json" onChange={handleRestoreFile} />

              {restorePending && (
                <div style={{ marginTop: 12, padding: 12, border: '1px solid var(--warn-strong-border)', borderRadius: 8, background: 'var(--warn-bg)' }}>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>⚠ Confirm restore</div>
                  <div style={{ fontSize: 13, marginBottom: 8 }}>
                    <div>Exported: <strong>{restorePending.exported_at}</strong></div>
                    <div>Schema version: <strong>{restorePending.schema_version}</strong></div>
                    <div style={{ marginTop: 4 }}>
                      Tables:{' '}
                      {Object.entries(restorePending.tables || {}).map(([t, rows]) => (
                        <span key={t} style={{ marginRight: 8 }}>{t} ({rows.length})</span>
                      ))}
                    </div>
                  </div>
                  <p style={{ fontSize: 13, color: 'var(--danger)', margin: '0 0 10px' }}>
                    This will <strong>permanently replace</strong> all existing rows in every
                    table included in the backup. This cannot be undone.
                  </p>
                  <p style={{ fontSize: 13, margin: '0 0 8px' }}>
                    Everyone except you will be <strong>signed out</strong> and their sign-in links stop working. Anything saved after
                    this backup was made is lost. When it is done you get a report of who lost what.
                  </p>
                  <label style={{ display: 'block', fontSize: 13, margin: '4px 0 10px' }} title={emailInfo?.configured ? undefined : 'Email is not set up (see the People page)'}>
                    <input type="checkbox" checked={restoreEmail ?? !!emailInfo?.configured} disabled={!emailInfo?.configured} onChange={(e) => setRestoreEmail(e.target.checked)} />{' '}
                    <strong>Email everyone who has a role</strong> a fresh sign-in link and what they need to redo
                    <div style={{ fontSize: 12, color: 'var(--muted-2)', marginLeft: 22 }}>
                      Each person gets their own email with their own one-time link, listing only their own ratings that were lost or went back.
                      Unticked, nothing is sent and you can pass on the message in the report yourself.
                    </div>
                  </label>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button
                      onClick={confirmRestore}
                      disabled={restoring}
                      style={{ background: 'var(--danger-solid)', color: 'var(--on-accent)', border: 'none', padding: '6px 14px', borderRadius: 4, cursor: 'pointer' }}
                    >
                      {restoring ? 'Restoring…' : 'Yes, restore now'}
                    </button>
                    <button onClick={() => { setRestorePending(null); setRestoreStatus('') }}>
                      Cancel
                    </button>
                  </div>
                </div>
              )}

              {restoreStatus && (
                <div style={{ marginTop: 8, fontSize: 13, color: restoreStatus.startsWith('Error') ? 'var(--danger)' : 'var(--ok)' }}>
                  {restoreStatus}
                </div>
              )}
              {restoreResult && <RestoreReport apiJson={apiJson} result={restoreResult} />}
            </div>

          </div>
        )}

        {/* ── DB Browser ── */}
        {tab === 'data' && siteView && (
          <details style={{ margin: '0 0 18px' }}>
            <summary style={{ cursor: 'pointer', fontWeight: 600, marginBottom: 8 }}>Browse the database</summary>
          <div>
            {dbError && <div style={{ color: 'var(--danger)', marginBottom: 8 }}>{dbError}</div>}

            {/* Table list */}
            {tables && (
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 12 }}>
                {Object.entries(tables).map(([t, count]) => (
                  <button
                    key={t}
                    onClick={() => { setSelTable(t); setOrderBy(''); setLimit('100'); loadRows(t, { orderBy: '', limit: '100' }) }}
                    style={{ fontWeight: selTable === t ? 700 : 400, background: selTable === t ? 'var(--selected-bg)' : '' }}
                  >
                    {t} <span style={{ fontSize: 12, color: 'var(--muted)' }}>({count})</span>
                  </button>
                ))}
                <button onClick={loadTables} style={{ marginLeft: 4, fontSize: 12 }}>↻ Refresh</button>
              </div>
            )}

            {/* Filter bar */}
            {selTable && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10, alignItems: 'center' }}>
                <input
                  placeholder="ORDER BY column [ASC|DESC]"
                  value={orderBy}
                  onChange={e => setOrderBy(e.target.value)}
                  style={{ width: 220, fontFamily: 'monospace', fontSize: 13 }}
                />
                <input
                  placeholder="LIMIT"
                  value={limit}
                  onChange={e => setLimit(e.target.value)}
                  style={{ width: 70, fontFamily: 'monospace', fontSize: 13 }}
                />
                <button onClick={() => loadRows()} disabled={dbLoading}>
                  {dbLoading ? 'Loading…' : 'Run'}
                </button>
              </div>
            )}

            {/* Results table */}
            {rows && (
              rows.length === 0
                ? <p style={{ color: 'var(--muted)' }}>(no rows)</p>
                : (
                  <div style={{ overflowX: 'auto' }}>
                    <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
                      <thead>
                        <tr>{cols.map(c => <th key={c} style={{ whiteSpace: 'nowrap' }}>{c}</th>)}</tr>
                      </thead>
                      <tbody>
                        {rows.map((row, i) => (
                          <tr key={i}>
                            {cols.map(c => (
                              <td key={c} style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxWidth: 400 }}>
                                {row[c] === null ? <span style={{ color: 'var(--faint)' }}>NULL</span> : String(row[c])}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 6 }}>{rows.length} row{rows.length !== 1 ? 's' : ''}</div>
                  </div>
                )
            )}

            {dbLoading && !rows && <p style={{ color: 'var(--muted)' }}>Loading…</p>}
          </div>
          </details>
        )}

        {tab === 'data' && (
          <div style={{ border: '1px solid var(--danger-border)', background: 'var(--danger-bg)', borderRadius: 10, padding: '12px 14px', marginTop: 18 }}>
            <div style={{ fontWeight: 600, color: 'var(--danger)', marginBottom: 2 }}>Danger zone</div>
            <div style={{ fontSize: 13, color: 'var(--muted-2)' }}>{siteView ? "These can't be undone. Download a backup first." : `These can't be undone, and they only touch ${place.name}. Download the exports first.`}</div>
            {siteView && <ResetAllControl apiJson={apiJson} onDataChanged={onDataChanged} />}
            {siteView && <DangerCard title="Empty the film database">
              <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 6 }}>Deletes all the films, and nothing else. People stay. It only works when nothing is handed out anywhere: use <em>Delete all assignments and ratings</em> above first.</div>
              {!emptyOpen ? (
                <button onClick={() => { setEmptyOpen(true); setEmptyMsg('') }} disabled={jobStatus?.state === 'running'} style={{ color: 'var(--danger)' }}>Empty film database…</button>
              ) : (
                <div style={{ border: '1px solid var(--danger-border)', background: 'var(--surface)', borderRadius: 8, padding: 12, maxWidth: 520 }}>
                  <p style={{ margin: '0 0 8px', fontSize: 13 }}>
                    This permanently deletes <strong>all films</strong>. User accounts are kept.
                    Raters will see "film database hasn't been set up" until you import again.
                  </p>
                  <label style={{ fontSize: 13 }}>Type <code>EMPTY</code> to confirm:{' '}
                    <input value={emptyConfirmText} onChange={e => setEmptyConfirmText(e.target.value)} style={{ width: 90 }} autoComplete="off" />
                  </label>
                  <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
                    <button onClick={emptyDatabase} disabled={emptyConfirmText !== 'EMPTY' || emptying || jobStatus?.state === 'running'} style={{ color: 'var(--danger)' }}>{emptying ? 'Emptying…' : 'Empty database'}</button>
                    <button onClick={() => { setEmptyOpen(false); setEmptyConfirmText('') }} disabled={emptying}>Cancel</button>
                  </div>
                </div>
              )}
              {emptyMsg && <div style={{ marginTop: 8, fontSize: 13, color: emptyMsg.startsWith('Error') ? 'var(--danger)' : 'var(--ok)' }}>{emptyMsg}</div>}
            </DangerCard>}
            <ResetDistributionControl apiJson={apiJson} onDataChanged={onDataChanged} scope={siteView ? ' (main contest only)' : ''} />
            {judgingOn && <ClearPoolControl apiJson={apiJson} onDataChanged={onDataChanged} />}
          </div>
        )}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// A person's own ranked films: one block per round they hold films in (Reviewing; Judges' pool), each
// ranked on its own and never mixed. Shown from "My ranked films" and after a judge's last film.
// A poster drawn from the title (a colour taken from the identifier), until real thumbnails are used.
function hueOf(text) {
  let h = 2166136261
  for (const ch of String(text || '')) h = Math.imul(h ^ ch.charCodeAt(0), 16777619)
  h ^= h >>> 13
  h = Math.imul(h, 0x5bd1e995)
  h ^= h >>> 15
  return (h >>> 0) % 360
}

// archive.org's own thumbnail for the item (a small landscape frame, 180 x 124). For an item with no thumbnail the
// service answers with a 160 x 110 "not found" picture, which is recognised by its size and replaced by the drawn card.
const NOT_FOUND_SIZE = [160, 110]

function Poster({ film, badge, mini, honorable }) {
  const [missing, setMissing] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const src = film.identifier ? `https://archive.org/services/img/${encodeURIComponent(film.identifier)}` : null
  const showImg = !!src && !missing
  return (
    <div className={`poster${mini ? ' mini' : ''}${showImg && loaded ? ' has-img' : ''}${honorable ? ' honorable' : ''}`} style={{ '--h': hueOf(film.identifier || film.title) }}>
      {showImg && (
        <img
          className="p-img" src={src} alt="" loading="lazy" referrerPolicy="no-referrer"
          onLoad={(e) => {
            const { naturalWidth: w, naturalHeight: h } = e.currentTarget
            if (w === NOT_FOUND_SIZE[0] && h === NOT_FOUND_SIZE[1]) setMissing(true); else setLoaded(true)
          }}
          onError={() => setMissing(true)}
        />
      )}
      {honorable ? <span className="flag-hm"><Star filled />Honorable mention</span> : null}
      {badge}
      <span className="p-title">{film.title}</span>
    </div>
  )
}

function ResultsScreen({ results, categories, onBack }) {
  const { link, api } = usePlace()
  const rounds = results.rounds || []
  const chip = { fontSize: 12, borderRadius: 999, padding: '1px 10px', background: 'var(--chip-assigned-bg)', color: 'var(--chip-assigned-fg)' }
  return (
    <div>
      <div className="page-head">
        <div>
          <h2>My ranked films</h2>
          <p>Your own scores and comments; nobody else can see them here. Each round is ranked on its own.</p>
        </div>
        <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
          {rounds.length > 1 && <a className="button" href={api('/api/me/results.csv')} style={{ textDecoration: 'none', color: 'var(--text)' }}>Download all rounds (CSV)</a>}
          {onBack && <button onClick={onBack}>Back to rating</button>}
        </div>
      </div>
      {rounds.length === 0 ? (
        <p>You haven't rated any films yet. <a href={link('#/')}>Start rating</a></p>
      ) : rounds.map((b) => (
        <div key={b.round} className="rank-card">
          <div className="rank-head" style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
            <h3 style={{ margin: 0 }}>{b.label}</h3>
            <span style={chip}>{b.rated} of {b.assigned} rated</span>
            {b.locked && <span style={chip} title="The finalists were chosen from the reviewing scores">locked: the finalists were chosen</span>}
            {b.films.length > 0 && <a href={api(`/api/me/results.csv?round=${b.round}`)} style={{ fontSize: 13, marginLeft: 'auto' }}>Download CSV</a>}
          </div>
          {b.films.length === 0 ? <p style={{ color: 'var(--muted)', margin: '6px 0 12px' }}>You haven't rated any of these films yet. <a href={link('#/')}>Start rating</a></p> : (
            <div>
              {b.films.map((f) => (
                <div key={f.identifier} className={`rank${f.rank <= 3 ? ' top' : ''}`}>
                  <div className="n">{f.rank}</div>
                  <Poster film={f} mini />
                  <div style={{ minWidth: 0 }}>
                    <h3><a href={f.archiveUrl} target="_blank" rel="noreferrer" style={{ color: 'inherit', textDecoration: 'none' }}>{f.title}</a></h3>
                    {f.creator && <div className="by">by {f.creator}</div>}
                    <div className="mine">
                      {categories.map((c) => <span key={c.key} style={{ '--cat': `var(--cat-${c.key}, var(--accent))` }}>{c.label} <b>{f.scores[c.key]}</b></span>)}
                    </div>
                    {f.comment ? <div style={{ marginTop: 6, fontSize: 13, color: 'var(--muted-2)', whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxWidth: 560 }}>{f.comment}</div> : null}
                  </div>
                  <div className="tot">{f.total}<a href={filmHref({ identifier: f.identifier, round: b.round }, link)}>{b.locked ? 'View' : 'Edit scores'}</a></div>
                </div>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Light / dark mode: a Moon (switch to dark) / Sun (switch to light) button. The choice is
// remembered in this browser; the first visit follows the device setting (see index.html).
// ---------------------------------------------------------------------------

// Signed-out page: ask for a new sign-in link by email. Shown only if the server can send mail.
// The server answers the same for every address (it never says whether one is registered).
function RequestLinkForm() {
  const [enabled, setEnabled] = useState(false)
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [bad, setBad] = useState(false)
  useEffect(() => {
    fetch('/api/auth/options', { credentials: 'include' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setEnabled(!!d?.email_link))
      .catch(() => setEnabled(false))
  }, [])
  if (!enabled) return null
  async function submit(e) {
    e.preventDefault()
    setBusy(true); setMsg(''); setBad(false)
    try {
      const res = await fetch('/api/auth/request-link', {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email }),
      })
      if (res.status === 429) { setBad(true); setMsg('Too many requests. Wait a few minutes and try again.') }
      else {
        const d = await res.json().catch(() => null)
        setBad(!res.ok)
        setMsg(d?.message || d?.error || 'Something went wrong. Try again.')
      }
    } catch {
      setBad(true); setMsg('Could not reach the server. Try again.')
    }
    setBusy(false)
  }
  return (
    <form onSubmit={submit} style={{ marginTop: 20 }}>
      <p style={{ margin: '0 0 8px' }}>Lost your link, or has it expired? Enter your email address and we'll send you a new one.</p>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' }}>
        <input type="email" required placeholder="email address" value={email} autoComplete="email"
          onChange={(e) => setEmail(e.target.value)} style={{ width: 260 }} aria-label="Your email address" />
        <button type="submit" className="btn-primary" disabled={busy || !email.trim()}>{busy ? 'Sending…' : 'Email me a link'}</button>
      </div>
      {msg ? <div role={bad ? 'alert' : 'status'} style={{ marginTop: 10, color: bad ? 'var(--danger)' : 'inherit' }}>{msg}</div> : null}
    </form>
  )
}

function currentTheme() {
  return document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light'
}

// The person's own corner of the top bar: their address, their roles in this place and Logout, in a small menu.
function AccountMenu({ email, roles, onLogout }) {
  const ref = useRef(null)
  useEffect(() => {
    const close = (e) => { if (ref.current && ref.current.open && !ref.current.contains(e.target)) ref.current.open = false }
    const esc = (e) => { if (e.key === 'Escape' && ref.current) ref.current.open = false }
    document.addEventListener('click', close)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('click', close); document.removeEventListener('keydown', esc) }
  }, [])
  return (
    <details className="account" ref={ref}>
      <summary aria-label={`Account menu for ${email}`}>
        <span className="avatar" aria-hidden="true">{(email || '?')[0].toUpperCase()}</span>
        <span className="caret" aria-hidden="true" />
      </summary>
      <div className="account-panel">
        <div className="account-email">{email}</div>
        <div className="roles" aria-label={`Your roles here: ${roles.length ? roles.join(', ') : 'none'}`}>
          {roles.length === 0 ? <span className="pill warn">no role yet</span> : roles.map((r) => <span key={r} className="pill">{r}</span>)}
        </div>
        <button onClick={onLogout}>Logout</button>
      </div>
    </details>
  )
}

// The star icon used for honorable mentions.
function Star({ filled }) {
  return (
    <svg className="star" width="1em" height="1em" viewBox="0 0 24 24" fill={filled ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 2.5l2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.3 6.1 20.6l1.3-6.6L2.5 9.4l6.6-.8z" />
    </svg>
  )
}

// The honorable-mention star next to Submit on the rating screen: each reviewer or judge may pick one film they hold, per
// round, as a special mention. It saves on its own (not with the scores) and never changes a score. `info` is the film
// payload's `honorable_mention`: { round, is_this, current, locked }. The explanation is its hover (and focus) text; after
// a change a short message says what happened, because a phone has no hover.
function HonorableStar({ film, info, closedParty, onChange }) {
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const timer = useRef(null)
  useEffect(() => { setMsg(null) }, [film.identifier, film.round])
  useEffect(() => () => clearTimeout(timer.current), [])
  if (!info) return null
  const blocked = closedParty || info.locked
  let tip
  if (closedParty) tip = "This watch party is closed, so honorable mentions can't be changed."
  else if (info.locked) tip = info.current ? `Reviewing is closed, so your honorable mention can't be changed. Yours is ${info.current.title}.` : "Reviewing is closed, so honorable mentions can't be chosen any more."
  else if (info.is_this) tip = 'This is your honorable mention. Click to remove it.'
  else if (info.current) tip = `Make this my honorable mention (replaces ${info.current.title})`
  else tip = 'Make this my honorable mention'
  function say(m) { setMsg(m); clearTimeout(timer.current); timer.current = setTimeout(() => setMsg(null), 8000) }
  async function press() {
    if (blocked || busy) return
    const previous = info.current
    setBusy(true)
    const res = await onChange(info.is_this ? 'remove' : 'choose', info.round)
    setBusy(false)
    if (!res.ok) say({ text: res.error || 'Could not save that', bad: true })
    else say({ text: info.is_this ? 'Honorable mention removed' : previous ? `Saved · moved from ${previous.title}` : 'Honorable mention saved' })
  }
  return (
    <>
      <span className="tip" data-tip={tip}>
        <button type="button" className={`hm-star${info.is_this ? ' chosen' : ''}`} aria-label={tip} aria-pressed={info.is_this}
          aria-disabled={blocked || undefined} onClick={press} disabled={busy}>
          <Star filled={info.is_this} />
        </button>
      </span>
      {msg ? <span role="status" className={`hm-msg${msg.bad ? ' bad' : ''}`}>{msg.text}</span> : null}
    </>
  )
}

// Shown when a destructive admin action was refused because the person signed in too long ago: offers to email a fresh
// one-time link (opening it signs them in again, and the action can then be repeated).
function ReauthBanner({ email, onClose }) {
  const [state, setState] = useState('idle')      // idle | sending | sent | error
  async function send() {
    setState('sending')
    try {
      const res = await fetch('/api/auth/request-link', { method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email }) })
      setState(res.ok ? 'sent' : 'error')
    } catch { setState('error') }
  }
  return (
    <div role="alert" className="banner" style={{ borderColor: 'var(--warn-strong-border)', background: 'var(--warn-bg)', marginTop: 14 }}>
      <span><b>This needs a recent sign-in.</b> For safety, powerful actions are only allowed within 15 minutes of signing in.
        {state === 'sent' ? ' A new sign-in link is on its way to your email: open it, then repeat the action.' : state === 'error' ? ' The email could not be sent. Try again in a minute.' : ''}</span>
      {state !== 'sent' ? <button onClick={send} disabled={state === 'sending'}>{state === 'sending' ? 'Sending…' : 'Email me a sign-in link'}</button> : null}
      <button onClick={onClose} style={{ marginLeft: 'auto' }}>Dismiss</button>
    </div>
  )
}

// The card the signed-out pages sit in.
function SignedOutShell({ children }) {
  return (
    <div className="signed-out">
      <div className="signed-out-card">
        <div className="signed-out-head">
          <h2 className="brand"><span className="dots" aria-hidden="true"><i /><i /><i /></span>IA Film Rater</h2>
          <ThemeToggle />
        </div>
        {children}
      </div>
    </div>
  )
}

function ThemeToggle() {
  const [theme, setTheme] = useState(currentTheme)
  function toggle() {
    const next = theme === 'dark' ? 'light' : 'dark'
    document.documentElement.setAttribute('data-theme', next)
    try { localStorage.setItem('theme', next) } catch { /* private mode: the choice just isn't remembered */ }
    setTheme(next)
  }
  const dark = theme === 'dark'
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={dark ? 'Switch to light mode' : 'Switch to dark mode'}
      title={dark ? 'Switch to light mode' : 'Switch to dark mode'}
      style={{ lineHeight: 0, padding: '7px 9px' }}
    >
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {dark
          ? <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></>
          : <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />}
      </svg>
    </button>
  )
}

// ---------------------------------------------------------------------------
// Which page a reviewer or judge is on. The page is in the URL fragment so every film has a
// real link (#/film/<identifier>) and the browser's back button works:
//   #/ (or nothing)  rate: the next film        #/films    the list of my films
//   #/film/<id>      one particular film         #/results  a judge's ranked list
//   #/film/<id>/judges  the judging copy of a pool film (a person who reviews and judges rates it once in each round)
//   #/admin[/page]   the admin pages (admins only): overview, films, people, settings, progress, results, judging, judging-results, data
// ---------------------------------------------------------------------------

const ADMIN_PAGES = ['overview', 'films', 'people', 'settings', 'progress', 'results', 'judging', 'judging-results', 'data', 'activity', 'parties']

// `#/p/<id>/...` is the same page in a watch party; without it the page is in the main contest. `party` is always a number;
// `explicit` says whether the address named a place.
function parseRoute() {
  const { party, rest: h } = splitHash(window.location.hash)
  const place = { party: party || MAIN, explicit: party !== null }
  if (h === 'admin' || h.startsWith('admin/')) {
    const page = h.slice(6)
    return { ...place, view: 'admin', page: ADMIN_PAGES.includes(page) ? page : 'overview' }
  }
  if (h === 'films') return { ...place, view: 'films' }
  if (h === 'results') return { ...place, view: 'results' }
  if (h.startsWith('film/') && h.length > 5) {
    let rest = h.slice(5)
    let round
    if (rest.endsWith('/judges')) { round = 'judges'; rest = rest.slice(0, -'/judges'.length) }
    try { return { ...place, view: 'film', id: decodeURIComponent(rest), round } } catch { /* fall through */ }
  }
  return { ...place, view: 'rate' }
}

// The address of one copy of a film: the reviewing copy is #/film/<id>, the judging copy #/film/<id>/judges
// (inside a watch party, with #/p/<id> in front: `link` adds it).
function filmHref(f, link = (h) => h) {
  return link(`#/film/${encodeURIComponent(f.identifier)}${f.round === 'judges' ? '/judges' : ''}`)
}

// What the list calls each assignment status.

// One progress bar per round. A round with no films isn't shown. The judges' round only
// starts once the reviewing round is over, so the two are never mixed into one bar.
function roundsOf(films) {
  const rated = (list) => list.filter((f) => f.status === 'rated').length
  const reviewing = films.filter((f) => f.round === 'reviewers')
  const judging = films.filter((f) => f.round === 'judges')
  const out = []
  if (reviewing.length) out.push({ label: 'Reviewing', done: rated(reviewing), total: reviewing.length })
  if (judging.length) out.push({ label: 'Judging', done: rated(judging), total: judging.length })
  return out
}

// "about 2 h 40 min left" (to the nearest 5 minutes) for the time to watch the films a person hasn't rated yet.
// Nothing at all when the admin switched it off or no length is known.
function timeLeftText(watchTime) {
  if (!watchTime || !watchTime.enabled || !(watchTime.seconds_left > 0)) return ''
  const minutes = Math.max(5, Math.round(watchTime.seconds_left / 300) * 5)
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  const span = h === 0 ? `${m} min` : m === 0 ? `${h} h` : `${h} h ${m} min`
  const unknown = watchTime.unknown_films > 0 ? ` + ${watchTime.unknown_films} film${watchTime.unknown_films === 1 ? '' : 's'} of unknown length` : ''
  return `about ${span} left${unknown}`
}

function RoundProgress({ rounds, named, watchTime }) {
  if (!rounds.length) return null
  const left = timeLeftText(watchTime)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, margin: '10px 0', maxWidth: left ? 640 : 520 }}>
      {rounds.map((r, i) => (
        <div key={r.label} style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <span style={{ fontSize: 14, color: 'var(--text-2)', whiteSpace: 'nowrap', minWidth: named ? 190 : 0 }}>
            {named ? `${r.label}: ` : ''}{r.done} of {r.total} rated
          </span>
          <progress value={r.done} max={r.total} style={{ flex: 1, minWidth: 80 }} aria-label={`${r.label} progress`} />
          {left && i === rounds.length - 1 && (
            <span style={{ fontSize: 14, color: 'var(--text-2)', whiteSpace: 'nowrap' }} title="The films you haven't rated yet, at their running times on archive.org">{left}</span>
          )}
        </div>
      ))}
    </div>
  )
}

function RoundChip({ judges }) {
  return (
    <span style={{ fontSize: 12, borderRadius: 10, padding: '1px 8px', background: judges ? 'var(--chip-seen-bg)' : 'var(--chip-assigned-bg)', color: judges ? 'var(--chip-seen-fg)' : 'var(--chip-assigned-fg)' }}>
      {judges ? 'Judging' : 'Reviewing'}
    </span>
  )
}

// Is this film (in this copy's round) the person's honorable mention?
function isPick(honorable, f) {
  return !!honorable && honorable[f.round]?.identifier === f.identifier
}

// The line at the top of My films: which film is your honorable mention (one per round), or how to pick one.
function HonorableNote({ honorable, films, bothRoles }) {
  const { link } = usePlace()
  const picks = ['reviewers', 'judges'].map((round) => ({ round, pick: honorable?.[round] }))
    .filter((x) => x.pick && films.some((f) => f.round === x.round))
  const holds = (round) => films.some((f) => f.round === round)
  if (picks.length === 0) {
    return (
      <div className="mynote empty">You have not picked an honorable mention yet. Open a film and press the star button next to Submit.</div>
    )
  }
  return (
    <div className="mynote">
      {picks.map(({ round, pick }) => (
        <span key={round} className="mynote-item">
          <Star filled />
          <span>{bothRoles ? `Your ${round === 'judges' ? 'judging' : 'reviewing'} honorable mention: ` : 'Your honorable mention: '}<b>{pick.title}</b></span>
          <a href={filmHref({ identifier: pick.identifier, round }, link)}>Change</a>
        </span>
      ))}
      {bothRoles && ['reviewers', 'judges'].filter((r) => holds(r) && !honorable?.[r]).map((r) => (
        <span key={r} className="mynote-item" style={{ color: 'var(--muted)' }}>No {r === 'judges' ? 'judging' : 'reviewing'} honorable mention yet</span>
      ))}
    </div>
  )
}

const FILM_FILTERS = [['all', 'All'], ['assigned', 'Not opened'], ['seen', 'Opened'], ['rated', 'Rated']]
const STATUS_WORDS = { assigned: 'Not opened', seen: 'Opened', rated: 'Rated' }

function MyFilmsScreen({ films, roles, watchTime, honorable }) {
  const { link } = usePlace()
  const bothRoles = (roles.includes('reviewer') || roles.includes('participant')) && roles.includes('judge')
  const [filter, setFilter] = useState('all')
  const count = (st) => films.filter((f) => f.status === st).length
  const shown = filter === 'all' ? films : films.filter((f) => f.status === filter)
  return (
    <div>
      <div className="page-head">
        <div>
          <h2>My films</h2>
          <p>
            {films.length} film{films.length === 1 ? '' : 's'}: {count('rated')} rated, {count('seen')} opened, {count('assigned')} not opened.
            {' '}Open any film to rate it, or to change a rating. <a href={link('#/')}>Rate the next film</a>
          </p>
        </div>
      </div>
      <RoundProgress rounds={roundsOf(films)} named={bothRoles} watchTime={watchTime} />
      {films.length > 0 && <HonorableNote honorable={honorable} films={films} bothRoles={bothRoles} />}
      {films.length === 0 ? <p style={{ color: 'var(--muted)' }}>No films have been assigned to you yet.</p> : (
        <>
          <div className="filters" role="group" aria-label="Show films">
            {FILM_FILTERS.map(([key, label]) => (
              <button key={key} type="button" aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>
            ))}
          </div>
          <div className="poster-grid">
            {shown.map((f) => (
              <a key={`${f.identifier}:${f.round}`} className={`tile${isPick(honorable, f) ? ' hm-tile' : ''}`} href={filmHref(f, link)}>
                <Poster film={f} honorable={isPick(honorable, f)} badge={f.status === 'rated' ? <em className="badge">Rated</em> : f.status === 'seen' ? <em className="badge open">Opened</em> : null} />
                <div className="cap">
                  {f.title}
                  <small>
                    {f.creator ? `by ${f.creator} · ` : ''}{STATUS_WORDS[f.status] || f.status}{f.locked ? ' · locked' : ''}
                    {isPick(honorable, f) ? <> · <span className="hm-text">Your honorable mention</span></> : null}
                  </small>
                  {bothRoles && <span style={{ display: 'inline-block', marginTop: 4 }}><RoundChip judges={f.round === 'judges'} /></span>}
                </div>
              </a>
            ))}
          </div>
          {shown.length === 0 && <p style={{ color: 'var(--muted)' }}>No films match. {filter === 'assigned' ? 'You have opened every film.' : ''}</p>}
          {bothRoles && <div style={{ fontSize: 13, color: 'var(--muted-2)', marginTop: 14 }}>A finalist film is listed twice: once for reviewing and once for judging. Each is rated on its own and the two are never added together.</div>}
        </>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Main App
// ---------------------------------------------------------------------------

// What the rating screen shows when /api/films/next has no film. These codes are not errors.
const NOTICE_CODES = ['no_role', 'no_films', 'no_assignments', 'all_rated', 'reviewing_closed']

export default function App() {
  const [me, setMe] = useState(null)
  const [reauth, setReauth] = useState(false)       // a destructive action was refused: it needs a recent sign-in
  const [meLoaded, setMeLoaded] = useState(false)

  // A magic link opens /signin#<secret>. The secret is kept out of the address bar and history
  // once read, and nothing happens until the person presses "Sign in" (so link previewers
  // in chat and email apps can't use it up or sign anyone in).
  const [signinToken, setSigninToken] = useState(() => (window.location.pathname === '/signin' ? window.location.hash.slice(1) : null))
  const [signinError, setSigninError] = useState('')
  const [signinBusy, setSigninBusy] = useState(false)

  const [film, setFilm] = useState(null)
  const [categories, setCategories] = useState([])
  const [scores, setScores] = useState({}) // key -> number
  const [comment, setComment] = useState('')

  // Shown instead of a film when there is nothing to rate.
  const [notice, setNotice] = useState(null) // { code, text }

  const [loading, setLoading] = useState(false)

  const [error, setError] = useState('')
  const [submitError, setSubmitError] = useState('')
  const [saved, setSaved] = useState(null)               // what was just saved: { kind: 'next', title, total, href } or { kind: 'update' }
  const [submitting, setSubmitting] = useState(false)     // submit sent, next film not shown yet
  const [flash, setFlash] = useState('')                  // one-off message above the film
  const [results, setResults] = useState(null)            // a judge's own ranked list
  const [myFilms, setMyFilms] = useState(null)            // the list on the "My films" page
  const [route, setRoute] = useState(parseRoute)
  const loadedFor = useRef('')                            // "<user id>|<page>" whose data is on screen
  const [landed, setLanded] = useState(null)              // the person whose landing place has been chosen (nothing loads before)
  const rememberedParty = useRef(null)                    // the place last told to the server

  // The place the page is about: the main contest, or a watch party named in the address (#/p/<id>/...).
  const party = route.party
  const isMain = party === MAIN
  const place = me?.places?.find((p) => p.party_id === party) || null
  const roles = !me ? [] : isMain ? me.roles : (place?.roles || [])              // what they hold here (the main contest's include 'admin')
  const shownRoles = roles.length || !me?.is_admin ? roles : ['admin']            // a site admin acting in a party holds no role there, but runs it
  const isSiteAdmin = !!me?.is_admin
  const isHost = isMain ? isSiteAdmin : (isSiteAdmin || roles.includes('host'))
  // A participant (a watch party's guest scoring what is on the big screen) gets a rating-first screen; "Show the film" starts as the
  // host chose (a party setting) and is theirs to switch, remembered on this device.
  const [showFilmChoice, setShowFilmChoice] = useState(null)         // null = they have not chosen: use the host's starting state
  useEffect(() => {
    try { const v = window.localStorage.getItem(`showFilm:${party}`); setShowFilmChoice(v === null ? null : v === '1') } catch { setShowFilmChoice(null) }
  }, [party])
  function chooseShowFilm(on) {
    setShowFilmChoice(on)
    try { window.localStorage.setItem(`showFilm:${party}`, on ? '1' : '0') } catch { /* private window: the choice just isn't remembered */ }
  }
  const participantScreen = film?.screen?.kind === 'participant'
  const showFilm = !participantScreen || (showFilmChoice ?? !!film.screen.showFilm)
  const reviewing = roles.includes('reviewer') || roles.includes('participant')
  const canRate = reviewing || roles.includes('judge')
  // The main contest is a place like any other: someone who only belongs to watch parties (or to nothing) has no part in it,
  // and the server answers 404 for its pages.
  const hasMain = !!me && (me.is_admin || me.is_reviewer || me.is_judge || (me.roles || []).length > 0)
  const placeKnown = isMain ? hasMain : !!place                                   // (a place they aren't in is shown as not available)
  const atPlaceRoot = window.location.hash.replace(/^#\/?/, '') === (isMain ? '' : `p/${party}`)
  const closed = !isMain && place?.status === 'closed'
  const placeName = isMain ? 'Main contest' : (place?.name || `Watch party ${party}`)
  const link = (h) => hashFor(party, h)
  const api = (path) => apiFor(party, path)
  const placeValue = { party, name: placeName, isMain, closed, roles, isSiteAdmin, isHost, link, api }

  async function apiJson(path, opts = {}) {
    const res = await fetch(api(path), { credentials: 'include', ...opts })
    let data = null
    const ct = res.headers.get('content-type') || ''
    if (ct.includes('application/json')) {
      data = await res.json()
    } else {
      // best-effort text for error messages
      const t = await res.text().catch(() => '')
      data = t ? { message: t } : null
    }
    if (res.status === 401 && data?.code === 'reauth_required') setReauth(true)
    return { ok: res.ok, status: res.status, data }
  }

  async function loadMe() {
    const { ok, data } = await apiJson('/api/me')
    if (ok) setMe(data)
    else setMe(null)
    setMeLoaded(true)
  }

  async function logout() {
    await apiJson('/api/auth/logout', { method: 'POST' })
    setMe(null)
    setFilm(null)
    setCategories([])
    setScores({})
    setComment('')
    setFlash('')
    setResults(null)
    setMyFilms(null)
    loadedFor.current = ''
  }

  async function loadResults() {
    const { ok, data } = await apiJson('/api/me/results')
    if (ok) { setResults(data); return data }
    return null
  }

  // Go to another page: a new history entry (so Back works), or replace the current one.
  function navigate(hash, { replace = false } = {}) {
    // While a sign-in link is open, nothing may move the page away from it (the person is about to switch account).
    if (replace && window.location.pathname === '/signin') return
    if (replace) {
      window.history.replaceState({}, '', `/${hash}`)
      setRoute(parseRoute())
    } else {
      window.location.hash = hash   // fires hashchange, which updates the route
    }
  }

  async function loadMyFilms() {
    const { ok, status, data } = await apiJson('/api/me/films')
    if (ok) { setMyFilms({ films: data.films, watchTime: data.watch_time, honorable: data.honorable_mention }); return }
    // Say what went wrong; an empty list would wrongly claim that nothing is assigned.
    setMyFilms({
      error: status === 403
        ? 'Your account does not have the reviewer or judge role here, so it has no films. Ask an administrator to give you one.'
        : `Could not load your films (${status || 'no response'}${data?.error ? `: ${data.error}` : ''}). If this keeps happening, the server may need restarting.`,
    })
  }


  // The honorable-mention button on the rating screen. Returns { ok, error } for the panel to show.
  async function changeHonorable(kind, round) {
    if (!film) return { ok: false }
    const { ok, status, data } = kind === 'remove'
      ? await apiJson(`/api/me/honorable-mention?round=${round}`, { method: 'DELETE' })
      : await apiJson('/api/me/honorable-mention', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ identifier: film.identifier, round }) })
    if (!ok) {
      if (status === 409 && data?.code !== 'party_closed') loadFilm(film.identifier, film.round)      // reviewing closed in the meantime: show it locked
      return { ok: false, error: data?.error }
    }
    if (kind === 'remove') {
      setFilm((f) => (f ? { ...f, honorable_mention: { ...f.honorable_mention, is_this: false, current: null } } : f))
    } else {
      setFilm((f) => (f ? { ...f, honorable_mention: data.honorable_mention } : f))
    }
    loadMyFilms()
    return { ok: true }
  }

  // One particular film, opened from the list (opening it marks it seen).
  async function loadFilm(identifier, round) {
    setError(''); setNotice(null); setSubmitError('')
    const { ok, data } = await apiJson(`/api/films/${encodeURIComponent(identifier)}${round ? `?round=${round}` : ''}`)
    if (ok) {
      setFilm(data); setScores(data.rating?.scores || {}); setComment(data.rating?.comment || ''); setSaved(null)
      window.scrollTo(0, 0)
    } else {
      setFilm(null)
      setError(data?.error || 'Could not load that film')
    }
  }

  async function loadCategories() {
    const { ok, data } = await apiJson('/api/categories')
    setCategories(ok && Array.isArray(data) ? data : [])
  }

  // `skip`: the film the person just moved past without rating (the server picks another one if there is one)
  async function loadNextFilm(skip) {
    if (me) loadedFor.current = `${me.id}|rate`
    setError('')
    setNotice(null)
    setSubmitError('')
    const { ok, data } = await apiJson(skip ? `/api/films/next?skip=${encodeURIComponent(skip.identifier)}&round=${skip.round}` : '/api/films/next')
    if (ok) {
      // Film, scores and comment change together, in one render: the old film and its
      // scores stay on screen until the next film has loaded (no flash of cleared scores).
      setFilm(data)
      setScores(data.rating?.scores || {})
      setComment(data.rating?.comment || '')
      window.scrollTo(0, 0)
    } else {
      setFilm(null)
      if (NOTICE_CODES.includes(data?.code)) {
        setNotice({ code: data.code, text: data.error })
      } else {
        setError(data?.error || 'Could not load the next film')
      }
    }
  }

  // Save the rating. The first save for a film carries on to the next film (the scores stay visible,
  // buttons disabled, until it has loaded); changing a rating that was already saved stays on the page.
  async function submit() {
    if (!film?.identifier || submitting || film.locked) return
    setSubmitError(''); setFlash(''); setSaved(null)
    setSubmitting(true)
    const wasRated = film.status === 'rated'
    const { ok, status, data } = await apiJson(`/api/films/${encodeURIComponent(film.identifier)}/ratings`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scores, comment, round: film.round })
    })

    if (!ok) {
      setSubmitting(false)
      setSubmitError(data?.error || 'Submit failed')
      if (status === 409 && data?.code !== 'party_closed') loadFilm(film.identifier, film.round)   // reviewing was closed in the meantime: show it locked
      return
    }

    const note = { kind: 'next', title: film.title, total: data.total, href: filmHref(film, link) }
    if (wasRated) {
      setFilm({ ...film, rating: { scores, comment } })
      setSaved({ kind: 'update', total: data.total })
      loadMyFilms()
      setSubmitting(false)
      return
    }
    await loadNextFilm()
    loadMyFilms()   // refresh the progress bars
    if (parseRoute().view !== 'rate') navigate(link(''), { replace: true })   // opened from the list: carry on with the next film
    setSaved(note)
    setSubmitting(false)
  }

  // The "Saved … · Change" note after a first save goes away by itself.
  useEffect(() => {
    if (saved?.kind !== 'next') return undefined
    const t = setTimeout(() => setSaved((cur) => (cur === saved ? null : cur)), 12000)
    return () => clearTimeout(t)
  }, [saved])

  useEffect(() => {
    if (window.location.pathname === '/signin' && window.location.hash) {
      window.history.replaceState({}, '', '/signin')
    }
    loadMe()
  }, [])

  // Pasting a link into a tab that already shows /signin only changes the fragment (no reload).
  useEffect(() => {
    const onHash = () => {
      if (window.location.pathname === '/signin') {
        if (window.location.hash.length > 1) {
          setSigninToken(window.location.hash.slice(1))
          setSigninError('')
          window.history.replaceState({}, '', '/signin')
        }
      } else {
        setRoute(parseRoute())
      }
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  async function signIn() {
    setSigninBusy(true); setSigninError('')
    const { ok, data } = await apiJson('/api/auth/signin', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: signinToken }),
    })
    setSigninBusy(false)
    if (!ok) { setSigninError(data?.error || 'Could not sign in. Try again.'); return }
    window.history.replaceState({}, '', '/')
    setSigninToken(null)
    await loadMe()
  }

  // Load what the current page needs, when the person or the page changes. (After a submit the next
  // film is loaded directly and `loadedFor` already says so, so nothing is fetched twice.)
  useEffect(() => {
    if (!me || landed !== me.id || !placeKnown) return
    const page = route.view === 'film' ? `film:${route.id}:${route.round || ''}` : route.view   // (all admin pages count as one)
    const key = `${me.id}|${party}|${page}`
    if (loadedFor.current === key) return
    // Someone who runs this place but doesn't rate in it lands on the admin pages instead (see the redirect below).
    if (route.view === 'rate' && isHost && !canRate && atPlaceRoot) return
    const newPerson = !loadedFor.current.startsWith(`${me.id}|`)
    loadedFor.current = key
    if (newPerson) {
      // A different person (e.g. after opening another sign-in link): drop everything of the last one.
      setScores({}); setComment(''); setSubmitError(''); setResults(null); setMyFilms(null); setSaved(null)
    }
    setFilm(null); setNotice(null); setError(''); setFlash(''); setSaved(null)
    setLoading(true)
    const run = {
      rate: () => Promise.all([loadNextFilm(), loadMyFilms()]),
      film: () => Promise.all([loadFilm(route.id, route.round), loadMyFilms()]),
      admin: () => null,
      films: () => loadMyFilms(),
      results: () => loadResults(),
    }[route.view]
    Promise.all([newPerson ? loadCategories() : null, run()]).finally(() => setLoading(false))
  }, [me?.id, landed, party, placeKnown, route.view, route.id, route.round])

  useEffect(() => {
    if (!me || landed !== me.id || !placeKnown || window.location.pathname === '/signin' || (route.view !== 'rate' && route.view !== 'admin')) return   // (never while a sign-in link is open)
    if (route.view === 'admin' && !isHost) navigate(link(''), { replace: true })
    else if (route.view === 'rate' && isHost && !canRate && atPlaceRoot) navigate(link('#/admin'), { replace: true })
  }, [me?.id, landed, party, placeKnown, route.view])

  // After someone signs in with no place in the address, take them where they were last (or, if they have no part
  // in the main contest, to the one place they do have).
  useEffect(() => {
    if (!me) { setLanded(null); return }
    if (landed === me.id) return
    rememberedParty.current = me.last_party_id
    if (!route.explicit && window.location.pathname !== '/signin' && window.location.hash === '') {
      const hasMain = me.is_admin || me.is_reviewer || me.is_judge || (me.roles || []).length > 0
      const target = me.last_party_id && me.last_party_id !== MAIN ? me.last_party_id : (hasMain ? MAIN : (me.places?.[0]?.party_id ?? MAIN))
      if (target !== MAIN) navigate(hashFor(target, ''), { replace: true })
    }
    setLanded(me.id)
  }, [me?.id])

  // Someone with no part in the main contest who opens one of its addresses (an old bookmark, a link without a place) is taken to
  // the place they do belong to.
  useEffect(() => {
    if (!me || landed !== me.id || hasMain || !isMain || window.location.pathname === '/signin') return
    const target = (me.places || []).find((p) => p.party_id === me.last_party_id) || (me.places || [])[0]
    if (target) navigate(hashFor(target.party_id, ''), { replace: true })
  }, [me?.id, landed, party, hasMain])

  // The place they are in now is where they land next time.
  useEffect(() => {
    if (!me || landed !== me.id || !placeKnown || window.location.pathname === '/signin') return
    if (rememberedParty.current === party || (rememberedParty.current == null && party === MAIN)) return
    rememberedParty.current = party
    apiJson('/api/me/place', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ party_id: party }) })
  }, [me?.id, landed, party, placeKnown])

  // After a judge's last film, go straight to their ranked list (only once a judges' pool exists).
  useEffect(() => {
    if (notice?.code === 'all_rated' && roles.includes('judge') && route.view === 'rate') {
      loadResults().then((d) => { if (d?.rounds?.some((r) => r.round === 'judges')) navigate(link('#/results'), { replace: true }) })
    }
  }, [notice?.code, party, me?.id])

  const inRateView = route.view === 'rate' || route.view === 'film'
  const myFilmList = myFilms && !myFilms.error ? myFilms.films : null
  const watchTime = myFilms && !myFilms.error ? myFilms.watchTime : null
  // A film the person has already rated opens with their own saved rating, which they can change.
  // Only a locked film (reviewing is closed once the judges' pool is chosen) can't be edited.
  const locked = !!film?.locked || closed          // (a closed watch party can be looked at, not changed)
  const rated = film?.status === 'rated'
  const allChosen = !!film?.identifier && categories.length > 0 && categories.every((c) => Number.isInteger(scores[c.key]))
  const total = categories.reduce((sum, c) => sum + (scores[c.key] || 0), 0)
  const maxTotal = categories.reduce((sum, c) => sum + c.max, 0) || 1
  const submitLabel = submitting ? (rated ? 'Saving…' : 'Loading next film…') : (rated ? 'Update scores' : 'Submit & Next')
  const topSubmitLabel = submitting ? submitLabel : (rated ? 'Update scores' : 'Submit')       // the button beside the score is shorter: it still moves on to the next film
  // The person's other copy of this film (a pool film is rated once in each round), for the locked banner.
  const judgingCopy = locked && film && myFilmList ? myFilmList.find((f) => f.identifier === film.identifier && f.round === 'judges') : null

  // Also when someone is already signed in: opening a new link means they want to switch accounts.
  if (window.location.pathname === '/signin' && (!me || signinToken)) {
    return (
      <SignedOutShell>
        {signinToken ? (
          <>
            <p style={{ marginTop: 0 }}>You've been invited to rate films. Press the button to sign in on this device.</p>
            {signinError ? <div role="alert" style={{ margin: '12px 0', color: 'var(--danger)' }}>{signinError}</div> : null}
            <button className="btn-primary" onClick={signIn} disabled={signinBusy}>{signinBusy ? 'Signing in…' : 'Sign in'}</button>
            {signinError ? <RequestLinkForm /> : null}
          </>
        ) : (
          <p style={{ marginTop: 0 }}>This sign-in link is incomplete. Open the whole link from your invitation again, or ask an administrator for a new one.</p>
        )}
        {!signinToken ? <RequestLinkForm /> : null}
      </SignedOutShell>
    )
  }

  if (!me) {
    return (
      <SignedOutShell>
        {meLoaded ? (
          <p style={{ marginTop: 0 }}>
            Sign-in is by invitation. Open the personal sign-in link an administrator sent you.
          </p>
        ) : null}
        {meLoaded ? <RequestLinkForm /> : null}
      </SignedOutShell>
    )
  }

  return (
    <PlaceContext.Provider value={placeValue}>
    <div>
      <div className="bar-wrap"><div className="frame">
      <div className="topbar">
        <h2 className="brand"><span className="dots" aria-hidden="true"><i /><i /><i /></span>IA Film Rater</h2>
        <nav className="mainnav" aria-label="Pages">
          {canRate && <button onClick={() => navigate(link(''))} aria-current={route.view === 'rate' ? 'page' : undefined}>Rate</button>}
          {canRate && <button onClick={() => navigate(link('#/films'))} aria-current={route.view === 'films' ? 'page' : undefined}>My films</button>}
          {canRate && <button onClick={() => navigate(link('#/results'))} aria-current={route.view === 'results' ? 'page' : undefined}>My ranked films</button>}
          {isHost && <button onClick={() => navigate(link('#/admin'))} aria-current={route.view === 'admin' ? 'page' : undefined}>Admin</button>}
        </nav>
        <div className="tools">
          <PlaceSwitcher places={me.places || []} party={party} onChange={(id) => navigate(hashFor(id, ''))} />
          <ThemeToggle />
          <AccountMenu email={me.email} roles={shownRoles} onLogout={logout} />
        </div>
      </div>
      </div></div>

      <div className="frame">
      {reauth ? <ReauthBanner email={me.email} onClose={() => setReauth(false)} /> : null}
      <PlaceBanner name={placeName} isMain={isMain} closed={closed} actingAsAdmin={!isMain && isSiteAdmin && !roles.includes('host')} />
      {!placeKnown && isMain && !(me.places || []).length ? (
        <div role="status" style={{ marginTop: 14, padding: '12px 14px', border: '1px solid var(--info-border)', background: 'var(--info-bg)', borderRadius: 8, maxWidth: 620 }}>
          <strong>You're signed in, but you haven't been given a part in any contest yet.</strong>
          <div style={{ marginTop: 6 }}>Ask the person who invited you to give you a role (reviewer, judge or participant). Once they have, come back to this page.</div>
        </div>
      ) : null}
      {!placeKnown && !isMain ? (
        <div role="alert" style={{ marginTop: 14, padding: '12px 14px', border: '1px solid var(--warn-border)', background: 'var(--warn-bg)', borderRadius: 8, maxWidth: 620 }}>
          That watch party isn't available to you. It may have been closed or removed, or your invitation may be for another place.
          {' '}<a href="#/">Go to the main contest</a>
        </div>
      ) : null}

      {route.view === 'admin' && isHost && placeKnown ? (
        <AdminPanel key={party} apiJson={apiJson} onDataChanged={() => {}} meId={me.id} page={route.page} />
      ) : null}

      {route.view === 'results' && results ? (
        <ResultsScreen results={results} categories={categories} onBack={() => navigate(link(''))} />
      ) : null}
      {route.view === 'films' && myFilms ? (
        myFilms.error
          ? <div role="alert" style={{ marginTop: 14, color: 'var(--danger)' }}>{myFilms.error}</div>
          : <MyFilmsScreen films={myFilms.films} roles={roles} watchTime={myFilms.watchTime} honorable={myFilms.honorable} />
      ) : null}

      {loading ? <p>Loading…</p> : null}
      {error ? (
        <div role="alert" style={{ marginTop: 12, color: 'var(--danger)' }}>
          {error}{route.view === 'film' && <> <a href={link('#/films')}>Back to my films</a></>}
        </div>
      ) : null}
      {notice && inRateView ? (
        <div role="status" style={{ marginTop: 12, padding: '12px 14px', border: '1px solid var(--info-border)', background: 'var(--info-bg)', borderRadius: 8, maxWidth: 620 }}>
          {notice.text}
          {isSiteAdmin && notice.code === 'no_films' ? <div style={{ marginTop: 6, fontSize: 13, color: 'var(--muted-2)' }}>As an admin, use Admin → Import.</div> : null}
          {canRate && (notice.code === 'all_rated' || notice.code === 'reviewing_closed') ? <div style={{ marginTop: 6, fontSize: 13 }}><a href={link('#/results')}>See your ranked films</a></div> : null}
        </div>
      ) : null}

      {flash && inRateView ? <div role="status" style={{ marginTop: 12, color: 'var(--chip-seen-fg)' }}>{flash}</div> : null}

      {film && inRateView ? (
        <div className={participantScreen ? 'rate rating-first' : 'rate'}>
          <div className="rate-main" style={{ minWidth: 0 }}>
            {myFilmList && <RoundProgress rounds={roundsOf(myFilmList)} named={reviewing && roles.includes('judge')} watchTime={watchTime} />}
            <h3 className="film-title">
              <a href={film.archiveUrl} target="_blank" rel="noreferrer" style={{ color: 'inherit', textDecoration: 'none' }}>{film.title}</a>
              {reviewing && roles.includes('judge') && film.round && <span style={{ marginLeft: 12, verticalAlign: 'middle', fontFamily: 'var(--font-body)', letterSpacing: 0 }}><RoundChip judges={film.round === 'judges'} /></span>}
            </h3>
            {film.creator ? <p className="film-by">by {film.creator}</p> : null}

            {participantScreen && (
              <label className="film-switch">
                <input type="checkbox" role="switch" checked={showFilm} onChange={(e) => chooseShowFilm(e.target.checked)} />
                <span>Show the film</span>
                <small>{showFilm ? 'The film plays here as well as on the big screen.' : 'The film is on the big screen. Score it below.'}</small>
              </label>
            )}

            {showFilm && film.archiveProblem ? (
              <div className="player-missing" role="status">
                <strong>This film can't be played here.</strong>
                <p>{film.archiveProblem}</p>
                <p>You can still score it from the description below{route.view === 'rate' ? ', or skip it and come back later' : ''}. An administrator can see which films have this problem.</p>
                <div className="player-missing-actions">
                  <a href={film.archiveUrl} target="_blank" rel="noreferrer">Open it on archive.org</a>
                  {route.view === 'rate' && !submitting && <button type="button" onClick={() => loadNextFilm({ identifier: film.identifier, round: film.round })}>Skip this film for now</button>}
                </div>
              </div>
            ) : showFilm && film.embedUrl ? (
              <iframe className="player" src={film.embedUrl} allowFullScreen title={film.title}
                sandbox="allow-scripts allow-same-origin allow-presentation allow-popups allow-popups-to-escape-sandbox"
                allow="fullscreen; autoplay; picture-in-picture" referrerPolicy="strict-origin-when-cross-origin" />
            ) : null}

            {showFilm && film.description ? (
              <div className="film-section">{linkifyText(film.description)}</div>
            ) : null}
            {showFilm && film.publicDomainWorks ? (
              <div className="film-section"><h4>List of public domain works used</h4>{linkifyText(film.publicDomainWorks)}</div>
            ) : null}
            {showFilm && film.aiDisclosure ? (
              <div className="film-section"><h4>AI disclosure</h4>{linkifyText(film.aiDisclosure)}</div>
            ) : null}
          </div>

          <aside className="rate-side" aria-label="Your scores">
            {participantScreen && <div className="rate-title-mini">{film.title}</div>}
            {saved?.kind === 'next' ? (
              <div role="status" className="saved-note" style={{ marginBottom: 14 }}>
                Saved <strong>{saved.title}</strong> ({saved.total}) · <a href={saved.href}>Change</a>
              </div>
            ) : null}
            {locked ? (
              <div role="status" style={{ margin: '0 0 14px', padding: '10px 14px', border: '1px solid var(--warn-border)', background: 'var(--warn-bg)', borderRadius: 8 }}>
                {closed
                  ? <><strong>This watch party is closed.</strong> You can look at {rated ? 'your scores' : 'this film'}, but nothing can be {rated ? 'changed' : 'rated'} any more.</>
                  : <><strong>Reviewing is closed.</strong> The finalists have been chosen, so {rated ? 'these scores' : 'this film'} can't be {rated ? 'changed' : 'rated'}.</>}
                {judgingCopy ? <> This film is also a finalist: your judging copy is separate. <a href={filmHref(judgingCopy, link)}>Open the judging copy</a></> : null}
              </div>
            ) : rated ? (
              <div role="status" className="saved-note" style={{ marginBottom: 14 }}>
                You rated this film. You can change your scores{film.round === 'judges' ? '' : ' until the finalists are chosen'}.
              </div>
            ) : null}

            <div className="score-sum" aria-live="polite">
              <div className="total" style={{ '--p': Math.round((total / maxTotal) * 100) }}><b>{total}<em>/{maxTotal}</em></b></div>
              <div>
                <div style={{ fontSize: 12, letterSpacing: '.1em', textTransform: 'uppercase', color: 'var(--muted)', fontWeight: 500 }}>Your score</div>
                <div style={{ fontWeight: 500 }}>
                  {allChosen ? <>{categories.map((c) => scores[c.key]).join(' + ')} = <strong>{total}</strong></> : <span style={{ color: 'var(--muted)' }}>Choose a score in every category.</span>}
                </div>
                <div className="score-action">
                  {!locked && <button className="btn-primary" onClick={submit} disabled={!allChosen || submitting}>{topSubmitLabel}</button>}
                  <HonorableStar film={film} info={film.honorable_mention} closedParty={closed} onChange={changeHonorable} />
                  {!locked && saved?.kind === 'update' ? <span role="status" style={{ color: 'var(--ok)', fontSize: 13 }}>Saved just now ({saved.total})</span> : null}
                </div>
              </div>
            </div>

            {categories.map((c) => (
              <div className="category" key={c.key} style={{ '--cat': `var(--cat-${c.key}, var(--accent))` }}>
                <h4>{c.label}</h4>
                <div className="cat-desc">{c.description}</div>
                <div className="scale" role="group" aria-label={`Score for ${c.label}`}>
                  {Array.from({ length: c.max - c.min + 1 }, (_, i) => c.min + i).map((n) => (
                    <button
                      key={n}
                      type="button"
                      className={scores[c.key] === n ? 'chosen' : ''}
                      aria-pressed={scores[c.key] === n}
                      disabled={submitting || locked}
                      onClick={() => { setSaved((cur) => (cur?.kind === 'update' ? null : cur)); setScores((prev) => ({ ...prev, [c.key]: n })) }}
                    >
                      {n}
                    </button>
                  ))}
                </div>
                <div className="anchors">
                  {Object.entries(c.anchors || {}).map(([n, label]) => <span key={n}>{label} ({n})</span>)}
                </div>
              </div>
            ))}

            <div className="comment-head">
              <h4>Comments on Film</h4>
              <small>(May be used in presentation)</small>
            </div>
            <textarea
              value={comment}
              onChange={(e) => { setSaved((cur) => (cur?.kind === 'update' ? null : cur)); setComment(e.target.value.slice(0, 1000)) }}
              rows={5}
              disabled={submitting}
              readOnly={locked}
              aria-label="Comments on Film"
              style={{ display: 'block', marginTop: 6 }}
            />
            {!locked && <div style={{ fontSize: 12, color: 'var(--muted)', textAlign: 'right' }}>{comment.length} / 1000</div>}

            {locked ? (
              <div style={{ marginTop: 14 }}><a href={link('#/films')}>Back to my films</a> · <a href={link('#/')}>Rate the next film</a></div>
            ) : (
              <div style={{ marginTop: 14 }}>
                <button className="btn-primary" onClick={submit} disabled={!allChosen || submitting} style={{ width: '100%', padding: '12px 14px' }}>
                  {submitLabel}
                </button>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, alignItems: 'center', marginTop: 8, minHeight: 20 }}>
                  {saved?.kind === 'update' ? <span role="status" style={{ color: 'var(--ok)', fontSize: 14 }}>Saved just now ({saved.total})</span> : <span />}
                  {rated ? <a href={link('#/')} style={{ fontSize: 14 }}>Next film</a> : null}
                </div>
                <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 4 }}>
                  You can change your scores later from <a href={link('#/films')}>My films</a>{film.round === 'judges' ? '.' : ', until the finalists are chosen.'}
                </div>
              </div>
            )}

            {submitError ? <div role="alert" style={{ marginTop: 10, color: 'var(--danger)' }}>{submitError}</div> : null}
          </aside>
        </div>
      ) : null}

      </div>
    </div>
    </PlaceContext.Provider>
  )
}
