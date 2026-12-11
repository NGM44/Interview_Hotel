import { useEffect, useRef, useState } from 'react'
import { Origin } from './OEView.jsx'
import ReviewChat from './ReviewChat.jsx'
import useOeRuns, { pct, runTime } from './useOeRuns.js'

// The Evals page: how good the OE runs' results are, and how many top picks came from web search
// rather than the knowledge base. Built from the OE runs in the chosen dates that are ticked; the
// unticked runs are remembered between visits, so a new live run counts until it is unticked.
const SKIP_KEY = 'oe-evals-unticked'
const runDay = (id) => `${id.slice(0, 4)}-${id.slice(4, 6)}-${id.slice(6, 8)}`  // "20261211-..." -> "2026-12-11"

export default function EvalsView({ status }) {
  const { runs, error } = useOeRuns(status)
  const [skip, setSkip] = useState(() => new Set(JSON.parse(localStorage.getItem(SKIP_KEY) || '[]')))
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  useEffect(() => { localStorage.setItem(SKIP_KEY, JSON.stringify([...skip])) }, [skip])
  if (error) return <main className="ev"><div className="callout error">{error}</div></main>
  if (!runs) return <main className="ev"><p className="muted">Loading…</p></main>
  if (runs.length === 0) {
    return <main className="ev"><div className="empty"><h2>No OE runs yet</h2>
      <p>Every search is tagged OE and graded when it finishes. Run one in the User or Agent Trace tab.</p></div></main>
  }

  const inDates = runs.filter((r) => (!from || runDay(r.run_id) >= from) && (!to || runDay(r.run_id) <= to))
  const sel = inDates.filter((r) => !skip.has(r.run_id))
  const tick = (ids, on) => setSkip((s) => {
    const n = new Set(s)
    ids.forEach((id) => (on ? n.delete(id) : n.add(id)))
    return n
  })
  const days = runs.map((r) => runDay(r.run_id)).sort()

  // Only the top 5 of each run: runs saved before the 5-pick limit (agent/agents/scorer.py) have more.
  const top5 = (r) => r.picks.filter((p) => p.rank <= 5)
  const picks = sel.flatMap(top5)
  const kb = picks.filter((p) => p.origin === 'kb').length
  const web = picks.length - kb
  const tops = sel.filter((r) => r.picks.length)
  const topWeb = tops.filter((r) => r.picks[0].origin === 'web').length
  const perfect = sel.filter((r) => r.oe.passed === r.oe.total).length
  const checkNames = [...new Set(sel.flatMap((r) => Object.keys(r.oe.checks)))]
  const ranks = [1, 2, 3, 4, 5].map((rank) => {
    const at = picks.filter((p) => p.rank === rank)
    return { rank, kb: at.filter((p) => p.origin === 'kb').length, web: at.filter((p) => p.origin === 'web').length }
  })

  return (
    <main className={sel.length ? 'ev with-chat' : 'ev'}>
      <div className="ev-main">
      <div className="ev-head">
        <h2>Evals · OE runs</h2>
        <span className="live"><span className="live-dot" />live · {runs.length} runs</span>
      </div>

      <div className="ev-filters" role="group" aria-label="Which runs to count">
        <label>From <input type="date" value={from} min={days[0]} max={to || days.at(-1)} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>To <input type="date" value={to} min={from || days[0]} max={days.at(-1)} onChange={(e) => setTo(e.target.value)} /></label>
        {(from || to) && <button className="link-btn" onClick={() => { setFrom(''); setTo('') }}>All dates</button>}
        <span className="ev-sep" />
        <button className="link-btn" onClick={() => tick(inDates.map((r) => r.run_id), true)}>Select all</button>
        <button className="link-btn" onClick={() => tick(inDates.map((r) => r.run_id), false)}>Select none</button>
        <span className="muted">{sel.length} of {inDates.length} runs selected
          {inDates.length < runs.length && ` (${runs.length - inDates.length} outside the dates)`}</span>
      </div>

      {sel.length === 0 ? (
        <div className="empty"><h2>No runs selected</h2><p>Tick runs in the table below, use “Select all”, or widen the dates.</p></div>
      ) : <>
      <div className="oe-stats">
        <Tile label="Runs passing every check" value={`${perfect}/${sel.length}`} sub={`${pct(perfect, sel.length)}%`} />
        <Tile label="Top picks shown" value={picks.length} sub={`${(picks.length / sel.length).toFixed(1)} per run`} />
        <Tile label="From web search" value={web} sub={`${pct(web, picks.length)}% of picks`} />
        <Tile label="From knowledge base" value={kb} sub={`${pct(kb, picks.length)}% of picks`} />
        <Tile label="#1 pick from web search" value={`${topWeb}/${tops.length}`} sub={`${pct(topWeb, tops.length)}% of runs`} />
      </div>

      <section className="oe-card">
        <h3>Where each rank's pick came from</h3>
        <p className="muted">Count of picks at each position across the {sel.length} selected runs.</p>
        <RankChart ranks={ranks} />
      </section>

      <section className="oe-card">
        <h3>Quality checks across runs</h3>
        <table className="oe-table">
          <thead><tr><th>Check</th><th className="num">Passed</th><th className="num">Rate</th></tr></thead>
          <tbody>
            {checkNames.map((k) => {
              const graded = sel.filter((r) => r.oe.checks[k])
              const ok = graded.filter((r) => r.oe.checks[k].pass).length
              return (
                <tr key={k} className={ok < graded.length ? 'bad' : ''}>
                  <td><code>{k}</code></td><td className="num">{ok}/{graded.length}</td>
                  <td className="num">{pct(ok, graded.length)}%</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </section>
      </>}

      <section className="oe-card">
        <h3>Runs {from || to ? 'in these dates' : ''}</h3>
        <table className="oe-table">
          <thead><tr><th><AllBox runs={inDates} skip={skip} tick={tick} /></th><th>When</th><th>Prompt</th><th className="num">Checks</th><th className="num">KB (top 5)</th>
            <th className="num">Web (top 5)</th><th>#1 pick</th></tr></thead>
          <tbody>
            {inDates.map((r) => (
              <tr key={r.run_id} className={skip.has(r.run_id) ? 'off' : ''}>
                <td><input type="checkbox" checked={!skip.has(r.run_id)} aria-label={`Count run ${r.run_id}`}
                  onChange={(e) => tick([r.run_id], e.target.checked)} /></td>
                <td className="nowrap"><a href={`#oe/${r.run_id}`} title="Open in Operation Excellence">{runTime(r.run_id)}</a></td>
                <td>{r.prompt}</td>
                <td className={`num ${r.oe.passed < r.oe.total ? 'bad' : ''}`}>{r.oe.passed}/{r.oe.total}</td>
                <td className="num">{top5(r).filter((p) => p.origin === 'kb').length}</td>
                <td className="num">{top5(r).filter((p) => p.origin === 'web').length}</td>
                <td>{r.picks[0] ? <>{r.picks[0].name} <Origin origin={r.picks[0].origin} /></> : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      </div>
      {sel.length > 0 && <ReviewChat runIds={sel.map((r) => r.run_id)} />}
    </main>
  )
}

// The header checkbox: ticks or unticks every run in the dates; shows a dash when only some are ticked.
function AllBox({ runs, skip, tick }) {
  const ref = useRef(null)
  const on = runs.filter((r) => !skip.has(r.run_id)).length
  useEffect(() => { if (ref.current) ref.current.indeterminate = on > 0 && on < runs.length })
  return <input ref={ref} type="checkbox" checked={runs.length > 0 && on === runs.length} aria-label="Select all runs"
    onChange={(e) => tick(runs.map((r) => r.run_id), e.target.checked)} />
}

function Tile({ label, value, sub }) {
  return <div className="oe-stat"><span>{label}</span><b>{value}</b><small>{sub}</small></div>
}

// Stacked horizontal bars, one per rank: knowledge base (blue) then web search (orange). Counts are
// written on the bars and shown on hover, and the table below them repeats the numbers.
function RankChart({ ranks }) {
  const [hover, setHover] = useState(null)
  const max = Math.max(1, ...ranks.map((r) => r.kb + r.web))
  return (
    <div className="rank-chart">
      <div className="legend">
        <span><i className="sw kb" />Knowledge base</span><span><i className="sw web" />Web search</span>
      </div>
      {ranks.map((r) => {
        const n = r.kb + r.web
        return (
          <div key={r.rank} className="rank-row" onMouseEnter={() => setHover(r.rank)} onMouseLeave={() => setHover(null)}>
            <span className="rank-label">#{r.rank}</span>
            <div className="rank-track">
              {r.kb > 0 && <div className="seg kb" style={{ width: `${(100 * r.kb) / max}%` }}>{r.kb}</div>}
              {r.web > 0 && <div className="seg web" style={{ width: `${(100 * r.web) / max}%` }}>{r.web}</div>}
              {n === 0 && <span className="muted">no picks</span>}
              {hover === r.rank && n > 0 && (
                <div className="tip" role="tooltip">
                  Rank #{r.rank}: {r.kb} knowledge base, {r.web} web search ({pct(r.web, n)}% web)
                </div>
              )}
            </div>
          </div>
        )
      })}
      <details><summary>Table view</summary>
        <table className="oe-table">
          <thead><tr><th>Rank</th><th className="num">Knowledge base</th><th className="num">Web search</th><th className="num">Web share</th></tr></thead>
          <tbody>{ranks.map((r) => (
            <tr key={r.rank}><td>#{r.rank}</td><td className="num">{r.kb}</td><td className="num">{r.web}</td>
              <td className="num">{pct(r.web, r.kb + r.web)}%</td></tr>
          ))}</tbody>
        </table>
      </details>
    </div>
  )
}
