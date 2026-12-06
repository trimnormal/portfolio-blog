// Kitchen inventory UI. Renders with DOM APIs (textContent only) so item text can't inject HTML.
import { api } from './common.js';

const LOCATIONS = ['pantry', 'fridge', 'freezer', 'spices', 'other'];
const SOON_DAYS = 3;

const form = document.getElementById('item-form');
const legend = document.getElementById('form-legend');
const submitBtn = document.getElementById('submit-btn');
const cancelBtn = document.getElementById('cancel-btn');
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

function cell(text, className, label) {
  const td = document.createElement('td');
  td.textContent = text;
  if (className) td.className = className;
  if (label) td.dataset.label = label; // shown before the value in the phone (card) layout
  return td;
}

function button(label, title, onClick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.textContent = label;
  b.title = title;
  b.addEventListener('click', onClick);
  return b;
}

function itemPayload(item, overrides = {}) {
  const { name, quantity, unit, location, expires, notes, keepAtLeast } = item;
  return { name, quantity, unit, location, expires, notes, keepAtLeast, ...overrides };
}

async function run(action, message) {
  formStatus.textContent = message || '';
  try {
    const done = await action();
    await load();
    formStatus.textContent = typeof done === 'string' ? done : '';
  } catch (err) {
    formStatus.textContent = 'Error: ' + err.message;
  }
}

function row(item) {
  const tr = document.createElement('tr');
  const days = daysUntil(item.expires);
  const name = cell(item.name);
  name.title = `Updated ${item.updatedAt || '?'} by ${item.updatedBy || '?'}`;
  const keep = item.keepAtLeast === '' || item.keepAtLeast === undefined ? null : Number(item.keepAtLeast);
  const low = keep !== null && Number(item.quantity) < keep;
  const qtyText = `${item.quantity}${item.unit ? ' ' + item.unit : ''}` + (keep !== null ? ` (keep ${keep})` : '');
  tr.append(name, cell(qtyText, low || Number(item.quantity) === 0 ? 'num soon' : 'num', 'Qty'));

  let expiresText = item.expires || '';
  let expiresClass = '';
  if (days !== null && days < 0) { expiresText += ' (expired)'; expiresClass = 'expired'; }
  else if (days !== null && days <= SOON_DAYS) { expiresText += days === 0 ? ' (today)' : ` (${days}d)`; expiresClass = 'soon'; }
  tr.append(cell(expiresText, expiresClass, 'Expires'), cell(item.notes || '', '', 'Notes'));

  const actions = document.createElement('td');
  actions.className = 'actions';
  actions.append(
    button('−', 'Use one', () => run(() => api('PUT', `/api/kitchen/items/${item.id}`,
      itemPayload(item, { quantity: Math.max(0, Number(item.quantity) - 1) })))),
    button('+', 'Add one', () => run(() => api('PUT', `/api/kitchen/items/${item.id}`,
      itemPayload(item, { quantity: Number(item.quantity) + 1 })))),
    button('list', 'Add to shopping list', () => run(async () => {
      const body = { name: item.name, unit: item.unit, itemId: item.id };
      if (keep !== null && keep > Number(item.quantity)) body.quantity = keep - Number(item.quantity);
      const entry = await api('POST', '/api/shopping/items', body);
      return entry.alreadyOnList ? `${item.name} is already on the shopping list.` : `Added ${item.name} to the shopping list.`;
    })),
    button('edit', 'Edit', () => startEdit(item)),
    button('×', 'Delete', () => {
      if (confirm(`Delete "${item.name}"?`)) run(() => api('DELETE', `/api/kitchen/items/${item.id}`));
    }),
  );
  tr.append(actions);
  return tr;
}

function render() {
  const q = filterInput.value.trim().toLowerCase();
  const shown = items.filter((i) => !q || `${i.name} ${i.notes} ${i.location}`.toLowerCase().includes(q));
  const expiring = items.filter((i) => { const d = daysUntil(i.expires); return d !== null && d <= SOON_DAYS; });
  summary.textContent = `${items.length} items` + (expiring.length ? `, ${expiring.length} expired or expiring soon` : '');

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

function startEdit(item) {
  for (const key of ['id', 'name', 'quantity', 'unit', 'location', 'expires', 'notes', 'keepAtLeast']) {
    form.elements[key].value = item[key] ?? '';
  }
  legend.textContent = `Edit "${item.name}"`;
  submitBtn.textContent = 'Save changes';
  cancelBtn.hidden = false;
  form.scrollIntoView({ behavior: 'smooth' });
  form.elements.name.focus();
}

function resetForm() {
  form.reset();
  form.elements.id.value = '';
  legend.textContent = 'Add an item';
  submitBtn.textContent = 'Add item';
  cancelBtn.hidden = true;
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
    keepAtLeast: f.keepAtLeast.value === '' ? '' : Number(f.keepAtLeast.value),
  };
  const id = f.id.value;
  run(async () => {
    await (id ? api('PUT', `/api/kitchen/items/${id}`, body) : api('POST', '/api/kitchen/items', body));
    resetForm();
    f.name.focus();
  }, 'Saving...');
});

cancelBtn.addEventListener('click', resetForm);
filterInput.addEventListener('input', render);

load().catch((err) => { inventory.textContent = 'Could not load inventory: ' + err.message; });
