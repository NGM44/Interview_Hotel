import { useState } from 'react'
import { pretty, weekday } from '../format.js'
import { BRIEF_EXAMPLE } from '../request.js'

export function Chips({ items, selected, onToggle, label = (x) => x }) {
  return (
    <div className="chips">
      {items.map((it) => (
        <button type="button" key={it.key} aria-pressed={selected.includes(it.key)}
          className={selected.includes(it.key) ? 'chip on' : 'chip'} onClick={() => onToggle(it.key)}>
          {label(it)}
        </button>
      ))}
    </div>
  )
}

// A free-text list (allergies, other cuisines): type and press Enter or comma.
export function TagInput({ id, values, onChange, placeholder }) {
  const [text, setText] = useState('')
  const add = () => {
    const v = text.trim().toLowerCase().replace(/,$/, '')
    if (v && !values.includes(v)) onChange([...values, v])
    setText('')
  }
  return (
    <div className="tags">
      {values.map((v) => (
        <span className="tag" key={v}>
          {v}
          <button type="button" aria-label={`Remove ${v}`} onClick={() => onChange(values.filter((x) => x !== v))}>×</button>
        </span>
      ))}
      <input id={id} value={text} placeholder={values.length ? '' : placeholder}
        onChange={(e) => setText(e.target.value)} onBlur={add}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); add() } }} />
    </div>
  )
}

export default function PlanForm({ options, form, setForm, onSubmit, onCancel, running }) {
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }))
  const toggle = (k, v) => setForm((f) => ({ ...f, [k]: f[k].includes(v) ? f[k].filter((x) => x !== v) : [...f[k], v] }))
  const hood = options.neighborhoods.find((n) => n.name === form.neighborhood)
  const kbCuisines = options.cuisines.map((c) => c.name)
  const otherCuisines = form.cuisines.filter((c) => !kbCuisines.includes(c))
  const holiday = options.holidays[form.date]

  return (
    <form className="plan-form" onSubmit={(e) => { e.preventDefault(); onSubmit() }}>
      <div className="form-head">
        <h2>Plan a dinner</h2>
        <button type="button" className="link" onClick={() => setForm(BRIEF_EXAMPLE)} disabled={running}>
          Use the brief's example
        </button>
      </div>

      <fieldset disabled={running}>
        <div className="row2">
          <label>Neighborhood
            <select value={form.neighborhood} onChange={(e) => set('neighborhood', e.target.value)}>
              {options.neighborhoods.map((n) => <option key={n.name}>{n.name}</option>)}
            </select>
          </label>
          <label>Group size
            <input type="number" min="1" max="40" required value={form.party_size}
              onChange={(e) => set('party_size', e.target.value)} />
          </label>
        </div>
        <p className="hint">{hood?.restaurants} restaurants in the knowledge base; the web fills gaps.</p>

        <label>Starting from
          <select value={form.start} onChange={(e) => set('start', e.target.value)}>
            {hood?.starts.map((s) => <option key={s.label}>{s.label}</option>)}
            <option value="">Anywhere (no distance)</option>
          </select>
        </label>

        <div className="field">
          <span className="label">Cuisines <small>any of</small></span>
          <Chips items={options.cuisines.map((c) => ({ key: c.name }))} selected={form.cuisines}
            onToggle={(v) => toggle('cuisines', v)} label={(c) => pretty(c.key)} />
          <TagInput id="other-cuisine" values={otherCuisines} placeholder="Other cuisine, press Enter"
            onChange={(vals) => set('cuisines', [...form.cuisines.filter((c) => kbCuisines.includes(c)), ...vals])} />
        </div>

        <label>Any special requirements?
          <textarea rows={2} maxLength={500} value={form.note ?? ''} onChange={(e) => set('note', e.target.value)}
            placeholder="e.g. we're craving birria tacos" />
        </label>

        <div className="field">
          <span className="label">Diets <small>everyone must be served</small></span>
          <Chips items={options.diets} selected={form.diets} onToggle={(v) => toggle('diets', v)}
            label={(d) => pretty(d.label)} />
        </div>

        <div className="field">
          <label htmlFor="allergies" className="label">Allergies</label>
          <TagInput id="allergies" values={form.allergies} onChange={(v) => set('allergies', v)}
            placeholder="e.g. peanuts, shellfish" />
        </div>

        <div className="row2">
          <label>Budget
            <select value={form.budget} onChange={(e) => set('budget', e.target.value)}>
              <option value="">Any</option>
              {options.budgets.map((b) => <option key={b.key} value={b.key}>{b.label}</option>)}
            </select>
          </label>
          <label>Style
            <select value={form.style} onChange={(e) => set('style', e.target.value)}>
              <option value="">Any</option>
              {options.styles.map((s) => <option key={s} value={s}>{pretty(s)}</option>)}
            </select>
          </label>
        </div>

        <div className="row2">
          <label>Date
            <input type="date" value={form.date} onChange={(e) => set('date', e.target.value)} />
          </label>
          <label>Time
            <input type="time" value={form.time} disabled={!form.date} onChange={(e) => set('time', e.target.value)} />
          </label>
        </div>
        {form.date && (
          <p className={holiday ? 'hint warn' : 'hint'}>
            {weekday(form.date)}{holiday && ` · ${holiday}: regular hours won't count as proof it's open`}
          </p>
        )}
      </fieldset>

      {running
        ? <button type="button" className="primary" onClick={onCancel}>Stop</button>
        : <button type="submit" className="primary">Find restaurants</button>}
    </form>
  )
}
