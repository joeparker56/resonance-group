const searchForm = document.querySelector('#search');
const results = document.querySelector('#results');
const queue = document.querySelector('#shifts');
const filter = document.querySelector('#filter');
const error = document.querySelector('#error');
const requests = new Map();

let data;
let active;
let searchVersion = 0;
const rankings = new Map();

const labels = {
  eligible: 'Eligible',
  eligible_needs_approval: 'Overtime approval',
  needs_review: 'Needs review',
  pending: 'Pending',
  accepted: 'Accepted',
  rejected: 'Rejected',
  confirmed: 'Confirmed',
};

function html(value) {
  return String(value ?? '').replace(/[&<>"']/g, char =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
}

async function get(url) {
  const response = await fetch(url);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || 'Could not load data.');
  return payload;
}

function badge(status, label = labels[status]) {
  return `<span class="badge ${html(status)}">${html(label)}</span>`;
}

function friendlyDate(value) {
  return new Intl.DateTimeFormat('en-GB', {
    weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC',
  }).format(new Date(`${value}T00:00:00Z`));
}

function candidateRows(rows) {
  return rows.filter(row => row.caregiver_id).sort((a, b) => Number(a.rank) - Number(b.rank));
}

function coverage(rows) {
  if (rows.some(row => row.status === 'eligible')) return 'eligible';
  return candidateRows(rows).length ? 'review' : 'empty';
}

function renderQueue() {
  const visible = data.shifts.filter(shift => {
    const rows = rankings.get(shift.shift_id) || [];
    if (filter.value === 'review') {
      return rows.some(row => ['needs_review', 'eligible_needs_approval'].includes(row.status));
    }
    return filter.value === 'all' || coverage(rows) === filter.value;
  });
  document.querySelector('#count').textContent = `${visible.length} / ${data.shifts.length}`;
  queue.innerHTML = visible.map(shift => {
    const rows = rankings.get(shift.shift_id) || [];
    const ready = rows.filter(row => row.status === 'eligible').length;
    const state = coverage(rows);
    const label = ready ? `${ready} eligible` : state === 'review' ? 'Review required' : 'No cover';
    const latestRequest = requests.get(shift.shift_id)?.at(-1);
    return `<button class="shift" data-shift="${html(shift.shift_id)}" aria-pressed="${shift.shift_id === active?.shift.shift_id}">
      <span><strong>${html(shift.patient_id)}</strong> <small>${html(shift.shift_id)}</small></span>
      ${latestRequest ? badge(requestStatus(latestRequest)) : badge(state, label)}
      <span class="shift-time">${friendlyDate(shift.date)} · ${html(shift.start)}–${html(shift.end)}</span>
    </button>`;
  }).join('') || '<p class="muted">No shifts match this filter.</p>';
}

function requestStatus(request) {
  const responses = [request.caregiver, request.patient];
  if (responses.includes('rejected')) return 'rejected';
  return responses.every(response => response === 'accepted') ? 'confirmed' : 'pending';
}

function renderRequests(shiftRequests) {
  if (!shiftRequests.length) return '';
  return `<section class="requests"><h3>Coverage requests</h3><p class="muted">Simulate each person's response. Both must accept to confirm coverage.</p>
    ${shiftRequests.map((request, index) => `<div class="request">
      <div class="request-head"><strong>${html(data.caregivers[request.id] || request.id)}</strong>
      ${badge(requestStatus(request))}</div>
      <div class="responses">${['caregiver', 'patient'].map(side => `<label>${side === 'patient' ? 'Patient' : 'Caregiver'}
        <select data-request="${index}" data-side="${side}">
          ${['pending', 'accepted', 'rejected'].map(status => `<option value="${status}" ${request[side] === status ? 'selected' : ''}>${labels[status]}</option>`).join('')}
        </select></label>`).join('')}</div>
    </div>`).join('')}
  </section>`;
}

function renderCandidates(rows, shiftRequests) {
  return rows.map(row => {
    const id = row.caregiver_id;
    const sent = shiftRequests.some(request => request.id === id && requestStatus(request) !== 'rejected');
    const hasActiveRequest = shiftRequests.some(request => requestStatus(request) !== 'rejected');
    const canOffer = !hasActiveRequest && row.status !== 'needs_review';
    const approval = row.requires_coordinator_approval === 'Y';
    const response = Number(row.median_response_minutes) < 1000000 ? `${html(row.median_response_minutes)} min` : 'Unavailable';
    return `<article class="candidate">
      <div class="candidate-head"><span class="rank">#${html(row.rank)}</span>
        <div><h3>${html(data.caregivers[id] || id)}</h3><small>${html(id)}</small></div>
        ${badge(row.status)}
      </div>
      <dl class="metrics">
        <div><dt>Prior visits</dt><dd>${html(row.prior_visits_patient)}</dd></div>
        <div><dt>90-day acceptance</dt><dd>${Math.round(Number(row.acceptance_rate_90d) * 100)}%</dd></div>
        <div><dt>90-day no-shows</dt><dd>${html(row.no_shows_90d)}</dd></div>
        <div><dt>Median response</dt><dd>${response}</dd></div>
        <div><dt>Distance</dt><dd>${html(row.distance_km)} km</dd></div>
        <div><dt>Weekly hours before / after / max</dt><dd>${html(row.weekly_hours_before)} / ${html(row.weekly_hours_after)} / ${html(row.max_weekly_hours)}</dd></div>
      </dl>
      <div class="candidate-foot">
        <details><summary>Ranking details</summary><p>Status first, then prior visits, acceptance, no-shows, response time, distance and caregiver ID.</p><code>${html(row.rank_basis)}</code></details>
        ${row.status === 'needs_review' ? `<span class="muted">${html(row.review_reason.replaceAll('_', ' ').toLowerCase())}</span>`
          : `<button type="button" data-offer="${html(id)}" ${canOffer ? '' : 'disabled'}>${sent ? 'Request created' : approval ? 'Approve overtime and request' : 'Create request'}</button>`}
      </div>
    </article>`;
  }).join('');
}

function renderResults() {
  const { shift, candidates } = active;
  const patient = data.patients[shift.patient_id] || {};
  const rows = candidateRows(candidates);
  const shiftRequests = requests.get(shift.shift_id) || [];
  results.setAttribute('aria-busy', 'false');
  results.innerHTML = `<div class="result-head">
    <p class="eyebrow">${html(patient.agency_id)} · ${html(shift.reported_at ? shift.shift_id : 'Appointment search')}</p>
    <h2>${html(shift.patient_id)} <span class="time">${friendlyDate(shift.date)} · ${html(shift.start)}–${html(shift.end)}</span></h2>
    <p class="muted">${[patient.care_needs, patient.language, patient.required_certifications].filter(Boolean).map(html).join(' · ')}</p>
    ${shift.call_out_reason ? `<p class="muted">Call-out · ${html(shift.call_out_reason)}</p>` : ''}
  </div>
  ${renderRequests(shiftRequests)}
  <div class="candidate-list">
    <h3>Ranked candidates <span class="count">${rows.length}</span></h3>
    ${rows.length ? renderCandidates(rows, shiftRequests) : '<div class="empty"><strong>No cover found</strong><p>No candidate passed the checks for this appointment. Try another time or escalate the shift to a coordinator.</p></div>'}
  </div>`;
}

function openShift(shift) {
  active = { shift, candidates: rankings.get(shift.shift_id) || [] };
  renderQueue();
  renderResults();
}

filter.addEventListener('change', renderQueue);
queue.addEventListener('click', event => {
  const button = event.target.closest('[data-shift]');
  if (!button) return;
  searchVersion++;
  searchForm.querySelector('button').disabled = false;
  error.hidden = true;
  openShift(data.shifts.find(shift => shift.shift_id === button.dataset.shift));
  queue.querySelector('[aria-pressed="true"]')?.focus();
});

searchForm.addEventListener('submit', async event => {
  event.preventDefault();
  const version = ++searchVersion;
  error.hidden = true;
  const button = searchForm.querySelector('button');
  button.disabled = true;
  try {
    const result = await get(`/api/search?${new URLSearchParams(new FormData(searchForm))}`);
    if (version !== searchVersion) return;
    active = result;
    renderQueue();
    renderResults();
  } catch (failure) {
    if (version !== searchVersion) return;
    error.textContent = failure.message;
    error.hidden = false;
  } finally {
    if (version === searchVersion) button.disabled = false;
  }
});

results.addEventListener('click', event => {
  const button = event.target.closest('[data-offer]');
  if (!button || button.disabled) return;
  const shiftRequests = requests.get(active.shift.shift_id) || [];
  shiftRequests.push({ id: button.dataset.offer, caregiver: 'pending', patient: 'pending' });
  requests.set(active.shift.shift_id, shiftRequests);
  renderQueue();
  renderResults();
  results.querySelector(`[data-request="${shiftRequests.length - 1}"]`)?.focus();
});

results.addEventListener('change', event => {
  const { request, side } = event.target.dataset;
  if (request === undefined) return;
  const shiftRequests = requests.get(active.shift.shift_id);
  const previous = shiftRequests[Number(request)];
  const value = event.target.value;
  const otherSide = side === 'patient' ? 'caregiver' : 'patient';
  if (value !== 'rejected' && previous[otherSide] !== 'rejected' &&
      shiftRequests.some(item => item !== previous && requestStatus(item) !== 'rejected')) {
    event.target.value = previous[side];
    return;
  }
  previous[side] = value;
  renderQueue();
  renderResults();
  results.querySelector(`[data-request="${request}"][data-side="${side}"]`)?.focus();
});

async function init() {
  try {
    data = await get('/api/demo');
    for (const row of data.candidates) {
      if (!rankings.has(row.shift_id)) rankings.set(row.shift_id, []);
      rankings.get(row.shift_id).push(row);
    }
    data.shifts.sort((a, b) => `${a.date}${a.start}${a.shift_id}`.localeCompare(`${b.date}${b.start}${b.shift_id}`));
    const date = searchForm.elements.date;
    date.min = data.first_day;
    date.max = data.last_day;
    document.querySelector('#patients').innerHTML = Object.keys(data.patients).sort()
      .map(id => `<option value="${html(id)}"></option>`).join('');
    const first = data.shifts.find(shift => shift.shift_id === 'S00179') || data.shifts[0];
    for (const key of ['patient_id', 'date', 'start', 'end']) searchForm.elements[key].value = first[key];
    openShift(first);
    searchForm.querySelector('button').disabled = false;
  } catch (failure) {
    results.textContent = failure.message;
    results.setAttribute('aria-busy', 'false');
  }
}
searchForm.querySelector('button').disabled = true;
init();
