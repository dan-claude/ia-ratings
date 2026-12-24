// Watch parties: the switcher and banner, the site admin's list of parties, and a host's People page.
import { useEffect, useRef, useState } from 'react'
import { MAIN, hashFor, usePlace } from './place.js'

const JSON_HEADERS = { 'Content-Type': 'application/json' }
const msgColor = (msg) => (msg.startsWith('Error') ? 'var(--danger)' : 'var(--ok)')
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`
const ROLE_LABEL = { host: 'Host', reviewer: 'Reviewer', participant: 'Participant', judge: 'Judge' }

// Which place am I looking at? Only shown to someone who has more than one.
export function PlaceSwitcher({ places, party, onChange }) {
  if (!places || places.length < 2) return null
  return (
    <label style={{ fontSize: 14, display: 'inline-flex', gap: 6, alignItems: 'center' }}>
      <span style={{ color: 'var(--muted)' }}>Place</span>
      <select value={places.some((p) => p.party_id === party) ? party : ''} onChange={(e) => onChange(Number(e.target.value))} aria-label="Place">
        {!places.some((p) => p.party_id === party) && <option value="" disabled>{party === MAIN ? 'Main contest' : `Party ${party}`}</option>}
        {places.map((p) => <option key={p.party_id} value={p.party_id}>{p.name}{p.status === 'closed' ? ' (closed)' : ''}</option>)}
      </select>
    </label>
  )
}

// A strip that says which watch party this is, and when it is closed or being run by a site admin.
export function PlaceBanner({ name, isMain, closed, actingAsAdmin }) {
  if (isMain) return null
  return (
    <div>
      <div className="banner party">
        <strong>{name}</strong>
        <span style={{ color: 'var(--muted)' }}>Watch party</span>
        {closed && <span className="pill warn">Closed</span>}
      </div>
      {actingAsAdmin && (
        <div role="status" className="banner" style={{ marginTop: 8, borderColor: 'var(--info-border)', background: 'var(--info-bg)', fontSize: 14 }}>
          <span>You are acting as admin of <b>{name}</b>. Everything you do here applies to this party only.</span>
        </div>
      )}
      {closed && (
        <div role="status" className="banner closed" style={{ marginTop: 8, fontSize: 14 }}>
          <span><b>This watch party is closed.</b> It can be looked at and downloaded from, but nothing can be changed until the site admin reopens it.</span>
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Set up -> Watch parties (the site admin)
// ---------------------------------------------------------------------------

export function WatchPartiesTab({ apiJson }) {
  const [parties, setParties] = useState(null)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [form, setForm] = useState({ name: '', event_date: '', host_email: '', member_cap: '100', judging_enabled: true, film_scope: 'all' })
  const [editing, setEditing] = useState(null)            // { id, name, event_date, member_cap }
  const [deleting, setDeleting] = useState(null)          // { id, typed }

  async function load() {
    const { ok, data } = await apiJson('/api/parties')
    if (!ok) { setMsg(`Error: ${data?.error || 'Could not load the watch parties'}`); return }
    setParties(data.parties)
    const d = data.defaults
    if (d) {                                   // the form starts from the Defaults in Settings (and the main contest's finalists, if it has them)
      start.current = { ...start.current, member_cap: String(d.member_cap), judging_enabled: !!d.judging_enabled, film_scope: d.film_scope }
      setMainHasFinalists(!!d.main_has_finalists)
      if (!defaultsApplied) { setForm((f) => ({ ...f, ...start.current, name: f.name, event_date: f.event_date, host_email: f.host_email })); setDefaultsApplied(true) }
    }
  }
  // The form starts from the Defaults in Settings (people allowed, judging round); changing a default changes only this starting point.
  const start = useRef({ name: '', event_date: '', host_email: '', member_cap: '100', judging_enabled: true, film_scope: 'all' })
  const [mainHasFinalists, setMainHasFinalists] = useState(false)
  const [defaultsApplied, setDefaultsApplied] = useState(false)
  useEffect(() => { load() }, [])

  async function create(e) {
    e.preventDefault()
    setBusy(true); setMsg('')
    const body = {
      name: form.name, event_date: form.event_date || undefined, host_email: form.host_email || undefined,
      member_cap: Number(form.member_cap), judging_enabled: form.judging_enabled, film_scope: form.film_scope,
    }
    const { ok, data } = await apiJson('/api/parties', { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify(body) })
    setBusy(false)
    if (!ok) { setMsg(`Error: ${data?.error || 'Could not create the party'}`); return }
    setMsg(`Created “${data.party.name}”.${data.party.hosts.length ? ` ${data.party.hosts[0]} is its host. Nothing was emailed: open the party's People page to email them a sign-in link.` : ' It has no host yet: open it and add one on its People page.'}`)
    setForm({ ...start.current })
    await load()
  }

  async function act(id, what, init) {
    setMsg('')
    const { ok, data } = await apiJson(`/api/parties/${id}${what}`, init)
    if (!ok) { setMsg(`Error: ${data?.error || 'That did not work'}`); return false }
    await load()
    return true
  }

  async function saveEdit() {
    const { id, name, event_date, member_cap } = editing
    const ok = await act(id, '', { method: 'PATCH', headers: JSON_HEADERS, body: JSON.stringify({ name, event_date, member_cap: Number(member_cap) }) })
    if (ok) { setEditing(null); setMsg('Saved.') }
  }

  async function remove() {
    const p = parties.find((x) => x.id === deleting.id)
    const ok = await act(p.id, '', { method: 'DELETE', headers: JSON_HEADERS, body: JSON.stringify({ confirm: deleting.typed }) })
    if (ok) { setDeleting(null); setMsg(`Deleted “${p.name}”.`) }
  }

  const watch = (parties || []).filter((p) => !p.is_main)
  return (
    <div style={{ maxWidth: 860 }}>
      <form onSubmit={create} style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 12, marginBottom: 14 }}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>Create a watch party</div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' }}>
          <input required placeholder="Name (e.g. Friday watch party)" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} style={{ width: 240 }} aria-label="Party name" maxLength={80} />
          <input placeholder="Date (optional)" value={form.event_date} onChange={(e) => setForm({ ...form, event_date: e.target.value })} style={{ width: 140 }} aria-label="Date or label" maxLength={40} />
          <input type="email" placeholder="Host's email" value={form.host_email} onChange={(e) => setForm({ ...form, host_email: e.target.value })} style={{ width: 220 }} aria-label="Host's email address" />
          <label style={{ fontSize: 13 }}>Up to{' '}
            <input type="number" min="1" max="1000" value={form.member_cap} onChange={(e) => setForm({ ...form, member_cap: e.target.value })} style={{ width: 70 }} aria-label="Most people" /> people
          </label>
          <label style={{ fontSize: 13 }}>
            <input type="checkbox" checked={form.judging_enabled} onChange={(e) => setForm({ ...form, judging_enabled: e.target.checked })} /> Has a judging round
          </label>
          <button className="btn-primary" type="submit" disabled={busy || !form.name.trim()}>{busy ? 'Creating…' : 'Create party'}</button>
        </div>
        <div role="radiogroup" aria-label="Films" style={{ marginTop: 8, fontSize: 13 }}>
          <div style={{ fontWeight: 600, marginBottom: 2 }}>Films</div>
          <label style={{ display: 'block', margin: '3px 0' }}>
            <input type="radio" name="film-scope" checked={form.film_scope === 'all'} onChange={() => setForm({ ...form, film_scope: 'all', judging_enabled: start.current.film_scope === 'all' ? start.current.judging_enabled : true })} /> All the films
          </label>
          <label style={{ display: 'block', margin: '3px 0' }}>
            <input type="radio" name="film-scope" checked={form.film_scope === 'finalists'} onChange={() => setForm({ ...form, film_scope: 'finalists', judging_enabled: false })} />{' '}
            Only the main contest's finalists
            <span style={{ color: 'var(--muted-2)' }}> {mainHasFinalists ? '(chosen already: they are the films handed out, as they are when you press Hand out; no judging round of its own unless you tick it)' : '(not chosen yet: the party can be handed out once they are)'}</span>
          </label>
        </div>
        <div style={{ fontSize: 12, color: 'var(--muted-2)', marginTop: 6 }}>
          The host adds their own reviewers and judges. A watch party uses the same films as the main contest, and its people, films handed out, finalists
          and results are its own. Creating one emails nobody.
        </div>
      </form>

      {msg && <div style={{ marginBottom: 10, fontSize: 13, color: msgColor(msg) }}>{msg}</div>}

      {parties === null ? <p style={{ color: 'var(--muted)' }}>Loading…</p> : watch.length === 0 ? (
        <p style={{ color: 'var(--muted)' }}>There are no watch parties yet.</p>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 14 }}>
            <thead><tr><th>party</th><th>host</th><th>people</th><th>films handed out</th><th>ratings</th><th></th></tr></thead>
            <tbody>
              {watch.map((p) => (
                <tr key={p.id}>
                  <td>
                    {editing?.id === p.id ? (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <input value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} aria-label="Party name" maxLength={80} />
                        <input value={editing.event_date || ''} onChange={(e) => setEditing({ ...editing, event_date: e.target.value })} placeholder="Date" aria-label="Date or label" maxLength={40} />
                        <label style={{ fontSize: 12 }}>Up to <input type="number" min="1" max="1000" value={editing.member_cap} onChange={(e) => setEditing({ ...editing, member_cap: e.target.value })} style={{ width: 70 }} /> people</label>
                        <div style={{ display: 'flex', gap: 6 }}><button onClick={saveEdit}>Save</button><button onClick={() => setEditing(null)}>Cancel</button></div>
                      </div>
                    ) : (
                      <>
                        <a href={hashFor(p.id, '#/admin')} title="Open this party's admin pages (you act as its host)"><strong>{p.name}</strong></a>
                        {p.event_date && <span style={{ color: 'var(--muted)' }}> · {p.event_date}</span>}
                        {p.status === 'closed' && <span style={{ marginLeft: 6, fontSize: 12, borderRadius: 10, padding: '1px 8px', background: 'var(--warn-bg)', color: 'var(--warn)' }}>closed</span>}
                      </>
                    )}
                  </td>
                  <td style={{ wordBreak: 'break-all' }}>{p.hosts.length ? p.hosts.join(', ') : <span style={{ color: 'var(--warn)' }}>none yet</span>}</td>
                  <td>{p.people} <span style={{ color: 'var(--muted)' }}>of {p.member_cap}</span></td>
                  <td>{p.assignments}</td>
                  <td>{p.ratings}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    <button style={{ fontSize: 12 }} onClick={() => setEditing({ id: p.id, name: p.name, event_date: p.event_date || '', member_cap: String(p.member_cap) })} disabled={editing?.id === p.id}>Edit</button>{' '}
                    {p.status === 'open'
                      ? <button style={{ fontSize: 12 }} onClick={() => act(p.id, '/close', { method: 'POST' })} title="Make it read-only. You can reopen it.">Close</button>
                      : <button style={{ fontSize: 12 }} onClick={() => act(p.id, '/reopen', { method: 'POST' })}>Reopen</button>}{' '}
                    <button style={{ fontSize: 12, color: 'var(--danger)' }} onClick={() => setDeleting({ id: p.id, typed: '' })}>Delete…</button>
                    {deleting?.id === p.id && (
                      <div style={{ border: '1px solid var(--danger-border)', background: 'var(--surface)', borderRadius: 8, padding: 10, marginTop: 6, maxWidth: 360, whiteSpace: 'normal' }}>
                        <p style={{ margin: '0 0 6px', fontSize: 13 }}>
                          This permanently deletes <strong>{p.name}</strong> with its people's roles, films handed out, <strong>{plural(p.ratings, 'rating', 'ratings')}</strong>,
                          finalists, settings and email records. Accounts stay. Download a backup first.
                        </p>
                        <label style={{ fontSize: 13 }}>Type the party's name to confirm:{' '}
                          <input value={deleting.typed} onChange={(e) => setDeleting({ ...deleting, typed: e.target.value })} autoComplete="off" style={{ width: '100%' }} />
                        </label>
                        <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
                          <button onClick={remove} disabled={deleting.typed !== p.name} style={{ color: 'var(--danger)' }}>Delete the party</button>
                          <button onClick={() => setDeleting(null)}>Cancel</button>
                        </div>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 8 }}>
        A closed party can be looked at and downloaded from, but nobody can change it. Open a party to act as its host.
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// A watch party's People page (its host)
// ---------------------------------------------------------------------------

const NOTIFICATION_LABEL = { reviewers_ready: 'Films ready', all_reviewed: 'All films reviewed', judges_ready: 'Films to judge', judges_done: 'Judges done' }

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

export function PartyPeople({ apiJson, meId, judgingOn = true }) {
  const { party, name, closed } = usePlace()
  const base = `/api/parties/${party}/members`
  const roleKeys = Object.keys(ROLE_LABEL).filter((r) => judgingOn || r !== 'judge')      // a party without judging has no Judge role to give
  const [data, setData] = useState(null)               // { member_cap, count, members }
  const [emailOn, setEmailOn] = useState(false)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [email, setEmail] = useState('')
  const [roles, setRoles] = useState({ host: false, reviewer: true, participant: false, judge: false })
  const firstRoleSet = useRef(false)
  const [sendNow, setSendNow] = useState(false)
  const [busy, setBusy] = useState('')                  // '' | 'add' | a user id

  async function load() {
    setError('')
    const [m, n] = await Promise.all([apiJson(base), apiJson('/api/admin/notifications')])
    if (m.ok) {
      setData(m.data)
      if (!firstRoleSet.current && m.data.defaults?.first_role) {            // the Add person form starts from the Defaults in Settings
        firstRoleSet.current = true
        setRoles({ host: false, reviewer: false, participant: false, judge: false, [m.data.defaults.first_role]: true })
      }
    } else setError(m.data?.error || 'Could not load the people')
    setEmailOn(!!(n.ok && n.data.configured))
  }
  useEffect(() => { load() }, [])

  // While emails are still going out, look again so each moves from "sending…" to sent.
  useEffect(() => {
    if (!data?.members.some((u) => (u.emails || []).some((e) => e.status === 'waiting'))) return undefined
    const t = setTimeout(load, 2000)
    return () => clearTimeout(t)
  }, [data])

  async function add(e) {
    e.preventDefault()
    const chosen = roleKeys.filter((r) => roles[r])
    if (!chosen.length) { setMsg('Error: choose at least one role'); return }
    setBusy('add'); setMsg('')
    const { ok, data: d } = await apiJson(base, { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ email, roles: chosen, send_email: sendNow }) })
    setBusy('')
    if (!ok) { setMsg(`Error: ${d?.error || 'Could not add that person'}`); return }
    const sent = d.email ? (d.email.sent ? ` A one-time sign-in link was emailed to ${d.member.email}.` : ` The account was added, but the email was not sent: ${d.email.error}`) : ' Nothing was emailed.'
    setMsg(`${d.member.email} is ${d.member.roles.join(' and ')} here.${sent}`)
    setEmail('')
    await load()
  }

  async function setMemberRoles(u, role, on) {
    const next = roleKeys.filter((r) => (r === role ? on : u.roles.includes(r)))
    if (!next.length) { setMsg(`Error: ${u.email} needs at least one role. Use Remove to take them out.`); return }
    setMsg('')
    const { ok, data: d } = await apiJson(`${base}/${u.id}`, { method: 'PUT', headers: JSON_HEADERS, body: JSON.stringify({ roles: next }) })
    if (!ok) setMsg(`Error: ${d?.error || 'Could not change the roles'}`)
    await load()
  }

  async function remove(u) {
    if (!window.confirm(`Take ${u.email} out of ${name}? Their ratings stay.`)) return
    setMsg('')
    const { ok, data: d } = await apiJson(`${base}/${u.id}`, { method: 'DELETE' })
    setMsg(ok ? `${u.email} was taken out.` : `Error: ${d?.error || 'Could not remove them'}`)
    await load()
  }

  async function emailLink(u) {
    setBusy(u.id); setMsg('')
    const { ok, data: d } = await apiJson(`${base}/${u.id}/email-link`, { method: 'POST' })
    setBusy('')
    setMsg(ok ? `A one-time link was emailed to ${u.email}.` : `Error: ${d?.error || 'Could not send the link'}`)
    await load()
  }

  async function retry(u, kind) {
    setMsg('')
    const { ok, data: d } = await apiJson(`/api/admin/notifications/${kind}/send`, { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ only: 'failed', user_ids: [u.id] }) })
    setMsg(ok ? `Trying again to email ${u.email}.` : `Error: ${d?.error || 'Could not send'}`)
    await load()
  }

  if (error) return <div role="alert" style={{ color: 'var(--danger)' }}>{error}</div>
  if (!data) return <p style={{ color: 'var(--muted)' }}>Loading…</p>
  const full = data.count >= data.member_cap
  return (
    <div>
      <form onSubmit={add} style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 12, marginBottom: 14, maxWidth: 640 }}>
        <div style={{ fontWeight: 600, marginBottom: 6 }}>Add a person</div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' }}>
          <input type="email" required placeholder="email address" value={email} onChange={(e) => setEmail(e.target.value)} style={{ width: 240 }} aria-label="Email address to add" />
          {roleKeys.map((r) => (
            <label key={r} style={{ fontSize: 13 }}>
              <input type="checkbox" checked={roles[r]} onChange={(e) => setRoles({ ...roles, [r]: e.target.checked })} /> {ROLE_LABEL[r]}
            </label>
          ))}
          <button className="btn-primary" type="submit" disabled={busy === 'add' || !email.trim() || full || closed}>{busy === 'add' ? 'Adding…' : 'Add person'}</button>
        </div>
        <label style={{ display: 'block', marginTop: 8, fontSize: 13 }} title={emailOn ? undefined : 'Email is not set up on this server'}>
          <input type="checkbox" checked={sendNow && emailOn} disabled={!emailOn} onChange={(e) => setSendNow(e.target.checked)} />{' '}
          Email them a one-time sign-in link now <span style={{ color: 'var(--muted-2)' }}>(works once, 7 days; it names this party and you)</span>
        </label>
        <div style={{ fontSize: 12, color: 'var(--muted-2)', marginTop: 6 }}>
          Anyone can be added by email, whether or not they already take part elsewhere. Nobody is emailed unless you tick the box or press <em>Email link</em>.
          Reviewers are emailed their films from Progress and Pooling once you hand them out.{' '}
          {full ? <strong style={{ color: 'var(--danger)' }}>This party is full ({data.member_cap} people): the site admin can raise the limit.</strong> : <>{data.count} of {data.member_cap} places used.</>}
        </div>
      </form>

      {msg && <div style={{ marginBottom: 8, fontSize: 13, color: msgColor(msg) }}>{msg}</div>}
      <button onClick={() => { setMsg(''); load() }} style={{ marginBottom: 10, fontSize: 12 }}>↻ Update</button>

      <div style={{ overflowX: 'auto' }}>
        <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
          <thead><tr><th>email</th><th>roles in {name}</th><th>sign-in</th><th>emails</th><th></th></tr></thead>
          <tbody>
            {data.members.map((u) => (
              <tr key={u.id}>
                <td style={{ wordBreak: 'break-all' }}>{u.email}{u.id === meId && <span style={{ color: 'var(--muted)' }}> (you)</span>}</td>
                <td style={{ whiteSpace: 'nowrap' }}>
                  {roleKeys.map((r) => (
                    <label key={r} style={{ marginRight: 12 }}>
                      <input type="checkbox" checked={u.roles.includes(r)} disabled={closed} onChange={(e) => setMemberRoles(u, r, e.target.checked)} aria-label={`${ROLE_LABEL[r]} role for ${u.email}`} /> {ROLE_LABEL[r]}
                    </label>
                  ))}
                </td>
                <td>
                  <button style={{ fontSize: 12 }} onClick={() => emailLink(u)} disabled={!emailOn || busy === u.id || closed}
                    title={emailOn ? 'Email this person a new one-time sign-in link (it goes to their own inbox)' : 'Email is not set up'}>
                    {busy === u.id ? 'Sending…' : 'Email link'}
                  </button>
                  {u.email_link && <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 2 }}>{describeEmailLink(u.email_link)}</div>}
                </td>
                <td style={{ fontSize: 12 }}>
                  {(u.emails || []).length === 0 ? <span style={{ color: 'var(--muted)' }}>Nothing sent</span> : u.emails.map((e) => (
                    <div key={e.kind} style={{ marginBottom: 2 }}>
                      {NOTIFICATION_LABEL[e.kind] || e.kind}:{' '}
                      {e.status === 'sent' && <span style={{ color: 'var(--ok)' }}>sent {new Date(e.sent_at).toLocaleDateString()}</span>}
                      {e.status === 'waiting' && <span style={{ color: 'var(--muted)' }}>sending…</span>}
                      {e.status === 'failed' && <>
                        <span style={{ color: 'var(--danger)' }} title={e.error || ''}>failed</span>{' '}
                        <button style={{ fontSize: 11 }} onClick={() => retry(u, e.kind)} title={e.error || 'Try again'}>Retry</button>
                      </>}
                    </div>
                  ))}
                </td>
                <td><button style={{ fontSize: 12, color: 'var(--danger)' }} onClick={() => remove(u)} disabled={closed}>Remove</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {data.members.length === 0 && <p style={{ color: 'var(--muted)' }}>Nobody is in this party yet.</p>}
      </div>
      <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 6 }}>
        {plural(data.members.length, 'person', 'people')}. Taking someone out keeps the ratings they made. You see only the people of this party.
      </div>
    </div>
  )
}
