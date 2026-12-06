// Kitchen inventory UI. Each row is a set of inputs that save on change (blur, Enter, or picking a
// value). Renders with DOM APIs (value/textContent only) so item text can't inject HTML.
import { api } from './common.js';

const LOCATIONS = ['pantry', 'fridge', 'freezer', 'spices', 'other'];
const SOON_DAYS = 3;
const LOW_REMAINING = 25; // same as kitchen.LOW_REMAINING in the API

const form = document.getElementById('item-form');
const formStatus = document.getElementById('form-status');
const filterInput = document.getElementById('filter');
const summary = document.getElementById('summary');
const inventory = document.getElementById('inventory');
const sectionTemplate = document.getElementById('location-template');

let items = [];

function daysUntil(dateStr) {
  if (!dateStr) return null;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return Math.round((new Date(dateStr + 'T00:00:00') - today) / 86400000);
}

const blank = (v) => v === '' || v === null || v === undefined;
const numOrBlank = (raw) => (raw.trim() === '' ? '' : Number(raw));

// Same rule as kitchen.is_low: above 0 but below the keep level, or the last container nearly empty.
function isLow(item) {
  const qty = Number(item.quantity);
  if (qty === 0) return false;
  if (!blank(item.keepAtLeast) && qty < Number(item.keepAtLeast)) return true;
  return !blank(item.remaining) && qty <= 1 && Number(item.remaining) <= LOW_REMAINING;
}

function button(label, title, onClick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.textContent = label;
  b.title = title;
  b.addEventListener('click', onClick);
  return b;
}

function input(attrs) {
  const el = document.createElement(attrs.tag || 'input');
  for (const [k, v] of Object.entries(attrs)) if (k !== 'tag' && k !== 'value') el.setAttribute(k, v);
  if (el.tagName === 'SELECT') {
    for (const loc of LOCATIONS) {
      const opt = document.createElement('option');
      opt.value = opt.textContent = loc;
      el.append(opt);
    }
  }
  el.value = blank(attrs.value) ? '' : String(attrs.value);
  return el;
}

function cell(child, label, className) {
  const td = document.createElement('td');
  td.append(child);
  if (label) td.dataset.label = label; // shown before the value in the phone (card) layout
  if (className) td.className = className;
  return td;
}

// The full item as the API wants it, from a row's inputs.
function readRow(fields) {
  return {
    name: fields.name.value,
    quantity: fields.quantity.value.trim() === '' ? 0 : Number(fields.quantity.value),
    unit: fields.unit.value,
    remaining: numOrBlank(fields.remaining.value),
    keepAtLeast: numOrBlank(fields.keepAtLeast.value),
    location: fields.location.value,
    expires: fields.expires.value,
    notes: fields.notes.value,
  };
}

// Colour the row's inputs: low/out quantity, low % left, expired or expiring soon.
function markRow(fields, item) {
  const low = isLow(item) || Number(item.quantity) === 0;
  fields.quantity.classList.toggle('soon', low);
  fields.remaining.classList.toggle('soon', low && !blank(item.remaining) && Number(item.remaining) <= LOW_REMAINING);
  const days = daysUntil(item.expires);
  fields.expires.classList.toggle('expired', days !== null && days < 0);
  fields.expires.classList.toggle('soon', days !== null && days >= 0 && days <= SOON_DAYS);
  fields.expires.title = days === null ? '' : days < 0 ? 'Expired' : days === 0 ? 'Expires today' : `Expires in ${days}d`;
  fields.name.title = `Updated ${item.updatedAt || '?'} by ${item.updatedBy || '?'}`;
}

function row(item) {
  const tr = document.createElement('tr');
  let current = item;
  let pending = Promise.resolve();
  const label = (what) => `${what} for ${current.name}`;
  const fields = {
    name: input({ 'aria-label': 'Item name', maxlength: 100, required: '', class: 'f-name', value: item.name }),
    quantity: input({ type: 'number', min: 0, max: 100000, step: 'any', class: 'f-num', value: item.quantity }),
    unit: input({ maxlength: 20, class: 'f-unit', value: item.unit }),
    remaining: input({ type: 'number', min: 0, max: 100, step: 'any', class: 'f-num', placeholder: '–', value: item.remaining }),
    keepAtLeast: input({ type: 'number', min: 0, max: 100000, step: 'any', class: 'f-num', placeholder: '–', value: item.keepAtLeast }),
    location: input({ tag: 'select', value: item.location }),
    expires: input({ type: 'date', value: item.expires }),
    notes: input({ maxlength: 500, class: 'f-notes', value: item.notes }),
  };
  const ariaNames = { quantity: 'Quantity', unit: 'Unit', remaining: 'Percent left', keepAtLeast: 'Keep at least', location: 'Where', expires: 'Expires', notes: 'Notes' };
  for (const [key, name] of Object.entries(ariaNames)) fields[key].setAttribute('aria-label', label(name));
  markRow(fields, item);

  const status = document.createElement('span');
  status.className = 'row-status meta';
  status.setAttribute('role', 'status');
  let clearTimer;
  const say = (text, sticky) => {
    status.textContent = text;
    clearTimeout(clearTimer);
    if (!sticky) clearTimer = setTimeout(() => { status.textContent = ''; }, 2000);
  };

  function save(overrides = {}) {
    pending = pending.then(async () => {
      const body = { ...readRow(fields), ...overrides };
      if (!body.name.trim()) {
        fields.name.value = current.name;
        say('Error: the name is required.', true);
        return;
      }
      say('saving…', true);
      try {
        const updated = await api('PUT', `/api/kitchen/items/${current.id}`, body);
        const moved = updated.location !== current.location;
        current = updated;
        items = items.map((i) => (i.id === updated.id ? updated : i));
        if (moved) { render(); formStatus.textContent = `Moved ${updated.name} to ${updated.location}.`; return; }
        if ('quantity' in overrides) fields.quantity.value = String(updated.quantity);
        markRow(fields, updated);
        updateSummary();
        say('saved ✓');
      } catch (err) {
        if (/deleted|no longer exists/i.test(err.message)) { await load(); formStatus.textContent = 'Error: ' + err.message; return; }
        say('Error: ' + err.message, true);
      }
    });
    return pending;
  }

  for (const el of Object.values(fields)) {
    el.addEventListener('change', () => save());
    // Enter in a text/number field saves (via change) without leaving it.
    el.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); el.blur(); el.focus(); } });
  }

  const actions = document.createElement('td');
  actions.className = 'actions';
  actions.append(
    button('−', 'Use one', () => save({ quantity: Math.max(0, Number(fields.quantity.value || 0) - 1) })),
    button('+', 'Add one', () => save({ quantity: Number(fields.quantity.value || 0) + 1 })),
    button('list', 'Add to shopping list', () => run(async () => {
      const body = { name: current.name, unit: current.unit, itemId: current.id };
      const keep = blank(current.keepAtLeast) ? null : Number(current.keepAtLeast);
      if (keep !== null && keep > Number(current.quantity)) body.quantity = keep - Number(current.quantity);
      const entry = await api('POST', '/api/shopping/items', body);
      return entry.alreadyOnList ? `${current.name} is already on the shopping list.` : `Added ${current.name} to the shopping list.`;
    }, { reload: false })),
    button('×', 'Delete', () => {
      if (confirm(`Delete "${current.name}"?`)) run(async () => { await api('DELETE', `/api/kitchen/items/${current.id}`); return `Deleted ${current.name}.`; });
    }),
    status,
  );

  tr.append(
    cell(fields.name),
    cell(fields.quantity, 'Qty'),
    cell(fields.unit, 'Unit'),
    cell(fields.remaining, '% left'),
    cell(fields.keepAtLeast, 'Keep at least'),
    cell(fields.location, 'Where'),
    cell(fields.expires, 'Expires'),
    cell(fields.notes, 'Notes'),
    actions,
  );
  return tr;
}

async function run(action, { reload = true } = {}) {
  formStatus.textContent = '';
  try {
    const done = await action();
    if (reload) await load();
    formStatus.textContent = typeof done === 'string' ? done : '';
  } catch (err) {
    formStatus.textContent = 'Error: ' + err.message;
  }
}

function updateSummary() {
  const expiring = items.filter((i) => { const d = daysUntil(i.expires); return d !== null && d <= SOON_DAYS; });
  const low = items.filter(isLow);
  const notes = [];
  if (low.length) notes.push(`${low.length} running low`);
  if (expiring.length) notes.push(`${expiring.length} expired or expiring soon`);
  summary.textContent = `${items.length} items` + (notes.length ? `, ${notes.join(', ')}` : '');
}

function render() {
  const q = filterInput.value.trim().toLowerCase();
  const shown = items.filter((i) => !q || `${i.name} ${i.notes} ${i.location}`.toLowerCase().includes(q));
  updateSummary();

  inventory.replaceChildren();
  if (!shown.length) {
    const p = document.createElement('p');
    p.className = 'meta';
    p.textContent = items.length ? 'Nothing matches that filter.' : 'Nothing here yet. Add the first item above.';
    inventory.append(p);
    return;
  }
  for (const loc of LOCATIONS) {
    const group = shown.filter((i) => i.location === loc);
    if (!group.length) continue;
    const section = sectionTemplate.content.firstElementChild.cloneNode(true);
    section.querySelector('h2').textContent = `${loc} (${group.length})`;
    section.querySelector('tbody').append(...group.map(row));
    inventory.append(section);
  }
}

async function load() {
  const data = await api('GET', '/api/kitchen/items');
  items = data.items;
  render();
}

form.addEventListener('submit', (e) => {
  e.preventDefault();
  const f = form.elements;
  const body = {
    name: f.name.value,
    quantity: f.quantity.value === '' ? 1 : Number(f.quantity.value),
    unit: f.unit.value,
    location: f.location.value,
    expires: f.expires.value,
    notes: f.notes.value,
    remaining: numOrBlank(f.remaining.value),
    keepAtLeast: numOrBlank(f.keepAtLeast.value),
  };
  run(async () => {
    const item = await api('POST', '/api/kitchen/items', body);
    form.reset();
    f.name.focus();
    return `Added ${item.name} to the ${item.location}.`;
  });
});

filterInput.addEventListener('input', render);

load().catch((err) => { inventory.textContent = 'Could not load inventory: ' + err.message; });
