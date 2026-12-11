import { useEffect, useRef, useState } from 'react'
import { getReviewPrompt, reviewRuns } from '../../api.js'

// The panel beside the Operation Excellence runs: chat with a model about the selected runs. "Optimize" sends the
// built-in review prompt (find the models' irregularities, faults and mistakes, and how to fix them);
// the box below takes the user's own question or fix request. Each message uses the runs selected
// when it is sent. The conversation is kept for this browser tab.
const KEY = 'oe-review-chat'

export default function ReviewChat({ runIds }) {
  const [messages, setMessages] = useState(() => JSON.parse(sessionStorage.getItem(KEY) || '[]'))
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [optimizePrompt, setOptimizePrompt] = useState(null)
  const [elapsed, setElapsed] = useState(0)
  const abort = useRef(null)
  const end = useRef(null)

  useEffect(() => { getReviewPrompt().then(setOptimizePrompt, (e) => setError(e.message)) }, [])
  useEffect(() => { sessionStorage.setItem(KEY, JSON.stringify(messages)) }, [messages])
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [messages, busy])
  useEffect(() => {
    if (!busy) return
    const t0 = Date.now()
    const t = setInterval(() => setElapsed(Math.round((Date.now() - t0) / 1000)), 1000)
    return () => clearInterval(t)
  }, [busy])

  async function send(content, kind = 'question') {
    if (!content.trim() || busy) return
    const next = [...messages, { role: 'user', content, kind }]
    setMessages(next)
    setInput('')
    setError(null)
    setElapsed(0)
    setBusy(true)
    const controller = new AbortController()
    abort.current = controller
    try {
      const r = await reviewRuns(runIds, next.map(({ role, content }) => ({ role, content })), controller.signal)
      setMessages((m) => [...m, { role: 'assistant', content: r.answer, meta: {
        runs: r.runs_sent.length, skipped: r.runs_skipped, model: r.model, seconds: r.seconds,
        tokens: r.input_tokens + r.output_tokens } }])
    } catch (e) {
      if (e.name !== 'AbortError') setError(e.message)
      setMessages((m) => (m.at(-1)?.role === 'user' ? m.slice(0, -1) : m))  // let the user resend it
      if (e.name !== 'AbortError') setInput(kind === 'optimize' ? '' : content)
    } finally {
      setBusy(false)
    }
  }

  return (
    <aside className="rc" aria-label="Review the selected runs">
      <div className="rc-head">
        <div>
          <h3>Review {runIds.length} selected run{runIds.length > 1 ? 's' : ''}</h3>
          <p className="muted">A model reads the selected runs and answers you. It suggests fixes; it changes nothing.</p>
        </div>
        {messages.length > 0 && !busy && <button className="link-btn" onClick={() => { setMessages([]); setError(null) }}>New chat</button>}
      </div>

      <div className="rc-optimize">
        <button className="primary" disabled={busy || !optimizePrompt} onClick={() => send(optimizePrompt, 'optimize')}>
          Optimize
        </button>
        <span className="muted">Find the irregularities, faults and mistakes the models made, and how to fix each.</span>
        {optimizePrompt && <details><summary>See the prompt it sends</summary><pre>{optimizePrompt}</pre></details>}
      </div>

      <div className="rc-log" aria-live="polite">
        {messages.length === 0 && !busy && (
          <p className="muted rc-empty">Press Optimize, or ask something below, such as “Which analyzer judgments look wrong?”
            or “How do I stop the writer mentioning allergies?”</p>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`rc-msg rc-${m.role}`}>
            {m.role === 'user'
              ? (m.kind === 'optimize' ? <p><b>Optimize</b> · built-in review prompt</p> : <p>{m.content}</p>)
              : <><Markdown text={m.content} />
                  {m.meta && <p className="rc-meta">{m.meta.runs} runs · {m.meta.model} · {m.meta.seconds}s ·
                    {' '}{m.meta.tokens.toLocaleString()} tokens
                    {m.meta.skipped?.length > 0 && ` · left out for size: ${m.meta.skipped.length} oldest`}</p>}</>}
          </div>
        ))}
        {busy && (
          <div className="rc-msg rc-assistant rc-busy">
            <span className="spinner" /> Reading {runIds.length} runs… {elapsed}s
            <button className="link-btn" onClick={() => abort.current?.abort()}>Stop</button>
          </div>
        )}
        {error && <div className="callout error">{error}</div>}
        <div ref={end} />
      </div>

      <form className="rc-input" onSubmit={(e) => { e.preventDefault(); send(input) }}>
        <textarea value={input} rows={3} placeholder="Ask about these runs, or describe what to fix…"
          onChange={(e) => setInput(e.target.value)} disabled={busy}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(input) } }} />
        <button className="primary" type="submit" disabled={busy || !input.trim()}>Send</button>
      </form>
    </aside>
  )
}

// Just enough Markdown for the model's answers: headings, bullet and numbered lists, bold, inline code.
function inline(text) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**')) return <b key={i}>{part.slice(2, -2)}</b>
    if (part.startsWith('`') && part.endsWith('`')) return <code key={i}>{part.slice(1, -1)}</code>
    return part
  })
}

function Markdown({ text }) {
  const blocks = []
  let list = null
  const flush = () => { if (list) { blocks.push(list); list = null } }
  text.split('\n').forEach((line, i) => {
    const h = line.match(/^(#{1,4})\s+(.*)/)
    const li = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)/)
    if (h) { flush(); blocks.push(<h4 key={i}>{inline(h[2])}</h4>) }
    else if (li) {
      if (!list) list = { key: i, items: [] }
      list.items.push(<li key={i}>{inline(li[1])}</li>)
    } else if (line.trim()) { flush(); blocks.push(<p key={i}>{inline(line)}</p>) }
    else flush()
  })
  flush()
  return <div className="md">{blocks.map((b) => (b.items ? <ul key={b.key}>{b.items}</ul> : b))}</div>
}
