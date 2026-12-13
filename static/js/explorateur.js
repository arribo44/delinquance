// Explorateur de la base DuckDB (script externe : CSP sans script en ligne)
(function () {
'use strict';

const NUMBER_FORMAT = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 4 });
const COUNT_FORMAT = new Intl.NumberFormat('fr-FR');
const NULL_KEY = '__null__';

const state = {
  table: null,
  columns: [],
  filters: {},       // { colonne: {values:[...]} | {min, max} | {contains} }
  sort: [],          // [{col, dir}]
  hidden: new Set(),
  offset: 0,
  limit: 100,
  total: 0,
  rows: [],
  facets: {},
};

const $ = (id) => document.getElementById(id);
const grid = $('grid');
const thead = grid.querySelector('thead');
const tbody = grid.querySelector('tbody');

// Jeton CSRF fourni par la page (le cookie CSRF n'est pas lisible en JavaScript)
const CSRF_TOKEN = document.querySelector('meta[name="csrf-token"]').content;

async function api(path, body) {
  // Chemins relatifs : l'API est servie sous /explorateur/api/
  const response = await fetch(path, body === undefined ? { headers: { Accept: 'application/json' } } : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': CSRF_TOKEN },
    credentials: 'same-origin',
    body: JSON.stringify(body),
  });
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}

function debounce(fn, delay) {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), delay); };
}

function storageKey() { return `explorateur:${state.table}:hidden`; }

function loadHidden() {
  try {
    return new Set(JSON.parse(localStorage.getItem(storageKey()) || '[]'));
  } catch { return new Set(); }
}

function saveHidden() {
  try { localStorage.setItem(storageKey(), JSON.stringify([...state.hidden])); } catch {}
}

// ---------------------------------------------------------------------------
// Chargement des données (les réponses périmées sont ignorées)
// ---------------------------------------------------------------------------

let requestId = 0;

async function refresh({ facets = true } = {}) {
  const id = ++requestId;
  grid.classList.add('loading');
  $('error').textContent = '';
  const body = { table: state.table, filters: state.filters, sort: state.sort,
                 offset: state.offset, limit: state.limit };
  try {
    const [rows, facetValues] = await Promise.all([
      api('api/rows', body),
      facets ? api('api/facets', { table: state.table, filters: state.filters }) : null,
    ]);
    if (id !== requestId) return;
    state.total = rows.total;
    state.rows = rows.rows;
    if (facetValues) state.facets = facetValues;
    const strong = document.createElement('strong');
    strong.textContent = COUNT_FORMAT.format(rows.total);
    $('status').replaceChildren(strong, ` lignes · ${rows.ms} ms`);
    if (facetValues) renderFilters();
    renderBody();
    renderPager();
  } catch (e) {
    if (id === requestId) $('error').textContent = e.message;
  } finally {
    if (id === requestId) grid.classList.remove('loading');
  }
}

function filtersChanged() {
  state.offset = 0;
  refresh();
}

// ---------------------------------------------------------------------------
// Rendu
// ---------------------------------------------------------------------------

function visibleColumns() {
  return state.columns.map((c, i) => ({ ...c, index: i })).filter(c => !state.hidden.has(c.name));
}

function isFiltered(name) {
  const f = state.filters[name];
  if (!f) return false;
  return (f.values && f.values.length) || f.min != null || f.max != null || !!f.contains;
}

function renderHeader() {
  const names = document.createElement('tr');
  names.className = 'names';
  const filters = document.createElement('tr');
  filters.className = 'filters';

  for (const col of visibleColumns()) {
    const th = document.createElement('th');
    th.dataset.col = col.name;
    th.title = `${col.name} (${col.type}, ${COUNT_FORMAT.format(col.distinct)} valeurs distinctes)`;
    th.addEventListener('click', (event) => toggleSort(col.name, event.shiftKey));
    names.appendChild(th);

    const fth = document.createElement('th');
    fth.dataset.col = col.name;
    filters.appendChild(fth);
  }
  thead.replaceChildren(names, filters);
  renderSortIndicators();
  renderFilters();
  requestAnimationFrame(() => {
    grid.style.setProperty('--names-height', `${names.getBoundingClientRect().height}px`);
  });
}

function renderSortIndicators() {
  for (const th of thead.querySelectorAll('tr.names th')) {
    const col = state.columns.find(c => c.name === th.dataset.col);
    const position = state.sort.findIndex(s => s.col === col.name);
    let indicator = '';
    if (position >= 0) {
      indicator = state.sort[position].dir === 'asc' ? '▲' : '▼';
      if (state.sort.length > 1) indicator += position + 1;
    }
    th.replaceChildren(col.name);
    const type = document.createElement('span');
    type.className = 'type';
    type.textContent = col.type.toLowerCase();
    th.appendChild(type);
    if (indicator) {
      const sort = document.createElement('span');
      sort.className = 'sort';
      sort.textContent = indicator;
      th.appendChild(sort);
    }
  }
}

function renderFilters() {
  for (const th of thead.querySelectorAll('tr.filters th')) {
    const col = state.columns.find(c => c.name === th.dataset.col);
    th.closest('thead').querySelectorAll(`th[data-col="${CSS.escape(col.name)}"]`)
      .forEach(el => el.classList.toggle('filtered', !!isFiltered(col.name)));

    if (col.kind === 'select') {
      // Liste reconstruite à chaque changement de filtres (filtres croisés)
      th.replaceChildren(buildSelect(col));
    } else if (!th.firstChild) {
      // Champs de saisie créés une seule fois pour ne pas perdre le focus
      th.appendChild(col.kind === 'range' ? buildRange(col) : buildText(col));
    }
  }
}

function buildSelect(col) {
  const select = document.createElement('select');
  select.setAttribute('aria-label', `Filtre ${col.name}`);
  const current = state.filters[col.name]?.values?.[0];
  const currentKey = current === undefined ? '' : (current === null ? NULL_KEY : String(current));

  select.add(new Option('(tous)', ''));
  const values = state.facets[col.name] || [];
  let found = currentKey === '';
  for (const [value, count] of values) {
    const key = value === null ? NULL_KEY : String(value);
    const label = (value === null ? '(vide)' : formatValue(value, col)) + ` (${COUNT_FORMAT.format(count)})`;
    select.add(new Option(label, key));
    if (key === currentKey) found = true;
  }
  if (!found) {
    // Valeur sélectionnée devenue incompatible avec les autres filtres : on la garde visible
    select.add(new Option(`${current === null ? '(vide)' : formatValue(current, col)} (0)`, currentKey));
  }
  select.value = currentKey;

  select.addEventListener('change', () => {
    if (select.value === '') {
      delete state.filters[col.name];
    } else {
      const raw = select.value;
      const match = values.find(([v]) => (v === null ? NULL_KEY : String(v)) === raw);
      state.filters[col.name] = { values: [match ? match[0] : current] };
    }
    filtersChanged();
  });
  return select;
}

function buildRange(col) {
  const wrapper = document.createElement('div');
  wrapper.className = 'range';
  const update = debounce(() => {
    const min = parseNumber(minInput.value);
    const max = parseNumber(maxInput.value);
    if (min == null && max == null) delete state.filters[col.name];
    else state.filters[col.name] = { min, max };
    filtersChanged();
  }, 400);
  const make = (placeholder, key) => {
    const input = document.createElement('input');
    input.type = 'text';
    input.inputMode = 'decimal';
    input.placeholder = placeholder;
    input.setAttribute('aria-label', `${col.name} ${placeholder}`);
    input.value = state.filters[col.name]?.[key] ?? '';
    input.addEventListener('input', update);
    return input;
  };
  const minInput = make('min', 'min');
  const maxInput = make('max', 'max');
  wrapper.append(minInput, maxInput);
  return wrapper;
}

function buildText(col) {
  const input = document.createElement('input');
  input.type = 'search';
  input.placeholder = 'contient…';
  input.setAttribute('aria-label', `Filtre ${col.name}`);
  input.value = state.filters[col.name]?.contains ?? '';
  input.addEventListener('input', debounce(() => {
    const text = input.value.trim();
    if (text) state.filters[col.name] = { contains: text };
    else delete state.filters[col.name];
    filtersChanged();
  }, 300));
  return input;
}

function parseNumber(text) {
  const cleaned = text.replace(/\s/g, '').replace(',', '.');
  if (cleaned === '') return null;
  const value = Number(cleaned);
  return Number.isFinite(value) ? value : null;
}

function formatValue(value, col) {
  if (value === null) return '';
  // Les années et millésimes ne prennent pas de séparateur de milliers
  if (col.numeric && typeof value === 'number' && !/annee|millesime/i.test(col.name)) {
    return NUMBER_FORMAT.format(value);
  }
  return String(value);
}

function renderBody() {
  const columns = visibleColumns();
  if (!state.rows.length) {
    const td = document.createElement('td');
    td.colSpan = columns.length || 1;
    td.className = 'empty';
    td.textContent = 'Aucune ligne ne correspond aux filtres.';
    const tr = document.createElement('tr');
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    return;
  }
  const fragment = document.createDocumentFragment();
  for (const row of state.rows) {
    const tr = document.createElement('tr');
    for (const col of columns) {
      const td = document.createElement('td');
      const value = row[col.index];
      if (value === null) {
        td.className = 'null';
        td.textContent = '—';
      } else {
        if (col.numeric) td.className = 'num';
        td.textContent = formatValue(value, col);
      }
      tr.appendChild(td);
    }
    fragment.appendChild(tr);
  }
  tbody.replaceChildren(fragment);
}

function renderPager() {
  const pages = Math.max(1, Math.ceil(state.total / state.limit));
  const page = Math.floor(state.offset / state.limit) + 1;
  $('page-info').textContent = `Page ${COUNT_FORMAT.format(page)} / ${COUNT_FORMAT.format(pages)}`;
  $('first').disabled = $('prev').disabled = page <= 1;
  $('next').disabled = $('last').disabled = page >= pages;
}

function renderColumnsMenu() {
  const menu = $('columns-menu');
  menu.replaceChildren();
  for (const col of state.columns) {
    const label = document.createElement('label');
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = !state.hidden.has(col.name);
    checkbox.addEventListener('change', () => {
      if (checkbox.checked) state.hidden.delete(col.name);
      else state.hidden.add(col.name);
      saveHidden();
      renderHeader();
      renderBody();
    });
    label.append(checkbox, ' ', col.name);
    menu.appendChild(label);
  }
}

// ---------------------------------------------------------------------------
// Interactions
// ---------------------------------------------------------------------------

function toggleSort(name, additive) {
  const existing = state.sort.find(s => s.col === name);
  if (!additive) state.sort = existing ? [existing] : [];
  if (!existing) {
    state.sort.push({ col: name, dir: 'asc' });
  } else if (existing.dir === 'asc') {
    existing.dir = 'desc';
  } else {
    state.sort = state.sort.filter(s => s !== existing);
  }
  state.offset = 0;
  renderSortIndicators();
  refresh({ facets: false });
}

function goTo(offset) {
  const lastOffset = Math.max(0, (Math.ceil(state.total / state.limit) - 1) * state.limit);
  state.offset = Math.min(Math.max(0, offset), lastOffset);
  refresh({ facets: false });
  grid.scrollTop = 0;
}

$('first').addEventListener('click', () => goTo(0));
$('prev').addEventListener('click', () => goTo(state.offset - state.limit));
$('next').addEventListener('click', () => goTo(state.offset + state.limit));
$('last').addEventListener('click', () => goTo(Infinity));

$('page-size').addEventListener('change', (event) => {
  state.limit = Number(event.target.value);
  state.offset = 0;
  refresh({ facets: false });
});

$('reset').addEventListener('click', () => {
  state.filters = {};
  state.sort = [];
  state.offset = 0;
  renderHeader();
  refresh();
});

$('table').addEventListener('change', (event) => openTable(event.target.value));

// Fermer le menu des colonnes en cliquant ailleurs
document.addEventListener('click', (event) => {
  const menu = document.querySelector('details.columns');
  if (menu.open && !menu.contains(event.target)) menu.open = false;
});

let tableRequestId = 0;

async function openTable(name) {
  const id = ++tableRequestId;
  grid.classList.add('loading');
  try {
    const schema = await api(`api/schema?table=${encodeURIComponent(name)}`);
    if (id !== tableRequestId) return;
    Object.assign(state, { table: name, columns: schema.columns, filters: {}, sort: [],
                           offset: 0, facets: {}, rows: [] });
    state.hidden = loadHidden();
    tbody.replaceChildren();
    renderColumnsMenu();
    renderHeader();
    await refresh();
  } catch (e) {
    $('error').textContent = e.message;
    grid.classList.remove('loading');
  }
}

(async function init() {
  try {
    const { tables, default: defaultTable } = await api('api/tables');
    const select = $('table');
    for (const t of tables) select.add(new Option(`${t.name} (${t.type})`, t.name));
    const initial = tables.some(t => t.name === defaultTable) ? defaultTable : tables[0]?.name;
    select.value = initial;
    if (initial) await openTable(initial);
  } catch (e) {
    $('status').textContent = '';
    $('error').textContent = `Impossible de joindre le serveur : ${e.message}`;
  }
})();

  // Bouton « remonter en haut du tableau » : le tableau défile dans <main>,
  // pas dans la fenêtre, d'où l'écoute du défilement de la grille.
  const haut = $('haut-de-page');
  const majHaut = () => haut.classList.toggle('cache', grid.scrollTop < 300);
  grid.addEventListener('scroll', majHaut, { passive: true });
  haut.addEventListener('click', () => {
    const doux = !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    grid.scrollTo({ top: 0, behavior: doux ? 'smooth' : 'auto' });
    // Le focus revient sur le tableau pour la navigation au clavier
    grid.focus({ preventScroll: true });
  });
  majHaut();

})();
