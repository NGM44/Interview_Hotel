import { useEffect, useState } from 'react'
import { Icon, Spinner } from './md.jsx'

// What each agent is doing, in the user's words, with how many places it kept out of how many.
// `active` shows while it runs, `done` once it's finished; `c` holds counts known from earlier steps.
const n = (k, word) => `${k} ${word}${k === 1 ? '' : 's'}`
const STAGES = [
  { agent: 'query_writer', active: () => 'Reading your answers',
    done: (e) => `Planned ${n(e.output?.web_queries?.length ?? 0, 'web search')}` },
  { agent: 'kb_search', active: (c) => `Looking through restaurants in ${c.hood}`,
    done: (e, c) => (e.output?.matched
      ? `${e.output.matched} of ${c.total} restaurants could fit · checking the best ${e.output.candidates?.length ?? 0}`
      : 'Widening the search') },
  { agent: 'site_search', active: (c) => `Reading the websites of ${n(c.shortlist, 'place')}`,
    done: (e) => (e.calls.length ? `Read the websites of ${n(e.calls.length, 'place')}` : 'No websites to read') },
  { agent: 'web_search', active: () => 'Searching the web',
    done: (e) => `Found ${n(Array.isArray(e.output) ? e.output.length : 0, 'page')} from ${n(e.calls.length, 'web search')}` },
  { agent: 'analyzer', active: () => 'Checking every place against your needs',
    done: (e) => `Checked ${n(Object.keys(e.output ?? {}).length, 'place')} against your needs` },
  { agent: 'link_checker', active: () => 'Making sure websites work and addresses are right',
    done: (e) => {
      const kept = e.output?.kept ?? 0
      return `${kept} of ${kept + (e.output?.dropped?.length ?? 0)} passed the website check`
    } },
  { agent: 'checker', active: () => "Setting aside places that don't fit",
    done: (e) => {
      const kept = e.output?.kept?.length ?? 0
      return `${kept} of ${kept + (e.output?.excluded?.length ?? 0)} fit everything you must have`
    } },
  { agent: 'scorer', active: () => 'Ranking your best matches',
    done: (e) => `Ranked ${n(Array.isArray(e.output) ? e.output.length : 0, 'place')}` },
  { agent: 'writer', active: () => 'Writing up our recommendation',
    done: (e) => (e.output?.top_pick ? `Our pick: ${e.output.top_pick}` : 'Recommendation ready') },
]

function StateIcon({ state }) {
  if (state === 'done') return <Icon name="check_circle" fill />
  if (state === 'active') return <Spinner small />
  return <Icon name="radio_button_unchecked" />
}

export default function Searching({ run, status, onCancel, total }) {
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    if (status !== 'running') return
    const t0 = Date.now()
    const id = setInterval(() => setElapsed(Math.round((Date.now() - t0) / 1000)), 500)
    return () => clearInterval(id)
  }, [status])

  const by = Object.fromEntries(run.steps.map((s) => [s.agent, s]))
  const current = STAGES.find((s) => !by[s.agent])
  const c = { total, hood: run.request.neighborhood, shortlist: by.kb_search?.output?.candidates?.length ?? 0 }
  const doneCount = STAGES.filter((s) => by[s.agent]).length

  return (
    <div className="sr" aria-live="polite">
      <div className="sr-head">
        {current ? <Spinner /> : <Icon name="check_circle" fill className="sr-done" />}
        <div>
          <h2 key={current?.agent ?? 'end'} className="md-headline-s">{current ? `${current.active(c)}…` : 'Done! Here are your places'}</h2>
          <p className="md-body-m muted-v">{elapsed}s · usually 15–30 seconds</p>
        </div>
      </div>
      <div className="md-linear" role="progressbar" aria-valuemin={0} aria-valuemax={STAGES.length} aria-valuenow={doneCount}>
        <span style={{ width: `${Math.max(3, (doneCount / STAGES.length) * 100)}%` }} />
      </div>

      <div className="sr-card">
        {STAGES.map((s) => {
          const e = by[s.agent]
          const state = e ? 'done' : s === current ? 'active' : 'pending'
          return (
            <div key={s.agent} className={`stage ${state} md-body-l`}>
              <span className="ic"><StateIcon state={state} /></span>
              {e ? <span key="done" className="done-text">{s.done(e, c)}</span> : <span>{s.active(c)}</span>}
            </div>
          )
        })}
      </div>

      <div><button type="button" className="md-btn outlined ripple" onClick={onCancel}><Icon name="stop_circle" />Stop searching</button></div>
    </div>
  )
}
