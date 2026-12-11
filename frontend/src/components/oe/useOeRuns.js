import { useEffect, useState } from 'react'
import { getOeRuns } from '../../api.js'

// The OE log, kept live: polled every few seconds, and at once when a search finishes in another tab.
export default function useOeRuns(status) {
  const [runs, setRuns] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    let alive = true
    const load = () => getOeRuns().then((r) => { if (alive) { setRuns(r); setError(null) } },
      (e) => alive && setError(e.message))
    load()
    const t = setInterval(load, 5000)
    return () => { alive = false; clearInterval(t) }
  }, [status])
  return { runs, error }
}

// "20261211-014310-791" -> "Dec 11, 01:43:10"
export function runTime(runId) {
  const m = runId.match(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/)
  if (!m) return runId
  const d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6])
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export const pct = (a, b) => (b ? Math.round((100 * a) / b) : 0)
