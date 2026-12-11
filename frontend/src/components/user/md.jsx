import { useEffect, useState } from 'react'

// Small Material 3 building blocks for the User tab.

export const Icon = ({ name, fill = false, className = '' }) => (
  <span className={`msr${fill ? ' fill' : ''} ${className}`} aria-hidden="true">{name}</span>
)

export const Spinner = ({ small = false }) => (
  <svg className={small ? 'md-spinner sm' : 'md-spinner'} viewBox="0 0 50 50" role="progressbar" aria-label="Loading">
    <circle cx="25" cy="25" r="20" />
  </svg>
)

// The match score as a ring that draws itself and counts up.
const REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches

export function ScoreRing({ value }) {
  const [shown, setShown] = useState(REDUCED ? value : 0)
  useEffect(() => {
    if (REDUCED) return
    let raf
    const t0 = performance.now()
    const tick = (t) => {
      const p = Math.min(1, (t - t0) / 1000)
      setShown(Math.round(value * (1 - (1 - p) ** 3)))
      if (p < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [value])
  const c = 2 * Math.PI * 23
  return (
    <div>
      <div className="ring" role="img" aria-label={`Match ${value} out of 100`}>
        <svg width="56" height="56" viewBox="0 0 56 56">
          <circle className="track" cx="28" cy="28" r="23" />
          <circle className="bar" cx="28" cy="28" r="23" strokeDasharray={c} strokeDashoffset={c * (1 - shown / 100)} />
        </svg>
        <b>{shown}</b>
      </div>
      <span className="ring-label md-label-m">match</span>
    </div>
  )
}
