import { useEffect, useRef, useState } from 'react'
import { pretty, time12, weekday } from '../../format.js'
import { TagInput } from '../PlanForm.jsx'
import { Icon } from './md.jsx'

const BUDGET_SUB = { '$': 'Mains under $15', '$$': 'Mains $15–30', '$$$': 'Mains $30–50', '$$$$': 'Mains over $50' }
const STYLE = {
  casual: ['restaurant', 'Relaxed, no fuss'], lively: ['celebration', 'Buzzing, good for a crowd'],
  quiet: ['help', 'Easy to talk'], romantic: ['park', 'Low lights, date night'],
  'family-friendly': ['groups', 'Kids welcome'], upscale: ['verified', 'A special occasion'],
}

const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
function nextWeekday(target) {           // 5 = Friday, 6 = Saturday
  const d = new Date()
  d.setDate(d.getDate() + ((target - d.getDay() + 7) % 7 || 7))
  return iso(d)
}
// Computed once when the page loads.
const QUICK_DATES = [['Tonight', iso(new Date())], ['This Friday', nextWeekday(5)], ['This Saturday', nextWeekday(6)]]
const longDate = (s) => new Date(`${s}T12:00:00`).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' })

function Option({ selected, onClick, icon, title, sub, i }) {
  return (
    <button type="button" className={`md-option ripple${selected ? ' on' : ''}`} aria-pressed={selected}
      onClick={onClick} style={{ '--i': i }}>
      <span className="lead"><Icon name={icon} fill={selected} /></span>
      <span className="txt"><span className="md-title-m">{title}</span>{sub && <span className="md-body-m muted-v">{sub}</span>}</span>
      <Icon name="check_circle" fill className="sel" />
    </button>
  )
}

export function Chip({ on, onClick, children }) {
  return (
    <button type="button" className={`md-chip ripple${on ? ' on' : ''}`} aria-pressed={on} onClick={onClick}>
      <Icon name="check" />{children}
    </button>
  )
}

// Every question, in order. `single` questions move on as soon as an option is tapped.
function buildSteps(options, form) {
  return [
    { id: 'where', title: 'Where do you want to eat?', hint: 'More of San Francisco is on the way.', single: true,
      summary: () => form.neighborhood },
    { id: 'party', title: 'How many people?', summary: () => `${form.party_size} people` },
    { id: 'cuisine', title: 'Any cuisines in mind?', hint: 'Pick as many as you like, or skip for anything.',
      summary: () => [form.cuisines.length ? form.cuisines.map(pretty).join(', ') : 'Any cuisine', form.note?.trim()]
        .filter(Boolean).join(' · ') },
    { id: 'diet', title: 'Does anyone have a diet to respect?', hint: 'Every place we suggest has to work for everyone.',
      summary: () => (form.diets.length ? form.diets.map((d) => pretty(d)).join(', ') : 'No diets') },
    { id: 'allergy', title: 'Any allergies?', hint: "We'll remind you to check them with the restaurant.",
      summary: () => (form.allergies.length ? form.allergies.join(', ') : 'No allergies') },
    { id: 'budget', title: "What's the budget?", hint: 'Based on main-course prices.', single: true,
      summary: () => (form.budget ? `${form.budget} · ${BUDGET_SUB[form.budget]}` : 'Any budget') },
    { id: 'style', title: 'What kind of place?', single: true,
      summary: () => (form.style ? pretty(form.style) : 'Any style') },
    { id: 'when', title: 'When are you going?', hint: 'We check opening hours for that day.',
      summary: () => (form.date ? `${longDate(form.date)}${form.time ? `, ${time12(form.time)}` : ''}` : 'Not sure yet') },
    { id: 'review', title: 'Ready when you are', hint: "We'll check every place against your answers and rank the best for your group." },
  ]
}

export default function Wizard({ options, form, setForm, onSearch, startAt = 0 }) {
  const steps = buildSteps(options, form)
  const [{ i, dir }, setNav] = useState(() => ({
    i: typeof startAt === 'string' ? Math.max(0, steps.findIndex((s) => s.id === startAt)) : startAt, dir: 1,
  }))
  const [partyDir, setPartyDir] = useState('up')
  const step = steps[i]
  const heading = useRef(null)
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }))
  const toggle = (k, v) => setForm((f) => ({ ...f, [k]: f[k].includes(v) ? f[k].filter((x) => x !== v) : [...f[k], v] }))
  const go = (n) => setNav((s) => ({ i: Math.max(0, Math.min(n, steps.length - 1)), dir: n >= s.i ? 1 : -1 }))
  const next = () => go(i + 1)
  const choose = (k, v) => { set(k, v); setTimeout(() => go(i + 1), 220) }
  const party = (n) => { setPartyDir(n >= Number(form.party_size) ? 'up' : 'down'); set('party_size', Math.max(1, Math.min(40, n))) }

  useEffect(() => { heading.current?.focus({ preventScroll: true }) }, [i])

  const kbCuisines = options.cuisines.map((c) => c.name)
  const otherCuisines = form.cuisines.filter((c) => !kbCuisines.includes(c))
  const holiday = options.holidays[form.date]
  const empty = { cuisine: !form.cuisines.length && !form.note?.trim(), diet: !form.diets.length, allergy: !form.allergies.length,
                  when: !form.date }[step.id]
  const last = steps.length - 1

  return (
    <form onSubmit={(e) => { e.preventDefault(); if (step.id === 'review') onSearch(); else next() }}>
      <div className="wz-top">
        <button type="button" className="md-icon-btn ripple" onClick={() => go(i - 1)} disabled={i === 0} aria-label="Back">
          <Icon name="arrow_back" />
        </button>
        <div className="md-linear" role="progressbar" aria-valuemin={0} aria-valuemax={last} aria-valuenow={i}>
          <span style={{ width: `${Math.max(4, (i / last) * 100)}%` }} />
        </div>
        <span className="wz-count md-label-m muted-v">{i < last ? `${i + 1} of ${last}` : 'Done'}</span>
      </div>

      <div key={step.id} className={dir > 0 ? 'wz-pane' : 'wz-pane back'}>
        <h2 ref={heading} tabIndex={-1} className="wz-q md-display-s">{step.title}</h2>
        {step.hint && <p className="wz-hint md-body-l muted-v">{step.hint}</p>}

        <div className="wz-answer">
          {step.id === 'where' && options.neighborhoods.map((n, k) => (
            <Option key={n.name} i={k} icon="location_on" selected={form.neighborhood === n.name}
              onClick={() => choose('neighborhood', n.name)} title={n.name} sub="San Francisco" />
          ))}

          {step.id === 'party' && <>
            <div className="stepper">
              <button type="button" className="md-fab ripple" aria-label="One fewer" onClick={() => party(Number(form.party_size) - 1)}>
                <Icon name="remove" />
              </button>
              <output className={`party-num ${partyDir}`} aria-live="polite"><span key={form.party_size}>{form.party_size}</span></output>
              <button type="button" className="md-fab ripple" aria-label="One more" onClick={() => party(Number(form.party_size) + 1)}>
                <Icon name="add" />
              </button>
            </div>
            <div className="md-chips" style={{ justifyContent: 'center' }}>
              {[2, 4, 6, 8, 10, 12].map((n) => (
                <Chip key={n} on={Number(form.party_size) === n} onClick={() => party(n)}>{n}</Chip>
              ))}
            </div>
            {Number(form.party_size) >= 5 && (
              <p className="note md-body-m"><Icon name="groups" />We'll rule out places that can't seat {form.party_size} together, and tell you which ones to check with.</p>
            )}
          </>}

          {step.id === 'cuisine' && <>
            <div className="md-chips">
              {options.cuisines.map((c) => (
                <Chip key={c.name} on={form.cuisines.includes(c.name)} onClick={() => toggle('cuisines', c.name)}>{pretty(c.name)}</Chip>
              ))}
            </div>
            <label className="md-field"><span className="md-label-l">Something else?</span>
              <TagInput id="w-other" values={otherCuisines} placeholder="Type a cuisine, then Enter"
                onChange={(vals) => set('cuisines', [...form.cuisines.filter((c) => kbCuisines.includes(c)), ...vals])} />
            </label>
            <label className="md-field"><span className="md-label-l">Any special requirements?</span>
              <textarea id="w-note" rows={3} maxLength={500} value={form.note ?? ''}
                onChange={(e) => set('note', e.target.value)}
                placeholder="e.g. we're craving birria tacos, and one of us loves dumplings" />
            </label>
          </>}

          {step.id === 'diet' && options.diets.map((d, k) => (
            <Option key={d.key} i={k} icon="restaurant" selected={form.diets.includes(d.key)}
              onClick={() => toggle('diets', d.key)} title={pretty(d.label)} />
          ))}

          {step.id === 'allergy' && <>
            <TagInput id="w-allergy" values={form.allergies} onChange={(v) => set('allergies', v)}
              placeholder="Type an allergy, then Enter" />
            <div className="md-chips">
              {['peanuts', 'tree nuts', 'shellfish', 'dairy', 'eggs', 'sesame'].map((a) => (
                <Chip key={a} on={form.allergies.includes(a)} onClick={() => toggle('allergies', a)}>{a}</Chip>
              ))}
            </div>
          </>}

          {step.id === 'budget' && <>
            {options.budgets.map((b, k) => (
              <Option key={b.key} i={k} icon="payments" selected={form.budget === b.key}
                onClick={() => choose('budget', b.key)} title={b.key} sub={BUDGET_SUB[b.key]} />
            ))}
            <Option i={4} icon="payments" selected={form.budget === ''} onClick={() => choose('budget', '')} title="Any budget" />
          </>}

          {step.id === 'style' && <>
            {options.styles.map((s, k) => (
              <Option key={s} i={k} icon={STYLE[s]?.[0] ?? 'restaurant'} selected={form.style === s}
                onClick={() => choose('style', s)} title={pretty(s)} sub={STYLE[s]?.[1]} />
            ))}
            <Option i={options.styles.length} icon="restaurant" selected={form.style === ''}
              onClick={() => choose('style', '')} title="Any style" />
          </>}

          {step.id === 'when' && <>
            <div className="md-chips">
              {QUICK_DATES.map(([label, d]) => (
                <Chip key={label} on={form.date === d} onClick={() => set('date', d)}>{label}</Chip>
              ))}
            </div>
            <div className="wz-row2">
              <label className="md-field"><span className="md-label-l">Date</span>
                <input type="date" value={form.date} onChange={(e) => set('date', e.target.value)} /></label>
              <label className="md-field"><span className="md-label-l">Time</span>
                <input type="time" value={form.time} onChange={(e) => set('time', e.target.value)} /></label>
            </div>
            {form.date && (
              <p className={holiday ? 'note warn md-body-m' : 'note md-body-m'}>
                <Icon name={holiday ? 'warning' : 'schedule'} />
                <span>{weekday(form.date)}{holiday && ` is ${holiday}. Many places change their hours, so we'll tell you which ones to call.`}</span>
              </p>
            )}
          </>}

          {step.id === 'review' && (
            <ul className="md-list">
              {steps.slice(0, -1).map((s, n) => (
                <li key={s.id}>
                  <button type="button" className="ripple" onClick={() => go(n)}>
                    <span className="r-q md-label-m">{s.title}</span>
                    <span className="md-body-l">{s.summary()}</span>
                    <Icon name="edit" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="wz-actions">
          {step.id === 'review' && (
            <button type="submit" className="md-btn filled lg ripple"><Icon name="search" />Find restaurants</button>
          )}
          {step.id !== 'review' && !step.single && (
            <button type="submit" className={`md-btn lg ripple ${empty ? 'tonal' : 'filled'}`}>
              {empty ? (step.id === 'when' ? 'Not sure yet' : 'Skip') : 'Next'}<Icon name="arrow_forward" />
            </button>
          )}
          {step.single && (
            <button type="button" className="md-btn text ripple" onClick={next}>Keep “{step.summary()}”</button>
          )}
        </div>
      </div>
    </form>
  )
}
