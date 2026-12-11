import { useEffect, useMemo, useRef, useState } from 'react'
import { getKb, refreshKb, reviewKb } from '../../api.js'
import { host } from '../../format.js'
import { Icon, Spinner } from '../user/md.jsx'
import { rippleHandler } from '../user/ripple.js'
import '../user/user.css'
import './kb.css'

// The Knowledge Base tab: what we hold (with menus), every other restaurant on the map and why it is not in
// yet, a Refresh that looks for new and changed restaurants, and a review queue. Nothing reaches the
// knowledge base from this page until it is approved here (kb/scripts/review_kb.py).

const DIET = { vegetarian: 'Vegetarian', vegan: 'Vegan', gluten_free: 'Gluten-free', halal: 'Halal' }
const LEVEL = { dedicated: 'dedicated', many_options: 'many options', some_options: 'some options', none: 'none' }
const FIELD = { name: 'Name', address: 'Address', phone: 'Phone', website: 'Website', opening_hours_osm: 'Hours', cuisines: 'Cuisine' }
const KIND = {
  add: { label: 'New', icon: 'add', approve: 'Add to knowledge base' },
  update: { label: 'Update', icon: 'edit', approve: 'Apply update' },
  remove: { label: 'Remove', icon: 'remove', approve: 'Remove it' },
}
const pretty = (s) => (s ? s.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()) : s)
const day = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }) : '—')
const show = (v) => (Array.isArray(v) ? v.join(', ') : v) || '—'

// The facts we know about a restaurant, as small tags (unknowns left out).
function Facts({ r }) {
  const tags = [
    r.price !== 'unknown' && r.price,
    r.groups === 'yes' && 'Good for groups', r.groups === 'no' && 'Not for large groups',
    r.reservations === 'yes' && 'Takes reservations',
    r.style !== 'unknown' && pretty(r.style),
    ...Object.entries(r.diets).filter(([, l]) => l !== 'unknown').map(([d, l]) => `${DIET[d]}: ${LEVEL[l] ?? l}`),
  ].filter(Boolean)
  if (!tags.length) return <p className="md-body-s muted-v">No details beyond the map yet</p>
  return <p className="kb-tags">{tags.map((t) => <span key={t}>{t}</span>)}</p>
}

function Coverage({ r }) {
  if (r.coverage === 'website') {
    return <span className="kb-cov web"><Icon name="verified" fill />Read from its website{r.coverage_note ? ` (${r.coverage_note})` : ''}</span>
  }
  if (r.coverage === 'web') {
    return <span className="kb-cov other" title={r.coverage_note ?? ''}><Icon name="travel_explore" />From other web pages{r.coverage_note ? ` · ${r.coverage_note}` : ''}</span>
  }
  return <span className="kb-cov map" title={r.coverage_note ?? ''}><Icon name="map" />Map data only{r.coverage_note ? ` · ${pretty(r.coverage_note)}` : ''}</span>
}

// The menu as copied from the pages read: grouped by section, with prices. Every dish name was found on the page.
function Menu({ menu, coverage }) {
  if (!menu?.items.length && !menu?.pdf_links.length) return null
  const sections = []
  for (const m of menu.items) {
    const name = m.section || ''
    let g = sections.find((x) => x.name === name)
    if (!g) sections.push((g = { name, items: [] }))
    g.items.push(m)
  }
  const pages = menu.pages.length ? menu.pages : []
  return (
    <details className="kb-menu">
      <summary className="ripple md-label-l"><Icon name="restaurant_menu" />
        {menu.items.length ? `Menu · ${menu.items.length} dish${menu.items.length === 1 ? '' : 'es'}` : 'Menu (PDF only)'}
        <Icon name="arrow_forward" className="chev" /></summary>
      <div className="kb-menu-body">
        {sections.map((g) => (
          <div key={g.name || '_'} className="kb-menu-sec">
            {g.name && <p className="md-title-s">{g.name}</p>}
            <ul>
              {g.items.map((m, i) => (
                <li key={i}>
                  <span><span className="md-body-m">{m.name}</span>{m.description && <span className="md-body-s muted-v">{m.description}</span>}</span>
                  {m.price != null && <b className="md-body-m">${m.price.toFixed(2)}</b>}
                </li>
              ))}
            </ul>
          </div>
        ))}
        <p className="kb-pages md-body-s">
          {menu.items.length > 0 && <span>Copied {menu.checked ? `on ${day(menu.checked)} ` : ''}from {coverage === 'web' ? 'other web pages' : 'its website'}; prices may have changed.</span>}
          {pages.map((u) => <a key={u} href={u} target="_blank" rel="noreferrer">{host(u)}</a>)}
          {menu.pdf_links.map((u) => <a key={u} href={u} target="_blank" rel="noreferrer"><Icon name="picture_as_pdf" />PDF menu</a>)}
        </p>
      </div>
    </details>
  )
}

function Proposal({ p, decision, onDecide, i }) {
  const k = KIND[p.kind]
  return (
    <article className={`kb-prop ${p.kind}${decision ? ` decided ${decision}` : ''}`} style={{ '--i': i }}>
      <div className="kb-prop-head">
        <span className={`kb-kind ${p.kind}`}><Icon name={k.icon} />{k.label}</span>
        {p.kind === 'add' && <span className="md-body-s muted-v">{p.new_on_map ? 'New on the map since the last fetch' : 'Waiting its turn to be added'}</span>}
      </div>
      <h3 className="md-title-m">{p.name}</h3>
      <p className="md-body-s muted-v">{[pretty(p.cuisines?.[0]), p.address].filter(Boolean).join(' · ')}</p>

      {p.kind === 'add' && p.record && (
        <div className="kb-prop-body">
          {p.problem && <p className="kb-warn md-body-s"><Icon name="warning" />{p.problem}. Approving is not advised.</p>}
          {p.record.description && <p className="md-body-m">{p.record.description}</p>}
          <Facts r={p.record} />
          <p className="md-body-s kb-meta">
            <Coverage r={p.record} />
            {p.record.phone && <span><Icon name="call" />{p.record.phone}</span>}
            {p.record.hours && <span><Icon name="schedule" />{p.record.hours}</span>}
          </p>
          {p.pages?.length > 0 && (
            <p className="kb-pages md-body-s">Read: {p.pages.map((s) => <a key={s.url} href={s.url} target="_blank" rel="noreferrer">{host(s.url)}{new URL(s.url).pathname.replace(/\/$/, '')}</a>)}</p>
          )}
        </div>
      )}
      {p.kind === 'update' && (
        <table className="kb-diff md-body-s">
          <tbody>
            {Object.entries(p.changes).map(([f, c]) => (
              <tr key={f}><th>{FIELD[f] ?? f}</th><td className="old">{show(c.old)}</td><td><Icon name="arrow_forward" /></td><td className="new">{show(c.new)}</td></tr>
            ))}
          </tbody>
        </table>
      )}
      {p.kind === 'remove' && <p className="kb-warn md-body-s"><Icon name="warning" />Suggested because {p.reason}.</p>}

      <div className="kb-prop-actions">
        {decision ? (
          <>
            <span className="md-label-l">{decision === 'approve' ? <><Icon name="check" />Approved</> : <><Icon name="close" />Skipped</>}</span>
            <button className="md-btn text ripple" onClick={() => onDecide(p.id, null)}>Undo</button>
          </>
        ) : (
          <>
            <button className="md-btn filled ripple" onClick={() => onDecide(p.id, 'approve')}><Icon name="check" />{k.approve}</button>
            <button className="md-btn text ripple" onClick={() => onDecide(p.id, 'reject')}>Skip</button>
          </>
        )}
      </div>
    </article>
  )
}

function Row({ r }) {
  return (
    <details className="kb-row">
      <summary className="ripple">
        <span className="kb-row-main">
          <span className="md-title-s">{r.name}{r.coverage === 'website' && <Icon name="verified" fill className="kb-tick" />}</span>
          <span className="md-body-s muted-v">{[pretty(r.cuisines[0]), r.price !== 'unknown' && r.price, r.groups === 'yes' && 'groups',
            r.menu.items.length > 0 && 'menu', r.coverage === 'web' && 'from web pages'].filter(Boolean).join(' · ')}</span>
        </span>
        <span className="md-body-s muted-v kb-row-date">checked {day(r.last_checked)}</span>
        <Icon name="arrow_forward" className="chev" />
      </summary>
      <div className="kb-row-body">
        {r.description && <p className="md-body-m">{r.description}</p>}
        <Facts r={r} />
        {r.highlights.length > 0 && <p className="md-body-s muted-v">Known for: {r.highlights.join(', ')}</p>}
        <p className="md-body-s kb-meta">
          <Coverage r={r} />
          {r.address && <span><Icon name="location_on" />{r.address}</span>}
          {r.phone && <span><Icon name="call" />{r.phone}</span>}
          {r.hours && <span><Icon name="schedule" />{r.hours}</span>}
          {r.website && <a href={r.website} target="_blank" rel="noreferrer"><Icon name="language" />{host(r.website)}</a>}
        </p>
        {r.coverage === 'web' && r.source_urls.length > 0 && (
          <p className="kb-pages md-body-s">Read: {r.source_urls.map((u) => <a key={u} href={u} target="_blank" rel="noreferrer">{host(u)}</a>)}</p>
        )}
        <Menu menu={r.menu} coverage={r.coverage} />
      </div>
    </details>
  )
}

// A restaurant on the map that is not in the knowledge base yet, and why.
function SeenRow({ r }) {
  return (
    <details className="kb-row seen">
      <summary className="ripple">
        <span className="kb-row-main">
          <span className="md-title-s">{r.name || 'Unnamed place'}</span>
          <span className="md-body-s muted-v">{[r.cuisines[0] && pretty(r.cuisines[0]), 'not in yet'].filter(Boolean).join(' · ')}</span>
        </span>
        <Icon name="arrow_forward" className="chev" />
      </summary>
      <div className="kb-row-body">
        <p className="md-body-m">Not in the knowledge base: {r.why}.</p>
        <p className="md-body-s kb-meta">
          <span className="kb-cov map"><Icon name="map" />Map data only</span>
          {r.address && <span><Icon name="location_on" />{r.address}</span>}
          {r.phone && <span><Icon name="call" />{r.phone}</span>}
          {r.hours && <span><Icon name="schedule" />{r.hours}</span>}
          {r.website && <a href={r.website.startsWith('http') ? r.website : `https://${r.website}`} target="_blank" rel="noreferrer"><Icon name="language" />{host(r.website.startsWith('http') ? r.website : `https://${r.website}`)}</a>}
        </p>
      </div>
    </details>
  )
}

export default function KbView() {
  const [kb, setKb] = useState(null)
  const [error, setError] = useState(null)
  const [refresh, setRefresh] = useState(null)   // { running, lines: [], error, found }
  const [decisions, setDecisions] = useState({})
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(null)
  const [q, setQ] = useState('')
  const [cov, setCov] = useState('all')
  const abort = useRef(null)

  const load = () => getKb().then(setKb, (e) => setError(e.message))
  useEffect(() => { load(); return () => abort.current?.abort() }, [])

  async function startRefresh() {
    const controller = new AbortController()
    abort.current = controller
    setSaved(null)
    setRefresh({ running: true, lines: [], error: null })
    try {
      await refreshKb({ neighborhood: kb.neighborhoods[0]?.name ?? 'Mission', add: 5 }, (ev) => {
        if (ev.type === 'progress') setRefresh((r) => ({ ...r, lines: [...r.lines, ev.text] }))
        if (ev.type === 'done') setRefresh((r) => ({ ...r, running: false, found: ev.proposals }))
        if (ev.type === 'error') setRefresh((r) => ({ ...r, running: false, error: ev.message }))
      }, controller.signal)
    } catch (e) {
      if (e.name !== 'AbortError') setRefresh((r) => ({ ...r, running: false, error: e.message }))
    }
    setDecisions({})
    load()
  }

  async function save() {
    setSaving(true)
    try {
      const res = await reviewKb(decisions)
      setKb(res)
      setSaved(res.done)
      setDecisions({})
    } catch (e) {
      setError(e.message)
    }
    setSaving(false)
  }

  const decide = (id, d) => setDecisions((all) => {
    const next = { ...all }
    if (d) next[id] = d
    else delete next[id]
    return next
  })

  const [shown, shownSeen] = useMemo(() => {
    if (!kb) return [[], []]
    const t = q.trim().toLowerCase()
    const hit = (r) => !t || `${r.name ?? ''} ${r.cuisines.join(' ')} ${r.address ?? ''} ${(r.menu?.items ?? []).map((m) => m.name).join(' ')}`.toLowerCase().includes(t)
    return [
      cov === 'seen' ? [] : kb.restaurants.filter((r) => (cov === 'all' || (cov === 'menu' ? r.menu.items.length > 0 : r.coverage === cov)) && hit(r)),
      cov === 'all' || cov === 'seen' ? kb.seen.filter(hit) : [],
    ]
  }, [kb, q, cov])

  if (error && !kb) return <main className="user kb"><div className="kb-inner"><div className="md-banner warn md-body-m"><Icon name="warning" />{error}</div></div></main>
  if (!kb) return <main className="user kb"><div className="kb-inner kb-loading"><Spinner /></div></main>

  const props = kb.pending.proposals
  const nDecided = Object.keys(decisions).length
  const hood = kb.neighborhoods[0]
  const stats = [
    { n: kb.restaurants.length, label: 'restaurants' },
    { n: kb.restaurants.filter((r) => r.coverage === 'website').length, label: 'read from their website' },
    { n: kb.restaurants.filter((r) => r.coverage === 'web').length, label: 'from other web pages' },
    { n: kb.restaurants.filter((r) => r.menu.items.length).length, label: 'with a menu' },
    { n: kb.seen.length, label: 'on the map, not in yet' },
    { n: kb.excluded.length, label: 'ruled out' },
  ]

  return (
    <main className="user kb" onPointerDown={rippleHandler}>
      <div className="kb-inner">
        <div className="kb-head">
          <div>
            <h2 className="md-headline-m">Knowledge base</h2>
            <p className="md-body-m muted-v">
              {kb.neighborhoods.map((h) => `${h.restaurants} restaurants in ${h.name}`).join(' · ')} · map data from {day(hood?.osm_fetched_at)}
            </p>
          </div>
          <button className="md-btn filled lg ripple" onClick={startRefresh} disabled={refresh?.running || saving || kb.busy}>
            {refresh?.running ? <Spinner small /> : <Icon name="sync" />}{refresh?.running ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>

        <div className="kb-stats">
          {stats.map((s) => <div key={s.label}><b>{s.n}</b><span>{s.label}</span></div>)}
        </div>

        {refresh && (
          <section className="kb-refresh md-card">
            <p className="md-title-s">{refresh.running ? 'Looking for new and changed restaurants…' : refresh.error ? 'Refresh stopped' : 'Refresh finished'}</p>
            <ol>
              {refresh.lines.map((l, i) => {
                const active = refresh.running && i === refresh.lines.length - 1
                return <li key={i} className={active ? 'active' : ''}>{active ? <Spinner small /> : <Icon name="check_circle" fill />}<span className="md-body-m">{l}</span></li>
              })}
            </ol>
            {refresh.error && <p className="kb-warn md-body-s"><Icon name="warning" />{refresh.error}</p>}
            {refresh.running && <p className="md-body-s muted-v">Reading restaurant websites takes a minute or two. Nothing changes until you approve it.</p>}
          </section>
        )}

        {saved && (saved.approved > 0 || saved.rejected > 0) && (
          <div className="md-banner md-body-m kb-saved"><Icon name="check_circle" fill />
            <span>{saved.approved > 0 ? `${saved.approved} change${saved.approved === 1 ? '' : 's'} applied and the knowledge base rebuilt. ` : ''}
              {saved.rejected > 0 ? `${saved.rejected} skipped; they won't be suggested again.` : ''}</span></div>
        )}

        <section className="kb-review">
          <div className="kb-section-head">
            <h3 className="md-title-l">{props.length ? `${props.length} change${props.length === 1 ? '' : 's'} to review` : 'Nothing to review'}</h3>
            {props.length > 1 && (
              <span className="kb-bulk">
                <button className="md-btn text ripple" onClick={() => setDecisions(Object.fromEntries(props.map((p) => [p.id, 'approve'])))}>Approve all</button>
                <button className="md-btn text ripple" onClick={() => setDecisions(Object.fromEntries(props.map((p) => [p.id, 'reject'])))}>Skip all</button>
              </span>
            )}
          </div>
          {!props.length && <p className="md-body-m muted-v">Press Refresh to check the map and the restaurants' websites for anything new, changed or closed. You'll review every change here before it's added.</p>}
          {props.map((p, i) => <Proposal key={p.id} p={p} i={i} decision={decisions[p.id]} onDecide={decide} />)}
          {nDecided > 0 && (
            <div className="kb-savebar">
              <span className="md-body-m">{nDecided} of {props.length} decided</span>
              <button className="md-btn filled ripple" onClick={save} disabled={saving || refresh?.running}>
                {saving ? <Spinner small /> : <Icon name="check" />}{saving ? 'Saving…' : 'Save decisions'}
              </button>
            </div>
          )}
          {error && <div className="md-banner warn md-body-m"><Icon name="warning" />{error}</div>}
        </section>

        <section>
          <div className="kb-section-head">
            <h3 className="md-title-l">Restaurants</h3>
            <span className="kb-filter">
              {[['all', 'All'], ['website', 'From website'], ['web', 'From web pages'], ['osm_only', 'Map only'],
                ['menu', 'With menu'], ['seen', `Not in yet (${kb.seen.length})`]].map(([k, l]) => (
                <button key={k} className={`md-chip ripple${cov === k ? ' on' : ''}`} onClick={() => setCov(k)}>{cov === k && <Icon name="check" />}{l}</button>
              ))}
            </span>
          </div>
          <label className="kb-search"><Icon name="search" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search by name, cuisine, street or dish" aria-label="Search restaurants" /></label>
          <div className="kb-list">
            {shown.map((r) => <Row key={r.id} r={r} />)}
            {shownSeen.length > 0 && (
              <p className="md-body-s muted-v kb-list-note">
                {shownSeen.length} more on the map but not in the knowledge base yet. Open one to see why; running
                kb/scripts/refresh_kb.py again searches the web for more of them.
              </p>
            )}
            {shownSeen.map((r) => <SeenRow key={r.id} r={r} />)}
            {!shown.length && !shownSeen.length && <p className="md-body-m muted-v">No restaurant matches.</p>}
          </div>
        </section>

        {kb.excluded.length > 0 && (
          <details className="md-expand">
            <summary className="ripple md-title-m"><Icon name="close" />{kb.excluded.length} ruled out, and why<Icon name="arrow_forward" className="chev" /></summary>
            <ul className="md-body-m">{kb.excluded.map((e) => <li key={e.id}><b>{e.name}</b>: {e.reason}</li>)}</ul>
          </details>
        )}

        {kb.history.length > 0 && (
          <section>
            <h3 className="md-title-l">Recent decisions</h3>
            <ul className="kb-history md-body-m">
              {kb.history.map((h, i) => (
                <li key={i}><Icon name={h.decision === 'approve' ? 'check' : 'close'} />
                  <span><b>{h.name}</b> · {h.decision === 'approve' ? { add: 'added', update: 'updated', remove: 'removed' }[h.kind] : `${KIND[h.kind].label.toLowerCase()} skipped`}</span>
                  <span className="muted-v md-body-s">{day(h.at)}</span></li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </main>
  )
}
