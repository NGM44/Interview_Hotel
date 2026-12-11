import { host, shortLabel } from '../format.js'

const MARK = { match: '✓', mismatch: '✗', unknown: '?' }
const WORD = { match: 'Confirmed', mismatch: 'Conflict', unknown: 'Not stated' }

function Judgment({ req, j }) {
  return (
    <li className={`judgment ${j.status}`}>
      <span className="mark" aria-label={WORD[j.status]}>{MARK[j.status]}</span>
      <div>
        <div className="req-text">
          {req.text}{req.hard && <span className="must">must</span>}
          {j.from === 'web' && <span className="small-tag">from the web</span>}
        </div>
        {j.status === 'unknown'
          ? <div className="missing">{j.evidence || 'not stated'}</div>
          : (
            <div className="evidence">
              <q>{j.evidence.replace(/^[\s"“”']+|[\s"“”']+$/g, '')}</q>
              {j.source_url && <a href={j.source_url} target="_blank" rel="noreferrer">{host(j.source_url)}</a>}
              {j.basis === 'inferred' && <span className="small-tag warn">inferred: quote not found on the page</span>}
              {j.basis === 'computed' && <span className="small-tag">computed from menu prices</span>}
            </div>
          )}
      </div>
    </li>
  )
}

function Pick({ x, requirements, request }) {
  return (
    <article className="pick">
      <header>
        <span className="rank">{x.rank}</span>
        <div className="pick-name">
          <h3>{x.name}</h3>
          <div className="meta">
            {x.origin === 'kb'
              ? <span className="src kb">Knowledge base{x.coverage === 'osm_only' ? ' · map data only' : ''}</span>
              : <span className="src web">Found on the web{x.area ? ` · in ${x.area}` : ' · location unknown'}</span>}
            {x.distance_km != null ? <span>{x.distance_km.toFixed(1)} km away</span> : <span>distance unknown</span>}
            {x.address && <span>{x.address.replace(/, San Francisco, CA.*$/, '')}</span>}
          </div>
          <div className="contact">
            {x.website ? <a href={x.website} target="_blank" rel="noreferrer">{host(x.website)}</a> : <span className="none">no website</span>}
            {x.phone ? <a href={`tel:${x.phone.replace(/[^+\d]/g, '')}`}>{x.phone}</a> : <span className="none">no phone</span>}
          </div>
        </div>
        <div className="score" title={`fit ${x.fit} · trust ${x.trust}`}>
          <b>{x.overall}</b>
          <span>fit {x.fit} · trust {x.trust}</span>
          {x.penalties?.length > 0 && (
            <ul className="penalties" aria-label="Score lowered">
              {x.penalties.map((p) => <li key={p.why}>×{p.factor} {p.why}</li>)}
            </ul>
          )}
        </div>
      </header>
      <ul className="judgments">
        {requirements.map((r) => x.judgments[r.key] && <Judgment key={r.key} req={r} j={x.judgments[r.key]} />)}
      </ul>
      {x.to_confirm.length > 0 && (
        <p className="confirm">Call to confirm: {x.to_confirm.map((k) => shortLabel(k, request)).join(', ')}</p>
      )}
    </article>
  )
}

export default function Picks({ result, request }) {
  const { ranked, excluded, notes, requirements } = result
  return (
    <div className="picks">
      <div className="summary">
        <h2>{ranked.length ? `${ranked.length} picks` : 'No restaurant fits every must'}</h2>
        <p>
          Ranked by how many requirements each place confirms with a quote, how close it is, and how well its
          facts are verified. A <b>?</b> counts as zero: nothing is assumed. Places outside the neighborhood or
          without a website or phone stay in the list with a lower score.
        </p>
      </div>

      {request.allergies.length > 0 && (
        <div className="callout warn">
          Allergies ({request.allergies.join(', ')}): always confirm with the restaurant before booking. No listing
          can guarantee a kitchen is free of an allergen.
        </div>
      )}
      {notes.map((n) => <div className="callout" key={n}>{n}</div>)}

      {ranked.map((x) => <Pick key={x.key} x={x} requirements={requirements} request={request} />)}

      {excluded.length > 0 && (
        <details className="excluded" open={ranked.length === 0}>
          <summary>{excluded.length} excluded, and why</summary>
          <ul>
            {excluded.map((e, i) => (
              <li key={`${e.name}-${i}`}><b>{e.name}</b> <span className="stage">{e.stage}</span><br />{e.reasons.join('; ')}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
