// Talks to the FastAPI backend (api/main.py).

export async function getOptions() {
  const res = await fetch('/api/options')
  if (!res.ok) throw new Error(`Could not load the form options (HTTP ${res.status}). Is the backend running?`)
  return res.json()
}

// POST /api/plan streams newline-delimited JSON: start, one step per agent, then result (or error).
export function streamPlan(body, onEvent, signal) {
  return streamPost('/api/plan', body, onEvent, signal)
}

// Reads a POST that answers with newline-delimited JSON, calling onEvent for each line.
async function streamPost(url, body, onEvent, signal) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try {
      const j = await res.json()
      if (Array.isArray(j.detail)) detail = j.detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join('; ')
      else if (j.detail) detail = j.detail
    } catch { /* keep the status */ }
    throw new Error(`The request was rejected: ${detail}`)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop()
    for (const line of lines) if (line.trim()) onEvent(JSON.parse(line))
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer))
}

// Runs tagged OE (agent/oe.py), newest first, each with its grade.
export async function getOeRuns() {
  const res = await fetch('/api/oe')
  if (!res.ok) throw new Error(`Could not load the OE log (HTTP ${res.status})`)
  return res.json()
}

export async function getOeRun(runId) {
  const res = await fetch(`/api/oe/${encodeURIComponent(runId)}`)
  if (!res.ok) throw new Error(`Could not load run ${runId} (HTTP ${res.status})`)
  return res.json()
}

// The knowledge base page: what we hold, and the changes waiting for review (kb/scripts/review_kb.py).
export async function getKb() {
  const res = await fetch('/api/kb')
  if (!res.ok) throw new Error(`Could not load the knowledge base (HTTP ${res.status})`)
  return res.json()
}

// Looks for new and changed restaurants; streams {type: progress|done|error}. Changes nothing yet.
export function refreshKb(body, onEvent, signal) {
  return streamPost('/api/kb/refresh', body, onEvent, signal)
}

// decisions: proposal id -> "approve" | "reject". Returns the updated page.
export async function reviewKb(decisions) {
  const res = await fetch('/api/kb/review', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ decisions }),
  })
  if (!res.ok) throw new Error(res.status === 409 ? 'A refresh is still running. Try again in a moment.' : `Review failed (HTTP ${res.status})`)
  return res.json()
}

// ---------- Evals page (api/evals_api.py)

async function getJson(url, what) {
  const res = await fetch(url)
  if (!res.ok) throw new Error(`Could not load ${what} (HTTP ${res.status})`)
  return res.json()
}

async function postJson(url, body, what) {
  const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) })
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try { const j = await res.json(); if (j.detail) detail = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail) } catch { /* keep the status */ }
    throw new Error(`${what} failed: ${detail}`)
  }
  return res.json()
}

export const getSuite = () => getJson('/api/evals/suite', 'the eval runs')
export const getSuiteRun = (id, today) => getJson(`/api/evals/suite/${encodeURIComponent(id)}${today ? '?today=true' : ''}`, `eval run ${id}`)
// Streams {type: start | result | done | error}, one line per finished case run.
export const runSuite = (body, onEvent, signal) => streamPost('/api/evals/suite/run', body, onEvent, signal)

export const getTests = () => getJson('/api/evals/tests', 'the regression tests')
export const runTests = () => postJson('/api/evals/tests/run', {}, 'The test run')

export const getJudge = () => getJson('/api/evals/judge', 'the judge results')
// Streams {type: log | done | error}.
export const runJudge = (onEvent, signal) => streamPost('/api/evals/judge/run', {}, onEvent, signal)
export const saveLabels = (labels) => postJson('/api/evals/judge/labels', { labels }, 'Saving the labels')

// Chat with a model about the selected OE runs (agent/oe_review.py).
export async function getReviewPrompt() {
  const res = await fetch('/api/oe/review/prompt')
  if (!res.ok) throw new Error(`Could not load the review prompt (HTTP ${res.status})`)
  return (await res.json()).optimize
}

export async function reviewRuns(runIds, messages, signal) {
  const res = await fetch('/api/oe/review', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ run_ids: runIds, messages }),
    signal,
  })
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try { const j = await res.json(); detail = typeof j.detail === 'string' ? j.detail : detail } catch { /* keep the status */ }
    throw new Error(`The review failed: ${detail}`)
  }
  return res.json()
}
