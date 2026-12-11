import { useEffect, useState } from 'react'
import Wizard from './Wizard.jsx'
import Searching from './Searching.jsx'
import Results from './Results.jsx'
import { rippleHandler } from './ripple.js'
import { EMPTY_FORM } from '../../request.js'
import './user.css'

// The User tab (Material Design 3): one question at a time, then the search, then the suggestions.
export default function UserView({ options, form, setForm, run, status, onSubmit, onCancel }) {
  const [asking, setAsking] = useState(!run)
  const [startAt, setStartAt] = useState(0)

  // When the search finishes, hold the finished step list for a moment so its last counts can be
  // read, then reveal the results at the top of the page.
  const [revealed, setRevealed] = useState(run)
  useEffect(() => {
    if (status !== 'done' || revealed === run) return
    const t = setTimeout(() => { setRevealed(run); scrollTo({ top: 0, behavior: 'smooth' }) }, 1500)
    return () => clearTimeout(t)
  }, [status, run, revealed])
  const holding = status === 'done' && revealed !== run

  const search = () => { setAsking(false); scrollTo({ top: 0 }); onSubmit() }
  const ask = (step) => { setStartAt(step); setAsking(true); scrollTo({ top: 0 }) }

  let body
  const total = run ? options.neighborhoods.find((h) => h.name === run.request.neighborhood)?.restaurants ?? 0 : 0
  if ((status === 'running' || holding) && !asking) body = (
    <Searching run={run} status={status} onCancel={onCancel} total={total} />
  )
  else if (asking || !run) {
    body = <Wizard key={startAt} options={options} form={form} setForm={setForm} onSearch={search} startAt={startAt} />
  } else {
    body = <Results run={run} status={status} total={total} onEdit={() => ask('review')} onRetry={search}
      onRestart={() => { setForm(EMPTY_FORM); ask(0) }} />
  }
  return <main className="user" onPointerDown={rippleHandler}><div className="user-inner">{body}</div></main>
}
