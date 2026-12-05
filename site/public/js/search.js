// Site search backed by the static Pagefind index (built at deploy time, no server).
// External file on purpose: the CSP disallows inline scripts.
const input = document.getElementById('q');
const status = document.getElementById('search-status');
const list = document.getElementById('search-results');
const form = input.closest('form');

let pagefind;
async function load() {
  if (!pagefind) {
    pagefind = await import('/pagefind/pagefind.js');
    await pagefind.init();
  }
  return pagefind;
}

function render(results) {
  list.replaceChildren();
  for (const r of results) {
    const li = document.createElement('li');
    const a = document.createElement('a');
    a.href = r.url;
    a.textContent = r.meta.title || r.url;
    const p = document.createElement('p');
    p.className = 'meta';
    // Pagefind excerpts contain only <mark> tags around matched words; rebuild them safely.
    for (const [i, part] of r.excerpt.split(/<\/?mark>/).entries()) {
      if (i % 2) {
        const m = document.createElement('mark');
        m.textContent = part;
        p.append(m);
      } else {
        p.append(part);
      }
    }
    li.append(a, p);
    list.append(li);
  }
}

async function search(query) {
  if (!query.trim()) {
    status.textContent = '';
    list.replaceChildren();
    return;
  }
  status.textContent = 'Searching...';
  try {
    const pf = await load();
    const res = await pf.debouncedSearch(query, {}, 250);
    if (res === null) return; // superseded by a newer keystroke
    const results = await Promise.all(res.results.slice(0, 20).map((r) => r.data()));
    status.textContent = `${res.results.length} result${res.results.length === 1 ? '' : 's'} for "${query}"`;
    render(results);
  } catch (err) {
    status.textContent = 'Search is unavailable right now.';
    console.error(err);
  }
}

form.addEventListener('submit', (e) => {
  e.preventDefault();
  const url = new URL(location.href);
  url.searchParams.set('q', input.value);
  history.replaceState(null, '', url);
  search(input.value);
});
input.addEventListener('input', () => search(input.value));

const initial = new URL(location.href).searchParams.get('q');
if (initial) {
  input.value = initial;
  search(initial);
}
