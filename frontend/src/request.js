// Form presets, and the form turned into the backend's PlanRequest.

// The brief's own example: a big group, two diets, a public holiday.
export const BRIEF_EXAMPLE = {
  neighborhood: 'Mission', start: '16th St Mission BART', party_size: 8, cuisines: [],
  diets: ['halal', 'gluten_free'], allergies: [], budget: '$$', style: '', note: '', date: '2026-12-25', time: '19:00',
}

export const EMPTY_FORM = {
  neighborhood: 'Mission', start: '16th St Mission BART', party_size: 4, cuisines: [],
  diets: [], allergies: [], budget: '', style: '', note: '', date: '', time: '19:00',
}

// The form state, turned into the backend's PlanRequest.
export function toRequest(form, options) {
  const hood = options.neighborhoods.find((n) => n.name === form.neighborhood)
  const start = hood?.starts.find((s) => s.label === form.start)
  return {
    neighborhood: form.neighborhood,
    party_size: Number(form.party_size),
    cuisines: form.cuisines,
    diets: form.diets,
    allergies: form.allergies,
    budget: form.budget || null,
    style: form.style || null,
    note: form.note?.trim() || null,
    date: form.date || null,
    time: form.date && form.time ? form.time : null,
    near_lat: start?.lat ?? null,
    near_lon: start?.lon ?? null,
    near_label: start?.label ?? null,
  }
}
