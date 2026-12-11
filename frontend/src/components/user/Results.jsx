import { useMemo, useState } from 'react'
import { host, niceLabel } from '../../format.js'
import { Chip } from './Wizard.jsx'
import { Icon, ScoreRing } from './md.jsx'
import Journey from './Journey.jsx'

const clean = (q) => q.replace(/^[\s"“”']+|[\s"“”']+$/g, '')
const clip = (s, n = 140) => (s.length > n ? `${s.slice(0, n).trimEnd()}…` : s)
const distance = (km) => (km < 1 ? `${Math.round(km * 1000)} m` : `${km.toFixed(1)} km`)

function Card({ x, request, requirements, i }) {
  const [open, setOpen] = useState(false)
  const confirmed = requirements.filter((r) => x.judgments[r.key]?.status === 'match')
  const conflicts = requirements.filter((r) => x.judgments[r.key]?.status === 'mismatch')
  const toCheck = requirements.filter((r) => x.judgments[r.key]?.status === 'unknown')
  const shown = open ? confirmed : confirmed.slice(0, 3)
  return (
    <article className="md-card" id={`pick-${x.rank}`} style={{ '--i': Math.min(i, 8) }}>
      <div className="card-head">
        <div>
          <h3 className="md-title-l">
            <span className="rank">{x.rank}</span>{x.name}
            {x.origin === 'kb' && x.coverage === 'website' && (
              <span className="verified-mark" title="Verified: details checked on the restaurant's own website" role="img" aria-label="Verified">
                <Icon name="verified" fill />
              </span>
            )}
          </h3>
          <p className="card-meta md-body-m">
            {x.distance_km != null && <span><Icon name="location_on" />{distance(x.distance_km)} away</span>}
            {x.address && <span>{x.address.replace(/,?\s*San Francisco.*$/i, '')}</span>}
          </p>
        </div>
        <ScoreRing value={x.overall} />
      </div>

      {x.penalties?.length > 0 && (
        <p className="heads-up md-body-m"><Icon name="warning" />{x.penalties.map((p) => p.why).join(' · ')}</p>
      )}

      {confirmed.length > 0 && (
        <ul className="why md-body-m">
          {shown.map((r) => {
            const j = x.judgments[r.key]
            return (
              <li key={r.key}>
                <Icon name="check_circle" fill />
                <div>
                  <b>{niceLabel(r.key, request)}</b>
                  {j.basis === 'computed'
                    ? <span className="quote plain">{j.evidence}</span>
                    : <span className="quote">“{clip(clean(j.evidence))}”</span>}
                  {j.source_url && <a href={j.source_url} target="_blank" rel="noreferrer">{host(j.source_url)}</a>}
                </div>
              </li>
            )
          })}
          {confirmed.length > 3 && (
            <li className="more"><button type="button" className="md-btn text ripple" onClick={() => setOpen(!open)}>
              {open ? 'Show less' : `${confirmed.length - 3} more confirmed`}
            </button></li>
          )}
        </ul>
      )}

      {conflicts.length > 0 && (
        <p className="conflict md-body-m"><Icon name="close" />{conflicts.map((r) => niceLabel(r.key, request)).join(', ')}: not a match</p>
      )}
      {toCheck.length > 0 && (
        <p className="ask md-body-m"><Icon name="call" />
          <span>Ask when you call: {toCheck.map((r) => niceLabel(r.key, request).replace(/^./, (ch) => ch.toLowerCase())).join(', ')}</span></p>
      )}

      <div className="card-actions">
        {x.phone && <a className="md-btn filled ripple" href={`tel:${x.phone.replace(/[^+\d]/g, '')}`}><Icon name="call" />Call</a>}
        {x.website && <a className="md-btn tonal ripple" href={x.website} target="_blank" rel="noreferrer"><Icon name="language" />Website</a>}
        {x.lat != null && (
          <a className="md-btn tonal ripple" target="_blank" rel="noreferrer"
            href={`https://www.openstreetmap.org/?mlat=${x.lat}&mlon=${x.lon}#map=18/${x.lat}/${x.lon}`}><Icon name="map" />Map</a>
        )}
      </div>
    </article>
  )
}

// The writer agent's short report, in the planner's voice. Place names link to their cards.
function Report({ report, ranked }) {
  const byName = Object.fromEntries(ranked.map((x) => [x.name, x.rank]))
  const names = Object.keys(byName).sort((a, b) => b.length - a.length)
  const pattern = names.length ? new RegExp(`(${names.map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'g') : null
  const jump = (rank) => document.getElementById(`pick-${rank}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  const linked = (text) => (pattern ? text.split(pattern) : [text]).map((part, k) =>
    byName[part] ? <button key={k} type="button" className="name-link" onClick={() => jump(byName[part])}>{part}</button> : part)
  return (
    <section className="report" aria-label="Our recommendation">
      <p className="report-kicker md-label-l"><Icon name="restaurant" fill />Our take</p>
      <h3 className="md-title-l">{report.headline}</h3>
      {report.paragraphs.map((p, k) => <p key={k} className="md-body-l" style={{ '--i': k }}>{linked(p)}</p>)}
    </section>
  )
}

export default function Results({ run, status, onEdit, onRestart, onRetry, total }) {
  const [only, setOnly] = useState([])     // requirement keys that must be confirmed
  const [near, setNear] = useState(false)
  const [contact, setContact] = useState(false)
  const [sort, setSort] = useState('best')

  const result = run.result
  const requirements = result?.requirements ?? run.requirements
  const shown = useMemo(() => {
    if (!result) return []
    const list = result.ranked.filter((x) =>
      only.every((k) => x.judgments[k]?.status === 'match')
      && (!near || (x.distance_km != null && x.distance_km <= 1))
      && (!contact || (x.website && x.phone)))
    return sort === 'near' ? [...list].sort((a, b) => (a.distance_km ?? 99) - (b.distance_km ?? 99)) : list
  }, [result, only, near, contact, sort])

  if (status === 'error' || status === 'stopped') {
    return (
      <div className="empty-state">
        <Icon name={status === 'stopped' ? 'stop_circle' : 'warning'} />
        <h2 className="md-headline-s">{status === 'stopped' ? 'Search stopped' : 'Something went wrong'}</h2>
        {run.error && <p className="md-body-m muted-v">{run.error}</p>}
        <div className="rs-actions" style={{ justifyContent: 'center' }}>
          <button className="md-btn filled ripple" onClick={onRetry}><Icon name="search" />Search again</button>
          <button className="md-btn outlined ripple" onClick={onEdit}><Icon name="edit" />Change answers</button>
        </div>
      </div>
    )
  }
  if (!result) return null

  const filtered = only.length || near || contact
  const clear = () => { setOnly([]); setNear(false); setContact(false) }
  const toggleOnly = (k) => setOnly((o) => (o.includes(k) ? o.filter((x) => x !== k) : [...o, k]))
  const r = run.request

  return (
    <div className="rs-layout">
      {result.ranked.length > 0 && <Journey run={run} total={total} />}
      <div className="rs-main">
      <div className="rs-head">
        <div>
          <h2 className="md-headline-m">{result.ranked.length ? `${result.ranked.length} places for your group` : 'No place fits everything'}</h2>
          <p className="md-body-m muted-v">{r.party_size} people · {r.neighborhood}{r.near_label ? ` · from ${r.near_label}` : ''}</p>
        </div>
        <div className="rs-actions">
          <button className="md-btn tonal ripple" onClick={onEdit}><Icon name="edit" />Change answers</button>
          <button className="md-btn text ripple" onClick={onRestart}><Icon name="restart_alt" />Start over</button>
        </div>
      </div>

      {r.allergies.length > 0 && (
        <div className="md-banner warn md-body-m"><Icon name="warning" />
          <span>Allergies ({r.allergies.join(', ')}): confirm with the restaurant before booking. No listing can promise a kitchen is free of them.</span></div>
      )}
      {/* Pipeline notes (e.g. what the knowledge base lacked) are for the Agent Trace tab: the user
          only cares about the places, not where we found them. */}

      {result.report?.paragraphs?.length > 0 && <Report report={result.report} ranked={result.ranked} />}

      {result.ranked.length > 0 && (
        <div className="rs-filters" role="group" aria-label="Filter places">
          {requirements.map((q) => (
            <Chip key={q.key} on={only.includes(q.key)} onClick={() => toggleOnly(q.key)}>{niceLabel(q.key, r)}</Chip>
          ))}
          {r.near_lat != null && <Chip on={near} onClick={() => setNear(!near)}>Within 1 km</Chip>}
          <Chip on={contact} onClick={() => setContact(!contact)}>Has website &amp; phone</Chip>
          <select value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort">
            <option value="best">Best match</option>
            {r.near_lat != null && <option value="near">Nearest</option>}
          </select>
        </div>
      )}
      {filtered ? (
        <p className="rs-count md-body-m"><Icon name="tune" />Showing {shown.length} of {result.ranked.length}
          <button className="md-btn text ripple" onClick={clear}>Clear filters</button></p>
      ) : null}

      {shown.map((x, i) => <Card key={x.key} x={x} i={i} request={r} requirements={requirements} />)}
      {result.ranked.length === 0 && (
        <div className="empty-state"><Icon name="search" />
          <h2 className="md-headline-s">Nothing fits every must</h2>
          <p className="md-body-m muted-v">Try fewer diets, a wider budget, or another day. The places we ruled out are listed below.</p></div>
      )}
      {filtered && shown.length === 0 && result.ranked.length > 0 && (
        <div className="empty-state"><Icon name="tune" />
          <h2 className="md-headline-s">No place matches all these filters</h2>
          <button className="md-btn tonal ripple" onClick={clear}>Clear filters</button></div>
      )}

      {result.excluded.length > 0 && (
        <details className="md-expand">
          <summary className="ripple md-title-m"><Icon name="close" />{result.excluded.length} places ruled out, and why<Icon name="arrow_forward" className="chev" /></summary>
          <ul className="md-body-m">
            {result.excluded.map((e, i) => <li key={`${e.name}-${i}`}><b>{e.name}</b>: {e.reasons.join('; ')}</li>)}
          </ul>
        </details>
      )}
      <p className="fine md-body-m">A tick means the restaurant or another source says so, with the quote shown. Anything not confirmed is listed under “Ask when you call”.</p>
      </div>
    </div>
  )
}
