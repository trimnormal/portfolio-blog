// Shopping list UI, built for a phone in the store: tap an entry to check it off.
// Renders with DOM APIs (textContent only) so entry text can't inject HTML.
import { api } from './common.js';

const list = document.getElementById('list');
const doneSection = document.getElementById('done-section');
const doneHeading = document.getElementById('done-heading');
const doneList = document.getElementById('done-list');
const suggestions = document.getElementById('suggestions');
const suggestionList = document.getElementById('suggestion-list');
const restockBox = document.getElementById('restock');
const statusEl = document.getElementById('status');
const form = document.getElementById('add-form');

const RESTOCK_KEY = 'shopping.restock';
restockBox.checked = localStorage.getItem(RESTOCK_KEY) !== 'off';
restockBox.addEventListener('change', () => localStorage.setItem(RESTOCK_KEY, restockBox.checked ? 'on' : 'off'));

function amount(qty, unit) {
  if (qty === '' || qty === null || qty === undefined) return unit || '';
  return `${qty}${unit ? ' ' + unit : ''}`;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(label, title, onClick, className) {
  const b = el('button', className, label);
  b.type = 'button';
  b.title = title;
  b.setAttribute('aria-label', title);
  b.addEventListener('click', onClick);
  return b;
}

async function run(action) {
  try {
    const message = await action();
    await load();
    statusEl.textContent = message || '';
  } catch (err) {
    statusEl.textContent = 'Error: ' + err.message;
  }
}

function restockMessage(entry) {
  if (!('restocked' in entry)) return `${entry.name} checked off.`;
  if (!entry.restocked) return `${entry.name} checked off (not in the kitchen inventory, so nothing to restock).`;
  const r = entry.restocked;
  if (entry.restockedNew) {
    return `${entry.name} checked off and added to the kitchen: ${amount(r.quantity, r.unit)} ${r.name} in the ${r.location}.`;
  }
  return `${entry.name} checked off; kitchen now has ${amount(r.quantity, r.unit)} ${r.name}.`;
}

function entryRow(entry) {
  const li = el('li');
  const qty = amount(entry.quantity, entry.unit);
  const main = button('', entry.checked ? `Uncheck ${entry.name}` : `Check off ${entry.name}`, () =>
    run(async () => {
      const updated = await api('PUT', `/api/shopping/items/${entry.id}`, {
        checked: !entry.checked,
        restock: !entry.checked && restockBox.checked,
      });
      return entry.checked ? `${entry.name} is back on the list.` : restockMessage(updated);
    }), 'shop-item');
  main.setAttribute('aria-pressed', String(entry.checked));
  main.append(el('span', 'box', entry.checked ? '[x]' : '[ ]'), el('span', 'shop-name', entry.name));
  if (qty) main.append(el('span', 'shop-qty', qty));
  if (entry.notes) main.append(el('span', 'shop-notes meta', entry.notes));
  li.append(
    main,
    button('×', `Remove ${entry.name} from the list`, () =>
      run(async () => { await api('DELETE', `/api/shopping/items/${entry.id}`); return `Removed ${entry.name}.`; }),
      'shop-remove'),
  );
  return li;
}

const REASONS = { out: 'out', low: 'low', expired: 'expired', expiringSoon: 'expiring soon' };

function suggestionRow(item, reason) {
  const li = el('li');
  let detail = REASONS[reason];
  if (reason === 'low') {
    detail += `: ${amount(item.quantity, item.unit)}`;
    if (item.remaining !== '' && item.remaining !== undefined) detail += `, ${item.remaining}% left`;
    if (item.keepAtLeast !== '' && item.keepAtLeast !== undefined) detail += `, keep ${amount(item.keepAtLeast, item.unit)}`;
  }
  if (reason === 'expired' || reason === 'expiringSoon') detail += ` (${item.expires})`;
  li.append(
    el('span', 'shop-name', item.name),
    el('span', 'meta', ` ${detail} `),
    button('+ add', `Add ${item.name} to the list`, () =>
      run(async () => {
        const body = { name: item.name, unit: item.unit, itemId: item.id };
        if (item.keepAtLeast !== '' && Number(item.keepAtLeast) > Number(item.quantity)) {
          body.quantity = Number(item.keepAtLeast) - Number(item.quantity);
        }
        await api('POST', '/api/shopping/items', body);
        return `Added ${item.name}.`;
      })),
  );
  return li;
}

function render(entries, needs) {
  const open = entries.filter((e) => !e.checked);
  const done = entries.filter((e) => e.checked);

  list.replaceChildren(...open.map(entryRow));
  if (!open.length) list.append(el('li', 'meta', done.length ? 'All done.' : 'The list is empty.'));

  doneSection.hidden = !done.length;
  doneHeading.textContent = `Checked off (${done.length})`;
  doneList.replaceChildren(...done.map(entryRow));

  const rows = [];
  for (const reason of Object.keys(REASONS)) {
    for (const item of needs[reason] || []) if (!item.onList) rows.push(suggestionRow(item, reason));
  }
  suggestions.hidden = !rows.length;
  suggestionList.replaceChildren(...rows);
}

async function load() {
  const [{ items }, needs] = await Promise.all([api('GET', '/api/shopping/items'), api('GET', '/api/shopping/needs')]);
  render(items, needs);
}

form.addEventListener('submit', (e) => {
  e.preventDefault();
  const f = form.elements;
  const body = { name: f.name.value, unit: f.unit.value, notes: f.notes.value };
  if (f.quantity.value !== '') body.quantity = Number(f.quantity.value);
  run(async () => {
    const entry = await api('POST', '/api/shopping/items', body);
    form.reset();
    f.name.focus();
    return entry.alreadyOnList ? `${entry.name} is already on the list.` : `Added ${entry.name}.`;
  });
});

document.getElementById('clear-btn').addEventListener('click', () =>
  run(async () => { const { removed } = await api('POST', '/api/shopping/clear-checked'); return `Cleared ${removed}.`; }));

// Someone else may be shopping or adding at the same time: refresh when the page comes back
// into view, and every 30 s while it's visible.
document.addEventListener('visibilitychange', () => { if (!document.hidden) load().catch(() => {}); });
setInterval(() => { if (!document.hidden) load().catch(() => {}); }, 30000);

load().catch((err) => { list.replaceChildren(el('li', 'meta', 'Could not load the list: ' + err.message)); });
