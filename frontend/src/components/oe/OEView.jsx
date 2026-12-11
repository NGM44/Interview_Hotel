import { useEffect, useState } from 'react'
import { getOeRun } from '../../api.js'
import Trace from '../Trace.jsx'
import useOeRuns, { pct, runTime } from './useOeRuns.js'

// The Operation Excellence page: every run tagged OE, live. Pick one to read its prompt and agent
// log in the center and, at the end, its result with the grade (agent/oe.py).
export default function OEView({ options, status, hashRun }) {
  const { runs, error } = useOeRuns(status)
  const [selected, setSelected] = useState(hashRun)
  useEffect(() => { if (hashRun) setSelected(hashRun) }, [hashRun])
  const [run, setRun] = useState(null)
  const [runError, setRunError] = useState(null)

  const current = selected ?? runs?.[0]?.run_id ?? null
  useEffect(() => {
    if (!current) return
    let alive = true
    setRunError(null)
    getOeRun(current).then((r) => alive && setRun(r), (e) => alive && setRunError(e.message))
    return () => { alive = false }
  }, [current])

  return (
    <main className="oe-layout">
      <aside className="oe-list" aria-label="OE log">
        <div className="oe-list-head">
          <h2>OE log</h2>
          <span className="live"><span className="live-dot" />live</span>
        </div>
        {error && <p className="err oe-pad">{error}</p>}
        {runs?.length === 0 && (
          <p className="muted oe-pad">No runs tagged OE yet. Run a search in the User or Agent Trace tab and it appears here.</p>
        )}
        <ol>
          {runs?.map((r) => (
            <li key={r.run_id}>
              <button className={r.run_id === current ? 'oe-item on' : 'oe-item'}
                onClick={() => { setSelected(r.run_id); history.replaceState(null, '', `#oe/${r.run_id}`) }}>
                <span className="oe-tag">OE</span>
                <span className="oe-when">{runTime(r.run_id)}</span>
                <span className="oe-prompt">{r.prompt}</span>
                <span className="oe-meta">
                  <Score oe={r.oe} /> · {r.oe.picks} picks · {r.oe.from_kb} KB / {r.oe.from_web} web
                </span>
              </button>
            </li>
          ))}
        </ol>
      </aside>

      <section className="oe-center">
        {runError && <div className="callout error">{runError}</div>}
        {!run && !runError && runs?.length > 0 && <p className="muted">Loading…</p>}
        {run && run.run_id === current && <RunDetail run={run} agents={options.agents} />}
      </section>
    </main>
  )
}

function Score({ oe }) {
  const ok = oe.passed === oe.total
  return <b className={ok ? 'score ok' : 'score bad'}>{oe.passed}/{oe.total} checks</b>
}

function RunDetail({ run, agents }) {
  const { oe } = run
  return (
    <>
      <section className="oe-card">
        <h3><span className="oe-tag">OE</span> Prompt <span className="muted">· {run.run_id}</span></h3>
        <p className="oe-prompt-big">{run.prompt}</p>
        <div className="reqs">
          {run.requirements?.map((r) => (
            <span key={r.key} className={r.hard ? 'req hard' : 'req'}>{r.text}{r.hard ? ' · must' : ''}</span>
          ))}
        </div>
        <p className="muted">Each model prompt the agents sent is under “prompt and answer” in the log below.</p>
      </section>

      <section className="oe-card">
        <Trace agents={agents} steps={run.trace || []} status="done" traceFile={`traces/${run.run_id}.json`} />
      </section>

      <section className="oe-card">
        <h3>Result</h3>
        <div className="oe-stats">
          <Stat label="Checks passed" value={`${oe.passed}/${oe.total}`} tone={oe.passed === oe.total ? 'ok' : 'bad'} />
          <Stat label="Picks" value={oe.picks} />
          <Stat label="From knowledge base" value={oe.from_kb} />
          <Stat label="From web search" value={oe.from_web} />
          <Stat label="Time" value={`${oe.seconds}s`} />
          <Stat label="Model calls · tokens" value={`${oe.model_calls} · ${oe.tokens.toLocaleString()}`} />
        </div>

        {run.ranked?.length > 0 ? (
          <table className="oe-table">
            <thead><tr><th>#</th><th>Restaurant</th><th>Source</th><th className="num">Score</th><th className="num">Confirmed</th><th>To confirm</th></tr></thead>
            <tbody>
              {run.ranked.map((x) => {
                const js = Object.values(x.judgments)
                return (
                  <tr key={x.key}>
                    <td>{x.rank}</td>
                    <td>{x.name}</td>
                    <td><Origin origin={x.origin} /></td>
                    <td className="num">{x.overall}</td>
                    <td className="num">{js.filter((j) => j.status === 'match').length}/{js.length}</td>
                    <td>{x.to_confirm.length ? x.to_confirm.join(', ') : '—'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        ) : <p className="muted">No restaurant fit every must.</p>}

        <h4>Quality checks</h4>
        <ul className="oe-checks">
          {Object.entries(oe.checks).map(([k, c]) => (
            <li key={k} className={c.pass ? 'ok' : 'bad'}>
              <span aria-hidden="true">{c.pass ? '✓' : '✗'}</span> <code>{k}</code> {c.pass ? 'pass' : 'fail'}
              {!c.pass && <div className="muted">{c.detail}</div>}
            </li>
          ))}
        </ul>
        {run.report?.paragraphs?.length > 0 && (
          <details className="oe-report"><summary>Written report ({run.report.words} words)</summary>
            <p><b>{run.report.headline}</b></p>
            {run.report.paragraphs.map((p, i) => <p key={i}>{p}</p>)}
          </details>
        )}
        <p className="muted">Web share of picks: {pct(oe.from_web, oe.picks)}%.</p>
      </section>
    </>
  )
}

function Stat({ label, value, tone }) {
  return <div className={`oe-stat ${tone || ''}`}><span>{label}</span><b>{value}</b></div>
}

export function Origin({ origin }) {
  return <span className={`origin ${origin}`}>{origin === 'kb' ? 'Knowledge base' : 'Web search'}</span>
}
