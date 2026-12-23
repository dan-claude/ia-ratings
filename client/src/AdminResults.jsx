// Admin -> Results: the films and every rating as tables you can search, sort, filter and download.
// Each Download CSV link carries the same filters and order as the table on screen.
import { Fragment, useEffect, useState } from 'react'
import { usePlace } from './place.js'

const CAT = [['aesthetic', 'Aesthetic'], ['sound', 'Sound'], ['appeal', 'Appeal']]
const SHORT = { aesthetic: 'A', sound: 'S', appeal: 'Ap' }     // column headings in the ratings table
const PAGE = 50
const fmt = (x) => (x === null || x === undefined ? '—' : x.toFixed(2))
const qs = (o) => Object.entries(o).filter(([, v]) => v !== '' && v !== null && v !== undefined && v !== false).map(([k, v]) => `${k}=${encodeURIComponent(v === true ? 1 : v)}`).join('&')
const when = (iso) => new Date(iso).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })

// A column heading you can click to sort by; a second click reverses it.
function SortTh({ id, label, sort, dir, onSort, num }) {
  const on = sort === id
  return (
    <th className={num ? 'n' : undefined} style={{ textAlign: num ? 'right' : 'left', whiteSpace: 'nowrap' }}>
      <button onClick={() => onSort(id)} style={{ border: 0, background: 'none', padding: 0, font: 'inherit', fontWeight: 600, cursor: 'pointer', color: 'inherit' }}
        aria-label={`Sort by ${label}`}>
        {label}<span style={{ color: on ? 'var(--accent)' : 'var(--faint)' }}> {on ? (dir === 'asc' ? '↑' : '↓') : '↕'}</span>
      </button>
    </th>
  )
}

function FilmsTable({ apiJson }) {
  const { link, api } = usePlace()
  const [q, setQ] = useState('')
  const [sort, setSort] = useState('rank')
  const [dir, setDir] = useState('asc')
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const params = qs({ q, sort, dir })
  useEffect(() => {
    let live = true
    const t = setTimeout(async () => {
      const { ok, data: d } = await apiJson(`/api/admin/results/films?${params}`)
      if (!live) return
      if (ok) { setData(d); setError('') } else setError(d?.error || 'Could not load the films')
    }, 200)
    return () => { live = false; clearTimeout(t) }
  }, [params])
  function onSort(id) {
    if (sort === id) setDir(dir === 'asc' ? 'desc' : 'asc')
    else { setSort(id); setDir(['rank', 'title', 'creator'].includes(id) ? 'asc' : 'desc') }
  }
  return (
    <div>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
        <input type="search" placeholder="Search title, creator or identifier" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 260 }} aria-label="Search films" />
        <span style={{ fontSize: 13, color: 'var(--muted-2)' }}>Reviewing round · average of each film's reviewers' scores{data && ` · ${data.shown} of ${data.total_films} films`}</span>
        <a href={api(`/api/admin/results/films.csv?${params}`)} style={{ fontSize: 13, marginLeft: 'auto' }}>⬇ Download CSV</a>
      </div>
      {error && <div style={{ color: 'var(--danger)' }}>{error}</div>}
      {data && (data.rows.length === 0 ? <p style={{ color: 'var(--muted)' }}>No film matches.</p> : (
        <div style={{ overflowX: 'auto' }}>
          <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
            <thead><tr>
              <SortTh id="rank" label="#" sort={sort} dir={dir} onSort={onSort} num />
              <SortTh id="title" label="Film" sort={sort} dir={dir} onSort={onSort} />
              {CAT.map(([k, l]) => <SortTh key={k} id={k} label={l} sort={sort} dir={dir} onSort={onSort} num />)}
              <SortTh id="total" label="Average total" sort={sort} dir={dir} onSort={onSort} num />
              <SortTh id="reviews" label="Reviews" sort={sort} dir={dir} onSort={onSort} num />
            </tr></thead>
            <tbody>
              {data.rows.map((r, i) => (
                <Fragment key={r.identifier}>
                {/* the finalist cut-off: only on the plain ranking (best first, nothing filtered out) */}
                {i === data.finalist_count && sort === 'rank' && dir === 'asc' && !q && (
                  <tr aria-label={`Finalist cut-off after ${data.finalist_count} films`}>
                    <td colSpan={7} style={{ padding: 0, borderTop: '3px solid var(--accent)', fontSize: 12, color: 'var(--accent)', textAlign: 'center' }}>
                      ▲ top {data.finalist_count} · finalist cut-off ▼
                    </td>
                  </tr>
                )}
                <tr>
                  <td style={{ textAlign: 'right' }}>{r.rank ?? '—'}</td>
                  <td>{r.title}{r.creator && <span style={{ color: 'var(--muted)' }}> by {r.creator}</span>}{r.in_judges_pool && <span style={{ marginLeft: 6, background: 'var(--badge-bg)', borderRadius: 10, padding: '1px 8px', fontSize: 12 }}>finalist</span>}</td>
                  {CAT.map(([k]) => <td key={k} style={{ textAlign: 'right' }}>{fmt(r.category_averages[k])}</td>)}
                  <td style={{ textAlign: 'right' }}><strong>{fmt(r.average)}</strong></td>
                  <td style={{ textAlign: 'right' }}>{r.reviews}</td>
                </tr>
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  )
}

// `fixedRound`: show only one round's ratings (the round filter is then hidden)
function RatingsTable({ apiJson, fixedRound = '' }) {
  const { link, api } = usePlace()
  const [q, setQ] = useState('')
  const [person, setPerson] = useState('')
  const [round, setRound] = useState(fixedRound)
  const [hasComment, setHasComment] = useState(false)
  const [sort, setSort] = useState('updated')
  const [dir, setDir] = useState('desc')
  const [offset, setOffset] = useState(0)
  const [data, setData] = useState(null)
  const [people, setPeople] = useState([])
  const [error, setError] = useState('')
  const [openId, setOpenId] = useState(null)
  const filters = qs({ q, person, round, has_comment: hasComment, sort, dir })
  useEffect(() => { setOffset(0) }, [filters])
  useEffect(() => {
    let live = true
    const t = setTimeout(async () => {
      const { ok, data: d } = await apiJson(`/api/admin/results/ratings?${filters}&limit=${PAGE}&offset=${offset}`)
      if (!live) return
      if (ok) { setData(d); setPeople(d.people); setError('') } else setError(d?.error || 'Could not load the ratings')
    }, 200)
    return () => { live = false; clearTimeout(t) }
  }, [filters, offset])
  function onSort(id) {
    if (sort === id) setDir(dir === 'asc' ? 'desc' : 'asc')
    else { setSort(id); setDir(['person', 'round', 'film'].includes(id) ? 'asc' : 'desc') }
  }
  const total = data?.total ?? 0
  const from = total === 0 ? 0 : offset + 1
  const to = Math.min(offset + PAGE, total)
  return (
    <div>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
        <input type="search" placeholder="Search film, person or comment" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 230 }} aria-label="Search ratings" />
        <select value={person} onChange={(e) => setPerson(e.target.value)} aria-label="Person">
          <option value="">Everyone</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.email}</option>)}
        </select>
        {!fixedRound && (
          <select value={round} onChange={(e) => setRound(e.target.value)} aria-label="Round">
            <option value="">Both rounds</option><option value="reviewers">Reviewing</option><option value="judges">Judging</option>
          </select>
        )}
        <label style={{ fontSize: 13 }}><input type="checkbox" checked={hasComment} onChange={(e) => setHasComment(e.target.checked)} /> Has a comment</label>
        <a href={api(`/api/admin/results/ratings.csv?${filters}`)} style={{ fontSize: 13, marginLeft: 'auto' }}>⬇ Download all {total} matching (CSV)</a>
      </div>
      {error && <div style={{ color: 'var(--danger)' }}>{error}</div>}
      {data && (data.rows.length === 0 ? <p style={{ color: 'var(--muted)' }}>{filters.replace(/sort=\w+&dir=\w+/, '') ? 'No rating matches these filters.' : 'No ratings yet.'}</p> : (
        <div style={{ overflowX: 'auto' }}>
          <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
            <thead><tr>
              <SortTh id="updated" label="Last saved" sort={sort} dir={dir} onSort={onSort} />
              <SortTh id="person" label="Person" sort={sort} dir={dir} onSort={onSort} />
              <SortTh id="round" label="Round" sort={sort} dir={dir} onSort={onSort} />
              <SortTh id="film" label="Film" sort={sort} dir={dir} onSort={onSort} />
              {CAT.map(([k, l]) => <SortTh key={k} id={k} label={SHORT[k]} sort={sort} dir={dir} onSort={onSort} num />)}
              <SortTh id="total" label="Total" sort={sort} dir={dir} onSort={onSort} num />
              <th>Comment</th>
            </tr></thead>
            <tbody>
              {data.rows.map((r) => (
                <tr key={r.id}>
                  <td style={{ whiteSpace: 'nowrap', color: 'var(--muted-2)' }}>{when(r.updated_at)}{r.edited && <span title={`First saved ${when(r.created_at)}`} style={{ marginLeft: 6, fontSize: 11, borderRadius: 9, padding: '0 6px', background: 'var(--chip-seen-bg)', color: 'var(--chip-seen-fg)' }}>edited</span>}</td>
                  <td style={{ wordBreak: 'break-all' }}>{r.email}</td>
                  <td>{r.round === 'judges' ? 'Judging' : 'Reviewing'}</td>
                  <td>{r.title}</td>
                  {CAT.map(([k]) => <td key={k} style={{ textAlign: 'right' }}>{r.scores[k]}</td>)}
                  <td style={{ textAlign: 'right' }}><strong>{r.total}</strong></td>
                  <td style={{ maxWidth: 280, whiteSpace: openId === r.id ? 'pre-wrap' : 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', cursor: r.comment.length > 40 ? 'pointer' : 'default', wordBreak: 'break-word' }}
                    onClick={() => setOpenId(openId === r.id ? null : r.id)} title={r.comment.length > 40 ? 'Click to show all' : undefined}>
                    {r.comment || <span style={{ color: 'var(--faint)' }}>—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      {data && total > 0 && (
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 8, fontSize: 13 }}>
          <button onClick={() => setOffset(Math.max(0, offset - PAGE))} disabled={offset === 0}>← Previous</button>
          <span>{from}–{to} of {total}</span>
          <button onClick={() => setOffset(offset + PAGE)} disabled={to >= total}>Next →</button>
          <span style={{ color: 'var(--muted)' }}>Comments are visible to admins only.</span>
        </div>
      )}
    </div>
  )
}

function JudgesTable({ apiJson }) {
  const { link, api } = usePlace()
  const [res, setRes] = useState(undefined)   // undefined = loading, null = no pool yet
  useEffect(() => { (async () => { const { ok, data } = await apiJson('/api/admin/judges-pool/results'); setRes(ok ? data : null) })() }, [])
  if (res === undefined) return <p style={{ color: 'var(--muted)' }}>Loading…</p>
  if (res === null) return <p style={{ color: 'var(--muted)' }}>There are no finalists yet. Choose them on <a href={link('#/admin/progress')}>Progress and Pooling</a> under Reviewing.</p>
  return (
    <div>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
        <span style={{ fontSize: 13, color: 'var(--muted-2)' }}>
          The {res.pool_size} finalist films · judging round only · {res.ratings} of {res.judges * res.pool_size} judge ratings in{res.complete ? ' (all done)' : '. Averages use the ratings in so far'}
        </span>
        <a href={api('/api/admin/judges-pool/results.csv')} style={{ fontSize: 13, marginLeft: 'auto' }}>⬇ Download CSV</a>
      </div>
      <div style={{ overflowX: 'auto' }}>
        <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 13 }}>
          <thead><tr>
            <th style={{ textAlign: 'right' }}>#</th><th>Film</th>
            {CAT.map(([k, l]) => <th key={k} style={{ textAlign: 'right' }}>{l}</th>)}
            <th style={{ textAlign: 'right' }}>Judges' total</th><th style={{ textAlign: 'right' }}>Reviewers' total</th><th style={{ textAlign: 'right' }}>Judged</th>
          </tr></thead>
          <tbody>
            {res.films.map((f) => (
              <tr key={f.identifier}>
                <td style={{ textAlign: 'right' }}>{f.rank ?? '—'}</td>
                <td>{f.title}{f.creator && <span style={{ color: 'var(--muted)' }}> by {f.creator}</span>}</td>
                {CAT.map(([k]) => <td key={k} style={{ textAlign: 'right' }}>{fmt(f.category_averages[k])}</td>)}
                <td style={{ textAlign: 'right' }}><strong>{fmt(f.average)}</strong></td>
                <td style={{ textAlign: 'right' }}>{fmt(f.reviewers_average)}</td>
                <td style={{ textAlign: 'right' }}>{f.reviews} / {res.judges}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// Honorable mentions: the one film each reviewer (or judge) picked, ranked by how many people picked it, and who has not picked.
function HonorableTable({ apiJson, round }) {
  const { api } = usePlace()
  const [res, setRes] = useState(undefined)   // undefined = loading, null = failed
  useEffect(() => { (async () => { const { ok, data } = await apiJson(`/api/admin/honorable-mentions?round=${round}`); setRes(ok ? data : null) })() }, [round])
  if (res === undefined) return <p style={{ color: 'var(--muted)' }}>Loading…</p>
  if (res === null) return <p role="alert" style={{ color: 'var(--danger)' }}>Could not load the honorable mentions.</p>
  const who = round === 'judges' ? 'judge' : 'reviewer'
  const top = res.films[0]
  const max = top ? top.count : 1
  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <span style={{ fontSize: 13, color: 'var(--muted-2)' }}>
          One film per {who}. Only admins and hosts see who picked what. {res.picked} of {res.people_total} {who}s have picked one.
        </span>
        <a href={api(`/api/admin/honorable-mentions.csv?round=${round}`)} style={{ fontSize: 13, marginLeft: 'auto' }}>⬇ Download CSV</a>
      </div>
      {res.films.length === 0 ? <p style={{ color: 'var(--muted)', margin: 0 }}>Nobody has picked an honorable mention yet.</p> : (
        <div style={{ overflowX: 'auto' }}>
          <table className="grid-table" style={{ tableLayout: 'auto', fontSize: 14 }}>
            <thead><tr><th style={{ textAlign: 'right' }}>#</th><th>Film</th><th>Mentions</th><th>Picked by</th></tr></thead>
            <tbody>
              {res.films.map((f) => (
                <tr key={f.identifier}>
                  <td style={{ textAlign: 'right' }}><strong>{f.rank}</strong></td>
                  <td>{f.title}{f.creator && <span style={{ color: 'var(--muted)' }}> by {f.creator}</span>}</td>
                  <td>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontWeight: 700 }}>
                      <i style={{ display: 'block', height: 8, width: Math.max(8, Math.round((f.count / max) * 70)), borderRadius: 4, background: 'var(--gold)' }} />{f.count}
                    </span>
                  </td>
                  <td><span style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 6px' }}>{f.people.map((e) => <span key={e} className="pill">{e}</span>)}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div>
        <h4 style={{ margin: '0 0 6px' }}>Not picked yet · {res.not_picked.length}</h4>
        {res.not_picked.length === 0
          ? <p style={{ color: 'var(--muted)', margin: 0 }}>Everyone has picked one.</p>
          : <span style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 6px' }}>{res.not_picked.map((e) => <span key={e} className="pill">{e}</span>)}</span>}
      </div>
    </div>
  )
}

// A row of tabs; `tabs` is [[id, label, element]].
function Tabs({ tabs }) {
  const [tab, setTab] = useState(tabs[0][0])
  return (
    <div>
      <div role="tablist" style={{ display: 'flex', gap: 4, borderBottom: '1px solid var(--border)', marginBottom: 12 }}>
        {tabs.map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
            style={{ border: '1px solid transparent', borderBottom: 0, borderRadius: '6px 6px 0 0', background: tab === id ? 'var(--surface)' : 'none', borderColor: tab === id ? 'var(--border)' : 'transparent', fontWeight: tab === id ? 600 : 400, padding: '6px 14px', marginBottom: -1 }}>
            {label}
          </button>
        ))}
      </div>
      {tabs.find(([id]) => id === tab)[2]}
    </div>
  )
}

// Reviewing -> Results and Rankings: the films ranked by the reviewers' average, and every reviewing rating.
export function ResultsTab({ apiJson }) {
  return <Tabs tabs={[['films', 'Films', <FilmsTable apiJson={apiJson} />], ['ratings', 'Ratings', <RatingsTable apiJson={apiJson} fixedRound="reviewers" />], ['honorable', 'Honorable mentions', <HonorableTable apiJson={apiJson} round="reviewers" />]]} />
}

// Judging -> Results and Rankings: the finalists ranked by the judges' average, and every judging rating.
export function JudgingResultsTab({ apiJson }) {
  return <Tabs tabs={[['finalists', 'Finalists', <JudgesTable apiJson={apiJson} />], ['ratings', 'Ratings', <RatingsTable apiJson={apiJson} fixedRound="judges" />], ['honorable', 'Honorable mentions', <HonorableTable apiJson={apiJson} round="judges" />]]} />
}
