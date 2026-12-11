import { useEffect, useState } from 'react'
import { getTests, runTests } from '../../api.js'
import { Pass, Tile } from './EvalsPage.jsx'

// The regression tests (tests/): pure code, no model calls, so they run as soon as the section opens.
export default function TestsPanel() {
  const [tests, setTests] = useState(null)
  const [result, setResult] = useState(null)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState(null)

  async function run() {
    setRunning(true); setError(null)
    try { setResult(await runTests()) } catch (e) { setError(e.message) } finally { setRunning(false) }
  }
  useEffect(() => { getTests().then((d) => setTests(d.tests), (e) => setError(e.message)); run() }, [])

  if (!tests) return <main className="ev">{error ? <div className="callout error">{error}</div> : <p className="muted">Loading…</p>}</main>
  return (
    <main className="ev">
      <section className="oe-card">
        <h3>Regression tests</h3>
        <p className="muted">The rules code decides, tested without calling a model. Most came from a failure found in an eval run or by the judge; the note under each name says which.</p>
        <div className="evp-row">
          <button className="primary" onClick={run} disabled={running}>{running ? 'Running…' : 'Run the tests again'}</button>
          {running && <span className="spinner" aria-hidden="true" />}
          {result && !running && <span className="muted">took {result.seconds}s · <code>uv run pytest</code></span>}
        </div>
        {error && <div className="callout error">{error}</div>}
        {result && (
          <div className="oe-stats">
            <Tile label="Passing" value={`${result.passed}/${tests.length}`} tone={result.failed ? 'bad' : 'ok'} />
            <Tile label="Failing" value={result.failed} tone={result.failed ? 'bad' : 'ok'} />
          </div>
        )}
        {result?.output && <details open><summary>pytest output</summary><pre className="evp-log">{result.output}</pre></details>}
        <table className="oe-table">
          <thead><tr><th>Test</th><th>What it guards against</th><th className="num">Result</th></tr></thead>
          <tbody>{tests.map((t) => {
            const o = result?.outcomes[t.name]
            return (
              <tr key={t.name} className={o && o !== 'passed' ? 'bad' : ''}>
                <td><code>{t.name.replace(/^test_/, '').replaceAll('_', ' ')}</code></td>
                <td className="muted">{t.why || '—'}</td>
                <td className="num">{o ? <Pass ok={o === 'passed'}>{o}</Pass> : <span className="muted">{running ? '…' : '—'}</span>}</td>
              </tr>
            )
          })}</tbody>
        </table>
      </section>
    </main>
  )
}
