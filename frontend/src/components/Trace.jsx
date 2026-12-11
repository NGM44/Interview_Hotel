import { host, seconds } from '../format.js'

const ABOUT = {
  query_writer: 'Turns the form into requirements and search queries',
  kb_search: 'Lane 1: searches our knowledge base',
  site_search: "Lane 2: a model with tools searches and reads each candidate's own website",
  web_search: 'Lane 3: searches the open web',
  analyzer: 'Judges every requirement: match, mismatch or unknown, with a quote',
  link_checker: 'Checks web finds: drops dead or hijacked sites, locates addresses',
  checker: 'Merges duplicates and enforces the musts',
  scorer: 'Ranks by a fixed weighted score',
  writer: "Writes a short report in the planner's voice, checked in code",
}

// Trace values are strings or objects, depending on the agent.
const asText = (v) => (v == null ? '' : typeof v === 'string' ? v : JSON.stringify(v, null, 2))

// Agents record decisions in a few shapes; say each one in words.
function decisionText(d) {
  if (d.requirements) return `Built ${d.requirements.length} requirements: ${d.requirements.map((r) => r.key).join(', ')}`
  if (d.excluded) return `Excluded ${d.excluded}: ${d.reasons.join('; ')}`
  if (d.merged) return `Merged “${d.merged}” into ${d.into}`
  if (d.dropped && d.restaurant) return `Dropped ${d.restaurant}: ${d.dropped}`
  if (d.located) return `${d.restaurant} is in ${d.located}`
  if (d.rewrite) return `Asked for a rewrite: ${d.rewrite.join('; ')}`
  if (d.fallback) return `Fallback: ${d.fallback}`
  if (d.restaurant && d.was) return `${d.restaurant} · ${d.requirement}: ${d.was} → ${d.now} (${d.why})`
  if (d.restaurant && d.score) return `${d.restaurant} · ${d.requirement}: score ${d.score}`
  return JSON.stringify(d)
}

function Call({ c }) {
  if (c.type === 'model') {
    return (
      <li className="call">
        <span className="kind model">model</span>
        <b>{c.model}</b> · {seconds(c.ms)}
        {c.input_tokens != null && <> · {c.input_tokens.toLocaleString()} in / {c.output_tokens.toLocaleString()} out tokens</>}
        {c.error && <div className="err">{asText(c.error)}</div>}
        <details><summary>prompt and answer</summary><pre>{asText(c.input)}</pre><pre>{asText(c.output)}</pre></details>
      </li>
    )
  }
  const results = Array.isArray(c.results) ? c.results : []
  return (
    <li className="call">
      <span className="kind tool">tool</span>
      <b>{c.tool}</b>{c.ms != null && <> · {seconds(c.ms)}</>}
      {c.include_domains && <> · only {c.include_domains.join(', ')}</>}
      <div className="query">{asText(c.query)}</div>
      {c.matched != null && <div className="sub">{c.matched} matched · {c.fully_verified} fully verified</div>}
      {c.error && <div className="err">{asText(c.error)}</div>}
      {results.length > 0 && (
        <details><summary>{results.length} results</summary>
          <ul className="urls">{results.map((u) => <li key={u}><a href={u} target="_blank" rel="noreferrer">{host(u)}</a></li>)}</ul>
        </details>
      )}
    </li>
  )
}

function Step({ name, entry, state }) {
  const models = entry?.calls.filter((c) => c.type === 'model').length ?? 0
  const tools = entry?.calls.filter((c) => c.type === 'tool').length ?? 0
  return (
    <li className={`step ${state}`}>
      <details open={state === 'error'}>
        <summary>
          <span className="dot" />
          <span className="step-name">{name}</span>
          <span className="step-time">{entry ? seconds(entry.ms) : state === 'running' ? 'running…' : ''}</span>
          <span className="step-about">
            {ABOUT[name]}
            {entry && (models || tools || entry.decisions.length) ? (
              <span className="counts">
                {models > 0 && ` · ${models} model call${models > 1 ? 's' : ''}`}
                {tools > 0 && ` · ${tools} tool call${tools > 1 ? 's' : ''}`}
                {entry.decisions.length > 0 && ` · ${entry.decisions.length} decision${entry.decisions.length > 1 ? 's' : ''}`}
              </span>
            ) : null}
          </span>
        </summary>
        {entry && (
          <div className="step-body">
            {entry.error && <div className="err">{entry.error}</div>}
            {entry.calls.length > 0 && <ul className="calls">{entry.calls.map((c, i) => <Call key={i} c={c} />)}</ul>}
            {entry.decisions.length > 0 && (
              <ul className="decisions">{entry.decisions.map((d, i) => <li key={i}>{decisionText(d)}</li>)}</ul>
            )}
            <details><summary>input and output</summary>
              <pre>{JSON.stringify(entry.input, null, 2)}</pre>
              <pre>{JSON.stringify(entry.output, null, 2)}</pre>
            </details>
          </div>
        )}
      </details>
    </li>
  )
}

export default function Trace({ agents, steps, status, traceFile }) {
  const byAgent = Object.fromEntries(steps.map((s) => [s.agent, s]))
  const total = steps.reduce((t, s) => t + s.ms, 0)
  const firstPending = agents.find((a) => !byAgent[a])
  return (
    <div className="trace">
      <div className="trace-head">
        <h2>Trace</h2>
        <span>{steps.length}/{agents.length} agents · {seconds(total)}</span>
      </div>
      <ol className="steps">
        {agents.map((a) => {
          const entry = byAgent[a]
          const state = entry ? (entry.error ? 'error' : 'done')
            : status === 'running' && a === firstPending ? 'running' : 'pending'
          return <Step key={a} name={a} entry={entry} state={state} />
        })}
      </ol>
      {traceFile && <p className="trace-file">Saved to <code>{traceFile}</code></p>}
    </div>
  )
}
