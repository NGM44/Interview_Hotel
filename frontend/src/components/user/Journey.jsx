import { useState } from 'react'
import { Icon } from './md.jsx'
import { host } from '../../format.js'

// "How we found these": a light version of the agent's trace that sits beside the picks.
// It shows what the agents did, counted from their real tool and model calls, so the person can
// follow how the list was built. Retries, fallbacks and raw output stay in the Agent Trace tab.

const n = (k, word, many = `${word}s`) => `${k.toLocaleString()} ${k === 1 ? word : many}`
const secs = (ms) => (ms < 1000 ? '<1s' : `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)}s`)

function summarize(run, total) {
  const by = Object.fromEntries(run.steps.map((e) => [e.agent, e]))
  const tools = (e, name) => (e?.calls ?? []).filter((c) => c.type === 'tool' && c.tool === name)
  const result = run.result
  const reqCount = run.requirements.length || result.requirements.length

  const sites = tools(by.site_search, 'tavily.search')
  const siteHosts = [...new Set(sites.map((c) => c.include_domains?.[0] ?? host(c.results?.[0] ?? '')).filter(Boolean))]
  const sitePages = sites.reduce((s, c) => s + (Array.isArray(c.results) ? c.results.length : c.results ?? 0), 0)
  const webCalls = tools(by.web_search, 'tavily.search')
  const webPages = Array.isArray(by.web_search?.output) ? by.web_search.output.length : 0
  const judged = Object.values(by.analyzer?.output ?? {})
  const facts = judged.reduce((s, j) => s + Object.keys(j).length, 0)
  const settled = judged.reduce((s, j) => s + Object.values(j).filter((v) => v !== 'unknown').length, 0)
  const quotes = result.ranked.reduce((s, x) => s + Object.values(x.judgments)
    .filter((j) => j.status === 'match' && j.evidence?.trim()).length, 0)
  const links = tools(by.link_checker, 'website_check').length
  const addresses = tools(by.link_checker, 'census.geocode').length
  const kb = by.kb_search?.output ?? {}
  const ms = run.steps.reduce((s, e) => s + (e.ms ?? 0), 0)

  const steps = [
    { icon: 'edit', agent: 'query_writer', title: 'Understood your plan',
      text: `Turned your answers into ${n(reqCount, 'thing')} to check` },
    kb.matched > 0 && { icon: 'search', agent: 'kb_search', title: `Looked through ${run.request.neighborhood}`,
      text: `${kb.matched} of ${total || kb.matched} restaurants could fit; picked the best ${kb.candidates?.length ?? 0}` },
    sites.length > 0 && { icon: 'language', agent: 'site_search', title: `Read ${n(siteHosts.length || sites.length, 'restaurant website')}`,
      text: `${n(sitePages, 'page')} of menus, hours and group policies`, chips: siteHosts },
    webCalls.length > 0 && { icon: 'travel_explore', agent: 'web_search', title: 'Searched the wider web',
      text: `${n(webCalls.length, 'search', 'searches')}, ${n(webPages, 'page')} read for places we might have missed` },
    facts > 0 && { icon: 'fact_check', agent: 'analyzer', title: 'Checked every need, place by place',
      text: `${n(facts, 'check')} across ${n(judged.length, 'place')}; ${settled} settled with a quote from the source` },
    (links + addresses) > 0 && { icon: 'location_on', agent: 'link_checker', title: 'Made sure the details hold up',
      text: [links && `opened ${n(links, 'link')}`, addresses && `confirmed ${n(addresses, 'address', 'addresses')}`]
        .filter(Boolean).join(' and ').replace(/^./, (c) => c.toUpperCase()) },
    result.excluded.length > 0 && { icon: 'tune', agent: 'checker', title: `Set aside ${n(result.excluded.length, 'place')}`,
      text: 'They missed something you must have' },
    result.ranked.length > 0 && { icon: 'celebration', agent: 'writer', title: `Ranked ${n(result.ranked.length, 'place')} and wrote our take`,
      text: 'Scored on fit, distance and how much is confirmed',
      ms: (by.scorer?.ms ?? 0) + (by.writer?.ms ?? 0) },
  ].filter(Boolean).map((s) => ({ ...s, ms: s.ms ?? by[s.agent]?.ms ?? 0 }))

  const sources = sitePages + webPages + links
  return { steps, ms, sources, quotes, facts }
}

export default function Journey({ run, total }) {
  const [open, setOpen] = useState(() => matchMedia('(min-width: 1100px)').matches)
  const s = summarize(run, total)
  return (
    <aside className="journey" aria-label="How we found these">
      <button type="button" className="journey-head ripple" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="journey-title">
          <span className="md-title-m">How we found these</span>
          <span className="md-body-s muted-v">{secs(s.ms)} · {n(s.sources, 'source')} read · {n(s.facts, 'check')}</span>
        </span>
        <Icon name="arrow_forward" className={`chev${open ? ' up' : ''}`} />
      </button>
      {open && (
        <div className="journey-body">
          <div className="journey-stats">
            <div><b>{s.sources}</b><span>sources</span></div>
            <div><b>{s.facts}</b><span>checks</span></div>
            <div><b>{s.quotes}</b><span>quotes</span></div>
          </div>
          <ol className="journey-steps">
            {s.steps.map((st, i) => (
              <li key={st.agent} style={{ '--i': i }}>
                <span className="j-dot"><Icon name={st.icon} /></span>
                <div>
                  <p className="md-label-l">{st.title}<span className="ms">{secs(st.ms)}</span></p>
                  <p className="md-body-s muted-v">{st.text}</p>
                  {st.chips?.length > 0 && (
                    <p className="journey-chips">
                      {st.chips.slice(0, 4).map((h) => <span key={h}>{h.replace(/^www\./, '')}</span>)}
                      {st.chips.length > 4 && <span>+{st.chips.length - 4}</span>}
                    </p>
                  )}
                </div>
              </li>
            ))}
          </ol>
          <a className="journey-more md-label-l" href="#trace">See every step in Agent Trace<Icon name="arrow_forward" /></a>
        </div>
      )}
    </aside>
  )
}
