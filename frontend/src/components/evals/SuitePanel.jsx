import { useEffect, useRef, useState } from 'react'
import { getSuite, getSuiteRun, runSuite } from '../../api.js'
import { pct, runTime } from '../oe/useOeRuns.js'
import { Pass, Tile } from './EvalsPage.jsx'

// The eval suite (evals/run_evals.py): run it, watch each case come in, and read any past run check by check.
export default function SuitePanel() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(null)
  const load = () => getSuite().then((d) => { setData(d); setError(null); return d }, (e) => setError(e.message))
  useEffect(() => { load().then((d) => d?.runs?.[0] && setSelected((s) => s ?? d.runs[0].id)) }, [])

  if (error) return <main className="ev"><div className="callout error">{error}</div></main>
  if (!data) return <main className="ev"><p className="muted">Loading…</p></main>
  return (
    <main className="ev">
      <RunControl cases={data.cases} busy={data.running} onDone={(id) => load().then(() => setSelected(id))} />
      <section className="oe-card">
        <h3>Past runs</h3>
        <p className="muted">Each row is one suite run, stored in <code>evals/results/</code>. Pick one to see every check.</p>
        <table className="oe-table">
          <thead><tr><th>When</th><th className="num">Case runs fully passing</th><th className="num">Checks passing</th><th /></tr></thead>
          <tbody>
            {data.runs.map((r) => (
              <tr key={r.id} className={selected === r.id ? 'evp-sel' : ''}>
                <td className="nowrap"><button className="link" onClick={() => setSelected(r.id)}>{runTime(r.id)}</button></td>
                <td className={`num ${r.runs_passed < r.runs ? 'bad' : ''}`}>{r.runs_passed}/{r.runs}</td>
                <td className={`num ${r.checks_passed < r.checks_total ? 'bad' : ''}`}>{r.checks_passed}/{r.checks_total} · {pct(r.checks_passed, r.checks_total)}%</td>
                <td className="muted">{r.complete ? '' : 'stopped early'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {selected && <RunDetail key={selected} id={selected} />}
      <Cases cases={data.cases} />
    </main>
  )
}

function RunControl({ cases, busy, onDone }) {
  const [chosen, setChosen] = useState(() => cases.map((c) => c.id))
  const [repeat, setRepeat] = useState(1)
  const [rows, setRows] = useState(null)
  const [total, setTotal] = useState(0)
  const [state, setState] = useState(busy ? 'elsewhere' : 'idle') // idle | running | done | error | elsewhere
  const [message, setMessage] = useState(null)
  const abort = useRef(null)
  useEffect(() => () => abort.current?.abort(), [])

  const n = chosen.length * repeat
  async function start() {
    const controller = new AbortController()
    abort.current = controller
    setRows([]); setState('running'); setMessage(null)
    try {
      await runSuite({ cases: chosen, repeat }, (ev) => {
        if (ev.type === 'start') setTotal(ev.total)
        if (ev.type === 'result') setRows((r) => [...r, ev.row])
        if (ev.type === 'done') { setState('done'); onDone(ev.run_id) }
        if (ev.type === 'error') { setState('error'); setMessage(ev.message) }
      }, controller.signal)
    } catch (e) {
      if (e.name !== 'AbortError') { setState('error'); setMessage(e.message) }
    }
  }
  const toggle = (id) => setChosen((c) => (c.includes(id) ? c.filter((x) => x !== id) : [...c, id]))

  return (
    <section className="oe-card">
      <h3>Run the eval suite</h3>
      <p className="muted">Runs the real pipeline (OpenAI and Tavily) on each case, then grades it in code. About 30 seconds per case run. The page can be left open; results are saved either way.</p>
      <div className="chips evp-cases" role="group" aria-label="Cases to run">
        {cases.map((c) => (
          <button key={c.id} type="button" className={chosen.includes(c.id) ? 'chip on' : 'chip'}
            aria-pressed={chosen.includes(c.id)} onClick={() => toggle(c.id)} disabled={state === 'running'}>{c.id}</button>
        ))}
      </div>
      <div className="evp-row">
        <label className="evp-inline">Runs per case
          <select value={repeat} onChange={(e) => setRepeat(+e.target.value)} disabled={state === 'running'}>
            {[1, 2, 3].map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
        </label>
        <button className="primary" onClick={start} disabled={!n || state === 'running' || state === 'elsewhere'}>
          {state === 'running' ? `Running… ${rows?.length ?? 0}/${total || n}` : `Run ${n} case run${n === 1 ? '' : 's'}`}
        </button>
        {state === 'running' && <span className="spinner" aria-hidden="true" />}
      </div>
      {state === 'elsewhere' && <div className="callout warn">A suite run is already in progress (started elsewhere). It will appear under Past runs when it finishes.</div>}
      {message && <div className="callout error">{message}</div>}
      {rows?.length > 0 && (
        <table className="oe-table">
          <thead><tr><th>Case</th><th className="num">Run</th><th className="num">Checks</th><th className="num">Seconds</th><th>Top 3</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={`${r.case}-${r.run}`}>
                <td><code>{r.case}</code>{Object.keys(r.failed).length > 0 && <ul className="evp-fails">{Object.entries(r.failed).map(([k, why]) => <li key={k}><b>{k}</b> <span className="muted">{why.slice(0, 180)}</span></li>)}</ul>}</td>
                <td className="num">{r.run}</td>
                <td className="num"><Pass ok={r.passed === r.total}>{r.passed}/{r.total}</Pass></td>
                <td className="num">{r.seconds}</td>
                <td>{r.top3.join(' · ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function RunDetail({ id }) {
  const [today, setToday] = useState(false)
  const [run, setRun] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => { setRun(null); getSuiteRun(id, today).then(setRun, (e) => setError(e.message)) }, [id, today])

  const rows = run?.rows ?? []
  const names = [...new Set(rows.flatMap((r) => Object.keys(r.checks)))]
  const flips = rows.flatMap((r) => Object.entries(r.checks).filter(([, c]) => 'was' in c && c.was !== c.pass)
    .map(([k, c]) => ({ row: r, check: k, ...c })))
  const fullyPassed = rows.filter((r) => r.passed === r.total).length
  const checks = rows.reduce((a, r) => [a[0] + r.passed, a[1] + r.total], [0, 0])

  return (
    <section className="oe-card">
      <h3>Run {runTime(id)}</h3>
      <div className="evp-row">
        <div className="tabs evp-toggle" role="group" aria-label="Grading">
          <button className={!today ? 'tab on' : 'tab'} aria-pressed={!today} onClick={() => setToday(false)}>Graded at the time</button>
          <button className={today ? 'tab on' : 'tab'} aria-pressed={today} onClick={() => setToday(true)}>Re-graded with today’s checks</button>
        </div>
        <span className="muted">{today ? 'Same stored outputs, today’s grading code, no model calls: shows what a grader fix changes.' : 'The verdicts saved when the run happened.'}</span>
      </div>
      {error && <div className="callout error">{error}</div>}
      {!run && !error && <p className="muted">Loading…</p>}
      {run && (
        <>
          <div className="oe-stats">
            <Tile label="Case runs fully passing" value={`${fullyPassed}/${rows.length}`} sub={`${pct(fullyPassed, rows.length)}%`} tone={fullyPassed < rows.length ? 'bad' : 'ok'} />
            <Tile label="Checks passing" value={`${checks[0]}/${checks[1]}`} sub={`${pct(checks[0], checks[1])}%`} tone={checks[0] < checks[1] ? 'bad' : 'ok'} />
            {today && <Tile label="Verdicts changed by today’s checks" value={flips.length} tone={flips.length ? 'bad' : 'ok'} />}
          </div>
          {today && flips.length > 0 && (
            <div className="callout warn">
              <b>Changed since the run was graded:</b>
              <ul className="evp-fails">{flips.map((f) => (
                <li key={`${f.row.case}-${f.row.run}-${f.check}`}><code>{f.row.case}</code> run {f.row.run}: <b>{f.check}</b> was {f.was ? 'pass' : 'fail'}, now {f.pass ? 'pass' : 'fail'}. <span className="muted">{f.detail.slice(0, 200)}</span></li>
              ))}</ul>
            </div>
          )}
          <h4>Each check across this run</h4>
          <table className="oe-table">
            <thead><tr><th>Check</th><th className="num">Passed</th></tr></thead>
            <tbody>{names.map((k) => {
              const graded = rows.filter((r) => r.checks[k])
              const ok = graded.filter((r) => r.checks[k].pass).length
              return <tr key={k} className={ok < graded.length ? 'bad' : ''}><td><code>{k}</code></td><td className="num">{ok}/{graded.length}</td></tr>
            })}</tbody>
          </table>
          <h4>Each case run</h4>
          <div className="evp-caseruns">
            {rows.map((r) => (
              <details key={`${r.case}-${r.run}`} className="evp-caserun" open={r.passed < r.total}>
                <summary>
                  <Pass ok={r.passed === r.total}>{r.passed}/{r.total}</Pass>
                  <code>{r.case}</code> <span className="muted">run {r.run} · {r.seconds}s · {r.top3.join(' · ')}</span>
                </summary>
                {r.headline && <p className="evp-headline">Report: “{r.headline}”</p>}
                <ul className="oe-checks">
                  {Object.entries(r.checks).map(([k, c]) => (
                    <li key={k} className={c.pass ? 'ok' : 'bad'}>
                      <span>{c.pass ? '✓' : '✗'}</span> <code>{k}</code>{' '}
                      {'was' in c && c.was !== c.pass && <em className="evp-flip">changed</em>}{' '}
                      <span className="muted">{c.detail.slice(0, 240)}</span>
                    </li>
                  ))}
                </ul>
              </details>
            ))}
          </div>
        </>
      )}
    </section>
  )
}

// The pass rules, as written in evals/cases.json before any run.
function Cases({ cases }) {
  const rule = (k, v) => {
    if (Array.isArray(v)) return `${k}: ${v.join(', ')}`
    if (v && typeof v === 'object') return `${k}: ${Object.entries(v).map(([a, b]) => `${a} ${typeof b === 'object' ? JSON.stringify(b) : b}`).join('; ')}`
    return `${k}: ${v}`
  }
  return (
    <section className="oe-card">
      <h3>The cases and their pass rules</h3>
      <p className="muted">From <code>evals/cases.json</code>, written before the runs. Every run also gets the global checks (pipeline complete, contact on picks, evidence on claims, no hard conflict, report checked…).</p>
      <table className="oe-table">
        <thead><tr><th>Case</th><th>Why it exists</th><th>Pass rules</th></tr></thead>
        <tbody>{cases.map((c) => (
          <tr key={c.id}>
            <td><code>{c.id}</code></td>
            <td>{c.why}</td>
            <td><ul className="evp-rules">{Object.entries(c.expect).map(([k, v]) => <li key={k}>{rule(k, v)}</li>)}</ul></td>
          </tr>
        ))}</tbody>
      </table>
    </section>
  )
}
