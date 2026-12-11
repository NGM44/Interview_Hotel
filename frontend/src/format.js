export const pretty = (s) => s.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())

export const host = (url) => {
  try { return new URL(url).hostname.replace(/^www\./, '') } catch { return url }
}

export const seconds = (ms) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`)

export const weekday = (iso) =>
  iso ? new Date(`${iso}T12:00:00`).toLocaleDateString('en-US', { weekday: 'long' }) : ''

// A short name for each requirement key, for chips and "confirm" lists.
export function shortLabel(key, request) {
  if (key === 'party') return `group of ${request.party_size}`
  if (key.startsWith('diet_')) return key.slice(5).replace('_', '-')
  if (key === 'open') {
    const day = new Date(`${request.date}T12:00:00`).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })
    return `open ${day}${request.time ? ` at ${request.time}` : ''}`
  }
  if (key === 'budget') return `${request.budget} budget`
  if (key === 'cuisine') return request.cuisines.join(' or ')
  if (key === 'style') return request.style
  return key
}

export const time12 = (t) => new Date(`2000-01-01T${t}`).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })

// Requirement names for the User tab, in plain words.
export function niceLabel(key, request) {
  if (key === 'party') return `Seats ${request.party_size} together`
  if (key.startsWith('diet_')) {
    const d = key.slice(5).replace('_', '-')
    return `${d[0].toUpperCase()}${d.slice(1)} options`
  }
  if (key === 'open') {
    const day = new Date(`${request.date}T12:00:00`).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })
    return `Open ${day}${request.time ? ` at ${time12(request.time)}` : ''}`
  }
  if (key === 'budget') return `Fits a ${request.budget} budget`
  if (key === 'cuisine') return `Serves ${request.cuisines.join(' or ')}`
  if (key === 'style') return `${request.style[0].toUpperCase()}${request.style.slice(1)} feel`
  return key
}
