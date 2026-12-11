import { useEffect, useState } from 'react'
import OeRuns from '../oe/EvalsView.jsx'
import SuitePanel from './SuitePanel.jsx'
import TestsPanel from './TestsPanel.jsx'
import JudgePanel from './JudgePanel.jsx'
import './evals.css'

// The Evals page: every layer of evaluation in one place, each one a section with its own address
// (#evals/suite, #evals/tests, #evals/judge, #evals/live).
const SECTIONS = [
  { id: 'suite', label: 'Eval suite', kind: 'Code checks', what: 'Fixed cases run through the whole pipeline, each graded in code against pass rules written before the run.' },
  { id: 'tests', label: 'Regression tests', kind: 'Code', what: 'Unit tests for the rules code decides (hours, holidays, diet, penalties, name merging), each from a failure we found.' },
  { id: 'judge', label: 'LLM judge', kind: 'Model + human', what: 'gpt-5.4 grades what code can’t: does each quote support its claim, and is each report faithful. You check the judge.' },
  { id: 'live', label: 'Operation Excellence', kind: 'Code checks', what: 'Every search from the planner, graded as it finishes.' },
]
const fromHash = () => {
  const [tab, section] = location.hash.slice(1).split('/')
  return tab === 'evals' && SECTIONS.some((s) => s.id === section) ? section : 'suite'
}

export default function EvalsPage(props) {
  const [section, setSection] = useState(fromHash)
  useEffect(() => {
    const onHash = () => setSection(fromHash())
    addEventListener('hashchange', onHash)
    return () => removeEventListener('hashchange', onHash)
  }, [])

  return (
    <div className="evp">
      <nav className="evp-layers" aria-label="Eval layers">
        {SECTIONS.map((s) => (
          <a key={s.id} href={`#evals/${s.id}`} className={section === s.id ? 'evp-layer on' : 'evp-layer'}
            aria-current={section === s.id ? 'page' : undefined}>
            <span className="evp-kind">{s.kind}</span>
            <b>{s.label}</b>
            <small>{s.what}</small>
          </a>
        ))}
      </nav>
      {section === 'suite' && <SuitePanel />}
      {section === 'tests' && <TestsPanel />}
      {section === 'judge' && <JudgePanel />}
      {section === 'live' && <OeRuns {...props} />}
    </div>
  )
}

export function Tile({ label, value, sub, tone }) {
  return <div className={`oe-stat ${tone || ''}`}><span>{label}</span><b>{value}</b>{sub && <small>{sub}</small>}</div>
}

export function Pass({ ok, children }) {
  return <span className={`evp-pass ${ok ? 'ok' : 'bad'}`}>{children ?? (ok ? 'pass' : 'fail')}</span>
}
