import { useEffect, useMemo, useRef, useState } from 'react'
import { getJudge, runJudge, saveLabels } from '../../api.js'
import { pct } from '../oe/useOeRuns.js'
import { Pass, Tile } from './EvalsPage.jsx'

const VERDICTS = ['supports', 'weak', 'does_not_support']
const LABEL = { supports: 'supports', weak: 'weak', does_not_support: 'does not support' }
const REQ = { budget: 'Budget', cuisine: 'Cuisine', diet: 'Diet', open: 'Open then', party: 'Seats the group', style: 'Style' }
const CRITERIA = [['faithful', 'Faithful to the facts'], ['honest_gaps', 'Honest about gaps'], ['sound_pick', 'Sound first pick'], ['voice', 'In voice']]

// The LLM judge (evals/judge.py): its latest verdicts, the reports it failed, and the review sheet where
// a person grades the judge.
export default function JudgePanel() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const load = () => getJudge().then((d) => { setData(d); setError(null) }, (e) => setError(e.message))
  useEffect(() => { load() }, [])

  if (error) return <main className="ev"><div className="callout error">{error}</div></main>
  if (!data) return <main className="ev"><p className="muted">Loading…</p></main>
  const s = data.latest?.summary
  return (
    <main className="ev">
      <RunJudge busy={data.running} onDone={load} />
      {!s && <div className="empty"><h2>The judge hasn’t run yet</h2><p>Run it above: it grades every stored run.</p></div>}
      {s && (
        <>
          <section className="oe-card">
            <h3>Latest verdicts <span className="muted">{new Date(s.judged_at).toLocaleString()} · {s.judge_model}</span></h3>
            <p className="muted">
              Its verdicts count only if it first agrees with the known-answer claims in <code>evals/judge_cases.json</code>.
              Each claim is one analyzer decision: this quote meets this requirement.
            </p>
            <div className="oe-stats">
              <Tile label="Self-check (known answers)" value={`${s.self_check.agreed}/${s.self_check.cases}`}
                sub={s.self_check.misses.length ? `${s.self_check.misses.length} missed` : 'all agreed'} tone={s.self_check.misses.length ? 'bad' : 'ok'} />
              <Tile label="Claims supported" value={`${s.verdicts.supports}/${s.claims}`} sub={`${pct(s.verdicts.supports, s.claims)}% · ${s.runs} runs`} />
              <Tile label="Weak or unsupported" value={(s.verdicts.weak || 0) + (s.verdicts.does_not_support || 0)} sub={`${s.verdicts.weak || 0} weak · ${s.verdicts.does_not_support || 0} not`} tone="bad" />
              <Tile label="…of them in a top-4 pick" value={s.not_supported_in_top_4} sub="the writer can state them as fact" tone={s.not_supported_in_top_4 ? 'bad' : 'ok'} />
              <Tile label="Reports passing" value={`${s.reports.passed}/${s.reports.judged}`} tone={s.reports.passed < s.reports.judged ? 'bad' : 'ok'} />
            </div>
            {s.self_check.misses.length > 0 && (
              <div className="callout error">Missed known answers, so treat these verdicts with care: {s.self_check.misses.map((m) => `${m.case} (expected ${m.expected}, judge said ${m.judge})`).join(' · ')}</div>
            )}
            <h4>By requirement</h4>
            <ByRequirement by={s.by_requirement} />
            {s.latest_eval_run && (
              <p className="muted">Latest complete eval run (<code>{s.latest_eval_run.folder}</code>): {s.latest_eval_run.verdicts.supports}/{s.latest_eval_run.claims} claims supported.</p>
            )}
          </section>
          <Reports reports={data.latest.reports} />
          <Flagged claims={data.latest.flagged} />
        </>
      )}
      <ReviewSheet sheet={data.sheet} agreement={data.agreement} />
    </main>
  )
}

function RunJudge({ busy, onDone }) {
  const [log, setLog] = useState([])
  const [state, setState] = useState(busy ? 'elsewhere' : 'idle')
  const abort = useRef(null)
  useEffect(() => () => abort.current?.abort(), [])
  async function start() {
    const controller = new AbortController()
    abort.current = controller
    setLog([]); setState('running')
    try {
      await runJudge((ev) => {
        if (ev.type === 'log') setLog((l) => [...l, ev.text])
        if (ev.type === 'done') { setState('done'); onDone() }
        if (ev.type === 'error') { setState('error'); setLog((l) => [...l, `Error: ${ev.message}`]) }
      }, controller.signal)
    } catch (e) {
      if (e.name !== 'AbortError') { setState('error'); setLog((l) => [...l, e.message]) }
    }
  }
  return (
    <section className="oe-card">
      <h3>Run the judge</h3>
      <p className="muted">Grades every stored run (eval runs and planner searches). Verdicts are cached, so only new claims and new reports call the model; a rubric change re-judges everything.</p>
      <div className="evp-row">
        <button className="primary" onClick={start} disabled={state === 'running' || state === 'elsewhere'}>{state === 'running' ? 'Judging…' : 'Run the judge'}</button>
        {state === 'running' && <span className="spinner" aria-hidden="true" />}
      </div>
      {state === 'elsewhere' && <div className="callout warn">The judge is already running (started elsewhere). Reload this section when it finishes.</div>}
      {log.length > 0 && <pre className="evp-log">{log.join('\n')}</pre>}
    </section>
  )
}

function ByRequirement({ by }) {
  const rows = Object.entries(by).map(([k, v]) => ({ k, s: v.supports || 0, w: v.weak || 0, n: v.does_not_support || 0 }))
    .map((r) => ({ ...r, t: r.s + r.w + r.n })).sort((a, b) => a.s / a.t - b.s / b.t)
  return (
    <div className="evp-bars">
      <div className="legend"><span><i className="sw evp-s" />supports</span><span><i className="sw evp-w" />weak</span><span><i className="sw evp-n" />does not support</span></div>
      {rows.map((r) => (
        <div key={r.k} className="rank-row" title={`${REQ[r.k] || r.k}: ${r.s} supports, ${r.w} weak, ${r.n} does not support`}>
          <span className="evp-bar-label">{REQ[r.k] || r.k}</span>
          <div className="rank-track">
            {[['s', r.s], ['w', r.w], ['n', r.n]].map(([c, v]) => v > 0 && (
              <div key={c} className={`seg evp-${c}`} style={{ width: `${(100 * v) / r.t}%` }}>{v}</div>
            ))}
          </div>
          <span className="num evp-bar-pct">{pct(r.s, r.t)}%</span>
        </div>
      ))}
    </div>
  )
}

function Reports({ reports }) {
  return (
    <section className="oe-card">
      <h3>Writer reports</h3>
      <p className="muted">Each report is graded against the brief the writer was given: the same facts, nothing more.</p>
      {reports.length === 0 && <p className="muted">No reports yet. Runs from before the writer agent have none.</p>}
      {reports.map((r) => (
        <details key={r.run} className="evp-caserun" open={!r.passed}>
          <summary><Pass ok={r.passed} /> <b>{r.headline || '(no headline)'}</b> <span className="muted">{r.run}</span></summary>
          {!r.passed && r.worst_issue && <p className="evp-headline">Worst issue: {r.worst_issue}</p>}
          <ul className="oe-checks">
            {CRITERIA.map(([k, label]) => r[k] && (
              <li key={k} className={r[k].passed ? 'ok' : 'bad'}>
                <span>{r[k].passed ? '✓' : '✗'}</span> <b>{label}</b>{' '}
                {!r[k].passed && r[k].quote && <q>{r[k].quote}</q>} <span className="muted">{r[k].reason}</span>
              </li>
            ))}
          </ul>
        </details>
      ))}
    </section>
  )
}

function Flagged({ claims }) {
  const [verdict, setVerdict] = useState('')
  const [req, setReq] = useState('')
  const [topOnly, setTopOnly] = useState(true)
  const shown = useMemo(() => claims.filter((c) => (!verdict || c.verdict === verdict) && (!req || c.requirement_key === req) && (!topOnly || c.shown_top)), [claims, verdict, req, topOnly])
  const keys = [...new Set(claims.map((c) => c.requirement_key))]
  return (
    <section className="oe-card">
      <h3>Claims the judge didn’t accept</h3>
      <div className="evp-row evp-filters">
        <label className="evp-inline">Verdict
          <select value={verdict} onChange={(e) => setVerdict(e.target.value)}>
            <option value="">weak or not</option><option value="weak">weak</option><option value="does_not_support">does not support</option>
          </select>
        </label>
        <label className="evp-inline">Requirement
          <select value={req} onChange={(e) => setReq(e.target.value)}>
            <option value="">all</option>{keys.map((k) => <option key={k} value={k}>{REQ[k] || k}</option>)}
          </select>
        </label>
        <label className="evp-check"><input type="checkbox" checked={topOnly} onChange={(e) => setTopOnly(e.target.checked)} /> only in a top-4 pick</label>
        <span className="muted">{shown.length} of {claims.length}</span>
      </div>
      <table className="oe-table">
        <thead><tr><th>Restaurant</th><th>Claim</th><th>Quote the analyzer used</th><th>Judge</th></tr></thead>
        <tbody>{shown.map((c) => (
          <tr key={c.id}>
            <td>{c.restaurant}{c.source_url && <> · <a href={c.source_url} target="_blank" rel="noreferrer">source</a></>}</td>
            <td>{c.requirement} <span className="muted">({c.status})</span></td>
            <td className="evp-quote">{c.evidence.replace(/^["“]|["”]$/g, '')}</td>
            <td><span className={`evp-verdict ${c.verdict}`}>{LABEL[c.verdict]}</span><div className="muted">{c.reason}</div></td>
          </tr>
        ))}</tbody>
      </table>
    </section>
  )
}

// The human check on the judge: label a sample, see how often the judge agrees.
function ReviewSheet({ sheet, agreement: initial }) {
  const [labels, setLabels] = useState(() => Object.fromEntries(sheet.map((r) => [r.id, r.human_verdict])))
  const [agreement, setAgreement] = useState(initial)
  const [state, setState] = useState('saved') // saved | dirty | saving
  const [error, setError] = useState(null)
  if (!sheet.length) return null
  const set = (id, v) => { setLabels((l) => ({ ...l, [id]: v })); setState('dirty') }
  async function save() {
    setState('saving'); setError(null)
    try {
      const res = await saveLabels(labels)
      setAgreement(res.agreement); setState('saved')
    } catch (e) { setError(e.message); setState('dirty') }
  }
  const done = Object.values(labels).filter(Boolean).length
  return (
    <section className="oe-card">
      <h3>Check the judge</h3>
      <p className="muted">
        A sample of {sheet.length} claims, mostly ones the judge rejected. Give your own verdict without
        leaning on the judge’s; saving writes <code>evals/judge/review_sheet.csv</code>, the same file
        <code> uv run -m evals.judge --calibrate</code> reads.
      </p>
      <div className="oe-stats">
        <Tile label="Labelled by you" value={`${done}/${sheet.length}`} />
        <Tile label="Judge agrees with you" value={agreement.labelled ? `${agreement.agree}/${agreement.labelled}` : '—'}
          sub={agreement.labelled ? `${Math.round(agreement.rate * 100)}%` : 'label some claims first'}
          tone={agreement.labelled ? (agreement.rate >= 0.8 ? 'ok' : 'bad') : ''} />
      </div>
      {agreement.disagreements && Object.keys(agreement.disagreements).length > 0 && (
        <p className="muted">Disagreements: {Object.entries(agreement.disagreements).map(([k, n]) => `${k.replaceAll('_', ' ')} ×${n}`).join(' · ')}</p>
      )}
      <table className="oe-table">
        <thead><tr><th>Restaurant</th><th>Claim</th><th>Quote</th><th>Your verdict</th><th>Judge</th></tr></thead>
        <tbody>{sheet.map((r) => {
          const mine = labels[r.id]
          return (
            <tr key={r.id} className={mine && mine !== r.judge_verdict ? 'evp-disagree' : ''}>
              <td>{r.restaurant}</td>
              <td>{r.requirement}</td>
              <td className="evp-quote">{r.quote.replace(/^["“]|["”]$/g, '')}</td>
              <td>
                <div className="chips" role="radiogroup" aria-label={`Your verdict for ${r.restaurant}: ${r.requirement}`}>
                  {VERDICTS.map((v) => (
                    <button key={v} type="button" role="radio" aria-checked={mine === v} className={mine === v ? 'chip on' : 'chip'}
                      onClick={() => set(r.id, mine === v ? '' : v)}>{LABEL[v]}</button>
                  ))}
                </div>
              </td>
              <td>{mine
                ? <><span className={`evp-verdict ${r.judge_verdict}`}>{LABEL[r.judge_verdict]}</span><div className="muted">{r.judge_reason}</div></>
                : <span className="muted">shown once you label</span>}</td>
            </tr>
          )
        })}</tbody>
      </table>
      <div className="evp-row evp-save">
        <button className="primary" onClick={save} disabled={state !== 'dirty'}>{state === 'saving' ? 'Saving…' : state === 'saved' ? 'Saved' : 'Save my labels'}</button>
        {error && <span className="callout error">{error}</span>}
      </div>
    </section>
  )
}
