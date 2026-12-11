import PlanForm from './PlanForm.jsx'
import Picks from './Picks.jsx'
import Trace from './Trace.jsx'
import { shortLabel } from '../format.js'

// The Agent Trace tab: the form, the picks with full evidence, and every agent's step.
export default function TraceView({ options, form, setForm, run, status, onSubmit, onCancel }) {
  return (
    <main className="layout">
      <aside className="col-form">
        <PlanForm options={options} form={form} setForm={setForm} onSubmit={onSubmit}
          onCancel={onCancel} running={status === 'running'} />
      </aside>

      <section className="col-picks" aria-live="polite">
        {!run && (
          <div className="empty">
            <h2>Fill in the form to get picks</h2>
            <p>Nine agents run one after another: they write search queries, search the knowledge base, each
              restaurant's own website and the open web, check every requirement against a quote, drop dead
              links, enforce the musts, rank what's left and write a short recommendation. You can watch each step in the trace.</p>
          </div>
        )}
        {run && run.requirements.length > 0 && (
          <div className="reqs">
            {run.requirements.map((r) => (
              <span key={r.key} className={r.hard ? 'req hard' : 'req'} title={r.text}>
                {shortLabel(r.key, run.request)}{r.hard ? ' · must' : ''}
              </span>
            ))}
          </div>
        )}
        {status === 'running' && (
          <div className="working"><span className="spinner" />Searching and checking evidence. This takes 15–30 seconds.</div>
        )}
        {status === 'stopped' && <div className="callout">Stopped. Change the form and try again.</div>}
        {run?.error && <div className="callout error">Something went wrong: {run.error}</div>}
        {run?.result && <Picks result={run.result} request={run.request} />}
      </section>

      <aside className="col-trace">
        {run
          ? <Trace agents={options.agents} steps={run.steps} status={status} traceFile={run.result?.trace_file} />
          : <div className="trace"><div className="trace-head"><h2>Trace</h2></div>
              <p className="muted">Each agent's model calls, searches and decisions appear here as it runs.</p></div>}
      </aside>
    </main>
  )
}
