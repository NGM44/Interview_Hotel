import { useEffect, useRef, useState } from 'react'
import { getOptions, streamPlan } from './api.js'
import { EMPTY_FORM, toRequest } from './request.js'
import TraceView from './components/TraceView.jsx'
import UserView from './components/user/UserView.jsx'
import OEView from './components/oe/OEView.jsx'
import EvalsPage from './components/evals/EvalsPage.jsx'
import KbView from './components/kb/KbView.jsx'
import './components/oe/oe.css'

const TABS = [{ id: 'user', label: 'User' }, { id: 'trace', label: 'Agent Trace' },
  { id: 'oe', label: 'Operation Excellence', hidden: true }, { id: 'evals', label: 'Evals' }, { id: 'kb', label: 'Knowledge Base' }]
// "#oe/<run id>" opens one OE run. The oe page has no tab: it opens from the run links in Evals.
const tabFromHash = () => {
  const id = location.hash.slice(1).split('/')[0]
  return TABS.some((t) => t.id === id) ? id : 'user'
}
const runFromHash = () => (location.hash.startsWith('#oe/') ? decodeURIComponent(location.hash.slice(4)) : null)

// One search is shared by both tabs: start it in either, watch it in the other.
export default function App() {
  const [options, setOptions] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [tab, setTab] = useState(tabFromHash)
  const [hashRun, setHashRun] = useState(runFromHash)
  const [form, setForm] = useState(EMPTY_FORM)
  const [status, setStatus] = useState('idle') // idle | running | done | error | stopped
  const [run, setRun] = useState(null)         // { request, requirements, steps, result, error }
  const abort = useRef(null)

  useEffect(() => { getOptions().then(setOptions, (e) => setLoadError(e.message)) }, [])
  useEffect(() => {
    const onHash = () => { setTab(tabFromHash()); setHashRun(runFromHash()) }
    addEventListener('hashchange', onHash)
    return () => removeEventListener('hashchange', onHash)
  }, [])

  async function submit() {
    abort.current?.abort()
    const request = toRequest(form, options)
    const controller = new AbortController()
    abort.current = controller
    setStatus('running')
    setRun({ request, requirements: [], steps: [], result: null, error: null })
    const update = (patch) => setRun((r) => ({ ...r, ...patch(r) }))
    try {
      await streamPlan(request, (ev) => {
        if (ev.type === 'start') update(() => ({ requirements: ev.requirements }))
        if (ev.type === 'step') update((r) => ({ steps: [...r.steps, ev.entry] }))
        if (ev.type === 'result') { update(() => ({ result: ev })); setStatus('done') }
        if (ev.type === 'error') { update(() => ({ error: ev.message })); setStatus('error') }
      }, controller.signal)
    } catch (e) {
      if (e.name === 'AbortError') { if (abort.current === controller) setStatus('stopped'); return }
      update(() => ({ error: e.message }))
      setStatus('error')
    }
  }

  if (loadError) return <div className="load-error"><h1>SF restaurant planner</h1><p>{loadError}</p></div>
  if (!options) return <div className="load-error"><p>Loading…</p></div>

  const shared = { options, form, setForm, run, status, onSubmit: submit, onCancel: () => abort.current?.abort() }
  return (
    <div className={`app tab-${tab}`}>
      <header className="topbar">
        <h1>SF restaurant planner</h1>
        <nav className="tabs" aria-label="View">
          {TABS.filter((t) => !t.hidden).map((t) => (
            <a key={t.id} href={`#${t.id}`} className={tab === t.id ? 'tab on' : 'tab'}
              aria-current={tab === t.id ? 'page' : undefined}>
              {t.label}
              {(t.id === 'trace' || t.id === 'oe') && status === 'running' && <span className="live-dot" aria-label="running" />}
            </a>
          ))}
        </nav>
      </header>
      {tab === 'user' && <UserView {...shared} />}
      {tab === 'trace' && <TraceView {...shared} />}
      {tab === 'oe' && <OEView {...shared} hashRun={hashRun} />}
      {tab === 'evals' && <EvalsPage {...shared} />}
      {tab === 'kb' && <KbView />}
    </div>
  )
}
