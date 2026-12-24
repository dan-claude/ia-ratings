// Admin pieces that stand on their own: the Overview page and the controls for the actions
// that can't be undone. They get `apiJson` (fetch + JSON) from the app.
import { useEffect, useRef, useState } from 'react'
import { hashFor, usePlace } from './place.js'

const STAGE_BADGE = {
  done: { label: 'done', style: { background: 'var(--ok-bg)', color: 'var(--ok)', border: '1px solid var(--ok-border)' } },
  now: { label: 'now', style: { background: 'var(--info-bg)', color: 'var(--accent)', border: '1px solid var(--info-border)' } },
  locked: { label: 'locked', style: { background: 'var(--surface-alt)', color: 'var(--muted)', border: '1px solid var(--border)' } },
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

export function OverviewTab({ apiJson, judgingOn = true }) {
  const { isMain, link, party } = usePlace()
  const [d, setD] = useState(null)
  const [error, setError] = useState('')

  async function load() {
    setError('')
    // The main contest's overview also looks at accounts, the film import and the caller's emailed backup (site-wide
    // things); a watch party's looks at its own people instead.
    const [prog, people, pool, job, notes, backup] = await Promise.all([
      apiJson('/api/admin/progress'),
      isMain ? apiJson('/api/admin/users') : apiJson(`/api/parties/${party}/members`),
      judgingOn ? apiJson('/api/admin/judges-pool').then((r) => (!r.ok && r.data?.code === 'judging_off' ? { ok: true, data: { exists: false, films: [], judges: [] } } : r)) : Promise.resolve({ ok: true, data: { exists: false, films: [], judges: [] } }),
      isMain ? apiJson('/api/admin/jobs/status') : Promise.resolve({ ok: true, data: null }),
      apiJson('/api/admin/notifications'), isMain ? apiJson('/api/admin/backup-email') : Promise.resolve({ ok: false }),
    ])
    if (prog.ok && people.ok && pool.ok && job.ok) {
      // (the email boxes are extras: the overview still shows if they can't be loaded)
      const users = isMain ? people.data : people.data.members.map((m) => ({
        id: m.id, email: m.email, roles: m.roles, is_reviewer: m.roles.includes('reviewer') || m.roles.includes('participant'), is_judge: m.roles.includes('judge'),
        is_admin: false, link: null,
      }))
      setD({ prog: prog.data, users, pool: pool.data, job: job.data, notes: notes.ok ? notes.data : null, backup: backup.ok ? backup.data : null })
    } else setError('Could not load the overview.')
  }
  useEffect(() => { load() }, [])

  if (!d) return error ? <div role="alert" style={{ color: 'var(--danger)' }}>{error}</div> : <p style={{ color: 'var(--muted)' }}>Loading…</p>

  const o = d.prog.overall
  const films = isMain ? d.job.film_count : o.films
  const reviewers = d.users.filter((u) => u.is_reviewer).length
  const judges = d.users.filter((u) => u.is_judge).length
  const admins = d.users.filter((u) => u.is_admin).length
  const hosts = isMain ? 0 : d.users.filter((u) => u.roles.includes('host')).length
  const poolSize = d.pool.films.length
  const judgeRated = d.pool.judges.reduce((n, j) => n + j.rated, 0)
  const judgeTotal = d.pool.judges.length * poolSize
  const given = d.pool.judges.some((j) => j.films > 0)      // have the judges been given the finalists?
  const needed = o.reviews_per_film

  // Each stage, in the order things happen. A watch party has no film import (the films are shared), and none of the
  // finalist stages when its judging round is switched off.
  const all = [
    { key: 'films', show: isMain, done: films > 0, title: 'Films imported', detail: films ? plural(films, 'film', 'films') : 'none yet', link: '#/admin/films' },
    {
      key: 'people', show: true, done: reviewers >= needed, title: 'People invited', link: '#/admin/people',
      detail: isMain
        ? `${plural(reviewers, 'reviewer', 'reviewers')}, ${plural(judges, 'judge', 'judges')}, ${plural(admins, 'admin', 'admins')}${reviewers >= needed ? '' : ` (at least ${needed} reviewers are needed)`}`
        : `${plural(reviewers, 'reviewer', 'reviewers')}${judgingOn ? `, ${plural(judges, 'judge', 'judges')}` : ''}, ${plural(hosts, 'host', 'hosts')}${reviewers >= needed || o.distributed ? '' : ` (the films need ${plural(needed, 'reviewer', 'reviewers')} each)`}`,
    },
    { key: 'out', show: true, done: o.distributed, title: 'Films handed out', detail: o.distributed ? `${plural(o.reviews_per_film, 'reviewer', 'reviewers')} per film` : 'not yet', link: '#/admin/progress' },
    { key: 'reviews', show: true, done: o.distributed && o.needing_reviews === 0, title: 'Reviews', detail: o.distributed ? `${o.fully_reviewed} of ${o.films} films fully reviewed` : 'starts once films are handed out', bar: o.distributed ? o.fully_reviewed / Math.max(o.films, 1) : null, link: '#/admin/progress' },
    { key: 'finalists', show: judgingOn, done: d.pool.exists, title: 'Finalists', detail: d.pool.exists ? `${plural(poolSize, 'film', 'films')} chosen` : (o.distributed && o.needing_reviews === 0) ? 'ready to choose' : `needs every film reviewed ${plural(o.reviews_per_film, 'time', 'times')}`, link: '#/admin/progress' },
    { key: 'judges', show: judgingOn, done: d.pool.exists && judgeTotal > 0 && judgeRated === judgeTotal, title: 'Judges rate the finalists', detail: d.pool.exists ? (given || judges === 0 ? `${judgeRated} of ${judgeTotal} ratings in (${plural(judges, 'judge', 'judges')})` : 'the finalists are not given to the judges yet') : 'not started', bar: d.pool.exists && judgeTotal ? judgeRated / judgeTotal : null, link: '#/admin/judging' },
  ].filter((st) => st.show)
  const done = all.map((st) => st.done)
  const firstOpen = done.indexOf(false)
  const state = (i) => (done[i] ? 'done' : i === firstOpen ? 'now' : 'locked')
  const stages = all.map((st) => ({ ...st, link: link(st.link) }))

  const needing = o.needing_reviews
  const nextSteps = {
    films: ['Import the films', 'Load the spreadsheet of submissions.', '#/admin/films', 'Import films'],
    people: [isMain ? 'Invite the reviewers' : 'Add the reviewers', `At least ${plural(needed, 'person', 'people')} with the reviewer role ${needed === 1 ? 'is' : 'are'} needed to hand out films.`, '#/admin/people', isMain ? 'Invite people' : 'Add people'],
    out: ['Hand out the films', `Give every film to ${plural(o.reviews_per_film, 'reviewer', 'reviewers')}.`, '#/admin/progress', 'Go to Progress'],
    reviews: ['Chase the last reviews', `${plural(needing, 'film', 'films')} still ${needing === 1 ? 'needs' : 'need'} a review.${judgingOn ? ` Choosing the finalists unlocks once every film has ${o.reviews_per_film}.` : ''}`, '#/admin/progress', 'See who owes reviews'],
    finalists: ['Choose the finalists', 'Every film has its reviews. Preview the top films and confirm.', '#/admin/progress', 'Open Progress and Pooling'],
    judges: given || judges === 0
      ? ['Wait for the judges', `${judgeRated} of ${judgeTotal} judge ratings are in.`, '#/admin/judging', "See the judges' progress"]
      : ['Give the finalists to the judges', 'The finalists are chosen but no judge holds them yet. Give them to the judges, then email them.', '#/admin/judging', 'Open Judging'],
  }
  const nextStep = firstOpen === -1 ? null : nextSteps[all[firstOpen].key]
  const next = nextStep && [nextStep[0], nextStep[1], link(nextStep[2]), nextStep[3]]

  const expired = d.users.filter((u) => u.link?.state === 'expired').length
  const noRole = d.users.filter((u) => u.roles.length === 0 && !(u.watch_parties > 0)).length          // (someone who only takes part in a watch party has no role here, and that is fine)
  const attention = []   // { text, href, label }
  const peopleHref = link('#/admin/people')
  if (expired) attention.push({ text: `${plural(expired, 'sign-in link has', 'sign-in links have')} expired`, href: peopleHref, label: 'People' })
  if (noRole) attention.push({ text: `${plural(noRole, 'person has', 'people have')} no role yet`, href: peopleHref, label: 'People' })
  if (judgingOn && d.pool.exists && judges === 0) attention.push({ text: "The finalists are set but nobody has the judge role", href: peopleHref, label: 'People' })

  // The automatic emails and how each went (and the caller's own emailed backup).
  const kinds = d.notes?.kinds
  const admin = isMain ? 'admins' : 'hosts'
  const EMAILS = kinds ? [
    ['Films are ready', 'reviewers', kinds.reviewers_ready, o.distributed ? 'not sent yet' : 'films not handed out yet', link('#/admin/progress'), 'Progress'],
    ['All films reviewed', admin, kinds.all_reviewed, o.distributed ? `waiting · ${o.fully_reviewed} of ${o.films} reviewed` : 'not yet', link('#/admin/progress'), 'Progress and Pooling'],
    ...(judgingOn && kinds.judges_ready ? [
      ['Films to judge', 'judges', kinds.judges_ready, d.pool.exists ? 'not sent yet' : 'no finalists yet', link('#/admin/judging'), 'Judging'],
      ['Judges are done', admin, kinds.judges_done, d.pool.exists ? `waiting · ${judgeRated} of ${judgeTotal} rated` : 'not yet', link('#/admin/judging'), 'Judging'],
    ] : []),
    // only once a restore has sent it
    ...(isMain && kinds.restored && kinds.restored.sent + kinds.restored.failed + kinds.restored.waiting > 0
      ? [['After the restore', 'everyone', kinds.restored, 'not sent', link('#/admin/data'), 'Exports and safety']] : []),
  ] : []
  const emailStatus = (k, none) => {
    const total = k.sent + k.failed + k.waiting
    if (k.failed > 0) return { text: `${k.sent} of ${total} sent · ${k.failed} failed`, tone: 'bad' }
    if (k.waiting > 0) return { text: `sending… ${k.sent} of ${total} sent`, tone: 'wait' }
    if (k.sent > 0) return { text: `${k.sent} sent`, tone: 'ok' }
    return { text: none, tone: 'none' }
  }
  for (const [label, to, k, , href, where] of EMAILS) {
    if (k.failed > 0) {
      const who = k.people.filter((p) => p.status === 'failed').map((p) => p.email)
      attention.push({ text: `${plural(k.failed, 'email', 'emails')} (“${label}”) to ${to} failed: ${who.slice(0, 3).join(', ')}${who.length > 3 ? ', …' : ''}`, href, label: where })
    }
  }
  const bk = d.backup
  if (bk?.last_status === 'failed') attention.push({ text: `Your emailed backups: ${bk.last_error}`, href: link('#/admin/data'), label: 'Exports and safety' })
  const TONE = { bad: { color: 'var(--danger)', background: 'var(--danger-bg)', border: '1px solid var(--danger-border)' }, ok: { color: 'var(--chip-rated-fg)', background: 'var(--chip-rated-bg)' }, wait: { color: 'var(--chip-seen-fg)', background: 'var(--chip-seen-bg)' }, none: { color: 'var(--chip-assigned-fg)', background: 'var(--chip-assigned-bg)' } }

  return (
    <div style={{ maxWidth: 760 }}>
      <h3 style={{ margin: '0 0 2px' }}>Overview</h3>
      <p style={{ margin: '0 0 12px', color: 'var(--muted-2)', fontSize: 14 }}>Where the contest stands, in the order things happen.</p>

      {next ? (
        <div role="status" style={{ border: '1px solid var(--info-border)', background: 'var(--info-bg)', borderRadius: 8, padding: '10px 14px', marginBottom: 14 }}>
          <div style={{ fontWeight: 600, color: 'var(--accent)' }}>Next step: {next[0]}</div>
          <div style={{ fontSize: 14, marginBottom: 6 }}>{next[1]}</div>
          <a href={next[2]}>{next[3]} →</a>
        </div>
      ) : (
        <div role="status" style={{ border: '1px solid var(--ok-border)', background: 'var(--ok-bg)', borderRadius: 8, padding: '10px 14px', marginBottom: 14 }}>
          Everything is done. Download the results under <a href={link('#/admin/data')}>{isMain ? 'Exports and safety' : 'Exports'}</a>.
        </div>
      )}

      <div>
        {stages.map((st, i) => {
          const b = STAGE_BADGE[state(i)]
          return (
            <div key={st.title} style={{ display: 'flex', gap: 10, alignItems: 'center', padding: '9px 0', borderTop: '1px solid var(--border-soft)', flexWrap: 'wrap' }}>
              <span style={{ ...b.style, borderRadius: 10, padding: '1px 9px', fontSize: 12, minWidth: 70, textAlign: 'center' }}>{i + 1} {b.label}</span>
              <a href={st.link} style={{ fontWeight: 600, minWidth: 150, color: 'var(--text)', textDecoration: 'none' }}>{st.title}</a>
              {st.bar !== null && st.bar !== undefined && <progress value={Math.round(st.bar * 100)} max={100} style={{ width: 120 }} aria-label={`${st.title} progress`} />}
              <span style={{ color: 'var(--muted-2)', fontSize: 14 }}>{st.detail}</span>
            </div>
          )
        })}
      </div>

      {isMain && <AllPlaces apiJson={apiJson} />}

      {attention.length > 0 && (
        <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: '10px 14px', marginTop: 14 }}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Needs attention</div>
          {attention.map((a) => <div key={a.text} style={{ fontSize: 14, color: a.href === peopleHref ? undefined : 'var(--danger)' }}>{a.text} · <a href={a.href}>{a.label}</a></div>)}
        </div>
      )}

      {kinds && (
        <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: '10px 14px', marginTop: 14 }}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Emails</div>
          {EMAILS.map(([label, to, k, none, href]) => {
            const st = emailStatus(k, none)
            return (
              <div key={label} style={{ display: 'flex', gap: 10, alignItems: 'center', padding: '5px 0', borderTop: '1px solid var(--border-soft)', flexWrap: 'wrap', fontSize: 14 }}>
                <a href={href} style={{ minWidth: 190, color: 'var(--text)', textDecoration: 'none' }}>{label} <span style={{ color: 'var(--muted)' }}>({to})</span></a>
                <span style={{ ...TONE[st.tone], borderRadius: 10, padding: '1px 9px', fontSize: 12 }}>{st.text}</span>
              </div>
            )
          })}
          {bk && (
            <div style={{ display: 'flex', gap: 10, alignItems: 'center', padding: '5px 0', borderTop: '1px solid var(--border-soft)', flexWrap: 'wrap', fontSize: 14 }}>
              <a href={link('#/admin/data')} style={{ minWidth: 190, color: 'var(--text)', textDecoration: 'none' }}>Your emailed backup</a>
              <span style={{ ...TONE[bk.last_status === 'failed' ? 'bad' : bk.enabled ? 'ok' : 'none'], borderRadius: 10, padding: '1px 9px', fontSize: 12 }}>
                {!bk.enabled ? 'off' : bk.last_status === 'failed' ? `${bk.frequency} · last one failed` : bk.last_sent_at ? `${bk.frequency} · last sent ${new Date(bk.last_sent_at).toLocaleDateString()}` : `${bk.frequency} · none sent yet`}
              </span>
            </div>
          )}
        </div>
      )}
      <button onClick={load} style={{ marginTop: 12, fontSize: 12 }}>↻ Update</button>
    </div>
  )
}

// The site admin's Overview: every contest on the site at a glance, each one opening as its host would see it.
function AllPlaces({ apiJson }) {
  const [places, setPlaces] = useState(null)
  useEffect(() => { apiJson('/api/parties').then(({ ok, data }) => { if (ok) setPlaces(data.parties) }) }, [])
  if (!places || places.length < 2) return null
  return (
    <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: '10px 14px', marginTop: 14 }}>
      <div style={{ fontWeight: 600, marginBottom: 4 }}>All places</div>
      <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 6 }}>The main contest and every watch party. Opening one shows its pages as its host sees them.</div>
      <div style={{ overflowX: 'auto' }}>
        <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
          <thead><tr><th>place</th><th>host</th><th>people</th><th>films handed out</th><th>ratings</th><th></th></tr></thead>
          <tbody>
            {places.map((p) => (
              <tr key={p.id}>
                <td>{p.name}{p.status === 'closed' && <span style={{ color: 'var(--muted)' }}> (closed)</span>}{p.event_date && <div style={{ fontSize: 12, color: 'var(--muted)' }}>{p.event_date}</div>}</td>
                <td style={{ wordBreak: 'break-all' }}>{p.is_main ? <span style={{ color: 'var(--muted)' }}>site admins</span> : (p.hosts.length ? p.hosts.join(', ') : <span style={{ color: 'var(--warn)' }}>no host yet</span>)}</td>
                <td>{p.people}</td><td>{p.assignments}</td><td>{p.ratings}</td>
                <td><a href={hashFor(p.id, '#/admin')}>{p.is_main ? 'Admin' : 'Open'}</a></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export function DangerCard({ title, children }) {
  return (
    <div style={{ borderTop: '1px solid var(--danger-border)', padding: '10px 0' }}>
      <div style={{ fontWeight: 600 }}>{title}</div>
      {children}
    </div>
  )
}

const msgColor = (msg) => (msg.startsWith('Error') ? 'var(--danger)' : 'var(--ok)')

// Reset distribution: deletes every assignment and rating and empties the judges' pool.
export function ResetDistributionControl({ apiJson, onDataChanged, scope = '' }) {
  const [info, setInfo] = useState(null)
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  async function load() { const { ok, data } = await apiJson('/api/admin/progress'); if (ok) setInfo(data.overall) }
  useEffect(() => { load() }, [])
  async function reset() {
    setBusy(true); setMsg('')
    const { ok, data } = await apiJson('/api/admin/distribute/reset', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm: 'RESET' }),
    })
    setBusy(false)
    if (!ok) { setMsg(`Error: ${data?.error || 'Could not reset'}`); return }
    setMsg(`Reset: ${data.deleted.assignments} assignments and ${data.deleted.ratings} ratings deleted.`)
    setOpen(false); setText('')
    await load(); onDataChanged()
  }
  const total = info ? info.assignments.assigned + info.assignments.seen + info.assignments.rated : null
  return (
    <DangerCard title={`Reset distribution${scope}`}>
      <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 6 }}>Deletes every assignment and every rating{scope ? ' in the main contest only' : ''}, and clears the finalists, so the films can be handed out again.</div>
      {!open ? (
        <button onClick={() => { setOpen(true); setMsg('') }} disabled={!!info && !info.distributed} style={{ color: 'var(--danger)' }}>Reset distribution…</button>
      ) : (
        <div style={{ border: '1px solid var(--danger-border)', background: 'var(--surface)', borderRadius: 8, padding: 12, maxWidth: 520 }}>
          <p style={{ margin: '0 0 8px', fontSize: 13 }}>
            This deletes <strong>{total ?? 'all'} assignments and {info ? info.assignments.rated : 'all'} ratings</strong>. Download a backup first.
          </p>
          <label style={{ fontSize: 13 }}>Type <code>RESET</code> to confirm:{' '}
            <input value={text} onChange={(e) => setText(e.target.value)} style={{ width: 90 }} autoComplete="off" />
          </label>
          <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
            <button onClick={reset} disabled={text !== 'RESET' || busy} style={{ color: 'var(--danger)' }}>{busy ? 'Resetting…' : 'Reset distribution'}</button>
            <button onClick={() => { setOpen(false); setText('') }} disabled={busy}>Cancel</button>
          </div>
        </div>
      )}
      {info && !info.distributed && <span style={{ fontSize: 12, color: 'var(--muted)', marginLeft: 8 }}>Nothing has been handed out.</span>}
      {msg && <div style={{ marginTop: 6, fontSize: 13, color: msgColor(msg) }}>{msg}</div>}
    </DangerCard>
  )
}

// Step 1 of emptying the films (site admin): delete every assignment and rating in every place. The films, the people and the settings stay.
export function ResetAllControl({ apiJson, onDataChanged }) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  async function resetAll() {
    setBusy(true); setMsg('')
    const { ok, data } = await apiJson('/api/admin/db/reset-all', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm: 'RESET ALL' }),
    })
    setBusy(false)
    if (!ok) { setMsg(`Error: ${data?.error || 'Could not delete them'}`); return }
    const d = data.deleted || {}
    setMsg(`Deleted ${d.assignments ?? 0} assignments and ${d.ratings ?? 0} ratings in ${data.places?.length ?? 0} place${data.places?.length === 1 ? '' : 's'}. The films and people are untouched.`)
    setOpen(false); setText('')
    onDataChanged()
  }
  return (
    <DangerCard title="Delete all assignments and ratings">
      <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 6 }}>
        In <strong>every place</strong> (the main contest and all watch parties, closed ones too): deletes every assignment, rating, comment, honorable mention and finalist, so the films can be handed out again. The films, people, roles and settings stay. Do this first if you want to empty the film database.
      </div>
      {!open ? (
        <button onClick={() => { setOpen(true); setMsg('') }} style={{ color: 'var(--danger)' }}>Delete all assignments and ratings…</button>
      ) : (
        <div style={{ border: '1px solid var(--danger-border)', background: 'var(--surface)', borderRadius: 8, padding: 12, maxWidth: 520 }}>
          <p style={{ margin: '0 0 8px', fontSize: 13 }}>
            This permanently deletes <strong>everyone's assignments and ratings in every place</strong>. Download a backup first.
          </p>
          <label style={{ fontSize: 13 }}>Type <code>RESET ALL</code> to confirm:{' '}
            <input value={text} onChange={(e) => setText(e.target.value)} style={{ width: 120 }} autoComplete="off" />
          </label>
          <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
            <button onClick={resetAll} disabled={text !== 'RESET ALL' || busy} style={{ color: 'var(--danger)' }}>{busy ? 'Deleting…' : 'Delete everything'}</button>
            <button onClick={() => { setOpen(false); setText('') }} disabled={busy}>Cancel</button>
          </div>
        </div>
      )}
      {msg && <div style={{ marginTop: 6, fontSize: 13, color: msgColor(msg) }}>{msg}</div>}
    </DangerCard>
  )
}

// Clear the finalists (allowed until a judge has rated).
export function ClearPoolControl({ apiJson, onDataChanged }) {
  const [pool, setPool] = useState(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  async function load() { const { ok, data } = await apiJson('/api/admin/judges-pool'); if (ok) setPool(data) }
  useEffect(() => { load() }, [])
  async function clear() {
    setBusy(true); setMsg('')
    const { ok, data } = await apiJson('/api/admin/judges-pool', { method: 'DELETE' })
    setBusy(false); setOpen(false)
    setMsg(ok ? 'The finalists were cleared.' : `Error: ${data?.error || 'Could not clear the finalists'}`)
    await load(); onDataChanged()
  }
  return (
    <DangerCard title="Clear the finalists">
      <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 6 }}>Removes the finalists and the judges' unrated finalist films so different finalists can be chosen. Not possible once a judge has rated.</div>
      {!open ? (
        <button onClick={() => { setOpen(true); setMsg('') }} disabled={!!pool && !pool.exists} style={{ color: 'var(--danger)' }}>Clear the finalists…</button>
      ) : (
        <span style={{ fontSize: 13 }}>Clear the finalists and the judges' unrated films?{' '}
          <button onClick={clear} disabled={busy} style={{ color: 'var(--danger)' }}>Yes, clear</button>{' '}
          <button onClick={() => setOpen(false)} disabled={busy}>Cancel</button></span>
      )}
      {pool && !pool.exists && <span style={{ fontSize: 12, color: 'var(--muted)', marginLeft: 8 }}>There are no finalists.</span>}
      {msg && <div style={{ marginTop: 6, fontSize: 13, color: msgColor(msg) }}>{msg}</div>}
    </DangerCard>
  )
}

// "Emails to reviewers" / "Emails to judges": how an automatic email is going, with the reason for each
// failure and buttons to send the missing ones, the failed ones, or everyone again. The server says how many
// people should get it (`audience`); `refreshKey` changes when something that queues emails has just happened.
export function NotificationPanel({ apiJson, kind, title, blurb, unsentLabel, refreshKey = 0 }) {
  const [info, setInfo] = useState(null)      // GET /api/admin/notifications
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')

  async function load() {
    const { ok, data } = await apiJson('/api/admin/notifications')
    if (ok) setInfo(data)
  }
  useEffect(() => { load() }, [refreshKey])
  const k = info?.kinds?.[kind]
  const waiting = k?.waiting || 0
  // While emails are still going out, look again every couple of seconds.
  useEffect(() => {
    if (!waiting) return undefined
    const t = setTimeout(load, 2000)
    return () => clearTimeout(t)
  }, [info])

  async function send(only) {
    setBusy(true); setNote('')
    const { ok, data } = await apiJson(`/api/admin/notifications/${kind}/send`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ only }),
    })
    setBusy(false)
    setNote(ok ? (data.queued ? `Sending ${plural(data.queued, 'email', 'emails')}…` : 'Nothing to send.') : `Error: ${data?.error || 'Could not send'}`)
    load()
  }

  if (!info || !k) return null
  const rows = k.sent + k.failed + k.waiting
  const unsent = Math.max(0, (k.audience || 0) - rows)       // people who should get it but have no row yet
  if (rows === 0 && unsent === 0) return null
  const failed = k.people.filter((p) => p.status === 'failed')
  const configured = info.configured
  return (
    <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 12, maxWidth: 700 }}>
      <div style={{ fontWeight: 600, marginBottom: 2 }}>{title}</div>
      <div style={{ fontSize: 13, color: 'var(--muted-2)' }}>{blurb}</div>
      {!configured && <div style={{ fontSize: 13, color: 'var(--warn)', marginTop: 6 }}>Email is not set up (see the People page), so nothing can be sent yet.</div>}
      {rows > 0 && (
        <>
          <progress value={k.sent} max={Math.max(rows, 1)} style={{ width: '100%', maxWidth: 420, display: 'block', margin: '8px 0 4px' }} aria-label="Emails sent" />
          <div style={{ fontSize: 13 }}>
            <strong>{k.sent} sent</strong>
            {k.failed > 0 && <> · <strong style={{ color: 'var(--danger)' }}>{k.failed} failed</strong></>}
            {k.waiting > 0 && <> · {k.waiting} waiting</>}
          </div>
        </>
      )}
      {failed.length > 0 && (
        <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 12, marginTop: 6 }}>
          <tbody>
            {failed.map((p) => <tr key={p.user_id}><td style={{ wordBreak: 'break-all' }}>{p.email}</td><td style={{ color: 'var(--danger)' }}>{p.error}</td></tr>)}
          </tbody>
        </table>
      )}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 8, alignItems: 'center' }}>
        {unsent > 0 && <button className="btn-primary" disabled={busy || !configured} onClick={() => send('unsent')}>{unsentLabel} ({unsent})</button>}
        {k.failed > 0 && <button disabled={busy || !configured} onClick={() => send('failed')}>Send again to the {k.failed} failed</button>}
        {rows > 0 && <button disabled={busy || !configured} onClick={() => { if (window.confirm('Send this email to everyone again? Each person gets a fresh link; their earlier link still works until it is used or expires.')) send('all') }}>Send to everyone again</button>}
        {note && <span style={{ fontSize: 13, color: note.startsWith('Error') ? 'var(--danger)' : 'var(--ok)' }}>{note}</span>}
      </div>
      {k.failed > 0 && <div style={{ fontSize: 12, color: 'var(--muted-2)', marginTop: 6 }}>Fix a wrong address on the People page first, then send again.</div>}
    </div>
  )
}

// Emailed backups: the calling admin's own setting. A backup of the whole database arrives in their inbox as an
// encrypted web page (open it in any browser, type the password, download). The password is never stored by the
// app, only a key made from it, so it can't be shown again.
export function BackupEmailCard({ apiJson }) {
  const [s, setS] = useState(null)
  const [wantOn, setWantOn] = useState(false)
  const [freq, setFreq] = useState('weekly')
  const [pw, setPw] = useState('')
  const [pw2, setPw2] = useState('')
  const [changing, setChanging] = useState(false)
  const [busy, setBusy] = useState('')
  const [note, setNote] = useState('')

  async function load() {
    const { ok, data } = await apiJson('/api/admin/backup-email')
    if (ok) { setS(data); setWantOn(data.enabled); setFreq(data.frequency) }
  }
  useEffect(() => { load() }, [])
  if (!s) return null

  const showPassword = !s.password_set || changing
  const when = (iso) => new Date(iso).toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })

  async function save() {
    setNote('')
    if (showPassword && (pw || wantOn) && !s.password_set && !pw) { setNote('Error: set a backup password first.'); return }
    if (pw) {
      if (pw.length < 12) { setNote('Error: the backup password must be at least 12 characters.'); return }
      if (pw !== pw2) { setNote('Error: the two passwords are not the same.'); return }
    }
    setBusy('save')
    const body = { enabled: wantOn, frequency: freq, ...(pw ? { password: pw } : {}) }
    const { ok, data } = await apiJson('/api/admin/backup-email', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    setBusy('')
    if (!ok) { setNote(`Error: ${data?.error || 'Could not save'}`); return }
    setPw(''); setPw2(''); setChanging(false)
    setS(data); setWantOn(data.enabled); setFreq(data.frequency)
    setNote('Saved.')
  }

  async function sendNow() {
    setBusy('send'); setNote('')
    const { ok, data } = await apiJson('/api/admin/backup-email/send', { method: 'POST' })
    setBusy('')
    if (ok) { setS(data.settings); setNote(`Sent to ${data.to} (${Math.round(data.bytes / 1024)} KB). It can take a minute to arrive.`) }
    else { setNote(`Error: ${data?.error || 'Could not send'}`); load() }
  }

  const input = { width: 240 }
  return (
    <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 12, maxWidth: 720 }}>
      <div style={{ fontWeight: 600, marginBottom: 2 }}>Emailed backups: for you</div>
      <div style={{ fontSize: 13, color: 'var(--muted-2)' }}>
        Get a backup of the whole database in your inbox, protected by a password. This is your own setting; other admins set theirs.
      </div>
      {!s.email_configured && <div style={{ fontSize: 13, color: 'var(--warn)', marginTop: 6 }}>Email is not set up (see the People page), so backups can't be emailed yet.</div>}

      <label style={{ display: 'block', margin: '10px 0 6px', fontSize: 14 }}>
        <input type="checkbox" checked={wantOn} onChange={(e) => setWantOn(e.target.checked)} /> Email me a backup regularly
      </label>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', fontSize: 13 }}>
        <label>How often{' '}
          <select value={freq} onChange={(e) => setFreq(e.target.value)} aria-label="How often">
            <option value="daily">Daily</option><option value="weekly">Weekly</option>
          </select>
        </label>
        {s.enabled && s.next_due_at && <span style={{ color: 'var(--muted-2)' }}>Next one: {when(s.next_due_at)} UTC</span>}
      </div>

      <div style={{ marginTop: 10, fontSize: 13 }}>
        {showPassword ? (
          <>
            <label style={{ display: 'block', marginBottom: 4 }}>Backup password <span style={{ color: 'var(--danger)' }}>{s.password_set ? '(new)' : '(required)'}</span></label>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <input type="password" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="At least 12 characters" autoComplete="new-password" style={input} aria-label="Backup password" />
              <input type="password" value={pw2} onChange={(e) => setPw2(e.target.value)} placeholder="Type it again" autoComplete="new-password" style={input} aria-label="Backup password again" />
              {changing && <button onClick={() => { setChanging(false); setPw(''); setPw2('') }}>Cancel</button>}
            </div>
            <div style={{ fontSize: 12, color: 'var(--muted-2)', marginTop: 4 }}>
              You need this password to open the backup. It is <strong>not</strong> put in the email, and the app keeps only a key made from it, so it can't show it to you again. If you forget it, set a new one.
            </div>
          </>
        ) : (
          <div><span style={{ color: 'var(--ok)' }}>Backup password is set.</span>{' '}<button style={{ fontSize: 12 }} onClick={() => setChanging(true)}>Change password</button></div>
        )}
      </div>

      {s.last_status && (
        <div role="status" style={{ marginTop: 10, padding: '8px 10px', borderRadius: 6, fontSize: 13,
          border: `1px solid ${s.last_status === 'sent' ? 'var(--ok-border)' : 'var(--danger-border)'}`, background: s.last_status === 'sent' ? 'var(--ok-bg)' : 'var(--danger-bg)' }}>
          {s.last_status === 'sent'
            ? <>Last backup: {when(s.last_sent_at)} UTC · {Math.round((s.last_bytes || 0) / 1024)} KB · <strong>sent</strong></>
            : s.password_set
              ? <><strong>The last backup could not be sent:</strong> {s.last_error}</>
              : <><strong>Emailed backups are off.</strong> {s.last_error}</>}
        </div>
      )}

      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 10 }}>
        <button className="btn-primary" onClick={save} disabled={busy === 'save'}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
        <button onClick={sendNow} disabled={busy === 'send' || !s.password_set || !s.email_configured}
          title={!s.password_set ? 'Save a backup password first' : !s.email_configured ? 'Email is not set up' : 'Email yourself a backup right now'}>
          {busy === 'send' ? 'Sending…' : 'Send me one now'}
        </button>
        {!s.password_set && <span style={{ fontSize: 12, color: 'var(--muted)' }}>Save a password first.</span>}
        {note && <span style={{ fontSize: 13, color: note.startsWith('Error') ? 'var(--danger)' : 'var(--ok)' }}>{note}</span>}
      </div>
      <div style={{ fontSize: 12, color: 'var(--muted-2)', marginTop: 8 }}>
        The attachment is an encrypted web page holding the same data as the Download backup button: every person's email address, score and comment.
        Save it, double-click it, type your password, and download the backup file (then use Restore below if you ever need it). It works offline in any current browser.
      </div>
    </div>
  )
}

// What a restore did, shown right after it: the counts before and after, who has to redo what, who no longer has an
// account, the judges' pool, the emails that went out (with their progress) and a message to pass on yourself.
const ROUND = { reviewers: 'Reviewing', judges: 'Judging' }
const POOL_LINE = {
  gone: 'The finalists are no longer in place, so reviewing is open again until they are chosen once more.',
  new: 'The finalists are now in place, so reviewing is closed.',
  changed: 'The finalists are not the same as before.',
}

export function RestoreReport({ apiJson, result }) {
  const [copied, setCopied] = useState(false)
  const r = result.report
  if (!r) {
    return (
      <div role="status" style={{ marginTop: 10, padding: '8px 10px', borderRadius: 6, fontSize: 13, border: '1px solid var(--warn-strong-border)', background: 'var(--warn-bg)' }}>
        {result.report_error || 'The report of what changed could not be made.'} Everyone except you was signed out; they can use “Email me a link” on the sign-in page.
      </div>
    )
  }
  const COUNT_ROWS = [['People', 'people'], ['Films', 'films'], ['Films handed out', 'assignments'], ['Ratings', 'ratings'], ['Finalist films', 'pool']]
  const emails = r.emails || result.emails || {}
  async function copy() {
    try { await navigator.clipboard.writeText(r.message); setCopied(true); setTimeout(() => setCopied(false), 2000) } catch { /* the text is selectable below */ }
  }
  const list = (items) => items.map((f) => `${f.title} (${ROUND[f.round] || f.round})`).join(', ')
  return (
    <div style={{ marginTop: 12, border: '1px solid var(--border)', borderRadius: 8, padding: 12, maxWidth: 760 }}>
      <div style={{ fontWeight: 600, marginBottom: 2 }}>What the restore changed</div>
      <div style={{ fontSize: 13, color: 'var(--muted-2)', marginBottom: 8 }}>
        Restored from the backup made {r.exported_at ? new Date(r.exported_at).toLocaleString() : 'at an unknown time'}. {r.need_new_link ? `${plural(r.need_new_link, 'person was', 'people were')} signed out and need a new sign-in link.` : 'Nobody else needed a new link.'}
      </div>

      <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13, marginBottom: 10 }}>
        <thead><tr><th></th><th>Before</th><th>After</th></tr></thead>
        <tbody>
          {COUNT_ROWS.map(([label, key]) => (
            <tr key={key}><td>{label}</td><td>{r.counts.before[key]}</td><td>{r.counts.after[key]}</td></tr>
          ))}
        </tbody>
      </table>

      <div style={{ fontSize: 13, marginBottom: 8 }}>
        {emails.queued ? <><strong>{plural(emails.queued, 'email is', 'emails are')} being sent</strong>, each with the person's own sign-in link and only what applies to them (progress below).</>
          : emails.skipped === 'not_configured' ? <span style={{ color: 'var(--warn)' }}>Email is not set up, so nothing was sent. Pass on the message below.</span>
          : <>No emails were sent (you chose not to). Pass on the message below.</>}
      </div>

      {r.lost.length > 0 && (
        <div style={{ marginBottom: 8 }}>
          <div style={{ fontWeight: 600, fontSize: 13 }}>Have to rate again ({plural(r.lost.length, 'person', 'people')})</div>
          <div style={{ fontSize: 12, color: 'var(--muted-2)' }}>These ratings were made after the backup. They still hold the films, so they can redo them.</div>
          {r.lost.map((p) => <div key={p.email} style={{ fontSize: 13 }}><strong style={{ wordBreak: 'break-all' }}>{p.email}</strong>: {list(p.films)}</div>)}
        </div>
      )}
      {r.changed.length > 0 && (
        <div style={{ marginBottom: 8 }}>
          <div style={{ fontWeight: 600, fontSize: 13 }}>Scores that went back to an earlier version ({plural(r.changed.length, 'person', 'people')})</div>
          {r.changed.map((p) => (
            <div key={p.email} style={{ fontSize: 13 }}><strong style={{ wordBreak: 'break-all' }}>{p.email}</strong>: {p.films.map((f) => `${f.title} (${ROUND[f.round] || f.round}, total ${f.before} → ${f.after}${f.before === f.after ? ', comment or a category differs' : ''})`).join('; ')}</div>
          ))}
        </div>
      )}
      {r.missing_people.length > 0 && (
        <div style={{ marginBottom: 8 }}>
          <div style={{ fontWeight: 600, fontSize: 13, color: 'var(--danger)' }}>No longer have an account ({plural(r.missing_people.length, 'person', 'people')})</div>
          <div style={{ fontSize: 12, color: 'var(--muted-2)' }}>They were added after the backup. Add them again on the People page; their earlier ratings are gone.</div>
          {r.missing_people.map((p) => <div key={p.email} style={{ fontSize: 13 }}><span style={{ wordBreak: 'break-all' }}>{p.email}</span> ({plural(p.ratings, 'rating', 'ratings')} lost)</div>)}
        </div>
      )}
      {r.locked_lost > 0 && <div style={{ fontSize: 13, marginBottom: 6 }}>{plural(r.locked_lost, 'reviewing rating', 'reviewing ratings')} could not be asked for again, because reviewing is closed.</div>}
      {r.films_gone > 0 && <div style={{ fontSize: 13, marginBottom: 6 }}>{plural(r.films_gone, 'rating belongs', 'ratings belong')} to films that are not in the backup.</div>}
      {r.ratings_back > 0 && <div style={{ fontSize: 13, marginBottom: 6 }}>{plural(r.ratings_back, 'rating', 'ratings')} came back from the backup that were not there before.</div>}
      {POOL_LINE[r.pool] && <div style={{ fontSize: 13, marginBottom: 6 }}>{POOL_LINE[r.pool]}</div>}
      {r.backup_off.length > 0 && (
        <div style={{ fontSize: 13, marginBottom: 6 }}>
          Emailed backups were switched off for {r.backup_off.join(', ')}. Each needs to set the password again under Exports and safety.
        </div>
      )}
      {r.notifications_kept > 0 && <div style={{ fontSize: 12, color: 'var(--muted-2)', marginBottom: 6 }}>{plural(r.notifications_kept, 'earlier automatic email is', 'earlier automatic emails are')} still marked as sent, so the pages won't offer them again.</div>}
      {!r.lost.length && !r.changed.length && !r.missing_people.length && r.pool !== 'gone' && r.pool !== 'new' && r.pool !== 'changed' && <div style={{ fontSize: 13, marginBottom: 6, color: 'var(--ok)' }}>Nobody lost any ratings.</div>}

      <div style={{ marginTop: 10 }}>
        <div style={{ fontWeight: 600, fontSize: 13 }}>A message you can pass on</div>
        <textarea readOnly value={r.message} rows={Math.min(10, r.message.split('\n').length + 2)} style={{ width: '100%', boxSizing: 'border-box', fontSize: 13, margin: '4px 0' }} aria-label="Message to pass on" onFocus={(e) => e.target.select()} />
        <button onClick={copy}>{copied ? 'Copied' : 'Copy the message'}</button>
      </div>

      {emails.queued ? <div style={{ marginTop: 12 }}><NotificationPanel apiJson={apiJson} kind="restored" title="Emails after the restore" blurb="One email for each person with a role: their own sign-in link and what they need to redo." unsentLabel="Send" /></div> : null}
    </div>
  )
}


// ---------------------------------------------------------------------------
// Settings: site-wide choices the admin can change
// ---------------------------------------------------------------------------

export function SettingsTab({ apiJson, onChanged = () => {} }) {
  const { isMain, link, name } = usePlace()
  const [settings, setSettings] = useState(null)
  const [count, setCount] = useState('')
  const [reviews, setReviews] = useState('2')            // the reviewers-per-film box: a number, or "everyone"
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  function take(data) {
    setSettings(data); setCount(String(data.finalist_count)); setReviews(String(data.reviews_per_film)); onChanged(data)
  }
  async function load() {
    const { ok, data } = await apiJson('/api/admin/settings')
    if (ok) take(data); else setMsg(`Error: ${data?.error || 'Could not load the settings'}`)
  }
  useEffect(() => { load() }, [])
  async function save(body) {
    setBusy(true); setMsg('')
    let { ok, data } = await apiJson('/api/admin/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    if (!ok && data?.code === 'judges_would_leave') {
      // Switching judging off removes the judge role: say who is affected and only go on if the host agrees.
      const lines = []
      if (data.leaving.length) lines.push(`${data.leaving.length === 1 ? 'This person has' : 'These people have'} no other role and will leave ${name}:\n  ${data.leaving.join('\n  ')}`)
      if (data.keeping.length) lines.push(`${data.keeping.length === 1 ? 'This person keeps their' : 'These people keep their'} other roles and only lose the judge role:\n  ${data.keeping.join('\n  ')}`)
      if (window.confirm(`Switching judging off removes the judge role from everyone who has it.\n\n${lines.join('\n\n')}\n\nTheir ratings stay. Switch judging off?`)) {
        ;({ ok, data } = await apiJson('/api/admin/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...body, confirm_remove_judges: true }) }))
      } else { setBusy(false); setMsg('Judging is still on.'); return }
    }
    setBusy(false)
    if (ok) { take(data); setMsg('Saved.') } else setMsg(`Error: ${data?.error || 'Could not save'}`)
  }
  if (!settings) return <p style={{ color: 'var(--muted)' }}>{msg || 'Loading…'}</p>
  const n = Number(count)
  const valid = Number.isInteger(n) && n >= 1 && n <= 1000
  const r = reviews === 'everyone' ? 'everyone' : Number(reviews)
  const reviewsValid = r === 'everyone' || (Number.isInteger(r) && r >= 1 && r <= 100)
  const box = { border: '1px solid var(--border)', borderRadius: 8, padding: 12 }
  const hint = { fontSize: 13, color: 'var(--muted-2)', marginBottom: 8 }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18, maxWidth: 640 }}>
      {msg && <div style={{ fontSize: 13, color: msgColor(msg) }}>{msg}</div>}

      <div style={box}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>Reviewers per film</div>
        {(
          <>
            <div style={hint}>
              How many different reviewers each film is given when you hand the films out (Progress and Pooling). Choose <em>everyone</em> to have every reviewer
              rate every film: the number is fixed at the moment the films are handed out. After that you can't change it here: use <em>Hand out to more reviewers</em> on
              Progress and Pooling to raise it (until the finalists are chosen), or reset the distribution to start over.
            </div>
            <label style={{ fontSize: 14 }}>Reviewers per film:{' '}
              <select value={reviews === 'everyone' ? 'everyone' : 'number'} onChange={(e) => setReviews(e.target.value === 'everyone' ? 'everyone' : (settings.reviews_per_film === 'everyone' ? '2' : String(settings.reviews_per_film)))}>
                <option value="number">a number</option>
                <option value="everyone">everyone</option>
              </select>
            </label>{' '}
            {reviews !== 'everyone' && <input type="number" min="1" max="100" value={reviews} onChange={(e) => setReviews(e.target.value)} style={{ width: 70 }} aria-label="Reviewers per film" />}{' '}
            <button className="btn-primary" onClick={() => save({ reviews_per_film: r })} disabled={busy || !reviewsValid || r === settings.reviews_per_film}>Save</button>
          </>
        )}
      </div>

      <div style={box}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>The judging round</div>
        {isMain ? (
          <div style={{ fontSize: 14 }}>The main contest always has a judging round, with finalists chosen from the reviewers' scores.</div>
        ) : (
          <>
            <div style={hint}>
              With the judging round on, once every film is reviewed you choose finalists and give them to your judges. With it off, {name} is just the reviewing
              round: the films are ranked by the reviewers' average, there are no finalists and no judges' emails. You can switch it off until the first finalist
              is confirmed (clear the finalists first if you already chose some), and switch it on again any time. Switching it off takes the judge role away from everyone who has it (you are asked first; someone who is only a judge leaves the party, and their ratings stay), and nobody can be made a judge while it is off.
            </div>
            <label style={{ fontSize: 14 }}>
              <input type="checkbox" checked={settings.judging_enabled} disabled={busy} onChange={(e) => save({ judging_enabled: e.target.checked })} />{' '}
              This party has a judging round
            </label>
          </>
        )}
      </div>

      {!isMain && (
        <div style={box}>
          <div style={{ fontWeight: 600, marginBottom: 6 }}>Films</div>
          <div style={hint}>
            Which films {name} rates. <em>Only the main contest's finalists</em> uses the films the main contest chose, exactly as they are when you hand the films out (a later change
            there does not move this party). It can be changed until the films are handed out; after that reset the hand-out first.
          </div>
          <label style={{ fontSize: 14, display: 'block' }}>
            <input type="radio" name="film-scope" checked={settings.film_scope !== 'finalists'} disabled={busy} onChange={() => save({ film_scope: 'all' })} /> All the films
          </label>
          <label style={{ fontSize: 14, display: 'block' }}>
            <input type="radio" name="film-scope" checked={settings.film_scope === 'finalists'} disabled={busy} onChange={() => save({ film_scope: 'finalists' })} /> Only the main contest's finalists
          </label>
        </div>
      )}

      {!isMain && (
        <div style={box}>
          <div style={{ fontWeight: 600, marginBottom: 6 }}>Participants' screen</div>
          <div style={hint}>
            A <strong>participant</strong> is a guest at {name} who scores each film from their phone while it plays on the big screen. They are handed films, rated and counted exactly like reviewers,
            but their screen puts the scores first and has a <em>Show the film</em> switch. Choose how that switch starts; each participant can change it for themselves.
          </div>
          <label style={{ fontSize: 14 }}>
            <input type="checkbox" checked={!!settings.participants_start_with_film} disabled={busy} onChange={(e) => save({ participants_start_with_film: e.target.checked })} />{' '}
            Start with the film shown on participants' screens
          </label>
        </div>
      )}

      {settings.judging_enabled && (
        <div style={box}>
          <div style={{ fontWeight: 600, marginBottom: 6 }}>Number of finalists</div>
          <div style={hint}>
            How many films go on to the judges. The cut-off line on the ranking is drawn below this many films, and the finalists preview starts with it.
          </div>
          <label style={{ fontSize: 14 }}>Finalists:{' '}
            <input type="number" min="1" max="1000" value={count} onChange={(e) => setCount(e.target.value)} style={{ width: 80 }} />
          </label>{' '}
          <button className="btn-primary" onClick={() => save({ finalist_count: n })} disabled={busy || !valid || n === settings.finalist_count}>Save</button>
        </div>
      )}

      <div style={box}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>Watch time remaining</div>
        <div style={hint}>
          Reviewers and judges see how much film time is left, at the end of their "rated" progress bar (for example "about 2 h 40 min left"):
          the running times, from archive.org, of the films they haven't rated yet. Films with no known running time are counted, not timed.
          {isMain && <> Look up the missing running times on the <a href={link('#/admin/films')}>Films</a> page.</>} Turning this off hides the figure for everyone{!isMain && ' in this party'} and loses nothing.
        </div>
        <label style={{ fontSize: 14 }}>
          <input type="checkbox" checked={settings.watch_time_enabled} disabled={busy} onChange={(e) => save({ watch_time_enabled: e.target.checked })} />{' '}
          Show the time left to reviewers and judges
        </label>
      </div>

      {isMain && <SiteSettingsCards apiJson={apiJson} />}
    </div>
  )
}

// Settings (site admin): how emailed sign-in links work, and the Defaults that new watch parties, new people and imports start from.
// A change affects only what is made or sent afterwards.
const DAY_CHOICES = [1, 2, 3, 4, 5, 6, 7]

function SiteSettingsCards({ apiJson }) {
  const [saved, setSaved] = useState(null)       // what the server holds
  const [draft, setDraft] = useState(null)       // what the page shows
  const [msg, setMsg] = useState({})             // card -> message
  const [busy, setBusy] = useState('')
  async function load() {
    const { ok, data } = await apiJson('/api/admin/site-settings')
    if (ok) { setSaved(data); setDraft(data) } else setMsg({ links: `Error: ${data?.error || 'Could not load the site settings'}` })
  }
  useEffect(() => { load() }, [])
  if (!draft) return msg.links ? <div style={{ fontSize: 13, color: 'var(--danger)' }}>{msg.links}</div> : null
  const set = (key, value) => setDraft({ ...draft, [key]: value })
  async function saveCard(card, keys) {
    const body = {}
    keys.forEach((k) => { if (draft[k] !== saved[k]) body[k] = draft[k] })
    if (!Object.keys(body).length) { setMsg({ ...msg, [card]: 'Nothing to save.' }); return }
    setBusy(card); setMsg({ ...msg, [card]: '' })
    const { ok, data } = await apiJson('/api/admin/site-settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    setBusy('')
    if (ok) { setSaved(data); setDraft(data); setMsg({ ...msg, [card]: 'Saved.' }) } else setMsg({ ...msg, [card]: `Error: ${data?.error || 'Could not save'}` })
  }
  const box = { border: '1px solid var(--border)', borderRadius: 8, padding: 12 }
  const hint = { fontSize: 13, color: 'var(--muted-2)', marginBottom: 8 }
  const row = { margin: '6px 0', fontSize: 14 }
  const LINK_KEYS = ['site_email_link_type', 'site_email_link_days', 'site_reusable_link_days']
  const DEFAULT_KEYS = ['site_new_party_reviews_per_film', 'site_new_party_judging', 'site_new_party_member_cap', 'site_new_party_finalist_count',
    'site_new_party_watch_time', 'site_first_role_main', 'site_first_role_party', 'site_add_action', 'site_import_lookup']
  const dirty = (keys) => keys.some((k) => draft[k] !== saved[k])
  const reviews = draft.site_new_party_reviews_per_film
  const saveRow = (card, keys, what) => (
    <div style={{ marginTop: 10 }}>
      <button className="btn-primary" onClick={() => saveCard(card, keys)} disabled={busy === card || !dirty(keys)}>{busy === card ? 'Saving…' : `Save ${what}`}</button>
      {msg[card] && <span style={{ marginLeft: 10, fontSize: 13, color: msg[card].startsWith('Error') ? 'var(--danger)' : 'var(--ok)' }}>{msg[card]}</span>}
    </div>
  )
  return (
    <>
      <div style={box}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>Sign-in links</div>
        <div style={hint}>
          How the links people are emailed work. A <em>one-time</em> link works once; a <em>reusable</em> one can be used again and again until it expires, so people who review
          in batches don't need a new link each time (a forwarded or stolen email then works for those days, not once). <strong>Administrators always get one-time links</strong>,
          whatever you choose here. Links never last more than 7 days. A change applies to links sent afterwards.
        </div>
        <div style={row}>
          <label>Emailed links are{' '}
            <select value={draft.site_email_link_type} onChange={(e) => set('site_email_link_type', e.target.value)}>
              <option value="one_time">one-time (works once)</option><option value="reusable">reusable (until they expire)</option>
            </select>
          </label>
        </div>
        <div style={row}>
          <label>An emailed link stays valid for{' '}
            <select value={draft.site_email_link_days} onChange={(e) => set('site_email_link_days', Number(e.target.value))}>
              {DAY_CHOICES.map((n) => <option key={n} value={n}>{n} day{n === 1 ? '' : 's'}</option>)}
            </select>
          </label>
          <span style={{ fontSize: 12, color: 'var(--muted-2)' }}> (this covers the "films are ready" emails and "Email me a link" too)</span>
        </div>
        <div style={row}>
          <label>A link you make by hand (People → Manage → New link) starts at{' '}
            <select value={draft.site_reusable_link_days} onChange={(e) => set('site_reusable_link_days', Number(e.target.value))}>
              {DAY_CHOICES.map((n) => <option key={n} value={n}>{n} day{n === 1 ? '' : 's'}</option>)}
            </select>
          </label>
          <span style={{ fontSize: 12, color: 'var(--muted-2)' }}> (you can still pick any date per person)</span>
        </div>
        {saveRow('links', LINK_KEYS, 'the link settings')}
      </div>

      <div style={box}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>Defaults</div>
        <div style={hint}>The starting values that new things copy. Changing one never alters anything that already exists: it only changes what you are offered, or what a new party starts with.</div>

        <div style={{ fontWeight: 600, fontSize: 13, marginTop: 8 }}>New watch parties start with</div>
        <div style={row}>
          <label>Reviewers per film{' '}
            <select value={reviews === 'everyone' ? 'everyone' : 'number'} onChange={(e) => set('site_new_party_reviews_per_film', e.target.value === 'everyone' ? 'everyone' : 2)}>
              <option value="number">a number</option><option value="everyone">everyone</option>
            </select>
          </label>{' '}
          {reviews !== 'everyone' && <input type="number" min="1" max="100" value={reviews} onChange={(e) => set('site_new_party_reviews_per_film', Number(e.target.value))} style={{ width: 70 }} aria-label="Default reviewers per film" />}
        </div>
        <div style={row}><label><input type="checkbox" checked={draft.site_new_party_judging} onChange={(e) => set('site_new_party_judging', e.target.checked)} /> A judging round</label></div>
        <div style={row}><label>People allowed{' '}<input type="number" min="1" max="1000" value={draft.site_new_party_member_cap} onChange={(e) => set('site_new_party_member_cap', Number(e.target.value))} style={{ width: 80 }} aria-label="Default people allowed" /></label></div>
        <div style={row}><label>Number of finalists{' '}<input type="number" min="1" max="1000" value={draft.site_new_party_finalist_count} onChange={(e) => set('site_new_party_finalist_count', Number(e.target.value))} style={{ width: 80 }} aria-label="Default number of finalists" /></label></div>
        <div style={row}><label><input type="checkbox" checked={draft.site_new_party_watch_time} onChange={(e) => set('site_new_party_watch_time', e.target.checked)} /> Show the watch time left</label></div>

        <div style={{ fontWeight: 600, fontSize: 13, marginTop: 12 }}>Adding a person</div>
        <div style={row}>
          <label>In the main contest, tick first{' '}
            <select value={draft.site_first_role_main} onChange={(e) => set('site_first_role_main', e.target.value)}><option value="reviewer">Reviewer</option><option value="judge">Judge</option></select>
          </label>
        </div>
        <div style={row}>
          <label>In a watch party, tick first{' '}
            <select value={draft.site_first_role_party} onChange={(e) => set('site_first_role_party', e.target.value)}>
              <option value="reviewer">Reviewer</option><option value="participant">Participant</option><option value="judge">Judge</option><option value="host">Host</option>
            </select>
          </label>
        </div>
        <div style={row}>
          <label>What happens when you add someone{' '}
            <select value={draft.site_add_action} onChange={(e) => set('site_add_action', e.target.value)}>
              <option value="nothing">just add the account</option><option value="email">email them a sign-in link</option><option value="show_link">show me a link to pass on</option>
            </select>
          </label>
        </div>

        <div style={{ fontWeight: 600, fontSize: 13, marginTop: 12 }}>Importing films</div>
        <div style={row}><label><input type="checkbox" checked={draft.site_import_lookup} onChange={(e) => set('site_import_lookup', e.target.checked)} /> Look up missing titles and running times after an import</label></div>
        {saveRow('defaults', DEFAULT_KEYS, 'the defaults')}
      </div>
    </>
  )
}

// Data -> Activity: who did what and when (sign-ins and every privileged action). The site admin sees the whole site, a watch
// party's host sees that party. Searchable, filterable by action, and downloadable.
const ACTION_WORDS = {
  signin: 'Signed in', signin_failed: 'Sign-in refused', signin_refused: 'Sign-in not allowed', user_invited: 'Added a person', link_emailed: 'Emailed a link',
  login_link_issued: 'Made a reusable link', login_link_expiry_changed: 'Changed a link\'s expiry', login_link_cancelled: 'Cancelled a link',
  roles_set: 'Changed roles', database_restored: 'Restored a backup', films_emptied: 'Emptied the films', reset_all: 'Deleted all assignments and ratings',
  films_imported: 'Imported films', film_lengths_lookup_started: 'Started the running-time lookup', backup_email_settings: 'Changed emailed backups',
  backup_email_sent_now: 'Emailed a backup now', party_created: 'Created a party', party_updated: 'Changed a party', party_closed: 'Closed a party',
  party_reopened: 'Reopened a party', party_deleted: 'Deleted a party', member_added: 'Added a member', member_roles_set: 'Changed a member\'s roles',
  member_removed: 'Removed a member', emails_sent: 'Sent emails', settings_changed: 'Changed settings', films_handed_out: 'Handed out the films',
  hand_out_reset: 'Reset the hand-out', film_assigned: 'Gave someone a film', film_unassigned: 'Took a film off someone', finalists_confirmed: 'Confirmed the finalists',
  site_settings_changed: 'Changed the site settings', film_check_started: 'Checked the films with archive.org', films_handed_out_to_more: 'Handed the films out to more reviewers',
  finalists_edited: 'Edited the finalists', finalists_given_to_judges: 'Gave the finalists to the judges', finalists_cleared: 'Cleared the finalists',
}
const describeAction = (a) => ACTION_WORDS[a] || a.replace(/_/g, ' ')
const describeDetail = (d) => (d ? Object.entries(d).filter(([, v]) => v !== null && v !== undefined && v !== '').map(([k, v]) => `${k.replace(/_/g, ' ')}: ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ') : '')

export function ActivityTab({ apiJson }) {
  const { api } = usePlace()
  const LIMIT = 50
  const [form, setForm] = useState({ q: '', action: '' })
  const [applied, setApplied] = useState({ q: '', action: '' })
  const [entries, setEntries] = useState(null)
  const [total, setTotal] = useState(0)
  const [actions, setActions] = useState([])
  const [retention, setRetention] = useState(null)
  const [error, setError] = useState('')
  const qs = (o, extra = '') => `q=${encodeURIComponent(o.q)}&action=${encodeURIComponent(o.action)}${extra}`
  async function load(filters, offset) {
    const { ok, data } = await apiJson(`/api/admin/activity?${qs(filters, `&limit=${LIMIT}&offset=${offset}`)}`)
    if (!ok) { setError(data?.error || 'Could not load the activity'); return }
    setError('')
    setTotal(data.total); setActions(data.actions); setRetention(data.retention_days)
    setEntries((cur) => (offset === 0 || !cur ? data.entries : [...cur, ...data.entries]))
  }
  useEffect(() => { setEntries(null); load(applied, 0) }, [applied])
  return (
    <div>
      <form onSubmit={(e) => { e.preventDefault(); setApplied({ ...form }) }} style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 12 }}>
        <input value={form.q} onChange={(e) => setForm({ ...form, q: e.target.value })} placeholder="Search person, action or detail" aria-label="Search" style={{ minWidth: 240 }} />
        <select value={form.action} onChange={(e) => { const next = { ...form, action: e.target.value }; setForm(next); setApplied(next) }} aria-label="Action">
          <option value="">All actions</option>
          {actions.map((a) => <option key={a} value={a}>{describeAction(a)}</option>)}
        </select>
        <button type="submit">Search</button>
        <a href={api(`/api/admin/activity.csv?${qs(applied)}`)} style={{ marginLeft: 'auto', fontSize: 13 }}>Download CSV</a>
      </form>
      {error ? <p role="alert" style={{ color: 'var(--danger)' }}>{error}</p> : null}
      {entries === null ? <p style={{ color: 'var(--muted)' }}>Loading…</p> : entries.length === 0 ? <p style={{ color: 'var(--muted)' }}>Nothing recorded{applied.q || applied.action ? ' for that search' : ' yet'}.</p> : (
        <div style={{ overflowX: 'auto' }}>
          <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
            <thead><tr><th>When</th><th>Who</th><th>What</th><th>About</th><th>Details</th><th>From</th></tr></thead>
            <tbody>
              {entries.map((e) => (
                <tr key={e.id}>
                  <td style={{ whiteSpace: 'nowrap' }}>{new Date(e.at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</td>
                  <td>{e.actor || <span style={{ color: 'var(--muted)' }}>unknown</span>}</td>
                  <td><strong>{describeAction(e.action)}</strong></td>
                  <td>{e.target || ''}</td>
                  <td style={{ color: 'var(--muted-2)', maxWidth: 320, wordBreak: 'break-word' }}>{describeDetail(e.detail)}</td>
                  <td style={{ color: 'var(--muted)', whiteSpace: 'nowrap' }} title={e.agent || ''}>{e.ip || ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginTop: 10, fontSize: 13, color: 'var(--muted)' }}>
        {entries && entries.length < total ? <button onClick={() => load(applied, entries.length)}>Show more</button> : null}
        {entries ? <span>{entries.length} of {total}</span> : null}
        {retention ? <span>Entries are kept for about {Math.round(retention / 30)} months. Links, passwords and comments are never recorded.</span> : null}
      </div>
    </div>
  )
}


// ---------------------------------------------------------------------------
// Films: which films can archive.org actually play?
// ---------------------------------------------------------------------------

const CHECK_WORDS = {
  missing: 'not on archive.org (removed, or the link is wrong)',
  dark: 'hidden by archive.org',
  restricted: 'only for signed-in or borrowing visitors',
  no_video: 'no video file',
  unreachable: "archive.org couldn't be asked: check again",
}

export function FilmCheck({ apiJson, jobStatus, onStart }) {
  const [result, setResult] = useState(null)
  const [msg, setMsg] = useState('')
  const running = jobStatus?.state === 'running'
  async function load() { const { ok, data } = await apiJson('/api/admin/films/check'); if (ok) setResult(data) }
  useEffect(() => { load() }, [])
  // when a check we started finishes, show what it found
  const watching = useRef(false)
  useEffect(() => {
    if (running && jobStatus.kind === 'check') watching.current = true
    else if (!running && watching.current) { watching.current = false; load() }
  }, [running])
  async function start(onlyUnchecked) {
    setMsg('')
    const { ok, data } = await apiJson('/api/admin/films/check', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ only_unchecked: onlyUnchecked }) })
    if (!ok) setMsg(`Error: ${data?.error || 'Could not start the check'}`)
    await onStart()
  }
  if (!result) return null
  const c = result.counts || {}
  const total = Object.values(c).reduce((a, b) => a + b, 0)
  const unchecked = c.unchecked || 0
  return (
    <div style={{ fontSize: 14, border: '1px solid var(--border)', borderRadius: 8, padding: 12 }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <strong>Can archive.org play the films?</strong>
        <button onClick={() => start(false)} disabled={running} title="Asks archive.org about every film">Check the films with archive.org</button>
        {unchecked > 0 && unchecked < total && <button onClick={() => start(true)} disabled={running}>Check only the {unchecked} not checked yet</button>}
      </div>
      {msg && <div style={{ fontSize: 13, color: msgColor(msg), marginTop: 6 }}>{msg}</div>}
      {result.last_checked_at ? (
        <div style={{ marginTop: 6, fontSize: 13, color: 'var(--muted)' }}>
          Last checked {new Date(`${result.last_checked_at.replace(' ', 'T')}Z`).toLocaleString()}: <strong>{c.ok || 0}</strong> of {total} can be played
          {result.problems.length ? <>, <strong>{result.problems.length}</strong> cannot.</> : '.'}{unchecked > 0 && ` ${unchecked} not checked yet.`}
        </div>
      ) : <div style={{ marginTop: 6, fontSize: 13, color: 'var(--muted)' }}>Not checked yet. Reviewers see a clear message instead of an empty player for any film on this list, and can still score it.</div>}
      {result.problems.length > 0 && (
        <table className="grid-table" style={{ marginTop: 8, fontSize: 13, tableLayout: 'auto' }}>
          <thead><tr><th>film</th><th>what archive.org says</th></tr></thead>
          <tbody>
            {result.problems.map((p) => (
              <tr key={p.identifier}>
                <td><a href={`https://archive.org/details/${encodeURIComponent(p.identifier)}`} target="_blank" rel="noreferrer">{p.title || p.identifier}</a> <span style={{ color: 'var(--muted)' }}>({p.identifier})</span></td>
                <td>{CHECK_WORDS[p.status] || p.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
