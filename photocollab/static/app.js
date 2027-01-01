// PhotoCollab's screens. h() builds elements, and text always goes in as text. theme.js handles dark and light.

const $ = (selector) => document.querySelector(selector);

// Gives a node these children. Those it already has are not taken out and put back, which is slow for thousands of photos.
function arrange(parent, nodes) {
  const kept = new Set(nodes);
  for (const child of [...parent.childNodes]) if (!kept.has(child)) child.remove();
  let at = parent.firstChild;
  for (const node of nodes) if (node === at) at = at.nextSibling; else parent.insertBefore(node, at);
}

function h(tag, props, ...children) {
  const [name, ...classes] = tag.split('.');
  const node = document.createElement(name || 'div');
  if (classes.length) node.className = classes.join(' ');
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== 'list') node[key] = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat(3).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

const button = (text, onclick, kind = 'button', props) => h(`button.${kind}`, { type: 'button', onclick, ...props }, text);
const labelled = (text, control) => h('label', {}, text, control);
const plural = (n, one, many = one + 's') => `${n.toLocaleString()} ${n === 1 ? one : many}`;

// A part of a small drawing.
const svgPart = (tag, props) => { const node = document.createElementNS('http://www.w3.org/2000/svg', tag); for (const [key, value] of Object.entries(props)) node.setAttribute(key, value); return node; };

// A page with a panel on its left, for the button that opens the left pane on a phone.
function sidePanelIcon() {
  const icon = svgPart('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true' });
  icon.append(svgPart('rect', { x: 3, y: 4, width: 18, height: 16, rx: 2.5 }), svgPart('path', { d: 'M9.5 4v16' }));
  return icon;
}

// An eye, crossed out while the password can be read. Pressing it shows or hides what is typed in `input`.
function eye(input) {
  const draw = () => {
    const shown = input.type === 'text', icon = svgPart('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true' });
    icon.append(svgPart('path', { d: 'M2 12c2.5-4.5 6-6.8 10-6.8s7.5 2.3 10 6.8c-2.5 4.5-6 6.8-10 6.8S4.5 16.5 2 12Z' }), svgPart('circle', { cx: 12, cy: 12, r: 3.1 }), ...(shown ? [svgPart('path', { d: 'M4 20 20 4' })] : []));
    node.replaceChildren(icon);
    node.title = shown ? 'Hide password' : 'Show password';
    node.setAttribute('aria-label', node.title);
  };
  const node = h('button.eye', { type: 'button', onclick: () => { input.type = input.type === 'text' ? 'password' : 'text'; draw(); } });
  input.redrawEye = draw;
  draw();
  return node;
}

// A box for a password, with an eye to read what is typed. The label is a sibling, so that a click on the eye is not one on the label.
function passwordBox(text, props) {
  const input = h('input.field', { type: 'password', required: true, maxLength: 200, ...props });
  return { input, node: h('div', {}, h('label', { htmlFor: input.id }, text), h('.secret', {}, input, eye(input))) };
}

// Four groups of four characters that are not mistaken for each other. That is 80 bits, so nobody guesses it.
function strongPassword() {
  const letters = 'abcdefghijkmnpqrstuvwxyz23456789'; // 32 of them, so each is as likely
  return [...crypto.getRandomValues(new Uint8Array(16))].map((n) => letters[n % 32]).join('').replace(/.{4}(?=.)/g, '$&-');
}

// Copies what is in a box. Browsers only have `navigator.clipboard` on https, and many use the app at home without it.
async function copyFrom(input) {
  try { await navigator.clipboard.writeText(input.value); return true; } catch { /* the older way */ }
  const type = input.type;
  input.type = 'text';
  input.select();
  try { return document.execCommand('copy'); } catch { return false; } finally { input.type = type; }
}

// A box for a password that the owner makes for someone else, with a button that fills in a strong one and copies it.
function newPasswordBox(text, props) {
  const box = passwordBox(text, { minLength: 8, autocomplete: 'new-password', ...props }), said = h('span.small.muted', { role: 'status' });
  const make = button('Create and copy a strong password', async () => {
    box.input.value = strongPassword();
    box.input.type = 'text';
    box.input.redrawEye();
    said.textContent = await copyFrom(box.input) ? 'Copied. Save it here, then send it to them.' : 'Your browser did not allow copying. Select it and copy it yourself.';
  });
  box.input.addEventListener('input', () => { said.textContent = ''; });
  return { input: box.input, node: h('.stack', {}, box.node, h('.row', {}, make, said)), reset: () => { said.textContent = ''; box.input.type = 'password'; box.input.redrawEye(); } };
}

// The details of the photos beside the enlarged one, fetched before anyone asks, so that going there does not have to wait.
// They are only used for a short while, and not after a change, because that can be about any photo.
const ahead = new Map(), FRESH = 20000;
function fetchAhead(id) {
  if (!id || performance.now() - ahead.get(id)?.at < FRESH / 2 || state.library.tasks?.some((task) => !task.said)) return ahead.get(id)?.photo ?? Promise.resolve(null);
  const one = { at: performance.now(), photo: api('GET', '/photos/' + id).catch(() => null) };
  ahead.set(id, one);
  return one.photo;
}

async function detailsOf(id) {
  const one = ahead.get(id);
  ahead.delete(id); // what is shown may be changed, so the next visit needs new ones
  return (one && performance.now() - one.at < FRESH && await one.photo) || api('GET', '/photos/' + id).catch(() => null);
}

async function api(method, path, body) {
  const changes = method !== 'GET' && !path.endsWith('/path');
  if (changes) ahead.clear();
  try { return await sendRequest(method, path, body); } finally { if (changes) ahead.clear(); } // also what was fetched meanwhile
}

async function sendRequest(method, path, body) {
  let response;
  if (method !== 'GET' && !path.endsWith('/path')) $('#toast').replaceChildren(); // its Undo is about to be out of date
  try {
    response = await fetch('/api' + path, { method, headers: { 'X-PhotoCollab': '1', ...(body && { 'Content-Type': body instanceof Blob ? body.type || 'application/octet-stream' : 'application/json' }) }, body: body instanceof Blob ? body : body && JSON.stringify(body) });
  } catch { throw new Error('PhotoCollab could not be reached. Check your connection and try again.'); }
  const data = await response.json().catch(() => null);
  if (response.ok) return data;
  if (response.status === 401 && state.user) { state.user = null; await boot(); }
  throw Object.assign(new Error(typeof data?.detail === 'string' ? data.detail : 'Something went wrong. Try again.'), { status: response.status, problem: data?.problem });
}

// Runs an action, showing why it failed if it does.
async function attempt(action) {
  try { return await action(); } catch (error) { toast(error); }
}

// What an error says. If it is about a file, the owner can click it to see exactly what went wrong.
const errorText = (error) => [error.message, error.problem && button('See details', () => showProblem(error.problem), 'link')].filter(Boolean);

let toastTimer;
// `text` can be an error too. `undo` is the list of changes to take back, or a function that does it.
function toast(text, undo) {
  clearTimeout(toastTimer);
  const clear = () => $('#toast').replaceChildren();
  $('#toast').replaceChildren(h('span', {}, text instanceof Error ? errorText(text) : text),
    undo ? button('Undo', () => attempt(async () => { clear(); if (await (typeof undo === 'function' ? undo() : undoAll(undo)) === LATER) return; toast('Undone.'); await refresh(); }), 'undo') : '',
    button('Close', clear, 'close'));
  toastTimer = setTimeout(clear, undo || text.problem ? 20000 : 8000);
}

const undoAll = (ids) => api('POST', '/undo', { ids });
const LATER = 'later'; // what an undo returns if it is a task, which says itself when it is done

// ---- state ----------------------------------------------------------------

const state = {
  user: null, library: null, view: 'all', value: '', q: '', sort: 'taken', down: false, searchSort: 'match', guessed: 0,
  photos: [], total: 0, photo: null, wanted: null, // the photo that is open, and the number of the one being fetched to take its place
  big: false, selecting: false, selected: new Set(), anchor: null, edit: null,
  before: null, faces: [], face: null, // the faces to name on the People page, and the one whose photos are shown
  waiting: { photos: [], total: 0 }, // the first photos with faces to confirm, on the People page
  fromPeople: false, // whether going through them was started there, to return there
  queue: null, // the photos to go through in Faces to confirm, in a fixed order, so that answers do not move them
  again: [], // photos where faces are being looked for again, or were a moment ago
  events: [], // groups of photos that are probably of one event, found by the app
  timeline: { events: [], answers: [] }, // the events that people put together
  unplaced: [], // groups of photos without a place, on the Places page
  following: new Map(), // the tasks that were not finished yet, and what this page does after each
  stale: false, // whether a task changed what is shown while the screen could not be drawn again
  trail: [], // the pages to go back to after Find similar photos and Show in all photos, the last one at the end
  loading: '', // 'wait' while a page is being fetched, 'failed' if that did not work
  album: null, // the album being looked at, with its details and comments
  find: '', // what is typed in the search box of the People or Places page
  activity: null, period: '30', withMe: false, // what the page about visits shows: the last days, or '' for all, and whether the owner counts
  size: 1, // how large the thumbnails are, set with the slider
};
const sortedBy = () => (state.q ? state.searchSort : state.sort); // a search starts with the best matches
const isOwner = () => state.user.role === 'owner';
const maySuggest = () => isOwner() || state.user.can_suggest;
const mayComment = () => isOwner() || state.user.can_comment;
const SAVED = 'Saved. The owner still has to approve it.'; // what users change shows for them at once
const seesFamily = () => isOwner() || state.user.can_family; // birth and death dates, relationships and notes
const mayFamily = () => seesFamily() && maySuggest();
const mayMakeAlbums = () => isOwner() || state.user.can_make_albums;
const mayChange = (album) => isOwner() || (album.mine && mayMakeAlbums());
const albumTitle = (album) => (album.by && !album.mine ? `${album.name} (${album.by})` : album.name); // two people can use the same name
const onSettings = () => state.view === 'settings' && !state.q;
const onMessages = () => state.view === 'messages' && !state.q;
const onPeople = () => state.view === 'people' && !state.q;
const onUnnamed = () => state.view === 'unnamed' && !state.q;
const onDeleted = () => state.view === 'deleted' && !state.q;
const onPlaces = () => state.view === 'places' && !state.q;
const onEvents = () => state.view === 'events' && !state.q;
const onTimeline = () => state.view === 'timeline' && !state.q;
const onMoment = () => state.view === 'moment' && !state.q; // one event of the timeline
const theMoment = () => onMoment() && state.timeline.events.find((e) => e.id === +state.value);
const onActivity = () => state.view === 'activity' && !state.q;
const onTree = () => state.view === 'tree' && !state.q;
const onEvent = () => state.view === 'event' && !state.q;
const onSimilar = () => state.view === 'similar' && !state.q;
const onReview = () => state.view === 'review' && !state.q && isOwner();
const onComments = () => state.view === 'comments' && !state.q;
const onAlbum = () => state.view === 'album' && !state.q;
let listRequest = 0, photoRequest = 0;

// Loads the list, keeping as many photos as are shown now. `more` adds a page, `until` keeps going to that photo,
// `all` to the end, and `count` fetches at least that many.
async function loadPhotos({ more, until, all, count } = {}) {
  if (onPeople()) return loadFaces();
  if (onPlaces()) return loadUnplaced();
  if (onEvents()) return loadEvents();
  if (onTimeline()) return loadTimeline();
  if (onTree()) return loadTree();
  if (onActivity()) return loadActivity();
  if (onSettings() || onMessages()) { Object.assign(state, { photos: [], total: 0, loading: '' }); return true; }
  const request = ++listRequest, want = all ? Infinity : more ? state.photos.length + 500 : Math.max(200, count ?? state.photos.length);
  let photos = more ? state.photos : [], total, guessed, before;
  do {
    before = photos.length;
    const query = new URLSearchParams({ view: state.view, value: state.value, q: state.q, sort: sortedBy(), down: state.down, offset: before, limit: until ? 500 : Math.min(500, want - before) });
    const result = await api('GET', '/photos?' + query);
    if (request !== listRequest) return false;
    const known = new Set(photos.map((p) => p.id));
    photos = photos.concat(result.photos.filter((p) => !known.has(p.id)));
    ({ total, guessed } = result);
  } while (photos.length > before && photos.length < total && (until ? !photos.some((p) => p.id === until) : photos.length < want));
  const [reviews, personReviews, importReviews, eventReviews] = onReview() ? await Promise.all([api('GET', '/review/albums'), api('GET', '/review/people'), api('GET', '/review/imports'), api('GET', '/review/events')]) : [[], [], [], []];
  const timeline = onMoment() ? await api('GET', '/timeline') : state.timeline;
  // The changes in the import that the owner is looking through one by one.
  const importChanges = importReviews.some((one) => one.id === state.openImport) ? await api('GET', `/review/people?import_id=${state.openImport}`) : [];
  if (request !== listRequest) return false;
  Object.assign(state, { photos, total, guessed, reviews, personReviews, importReviews, eventReviews, timeline, importChanges, loading: '' });
  return true;
}

async function loadFaces(more) {
  const request = ++listRequest, limit = Math.min(500, Math.max(60, state.faces.length + (more ? 60 : 0)));
  const [result, waiting] = await Promise.all([api('GET', `/faces?limit=${limit}`), maySuggest() ? api('GET', '/photos?view=unnamed&limit=12') : { photos: [], total: 0 }]);
  if (request !== listRequest) return false;
  Object.assign(state, { waiting, faces: result.faces, facesTotal: result.total, photos: [], total: 0, loading: '' });
  return true;
}

async function loadUnplaced() {
  const request = ++listRequest, unplaced = maySuggest() ? await api('GET', '/places/missing') : [];
  if (request !== listRequest) return false;
  Object.assign(state, { unplaced, photos: [], total: 0, loading: '' });
  return true;
}

async function loadEvents() {
  const request = ++listRequest, events = await api('GET', '/events');
  if (request !== listRequest) return false;
  Object.assign(state, { events, photos: [], total: 0, loading: '' });
  return true;
}

async function loadTimeline() {
  const request = ++listRequest, timeline = await api('GET', '/timeline');
  if (request !== listRequest) return false;
  Object.assign(state, { timeline, photos: [], total: 0, loading: '' });
  return true;
}

async function loadTree() {
  const request = ++listRequest, tree = await api('GET', '/family-tree');
  if (request !== listRequest) return false;
  Object.assign(state, { tree, photos: [], total: 0, loading: '' });
  return true;
}

// Returns false if another photo was asked for meanwhile, which is then the one to show.
async function loadPhoto(id) {
  const request = ++photoRequest;
  state.wanted = id ?? null;
  const [photo, face, album] = await Promise.all([id ? detailsOf(id) : null,
    state.view === 'face' ? api('GET', '/faces/' + state.value).catch(() => null) : null,
    !onAlbum() ? null : id && state.album?.id === +state.value ? state.album : api('GET', '/albums/' + state.value).catch(() => null)]);
  if (request !== photoRequest) return false;
  Object.assign(state, { face, photo, album, wanted: null, edit: null });
  noteLook(photo?.id ?? null);
  return true;
}

// Loads everything again after a change, moving to the next photo if the chosen one left the list.
async function refresh() {
  const before = state.photos.map((p) => p.id);
  [state.library] = await Promise.all([api('GET', '/library'), loadPhotos()]);
  const id = state.wanted ?? state.photo?.id; // also one that was clicked just now
  if (state.selecting) { // photos that left the list are not selected any more, and with none left there is nothing to select
    const shown = new Set(state.photos.map((p) => p.id)), had = state.selected.size;
    state.selected = new Set([...state.selected].filter((x) => shown.has(x)));
    if (!state.photos.length || (had && !state.selected.size)) stopSelecting();
  }
  let next = id;
  if (id && !(onUnnamed() && state.big) && !state.photos.some((p) => p.id === id)) { // going through faces, Next moves on
    const now = new Set(state.photos.map((p) => p.id)), at = before.indexOf(id);
    next = [...before.slice(at + 1), ...before.slice(0, at).reverse()].find((x) => now.has(x));
  }
  await loadPhoto(next);
  if (!state.photo) state.big = false;
  render();
}

const logo = () => $('#logo').content.cloneNode(true);
const clearSearch = () => { if ($('#search')) $('#search').value = ''; };

// The way back is kept only by what adds to it, so that it is gone once another page was chosen.
async function go(view, value = '', trail = []) {
  Object.assign(state, { trail, view, value: String(value), q: '', find: '', big: false, selecting: false, photos: [], photo: null, face: null, queue: null });
  state.selected.clear();
  clearSearch();
  $('.left')?.classList.remove('open');
  await reload();
}

const inAllPhotos = () => state.view === 'all' && !state.q;
const showChosen = () => document.querySelector('.tile [aria-pressed=true]')?.scrollIntoView({ block: 'center' });

// Opens All photos at this photo, to see what is around it.
async function showInAll(id) {
  Object.assign(state, { trail: [...state.trail, here()], view: 'all', value: '', q: '', big: false, selecting: false, photos: [] });
  state.selected.clear();
  clearSearch();
  await reload({ until: id, photo: id, after: () => { $('.right').classList.remove('open'); showChosen(); } });
}

// The page as it is now, to go back to: what it shows, how many photos were loaded, what is chosen, and where it was scrolled to.
function here() {
  const { view, value, q, sort, down, searchSort, find, queue, fromPeople, selecting, anchor, big } = state, held = !big && inView();
  return { title: title(), page: { view, value, q, sort, down, searchSort, find, queue, fromPeople, selecting, anchor }, selected: [...state.selected], count: state.photos.length,
    photo: state.wanted ?? state.photo?.id, big, top: $('main').scrollTop, faces: $('#to-name')?.getBoundingClientRect().top, held: held ? { id: held.dataset.id, top: held.getBoundingClientRect().top } : null };
}

async function goBack() {
  const { page, selected, count, photo, big, top, faces, held } = state.trail.at(-1);
  Object.assign(state, page, { trail: state.trail.slice(0, -1), selected: new Set(selected), big: false, photos: [], photo: null, face: null });
  if ($('#search')) $('#search').value = state.q;
  $('.right').classList.remove('open');
  await reload({ count, photo, big, after: () => {
    $('main').scrollTop = top;
    const tile = held && document.querySelector(`.tile[data-id="${held.id}"]`); // more exact, if photos before it came or went
    if (tile) $('main').scrollTop += tile.getBoundingClientRect().top - held.top;
    if ($('#nothing')) sift(); // what is filtered out takes no room
    if (top && faces !== undefined && $('#to-name')) $('main').scrollTop += $('#to-name').getBoundingClientRect().top - faces; // someone new can add a row above the faces
  } });
}

const backButton = () => !state.q && state.trail.length > 0 && button(`← Back to ${state.trail.at(-1).title}`, goBack, 'link back');

// Fetches the page that was chosen. The left pane shows the choice at once, and if it takes a moment, the page says so.
// `until` and `count` are for loadPhotos, `photo` is the one to open, enlarged if `big`, and `after` runs once it is all shown.
let reloads = 0;
async function reload(goal = {}) {
  const { until, count, photo = state.photo?.id, big, after } = goal, one = ++reloads, shell = $('.app');
  state.loading = 'wait';
  state.retry = () => reload(goal);
  if (shell) renderNav();
  const slow = setTimeout(() => { if (shell && one === reloads && state.loading) render(); }, 150);
  try {
    if (!await loadPhotos({ until, count })) return;
    clearTimeout(slow);
    if (!until || until !== state.photo?.id) await loadPhoto(until || big || state.photos.some((p) => p.id === photo) ? photo : null);
    if (one !== reloads) return;
    if (big && state.photo) state.big = true;
    if (state.selecting) state.selected = new Set([...state.selected].filter((id) => state.photos.some((p) => p.id === id)));
    render();
    $('main').scrollTop = 0;
    after?.();
    maybeMore();
  } catch (error) {
    toast(error);
    if (one !== reloads || !state.user) return;
    state.loading = 'failed';
    render();
  } finally { clearTimeout(slow); }
}

async function open(id) {
  if (!await loadPhoto(id)) return;
  if ($('.app')) { renderMain(); renderDetails(); } else render(); // the lists stay as they are
  $('.right').scrollTop = 0;
}

// ---- signing in -----------------------------------------------------------

function signIn(setup) {
  const username = h('input.field', { id: 'username', autocomplete: 'username', autocapitalize: 'none', required: true, maxLength: 100 });
  const { input: password, node: passwordNode } = passwordBox(setup ? 'Password, at least 8 characters' : 'Password', { id: 'password', autocomplete: setup ? 'new-password' : 'current-password', minLength: setup ? 8 : 1 });
  const error = h('p.error', { role: 'alert' });
  const submit = async (event) => {
    event.preventDefault();
    error.textContent = '';
    try {
      const answer = await api('POST', setup ? '/setup' : '/login', { username: username.value, password: password.value });
      if (answer?.choose_password) choosePassword(username.value, password.value); else await boot();
    } catch (e) { error.replaceChildren(...errorText(e)); }
  };
  $('#root').replaceChildren(h('.signin', {}, h('form.stack', { onsubmit: submit }, h('h1', {}, logo()),
    h('p.muted', {}, setup ? 'Create the owner account. The owner approves every change and decides who sees what.' : 'Sign in to see the family photos.'),
    labelled('Username', username), passwordNode, error,
    h('button.button.primary', { type: 'submit' }, setup ? 'Create owner account' : 'Sign in'), !setup && button('Forgot password?', forgotPassword, 'link', { style: 'align-self: flex-start' }))));
  username.focus();
}

// The owner asked for a new password, so this comes between signing in and the photos.
function choosePassword(username, password) {
  const { input, node } = passwordBox('New password, at least 8 characters', { id: 'chosen', autocomplete: 'new-password', minLength: 8 });
  signedOutPage('Choose a new password', async () => { await api('POST', '/login', { username, password, new: input.value }); await boot(); toast('Your new password is saved.'); }, 'Save and sign in',
    h('p', {}, 'The owner asks you to choose a new password for the username ', h('strong.login', {}, username), '. Nobody else can see it, and you use it from now on.'), h('input', { type: 'text', autocomplete: 'username', value: username, hidden: true }), node);
  input.focus();
}

// A page like the one for signing in, with one form.
function signedOutPage(heading, action, label, ...content) {
  const error = h('p.error', { role: 'alert' }), submit = h('button.button.primary', { type: 'submit' }, label);
  $('#root').replaceChildren(h('.signin', {}, h('form.stack', { onsubmit: async (event) => {
    event.preventDefault();
    error.textContent = '';
    submit.disabled = true;
    try { await action(); } catch (e) { error.textContent = e.message; }
    submit.disabled = false;
  } }, h('h1', {}, heading), content, error, submit, button('Back to sign in', () => boot(), 'link', { style: 'align-self: flex-start' }))));
}

function forgotPassword() {
  const name = h('input.field', { id: 'forgotten', autocomplete: 'username', autocapitalize: 'none', required: true, maxLength: 254 });
  signedOutPage('Forgot password', async () => {
    await api('POST', '/forgot', { name: name.value });
    $('.signin form').replaceChildren(h('h1', {}, 'Request received'), h('p', { role: 'status' }, 'If an account has exactly that username or email address, a link to set a new password was sent to its email address, or the owner was asked to send you one.'),
      h('p.muted', {}, 'Nothing after a few minutes? Check the spelling and your spam folder, or ask the owner.'), button('Back to sign in', () => boot(), 'button.primary'));
  }, 'Send request', h('p.muted', {}, 'Enter your username or email address exactly as it is in your account.'), labelled('Username or email address', name));
  name.focus();
}

// Someone opened a link to set a new password.
async function resetPassword(token) {
  history.replaceState(null, '', location.pathname); // so that it does not stay in the address bar
  if ($('#dialog').open) $('#dialog').close();
  state.user = null;
  try {
    const { username } = await api('POST', '/reset/look', { token });
    const { input, node } = passwordBox('New password, at least 8 characters', { id: 'reset', autocomplete: 'new-password', minLength: 8 });
    signedOutPage('Set a new password', async () => { await api('POST', '/reset', { token, password: input.value }); await boot(); toast('Your new password is saved.'); }, 'Save and sign in',
      h('p', {}, 'For the username ', h('strong.login', {}, username)), h('input', { type: 'text', autocomplete: 'username', value: username, hidden: true }), node);
    input.focus();
  } catch (error) {
    $('#root').replaceChildren(h('.signin', {}, h('form.stack', {}, h('h1', {}, 'Set a new password'), h('p.error', { role: 'alert' }, error.message), button('Forgot password', forgotPassword, 'button.primary'), button('Back to sign in', () => boot(), 'link', { style: 'align-self: flex-start' }))));
  }
}

const resetToken = () => location.hash.match(/^#reset=([\w-]+)$/)?.[1];
addEventListener('hashchange', () => resetToken() && resetPassword(resetToken()));

async function boot() {
  // Both at once, since every question takes a while from far away. Without a sign-in there is no library.
  const [{ setup, user }, library] = await Promise.all([api('GET', '/me'), api('GET', '/library').catch(() => null)]);
  if (user && user.id !== draftsOf) { drafts.clear(); draftsOf = user.id; } // someone else must not see what was being written
  state.user = user;
  $('#toast').replaceChildren();
  if ($('#dialog').open) $('#dialog').close();
  if (!user) return signIn(setup);
  state.library = library ?? await api('GET', '/library');
  state.photo = state.before = null;
  state.alerts = countAlerts();
  checkAlerts().catch(() => {});
  const first = !state.user.all_photos && state.library.albums.find((a) => !a.mine);
  if (isOwner()) await go(state.library.review ? 'review' : 'all');
  else await go(first ? 'album' : 'all', first?.id);
  watchScan();
}

// ---- layout ---------------------------------------------------------------

const TITLES = () => ({ review: isOwner() ? 'Changes to review' : 'Waiting for approval', all: 'All photos', videos: 'Videos', undated: 'Undated', unnamed: 'Faces to confirm', deleted: 'Recently deleted', people: 'People', places: 'Places', placeless: 'Photos without a place', timeline: 'Events', events: 'Possible events', moment: theMoment()?.name ?? 'Event', tree: 'Family tree', event: 'Same event?', similar: 'Similar photos', comments: 'Comments', settings: 'Settings', messages: 'Messages', face: state.face?.name ?? 'Who is this?' });

function title() {
  if (state.q) return `Results for "${state.q}"`;
  if (state.view === 'album') return state.library.albums.find((a) => a.id === +state.value)?.name ?? 'Album';
  if (state.view === 'place') return state.value;
  if (state.view === 'unplaced') return groupName(state.value);
  if (state.view === 'person') return state.library.people.find((p) => p.id === +state.value)?.name ?? 'Person';
  if (state.view === 'decade') return state.value + 's';
  if (state.view === 'activity') return (state.value && state.activity?.people.find((p) => p.id === +state.value)?.name) || 'User activity';
  return state.view === 'year' ? state.value : TITLES()[state.view];
}

function render() {
  if (!$('.app')) buildShell();
  $('.app').classList.toggle('wide', onSettings() || onMessages() || onActivity());
  $('.app').classList.toggle('below', state.user.layout === 'below');
  renderNav();
  renderMain();
  renderDetails();
}

function buildShell() {
  let timer;
  const search = h('input.field', { id: 'search', type: 'search', placeholder: 'Search people, places or things, like pool', 'aria-label': 'Search photos', oninput: () => {
    clearTimeout(timer);
    timer = setTimeout(() => { Object.assign(state, { q: search.value.trim(), big: false, photos: [], photo: null }); reload(); }, 250);
  } });
  $('#root').replaceChildren(h('.app', {},
    h('header', {}, h('.brand', {}, button(sidePanelIcon(), () => $('.left').classList.add('open'), 'button.phone.browse', { title: 'Browse', 'aria-label': 'Browse' }), h('h1', {}, logo())), h('.search', {}, search),
      h('div', { id: 'account' })),
    h('.left', {}, h('nav.pane.lists', { 'aria-label': 'Library' }), isOwner() && h('section', { id: 'tasks', 'aria-label': 'What PhotoCollab is doing' })), h('main.pane', { onscroll: maybeMore, onclick: letGo }), h('aside.pane.right', { 'aria-label': 'Photo details' }), sizeSlider(), divider()));
  drawAccount();
}

// ---- videos ----------------------------------------------------------------

const VIDEOS = { mp4: 'mp4', m4v: 'mp4', mkv: 'x-matroska' };
const isVideo = (photo) => photo.seconds !== null && photo.seconds !== undefined;
const kindOf = (photo) => (isVideo(photo) ? 'video' : 'photo');
const lengthText = (seconds) => { // such as 0:07 or 1:02:30
  const all = Math.max(1, Math.round(seconds)), parts = [Math.floor(all / 3600), Math.floor(all / 60) % 60, all % 60].slice(all < 3600 ? 1 : 0);
  return parts.map((part, at) => (at ? String(part).padStart(2, '0') : part)).join(':');
};
const videoMark = (photo) => isVideo(photo) && h('span.length', { 'aria-hidden': 'true' }, photo.seconds ? `▶ ${lengthText(photo.seconds)}` : '▶');

// The video that is open. It stays the same one when the page is drawn again, so that it plays on while a date or a
// comment is saved.
let player = null;
const elsewhere = (photo) => [h('a.link', { href: `/api/photos/${photo.id}/file`, download: photo.name }, 'Download it'), ' to watch it on your computer'];
function videoStage(photo) {
  if (player?.id !== photo.id || player.failed) {
    closePlayer();
    if (photo.playing && photo.playing !== 'ready') return waitToPlay(photo);
    const video = h('video', { controls: true, playsInline: true, preload: 'metadata', poster: copyOf(photo, 'large'), 'aria-label': photo.description || photo.name, style: `--ratio: ${photo.width / photo.height}` });
    const stage = h('.stage.video', {}, video), mine = player = { id: photo.id, video, stage, failed: false };
    const load = (at = 0, play = false) => {
      video.src = `/api/photos/${photo.id}/video?v=${Date.now()}`;
      if (at) video.addEventListener('loadedmetadata', () => { video.currentTime = at; if (play) video.play().catch(() => {}); }, { once: true });
    };
    const fail = () => {
      mine.failed = true;
      video.pause();
      stage.replaceChildren(h('.stack.unshown', { role: 'alert' }, h('p', {}, 'This browser could not play this video. It may be recorded in a way that only some browsers know, such as HEVC.'),
        h('p', {}, elsewhere(photo), ', or try another browser.')));
    };
    let at = 0, playing = false, again = 0;
    for (const event of ['timeupdate', 'seeking', 'play', 'pause']) video.addEventListener(event, () => { if (!video.error) { at = video.currentTime; playing = !video.paused; } });
    // Writing a new date or place into the file moves everything in it, and then the browser has to open it again.
    video.addEventListener('error', () => {
      if (player !== mine || !video.getAttribute('src')) return;
      if (!at || performance.now() - again < 3000) return fail();
      again = performance.now();
      load(at, playing);
    });
    video.addEventListener('loadedmetadata', () => { if (!video.videoWidth) fail(); else preload(photo, stage); }); // only the sound can be played
    load();
  }
  return player.stage;
}

// Browsers cannot play some videos, such as MKV files, until PhotoCollab has made a copy that they can.
function waitToPlay(photo) {
  const failed = photo.playing === 'failed';
  const mine = player = { id: photo.id, failed, stage: h('.stage.video', {}, h('.stack.unshown', { role: failed ? 'alert' : 'status' },
    h('p', {}, failed ? 'PhotoCollab could not make this video ready to play.' : 'This video is being made ready to play. It starts to show here by itself, which can take some minutes for a long one.'), !failed && h('progress', { 'aria-hidden': 'true' }),
    h('p', {}, elsewhere(photo), failed ? '.' : ' if you do not want to wait.'))) };
  const look = async () => {
    if (player !== mine) return;
    const now = await api('GET', `/photos/${photo.id}/video/state`).catch(() => null); // the next time may work again
    if (player !== mine) return;
    if (!now || now.playing === 'waiting') { setTimeout(look, 3000); return; }
    if (state.photo?.id === photo.id) state.photo.playing = now.playing;
    photo.playing = now.playing;
    closePlayer();
    renderMain();
  };
  if (!failed) look();
  return mine.stage;
}

// Stops the video and fetching more of it.
function closePlayer() {
  const video = player?.video;
  player = null;
  if (!video) return;
  video.pause();
  video.removeAttribute('src');
  video.load();
}

// Opens a video and plays it.
const playVideo = (id) => attempt(async () => { await showBig(id); if (player?.id === id) player.video?.play().catch(() => {}); });

// ---- dragging a photo to the computer --------------------------------------

// Dragging a picture out of the page saves the photo's own file, not the small copy that is shown. Some browsers have to
// load that file first, which is a lot for the internet connection, so other users have Download Full Quality for it.
const asFile = (photo) => (isVideo(photo) && !fetchesOnDrop ? { draggable: false } : isOwner() && !onDeleted() && !photo.deleted && { 'data-file': `/api/photos/${photo.id}/file/${encodeURIComponent(photo.name)}`, 'data-filename': photo.name });

// Chrome and browsers made from it fetch the file when it is dropped. Safari and Firefox can only save the picture that
// is shown, so there the file takes the place of the small copy while the pointer rests on it.
const fetchesOnDrop = /Chrome\//.test(navigator.userAgent);
let resting = null; // the picture under the pointer, where the file has to be loaded first

function rest(image) {
  const { src } = image, { width, height } = image.style, full = new Image(), url = `${image.dataset.file}?v=${Date.now()}`;
  const timer = setTimeout(() => { full.src = url; }, 400); // not for every photo the pointer passes, since these files are large
  resting = { image, state: 'loading', leave: () => {
    clearTimeout(timer);
    full.onload = full.onerror = null;
    if (resting.state === 'loading') full.src = ''; // stops it
    if (image.getAttribute('src') === url) { image.src = src; Object.assign(image.style, { width, height }); }
    resting = null;
  } };
  const mine = resting;
  full.onerror = () => { mine.state = 'failed'; };
  full.onload = () => {
    const box = getComputedStyle(image);
    Object.assign(image.style, { width: box.width, height: box.height }); // the file has more pixels, and must not look larger
    image.onload = () => { image.onload = null; mine.state = 'ready'; };
    image.src = url;
  };
}

if (!fetchesOnDrop) {
  document.addEventListener('pointerover', (event) => {
    if (event.pointerType !== 'mouse' || event.target === resting?.image) return;
    resting?.leave();
    if (event.target.matches?.('img[data-file]')) rest(event.target);
  });
  document.documentElement.addEventListener('pointerleave', () => resting?.leave());
}

document.addEventListener('dragstart', (event) => {
  const image = event.target;
  if (!image.matches?.('img[data-file]')) return;
  if (fetchesOnDrop) {
    const url = new URL(image.dataset.file, location.href).href, name = image.dataset.filename.replaceAll(':', '-'), kind = name.split('.').at(-1).toLowerCase();
    event.dataTransfer.items.clear(); // the small copy, which clearData leaves
    event.dataTransfer.setData('DownloadURL', `${VIDEOS[kind] ? `video/${VIDEOS[kind]}` : `image/${{ jpg: 'jpeg', tif: 'tiff' }[kind] || kind}`}:${name}:${url}`);
    event.dataTransfer.setData('text/uri-list', url);
    event.dataTransfer.effectAllowed = 'copy';
  } else if (resting?.image !== image || resting.state !== 'ready') { // better than saving the small copy
    event.preventDefault();
    toast(resting?.image === image && resting.state === 'failed' ? 'This browser cannot drag this photo. Use Download Full Quality in its details.' : 'The full photo is still loading. Try again in a moment.');
  }
});

// ---- the size of the thumbnails -------------------------------------------

const SIZES = { min: .6, max: 2, step: .05 };
// The usual thumbnail gets blurry when it is shown larger, on screens with small pixels.
const slow = () => { const line = navigator.connection; return Boolean(line && (line.saveData || /[23]g$/.test(line.effectiveType))); }; // only some browsers say
const pictureOf = (id) => `/api/photos/${id}/image${state.size > 1 && state.size * devicePixelRatio > 2.2 && !slow() ? '?size=medium' : ''}`;

// Remembered in this browser, since it depends on the screen.
function sizeSlider() {
  const saved = parseFloat(localStorage.getItem('thumbnail size'));
  const apply = (size) => { state.size = size; $('#root').style.setProperty('--size', size); };
  apply(saved >= SIZES.min && saved <= SIZES.max ? saved : 1);
  let held; // what stays in place while everything around it changes size
  const slider = h('input', { type: 'range', ...SIZES, value: state.size, title: 'Thumbnail size', 'aria-label': 'Thumbnail size', oninput: () => {
    held = held?.isConnected ? held : inView();
    const top = held?.getBoundingClientRect().top, before = pictureOf(0);
    apply(+slider.value);
    if (held) $('main').scrollTop += held.getBoundingClientRect().top - top;
    if (pictureOf(0) !== before) for (const image of document.querySelectorAll('main img[data-photo]')) image.src = pictureOf(image.dataset.photo);
  }, onchange: () => { held = null; localStorage.setItem('thumbnail size', state.size); maybeMore(); } });
  return h('.sizer', {}, h('span.small-photo', { 'aria-hidden': 'true' }), slider, h('span.large-photo', { 'aria-hidden': 'true' }));
}

// ---- selecting text --------------------------------------------------------

// Dragging the mouse selects text only in the part of the page where the drag started, and only if it started on text or
// in a field. Otherwise a drag from an empty spot in the details would highlight nearly the whole page. This stays until
// the next press, because a selection that reaches into another part would be highlighted there as soon as it may be.
document.addEventListener('pointerdown', (event) => {
  if (event.pointerType !== 'mouse' || event.button !== 0) return; // a right click may be meant for copying the selection
  const { target } = event, onText = [...target.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.data.trim());
  const starts = onText || target.closest('input, textarea, select, img');
  for (const part of document.querySelectorAll('header, .left, main, .right, dialog')) part.classList.toggle('unselectable', !starts || !part.contains(target));
  if (!starts && !event.shiftKey) getSelection().removeAllRanges(); // which the browser does not do where nothing can be selected
}, true);

// ---- the size of the details ----------------------------------------------

// The line between the photos and the details. Dragging it makes the details wider, or higher if they are below the
// photos, and a double click fits them to the photo. Remembered in this browser, separately for each layout.
function divider() {
  const isBelow = () => $('.app').classList.contains('below');
  const names = () => (isBelow() ? ['--pane-height', 'details height'] : ['--pane-width', 'details width']);
  const now = () => { const box = $('.right').getBoundingClientRect(); return Math.round(isBelow() ? box.height : box.width); };
  const apply = (size) => { // without a size, the usual one
    const held = inView(), top = held?.getBoundingClientRect().top;
    if (size) $('#root').style.setProperty(names()[0], size + 'px'); else $('#root').style.removeProperty(names()[0]);
    if (held && !isBelow()) $('main').scrollTop += held.getBoundingClientRect().top - top;
  };
  const save = (size) => { // what it became, since the style sheet keeps it between limits
    apply(size);
    if (size) localStorage.setItem(names()[1], now()); else localStorage.removeItem(names()[1]);
    maybeMore();
  };
  const fit = () => {
    if (!state.photo) return save();
    const pane = $('.right'), before = $('#root').style.getPropertyValue('--pane-height');
    let size;
    if (isBelow()) {
      $('#root').style.setProperty('--pane-height', '0px'); // the least, so that what does not fit can be measured
      size = Math.min(pane.scrollHeight + 1, innerHeight * .6);
      $('#root').style.setProperty('--pane-height', before);
    } else {
      pane.classList.add('fitting');
      size = Math.min(Math.max(pane.getBoundingClientRect().width, 320), innerWidth * .4);
      pane.classList.remove('fitting');
    }
    save(Math.ceil(size));
  };
  for (const [name, key] of [['--pane-width', 'details width'], ['--pane-height', 'details height']]) {
    const saved = parseFloat(localStorage.getItem(key));
    if (saved > 0) $('#root').style.setProperty(name, saved + 'px');
  }
  let from = null; // where a drag started, and whether it moved
  const at = (event) => (isBelow() ? event.clientY : event.clientX);
  const line = h('.divider', { role: 'separator', tabIndex: 0, title: 'Drag to resize, double-click to fit', 'aria-label': 'Size of the photo details',
    onpointerdown: (event) => { if (event.button === 0) { from = { at: at(event), size: now(), moved: false }; line.setPointerCapture(event.pointerId); } },
    onmousedown: (event) => { if (event.button === 0) { event.preventDefault(); line.focus({ preventScroll: true }); } }, // or Safari selects text while dragging
    onpointermove: (event) => {
      if (!from || (!from.moved && Math.abs(at(event) - from.at) < 3)) return;
      from.moved = true;
      apply(Math.max(1, from.size + from.at - at(event)));
    },
    onlostpointercapture: () => { const moved = from?.moved; from = null; if (moved) save(now()); },
    ondblclick: fit,
    onkeydown: (event) => {
      const by = { [isBelow() ? 'ArrowUp' : 'ArrowLeft']: 20, [isBelow() ? 'ArrowDown' : 'ArrowRight']: -20 }[event.key];
      if (!by && event.key !== 'Enter') return;
      event.preventDefault();
      if (by) save(now() + by); else fit();
    } });
  return line;
}

// The chosen photo if it can be seen, and otherwise the first one that can.
function inView() {
  const { top, bottom } = $('main').getBoundingClientRect(), seen = (node) => { const box = node.getBoundingClientRect(); return box.height > 0 && box.top < bottom && box.bottom > top; };
  const chosen = !state.selecting && document.querySelector('.tile [aria-pressed=true]')?.parentNode;
  return chosen && seen(chosen) ? chosen : [...document.querySelectorAll('main :is(.tile, .faces > *, .places > *, .events > *, .tree-person)')].find(seen);
}

// Which lists in the left pane are open is remembered in this browser.
const isOpen = (list, start) => (localStorage.getItem('open ' + list) ?? start) === 'yes';

function renderNav() {
  const lib = state.library, nav = $('.lists'), top = nav.scrollTop;
  const item = (text, count, view, value = '', hot, face, fresh) => h('button.nav', { type: 'button', 'aria-current': String(!state.q && state.view === view && state.value === String(value)), onclick: () => go(view, value) },
    face && faceImage(face), h('span.name', {}, text), fresh > 0 && h('span.count.hot', {}, `${fresh.toLocaleString()} new`), h('span.count' + (hot && count ? '.hot' : ''), {}, count.toLocaleString()));
  const section = (heading, items, extra) => (items.length || extra) && h('section', {}, h('.heading', {}, heading, extra), items);
  const page = (text, count, view, inside) => { const node = item(text, count, view); if (!state.q && inside.includes(state.view)) node.setAttribute('aria-current', 'true'); return node; };
  // A list that opens and closes. Closed, it still shows the entry being looked at. With an `entry` of its own, only the arrow opens it.
  const fold = (text, items, { start = 'no', entry } = {}) => {
    const open = isOpen(text, start), id = 'list-' + text.toLowerCase(), current = (node) => node.getAttribute('aria-current') === 'true';
    const opener = h(`button.${entry ? 'arrow' : 'heading'}.fold`, { type: 'button', 'aria-label': entry ? `Years in the ${text}` : null, 'aria-expanded': String(open), 'aria-controls': id, onclick: () => { localStorage.setItem('open ' + text, open ? 'no' : 'yes'); renderNav(); $(`[aria-controls="${id}"]`).focus(); } },
      h('span.name', {}, entry ? '' : text));
    return [entry ? h('.entry', {}, opener, entry) : opener, h('div', { id }, open ? items : items.flatMap((node) => [node, ...node.querySelectorAll('.nav')]).filter(current))];
  };
  const decades = new Map();
  for (const y of lib.years) { const first = Math.floor(y.year / 10) * 10; decades.set(first, [...(decades.get(first) || []), y]); }
  nav.replaceChildren(button('Close', () => $('.left').classList.remove('open'), 'button.phone'),
    h('section', {}, item(TITLES().review, lib.review, 'review', '', true), item('All photos', lib.all, 'all'), item('Videos', lib.videos, 'videos'), item('Undated', lib.undated, 'undated'), (lib.comments > 0 || lib.new > 0 || state.view === 'comments') && item('Comments', lib.comments, 'comments', '', false, null, lib.new), isOwner() && (lib.deleted > 0 || state.view === 'deleted') && item(TITLES().deleted, lib.deleted, 'deleted'), lib.resets > 0 && h('button.nav', { type: 'button', onclick: () => openSettings('users') }, h('span.name', {}, 'Forgot their password'), h('span.count.hot', {}, lib.resets.toLocaleString()))),
    h('section', {}, page('People', lib.people.length, 'people', ['people', 'person', 'face', 'unnamed']), seesFamily() && page('Family tree', lib.family, 'tree', ['tree']), page('Places', lib.places.length, 'places', ['places', 'place', 'unplaced', 'placeless']), (lib.timeline > 0 || maySuggest() || state.view === 'timeline') && page('Events', lib.timeline, 'timeline', ['timeline', 'moment', 'events', 'event'])),
    section('Albums', lib.albums.map((a) => item(albumTitle(a), a.count, 'album', a.id, false, null, a.new)), mayMakeAlbums() && button('New album', () => newAlbum(), 'link')) || '',
    lib.years.length ? h('section', {}, fold('Years', [...decades].map(([first, years]) => h('.decade', {},
      fold(first + 's', years.map((y) => item(String(y.year), y.count, 'year', y.year)), { entry: item(first + 's', years.reduce((sum, y) => sum + y.count, 0), 'decade', first) }))), { start: 'yes' })) : '');
  nav.scrollTop = top;
  renderTasks();
}

function sharedWith(album) {
  const names = (album?.users || []).map((id) => state.names?.[id]).filter(Boolean);
  const shared = names.length ? 'shared with ' + new Intl.ListFormat('en').format(names) : album?.users.length ? 'shared' : album.by ? 'not shared with others' : 'not shared as an album';
  return album.by ? `made by ${album.by}, ${shared}` : shared;
}

function renderMain() {
  if (state.selecting || $('.right .together')) renderDetails(); // it shows what can be done with the selected photos
  const main = $('main'), top = main.scrollTop, album = !state.q && state.view === 'album' && state.library.albums.find((a) => a.id === +state.value);
  if (state.loading) {
    return main.replaceChildren(h('.titlebar', {}, h('div', {}, backButton(), h('h2', {}, title()))), h('.empty', { role: 'status' }, state.loading === 'wait'
      ? h('.stack.waiting', {}, h('strong', {}, 'Loading...'), h('progress', { 'aria-hidden': 'true' })) : h('.stack.waiting', {}, h('strong', {}, 'This page could not be loaded'), button('Try again', () => state.retry()))));
  }
  if (!state.big || !state.photo || !isVideo(state.photo)) closePlayer();
  if (state.big && state.photo) return main.replaceChildren(bigView());
  if (onSettings()) return main.replaceChildren(settingsView());
  if (onMessages()) { if ($('.messages')?.dataset.chat !== state.value) main.replaceChildren(messagesView()); return; } // it keeps itself up to date
  if (onActivity()) { main.replaceChildren(activityView()); main.scrollTop = top; return; }
  if (onEvents()) { main.replaceChildren(eventsView()); main.scrollTop = top; return; }
  if (onTimeline()) { main.replaceChildren(timelineView()); main.scrollTop = top; return; }
  if (onTree()) { main.replaceChildren(treeView()); main.scrollTop = top; return; }
  if (onPeople() || onPlaces()) {
    const typing = document.activeElement?.id === 'find';
    main.replaceChildren(onPeople() ? peopleView() : placesView());
    if (typing) $('#find').focus();
    main.scrollTop = top;
    return;
  }
  const count = [onReview() && state.reviews.length > 0 && plural(state.reviews.length, 'album'), onReview() && state.personReviews.length > 0 && plural(state.personReviews.length, 'change to family details', 'changes to family details'), onReview() && state.importReviews.length > 0 && plural(state.importReviews.length, 'family tree'), onReview() && state.eventReviews.length > 0 && plural(state.eventReviews.length, 'event'), plural(onSimilar() ? Math.max(0, state.total - 1) : state.total, state.view === 'videos' && !state.q ? 'video' : 'photo')].filter(Boolean).join(', '), shown = !state.q && state.view === 'person' && state.library.people.find((p) => p.id === +state.value), moment = theMoment(), life = shown && [shown.born && `born ${shown.born_label}`, shown.died && `died ${shown.died_label}`].filter(Boolean).join(', ');
  const sort = h('select.field', { id: 'sort', onchange: (e) => { state[state.q ? 'searchSort' : 'sort'] = e.target.value; reload(); } }, [...(state.q ? [['match', 'Best match']] : []), ['taken', 'Date taken'], ['added', 'Date added'], ['modified', 'Date modified'], ['name', 'Filename']].map(([value, text]) => h('option', { value, selected: value === sortedBy() }, text)));
  arrange(main, [
    h('.titlebar', {}, h('div', {}, backButton(), shown && mayFamily() ? h('.name-line', {}, h('h2', {}, title()), button('Edit', () => personDialog(shown), 'link', { 'aria-label': `Edit ${shown.name}` })) : h('h2', {}, title()), h('p.muted', {}, moment ? [moment.label, count, moment.by && `made by ${moment.mine ? 'you' : moment.by}`].filter(Boolean).join(', ') : album && isOwner() ? `${count}, ${sharedWith(album)}` : album?.by ? `${count}, made by ${album.mine ? 'you' : album.by}` : life ? `${count}, ${life}` : !state.q && state.view === 'unplaced' ? `${count} without a place` : count),
      album?.waiting && h('.row.pending', {}, `Waiting for the owner: ${album.waiting}`, button('Undo', () => act(() => api('DELETE', `/albums/${album.id}/changes`), 'Undone.'), 'link')), album?.answer && h('p.small.muted', {}, album.answer),
      moment?.details && h('p.wrap', {}, moment.details), moment && momentWaits(moment),
      onEvent() && h('p.small.muted', {}, 'Tick the photos that belong together, then make an event of them, or set their date or place. Done takes this group off the list, also if it was not one event.'),
      onSimilar() && h('p.small.muted', {}, similarNote()),
      onDeleted() && h('p.small.muted', {}, 'They stay here until you restore them or delete them for good. Restoring brings back their names, dates, comments and albums.'),
      state.q && state.guessed > 0 && h('p.small.muted', {}, `${state.guessed === state.total ? 'These were' : `${state.guessed.toLocaleString()} of these ${state.guessed === 1 ? 'was' : 'were'}`} picked by what the photo seems to show, so some may be wrong.`)),
      moment && maySuggest() && !state.selecting && button('Edit event', () => momentDialog(moment)),
      album && button('Details and comments', showAlbum),
      album && mayChange(album) && button('Album settings', () => albumDialog(album)),
      !state.q && state.view === 'unplaced' && isOwner() && state.total > 0 && !state.selecting && button(state.total === 1 ? 'Set place' : `Set the place of all ${state.total.toLocaleString()}`, placeGroup, 'button.primary'),
      !state.q && state.view === 'place' && isOwner() && state.total > 0 && !state.selecting && button('Edit place', editPlace),
      state.total > 0 && !onUnnamed() && !state.selecting && button('Select', () => { stopSelecting(); state.selecting = true; renderMain(); }),
      onUnnamed() ? unnamedTools() : onEvent() ? eventTools() : onSimilar() ? similarTools() : onComments() ? '' : [!state.q && state.view === 'placeless' && placelessTools(), h('label.row', {}, 'Sort by', sort)],
      !onUnnamed() && !onEvent() && !onSimilar() && !onComments() && sortedBy() !== 'match' && button(sortedBy() === 'name' ? (state.down ? 'Z to A' : 'A to Z') : state.down ? 'Newest first' : 'Oldest first', () => { state.down = !state.down; reload(); })),
    !state.q && state.view === 'face' && state.face && !state.face.name ? h('.whois', {}, faceForm(state.face, { everyone: true })) : null,
    onComments() && state.library.albums.some((a) => a.new > 0) ? h('.row.albums-new', {}, state.library.albums.filter((a) => a.new > 0).map((a) => button(`${albumTitle(a)}: ${plural(a.new, 'new comment')}`, async () => { await go('album', a.id); showAlbum(); }))) : null,
    onReview() && importReviews(), onReview() && personReviews(), onReview() && albumReviews(), onReview() && eventReviews(), state.selecting ? selectionBar() : null, state.photos.length || (onReview() && state.reviews.length + state.personReviews.length + state.importReviews.length + state.eventReviews.length) ? grid() : emptyView()].filter(Boolean));
  main.scrollTop = top;
}

// ---- faces ----------------------------------------------------------------

const faceImage = (id) => h('img.avatar', { src: `/api/faces/${id}/image`, alt: '', loading: 'lazy' });

// The top of the People and Places pages. Typing hides the cards whose data-name does not match.
function finderBar(heading, detail, ...extra) {
  const find = h('input.field', { id: 'find', type: 'search', value: state.find, placeholder: `Find in ${heading.toLowerCase()}`, 'aria-label': `Find in ${heading.toLowerCase()}`, oninput: () => { state.find = find.value; sift(); } });
  return h('.titlebar', {}, h('div', {}, h('h2', {}, heading), h('p.muted', {}, detail)), extra, h('.finder', {}, find));
}

function sift() {
  const plain = (text) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase(), wanted = plain(state.find.trim());
  let shown = 0;
  for (const node of document.querySelectorAll('main [data-name]')) shown += !(node.hidden = !plain(node.dataset.name).includes(wanted));
  $('#nothing').hidden = shown > 0 || !wanted;
}

const sifted = (...parts) => { const page = h('div', {}, ...parts, h('p.muted', { id: 'nothing', role: 'status', hidden: true }, 'Nothing matches.')); queueMicrotask(() => $('#nothing') && sift()); return page; };
const card = (name, count, picture, onclick, more) => h('button', { type: 'button', 'data-name': [name, more].filter(Boolean).join(' '), onclick }, picture, h('strong', {}, name), more && h('span.small', {}, more), h('span.small.muted', {}, plural(count, 'photo')));

function peopleView() {
  const { people, finder } = state.library, { waiting } = state, faces = maySuggest() ? state.library.faces : 0, more = state.faces.length < Math.min(500, state.facesTotal);
  const portrait = (id, name) => (id ? h('img', { src: `/api/faces/${id}/image`, alt: '', loading: 'lazy' }) : h('span.initial', { 'aria-hidden': 'true' }, [...name][0]));
  return sifted(finderBar('People', plural(people.length, 'person', 'people'), faces > 0 && button(`Faces to name (${faces.toLocaleString()})`, () => $('#to-name').scrollIntoView()),
    waiting.total > 0 && button(`Faces to confirm (${waiting.total.toLocaleString()})`, () => $('#to-confirm').scrollIntoView())),
    people.length ? h('.faces', {}, people.map((p) => card(p.name, p.count, portrait(p.face, p.name), () => go('person', p.id))))
      : h('p.muted', {}, maySuggest() ? 'No one is named yet. Name a face, or open a photo and add a person.' : 'No one is named yet.'),
    faces > 0 || (finder?.running && maySuggest()) ? h('section', { id: 'to-name' }, h('h3', {}, 'Faces to name'), h('p.muted', {}, !state.faces.length ? 'Photos are still being looked at.' : isOwner() ? 'Name a face once and it is named in every photo where it is recognized.' : 'Do you know who this is? The owner approves each name.'),
      h('.faces', {}, state.faces.map((f) => { const node = card(f.guess ? `${f.guess}?` : 'Who is this?', f.photos, portrait(f.id), () => go('face', f.id, [here()])); if (!f.guess) { node.dataset.name = ''; return node; } delete node.dataset.name; return h('.asked', { 'data-name': f.guess }, node, yesOrNo(f, true)); })),
      more && button('Show more', () => attempt(async () => { if (await loadFaces(true)) renderMain(); }), 'button', { style: 'margin-top: 18px' })) : '',
    waiting.total > 0 ? h('section', { id: 'to-confirm' }, h('.titlebar', {}, h('div', {}, h('h3', {}, 'Faces to confirm'), h('p.muted', {}, `${plural(waiting.total, 'photo has', 'photos have')} faces without a name. Go through them one photo at a time, those with a suggested name first.`)),
      waiting.total > waiting.photos.length && button(`See all ${waiting.total.toLocaleString()} photos`, () => go('unnamed')), button('Start', () => attempt(() => goThrough(waiting.photos[0].id)), 'button.primary')),
    h('.grid', {}, waiting.photos.map(tile))) : '');
}

// The little map of a place. Its colors are in style.css, so it follows dark and light mode.
const maps = new Map();
const mapFor = (lat, lon) => {
  const key = `${lat},${lon}`;
  if (!maps.has(key)) maps.set(key, api('GET', `/places/map?lat=${lat}&lon=${lon}`).catch((error) => { maps.delete(key); throw error; }));
  return maps.get(key);
};

function drawMap({ width, height, title, land, here, lakes, cities, pin }) {
  const s = (tag, attributes, ...children) => {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    node.append(...children);
    return node;
  };
  return s('svg', { viewBox: `0 0 ${width} ${height}`, 'aria-hidden': 'true' },
    ...land.map((d) => s('path', { d, class: 'land' })), s('path', { d: here, class: 'here' }), s('path', { d: lakes, class: 'lake' }),
    ...cities.flatMap((c) => [s('circle', { cx: c.x, cy: c.y, r: 1.8 }), s('text', { x: c.x + (c.left ? -5 : 5), y: c.y + 3.5, 'text-anchor': c.left ? 'end' : 'start' }, c.name)]),
    s('text', { x: 9, y: 17, class: 'region' }, title),
    s('g', { class: 'pin', transform: `translate(${pin.x} ${pin.y})` }, s('path', { d: 'M0 0C-3-6-8-9-8-14A8 8 0 1 1 8-14C8-9 3-6 0 0Z' }), s('circle', { cy: -14, r: 2.8 })));
}

// Maps are fetched as their tiles come into view.
const mapWatcher = new IntersectionObserver((entries) => {
  for (const { target, isIntersecting } of entries) {
    if (!isIntersecting) continue;
    mapWatcher.unobserve(target);
    mapFor(target.dataset.lat, target.dataset.lon).then((map) => target.replaceChildren(drawMap(map))).catch(() => { target.textContent = 'The map could not be loaded.'; });
  }
}, { rootMargin: '300px' });

function placeMap(place) {
  if (place.lat === null) return h('span.map.muted.small', {}, 'Not on the map yet');
  const box = h('span.map', { 'data-lat': place.lat, 'data-lon': place.lon });
  mapWatcher.observe(box);
  return box;
}

// The map of a place, or its photos while the mouse moves across it: the first at the left edge, the last at the right.
// Only one preview is fetched at a time, so a quick sweep skips photos instead of asking for hundreds.
function placePicture(place) {
  const image = h('img', { alt: '' }), at = h('span.small'), bar = h('span.bar'), photos = h('span.flip', { hidden: true, 'aria-hidden': 'true' }, image, at, bar);
  const box = h('span.peek', {}, placeMap(place), photos);
  let ids, spot = 0, inside = false, timer, loading = false;
  const show = async () => {
    if (loading || !ids?.length) return;
    loading = true;
    for (let shown; inside && shown !== spotted();) {
      shown = spotted();
      const next = new Image();
      next.src = `/api/photos/${ids[shown]}/image`;
      const ok = await next.decode().then(() => true, () => false);
      if (!inside) break;
      if (ok) image.src = next.src;
      at.textContent = `${(shown + 1).toLocaleString()} of ${ids.length.toLocaleString()}`;
      bar.style.width = `${(shown + 1) / ids.length * 100}%`;
      if (ok) photos.hidden = false;
    }
    loading = false;
  };
  const spotted = () => Math.min(ids.length - 1, Math.floor(spot * ids.length));
  const move = (event) => { const edge = box.getBoundingClientRect(); spot = Math.max(0, Math.min(.9999, (event.clientX - edge.left) / edge.width)); };
  const start = (event) => {
    if (event.pointerType === 'touch') return; // a tap opens the place
    inside = true;
    move(event);
    timer = setTimeout(async () => { ids ??= await api('GET', '/places/photos?' + new URLSearchParams({ name: place.name })).catch(() => undefined); show(); }, 120); // not while only passing over
  };
  box.addEventListener('pointerenter', start);
  box.addEventListener('pointermove', (event) => { if (inside) { move(event); show(); } });
  box.addEventListener('pointerleave', () => { inside = false; clearTimeout(timer); photos.hidden = true; });
  return box;
}

// Photos without a place are grouped by their original folder for the owner, and by year for other users.
const groupName = (key) => (isOwner() ? key.replace(/\/$/, '').replaceAll('/', ' / ') || 'Not in a folder' : key || 'Undated');

const placeGroup = () => attempt(async () => {
  if (!await loadPhotos({ all: true })) return;
  const folder = state.value;
  bulkPlace(state.photos.map((p) => p.id), () => {}, async () => { if (state.view !== 'unplaced' || state.q || state.value !== folder || !free()) return false; await go('places'); return true; });
});

// Changes the name and the location of a place in all its photos. With the name or the location of another place it
// becomes part of that one.
function editPlace() {
  const place = state.library.places.find((p) => p.name === state.value || p.also.includes(state.value));
  if (!place) return;
  const editor = placeEditor({ ...place, name: place.title }), error = h('p.error', { role: 'alert' });
  const save = async (event) => {
    event.preventDefault();
    submit.disabled = true;
    error.textContent = '';
    try {
      const now = await editor.value(), named = now.name.trim().toLowerCase(), moved = ['address', 'lat', 'lon'].some((key) => now[key] !== place[key]);
      const other = !moved && named && state.library.places.find((p) => p !== place && p.title.toLowerCase() === named);
      const location = other ? { name: other.title, address: other.address, area: other.area, lat: other.lat, lon: other.lon } : now;
      // Pins that are not exactly the same, such as all those near a town, only change when the location does.
      const change = moved || other?.lat || other?.address ? { location } : { place_name: location.name };
      const name = location.name.trim() || location.address, here = (at) => state.view === 'place' && !state.q && state.value === at;
      // To the place as it is called now, for someone who is still looking at it.
      const move = (from, to) => async () => { if (!here(from) || !free()) return false; await (to ? go('place', to) : go('places')); return true; };
      await startTask('change', { place: place.name, ...change }, { also: editor.said(), after: move(state.value, name), undone: name && move(name, place.name) });
      box.close();
    } catch (x) { error.replaceChildren(...errorText(x)); submit.disabled = false; }
  };
  const submit = h('button.button.primary', { type: 'submit', style: 'align-self: flex-start' }, 'Save');
  const box = dialog('Edit place', h('form.stack', { onsubmit: save }, editor.node, h('p.small.muted', {}, `This is saved in ${place.count === 1 ? 'the photo' : `all ${plural(place.count, 'photo')}`} of this place. A new location moves the pin in ${place.count === 1 ? 'it' : 'each of them'}.`), error, submit));
}

// Photos without a place are shown in their groups on the Places page, or all together. The last choice is where the
// button at the top of that page goes.
const showPlaceless = async (together) => {
  localStorage.setItem('without a place', together ? 'together' : 'groups');
  if (together) return go('placeless');
  if (!onPlaces()) await go('places');
  $('#to-place')?.scrollIntoView();
};
const placelessTools = () => h('.choices', { role: 'group', 'aria-label': 'How to show them' }, [[false, isOwner() ? 'By folder' : 'By year'], [true, 'All photos']].map(([together, text]) =>
  button(text, () => attempt(() => showPlaceless(together)), '', { 'aria-pressed': String(together === (state.view === 'placeless')) })));

function placesView() {
  const { places } = state.library, { unplaced } = state, left = unplaced.reduce((sum, g) => sum + g.count, 0);
  return sifted(finderBar('Places', plural(places.length, 'place'), left > 0 && button(`Photos without a place (${left.toLocaleString()})`, () => attempt(() => showPlaceless(localStorage.getItem('without a place') === 'together')))),
    places.length ? h('.places', {}, places.map((p) => card(p.name, p.count, placePicture(p), () => go('place', p.name), [p.address !== p.name && p.address, pinText(p), p.also.length && `Also ${p.also.join(', ')}`].filter(Boolean).join('. ')))) : h('p.muted', {}, maySuggest() ? 'No places yet. Open a photo and set its place.' : 'No places yet.'),
    left > 0 ? h('section', { id: 'to-place' }, h('.spread', {}, h('h3', {}, 'Photos without a place'), placelessTools()), h('p.muted', {}, isOwner() ? 'Grouped by the folder they came from. Open one to set the place of all its photos, or of some.' : 'Do you know where these were taken? Open a photo and set its place. The owner approves each one.'),
      h('.places', {}, unplaced.map((g) => card(groupName(g.key), g.count, h('img.map', { src: pictureOf(g.photo), 'data-photo': g.photo, alt: '', loading: 'lazy' }), () => go('unplaced', g.key))))) : '');
}

// Goes from the page of a face to the other faces to name: where the People page was left, or else to where they start.
async function toFaces() {
  state.library = await api('GET', '/library');
  if (state.trail.at(-1)?.page.view === 'people') return goBack();
  await go('people');
  $('#to-name')?.scrollIntoView();
}

// Names a face in its own photo, or its whole group with `all`. Another user suggests it.
async function giveName(face, name, all) {
  if (!isOwner()) {
    await api('POST', `/photos/${face.photo}/suggestions/person`, { value: name, face: face.id, everywhere: all });
    await (all && state.view === 'face' ? toFaces() : refresh());
    return toast(SAVED);
  }
  const { changes, task } = await api('POST', `/faces/${face.id}/name`, { name, only: !all });
  if (state.view === 'face' && !all && +state.value === face.id) { // this page is about the others now
    const other = state.photos.find((p) => p.face && p.face.id !== face.id);
    await (other ? go('face', other.face.id, state.trail) : toFaces());
  } else await (state.view === 'face' && all ? toFaces() : refresh());
  if (state.big) $('.right').classList.remove('open'); // on a phone, back to the photo
  if (task) await follow(task);
  else toast(all ? `${name} is named in ${plural(changes.length, 'photo')}.` : `Saved as ${name}, in this photo only.`, changes.length ? changes : undefined);
}

// Says that a face is not who the app thinks, and then asks who it is, on the frame itself if the answer was given there.
async function notThem(face, all, onFrame) {
  const name = face.guess, { ids } = await api('POST', `/faces/${face.id}/reject`, { name, everyone: all });
  await refresh();
  toast('No more names will be suggested for this face.', () => api('POST', '/faces/unreject', { name, ids }));
  if (onFrame) typeNameOf(face.id);
  else if (!all && state.photo?.id === face.photo) edit({ face: face.id });
  if (all && state.view === 'face') $('#group-name')?.focus();
}

// Takes a wrong name off a face when it is not known yet who it is. The frame stays.
async function removeName(face) {
  const { changes } = await api('POST', `/faces/${face.id}/unname`);
  await refresh();
  toast(`${face.name}'s name was removed from this face.`, changes);
}

const removeNameButton = (face, kind = 'button', text = 'Remove the name') => face.name && isOwner() && button(text, (event) => { event.target.disabled = true; return attempt(() => removeName(face)).finally(() => { event.target.disabled = false; }); }, kind,
  { onmousedown: (event) => event.preventDefault(), style: 'align-self: flex-start' }); // keeps the cursor in the name box, which closes without it

// Takes the frame off something that is not a face, or a face that does not matter. The picture stays as it is.
async function removeFace(face) {
  const { changes } = await api('POST', `/faces/${face.id}/remove`);
  await refresh();
  toast(face.name && changes.length ? `The face was removed, and ${face.name}'s name with it.` : 'The face was removed from this photo.', async () => { await undoAll(changes); await api('POST', '/faces/show', { ids: [face.id] }); });
}

const typeNameOf = (id) => document.querySelector(`.big .tag[data-face="${id}"] .name`)?.click();

// Below an enlarged photo, for faces that were not found: draw a frame, or look again.
function missingFaces(photo) {
  if (!isOwner() || !state.library.finder || photo.deleted || isVideo(photo)) return '';
  const row = h('.row.missing'), looking = state.again.some((one) => one.id === photo.id && !one.result);
  const rest = () => row.replaceChildren(h('span.muted', {}, 'Is a face missing?'), button('Draw a frame', draw, 'button', { disabled: looking }), button('Look again', () => lookAgain(photo), 'button', { disabled: looking }));
  const draw = () => {
    const framed = $('.big .framed'), sheet = h('.sheet'), box = h('span.drawn', { hidden: true });
    const stop = () => { sheet.remove(); framed.classList.remove('drawing'); document.removeEventListener('keydown', escape); if (row.isConnected) rest(); };
    const escape = (event) => { if (event.key === 'Escape' || !sheet.isConnected) stop(); };
    const at = (event) => { const r = sheet.getBoundingClientRect(), part = (v) => Math.max(0, Math.min(1, v)); return [part((event.clientX - r.left) / r.width), part((event.clientY - r.top) / r.height)]; };
    let from, to;
    const show = () => { const [x, y] = [0, 1].map((i) => Math.min(from[i], to[i])), [w, tall] = [0, 1].map((i) => Math.abs(from[i] - to[i])); box.hidden = false; box.style = place({ x, y, w, h: tall }); return { x, y, w, h: tall }; };
    sheet.append(box);
    sheet.onpointerdown = (event) => { if (event.button) return; event.preventDefault(); sheet.setPointerCapture(event.pointerId); from = to = at(event); show(); };
    sheet.onpointermove = (event) => { if (from) { to = at(event); show(); } };
    sheet.onpointercancel = () => { from = null; box.hidden = true; };
    sheet.onpointerup = () => {
      if (!from) return;
      const drawn = show(), { width, height } = sheet.getBoundingClientRect();
      from = null;
      if (drawn.w * width < 8 || drawn.h * height < 8) { box.hidden = true; return; } // only a click
      document.removeEventListener('keydown', escape);
      nameDrawn(photo, drawn, { framed, sheet, row, stop });
    };
    framed.classList.add('drawing');
    framed.append(sheet);
    document.addEventListener('keydown', escape);
    row.replaceChildren(h('span', {}, 'Drag a frame around the face.'), button('Cancel', stop));
  };
  rest();
  return row;
}

// People whose name starts with `typed`, or has words that start with the typed words in the same order, so that a middle
// name can be left out. Names that start with it come first, and then whoever is in the most photos. This includes the
// relatives in the family tree who are in no photo yet. `starts` says whether the first one can complete what was typed.
function namesLike(typed) {
  const plain = (text) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase(), wanted = plain(typed);
  const words = (text) => text.split(/[\s-]+/).filter(Boolean);
  const inOrder = (name) => { const parts = words(plain(name)); let at = 0; return words(wanted).every((word) => { while (at < parts.length && !parts[at].startsWith(word)) at += 1; return at++ < parts.length; }); };
  const rank = (name) => (plain(name) === wanted ? 0 : plain(name.slice(0, typed.length)) === wanted ? 1 : inOrder(name) ? 2 : 3);
  const found = [...state.library.people, ...state.library.relatives.map((name) => ({ name, count: 0 }))].map((p) => ({ name: p.name, count: p.count, rank: rank(p.name) })).filter((p) => p.rank < 3).sort((a, b) => a.rank - b.rank || b.count - a.count);
  return { names: found.slice(0, 50).map((p) => p.name), starts: found[0]?.rank < 2 };
}

// A box to type someone's name in. It completes the name of a known person while typing, with the added part selected, so
// that typing on replaces it and Backspace takes it off. Enter takes the marked name, and then saves as the form does.
function nameInput(props) {
  let names = [], at = -1;
  const list = h('.names', { id: 'names', role: 'listbox', popover: 'manual', 'aria-label': 'People', onpointerdown: (event) => event.preventDefault(), onmousedown: (event) => event.preventDefault() }); // keeps the cursor in the box
  const close = () => { list.remove(); names = []; at = -1; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); };
  const place = () => { // stays at the box, which can move when something is added near it
    if (!list.isConnected) return;
    const box = input.getBoundingClientRect(), below = innerHeight - box.bottom, up = below < list.offsetHeight + 8 && box.top > below;
    Object.assign(list.style, { left: `${Math.max(4, Math.min(box.left, innerWidth - list.offsetWidth - 4))}px`, top: `${up ? box.top - list.offsetHeight - 4 : box.bottom + 4}px`, minWidth: `${box.width}px` });
    requestAnimationFrame(place);
  };
  const mark = (to) => {
    at = to;
    [...list.children].forEach((option, i) => option.setAttribute('aria-selected', String(i === at)));
    if (at < 0) input.removeAttribute('aria-activedescendant'); else { input.setAttribute('aria-activedescendant', `names-${at}`); if (list.isConnected) list.children[at].scrollIntoView({ block: 'nearest' }); }
  };
  const open = (found, first) => {
    if (!found.length) return close();
    names = found;
    list.replaceChildren(...names.map((name, i) => h('.option', { id: `names-${i}`, role: 'option', onclick: (event) => { event.preventDefault(); input.value = name; close(); } }, name)));
    mark(first);
    if (list.isConnected) return;
    input.after(list);
    list.showPopover?.();
    input.setAttribute('aria-expanded', 'true');
    place();
  };
  const typed = (event) => {
    const text = input.value, adding = ['insertText', 'insertCompositionText'].includes(event.inputType) && input.selectionStart === text.length;
    if (!text.trim()) return close();
    const { names: found, starts } = namesLike(text), complete = adding && starts;
    open(found, complete ? 0 : -1);
    if (!complete || event.isComposing) return; // changing the text would confuse the keyboards of phones, so there it is only marked
    input.value = found[0];
    input.setSelectionRange(text.length, found[0].length);
  };
  const pressed = (event) => {
    if (event.keyCode === 229) return; // still choosing a character
    if (event.key === 'Enter') { if (at >= 0) input.value = names[at]; close(); }
    else if (event.key === 'Escape' && list.isConnected) { // only closes the list, not what the box is in
      event.preventDefault();
      event.stopPropagation();
      if (input.selectionEnd > input.selectionStart) input.setRangeText('');
      close();
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (!list.isConnected) open(namesLike(input.value).names, -1);
      if (!names.length) return;
      const step = event.key === 'ArrowDown' ? 1 : -1;
      mark(at < 0 ? (step > 0 ? 0 : names.length - 1) : (at + step + names.length) % names.length);
      input.value = names[at];
    }
  };
  const { onkeydown, ...rest } = props;
  const input = h('input.field', { maxLength: 100, autocomplete: 'off', autocapitalize: 'words', spellcheck: false, role: 'combobox', 'aria-autocomplete': 'both', 'aria-expanded': 'false', 'aria-controls': 'names', oninput: typed, onkeydown: pressed, onblur: close, ...rest });
  if (onkeydown) input.addEventListener('keydown', onkeydown); // after a name was taken
  return input;
}

// Asks for the name of a face as soon as its frame is drawn, while the face is saved and recognized behind it.
// What was found is offered beside the name box, so that it never gets in the way of typing. A click anywhere else keeps
// the face without a name, unless a name is half typed.
function nameDrawn(photo, drawn, { framed, sheet, row, stop }) {
  const input = nameInput({ required: true, placeholder: 'Type a name', 'aria-label': 'Who is this?' });
  const save = h('button.button.primary', { type: 'submit' }, 'Save'), hint = h('span.hint', { role: 'status' }, 'Checking who this could be...');
  const open = () => sheet.isConnected; // not after going to another photo, which leaves the face without a name
  let face, saving, busy = false, cancelled = false, left = false;
  // The face is saved first, which is quick, so that a name never has to wait for the recognition.
  const add = () => { saving = api('POST', `/photos/${photo.id}/faces`, drawn); saving.then(added, failed); return saving; };
  const failed = (error) => { saving = null; if (cancelled) return; if (open()) hint.replaceChildren(...errorText(error)); else toast(error); };
  const added = async ({ id }) => {
    face = { id, photo: photo.id };
    if (cancelled) return attempt(() => api('DELETE', `/faces/${id}`));
    const seen = await api('POST', `/faces/${id}/recognize`).catch(() => null), guess = seen?.name || seen?.guess;
    if (left && guess && !$('.tag.typing, .sheet')) return show(await latest()); // the suggestion, but not while the next face is drawn or named
    if (busy || !open()) return;
    hint.replaceChildren(guess ? button(`✓ ${guess}`, () => give(guess), 'button', { 'aria-label': `Yes, this is ${guess}` }) : seen?.clear ? 'Nobody known looks like this.' : seen ? 'Not clear enough to recognize.' : '');
    put();
  };
  const give = async (name) => {
    if (busy || !name) return;
    busy = save.disabled = true;
    save.textContent = 'Saving...';
    try {
      await (saving ?? add());
      await giveName(face, name, false);
      close();
    } catch (error) {
      busy = save.disabled = false;
      save.textContent = 'Save';
      if (open()) hint.replaceChildren(...errorText(error)); else toast(`${name} was not saved. ${error.message}`);
    }
  };
  const close = () => { node.remove(); stop(); document.removeEventListener('pointerdown', press, true); document.removeEventListener('click', click, true); };
  const cancel = () => { if (busy) return; cancelled = true; close(); if (face) attempt(() => api('DELETE', `/faces/${face.id}`)); };
  const latest = () => Promise.all([api('GET', `/photos/${photo.id}`), api('GET', '/library')]);
  // Shows the face without loading the list again, as the click may have gone to another photo or into a form.
  const show = ([now, library]) => {
    state.library = library;
    const here = state.big && state.photo?.id === photo.id;
    if (here) state.photo = now;
    if (here && free()) return render();
    if (here) renderMain();
    renderNav();
  };
  const leave = async () => {
    if (busy) return;
    busy = left = true;
    try {
      await (saving ?? add());
      const now = await latest();
      close();
      show(now);
      toast('The face was saved without a name.', () => api('DELETE', `/faces/${face.id}`));
    } catch (error) { busy = left = false; if (!open()) toast(error); } // otherwise the hint says what went wrong
  };
  // Only a click that also began outside, so not the end of drawing the frame or of selecting text in the name box.
  let outside = false;
  const away = (event) => !node.contains(event.target) && !event.target.closest?.('.zoom') && !row.contains(event.target);
  const press = (event) => { outside = open() && !event.button && away(event); };
  const click = (event) => { if (outside && away(event) && !input.value.trim()) leave(); outside = false; };
  const node = h('.tag.typing.new', { onkeydown: (event) => { if (event.key === 'Escape') cancel(); } },
    h('form', { onsubmit: (event) => { event.preventDefault(); give(input.value.trim()); } }, input, save), hint);
  const put = () => { // below the frame, or above it where there is no room, or else over the lower part of it
    const { clientWidth: width, clientHeight: height } = framed, below = (drawn.y + drawn.h) * height + 5, above = drawn.y * height - node.offsetHeight - 5;
    node.style.left = `${Math.max(0, Math.min(width - node.offsetWidth, (drawn.x + drawn.w / 2) * width - node.offsetWidth / 2))}px`;
    node.style.top = `${below + node.offsetHeight <= height + LABEL_ROOM ? below : above >= 0 ? above : Math.max(0, height + LABEL_ROOM - node.offsetHeight)}px`;
  };
  sheet.onpointerdown = sheet.onpointermove = sheet.onpointerup = null;
  sheet.classList.add('drawn-on');
  framed.append(node);
  document.addEventListener('pointerdown', press, true);
  document.addEventListener('click', click, true);
  put();
  new ResizeObserver(put).observe(framed); // it stays at the frame when the photo is zoomed
  input.focus();
  add();
  row.replaceChildren(h('span', {}, 'Who is this?'), button('Leave without a name', leave), button('Cancel', cancel));
}

// Looks for more faces in one photo. The photo itself and the tasks at the bottom left show that, and what came of it.
async function lookAgain(photo) {
  const one = { id: photo.id, name: photo.name, result: '' }, here = () => state.big && state.photo?.id === photo.id;
  const drop = () => { state.again = state.again.filter((other) => other !== one); renderTasks(); };
  state.again = [...state.again.filter((other) => other.id !== photo.id), one];
  renderMain();
  renderTasks();
  try {
    const { ids } = await api('POST', `/photos/${photo.id}/faces/search`);
    one.result = ids.length ? plural(ids.length, 'new face') + ' found' : 'No new faces found';
    setTimeout(drop, 20000);
    if (state.photo?.id === photo.id) await refresh(); else { state.library = await api('GET', '/library'); renderNav(); } // elsewhere, a name may be half typed
    if (ids.length) toast(`${one.result}${here() ? '' : ` in ${photo.name}`}.`, async () => { for (const id of ids) await api('POST', `/faces/${id}/remove`); });
    else if (!here()) toast(`${one.result} in ${photo.name}.`);
  } catch (error) {
    drop();
    if (here()) renderMain();
    toast(error);
  }
}

// Lies over a photo while faces are looked for in it, and says for a moment what was found.
function lookingAgain(photo) {
  const one = state.again.find((other) => other.id === photo.id);
  return one && h('.looking' + (one.result ? '.done' : ''), {}, h('span', { role: 'status' }, one.result ? `${one.result}.` : 'Looking for faces...', !one.result && h('progress', { 'aria-hidden': 'true' })));
}

// The green check and red x beside a name the app is not sure of.
function yesOrNo(face, all, onFrame) {
  const where = all && face.photos > 1 ? ` in all ${face.photos} photos` : '';
  const round = (kind, sign, text, action) => button(sign, (event) => { const both = [...event.target.parentNode.children]; both.forEach((b) => { b.disabled = true; }); return attempt(action).finally(() => both.forEach((b) => { b.disabled = false; })); }, `answer.${kind}`, { title: text, 'aria-label': text });
  return h('span.answers', {}, round('yes', '✓', `Yes, this is ${face.guess}${where}`, () => giveName(face, face.guess, all)),
    isOwner() && round('no', '✕', `No, this is not ${face.guess}${where}`, () => notThem(face, all, onFrame)));
}

// Asks for the name of a face: in its own photo, or of everyone in the group with `everyone`.
function faceForm(face, { everyone = false, cancel } = {}) {
  const id = everyone ? 'group-name' : 'face-name', input = nameInput({ id, required: true, placeholder: face.guess ? 'Or type another name' : '' });
  const give = (all) => {
    if (!form.reportValidity()) return;
    const name = input.value.trim(), buttons = [...form.querySelectorAll('button')];
    buttons.forEach((b) => { b.disabled = true; });
    return attempt(() => giveName(face, name, all)).finally(() => { buttons.forEach((b) => { b.disabled = false; }); });
  };
  const hide = () => attempt(async () => {
    const group = everyone, { ids } = await api('POST', `/faces/${face.id}/hide`, { group });
    if (group) await toFaces(); else await refresh();
    state.library = await api('GET', '/library');
    renderNav();
    toast(group ? 'You will not be asked about this person.' : 'You will not be asked about this face.', () => api('POST', '/faces/show', { ids }));
  });
  const others = !everyone && !face.name && face.photos > 1;
  const form = h('form.stack', { 'data-face': !everyone && face.id, onsubmit: (event) => { event.preventDefault(); give(everyone); } }, h('.row', {}, faceImage(face.id), h('div', {}, h('label', { htmlFor: id }, face.name ? `Not ${face.name}? Who is this?` : face.guess ? `Is this ${face.guess}?` : 'Who is this?'),
    others && state.view !== 'face' && h('div', {}, button(`See all ${face.photos} photos`, () => go('face', face.id), 'link'))), face.guess && yesOrNo(face, everyone)), input,
  h('.row', {}, h('button.button.primary', { type: 'submit' }, everyone && face.photos > 1 ? `Name in ${face.photos} photos` : 'Save name'), cancel && button('Cancel', cancel), isOwner() && !face.name && button("Don't ask again", hide)),
  !everyone && h('p.small.muted', {}, 'This changes only this photo.'),
  others && button(`Name in all ${face.photos} photos instead`, () => give(true), 'link', { style: 'align-self: flex-start' }));
  return form;
}

// Lights up a face everywhere it is shown, on the photo and in the details, while the pointer or the keyboard is on one of
// them. Whatever belongs to a face has its number in `data-face`, or several numbers for a person with several faces.
function lightUp(at) {
  const ids = at?.closest?.('[data-face]')?.dataset.face.split(' ') ?? [];
  for (const node of document.querySelectorAll('[data-face]')) node.classList.toggle('lit', node.dataset.face.split(' ').some((id) => ids.includes(id)));
  return ids.length > 0;
}
document.addEventListener('pointerover', (event) => lightUp(event.target) || lightUp(document.activeElement));
document.documentElement.addEventListener('pointerleave', () => lightUp(document.activeElement));
document.addEventListener('focusin', (event) => lightUp(event.target));
document.addEventListener('focusout', (event) => { if (!event.relatedTarget) lightUp([...document.querySelectorAll(':hover')].at(-1)); });

// A photo with a box on each face. Every face is labelled when `all` is set. Otherwise there are no labels, and the boxes
// of faces with a name only show while the pointer is on the photo or on that name.
function withFaces(photo, image, all) {
  const stay = state.big; // the photo stays open beside the form
  const name = (f) => () => { state.big = stay; $('.right').classList.add('open'); edit({ face: f.id }); renderMain(); };
  const see = (f) => () => { state.big = stay; $('.right').classList.add('open'); edit({ who: f.name, seen: f.id }); renderMain(); };
  const target = state.view === 'face' && !state.q ? state.photos.find((p) => p.id === photo.id)?.face?.id : null; // the face being named
  const labels = [], shown = photo.faces.filter((f) => f.name || maySuggest());
  if (!all) shown.sort((a, b) => !a.name - !b.name); // faces to name lie on top
  const frames = shown.map((f) => {
    const what = f.name || (f.guess ? `Name this person, maybe ${f.guess}` : 'Name this person'), mark = f.id === target ? '.target' : '', onclick = f.name ? see(f) : name(f);
    const frame = h('button.face' + mark + (f.name && !all ? '.quiet' : ''), { type: 'button', 'data-face': f.id, style: place(f), title: what, 'aria-label': what, onclick });
    if (!all) return frame;
    labels.push({ face: f, node: h('.tag' + (f.name || f.guess ? '' : '.unknown') + mark, { 'data-face': f.id, onclick: (event) => { if (event.target === event.currentTarget) event.target.querySelector('.name')?.click(); } },
      h('button.name', { type: 'button', title: maySuggest() && (isOwner() || !f.name) ? 'Type a name' : f.name, onclick: maySuggest() && (isOwner() || !f.name) ? () => typeName(f) : onclick }, f.name || (f.guess ? `${f.guess}?` : 'Who is this?')), !f.name && f.guess && yesOrNo(f, false, true)),
      drop: isOwner() && button('✕', (event) => { event.target.disabled = true; return attempt(() => removeFace(f)).finally(() => { event.target.disabled = false; }); }, 'drop', { 'data-face': f.id, title: 'Remove this face from the photo', 'aria-label': f.name ? `Remove the face of ${f.name} from the photo` : 'Remove this face from the photo' }) });
    return frame;
  });
  // The name box of the right pane, on the frame itself. Escape, or leaving it empty, closes it.
  const typeName = (face) => {
    const { node } = labels.find((l) => l.face === face), was = [...node.childNodes];
    const input = nameInput({ required: true, placeholder: 'Type a name', 'aria-label': face.name ? `Who is this, if not ${face.name}?` : 'Who is this?' });
    const save = h('button.button.primary', { type: 'submit' }, 'Save'), place = () => placeLabels(framed, image, labels);
    const close = () => { node.classList.remove('typing'); node.replaceChildren(...was); place(); };
    const form = h('form', { onsubmit: (event) => { event.preventDefault(); save.disabled = true; return attempt(() => giveName(face, input.value.trim(), false)).finally(() => { save.disabled = false; }); },
      onkeydown: (event) => { if (event.key === 'Escape') close(); }, onfocusout: (event) => { if (!input.value.trim() && form.isConnected && !form.contains(event.relatedTarget)) close(); } }, input, save), unname = removeNameButton(face);
    node.classList.add('typing');
    node.replaceChildren(form, ...(unname ? [h('span.hint', {}, unname)] : []));
    place();
    input.focus();
  };
  const framed = h('.framed', {}, image, frames, labels.map((l) => l.drop), labels.map((l) => l.node), all && lookingAgain(photo));
  if (labels.length) new ResizeObserver(() => placeLabels(framed, image, labels)).observe(image);
  return framed;
}

// Hides the boxes, names and buttons on the faces in photos, to see small faces. This browser remembers it. Pointing at a
// name in the details still shows whose face it is.
const boxesHidden = () => document.documentElement.classList.contains('no-boxes');
document.documentElement.classList.toggle('no-boxes', localStorage.getItem('face boxes') === 'hidden');
const boxesText = () => (boxesHidden() ? 'Show face boxes' : 'Hide face boxes');
const boxesButton = (photo, kind = 'button') => photo.faces.some((f) => f.name || maySuggest()) && button(boxesText(), () => {
  localStorage.setItem('face boxes', document.documentElement.classList.toggle('no-boxes') ? 'hidden' : 'shown');
  for (const node of document.querySelectorAll('.boxes')) node.textContent = boxesText();
}, kind + '.boxes');

// How far names can go below an enlarged photo, which leaves this room.
const LABEL_ROOM = 30;

// Puts each label at its face, where it covers no other label and as little as possible of the other faces.
function placeLabels(framed, image, labels) {
  const width = image.clientWidth, height = image.clientHeight, placed = [];
  if (!width || !height) return;
  const boxes = labels.map(({ face: f }) => ({ x: f.x * width, y: f.y * height, w: f.w * width, h: f.h * height }));
  const shared = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
  const corners = labels.filter((l) => l.drop).map(({ face: f, drop }) => { // the x to remove a face, on the top right corner of its frame
    const size = drop.offsetWidth, at = { x: Math.min(width - size, (f.x + f.w) * width - size / 2), y: Math.max(0, f.y * height - size / 2), w: size, h: size };
    Object.assign(drop.style, { left: `${at.x}px`, top: `${at.y}px` });
    return at;
  });
  labels.forEach(({ node }, i) => {
    const w = node.offsetWidth, tall = node.offsetHeight, box = boxes[i];
    if (!w) return; // hidden on a phone
    let best;
    for (let row = 0; row < labels.length + 2; row++) for (const y of [box.y + box.h + 5 + row * (tall + 3), box.y - tall - (corners.length ? 14 : 5) - row * (tall + 3)]) for (const aside of [0, -.25, .25, -.5, .5]) {
      if (y < 0) continue;
      const at = { x: Math.max(0, Math.min(width - w, box.x + box.w / 2 - w / 2 + aside * w)), y, w, h: tall };
      const cost = 1000 * [...placed, ...corners].reduce((sum, other) => sum + shared(at, other), 0) + boxes.reduce((sum, other) => sum + shared(at, other), 0)
        + 3 * Math.abs(at.x + w / 2 - box.x - box.w / 2) + 12 * row * tall + (y < box.y ? tall : 0) + 4 * Math.max(0, y + tall - height) + (y + tall > height + LABEL_ROOM ? 1e7 : 0);
      if (!best || cost < best.cost) best = { ...at, cost };
    }
    placed.push(best);
    Object.assign(node.style, { left: `${best.x}px`, top: `${best.y}px` });
  });
}

// ---- photos of the same event ----------------------------------------------

const everySimilar = () => !isOwner() || state.value.endsWith('-all');
const similarNote = () => (everySimilar() ? 'Those most like the first photo, whatever their date.' : 'From other boxes or folders than the first photo, and only if the dates can be the same. The most alike come first.');
const similarTools = () => isOwner() && h('.choices', { role: 'group', 'aria-label': 'Which photos' }, [['', 'From other boxes'], ['-all', 'All']].map(([end, text]) => button(text, () => go('similar', parseInt(state.value, 10) + end, state.trail), '', { 'aria-pressed': String(everySimilar() === !!end) })));
const findSimilar = (id) => go('similar', id, onSimilar() && parseInt(state.value, 10) === id ? state.trail : [...state.trail, here()]);

// Opens a group with all its photos ticked, ready to be dated together.
async function openEvent(ids) {
  await go('event', ids.join(','));
  if (!onEvent() || !state.photos.length) return;
  state.selecting = true;
  state.photos.forEach((p) => state.selected.add(p.id));
  renderMain();
}

// Opens the group after the one that is shown, or the list after the last one.
async function nextEvent(ids) {
  const at = state.events.findIndex((event) => event.ids.join() === ids.join()), next = at < 0 ? null : state.events[at + 1];
  if (next) await openEvent(next.ids); else await go('events');
}

function eventTools() {
  const ids = state.value.split(',').map(Number), once = (action) => (event) => { event.target.disabled = true; return attempt(action).finally(() => { event.target.disabled = false; }); };
  return [button('Skip', once(() => nextEvent(ids))), button('Done', once(async () => {
    await api('POST', '/events/done', { ids });
    state.library = await api('GET', '/library');
    await nextEvent(ids);
    toast('That group is off the list.', () => api('POST', '/events/again', { ids }));
  }), 'button.primary')];
}

function eventsView() {
  const { events, library } = state, busy = library.contents?.left > 0, shown = events.slice(0, 200);
  const dated = (event) => [...event.dates.slice(0, 3), event.dates.length > 3 && `${event.dates.length - 3} more`, event.undated > 0 && `${event.undated.toLocaleString()} without a date`].filter(Boolean).join(', ');
  const picture = (id) => h('img', { src: pictureOf(id), 'data-photo': id, alt: '', loading: 'lazy' });
  return h('div', {}, h('.titlebar', {}, h('div', {}, button('← Back to Events', () => go('timeline'), 'link back'), h('h2', {}, 'Possible events'), h('p.muted', {}, plural(events.length, 'group')),
    h('p.small.muted', {}, 'Photos from different boxes that look like one event. These are guesses, so some will be wrong. Open a group to make an event of it. Nothing changes until you do.'))),
  events.length ? h('.events', {}, shown.map((event) => h('button', { type: 'button', onclick: () => attempt(() => openEvent(event.ids)) },
    h('span.pair', {}, event.best.map(picture)), h('strong', {}, `${plural(event.ids.length, 'photo')} from ${plural(event.boxes, 'box', 'boxes')}`), h('span.small.muted', {}, dated(event)))))
    : h('.empty', {}, h('strong', {}, busy ? 'Still looking at the photos' : 'No possible events to look at'), h('p.muted', {}, busy ? 'Groups show up here when every photo has been looked at.' : 'New groups show up here when more photos are copied in.')),
  events.length > shown.length && h('p.muted', { style: 'margin-top: 18px' }, `And ${(events.length - shown.length).toLocaleString()} more, which show up as you finish these.`));
}

// ---- events that people put together ---------------------------------------

const eventNote = (text) => text + (isOwner() ? '' : ' The owner still has to approve it.');
const openMoment = (id) => go('moment', id, onMoment() && state.value === String(id) ? state.trail : [...state.trail, here()]);

const momentWaits = (event) => event.waiting && h('.row.pending', {}, `Waiting for the owner: ${event.waiting}`, button('Undo', () => attempt(async () => {
  await api('DELETE', `/timeline/${event.id}/changes`);
  if (event.waiting === 'this new event') { state.library = await api('GET', '/library'); await go('timeline'); } else await refresh();
  toast('Undone.');
}), 'link'));

function timelineView() {
  const { events, answers } = state.timeline, { library } = state, picture = (id) => h('img', { src: pictureOf(id), 'data-photo': id, alt: '', loading: 'lazy' });
  const years = new Map();
  for (const event of events) years.set(event.year, [...(years.get(event.year) || []), event]);
  const about = (event) => [event.label, plural(event.count, 'photo'), event.year && event.undated > 0 && `${event.undated.toLocaleString()} without a date`].filter(Boolean).join(', ');
  const one = (event) => h('li', {}, h('button', { type: 'button', onclick: () => attempt(() => openMoment(event.id)) },
    h('span.pair', {}, event.covers.map(picture)), h('strong', {}, event.name), h('span.small.muted', {}, about(event)),
    event.details && h('span.small.some', {}, event.details), event.waiting && h('span.small.pending', {}, 'Waiting for the owner')));
  return h('div', {}, h('.titlebar', {}, h('div', {}, h('h2', {}, 'Events'), h('p.muted', {}, plural(events.length, 'event')),
    h('p.small.muted', {}, 'Photos that belong together, from the oldest event to the newest. An event never changes the photos.'), answers.map((text) => h('p.small.muted', {}, text))),
  isOwner() && library.events !== null && button(`Possible events (${library.events.toLocaleString()})`, () => go('events'), 'button', { title: 'Groups of photos that look like one event' }),
  maySuggest() && button('Select photos for an event', async () => { await go('all'); state.selecting = true; renderMain(); }, 'button.primary')),
  events.length ? h('.timeline', {}, [...years].map(([year, some]) => h('section', {}, h('h3', {}, year ?? 'No date yet'), h('ul.events', {}, some.map(one)))))
    : h('.empty', {}, h('strong', {}, 'No events yet'), h('p.muted', {}, maySuggest() ? 'While you look through All photos, select photos that belong together and choose New event.' : 'Events show up here when somebody makes one.')));
}

// The fields of an event. The date is optional, because the photos may already say when it was.
function momentFields(event = {}) {
  const name = h('input.field', { id: 'event-name', value: event.name || '', maxLength: 100, required: true, placeholder: 'Such as Christmas at the lake' });
  const details = h('textarea.field', { id: 'event-details', rows: 3, maxLength: 5000, value: event.details || '' });
  let dated = !!event.date;
  const editor = dateEditor(event.date || { k: 'year' }, null, false, null), choices = h('.choices', { role: 'group', 'aria-label': 'When it was' }), room = h('div', {}, editor.node);
  const draw = () => {
    choices.replaceChildren(...[[false, 'By its photos'], [true, 'Enter a date']].map(([on, text]) => h('button', { type: 'button', 'aria-pressed': String(on === dated), onclick: () => { dated = on; draw(); } }, text)));
    room.hidden = !dated;
  };
  draw();
  return { name, node: h('.stack', {}, labelled('Name', name), h('strong', {}, 'When it was'), choices, room, labelled('Details, if you like', details), h('p.small.muted', {}, 'None of this is written into the photos, and their dates stay as they are.')),
    value: () => ({ name: name.value, details: details.value, date: dated ? editor.value() : null }) };
}

function momentForm(heading, event, label, save, ...more) {
  const fields = momentFields(event), error = h('p.error', { role: 'alert' }), send = h('button.button.primary', { type: 'submit' }, label);
  const box = dialog(heading, h('form.stack', { onsubmit: async (e) => {
    e.preventDefault();
    send.disabled = true;
    try { await save(fields.value(), box); } catch (x) { error.replaceChildren(...errorText(x)); }
    send.disabled = false;
  } }, fields.node, error, h('.row', {}, send, more.length > 0 && h('span.grow'), more)));
  fields.name.focus();
  return box;
}

const openLink = (id) => button('Open event', () => { $('#toast').replaceChildren(); return attempt(() => openMoment(id)); }, 'link');

// A new event with these photos. The page stays where it is, so that one can go on looking for more.
const newMoment = (ids, done) => momentForm(`New event with ${plural(ids.length, 'photo')}`, {}, 'Make event', async (value, box) => {
  const { id } = await api('POST', '/timeline', { ...value, add: ids });
  box.close();
  await done([eventNote(`Made the event ${value.name.trim()}.`), ' ', openLink(id)], () => api('DELETE', `/timeline/${id}`));
});

// Puts photos in an event that is already there. Typing makes the list shorter, and the newest events come first.
const toMoment = (ids, done) => attempt(async () => {
  state.timeline = await api('GET', '/timeline');
  const plain = (text) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase(), events = [...state.timeline.events].sort((a, b) => b.id - a.id);
  const find = h('input.field', { type: 'search', id: 'find-event', oninput: () => draw() }), list = h('.event-list', {}), many = plural(ids.length, 'photo');
  const put = (event) => attempt(async () => {
    const { added } = await api('PATCH', `/timeline/${event.id}`, { add: ids });
    box.close();
    if (!added.length) return done([`${ids.length === 1 ? 'That photo is' : 'Those photos are'} already in ${event.name}.`, ' ', openLink(event.id)]);
    await done([eventNote(`Added ${plural(added.length, 'photo')} to ${event.name}.`), ' ', openLink(event.id)], () => api('PATCH', `/timeline/${event.id}`, { remove: added }));
  });
  const draw = () => {
    const wanted = plain(find.value.trim()), shown = events.filter((e) => plain(`${e.name} ${e.label}`).includes(wanted));
    list.replaceChildren(...(shown.length ? shown.slice(0, 100).map((event) => h('button', { type: 'button', onclick: () => put(event) }, event.covers.length ? h('img', { src: `/api/photos/${event.covers[0]}/image`, alt: '', loading: 'lazy' }) : h('span.blank'),
      h('span', {}, h('strong', {}, event.name), h('span.small.muted', {}, [event.label || 'No date yet', plural(event.count, 'photo')].join(', '))))) : [h('p.muted', {}, events.length ? 'No event matches.' : 'There are no events yet.')]));
  };
  draw();
  const box = dialog(`Add ${many} to an event`, labelled('Find an event', find), list);
  find.focus();
});

const momentDialog = (event) => {
  let sure = false;
  const remove = (isOwner() || event.mine) && button('Delete event', () => attempt(async () => {
    if (!sure) { sure = true; remove.textContent = 'Delete it? The photos stay'; return; }
    await api('DELETE', `/timeline/${event.id}`);
    box.close();
    state.library = await api('GET', '/library');
    await go('timeline');
    if (isOwner() || event.waiting === 'this new event') toast('The event is deleted. The photos stay.');
    else toast(SAVED.replace('Saved', 'Deleted'), () => api('DELETE', `/timeline/${event.id}/changes`));
  }), 'button.danger');
  const box = momentForm('Edit event', event, 'Save', async (value) => { await api('PATCH', `/timeline/${event.id}`, value); box.close(); await refresh(); toast(isOwner() ? 'Saved.' : SAVED); }, remove || []);
};

// What users changed in events. A new event shows its photos, so that the owner can see whether they belong together.
function eventReviews() {
  return state.eventReviews.length > 0 && h('.album-reviews', {}, state.eventReviews.map(eventReview));
}

function eventReview(change) {
  const { add, remove, now } = change, asked = change.new, made = !change.event, editing = state.editEvent === change.id, skip = new Set();
  const start = { name: asked.name ?? now.name, details: asked.details ?? now.details ?? '', date: asked.date };
  const name = editing && 'name' in asked && h('input.field', { id: 'review-event-name', value: start.name, maxLength: 100 });
  const details = editing && 'details' in asked && h('textarea.field', { id: 'review-event-details', rows: 3, maxLength: 5000, value: start.details });
  const date = editing && asked.date && dateEditor(asked.date, null, false, null);
  const decide = (approve, text) => attempt(async () => {
    await api('POST', `/timeline/changes/${change.id}/decide`, { approve, skip: [...skip], ...(approve && name && { name: name.value }), ...(approve && details && { details: details.value }), ...(approve && date && { date: date.value() }) });
    state.editEvent = null;
    await refresh();
    toast(text);
  });
  const modify = (on) => { state.editEvent = on ? change.id : null; renderMain(); };
  const photos = (text, ids) => ids.length > 0 && h('div', {}, h('p.small.muted', {}, `${text}${plural(ids.length, 'photo')}`), h('.few', {}, ids.slice(0, editing ? undefined : 12).map((id) => {
    const image = h('img', { src: `/api/photos/${id}/image`, alt: '', loading: 'lazy' });
    return !editing ? image : h('label.pick', {}, h('input', { type: 'checkbox', checked: true, 'aria-label': 'Use this photo', onchange: (e) => (e.target.checked ? skip.delete(id) : skip.add(id)) }), image);
  }), !editing && ids.length > 12 && h('span', {}, `+${(ids.length - 12).toLocaleString()}`)));
  return h('section.card', { 'data-event-change': change.id }, h('.spread', {}, h('strong', {}, made ? `${change.by} made the event ${asked.name}` : `${change.by} changed the event ${now.name}`), !made && button('Open event', () => openMoment(change.event), 'link')),
    change.delete && h('p.value', {}, 'Deletes this event. The photos stay.'),
    name ? labelled('Name', name) : !made && asked.name && h('p.value.wrap', {}, `New name: ${asked.name}`),
    date ? h('div', {}, h('strong', {}, 'When it was'), date.node) : 'date' in asked && (asked.date || !made) && h('p.wrap', {}, asked.date ? `When it was: ${asked.date_label}` : 'Takes the date away, so that the photos say when it was', now.date_label && h('span.small.muted', {}, ` (now ${now.date_label})`)),
    details ? labelled('Details', details) : 'details' in asked && (asked.details || !made) && h('p.wrap', {}, asked.details ? `Details: ${asked.details}` : 'Takes the details away'),
    photos(made ? '' : 'Added ', add), photos('Taken out ', remove),
    editing && add.length + remove.length > 0 && h('p.small.muted', {}, 'Untick the photos that you do not want.'),
    h('.row', {}, button(editing ? 'Save and approve' : 'Approve', () => decide(true, made ? 'Approved. The event is on the timeline.' : change.delete ? 'Approved. The event is deleted.' : 'Approved. The event is changed.'), 'button.primary'),
      editing ? button('Cancel', () => modify(false)) : [!change.delete && button('Modify', () => modify(true)), button('Ignore', () => decide(false, made ? 'Ignored. The event was not made.' : 'Ignored. The event was not changed.'))]));
}

// The events that a photo is in. One with a date can give it to a photo that has none, if the person wants that.
function momentSection(photo, pending) {
  if (!photo.events.length) return '';
  const use = (event) => (isOwner() ? act(() => api('POST', '/photos/change', { ids: [photo.id], date: event.date }), 'The photo has the date of the event now.')
    : act(() => api('POST', `/photos/${photo.id}/suggestions/date`, { value: event.date }), SAVED));
  return h('section', {}, h('h3', {}, photo.events.length > 1 ? 'Events' : 'Event'), photo.events.map((event) => h('.row', { style: 'gap: 0 14px' }, button(event.name, () => attempt(() => openMoment(event.id)), 'link'), event.date_label && h('span.small.muted', {}, event.date_label),
    event.date && !photo.date && maySuggest() && !pending.some((s) => s.kind === 'date' && s.mine) && button('Use this date for the photo', () => use(event), 'link'))));
}

// The most exact date among the chosen photos, to start from when the others get the same one.
function bestDate(ids) {
  if (!onEvent() && !onSimilar()) return null;
  const order = ['day', 'month', 'season', 'year', 'range', 'about'];
  const found = state.photos.filter((p) => p.date && ids.includes(p.id)).sort((a, b) => order.indexOf(a.date.k) - order.indexOf(b.date.k))[0];
  return found && { ...found.date, t: '', label: found.date_label };
}

// ---- going through the faces to confirm -----------------------------------

const onlyGuesses = () => state.value === 'guesses';
const unnamedTools = () => [h('.choices', { role: 'group', 'aria-label': 'Which photos' }, [['', 'All'], ['guesses', 'Only suggested names']].map(([value, text]) => button(text, () => go('unnamed', value), '', { 'aria-pressed': String(state.value === value) }))),
  state.total > 0 && button('Start', () => attempt(() => goThrough(state.photos[0].id)), 'button.primary')];

const waitingPhotos = async () => (await api('GET', `/faces/photos?guesses=${onlyGuesses()}`)).ids;

async function goThrough(id) {
  const queue = await waitingPhotos();
  Object.assign(state, { queue, fromPeople: onPeople(), view: 'unnamed' });
  if (!state.queue.includes(id)) state.queue.unshift(id);
  await showBig(id);
}

// Goes back to where going through the photos was started.
async function stopGoing() {
  if (!state.fromPeople) return go('unnamed', state.value);
  await go('people');
  $('#to-confirm')?.scrollIntoView();
}

// The next photo that still needs an answer. Photos that were skipped stay in the list for another time.
async function nextUnnamed() {
  const waiting = await waitingPhotos(), known = new Set(state.queue), now = new Set(waiting);
  state.queue.push(...waiting.filter((id) => !known.has(id)));
  const next = state.queue.slice(state.queue.indexOf(state.photo.id) + 1).find((id) => now.has(id));
  if (next) return open(next);
  await stopGoing();
  toast(waiting.length ? `That was the last one. ${plural(waiting.length, 'photo still has', 'photos still have')} faces to confirm.` : 'All faces are done.');
}

// The changes that users made to their albums, above the photos with changes.
function albumReviews() {
  return state.reviews.length > 0 && h('.album-reviews', {}, state.reviews.map(albumReview));
}

function albumReview(album) {
  const editing = state.editAlbum === album.id, left = new Set(), all = [...album.add, ...album.remove, album.new_name, album.new_details, album.delete].filter(Boolean).map((c) => c.id);
  const name = editing && album.new_name && h('input.field', { id: 'review-name', value: album.new_name.value, maxLength: 100 });
  const details = editing && album.new_details && h('textarea.field', { id: 'review-details', rows: 4, maxLength: 5000, value: album.new_details.value });
  const decide = (approve, text) => attempt(async () => {
    await api('POST', `/albums/${album.id}/decide`, { approve, ignore: all.filter((id) => !approve.includes(id)), ...(name && { name: name.value }), ...(details && { details: details.value }) });
    state.editAlbum = null;
    await refresh();
    toast(text);
  });
  const modify = (on) => { state.editAlbum = on ? album.id : null; renderMain(); };
  const photos = (text, changes) => changes.length > 0 && h('div', {}, h('p.small.muted', {}, `${text} ${plural(changes.length, 'photo')}`), h('.few', {}, changes.slice(0, editing ? undefined : 12).map((change) => {
    const image = h('img', { src: `/api/photos/${change.photo}/image`, alt: '', loading: 'lazy' });
    return !editing ? image : h('label.pick', {}, h('input', { type: 'checkbox', checked: true, 'aria-label': `${text} this photo`, onchange: (e) => (e.target.checked ? left.delete(change.id) : left.add(change.id)) }), image);
  }), !editing && changes.length > 12 && h('span', {}, `+${(changes.length - 12).toLocaleString()}`)));
  return h('section.card', {}, h('.spread', {}, h('strong', {}, `${album.by} changed the album ${album.name}`), button('Open album', () => go('album', album.id), 'link')),
    album.delete && h('p.value', {}, 'Deletes this album. The photos stay.'),
    album.new_name && (editing ? labelled('New name', name) : h('p.value.wrap', {}, `New name: ${album.new_name.value}`)),
    album.new_details && (editing ? labelled('New details', details) : h('div', {}, h('p.wrap', {}, album.new_details.value ? `New details: ${album.new_details.value}` : 'Takes the details away'), album.details && h('p.small.muted.wrap', {}, `Now: ${album.details}`))),
    photos('Added', album.add), photos('Taken out', album.remove),
    editing && album.add.length + album.remove.length > 0 && h('p.small.muted', {}, 'Untick what you do not want. That is ignored.'),
    h('.row', {}, button(editing ? 'Save and approve' : 'Approve', () => decide(all.filter((id) => !left.has(id)), 'Approved. The album is changed.'), 'button.primary'),
      editing ? button('Cancel', () => modify(false)) : [all.length > 0 && !(album.delete && all.length === 1) && button('Modify', () => modify(true)), button('Ignore', () => decide([], 'Ignored. The album was not changed.'))]));
}

// What users changed about people, one card for each person and user.
// What importing a file added, or would add, in words.
const importSays = ({ people, links, dates }) => [people && plural(people, 'new person', 'new people'), links && plural(links, 'relationship'), dates && plural(dates, 'birth or death date')].filter(Boolean).join(', ') || 'nothing new';

function importReviews() {
  const decide = (one, approve) => act(() => api('POST', `/family-tree/imports/${one.id}/decide`, { approve }), ({ skipped }) => (!approve ? 'Ignored. Nothing was changed.'
    : `Approved.${skipped ? ` ${skipped.toLocaleString()} of the changes ${skipped === 1 ? 'was' : 'were'} left out, because something else is filled in there now.` : ''} You can undo this on the Family tree page, under Import a family tree.`));
  const look = (id) => attempt(async () => { state.openImport = id; await loadPhotos(); renderMain(); });
  return state.importReviews.length > 0 && h('.album-reviews', {}, state.importReviews.map((one) => {
    const open = state.openImport === one.id, some = state.importChanges.slice(0, 200);
    return h('section.card', {}, h('strong.wrap', {}, `${one.by} imported a family tree`), h('p.wrap', {}, `${one.file}: ${importSays(one)}`),
      one.left < one.links + one.dates && h('p.small.muted', {}, `${plural(one.left, 'change')} still to answer`),
      h('.row', {}, button('Approve all', () => decide(one, true), 'button.primary'), button(open ? 'Hide the changes' : 'Look at each change', () => look(open ? null : one.id)), button('Ignore all', () => decide(one, false))),
      open && h('.import-changes', {}, some.length < state.importChanges.length && h('p.small.muted', {}, `The first ${some.length} of ${state.importChanges.length.toLocaleString()}. The others follow when you have answered these.`), personReviews(some)));
  }));
}

function personReviews(changes = state.personReviews) {
  const cards = new Map();
  for (const change of changes) { const key = `${change.by}\n${change.person}`; cards.set(key, [...(cards.get(key) || []), change]); }
  return cards.size > 0 && h('.album-reviews', {}, [...cards.values()].map(personReview));
}

function personReview(changes) {
  const [{ by, person }] = changes;
  const decide = (these, approve, value) => attempt(async () => {
    let task;
    try { for (const change of these) task = (await api('POST', `/people/changes/${change.id}/decide`, { approve, value }))?.task ?? task; state.editChange = null; } finally { await refresh(); }
    if (task) return follow(task);
    toast(approve ? 'Approved.' : 'Ignored. Nothing was changed.');
  });
  const modify = (id) => { state.editChange = id; renderMain(); };
  const order = ({ kind }) => (kind === 'family' ? 0 : kind === 'combine' ? 2 : 1); // someone new has to be there first, and to be there still
  const one = (change) => {
    const { kind, value } = change, editing = state.editChange === change.id;
    const editor = !editing ? null : kind === 'born' || kind === 'died' ? dateEditor(value, null, true) : (() => {
      const node = kind === 'family' ? h('select.field', { 'aria-label': `What ${change.other} is to ${person}` }, Object.entries(KIN).map(([key, text]) => h('option', { value: key, selected: key === value }, text)))
        : h('textarea.field', { rows: 3, value: kind === 'links' ? value.join('\n') : value, 'aria-label': kind === 'links' ? 'Links, one per line' : 'Description' });
      return { node: kind === 'family' ? h('.stack', {}, h('p', {}, `${change.other} is to ${person}:`), node) : node, value: () => (kind === 'links' ? node.value.split('\n') : node.value) };
    })();
    return h('.person-change', {}, editing ? editor.node : h('p.wrap', {}, sayChange(change, change.label)), !editing && h('p.small.muted.wrap', {}, `Now: ${sayNow(change, change.now)}`),
      h('.row', {}, button(editing ? 'Save and approve' : 'Approve', () => decide([change], true, editor?.value()), 'button.primary'),
        kind === 'combine' ? [button('Compare them', () => compareNames(change.person, change.other)), button('Ignore', () => decide([change], false))]
          : editing ? button('Cancel', () => modify(null)) : [value && value.length !== 0 && button('Modify', () => modify(change.id)), button('Ignore', () => decide([change], false))]));
  };
  return h('section.card', {}, h('.spread', {}, h('strong', {}, `${by} changed family details of ${person}`), changes.length > 1 && button(`Approve all ${changes.length}`, () => decide([...changes].sort((a, b) => order(a) - order(b)), true), 'link')), changes.map(one));
}

function emptyView() {
  const [head, text] = state.q ? ['No photos match', `Try a name, a year, or something in the photo, such as beach.${state.library.contents?.running ? ' Not every photo has been looked at yet.' : ''}`]
    : state.view === 'review' ? ['All caught up', isOwner() ? 'What users change shows up here.' : 'Nothing is waiting for the owner.']
      : state.view === 'album' && mayMakeAlbums() && state.library.albums.some((a) => a.id === +state.value && mayChange(a)) ? ['This album is empty', 'Open All photos, choose Select, and add photos to it.']
        : state.view === 'unnamed' ? [onlyGuesses() ? 'No suggested names to confirm' : 'No faces to confirm', state.library.finder?.running ? 'Photos are still being looked at.' : '']
        : state.view === 'event' ? ['These photos are gone', '']
        : state.view === 'moment' ? ['No photos in this event', maySuggest() ? 'Open All photos, choose Select, and add photos to it.' : '']
        : state.view === 'deleted' ? ['Nothing is deleted', 'Photos you delete wait here, so that you can restore them.']
        : state.view === 'videos' ? ['No videos yet', isOwner() ? 'MP4 and M4V files are copied in from your photo folder like photos.' : 'Videos that are shared with you show up here.']
        : state.view === 'comments' ? ['No comments yet', 'Choose a photo and write the first one.']
        : state.view === 'placeless' ? ['Every photo has a place', '']
        : state.view === 'unplaced' ? ['Every photo here has a place', '']
          : !state.library.all ? (isOwner() ? ['No photos yet', 'Photos are copied in from the folder you connected. This starts by itself.'] : ['Nothing is shared with you yet', 'Ask the owner to share photos with you.']) : ['No photos here', ''];
  return h('.empty', {}, h('strong', {}, head), h('p.muted', {}, text));
}

// The right-click menu of a photo. Where it has nothing to offer, the browser's own menu stays.
function photoMenu(event, id) {
  if ((inAllPhotos() && !state.library.similar) || onDeleted() || state.selecting) return;
  event.preventDefault();
  $('.menu')?.remove();
  const items = [!inAllPhotos() && button('Show in all photos', () => { menu.remove(); showInAll(id); }, 'link'), state.library.similar && button('Find similar photos', () => { menu.remove(); findSimilar(id); }, 'link')].filter(Boolean);
  const menu = h('.menu', { popover: 'auto' }, items);
  menu.addEventListener('toggle', (e) => e.newState === 'closed' && menu.remove());
  document.body.append(menu);
  menu.showPopover();
  const box = event.target.getBoundingClientRect(), x = event.clientX || box.left + 20, y = event.clientY || box.top + 20;
  menu.style.left = Math.min(x, innerWidth - menu.offsetWidth - 8) + 'px';
  menu.style.top = Math.min(y, innerHeight - menu.offsetHeight - 8) + 'px';
  items[0].focus();
}

const place = (face) => `left: ${face.x * 100}%; top: ${face.y * 100}%; width: ${face.w * 100}%; height: ${face.h * 100}%`;

// Points out the face being named: the rest of the photo is darker, and a small face also gets a close-up in a free corner.
const pointOut = (face) => [h('span.spot', { style: place(face) }),
  face.w < .3 && face.h < .4 && h('img.closeup' + (face.x + face.w / 2 > .5 ? '.left-side' : ''), { src: `/api/faces/${face.id}/image`, alt: '', loading: 'lazy' })];

function tile(photo) {
  const whole = photo.face && photo.width / photo.height; // the whole photo is shown, so that the face is never cut off
  const ratio = Math.min(2.4, Math.max(.6, photo.width / photo.height));
  const alt = `${isVideo(photo) ? 'Video, ' : ''}${photo.date_label || 'No date yet'}, ${photo.name}`;
  return mark(h('.tile', { style: whole ? `flex: none; width: min(100%, ${Math.round(230 * whole)}px * var(--size))` : `--ratio: ${ratio}; flex-grow: ${ratio}`, 'data-id': photo.id },
    h('button', { type: 'button', style: whole ? `height: auto; aspect-ratio: ${whole}` : null, 'aria-label': alt, onclick: (e) => choose(photo.id, e), ondblclick: (e) => !state.selecting && !picking(e) && showBig(photo.id), oncontextmenu: (e) => photoMenu(e, photo.id) },
      h('img', { src: pictureOf(photo.id), 'data-photo': photo.id, ...asFile(photo), alt: '', loading: 'lazy', decoding: 'async' }), photo.face && pointOut(photo.face), videoMark(photo),
      (photo.pending > 0 || photo.new > 0) && h('span.badge', {}, [photo.pending > 0 && plural(photo.pending, 'change'), photo.new > 0 && plural(photo.new, 'new comment')].filter(Boolean).join(', '))),
    h('p', {}, photo.date_label || 'No date yet', photo.age && `, ${photo.age}`), onSimilar() && photo.box && h('p.small.muted.from', {}, photo.box)));
}

// Shows on a photo in the grid whether it is the chosen one, or while selecting, whether it is selected.
function mark(node) {
  const box = node.firstChild, id = +node.dataset.id, on = state.selecting ? state.selected.has(id) : id === (state.wanted ?? state.photo?.id);
  if (box.getAttribute('aria-pressed') !== String(on)) box.setAttribute('aria-pressed', String(on));
  let tick = box.querySelector('.tick');
  if (!state.selecting) tick?.remove(); else {
    if (!tick) box.append(tick = h('span.tick', { 'aria-hidden': 'true' }));
    if (tick.textContent !== (on ? '✓' : '')) tick.textContent = on ? '✓' : '';
  }
  return node;
}

// What the grid was made of the last time. Photos that did not change keep their place on the page, so that loading
// more of them, selecting one or saving something does not draw thousands again.
let drawn = { list: '', wrap: null, parts: new Map() };

function grid() {
  const list = JSON.stringify([state.user.id, state.view, state.value, state.q]), old = drawn.list === list ? drawn : { wrap: h('div'), parts: new Map() }, parts = new Map();
  const part = (key, make) => { const node = old.parts.get(key) ?? make(); parts.set(key, node); return node; };
  const heading = (photo) => (onUnnamed() ? (photo.guess ? 'With a suggested name' : 'Without a suggestion') : onEvent() ? photo.box
    : onSimilar() ? (photo.id === parseInt(state.value, 10) ? 'This photo' : photo.likely ? (everySimilar() ? 'Very alike' : 'Probably the same event') : 'Somewhat alike') : '');
  const byYear = !onUnnamed() && !onEvent() && !onSimilar() && sortedBy() === 'taken' && !['year', 'undated', 'comments'].includes(state.view), inside = [], times = {};
  const rows = new Map();
  let last, row;
  for (const photo of state.photos) {
    const group = byYear ? photo.year ?? 'Undated' : heading(photo);
    if (!row || group !== last) {
      const key = `${group} ${times[group] = (times[group] ?? 0) + 1}`;
      if (group) inside.push(part('heading ' + key, () => h('h3.year', {}, String(group))));
      inside.push(row = part('row ' + key, () => h('.grid')));
      rows.set(row, []);
      last = group;
    }
    rows.get(row).push(mark(part(pictureOf(photo.id) + JSON.stringify(photo), () => tile(photo))));
  }
  for (const [node, tiles] of rows) arrange(node, tiles);
  if (onSimilar() && state.total === 1) inside.push(h('p.muted', { style: 'margin-top: 18px' }, !state.photos[0].seen ? 'This photo has not been looked at yet. Try again in a while.' : everySimilar() ? 'No other photo is like this one.' : 'No photo from another box is like this one. All also shows those from the same box and from other years.'));
  arrange(old.wrap, inside);
  drawn = { list, wrap: old.wrap, parts };
  return old.wrap;
}

let loadingMore = false;
const nearEnd = () => { const main = $('main'); return !state.big && !state.loading && state.photos.length > 0 && state.photos.length < state.total && main.scrollTop + main.clientHeight >= main.scrollHeight - Math.max(2500, 4 * main.clientHeight); };
async function maybeMore() {
  if (loadingMore || !nearEnd()) return;
  loadingMore = true;
  await attempt(async () => {
    for (let before = -1; nearEnd() && state.photos.length > before;) { // small thumbnails can need more than one page
      before = state.photos.length;
      if (!await loadPhotos({ more: true })) return;
      renderMain();
    }
  });
  loadingMore = false;
}

// Marks the chosen photo without redrawing the grid.
function markChosen() {
  document.querySelectorAll('.tile').forEach(mark);
  waitForDetails();
}

// Until the details of the photo that was clicked are there, those of another one cannot be used by mistake.
const waitForDetails = () => $('.right').classList.toggle('changing', state.wanted !== null && Boolean(state.photo) && state.wanted !== state.photo.id);

// A click beside the photos lets go of the chosen one, unless a comment is being written.
function letGo(event) {
  if (!state.photo || state.big || state.selecting || $('#comment')?.value.trim() || event.target.closest('button, a, input, select, textarea, label, form, summary, .tile')) return;
  if (String(getSelection())) return; // text was being selected
  state.photo = state.edit = null;
  markChosen();
  renderDetails();
}

// Command on a Mac, where Ctrl and a click open the right-click menu, and Ctrl elsewhere.
const onMac = /Mac|iPhone|iPad/.test(navigator.platform);
const picking = (event) => (onMac ? event.metaKey : event.ctrlKey);

// Draws the photos again with this one staying where it is, since the bar above them comes or goes.
function renderAround(id) {
  const top = () => document.querySelector(`.tile[data-id="${id}"]`)?.getBoundingClientRect().top, before = top();
  renderMain();
  $('main').scrollTop += top() - before || 0;
}

async function choose(id, event) {
  if (onUnnamed() || onPeople()) return attempt(() => goThrough(id));
  if (!state.selecting && picking(event)) { // the photo that was already chosen is part of it
    const chosen = state.photos.some((p) => p.id === state.photo?.id) ? state.photo.id : null;
    stopSelecting();
    state.selecting = true;
    state.edit = null;
    state.selected = new Set(chosen === id ? [] : [chosen].filter(Boolean));
    state.anchor = chosen;
  }
  if (!state.selecting) {
    const loading = loadPhoto(id);
    markChosen(); // at once, since the details can take a moment
    if (!await loading) return;
    markChosen();
    renderDetails();
    $('.right').scrollTop = 0;
    return $('.right').classList.add('open');
  }
  const ids = state.photos.map((p) => p.id), adding = !state.selected.has(id);
  let range = [id];
  if (event.shiftKey && state.anchor) { const [a, b] = [ids.indexOf(state.anchor), ids.indexOf(id)].sort((x, y) => x - y); range = ids.slice(a, b + 1); }
  range.forEach((x) => (adding ? state.selected.add(x) : state.selected.delete(x)));
  state.anchor = id;
  if (!state.selected.size && picking(event)) stopSelecting(); // the last one was let go
  renderAround(id);
}

function deleteDialog(count, remove) {
  const what = count === 1 ? 'this photo' : plural(count, 'photo');
  const box = dialog(`Delete ${what}?`, h('p', {}, `${count === 1 ? 'It moves' : 'They move'} to Recently deleted, where you can restore ${count === 1 ? 'it' : 'them'}. No file is removed until you delete it for good there.`),
    h('.row', {}, button('Delete', () => { box.close(); return attempt(remove); }, 'button.danger'), button('Cancel', () => box.close())));
}

async function deletePhotos(ids) {
  const { ids: gone } = await api('POST', '/photos/delete', { ids }), undo = () => api('POST', '/photos/restore', { ids: gone });
  return [`${gone.length === 1 ? 'The photo was' : `${plural(gone.length, 'photo')} were`} moved to Recently deleted.`, undo];
}

async function deleteOne(photo) {
  const result = await deletePhotos([photo.id]);
  if (onUnnamed() && state.big && state.queue) { state.library = await api('GET', '/library'); await nextUnnamed(); } else await refresh();
  toast(...result);
}

async function restorePhotos(ids) {
  await api('POST', '/photos/restore', { ids });
  return `${ids.length === 1 ? 'The photo is' : `${plural(ids.length, 'photo')} are`} back.`;
}

function eraseDialog(ids, given) {
  const many = ids.length > 1, error = h('p.error', { role: 'alert' }), only = ids.filter((id) => state.library.only_copies.includes(id)).length;
  const sure = button(`Delete ${many ? plural(ids.length, 'photo') : 'it'} for good`, async () => {
    sure.disabled = true;
    try {
      await startTask('erase', { ids });
      box.close();
      given?.();
    } catch (x) { error.replaceChildren(...errorText(x)); sure.disabled = false; }
  }, 'button.danger');
  const box = dialog('Delete for good?', h('p', {}, `${many ? `These ${plural(ids.length, 'photo')}` : 'This photo'} and all names, dates and comments on ${many ? 'them' : 'it'} will be removed from PhotoCollab. This cannot be undone.`),
    only > 0 && h('p.error', {}, only === ids.length ? `${many ? 'These photos' : 'This photo'} came from the import folder, so there is no original in your photo folder. The photo file${many ? 's' : ''} will be gone.` : `${only.toLocaleString()} of them came from the import folder, so there is no original in your photo folder. Those photo files will be gone.`),
    only < ids.length && h('p.muted', {}, `${only ? 'The originals of the others stay' : `The original${many ? 's stay' : ' stays'}`} in your photo folder, and will not be copied in again.`), error, h('.row', {}, sure, button('Cancel', () => box.close())));
}

function stopSelecting() {
  state.selecting = false;
  state.selected.clear();
  state.anchor = null;
  $('.right')?.classList.remove('open');
}

// Says how many photos are selected. What can be done with them is only in the details, so that there is one place for it.
function selectionBar() {
  const count = state.selected.size;
  return h('.selection.row', {}, h('strong', { role: 'status' }, count ? `${count.toLocaleString()} selected` : 'Click the photos to select'),
    count < state.total && button(`Select all ${state.total.toLocaleString()}`, () => attempt(async () => { if (!await loadPhotos({ all: true })) return; state.photos.forEach((p) => state.selected.add(p.id)); renderMain(); })),
    count > 0 && button(onDeleted() ? 'Restore or delete' : isOwner() ? 'Change these photos' : 'Use these photos', () => $('.right').classList.add('open'), 'button.primary.phone'),
    h('span.grow'), button('Cancel selection', () => { stopSelecting(); renderMain(); }));
}

// Takes the place of the details while photos are being selected, so that nothing there is about only one of them.
function selectedDetails() {
  const chosen = state.photos.filter((p) => state.selected.has(p.id)).map((p) => p.id), ids = [...state.selected], count = ids.length, many = plural(count, 'photo');
  if (!count) return [h('p.muted.nothing.together', {}, isOwner() ? 'Select one or more photos. What you can do with them shows up here.' : `Select one or more photos to ${[maySuggest() && 'make an event of them', mayMakeAlbums() && 'add them to an album', 'download them'].filter(Boolean).join(' or ')}.`)];
  const album = !state.q && state.view === 'album' && state.library.albums.find((a) => a.id === +state.value && mayChange(a));
  const done = async (text, undo) => { stopSelecting(); await refresh(); toast(text, undo); };
  const given = () => { stopSelecting(); renderMain(); }; // the rest is a task
  const top = h('.photo.together', {}, button('Back to photos', () => $('.right').classList.remove('open'), 'button.phone'), h('h2', {}, `${many} selected`),
    h('.few', { 'aria-hidden': 'true' }, chosen.slice(0, 8).map((id) => h('img', { src: `/api/photos/${id}/image`, alt: '' })), count > 8 && h('span', {}, `+${(count - 8).toLocaleString()}`)),
    !onDeleted() && isOwner() && h('p.small.muted', {}, count === 1 ? 'Changes here are saved to this photo.' : `Changes here are saved to all ${many}.`));
  const section = (heading, ...content) => h('section', {}, h('h3', {}, heading), h('.row', {}, content));
  if (onDeleted()) {
    return [top, h('.fields', {}, section('Deleted', button('Restore', () => attempt(async () => done(await restorePhotos(ids))), 'button.primary'), button('Delete for good', () => eraseDialog(ids, given), 'button.danger')))];
  }
  // Starts with the date of the photo whose details were open, if that is one of them.
  const { photo } = state, start = photo?.date && state.selected.has(photo.id) && !onEvent() && !onSimilar() ? { ...photo.date, t: '' } : undefined;
  const albums = state.library.albums.filter((a) => a.mine); // the owner's own too, since a photo put in someone else's is not shared with them
  const add = h('select.field', { id: 'add-to-album', 'aria-label': 'Add to album', onchange: () => attempt(async () => {
    const to = state.library.albums.find((a) => a.id === +add.value);
    await api('PATCH', '/albums/' + to.id, { add: ids });
    await done(`Added ${many} to ${to.name}.${isOwner() ? '' : ' The owner still has to approve it.'}`);
  }) }, h('option', { value: '' }, 'Add to album'), albums.map((a) => h('option', { value: a.id }, a.name)));
  const albumPart = section('Album', albums.length > 0 && add, button('New album', () => newAlbum(ids)),
    album && button('Remove from album', () => attempt(async () => { await api('PATCH', '/albums/' + album.id, { remove: ids }); await done(`Removed ${many} from the album.${isOwner() ? '' : ' The owner still has to approve it.'}`); })));
  const moment = theMoment();
  const eventPart = maySuggest() && section('Event', button('New event', () => newMoment(ids, done)), button('Add to an event', () => toMoment(ids, done)),
    moment && button('Remove from this event', () => attempt(async () => { await api('PATCH', `/timeline/${moment.id}`, { remove: ids }); await done(eventNote(`Removed ${many} from the event.`), () => api('PATCH', `/timeline/${moment.id}`, { add: ids })); })));
  const downloadPart = section('Download', button('Download Full Quality', (e) => downloadFiles(ids, e.target), 'button', { title: count === 1 ? 'Save the full-quality file on this device' : 'Save the full-quality files on this device, together in one zip file' }));
  if (!isOwner()) return [top, h('.fields', {}, eventPart, mayMakeAlbums() && albumPart, downloadPart)];
  return [top, h('.fields', {}, eventPart,
    section('Date taken', button('Set date', () => bulkDate(ids, given, start))),
    section('Place', button('Set place', () => bulkPlace(ids, given)), button('Remove place', (e) => removePlaces(ids, given, e.target))),
    albumPart, downloadPart,
    section('Delete', button(`Delete ${many}`, () => deleteDialog(count, async () => done(...await deletePhotos(ids))), 'button.danger')))];
}

// Saves the files of the selected photos and videos, which stay selected. More than one come as one zip file.
async function downloadFiles(ids, pressed) {
  const save = (url) => h('a', { href: url, download: '' }).click();
  if (ids.length === 1) return save(`/api/photos/${ids[0]}/file`);
  pressed.disabled = true;
  await attempt(async () => {
    const { key, size } = await api('POST', '/photos/download', { ids });
    save(`/api/downloads/${key}`);
    toast(`Downloading ${plural(ids.length, 'file')} (${sizeText(size)}) as one zip file. Your browser shows when it is done.`);
  });
  pressed.disabled = false;
}

async function showBig(id) { if ((state.wanted || id !== state.photo?.id) && !await loadPhoto(id)) return; state.big = true; $('.right').classList.remove('open'); render(); }

// The zoom of the enlarged photo: `scale` is in screen pixels for each pixel of the photo, or null to fit it in, and
// `x` and `y` are the part of the photo that is in the middle. It stays when the page is drawn again, not for another photo.
let zoom = { id: null, scale: null, x: .5, y: .5 };

// The copies of a photo that the server makes, with the pixels of their longest side, the smallest first.
const COPIES = { medium: 1000, large: 2000, full: Infinity };
const copyOf = (photo, size) => `/api/photos/${photo.id}/image?size=${size}`;
const partOf = (photo, size) => Math.min(1, COPIES[size] / Math.max(photo.width, photo.height)); // how much of its size a copy has

// The smallest copy that looks good at this scale, so that a phone does not fetch what it cannot show. The pixels of a
// screen that needs a little more than `medium` are too small to see that.
const copyFor = (photo, scale) => (partOf(photo, 'medium') === 1 || scale <= partOf(photo, 'medium') * 1.2 ? 'medium' : partOf(photo, 'large') === 1 || scale <= partOf(photo, 'large') ? 'large' : 'full');
const fitIn = (stage, photo) => Math.min(stage.clientWidth / photo.width, (stage.clientHeight - LABEL_ROOM) / photo.height, partOf(photo, 'large')) * devicePixelRatio;

// Fetches the photos beside the enlarged one when that is there, with their details, so that Next and Previous show them at
// once. The pictures are kept ready to be drawn, which takes longer than fetching them.
let ready = [];
async function preload(photo, stage) {
  if (slow() || !stage.isConnected || !stage.clientWidth) return;
  const ids = onUnnamed() && state.queue ? state.queue : state.photos.map((p) => p.id), at = ids.indexOf(photo.id);
  if (at < 0) return;
  const beside = await Promise.all([ids[at + 1], ids[at - 1]].map(fetchAhead));
  if (!stage.isConnected) return;
  const pictures = beside.filter(Boolean).flatMap((one) => [copyOf(one, copyFor(one, fitIn(stage, one))), `/api/photos/${one.id}/image`]);
  ready = [...new Set([...pictures, ...ready.map((image) => image.name)])].slice(0, 6).map((url) => {
    const known = ready.find((image) => image.name === url);
    if (known) return known;
    const image = Object.assign(new Image(), { name: url, src: url });
    image.decode().catch(() => {}); // it is tried again when it is shown
    return image;
  });
}

// An enlarged photo that never needs to scroll, and the bar to zoom it. A photo that is larger than its room can be
// moved with the mouse. One that fits can be dragged to the computer instead.
function zoomable(photo) {
  if (zoom.id !== photo.id) zoom = { id: photo.id, scale: null, x: .5, y: .5 };
  const small = partOf(photo, 'large');
  const file = asFile(photo), image = h('img', { src: zoom.size && copyOf(photo, zoom.size), ...file, alt: photo.description || photo.name, style: `aspect-ratio: ${photo.width} / ${photo.height}; background: center / 100% 100% url(/api/photos/${photo.id}/image)`, onload: () => preload(photo, stage) }); // the thumbnail shows until the photo is there
  const framed = withFaces(photo, image, true), stage = h('.stage', {}, framed);
  image.addEventListener('error', () => stage.replaceChildren(h('.stack.unshown', { role: 'alert' }, h('p', {}, 'This photo could not be shown.'),
    isOwner() && button('See what went wrong', () => openProblem({ kind: 'picture', ref: photo.id })))));
  let fit = 1, low = 1, high = 3, at = { x: 0, y: 0, w: 0, h: 0 }, loose = false;

  const sharpen = () => { // a larger copy is only loaded when it shows more
    const mine = zoom, size = copyFor(photo, zoom.scale ?? fit), order = Object.keys(COPIES), at = (one) => order.indexOf(one);
    if (at(size) <= Math.max(at(mine.size), at(mine.loading))) return;
    if (!mine.size) { mine.size = size; image.src = copyOf(photo, size); return; }
    const larger = new Image();
    mine.loading = size;
    larger.onload = () => { if (at(size) < at(mine.size)) return; mine.size = size; const shown = $('.stage img'); if (zoom === mine && shown) { if (resting?.image === shown) resting.leave(); shown.src = larger.src; } };
    larger.onerror = () => { if (mine.loading === size) mine.loading = null; };
    larger.src = copyOf(photo, size);
  };
  const lay = () => {
    const { clientWidth: width, clientHeight: height } = stage, room = height - LABEL_ROOM;
    if (!width || room <= 0) return;
    fit = fitIn(stage, photo);
    low = Math.min(fit, 1);
    high = Math.max(3, fit * 3);
    const scale = zoom.scale ?? fit, w = photo.width * scale / devicePixelRatio, tall = photo.height * scale / devicePixelRatio;
    const x = w <= width ? (width - w) / 2 : Math.max(width - w, Math.min(0, width / 2 - zoom.x * w)), y = tall <= room ? 0 : Math.max(room - tall, Math.min(0, room / 2 - zoom.y * tall));
    if (resting?.image === image && Math.abs(w - at.w) > .5) resting.leave();
    at = { x, y, w, h: tall };
    Object.assign(zoom, { x: w <= width ? .5 : (width / 2 - x) / w, y: tall <= room ? .5 : (room / 2 - y) / tall });
    image.style.width = `${w}px`;
    framed.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
    loose = w > width + 1 || tall > room + 1;
    stage.classList.toggle('loose', loose);
    stage.classList.toggle('larger', loose);
    image.draggable = !loose;
    if (file) { if (loose) delete image.dataset.file; else image.dataset.file = file['data-file']; }
    slider.value = Math.log(scale / low) / Math.log(high / low);
    percent.textContent = `${Math.round(scale * 100)}%`;
    slider.setAttribute('aria-valuetext', percent.textContent);
    sharpen();
  };
  // Changes the size around a point of the stage, which is the middle unless the pointer says otherwise.
  const to = (scale, px = stage.clientWidth / 2, py = (stage.clientHeight - LABEL_ROOM) / 2) => {
    const partX = Math.max(0, Math.min(1, (px - at.x) / at.w)), partY = Math.max(0, Math.min(1, (py - at.y) / at.h));
    scale = scale && Math.max(low, Math.min(high, scale));
    zoom.scale = !scale || Math.abs(scale / fit - 1) < .01 ? null : scale;
    const real = (zoom.scale ?? fit) / devicePixelRatio, w = photo.width * real, tall = photo.height * real;
    zoom.x = partX + (stage.clientWidth / 2 - px) / w;
    zoom.y = partY + ((stage.clientHeight - LABEL_ROOM) / 2 - py) / tall;
    lay();
  };
  const move = (x, y) => { zoom.x -= x / at.w; zoom.y -= y / at.h; lay(); };
  const spot = (event) => { const box = stage.getBoundingClientRect(); return [event.clientX - box.left, event.clientY - box.top]; };

  const slider = h('input', { type: 'range', min: 0, max: 1, step: .001, title: 'Zoom', 'aria-label': 'Zoom', oninput: () => to(low * (high / low) ** slider.value) }), percent = h('output');
  const bar = h('.zoom', { role: 'group', 'aria-label': 'Zoom' }, slider, percent, button('Fit', () => to(null), 'button', { title: 'Show the whole photo' }), button('100%', () => to(1), 'button', { title: 'Show every pixel of the photo' }));

  let from = null, moved = false;
  stage.addEventListener('pointerdown', (event) => {
    moved = false;
    if (loose && !event.button && event.isPrimary && !event.target.closest('.typing, .sheet, .looking:not(.done)')) from = [event.clientX, event.clientY];
  });
  stage.addEventListener('pointermove', (event) => {
    if (!from || !event.isPrimary) return;
    if (!event.buttons) { from = null; return; } // let go outside the window
    const x = event.clientX - from[0], y = event.clientY - from[1];
    if (!moved && Math.hypot(x, y) < 4) return; // still a click, perhaps on a face
    if (!moved) { moved = true; stage.setPointerCapture(event.pointerId); stage.classList.add('held'); }
    from = [event.clientX, event.clientY];
    move(x, y);
  });
  for (const end of ['pointerup', 'pointercancel']) stage.addEventListener(end, () => { from = null; stage.classList.remove('held'); });
  stage.addEventListener('click', (event) => { if (moved) { event.preventDefault(); event.stopPropagation(); moved = false; } }, true);
  stage.addEventListener('dblclick', (event) => { if (!event.target.closest('button, .tag, .sheet, .looking:not(.done)')) to(zoom.scale ? null : fit < .99 ? 1 : fit * 2, ...spot(event)); });
  // Pinching on a trackpad, or the wheel with Control, zooms. Without it the wheel moves a photo that is larger than its room.
  stage.addEventListener('wheel', (event) => {
    if (!event.ctrlKey && !loose) return;
    event.preventDefault();
    const step = event.deltaMode ? 20 : 1;
    if (event.ctrlKey) to((zoom.scale ?? fit) * Math.exp(-Math.max(-50, Math.min(50, event.deltaY * step)) / 100), ...spot(event));
    else move(-event.deltaX * step, -event.deltaY * step);
  }, { passive: false });
  // Brings a face or a name box that gets the cursor into sight.
  stage.addEventListener('focusin', (event) => {
    if (!loose || !event.target.matches(':focus-visible')) return;
    const box = (event.target.closest('.typing') ?? event.target).getBoundingClientRect(), room = stage.getBoundingClientRect();
    const shift = (start, end, first, last) => (start < first ? first - start : end > last ? Math.max(last - end, first - start) : 0);
    const x = shift(box.left, box.right, room.left, room.right), y = shift(box.top, box.bottom, room.top, room.bottom);
    if (x || y) move(x, y);
  });
  new ResizeObserver(lay).observe(stage);
  return { stage, bar };
}

function bigView() {
  const { stage, bar } = isVideo(state.photo) ? { stage: videoStage(state.photo), bar: '' } : zoomable(state.photo), under = () => h('.row', {}, bar, missingFaces(state.photo));
  if (onUnnamed() && state.queue) {
    const place = state.queue.indexOf(state.photo.id);
    const once = (action) => (event) => { event.target.disabled = true; return attempt(action).finally(() => { event.target.disabled = false; }); };
    return h('.big', {}, h('.row', {}, button(state.fromPeople ? 'Back to People' : 'Back to photos', stopGoing), h('span.muted.grow', {}, `${(place + 1).toLocaleString()} of ${state.queue.length.toLocaleString()}`),
      button('Details', () => $('.right').classList.add('open'), 'button.phone'), boxesButton(state.photo),
      button('Previous', once(() => open(state.queue[place - 1])), 'button', { disabled: place < 1 }), button('Next', once(nextUnnamed), 'button.primary')), stage, under());
  }
  const step = (by) => async () => {
    // From the one that was asked for last, so that every quick click counts.
    const at = state.photos.findIndex((p) => p.id === (state.wanted ?? state.photo.id)), next = at >= 0 && state.photos[at + by];
    if (next) await open(next.id);
  };
  const at = state.photos.findIndex((p) => p.id === state.photo.id);
  return h('.big', {}, h('.row', {}, button('Back to photos', () => { state.big = false; renderMain(); showChosen(); }), h('span.grow'),
    button('Details', () => $('.right').classList.add('open'), 'button.phone'), boxesButton(state.photo), button('Previous', step(-1), 'button', { disabled: at < 1 }), button('Next', step(1), 'button', { disabled: at < 0 || at >= state.photos.length - 1 })),
  stage, under());
}

// ---- dates ----------------------------------------------------------------

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

// A date editor. `value()` returns the date, and `preview` may add a line about it. A birth date has no season or time,
// and without a `timeLabel` there is no time either.
function dateEditor(start, preview, birth, timeLabel = 'Time, if known') {
  const now = { k: 'day', y: '', m: 6, d: 1, s: 7, t: '', to: '', ...start }, fields = h('.row', { style: 'align-items: flex-end' }), note = h('p.small.muted.wrap', { 'aria-live': 'polite' }), choices = h('.choices');
  let turn = 0;
  const value = () => { const { k, y, m, d, s, t } = now; return { k, y: +y, ...(k === 'day' ? { m: +m, d: +d, t } : k === 'month' ? { m: +m } : k === 'season' ? { s: +s } : k === 'range' ? { to: +now.to } : {}) }; };
  const say = async () => {
    const mine = ++turn;
    if (![now.y, ...(now.k === 'range' ? [now.to] : [])].every((y) => /^\d{4}$/.test(String(y)))) { note.textContent = 'Enter a four-digit year.'; return; }
    note.textContent = '';
    if (!preview) return;
    const text = await preview(value()).catch((e) => e.message);
    if (mine === turn) note.textContent = text;
  };
  const control = (key, text, node, width) => { node.id = 'date-' + key; node.value = now[key]; node.classList.add('field'); node.addEventListener('input', () => { now[key] = node.value; say(); }); return h('label', { style: `flex: ${width}` }, text, node); };
  const options = (pairs) => h('select', {}, pairs.map(([v, text]) => h('option', { value: v }, text)));
  const draw = () => {
    choices.replaceChildren(...[['day', 'Exact day'], ['month', 'Month'], ['season', 'Season'], ['year', 'Year'], ['about', 'About a year'], ['range', 'Range of years']].filter(([k]) => !birth || k !== 'season').map(([k, text]) => h('button', { type: 'button', 'aria-pressed': String(k === now.k), onclick: () => { now.k = k; draw(); } }, text)));
    fields.replaceChildren(...[
      now.k === 'season' && control('s', 'Season', options([[1, 'Winter'], [4, 'Spring'], [7, 'Summer'], [10, 'Fall']]), '1 1 110px'),
      ['day', 'month'].includes(now.k) && control('m', 'Month', options(MONTHS.map((name, i) => [i + 1, name])), '1 1 110px'),
      now.k === 'day' && control('d', 'Day', h('input', { inputMode: 'numeric', maxLength: 2 }), '0 1 64px'),
      control('y', now.k === 'range' ? 'First year' : 'Year', h('input', { inputMode: 'numeric', maxLength: 4 }), '0 1 84px'),
      now.k === 'range' && control('to', 'Last year', h('input', { inputMode: 'numeric', maxLength: 4 }), '0 1 84px'),
      now.k === 'day' && !birth && timeLabel && control('t', timeLabel, h('input', { type: 'time' }), '0 1 130px')].filter(Boolean));
    say();
  };
  draw();
  return { node: h('.stack', {}, choices, fields, note), value };
}

// ---- places ---------------------------------------------------------------

// Coordinates the way maps, phones and GPS devices write them, such as "39.75895, -84.19161", "39.75895° N, 84.19161° W",
// "39°45'32.2"N 84°11'29.8"W" or "N 39 45.537 W 84 11.497". Gives null for anything else, and false if there is no such
// spot on the map.
function coordinates(text) {
  const plain = text.replace(/[−–]/g, '-').replace(/[º˚]/g, '°').replace(/[′’‘ʹ]/g, "'").replace(/[″”“ʺ]|''/g, '"')
    .replace(/\b(latitude|longitude|lat|long|lon|lng)\b\.?\s*[:=]?/gi, ' ').replace(/^[\s([]+|[\s)\],;.]+$/g, '');
  const half = (part) => {
    const found = /^([NSEW])?\s*([-+]?\d{1,3}(?:\.\d+)?)(?:(?:\s*°\s*|\s+)(\d{1,2}(?:\.\d+)?)(?:(?:\s*'\s*|\s+)(\d{1,2}(?:\.\d+)?)\s*"?|\s*'?))?\s*°?\s*([NSEW])?$/i.exec(part.trim());
    if (!found) return null;
    const [, before, degrees, minutes, seconds, after] = found, side = (before || after || '').toUpperCase();
    if ((before && after) || (minutes && degrees.includes('.')) || (seconds && minutes.includes('.')) || minutes >= 60 || seconds >= 60) return null;
    const size = Math.abs(degrees) + (minutes || 0) / 60 + (seconds || 0) / 3600;
    return { side, value: +(/[SW]/.test(side) || (!side && degrees.startsWith('-')) ? -size : size).toFixed(6) };
  };
  // Where the first half can end: at a comma, after or before the letters, before the second degrees, or at a space.
  for (const split of [/^([^,;]+)[,;]([^,;]+)$/, /^([^NSEW]+[NSEW])([^NSEW]+[NSEW])$/i, /^([NSEW][^NSEW]+)([NSEW][^NSEW]+)$/i, /^(.+?)\s+([-+]?\d+(?:\.\d+)?\s*°.*)$/, /^(\S+)\s+(\S+)$/]) {
    let [a, b] = (split.exec(plain) || []).slice(1).map(half);
    if (!a || !b) continue;
    if (/[EW]/.test(a.side) || /[NS]/.test(b.side)) [a, b] = [b, a];
    if (/[EW]/.test(a.side) || /[NS]/.test(b.side)) return null;
    if (Math.abs(a.value) <= 90 && Math.abs(b.value) <= 180) return { lat: a.value, lon: b.value };
    return /[.°]/.test(plain) ? false : null; // two whole numbers can be something else, such as "100 N 200 W"
  }
  return null;
}
const OFF_MAP = 'There is no such spot on the map. Coordinates start with the latitude, from -90 to 90, such as 39.75895, -84.19161.';

// Whether text is an address, with a number or a street, and not just a name.
const isAddress = (text) => /\p{L}/u.test(text) && (/\d/.test(text) || /\b(street|ave|avenue|rd|road|ln|lane|dr|drive|blvd|boulevard|hwy|highway|court|ct|circle)\b|\bst\b\.?\s*(,|$)/i.test(text));

let leaflet;
// The library that shows a map to move around, which is only fetched when somebody opens one.
const loadLeaflet = () => (leaflet ??= new Promise((ready, failed) => {
  const script = h('script', { src: 'leaflet/leaflet.js', onload: () => ready(window.L), onerror: () => { leaflet = null; script.remove(); failed(new Error('The map could not be loaded.')); } });
  document.head.append(h('link', { rel: 'stylesheet', href: 'leaflet/leaflet.css' }), script);
}));

// The two kinds of map to put a pin on. Both give the same few functions, call `moved` when there is a pin or it moves,
// and `failed` with what went wrong.
async function openStreetMap(view, { lat, lon, zoom, moved, failed }) {
  const L = await loadLeaflet(), map = L.map(view, { worldCopyJump: true }).setView([lat, lon], zoom);
  let marker = null;
  const plain = (at) => { const { lat, lng } = at.wrap(); return { lat, lon: lng }; };
  const put = (place) => {
    if (marker) marker.setLatLng([place.lat, place.lon]);
    else marker = L.marker([place.lat, place.lon], { draggable: true, autoPan: true, title: 'The pin', alt: 'The pin', icon: L.divIcon({ className: 'map-pin', iconSize: [30, 42], iconAnchor: [15, 41], html: '<svg viewBox="-10 -24 20 25" aria-hidden="true"><path d="M0 0C-3-6-8-9-8-14A8 8 0 1 1 8-14C8-9 3-6 0 0Z"/><circle cy="-14" r="2.8"/></svg>' }) }).addTo(map).on('dragend', moved);
    moved();
  };
  // OpenStreetMap wants to know which site shows its map.
  L.tileLayer(state.library.map.tiles, { maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin', attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap</a> contributors' })
    .on('tileerror', () => failed('Parts of the map could not be loaded. Check the internet connection.')).addTo(map);
  map.on('click', (event) => put(plain(event.latlng)));
  return { show: (place, near) => map.setView([place.lat, place.lon], near, { animate: false }), put, middle: () => plain(map.getCenter()), pin: () => marker && plain(marker.getLatLng()), close: () => map.remove() };
}

async function googleMap(view, options) {
  const frame = h('iframe', { src: 'google-map.html', title: 'Map' });
  await new Promise((loaded) => { frame.addEventListener('load', loaded, { once: true }); view.append(frame); });
  return frame.contentWindow.openMap({ ...options, key: state.library.map.google });
}

// The search box above a map. `map()` gives the map when it is open, and `failed` is called with what went wrong.
function mapSearch(map, failed) {
  const find = h('input.field', { type: 'search', maxLength: 100, autocomplete: 'off', placeholder: 'Go to a town, place or coordinates', 'aria-label': 'Go to a town, place or coordinates' }), results = h('.results');
  let timer, turn = 0;
  find.addEventListener('input', () => {
    const mine = ++turn, q = find.value.trim();
    clearTimeout(timer);
    if (q.length < 2) return results.replaceChildren();
    const spot = coordinates(q);
    if (spot === false) return results.replaceChildren(h('p.small.muted.wrap', {}, OFF_MAP));
    if (spot) return results.replaceChildren(h('button', { type: 'button', onclick: () => { if (!map()) return; find.value = ''; results.replaceChildren(); map().show(spot, 16); map().put(spot); } }, `Put the pin at ${spot.lat}, ${spot.lon}`));
    timer = setTimeout(async () => {
      const found = await api('GET', '/places?' + new URLSearchParams({ q })).catch((error) => { failed(error.message); return null; });
      if (mine !== turn || !found) return;
      const go = (p) => { find.value = ''; results.replaceChildren(); map()?.show(p, p.used ? 16 : 13); }, spots = found.filter((p) => p.lat !== null).slice(0, 6);
      results.replaceChildren(...(spots.length ? spots.map((p) => h('button', { type: 'button', onclick: () => go(p) }, p.label)) : [h('p.small.muted', {}, 'No town or place with that name')]));
    }, 200);
  });
  find.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); results.querySelector('button')?.click(); } });
  return { node: h('.goto', {}, find, results), stop: () => { clearTimeout(timer); turn = -1; } };
}

// Where a map opens: at the pin so far, or else where most photos are.
function mapStart(start, zoom = 16) {
  const most = state.library.places.filter((p) => p.lat !== null).sort((a, b) => b.count - a.count)[0];
  return start ? { ...start, zoom } : most ? { lat: most.lat, lon: most.lon, zoom: 9 } : { lat: 39, lon: -96, zoom: 4 };
}
const openMap = (...options) => (state.library.map.google ? googleMap : openStreetMap)(...options);

// A map to put a pin on. `start` is the pin so far, and `address` the address that it can keep. Gives the new pin and
// whether to keep the address, or null if the box was closed.
function pinOnMap(start, address) {
  return new Promise((done) => {
    const box = h('dialog.pin-map', { 'aria-label': 'Put a pin on the map' }), view = h('div.canvas'), hint = h('p.small.muted.wrap', { 'aria-live': 'polite' }, 'Opening the map…');
    const keep = address && h('label.check', {}, h('input', { type: 'checkbox', checked: true }), `Keep the address “${address}”`);
    let map = null, result = null;
    const use = button('Use this pin', () => { const { lat, lon } = map.pin(); result = { lat: +lat.toFixed(6), lon: +lon.toFixed(6), keep: Boolean(keep && keep.firstChild.checked) }; box.close(); }, 'button.primary', { disabled: true });
    const middle = button('Pin the middle of the map', () => map.put(map.middle()), 'button', { disabled: true });
    const moved = () => { hint.textContent = 'Drag the pin, or click another spot, to move it.'; use.disabled = false; }, failed = (text) => { hint.textContent = text; }, search = mapSearch(() => map, failed);
    box.append(h('.stack', {}, h('.spread', {}, h('h2', {}, 'Put a pin on the map'), button('Close', () => box.close(), 'link')), search.node, view, hint, keep || '', h('.row', {}, use, middle)));
    box.addEventListener('close', () => { search.stop(); map?.close(); box.remove(); done(result); });
    document.body.append(box);
    box.showModal();
    openMap(view, { ...mapStart(start), moved, failed }).then((opened) => {
      if (!box.isConnected) return opened.close();
      map = opened;
      middle.disabled = false;
      if (start) map.put(start);
      else hint.textContent = 'Move the map to where the photo was taken and click the spot.';
    }).catch((error) => failed(error.message));
  });
}

// A place editor: a pin, from an address, a town or coordinates, and a name, or both from a place used before. `value()`
// returns the place, after looking up an address that nobody chose yet, and `said()` what was found for it. The address
// is kept beside the name, which is only what people call the place.
function placeEditor(start) {
  let pin = start && start.lat !== null ? { lat: start.lat, lon: start.lon } : null, timer, turn = 0;
  // Places from before the address was kept apart have it as their name.
  const HOUSE = /^\d+\w?\s/, old = !start?.address && HOUSE.test(start?.name || '');
  let area = start?.area, shown = {}, address = (old ? start.name : start?.address) || '', addressed = address || null, said = ''; // the list, the address of the pin, what was looked up, and what was found
  const results = h('.results'), note = h('p.small.muted.wrap', { 'aria-live': 'polite' });
  const where = h('input.field', { id: 'place-where', value: address || (exact(start) && !start.also ? `${start.lat}, ${start.lon}` : exact(start) ? '' : start?.pin || ''), maxLength: 200, autocomplete: 'off', placeholder: '412 Maple St, Dayton, Ohio' });
  const name = h('input.field', { id: 'place-name', value: (!old && start?.name) || '', maxLength: 200, autocomplete: 'off', placeholder: "Grandma's house" });
  const pick = (place) => {
    pin = place.lat === null ? null : { lat: place.lat, lon: place.lon };
    address = place.address || '';
    area = place.area;
    where.value = addressed = address || (place.pin.startsWith('Near ') ? `${place.lat}, ${place.lon}` : place.pin);
    if (place.used) name.value = place.name;
    said = '';
    results.replaceChildren();
    note.textContent = '';
    // A place used before is complete, so saving is next.
    (place.used ? node.closest('section, .card, dialog').querySelector('.primary') : where).focus();
  };
  const look = async (mine, q) => {
    const found = await api('GET', '/places?' + new URLSearchParams({ q })).catch((e) => { note.replaceChildren(...errorText(e)); });
    if (mine !== turn || !found) return;
    const used = found.filter((p) => p.used && (q || p.name !== start?.name || p.pin !== start?.pin)), towns = found.filter((p) => !p.used);
    if (q) shown = { q, used, towns };
    const group = (heading, list) => (list.length ? [h('p.small.muted', {}, heading), ...list.map((p) => h('button', { type: 'button', onclick: () => pick(p) }, p.label,
      p.used && h('span.small.muted', {}, [p.name && p.address, pinText(p), plural(p.used, 'photo')].filter(Boolean).join(', '))))] : []);
    results.replaceChildren(...group('Used before', used), ...group('Towns', towns),
      ...(q.length > 3 && /\p{L}/u.test(q) ? [h('p.small.muted', {}, 'Address'), h('button', { type: 'button', onclick: () => attempt(() => lookUp(q)) }, `Look up “${q}”`, state.library.lookup && h('span.small.muted', {}, 'Asks OpenStreetMap and the U.S. Census Bureau'))] : []));
    note.textContent = pin && !where.value ? `The pin is at ${pin.lat}, ${pin.lon}. Enter an address or coordinates to move it there.` : '';
  };
  // Takes an address with the pin that was found for it.
  const HOW = { house: 'The pin is on this address', estimated: 'The pin is about where this number is on the street', street: 'The pin is on the street, because the house was not found', place: 'The pin is on', town: 'The pin is in the middle of' };
  const take = (choice, problem) => {
    pin = choice.lat === null ? null : { lat: choice.lat, lon: choice.lon };
    // Without a pin, words that are not an address are just what the place is called.
    const called = choice.how === 'none' && !name.value.trim() && !isAddress(choice.name);
    address = called ? '' : choice.name;
    area = choice.area;
    if (called) name.value = choice.name;
    results.replaceChildren();
    said = [problem, choice.how === 'none' ? 'It has no pin.' : `${HOW[choice.how]}${['town', 'place'].includes(choice.how) ? '' : ':'} ${choice.where}.`].filter(Boolean).join(' ');
    note.replaceChildren(said,
      ['house', 'street', 'place'].includes(choice.how) ? h('span', {}, ' Found with ', h('a', { href: 'https://www.openstreetmap.org/copyright', target: '_blank', rel: 'noreferrer' }, '© OpenStreetMap'), ' data.') : '');
    addressed = where.value;
  };
  // Finds the pin of what is typed. True if there was one answer, which is then taken.
  const lookUp = async (q, online = true) => {
    const mine = ++turn;
    clearTimeout(timer);
    results.replaceChildren();
    note.textContent = online ? 'Looking up the address…' : '';
    const { choices, problem } = await api('POST', '/places/address', { text: q, online }).catch((e) => { if (mine === turn) note.replaceChildren(...errorText(e)); throw e; });
    if (mine !== turn) throw new Error('The place was changed meanwhile. Save again.');
    if (choices.length === 1) { take(choices[0], problem); return true; }
    note.textContent = [problem, 'Choose which one you mean.'].filter(Boolean).join(' ');
    results.replaceChildren(...choices.map((c) => h('button', { type: 'button', onclick: () => take(c, problem) }, c.where, h('span.small.muted', {}, { house: 'This address', estimated: 'About where this number is', street: 'The street', town: 'The middle of the town' }[c.how]))));
    return false;
  };
  where.addEventListener('input', () => {
    const mine = ++turn;
    clearTimeout(timer);
    const spot = coordinates(where.value);
    pin = spot || null;
    address = '';
    area = null;
    addressed = null;
    results.replaceChildren();
    note.replaceChildren(...(pin ? [`The pin goes on ${pin.lat}, ${pin.lon}. `, mapLink(pin)] : spot === false ? [OFF_MAP] : []));
    const q = where.value.trim();
    if (!pin && spot !== false && q.length !== 1) timer = setTimeout(() => look(mine, q), 200);
  });
  where.addEventListener('paste', (event) => { // an address on several lines
    const text = event.clipboardData.getData('text').trim();
    if (!/[\r\n]/.test(text)) return;
    event.preventDefault();
    where.setRangeText(text.split(/[\s,]*[\r\n]+\s*/).join(', '), where.selectionStart, where.selectionEnd, 'end');
    where.dispatchEvent(new Event('input'));
  });
  where.addEventListener('keydown', (event) => { if (event.key === 'Enter' && isAddress(where.value) && !pin && coordinates(where.value) !== false) { event.preventDefault(); attempt(() => lookUp(where.value.trim())); } });
  // Uses what was typed but not chosen: a place in the list with just that name, an address, or else a name.
  const settle = async (q) => {
    if (shown.q !== q) { clearTimeout(timer); await look(++turn, q); }
    const { used = [], towns = [] } = shown.q === q ? shown : {}, same = used.filter((p) => p.label.toLowerCase() === q.toLowerCase());
    if (same.length === 1) return pick(same[0]);
    if (isAddress(q)) { if (!await lookUp(q)) throw new Error('Choose which address you mean.'); return; }
    if (towns.length === 1 && (!used.length || q.includes(',')) && `${q} `.replace(',', ' ').toLowerCase().startsWith(towns[0].label.split(',')[0].toLowerCase() + ' ')) return pick(towns[0]);
    if (used.length || towns.length) throw new Error('Choose a place from the list, or put the name in the field below it.');
    if (!await lookUp(q, false)) take({ name: q, lat: null, lon: null, how: 'none' });
  };
  const value = async () => {
    const q = where.value.trim();
    if (!pin && coordinates(q) === false) throw new Error(OFF_MAP);
    if (q && !pin && addressed !== where.value) await settle(q);
    if (!pin && !address && !name.value.trim()) throw new Error('Enter an address, a town or a name.');
    return { name: name.value, address, area, lat: pin?.lat ?? null, lon: pin?.lon ?? null };
  };
  const byMap = state.library.map && button('Find it on a map', () => attempt(async () => {
    const typed = where.value.trim(), known = address || (isAddress(typed) && coordinates(typed) === null ? typed : ''), spot = await pinOnMap(pin, known);
    if (!spot) return;
    clearTimeout(timer);
    turn += 1;
    pin = { lat: spot.lat, lon: spot.lon };
    if (spot.keep && known !== address) area = null; // it was never looked up
    address = spot.keep ? known : '';
    if (!spot.keep) area = null;
    where.value = addressed = address || `${pin.lat}, ${pin.lon}`;
    said = '';
    results.replaceChildren();
    note.textContent = 'Using the pin that you put on the map. Save to keep it.';
  }), 'button', { style: 'align-self: flex-start' });
  look(turn, '');
  const node = h('.stack', {}, labelled('Address, town or place used before, or coordinates', where), byMap || '', results, note, labelled('Name, if you want one', name));
  return { node, value, said: () => said };
}

// Whether a pin is on a spot of its own, and not just in the middle of a town.
const exact = (place) => (place?.lat ?? null) !== null && (!place.pin || /^(Near |-?\d)/.test(place.pin));
// Google Maps with a pin on these coordinates. It chooses itself how close to show them.
const googleMaps = (spot) => `https://www.google.com/maps/search/?${new URLSearchParams({ api: 1, query: `${spot.lat},${spot.lon}` })}`;
const mapLink = (place) => place.lat !== null && h('a.link', { href: googleMaps(place), target: '_blank', rel: 'noreferrer' }, 'Open map');
// What to say about a pin. With an exact address there is nothing to add, and without one only the closest town is known.
const onlyNear = (place) => !place.address && place.pin.startsWith('Near ') && (place.label ?? place.name) === place.pin;
const pinText = (place) => (onlyNear(place) ? 'No address yet, so this is the closest town' : place.central && (place.label ?? place.name) !== place.pin ? `Pin in the middle of ${place.pin}` : '');
const placeDetail = (place) => [place.name && place.address, exact(place) && !place.address && place.label !== `${place.lat}, ${place.lon}` && `${place.lat}, ${place.lon}`, pinText(place)].filter(Boolean).map((text) => h('p.small.muted.wrap', {}, text));

// Google's satellite pictures around a pin, in a part that opens and closes. Whether it is open is remembered in this
// browser, and closed it asks Google for nothing. This is the Maps Embed API, which is free however often it is shown.
function satellite(place) {
  const map = state.library.map, list = 'satellite map';
  if (place.lat === null || !map || (!map.google && !isOwner())) return '';
  const inside = h('div', { id: 'satellite' }), fold = h('button.link.fold', { type: 'button', 'aria-controls': 'satellite', onclick: () => { localStorage.setItem('open ' + list, isOpen(list, 'yes') ? 'no' : 'yes'); show(); } }, h('span.name', {}, 'Satellite map'));
  const show = () => {
    const open = isOpen(list, 'yes');
    fold.setAttribute('aria-expanded', String(open));
    inside.replaceChildren(...(!open ? [] : [map.google
      ? h('iframe', { title: `Satellite map of ${place.label}`, loading: 'lazy', allowfullscreen: '', referrerpolicy: 'strict-origin-when-cross-origin', // Google checks which site uses the key
        src: `https://www.google.com/maps/embed/v1/place?${new URLSearchParams({ key: map.google, q: `${place.lat},${place.lon}`, zoom: exact(place) || place.address && !place.central ? 18 : 13, maptype: 'satellite' })}` })
      : h('p.small.muted.wrap', {}, 'This needs a key for Google Maps in the settings of the app, as GOOGLE_MAPS_KEY. The README says how to get one. Only you see this message.')]));
  };
  show();
  return h('div.satellite', {}, fold, inside);
}

function placeSection(photo, pending) {
  const editing = state.edit?.place, place = photo.location, editor = editing && placeEditor(place);
  const save = () => (isOwner() ? act(async () => api('POST', '/photos/change', { ids: [photo.id], location: await editor.value() }), () => `Place saved to the photo. ${editor.said()}`.trim())
    : act(async () => api('POST', `/photos/${photo.id}/suggestions/location`, { value: await editor.value() }), SAVED));
  const remove = () => (isOwner() ? act(() => api('POST', '/photos/change', { ids: [photo.id], clear_location: true }), 'The place was removed.')
    : act(() => api('POST', `/photos/${photo.id}/suggestions/location`, { value: null }), SAVED));
  return h('section' + (editing ? '.editing' : ''), {}, h('.spread', {}, h('h3', {}, 'Place'), !editing && maySuggest() && h('span.row', { style: 'gap: 14px' }, button(place ? 'Change' : 'Set place', () => edit({ place: true }), 'link'),
    isOwner() && button('Find location', () => findLocation(photo), 'link', { title: 'Ask Claude where this photo was taken' }), place && button('Remove', remove, 'link', { 'aria-label': 'Remove place' }))),
    place ? h('div', {}, h('p.value.wrap', {}, place.label), placeDetail(place), mapLink(place)) : h('p.value', {}, 'No place yet'),
    place && satellite(place),
    waitingFor(photo, pending, 'location', (s) => (s.value ? s.label : 'no place')),
    editing && editor.node, editing && h('.row', {}, button(`Save to ${kindOf(photo)}`, save, 'button.primary'), button('Cancel', () => edit(null))));
}

// ---- asking Claude for the place --------------------------------------------

const kmBetween = (a, b) => 111.2 * Math.hypot(a.lat - b.lat, (((a.lon - b.lon + 540) % 360) - 180) * Math.cos(a.lat * Math.PI / 180));
const bearing = (a, b) => (Math.atan2((((b.lon - a.lon + 540) % 360) - 180) * Math.cos(a.lat * Math.PI / 180), b.lat - a.lat) * 180 / Math.PI + 360) % 360;

// How to look around in Street View so that it shows what the photo does. `from` is where Google's camera was, which is
// seldom just where the photographer stood, so it is turned and zoomed towards the same thing. `camera` is what Claude
// said about the photo, or null, and then it looks at the pin.
function sameView(camera, from, pin) {
  const round = (number) => Math.round(number * 10) / 10, rad = Math.PI / 180;
  if (!camera) return { heading: round(kmBetween(from, pin) > .01 ? bearing(from, pin) : 0), pitch: 0, fov: 90 };
  const now = camera.at ? kmBetween(from, camera.at) : 0, then = camera.at ? kmBetween(camera, camera.at) : 0;
  // From close by, a small mistake in where something is would turn the view far away from it.
  if (now < .03 || then < .03) return { heading: camera.heading, pitch: camera.pitch, fov: camera.width };
  const width = 2 * Math.atan(Math.tan(camera.width * rad / 2) * then / now) / rad;
  return { heading: round(bearing(from, camera.at)), pitch: camera.pitch, fov: round(Math.max(20, Math.min(100, width))) };
}

const SURE = { sure: 'Claude is quite sure', likely: 'Claude thinks this is likely', guess: 'This is only a guess' };

// What the owner has to do once, before Claude can be asked.
const connectClaude = () => dialog('Connect Claude', h('p', {}, 'Claude can look at a photo and say when or where it was probably taken, or answer another question about it. PhotoCollab asks it with a key of your own Anthropic account, which is paid by use. A Claude subscription cannot be used for this.'),
  h('ol.steps', {}, h('li', {}, 'Sign in to the ', h('a.link', { href: 'https://platform.claude.com/', target: '_blank', rel: 'noreferrer' }, 'Claude Console'), ', add some credit, and make an API key.'),
    h('li', {}, 'In the settings of the app on your server, add the environment variable ', h('code', {}, 'ANTHROPIC_API_KEY'), ' with that key.'),
    h('li', {}, 'Save, so that the app restarts, and reload this page.')),
  h('p.small.muted', {}, 'The key stays on your server. Set a monthly spending limit in the Console, so that it cannot cost more than you want.'));

// Shows where Claude thinks a photo was taken, on a map where the owner can put the pin somewhere else. Nothing is saved
// until one of the two is chosen. An answer from before is shown again without asking.
function findLocation(photo) {
  if (!state.library.claude) return connectClaude();
  const path = `/photos/${photo.id}/find-location`, box = h('dialog.pin-map.find-location', { 'aria-label': 'Find location' });
  const told = h('.stack', { 'aria-live': 'polite' }), view = h('div.canvas'), where = h('p.small.muted.wrap', { 'aria-live': 'polite' }), error = h('p.error', { role: 'alert' });
  const hint = h('input.field', { id: 'location-hint', maxLength: 1000, autocomplete: 'off', placeholder: 'Our trip to the coast, or Uncle Ray lived nearby' });
  const name = h('input.field', { id: 'location-name', maxLength: 200, autocomplete: 'off' });
  let map = null, claude = null, spot = null, open = true; // what Claude found, and where the pin is now
  let answer = null, satellite = Boolean(state.library.map?.google), from = null, at = null; // all that Claude said, and where Street View opened and is now
  const list = 'street view', walking = () => Boolean(map?.street) && isOpen(list, 'yes');
  const beside = h('.stack.beside', { 'aria-live': 'polite' }), kinds = h('.row'), picture = h('img', { src: `/api/photos/${photo.id}/image`, alt: photo.description || photo.name });
  const say = (...text) => beside.replaceChildren(h('p.small.muted.wrap', {}, ...text));
  // Which map is shown, and whether Street View is beside it.
  const choose = (pressed) => {
    const one = (text, on, chosen) => button(text, () => { chosen(); choose(text); }, '', { 'aria-pressed': String(on) });
    const kind = (on) => () => { if (map.street) satellite = on; else if (on) elsewhere('satellite pictures'); else beside.replaceChildren(); };
    kinds.replaceChildren(h('.choices', { role: 'group', 'aria-label': 'Kind of map' }, one('Map', !satellite, kind(false)), one('Satellite', satellite, kind(true))),
      h('.choices', {}, one('Street View', walking(), () => { if (!map.street) return elsewhere('Street View'); localStorage.setItem('open ' + list, walking() ? 'no' : 'yes'); return look(true); })));
    if (pressed) [...kinds.querySelectorAll('button')].find((b) => b.textContent === pressed).focus();
    map.kind?.(satellite);
  };
  // What Claude said about the photographer, as long as the pin was not put somewhere else altogether.
  const stood = () => (answer?.camera && spot && (same() || kmBetween(spot, answer.camera) <= 2) ? { ...answer.camera, ...(same() ? {} : spot) } : null);
  const outside = (link, text) => h('a.link', { href: link, target: '_blank', rel: 'noreferrer' }, text);
  const elsewhere = (what) => {
    if (!spot) return say('Put a pin on the map first, or type coordinates above it.');
    const camera = stood(), start = camera || spot;
    return say(`To see ${what} here, the app needs a key for Google Maps, as GOOGLE_MAPS_KEY in its settings. The README says how to get one. `,
      what === 'Street View' ? outside(`https://www.google.com/maps/@?${new URLSearchParams({ api: 1, map_action: 'pano', viewpoint: `${start.lat},${start.lon}`, ...sameView(camera, start, spot) })}`, 'Open Street View in Google Maps')
        : outside(`https://www.google.com/maps/@?${new URLSearchParams({ api: 1, map_action: 'map', center: `${spot.lat},${spot.lon}`, zoom: 18, basemap: 'satellite' })}`, 'Open it in Google Maps'));
  };
  // Opens Street View close to where the photographer stood, or to the pin, looking the way that the photo does.
  // `both` moves the map so that the pin and Street View can both be seen.
  const look = async (both) => {
    from = at = null;
    if (!map.street) return;
    view.classList.toggle('both', walking());
    if (!walking()) { map.street.hide(); beside.replaceChildren(); return; }
    if (!spot) { map.street.hide(); view.classList.remove('both'); say('Put a pin on the map, and Street View opens beside it.'); return; }
    const camera = stood(), start = camera || spot, pin = spot;
    say('Looking for Street View…');
    try {
      const found = await map.street.look({ lat: start.lat, lon: start.lon }, (near, wide) => {
        // As wide as the pane, so that things are as large in it as in the photo above it.
        const { fov, ...way } = sameView(camera, near, pin), shown = Math.min(picture.clientWidth, picture.clientHeight * (photo.width || 4) / (photo.height || 3)) || wide;
        return { ...way, fov: camera ? Math.max(10, Math.min(120, 2 * Math.atan(Math.tan(fov * Math.PI / 360) * wide / shown) * 180 / Math.PI)) : fov };
      }, both && pin);
      if (found === undefined || !open) return;
      view.classList.toggle('both', Boolean(found));
      if (!found) { say('Google has no Street View within a kilometre of here. Click the map somewhere else to look there.'); return; }
      from = at = found;
      tell(camera, Math.round(kmBetween(found, start) * 1000));
    } catch (problem) { view.classList.remove('both'); map.street.hide(); say(problem.message); }
  };
  const pinHere = () => button('Pin the photo here', () => { map.put(at); }, 'button');
  const tell = (camera, away) => beside.replaceChildren(h('p.small.muted.wrap', {}, [!camera ? (answer && !('camera' in answer) ? 'Claude was asked before it also looked for the direction. Press Ask again for that. Until then Street View looks towards the pin.' : 'Which way the photo faces is not known here, so Street View looks towards the pin.')
    : `${{ sure: 'Street View looks the way that Claude is quite sure the photo faces', likely: 'Street View looks the way that the photo probably faces', guess: 'The direction of Street View is only a guess' }[camera.certainty]}${camera.facing ? `, towards ${camera.facing}` : ''}.`,
  away >= 15 && `The closest one is ${away} m (${Math.round(away * 3.281).toLocaleString()} ft) from ${!camera || !same() ? 'the pin' : 'where Claude thinks the photographer stood'}.`,
  'Walk around in it, or drag the yellow arrow on the map, to find where the photo was taken.'].filter(Boolean).join(' ')), h('.row', {}, pinHere()));
  // Somebody walked in Street View, or moved the arrow or the map.
  const walked = (now) => {
    if (!from) return;
    if (!now) { toast('There is no Street View there.'); return; }
    if (kmBetween(now, at) < .001) return;
    at = { lat: +now.lat.toFixed(6), lon: +now.lon.toFixed(6) };
    beside.replaceChildren(h('p.small.muted.wrap', {}, `Street View is now at ${at.lat}, ${at.lon}.`), h('.row', {}, pinHere(), button("Back to the photo's view", () => look(true), 'link')));
  };
  const same = () => Boolean(claude && spot && claude.lat === spot.lat && claude.lon === spot.lon);
  const moved = () => {
    const { lat, lon } = map.pin();
    spot = { lat: +lat.toFixed(6), lon: +lon.toFixed(6) };
    // Claude's name for the place does not go along to somewhere else.
    if (claude?.name && kmBetween(claude, spot) > 1) { if (name.value === claude.name) name.value = ''; } else if (claude && !name.value) name.value = claude.name;
    draw();
    if (!at || kmBetween(spot, at) > .002) look(same()); // unless it is already there
  };
  const failed = (text) => { error.textContent = text; };
  const draw = () => {
    use.textContent = same() ? 'Accept this place' : 'Use my pin';
    use.disabled = !spot;
    back.hidden = !claude || same();
    where.replaceChildren(...(spot ? [`${same() ? "Claude's pin" : 'Your pin'}: ${spot.lat}, ${spot.lon}. `, ...(same() ? [] : [h('a.link', { href: googleMaps(spot), target: '_blank', rel: 'noreferrer' }, 'Open in Google Maps'), '. ']), 'To move the pin, drag it or click the map.']
      : ['Move the map to where the photo was taken and click the spot, or type coordinates above it.']));
  };
  const use = button('Use my pin', () => {
    const place = same() ? { ...claude, name: name.value } : { name: name.value, ...spot };
    box.close();
    return act(() => api('POST', '/photos/change', { ids: [photo.id], location: place }), 'Place saved to the photo.');
  }, 'button.primary', { disabled: true });
  const back = button("Back to Claude's pin", () => { name.value = claude.name; map.show(claude, 13); at = null; map.put(claude); }, 'button', { hidden: true });
  const again = h('button.button', { type: 'submit' }, 'Ask again');
  const search = mapSearch(() => map, failed);
  const onlyCoordinates = () => { // in place of a map that is turned off or cannot be loaded
    let pin = null;
    const put = (at) => { pin = at; moved(); };
    view.hidden = true;
    return { none: true, show: put, put, pin: () => pin, close: () => {} };
  };

  const show = async (said) => {
    answer = said;
    const near = answer.within_km;
    claude = answer.place;
    spot = null;
    name.value = claude?.name || '';
    told.replaceChildren(...[claude ? h('strong.wrap', {}, claude.name || claude.address || `${claude.lat}, ${claude.lon}`) : h('strong', {}, 'Claude could not tell where this is'),
      claude?.address && claude.address !== claude.name && h('p.wrap', {}, claude.address),
      h('p.wrap', {}, answer.summary),
      claude && h('p.small.muted.wrap', {}, `${SURE[answer.certainty]}${near >= 1 ? `. The real spot can be about ${Math.round(near).toLocaleString()} km (${Math.max(1, Math.round(near / 1.609)).toLocaleString()} mi) from the pin` : ''}. `,
        h('a.link', { href: googleMaps(claude), target: '_blank', rel: 'noreferrer' }, 'Open in Google Maps'))].filter(Boolean));
    rest.hidden = settle.hidden = false;
    draw();
    const zoom = near <= .3 ? 16 : near <= 3 ? 14 : near <= 30 ? 10 : 7;
    if (map) { if (claude) map.show(claude, zoom); } else {
      const opened = state.library.map && await openMap(view, { ...mapStart(claude, zoom), kinds: false, moved, failed, walked }).catch((problem) => failed(problem.message));
      if (!open) return opened?.close();
      map = opened || onlyCoordinates();
      kinds.hidden = !opened;
      choose();
    }
    from = at = null;
    if (claude) map.put(claude);
    else if (map.pin()) moved(); // the pin that was put there before asking again
    else look();
  };
  // Waits for Claude's answer, which the server also keeps if this window is closed.
  const wait = async (now) => {
    error.textContent = '';
    again.disabled = use.disabled = true;
    told.replaceChildren(h('p', {}, 'Claude is looking at the photo. This can take a minute. If you close this, the answer is kept.'));
    try {
      while (now.running) {
        await new Promise((next) => { setTimeout(next, 1500); });
        if (!open) return;
        now = await api('GET', path);
      }
      if (now.problem) error.textContent = now.problem;
      told.replaceChildren();
      if (now.answer) await show(now.answer);
    } catch (problem) { told.replaceChildren(); error.replaceChildren(...errorText(problem)); }
    rest.hidden = settle.hidden = false;
    again.disabled = false;
    draw();
  };
  const ask = async () => { again.disabled = true; try { await wait(await api('POST', path, { hint: hint.value })); } catch (problem) { error.replaceChildren(...errorText(problem)); again.disabled = false; } };
  const rest = h('.stack', { hidden: true }, h('.above', {}, kinds, search.node), view,
    h('form.stack', { onsubmit: (event) => { event.preventDefault(); return ask(); } }, labelled('Something you know that can help Claude', hint), h('.row', {}, again)));
  const settle = h('.stack', { hidden: true }, beside, where, labelled('Name, if you want one', name), h('.row', {}, use, back));
  box.append(h('.stack', {}, h('.spread', {}, h('h2', {}, 'Find location'), button('Close', () => box.close(), 'link')),
    h('.asked', {}, h('.stack', {}, told, error, settle), picture), rest,
    h('p.small.muted', {}, `This sends ${isVideo(photo) ? 'one still picture from the video' : 'the photo'}, its date and what you type here to Anthropic, the maker of Claude, and is paid from your account there. Nothing is saved to the photo until you accept a place.`)));
  box.addEventListener('close', () => { open = false; search.stop(); map?.close(); box.remove(); });
  document.body.append(box);
  box.showModal();
  return attempt(async () => {
    const before = await api('GET', path);
    if (before.running || before.answer) return wait({ ...before, problem: null });
    return ask();
  });
}

// ---- asking Claude something else about a photo ------------------------------

const WHEN = 'When was this photo taken?';
const READY = [WHEN, 'What does the writing in this photo say?', 'What is happening in this photo?'];

// The questions that the owner asked about a photo, with Claude's answers, and a box for the next one. `first` is asked at
// once, unless there are answers already. A date in an answer is only saved to the photo when the owner chooses it.
function askClaude(photo, first) {
  if (!state.library.claude) return connectClaude();
  const path = `/photos/${photo.id}/questions`, box = h('dialog.ask-claude', { 'aria-label': 'Ask Claude' });
  const list = h('.answers-given', { 'aria-live': 'polite' }), error = h('p.error', { role: 'alert' });
  const input = h('textarea.field', { id: 'question', rows: 2, maxLength: 1000, placeholder: 'What kind of car is this, and from which years?',
    onkeydown: (event) => { // on a phone, Enter starts a new line
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229 || matchMedia('(pointer: coarse)').matches) return;
      event.preventDefault();
      if (!send.disabled) ask(input.value);
    } });
  const send = h('button.button.primary', { type: 'submit' }, 'Ask');
  const ready = READY.map((text) => button(text, () => ask(text), ''));
  let open = true;
  const accept = (date) => { box.close(); return act(() => api('POST', '/photos/change', { ids: [photo.id], date: date.value }), (r) => `Saved as ${r.path}.`); };
  const modify = (date) => {
    box.close();
    edit({ date: date.value });
    $('.right .editing')?.scrollIntoView({ block: 'nearest' });
  };
  const suggested = (date) => h('.card.suggested', {}, h('div', {}, h('strong', {}, date.label), h('p.small.muted', {}, SURE[date.certainty])),
    date.label === photo.date_label ? h('p.small.muted', {}, 'The photo has this date already.')
      : h('.row', {}, button('Use this date', () => accept(date), 'button.primary'), button('Change it first', () => modify(date))));
  const asked = (question) => h('p.question.wrap', {}, question);
  const draw = ({ answers, running, asked: now }) => {
    list.replaceChildren(...answers.map((one) => h('.stack.answer', {}, asked(one.question), h('p.wrap', {}, one.answer),
      one.clues.length > 0 && h('ul.stays', {}, one.clues.map((clue) => h('li.wrap', {}, clue))), one.date && suggested(one.date))),
      ...(running ? [h('.stack.answer', {}, asked(now), h('p.muted', {}, 'Claude is looking at the photo. This can take a minute. If you close this, the answer is kept.'))] : []));
    for (const one of [send, ...ready]) one.disabled = running;
    (running ? list.lastChild : [...list.children].at(-1))?.scrollIntoView({ block: 'nearest' });
  };
  // Waits for the answer, which the server also keeps if this window is closed.
  const wait = async (now) => {
    draw(now);
    while (now.running) {
      await new Promise((next) => { setTimeout(next, 1500); });
      if (!open) return;
      now = await api('GET', path);
      if (!now.running) draw(now);
    }
    error.textContent = now.problem || '';
    if (now.problem && !input.value && !READY.includes(now.asked)) input.value = now.asked; // to try again
  };
  const failed = (problem) => { for (const one of [send, ...ready]) one.disabled = false; error.replaceChildren(...errorText(problem)); };
  const ask = async (question) => {
    if (!question.trim()) return input.focus();
    for (const one of [send, ...ready]) one.disabled = true;
    error.textContent = '';
    try {
      const now = await api('POST', path, { question });
      if (question === input.value) input.value = '';
      await wait(now);
    } catch (problem) { failed(problem); }
  };
  box.append(h('.stack', {}, h('.spread', {}, h('h2', {}, 'Ask Claude'), button('Close', () => box.close(), 'link')),
    h('.sides', {}, h('.stack', {}, list, error, h('.choices', { role: 'group', 'aria-label': 'Ready questions' }, ready),
      h('form.stack', { onsubmit: (event) => { event.preventDefault(); return ask(input.value); } }, labelled('Your question about this photo', input), h('.row', {}, send)),
      h('p.small.muted', {}, `This sends ${isVideo(photo) ? 'one still picture from the video' : 'the photo'}, its date, and your questions with the answers to Anthropic, the maker of Claude, and is paid from your account there. Only you see the answers. Nothing is saved to the photo until you use a date.`)),
    h('img', { src: `/api/photos/${photo.id}/image`, alt: photo.description || photo.name }))));
  box.addEventListener('close', () => { open = false; box.remove(); });
  document.body.append(box);
  box.showModal();
  input.focus();
  return api('GET', path).then((now) => (first && !now.running && !now.answers.length ? ask(first) : wait({ ...now, problem: null }))).catch(failed);
}

// ---- photo details --------------------------------------------------------

const enlarge = (photo) => (isVideo(photo) ? button('Play', () => playVideo(photo.id), 'link') : button('Enlarge', () => showBig(photo.id), 'link'));

function renderDetails() {
  const pane = $('.right'), photo = state.photo, top = pane.scrollTop;
  waitForDetails();
  if (state.selecting && !state.big) { pane.replaceChildren(...selectedDetails()); pane.scrollTop = top; return; }
  // Without a photo this pane keeps its room, so that the photos beside it stay where they are.
  if (!photo && onAlbum() && state.album) {
    if (pane.querySelector('.photo')) pane.classList.remove('open');
    pane.replaceChildren(...albumDetails(state.album));
    pane.scrollTop = top;
    return;
  }
  if (!photo) { pane.classList.remove('open'); return pane.replaceChildren(h('p.muted.nothing', {}, 'Choose a photo to see its details here.')); }
  const pending = photo.suggestions.filter((s) => s.status === 'pending');
  const problems = photo.problems?.length > 0 && h('section.stack', { style: 'gap: 8px' }, h('h3', {}, 'Problems with this file'), photo.problems.map((one) => problemLine({ ...one, file: null })));
  const before = [...pane.childNodes], map = $('#satellite iframe');
  pane.append(...[
    h('.photo', {}, button('Back to photos', () => pane.classList.remove('open'), 'button.phone'),
      (isVideo(photo) ? (_, image) => h('.film', {}, image, h('button.play', { type: 'button', title: 'Play', 'aria-label': 'Play this video', onclick: () => playVideo(photo.id) }, '▶')) : withFaces)(photo, h('img', { src: `/api/photos/${photo.id}/image`, ...asFile(photo), width: photo.width, height: photo.height, style: 'width: auto; height: auto', alt: photo.description || photo.name })),
      h('.spread', { style: 'margin-top: 10px' }, h('strong.wrap', {}, photo.name), photo.deleted && enlarge(photo)),
      !photo.deleted && h('.row', { style: 'gap: 0 18px' }, enlarge(photo), isOwner() && button('Ask Claude', () => askClaude(photo), 'link', { title: 'Ask Claude something about this photo' }), !inAllPhotos() && button('Show in all photos', () => showInAll(photo.id), 'link'), state.library.similar && button('Find similar photos', () => attempt(() => findSimilar(photo.id)), 'link'), boxesButton(photo, 'link'), h('a.link', { href: `/api/photos/${photo.id}/file`, download: photo.name }, 'Download Full Quality'))),
    ...(photo.deleted ? [problems, deletedSection(photo)].filter(Boolean) : [
    h('.fields', {}, fileSection(photo), problems, isOwner() && pending.length > 0 && reviewSection(photo, pending), h('.column', {}, dateSection(photo, pending), momentSection(photo, pending), peopleSection(photo, pending)), placeSection(photo, pending), h('.column', {}, descriptionSection(photo, pending), talkSection('photo', photo)), isOwner() && h('.column', {}, sourceSection(photo), deleteSection(photo)))])]);
  // A map of the same spot moves along, where the browser can do that, so that it does not load again after every change.
  const next = [...pane.querySelectorAll('#satellite iframe')].at(-1);
  if (map && next && map !== next && map.src === next.src && next.parentNode.moveBefore) { next.parentNode.moveBefore(map, next); next.remove(); }
  for (const node of before) node.remove();
  pane.scrollTop = top;
}

function deletedSection(photo) {
  const done = async (text) => { await refresh(); toast(text); };
  return h('section', {}, h('h3', {}, 'Deleted'), h('p.muted', {}, [photo.date_label || 'No date yet', ...photo.people].join(', ')),
    h('.row', {}, button('Restore', () => attempt(async () => done(await restorePhotos([photo.id]))), 'button.primary'), button('Delete for good', () => eraseDialog([photo.id]), 'button.danger')));
}

const edit = (value) => {
  state.edit = value;
  renderDetails();
  if ($('.app.below')) $('.right .editing')?.scrollIntoView({ block: 'nearest' }); // another form that closed may have moved it
};
const act = (action, text) => attempt(async () => { const result = await action(); await refresh(); if (result?.task) return follow(result.task); toast(typeof text === 'function' ? text(result) : text, result?.changes ?? (result?.change ? [result.change] : undefined)); });
const wouldFile = (photo) => async (value) => 'Files as ' + (await api('POST', `/photos/${photo.id}/path`, { value })).path;

function reviewSection(photo, pending) {
  const others = (s) => (photo.faces.find((f) => f.id === s.face && !f.name)?.photos ?? 1) - 1;
  const decide = (s, approve, value) => act(() => api('POST', `/suggestions/${s.id}/decide`, { approve, value }), (r) => (approve
    ? s.kind === 'date' || s.kind === 'age' ? `Approved. Saved as ${r.path}.` : s.kind === 'location' ? (value ?? s.value ? 'Approved. The place is saved to the photo.' : 'Approved. The place was removed.') : s.kind === 'person' ? 'Approved. The name is saved to the photo.' : 'Approved. The description is saved to the photo.'
    : 'Ignored. The photo was not changed.'));
  const card = (s) => {
    const head = h('p.small.muted.row', {}, s.face && faceImage(s.face), `${s.by} ${{ date: 'set the date', age: 'said how old someone is', location: s.value ? 'set the place' : 'removed the place', person: 'tagged a person', description: 'wrote a description' }[s.kind]}`);
    if (state.edit?.id === s.id) {
      const editor = ['date', 'age'].includes(s.kind) ? dateEditor(s.kind === 'age' ? s.date : s.value, wouldFile(photo)) : s.kind === 'location' ? placeEditor(s.value) : null;
      const input = editor ? null : s.kind === 'person' ? nameInput({ id: 'edit-text', value: s.value, onkeydown: (event) => { if (event.key === 'Enter' && event.keyCode !== 229) { event.preventDefault(); approve(); } } }) : h('textarea.field', { id: 'edit-text', rows: 3, value: s.value });
      const approve = () => attempt(async () => decide(s, true, editor ? await editor.value() : input.value));
      return h('.card', { 'data-face': s.face }, head, editor ? editor.node : labelled(s.kind === 'person' ? 'Name' : 'Description text', input),
        h('.row', {}, button('Save and approve', approve, 'button.primary'), button('Cancel', () => edit(null))));
    }
    return h('.card', { 'data-face': s.face }, head, h('p.value.wrap', {}, s.kind === 'location' && !s.value ? 'No place' : s.label), s.kind === 'location' && s.value && [placeDetail(s.value), mapLink(s.value)], h('p.small.muted.wrap', {}, s.kind === 'date' ? `Files as ${s.path}` : s.kind === 'age' ? s.problem || ageResult(s) : s.kind === 'location' ? (s.value ? "Approving replaces the photo's place" : photo.location ? `Approving removes ${photo.location.label}` : 'This photo has no place now') : s.kind === 'person' ? s.everywhere && others(s) > 0 ? `Names the same face in ${others(s) + 1} photos` : 'Approving tags this person in the photo' : photo.description ? `Approving replaces: ${photo.description}` : 'Approving writes this into the photo'),
      h('.row', {}, button('Approve', () => decide(s, true), 'button.primary', { disabled: !!s.problem }), button(s.kind === 'age' ? 'Modify date' : 'Modify', () => edit({ id: s.id }), 'button', { disabled: s.kind === 'location' && !s.value }), button('Ignore', () => decide(s, false))));
  };
  const several = pending.length > 1 && !state.edit && !pending.some((s) => s.problem) && [['date', 'age'], ['location'], ['description']].every((kinds) => pending.filter((s) => kinds.includes(s.kind)).length < 2);
  return h('section.review', {}, h('h3', {}, 'Changes by users'), pending.map(card),
    several && button(`Approve all ${pending.length}`, () => act(() => api('POST', `/photos/${photo.id}/approve`, { ids: pending.map((s) => s.id) }), `Approved ${pending.length} changes.`)));
}

const withdraw = (s, text = 'Withdraw', done = 'Withdrawn.') => s.mine && button(text, () => act(() => api('DELETE', '/suggestions/' + s.id), done), 'link');

// What users see below something that they or another user changed: that it waits for the owner, or what the owner decided
// instead. Their own changes are already in the photo as they see it. With `each`, there can be several.
function waitingFor(photo, pending, kind, label, each) {
  if (isOwner()) return '';
  const lines = pending.filter((s) => s.kind === kind).map((s) => h('.row.pending', {}, !s.mine ? `${s.by} entered ${label(s)}, waiting for the owner` : each ? `${label(s)}: waiting for the owner` : 'Waiting for the owner', withdraw(s, 'Undo', 'Undone.')));
  const none = { date: 'no date', location: 'no place', description: 'none' }[kind];
  return [lines, photo.answers.filter((a) => a.kind === kind).map((a) => h('p.small.muted.wrap', {}, none ? `You entered ${a.asked || none}. The owner kept ${a.kept || none}.`
    : a.kept ? `You entered ${a.asked}. The owner made it ${a.kept}.` : `You entered ${a.asked}. The owner did not keep it.`))];
}

function dateSection(photo, pending) {
  const editing = state.edit?.date;
  const editor = editing && dateEditor(editing.k ? editing : photo.date, isOwner() ? wouldFile(photo) : null);
  const save = () => (isOwner() ? act(() => api('POST', '/photos/change', { ids: [photo.id], date: editor.value() }), (r) => `Saved as ${r.path}.`)
    : act(() => api('POST', `/photos/${photo.id}/suggestions/date`, { value: editor.value() }), SAVED));
  return h('section' + (editing ? '.editing' : ''), {}, h('.spread', {}, h('h3', {}, 'Date taken'), !editing && maySuggest() && h('span.row', { style: 'gap: 14px' }, button(photo.date ? 'Change' : 'Set date', () => edit({ date: true }), 'link'),
    isOwner() && button('Find date', () => askClaude(photo, WHEN), 'link', { title: 'Ask Claude when this photo was taken' }))),
    h('p.value', {}, photo.date_label || 'No date yet'),
    waitingFor(photo, pending, 'date', (s) => s.label),
    editing && editor.node, editing && h('.row', {}, button(`Save to ${kindOf(photo)}`, save, 'button.primary'), button('Cancel', () => edit(null)),
      isOwner() && photo.date && button('Remove date', () => act(() => api('POST', '/photos/change', { ids: [photo.id], clear_date: true }), 'The date was removed.'), 'button.danger')));
}

// What someone's age in a photo says about its date and about the others in it.
function ageResult({ date_label: label, path, ages }) {
  const others = Object.entries(ages).map(([name, age]) => `${name}: ${age}`);
  return [`Taken ${label[0].toLowerCase() + label.slice(1)}. Files as ${path}`, others.length && `Then also ${others.join(', ')}`].filter(Boolean).join('\n');
}

// Saves something about a person, keeping the dialog open if it is refused, and the person's card if that was open.
async function savePerson(box, error, put, text, undo) {
  const photo = state.photo?.id;
  try {
    await put();
    box.close();
    const open = state.edit;
    await refresh();
    if (open?.who && photo === state.photo?.id) edit(open);
    const said = typeof text === 'function' ? text() : text;
    toast(isOwner() ? said : SAVED, undo);
  } catch (x) { error.replaceChildren(...errorText(x)); }
}

// Asks for the day someone was `born` or `died`.
function lifeDialog(person, which) {
  const what = which === 'born' ? 'birth date' : 'death date', editor = dateEditor(person[which], null, true), error = h('p.error', { role: 'alert' });
  const put = (value) => api('PUT', `/people/${person.id}/${which}`, { [which]: value });
  const save = (value, text) => savePerson(box, error, () => put(value), text, () => put(person[which]));
  const box = dialog(which === 'born' ? `When was ${person.name} born?` : `When did ${person.name} die?`, editor.node, h('p.small.muted', {}, `${WHO_SEES()} It is not written into photos.`), error,
    h('.row', {}, button(`Save ${what}`, () => save(editor.value(), `Saved the ${what} of ${person.name}.`), 'button.primary'), person[which] && button('Remove', () => save(null, `Removed the ${what} of ${person.name}.`), 'button.danger')));
}

const WHO_SEES = () => (isOwner() ? 'Users see this too, unless you turned off family details for them.' : 'Others see it as done when the owner has approved it.');

// What someone can be to a person, in the order of relatives.py.
const KIN = { parent: 'Parent', child: 'Child', partner: 'Spouse or partner', sibling: 'Brother or sister', grandparent: 'Grandparent', grandchild: 'Grandchild', aunt: 'Aunt or uncle', niece: 'Niece or nephew', cousin: 'Cousin', friend: 'Friend' };

// The list of someone's relatives, to add to and remove from. `value()` also takes a name that was typed but not added yet.
function familyEditor(person, small) {
  let family = person.family.map(({ name, kind }) => ({ name, kind }));
  const list = h('.stack.relatives'), input = nameInput({ id: 'relative', ...(small && { placeholder: 'Name of a relative', 'aria-label': 'Name of a relative' }) });
  const kind = h('select.field', { id: 'kin', 'aria-label': small && 'Relationship' }, Object.entries(KIN).map(([value, text]) => h('option', { value }, text)));
  const draw = () => list.replaceChildren(...family.map((one) => h('.spread', {}, h('span.wrap', {}, h('span.muted', {}, `${KIN[one.kind]}: `), one.name), button('Remove', () => { family = family.filter((other) => other !== one); draw(); }, 'link', { 'aria-label': `Remove ${one.name}` }))));
  const add = () => {
    const name = input.value.trim().replace(/\s+/g, ' ');
    if (!name) return;
    family = [...family.filter((one) => one.name.toLowerCase() !== name.toLowerCase()), { name, kind: kind.value }];
    input.value = '';
    draw();
  };
  draw();
  const form = h('form.row', { style: 'align-items: flex-end', onsubmit: (event) => { event.preventDefault(); add(); input.focus(); } }, h('label', { style: `flex: ${small ? '1 1 120px' : '1 1 150px'}` }, !small && 'Relationship', kind), h('label', { style: `flex: ${small ? '1 1 100px' : '2 1 180px'}` }, !small && 'Name', input), h('button.button', { type: 'submit' }, 'Add'));
  return { nodes: [list, form], input, value: () => { add(); return family; } };
}

function familyDialog(person) {
  const error = h('p.error', { role: 'alert' }), editor = familyEditor(person), before = person.family.map(({ name, kind }) => ({ name, kind }));
  const put = (value) => api('PUT', `/people/${person.id}/family`, { family: value });
  const save = () => { const family = editor.value(); return savePerson(box, error, () => put(family), `Saved the family of ${person.name}.`, () => put(before)); };
  const box = dialog(`Family of ${person.name}`, editor.nodes,
    h('p.small.muted', {}, `Say what each person is to ${person.name}. It then also shows the other way around, and the other person does not have to be in a photo. ${WHO_SEES()} It is not written into photos.`), error,
    h('.spread', {}, button('Save family', save, 'button.primary'), button('Here twice? Combine', () => combineDialog(person), 'link')));
  editor.input.focus();
}

// What is written about a person into each of their photos, besides the name.
function detailsDialog(person) {
  const error = h('p.error', { role: 'alert' });
  const description = h('textarea.field', { id: 'person-description', rows: 4, maxLength: 2000, value: person.description, placeholder: "Grandma's sister, who ran the bakery on Main Street" });
  const links = h('textarea.field', { id: 'person-links', rows: 3, value: person.links.join('\n'), placeholder: 'https://www.familysearch.org/tree/person/details/...', spellcheck: false });
  const put = (value) => api('PUT', `/people/${person.id}/details`, value);
  const save = () => savePerson(box, error, () => put({ description: description.value, links: links.value.split('\n') }), () => {
    wake?.();
    return `Saved the notes about ${person.name}. ${state.library.writer.left ? `They are being written into ${plural(state.library.writer.left, 'photo')}.` : ''}`;
  }, () => put({ description: person.description, links: person.links }));
  const box = dialog(`Notes about ${person.name}`, labelled('Description', description), labelled('Links that say exactly who this is, such as a family tree page, one per line', links),
    h('p.small.muted', {}, `Saved into ${person.count === 1 ? 'the photo' : `all ${person.count.toLocaleString()} photos`} of ${person.name}, together with the name. ${isOwner() ? '' : 'This happens when the owner approves it. '}Anyone who gets a photo file can read it.`), error,
    button(isOwner() ? 'Save to photos' : 'Save notes', save, 'button.primary', { style: 'align-self: flex-start' }));
}

// A birth or death date on one line, which can also be left open. `value()` returns the date, or null.
function lifeLine(text, start) {
  const now = { k: '', y: '', m: 1, d: '', to: '', ...start }, fields = h('.row.life-line');
  const control = (key, label, node, width) => { node.value = now[key]; node.classList.add('field'); node.setAttribute('aria-label', `${text}: ${label}`); node.placeholder = label; node.style.flex = width; node.addEventListener('input', () => { now[key] = node.value; }); return node; };
  const options = (pairs) => h('select', {}, pairs.map(([value, label]) => h('option', { value }, label)));
  const number = (length) => h('input', { inputMode: 'numeric', maxLength: length });
  const kind = control('k', 'how exact', options([['', 'Not filled in'], ['day', 'Exact day'], ['month', 'Month'], ['year', 'Year'], ['about', 'About a year'], ['range', 'Range of years']]), '2 1 140px');
  const draw = () => fields.replaceChildren(...[kind,
    ['day', 'month'].includes(now.k) && control('m', 'Month', options(MONTHS.map((name, i) => [i + 1, name])), '2 1 120px'),
    now.k === 'day' && control('d', 'Day', number(2), '0 1 62px'),
    now.k && control('y', now.k === 'range' ? 'First year' : 'Year', number(4), '0 1 92px'),
    now.k === 'range' && control('to', 'Last year', number(4), '0 1 92px')].filter(Boolean));
  kind.addEventListener('input', draw);
  draw();
  const value = () => { const { k, y, m, d, to } = now; return k ? { k, y: +y, ...(k === 'day' ? { m: +m, d: +d } : k === 'month' ? { m: +m } : k === 'range' ? { to: +to } : {}) } : null; };
  return { node: fields, value };
}

// Everything about a person in one place, from the Edit link beside their name. Only what was changed is saved.
function personDialog(person) {
  const error = h('p.error', { role: 'alert' }), born = lifeLine('Born', person.born), died = lifeLine('Died', person.died), family = familyEditor(person, true);
  const name = isOwner() && h('input.field', { id: 'person-name', maxLength: 100, value: person.name });
  const description = h('textarea.field', { id: 'person-description', rows: 2, maxLength: 2000, value: person.description, placeholder: "Grandma's sister, who ran the bakery on Main Street" });
  const links = h('textarea.field', { id: 'person-links', rows: Math.max(1, person.links.length), value: person.links.join('\n'), placeholder: 'One per line', spellcheck: false });
  const part = (text, control, ...more) => h('.part', { role: 'group', 'aria-label': text }, h('label', { htmlFor: control?.id }, text), h('div', {}, control, more));
  const now = () => ({ born: born.value(), died: died.value(), family: family.value().map(({ name: who, kind }) => ({ name: who, kind })), description: description.value.trim(), links: links.value.split('\n').map((link) => link.trim()).filter(Boolean) });
  const before = now(), put = (value) => api('PUT', `/people/${person.id}`, value);
  const save = async (event) => {
    event?.preventDefault();
    const after = now(), changed = Object.keys(after).filter((key) => JSON.stringify(after[key]) !== JSON.stringify(before[key]));
    const called = name && name.value.trim().replace(/\s+/g, ' '), rename = name && called !== person.name;
    const only = (from) => Object.fromEntries(changed.map((key) => [key, from[key]]));
    if (rename && !called) { error.textContent = 'Enter a name.'; return; }
    if (!changed.length && !rename) { box.close(); return; }
    submit.disabled = true;
    if (rename) {
      try {
        if (changed.length) await put(only(after));
        const same = (await api('GET', '/people/same')).people.find((p) => p.id !== person.id && p.name.toLowerCase() === called.toLowerCase());
        if (same) { // instead of renaming, both are shown to choose who stays
          if (changed.length) await refresh();
          await compareDialog(person.id, same.id, same.id);
        } else {
          await renamePerson(person, called);
          box.close();
        }
      } catch (x) { error.replaceChildren(...errorText(x)); }
    } else {
      await savePerson(box, error, () => put(only(after)), () => {
        const writes = changed.includes('description') || changed.includes('links');
        if (writes) wake?.();
        return `Saved what you changed about ${person.name}.${writes && state.library.writer.left ? ` It is being written into ${plural(state.library.writer.left, 'photo')}.` : ''}`;
      }, () => put(only(before)));
    }
    submit.disabled = false;
  };
  const submit = button('Save', save, 'button.primary');
  const box = dialog(name ? 'Edit person' : `Edit ${person.name}`, h('.edit-person', { oninput: () => error.replaceChildren() },
    name && part('Name', name, h('p.small.muted', {}, "Changes in all their photos. With another person's name, you can combine the two.")),
    part('Born', born.node), part('Died', died.node), part('Family', null, family.nodes), part('Notes', description), part('Links', links),
    h('p.small.muted', {}, `Notes and links are written into ${person.count === 1 ? 'the photo' : `all ${person.count.toLocaleString()} photos`} of ${person.name}, for anyone who gets a file. Dates and family are not. ${WHO_SEES()}`),
    h('.foot', {}, error, h('.row', {}, submit, button('Combine with a duplicate', () => combineDialog(person), 'link')))));
  if (name) name.addEventListener('keydown', (event) => { if (event.key === 'Enter' && !event.isComposing) save(event); });
}

const FACTS = { born: 'birth date', died: 'death date', description: 'description', links: 'links' };
const aKin = (kind) => `${/^[aeiou]/i.test(KIN[kind]) ? 'an' : 'a'} ${KIN[kind].toLowerCase()}`;
const isTo = (one, kind, other) => `${one} is ${aKin(kind)} of ${other}`;
// A change to a person in words, and what is saved now.
const sayNow = ({ person, kind, other }, value) => (kind === 'combine' ? 'they are two people' : kind === 'family' ? (value ? isTo(other, value, person) : `no relationship between ${other} and ${person}`) : (kind === 'links' ? value.join(', ') : value) || `no ${FACTS[kind]}`);
const sayChange = (change, value) => (change.kind === 'combine' ? `${change.person} is the same person as ${change.other}, who stays${value?.length ? ` and gets the ${value.map((which) => FACTS[which]).join(' and ')} of ${change.person}` : ''}` : change.kind === 'family' ? (value ? sayNow(change, value) : `${change.other} is not related to ${change.person}`) : `${change.person}, ${FACTS[change.kind]}: ${value?.length ? sayNow(change, value) : 'removed'}`);

// What waits for the owner about a person, or in the family tree, and what the owner decided otherwise.
function waitingAbout({ waiting = [], answers = [] }) {
  return [...waiting.map((c) => h('.row.pending', {}, h('span.wrap', {}, `${sayChange(c, c.label)}. ${isOwner() ? `Entered by ${c.by}, waiting for you.` : c.mine ? 'Waiting for the owner.' : `Entered by ${c.by}, waiting for the owner.`}`),
    isOwner() ? button('Review', () => go('review'), 'link') : c.mine && button('Undo', () => act(() => api('DELETE', `/people/changes/${c.id}`), 'Undone.'), 'link'))),
  ...answers.map((a) => h('p.small.muted.wrap', {}, `You entered: ${sayChange(a, a.asked)}. The owner kept: ${sayNow(a, a.kept)}.`))];
}

// ---- the family tree ------------------------------------------------------

const treeLeft = new Map(); // how far each family was scrolled sideways, to stay there after a change and after Back

function treeView() {
  const { card, trees, people, friends, also, waiting, answers, imports, refused } = state.tree, who = new Map(people.map((p) => [p.id, p])), name = (id) => who.get(id).name;
  const portrait = (p) => (p.face ? h('img', { src: `/api/faces/${p.face}/image`, alt: '', loading: 'lazy' }) : h('span.initial', { 'aria-hidden': 'true' }, [...p.name][0]));
  const inside = (p, more) => [portrait(p), h('strong', {}, p.name), h('span.small.muted', {}, more ?? p.life)];
  const open = (p) => go('person', p.id, [here()]);
  const person = (p, props, more) => h('.tree-person', props, p.count ? h('button.who-is', { type: 'button', title: `See ${plural(p.count, 'photo')} of ${p.name}`, onclick: () => open(p) }, inside(p, more)) : h('.who-is', { title: p.name }, inside(p, more)),
    mayFamily() && button('✎', () => familyDialog(p), 'change-family', { title: `Change the family of ${p.name}`, 'aria-label': `Change the family of ${p.name}` }));
  // Where the oldest generation is, which would be out of sight in a wide tree otherwise.
  const middle = ({ people: all, width }) => { const top = all.filter((p) => p.y === all[0].y); return (top.reduce((sum, p) => sum + p.x, 0) / top.length + card.width / 2) / width; };
  const drawing = (tree, at) => {
    const s = (tag, props, ...children) => { const node = document.createElementNS('http://www.w3.org/2000/svg', tag); for (const [key, value] of Object.entries(props)) node.setAttribute(key, value); node.append(...children); return node; };
    const box = h('.tree', { tabIndex: 0, role: 'region', 'aria-label': trees.length > 1 ? `Family ${at + 1} of ${trees.length}` : 'Family tree', onscroll: () => treeLeft.set(at, box.scrollLeft / Math.max(1, box.scrollWidth)) },
      h('.tree-drawing', { style: `width: ${tree.width}px; height: ${tree.height}px` },
        s('svg', { width: tree.width, height: tree.height, 'aria-hidden': 'true' }, ...tree.lines.map((d) => s('path', { d })), ...tree.dashed.map((d) => s('path', { d, class: 'dashed' }))),
        tree.people.map(({ id, x, y }) => person(who.get(id), { style: `left: ${x}px; top: ${y}px; width: ${card.width}px; height: ${card.height}px` }))));
    queueMicrotask(() => { box.scrollLeft = treeLeft.has(at) ? treeLeft.get(at) * box.scrollWidth : middle(tree) * box.scrollWidth - box.clientWidth / 2; });
    return box;
  };
  const friendOf = (id) => 'friend of ' + new Intl.ListFormat('en').format(who.get(id).family.map((one) => one.name));
  const others = also.filter((c) => !(c.kind === 'friend' && (friends.includes(c.one) || friends.includes(c.other))));
  return h('div', {}, h('.titlebar', {}, h('div', {}, h('h2', {}, 'Family tree'), h('p.muted', {}, plural(people.length, 'person', 'people')),
    people.length > 0 && h('p.small.muted', {}, `Click someone to see their photos${mayFamily() ? ', or ✎ to change their family' : ''}.${trees.some((t) => t.dashed.length) ? ' A dashed line joins relatives where the people between them are not filled in.' : ''}`)), mayFamily() && h('.row', {}, people.length > 0 && button('Combine duplicates', () => combineDialog()), button('Import a family tree', importTree))),
  imports.length + refused.length > 0 && h('.tree-notes', {}, imports.map((one) => h('.row.pending', {}, h('span.wrap', {}, `${one.mine ? 'You' : one.by} imported ${one.file}: ${importSays(one)}. ${isOwner() ? 'Waiting for you.' : 'Waiting for the owner.'}`),
    isOwner() ? button('Review', () => go('review'), 'link') : one.mine && button('Undo', () => act(() => api('DELETE', `/people/changes/${one.id}?whole=true`), 'Undone.'), 'link'))),
  refused.map((file) => h('p.small.muted.wrap', {}, `You imported ${file}. The owner did not keep it.`))),
  waiting.length + answers.length > 0 && h('.tree-notes', {}, waitingAbout({ waiting, answers })),
  !people.length ? h('.empty', {}, h('strong', {}, 'No relationships yet'), h('p.muted', {}, mayFamily() ? 'Import a family tree from a file, or open someone on the People page, choose Edit, and say who their parents, children or partner are.' : 'They show up here when someone fills them in.'), mayFamily() && button('Go to People', () => go('people'), 'button.primary'))
    : trees.map(drawing),
  friends.length > 0 && h('section.tree-more', {}, h('h3', {}, 'Friends'), h('.tree-friends', {}, friends.map((id) => person(who.get(id), { style: `width: ${card.width}px` }, friendOf(id))))),
  others.length > 0 && h('section.tree-more', {}, h('h3', {}, 'Also related'), h('ul', {}, others.map((c) => h('li', {}, isTo(name(c.one), c.kind, name(c.other)))))));
}

// ---- combining two entries for the same person ----------------------------

const smallFace = (p) => (p.face ? faceImage(p.face) : h('span.avatar.initial', { 'aria-hidden': 'true' }, [...p.name][0]));

// Asks who is here twice. With a person, only for who else that is.
function combineDialog(person) {
  return attempt(async () => {
    const { people, pairs } = await api('GET', '/people/same'), who = new Map(people.map((p) => [p.id, p]));
    const about = (p) => [p.life, plural(p.count, 'photo')].filter(Boolean).join(', ');
    const list = h('.stack'), input = h('input.field', { id: 'who-twice', type: 'search', autocomplete: 'off', placeholder: 'Type a name', oninput: () => draw() });
    const choice = (p) => h('button.same-person', { type: 'button', onclick: () => (person ? attempt(() => compareDialog(person.id, p.id)) : combineDialog(p)) }, smallFace(p), h('span.wrap', {}, h('strong', {}, p.name), h('br'), h('span.small.muted', {}, about(p))));
    const pair = ([one, other]) => h('button.same-person', { type: 'button', onclick: () => attempt(() => compareDialog(one.id, other.id)) },
      [one, other].map((p) => h('span.same-half', {}, smallFace(p), h('span.wrap', {}, h('strong', {}, p.name), h('br'), h('span.small.muted', {}, about(p))))));
    const maybe = pairs.filter((two) => !person || two.includes(person.id)).map((two) => two.map((id) => who.get(id)));
    const draw = () => {
      const typed = input.value.trim().toLowerCase(), found = typed ? people.filter((p) => p.id !== person?.id && p.name.toLowerCase().includes(typed)) : [];
      list.replaceChildren(...typed ? (found.length ? [...found.slice(0, 20).map(choice), found.length > 20 && h('p.small.muted', {}, `And ${(found.length - 20).toLocaleString()} more. Type more of the name.`)] : [h('p.muted', {}, 'Nobody has that name.')]).filter(Boolean)
        : maybe.length ? [h('h3', {}, person ? 'Maybe the same person' : 'Maybe here twice'), ...maybe.slice(0, 50).map((two) => (person ? choice(two.find((p) => p.id !== person.id)) : pair(two)))]
          : [h('p.small.muted', {}, person ? 'Nobody else has a name like this.' : 'No two people have names that are alike.')]);
    };
    draw();
    dialog(person ? `Who else is ${person.name}?` : 'Combine duplicates', h('p.muted', {}, person ? 'Choose the other entry for the same person. You then see both, and choose which one to keep.' : 'Choose two entries for the same person, or type the name of someone who is here twice.'), labelled('Find someone', input), list);
    input.focus();
  });
}

const compareNames = (one, other) => attempt(async () => {
  const { people } = await api('GET', '/people/same'), [gone, keep] = [one, other].map((name) => people.find((p) => p.name.toLowerCase() === name.toLowerCase()));
  if (!gone || !keep) throw new Error(`${gone ? other : one} is not known yet. First approve who they are related to.`);
  await compareDialog(gone.id, keep.id, keep.id);
});

// Shows two people beside each other, to choose who stays. Without `keep` that is the one with more photos.
async function compareDialog(one, other, keep) {
  const { people, dates: days, differ, related, together } = await api('GET', `/people/${one}/compare/${other}`);
  let stays = keep ? people.findIndex((p) => p.id === keep) : +(people[1].count > people[0].count);
  const chosen = {}, error = h('p.error', { role: 'alert' }), body = h('.stack');
  const card = (p, at) => h('label.same-card', {}, h('span.row', {}, h('input', { type: 'radio', name: 'stays', checked: at === stays, onchange: () => { stays = at; draw(); body.querySelector('input:checked').focus(); } }), 'Keep this one'),
    smallFace(p), h('strong.wrap', {}, p.name), h('span.small', {}, plural(p.count, 'photo')), h('span.small.muted', {}, p.born ? `Born ${p.born}` : 'No birth date'), p.died && h('span.small.muted', {}, `Died ${p.died}`),
    p.family.slice(0, 6).map((f) => h('span.small.muted.wrap', {}, `${KIN[f.kind]}: ${f.name}`)), p.family.length > 6 && h('span.small.muted', {}, `And ${p.family.length - 6} more relatives`), p.notes && h('span.small.muted', {}, 'Has notes'));
  const draw = () => {
    const keeps = people[stays], goes = people[1 - stays];
    body.replaceChildren(...[
      h('fieldset.same-both', {}, h('legend', {}, 'Which one do you want to keep?'), people.map(card)),
      together > 0 && h('p.error', {}, `They are in ${plural(together, 'photo')} together, so they may be two different people.`),
      related && h('p.error', {}, `${isTo(people[1].name, related, people[0].name)} now. That relationship is removed.`),
      days.map(({ kind, better }) => labelled(`They have a different ${FACTS[kind]}. Which one is right?`, h('select.field', { onchange: (event) => { chosen[kind] = +event.target.value; } },
        [stays, 1 - stays].map((at) => h('option', { value: at, selected: at === (chosen[kind] ?? better ?? stays) }, `${people[at][kind]} (from ${people[at].name})`))))),
      differ.length > 0 && h('div', {}, h('p', {}, 'Their relationships differ. These are kept:'), h('ul', {}, differ.map(({ name, kinds }) => h('li', {}, `${isTo(name, kinds[stays], keeps.name)}, and not ${aKin(kinds[1 - stays])}`)))),
      h('p', {}, `${goes.count ? `${goes.count === 1 ? 'The photo' : `All ${goes.count.toLocaleString()} photos`} of ${goes.name}, with the named faces, ${goes.count === 1 ? 'moves' : 'move'} to ${keeps.name}. ` : ''}${keeps.name} also gets the relationships, dates and notes that only ${goes.name} has. The name ${goes.name} is then gone.`),
      h('p.small.muted', {}, isOwner() ? 'The new name is written into the photos. If you change your mind, undo it in History, at the lower left.' : 'You see it as done at once. For everyone else it waits until the owner has approved it.'),
      error, h('.row', {}, save, button('Choose someone else', () => combineDialog()))].flat().filter(Boolean));
  };
  const save = button('Combine them', async () => {
    const keeps = people[stays], goes = people[1 - stays];
    save.disabled = true;
    error.textContent = '';
    try {
      const { id, task } = await api('POST', `/people/${goes.id}/combine`, { keep: keeps.id, take: days.filter(({ kind, better }) => (chosen[kind] ?? better ?? stays) !== stays).map(({ kind }) => kind) });
      box.close();
      if (state.view === 'person' && +state.value === goes.id) { state.library = await api('GET', '/library'); await loadPhoto(state.photo?.id); await go('person', id); } else await refresh();
      if (task) await follow(task); else toast(isOwner() ? `${goes.name} is now ${keeps.name}.` : SAVED);
    } catch (x) { error.replaceChildren(...errorText(x)); }
    save.disabled = false;
  }, 'button.primary');
  draw();
  const box = dialog('Are they the same person?', body);
}

// ---- importing a family tree ----------------------------------------------

function importTree() {
  const error = h('p.error', { role: 'alert' });
  const file = h('input', { type: 'file', accept: '.ged,.gedcom', hidden: true, onchange: () => file.files[0] && open(file.files[0]) }); // some phones ignore the kind, and the server checks it
  const choose = button('Choose a file', () => file.click(), 'button.primary', { style: 'align-self: flex-start' });
  const open = async (chosen) => {
    error.textContent = '';
    choose.disabled = true;
    choose.textContent = 'Reading the file...';
    try { importPlan(await api('POST', '/family-tree/file?' + new URLSearchParams({ name: chosen.name }), new Blob([chosen], { type: 'application/octet-stream' }))); }
    catch (x) { error.replaceChildren(...errorText(x)); }
    choose.disabled = false;
    choose.textContent = 'Choose a file';
    file.value = '';
  };
  const box = dialog('Import a family tree', h('p', {}, 'Choose a GEDCOM file, which ends in .ged. Ancestry, MyHeritage and most family tree programs can export one.'),
    h('p.muted', {}, 'You first see who was found and what would be added. Nothing is saved before you say so.'), choose, file, error,
    state.tree.undoable.length > 0 && h('section.stack', {}, h('h3', {}, 'Imported before'), h('ul', {}, state.tree.undoable.map((one) => h('li', {}, h('span.grow.wrap', {}, `${one.file}, ${timeOf(one.at)}`, h('br'), h('span.small.muted', {}, `${importSays(one)}, by ${one.by}`)),
      button('Undo', () => { box.close(); act(() => api('POST', `/family-tree/imports/${one.id}/undo`), 'Undone. What was changed since then was kept.'); }, 'link', { 'aria-label': `Undo the import of ${one.file}` }))))));
}

// What importing the file would do, where each match can be changed before it is saved.
function importPlan(plan) {
  const same = {}, body = h('.stack'), error = h('p.error', { role: 'alert' });
  let reach = null, turn = 0, busy = false;
  const send = (what) => api('POST', `/family-tree/${what}`, { token: plan.token, same, reach });
  const unfold = new Set();
  const update = async (change) => {
    const mine = ++turn, before = { same: { ...same }, reach };
    change();
    error.textContent = '';
    try { const next = await send('plan'); if (mine === turn) { Object.assign(plan, next); draw(); } } catch (x) {
      if (mine !== turn) return;
      for (const ref of Object.keys(same)) delete same[ref];
      Object.assign(same, before.same);
      reach = before.reach;
      error.replaceChildren(...errorText(x));
      draw();
    }
  };
  const set = (ref, id) => update(() => { same[ref] = id; });
  // Who is meant by what was typed: a whole line of the list, or the beginning of only one.
  const inFile = (typed) => {
    const text = typed.trim().toLowerCase(), some = text ? plan.everyone.filter(([, label]) => label.toLowerCase().startsWith(text)) : [];
    return (some.find(([, label]) => label.toLowerCase() === text) ?? (some.length === 1 ? some[0] : []))[0];
  };
  const about = (p) => [p.life, p.family].filter(Boolean).join(', ');
  const here = (p) => [p.life, p.count > 0 && plural(p.count, 'photo')].filter(Boolean).join(', ');
  const part = (key, heading, note, rows, start = false) => {
    if (!rows.length) return '';
    if (start && !unfold.has('-' + key)) unfold.add(key);
    const node = h('details.import-part', { open: unfold.has(key), ontoggle: () => { unfold.delete(node.open ? '-' + key : key); unfold.add(node.open ? key : '-' + key); } }, h('summary', {}, heading), note && h('p.small.muted', {}, note), h('ul', {}, rows));
    return node;
  };
  const line = (name, detail, ...buttons) => h('li', {}, h('span.grow.wrap', {}, h('strong', {}, name), detail && [h('br'), h('span.small.muted', {}, detail)]), buttons);
  const adds = (p) => [p.adds.born && `born ${p.adds.born}`, p.adds.died && `died ${p.adds.died}`, p.links && plural(p.links, 'relationship')].filter(Boolean).join(', ');
  const keeps = (p) => p.keeps.map((k) => ` The file says ${k.kind} ${k.file}. ${k.here ? `${k.here} is kept.` : 'That does not fit with the other date, so it is not used.'}`).join('');
  const draw = () => {
    const { left_out: out } = plan, tooMany = plan.new.length > plan.most, nothing = !plan.links && !plan.dates, at = body.closest('dialog')?.scrollTop;
    const focus = document.activeElement?.id;
    const left = [out.dates && `${plural(out.dates, 'date')} that cannot be read or only say before or after a year`, out.nameless && `${plural(out.nameless, 'person', 'people')} without a name, such as those the file only calls Living`, out.alone && `${plural(out.alone, 'person', 'people')} without any relationship`, out.far && `${plural(out.far, 'person', 'people')} further away in the family`].filter(Boolean);
    const unmatched = plan.unmatched.map((p) => line(p.name, here(p), h('input.field', { list: 'in-file', placeholder: 'Type a name from the file', 'aria-label': `Who is ${p.name} in the file?`, onchange: (event) => { const ref = inFile(event.target.value); if (ref) set(ref, p.id); else if (event.target.value.trim()) error.textContent = `${event.target.value.trim()} is not one person in the file. Choose a name from the list below the box.`; } })));
    body.replaceChildren(...[
      h('p', {}, `${plan.file} has ${plural(plan.total, 'person', 'people')}. ${plan.same.length ? `${plan.same.length.toLocaleString()} of them ${plan.same.length === 1 ? 'is' : 'are'} in PhotoCollab already.` : 'None of them was found in PhotoCollab for certain.'}`),
      plan.same.length > 0 && plan.total > 50 && labelled('Bring in', h('select.field', { id: 'reach', onchange: (event) => update(() => { reach = +event.target.value; }) }, [[0, 'Everyone in the file'], [2, 'Family up to grandparents, grandchildren, aunts and uncles of those already here'], [1, 'Only parents, partners, children, brothers and sisters of those already here']].map(([value, text]) => h('option', { value, selected: value === plan.reach }, text)))),
      part('maybe', `Is this the same person? (${plan.maybe.length})`, 'If you do not answer, they are added as someone new.', plan.maybe.map((p) => line(`${p.name} = ${p.here.name}?`, `In the file: ${about(p) || 'only a name'}. In PhotoCollab: ${here(p.here) || 'only a name'}.`, button('Same person', () => set(p.ref, p.here.id)), button('Someone else', () => set(p.ref, 0)))), true),
      part('unmatched', `In PhotoCollab, but not found in the file (${plan.unmatched.length})`, 'If someone here has another name in the file, such as Grandma, choose who it is.', unmatched, plan.unmatched.length < 6),
      part('same', `Already in PhotoCollab (${plan.same.length})`, 'Only what is still empty is filled in, or made more exact.', plan.same.map((p) => line(p.name === p.here.name ? p.name : `${p.name} = ${p.here.name}`, `${about(p) ? about(p) + '. ' : ''}${adds(p) ? `Adds ${adds(p)}.` : 'Adds nothing.'}${keeps(p)}`, button('Not the same', () => set(p.ref, 0), 'link', { 'aria-label': `${p.name} is not ${p.here.name}` })))),
      part('new', `New people (${plan.new.length.toLocaleString()})`, 'People with the same name get a year behind it, because everyone in PhotoCollab has a name of their own.', plan.new.slice(0, 500).map((p) => line(p.name, about(p), button('Leave out', () => set(p.ref, -1), 'link', { 'aria-label': `Leave out ${p.name}` }))).concat(plan.new.length > 500 ? [h('li.muted', {}, `And ${(plan.new.length - 500).toLocaleString()} more`)] : [])),
      part('out', `Left out by you (${Object.values(same).filter((id) => id === -1).length})`, '', Object.entries(same).filter(([, id]) => id === -1).map(([ref]) => line(plan.everyone.find(([one]) => one === ref)[1], '', button('Bring in', () => update(() => { delete same[ref]; }), 'link')))),
      part('other', `Relationships that are kept as they are (${plan.other_links.length})`, '', plan.other_links.map((l) => line(isTo(l.other, l.here, l.person), `The file says: ${isTo(l.other, l.file, l.person)}`))),
      h('p', {}, h('strong', {}, `This adds ${importSays({ people: plan.new.length, links: plan.links, dates: plan.dates })}.`)),
      left.length > 0 && h('p.small.muted', {}, `Not brought in: ${left.join('; ')}.`),
      h('p.small.muted', {}, `Notes, places, marriage dates and pictures in the file are not used. Nothing is written into photos. ${isOwner() ? 'You can undo the import later.' : 'You see it at once, and others when the owner has approved it.'}`),
      tooMany && h('p.error', {}, `That is too many people to add from one file. ${plan.same.length ? 'Bring in only the closest family.' : `The most is ${plan.most.toLocaleString()}. Say above who someone in PhotoCollab is in the file, and only the family around them is brought in.`}`),
      error, h('.row', {}, button('Import', save, 'button.primary', { disabled: tooMany || nothing || busy }), button('Choose another file', importTree)),
      h('datalist', { id: 'in-file' }, plan.everyone.slice(0, 20000).map(([, label]) => h('option', { value: label })))].filter(Boolean));
    if (at) body.closest('dialog').scrollTop = at;
    if (focus) document.getElementById(focus)?.focus();
  };
  const save = async () => {
    busy = true;
    draw();
    try {
      const { id } = await send('import');
      box.close();
      await refresh();
      if (isOwner()) toast('The family tree was imported.', () => api('POST', `/family-tree/imports/${id}/undo`)); else toast(SAVED);
    } catch (x) { busy = false; error.replaceChildren(...errorText(x)); draw(); }
  };
  const box = dialog('Import a family tree', body);
  box.classList.add('import-tree');
  box.addEventListener('close', () => box.classList.remove('import-tree'), { once: true });
  draw();
}

// Whether nothing was filled in about a person but the name. Family can also have been given at the other person.
const onlyNamed = (person) => !person.born && !person.died && !person.description && !person.links.length;

// What the owner filled in about a person, and what can still be added.
function personFacts(person) {
  const row = (label, value, change) => h('.fact', {}, h('span.muted', {}, label), h('span.wrap', {}, value || h('span.muted', {}, 'Not filled in')), mayFamily() && button(value ? 'Change' : 'Add', change, 'link', { 'aria-label': `${value ? 'Change' : 'Add'}: ${label}` }));
  const relative = ({ id, name }) => (state.library.people.some((p) => p.id === id) ? button(name, () => go('person', id), 'link') : name);
  const family = Object.entries(KIN).map(([kind, text]) => [text, person.family.filter((one) => one.kind === kind)]).filter(([, them]) => them.length);
  const web = person.links.filter((link) => /^https?:/i.test(link)).map((link) => h('a.link.wrap', { href: link, target: '_blank', rel: 'noreferrer' }, link));
  return [h('.person-facts', {},
    row('Born', person.born_label, () => lifeDialog(person, 'born')),
    row('Died', person.died_label, () => lifeDialog(person, 'died')),
    row('Family', family.length > 0 && family.map(([text, them]) => h('div', {}, h('span.muted', {}, `${text}: `), them.map((one, i) => [i > 0 && ', ', relative(one)]))), () => familyDialog(person)),
    row('Notes', (person.description || person.links.length > 0) && [person.description && h('div', {}, person.description), web.length ? web.map((link) => h('div', {}, link)) : !person.description && plural(person.links.length, 'link')], () => detailsDialog(person))),
    ...waitingAbout(person)];
}

// Says that more can be kept about the people in a photo than their names, for those without anything yet.
function moreAboutThem(photo) {
  const them = photo.people.map((name) => state.library.people.find((p) => p.name === name)).filter((p) => p && onlyNamed(p));
  return them.length > 0 && h('.more-about', {}, h('strong', {}, them.length === 1 ? `Add more about ${them[0].name}` : 'Add more about these people'),
    h('span.small', {}, 'Birth and death dates, family and notes. A birth date also shows how old they are in each photo.'),
    h('.row', {}, them.map((p) => button(`+ ${them.length === 1 ? 'Add details' : p.name}`, () => edit({ who: p.name }), 'button', { 'aria-label': `Add details about ${p.name}` }))));
}

// What opens when a person in the photo is clicked: who they are, and how old they are here.
function personCard(photo, name) {
  const person = state.library.people.find((p) => p.name === name), face = photo.faces.find((f) => f.name === name && f.id === state.edit.seen) ?? photo.faces.find((f) => f.name === name), owner = isOwner(), age = photo.ages?.[name];
  if (!person) return '';
  const input = h('input.field', { id: 'age', type: 'number', inputMode: 'numeric', min: 0, max: 120, required: true, style: 'width: 90px' });
  const note = h('p.small.muted.wrap', { 'aria-live': 'polite' }), submit = h('button.button.primary', { type: 'submit', disabled: true }, owner ? 'Set date' : 'Save');
  let result, turn = 0;
  input.addEventListener('input', async () => {
    const mine = ++turn, valid = input.value !== '' && input.checkValidity();
    result = null;
    submit.disabled = owner || !valid;
    note.textContent = input.value && !valid ? 'Enter an age in whole years.' : '';
    if (!owner || !valid) return;
    const found = await api('GET', `/photos/${photo.id}/from-age?` + new URLSearchParams({ person: name, age: input.value })).catch((e) => e);
    if (mine !== turn) return;
    note.textContent = found instanceof Error ? found.message : ageResult(found);
    result = found instanceof Error ? null : found.date;
    submit.disabled = !result;
  });
  const save = (event) => {
    event.preventDefault();
    return owner ? act(() => api('POST', '/photos/change', { ids: [photo.id], date: result }), (r) => `Saved as ${r.path}.`)
      : act(() => api('POST', `/photos/${photo.id}/suggestions/age`, { value: { person: name, age: +input.value } }), SAVED);
  };
  return h('.card.who', { 'data-face': face?.id }, h('.row', {}, face && faceImage(face.id), h('strong.grow', {}, name), button('Close', () => edit(null), 'link')),
    age && h('p', {}, `In this photo: ${age}`),
    seesFamily() && personFacts(person),
    owner && face && (state.edit.wrong ? faceForm(face, { cancel: () => edit({ ...state.edit, wrong: false }) }) : button(`Not ${name}? Change it in this photo`, () => { edit({ ...state.edit, wrong: true }); $('#face-name')?.focus(); }, 'link', { style: 'align-self: flex-start' })),
    face && removeNameButton(face, 'link', 'Not sure who this is? Remove the name'),
    !photo.date && (owner ? person.born : maySuggest()) && h('form.stack', { onsubmit: save }, h('label', { htmlFor: 'age' }, `How old is ${name} here, in years?`), h('.row', {}, input, submit), note),
    !photo.date && owner && !person.born && h('p.small.muted', {}, `With a birth date, ${name}'s age here gives the year.`),
    button(`See all photos of ${name} (${person.count.toLocaleString()})`, () => go('person', person.id), 'link', { style: 'align-self: flex-start' }));
}

// People are only named by their faces, so for a face that was not found this opens the photo to draw a frame there.
const drawInBig = async () => { await showBig(state.photo.id); $('.big .missing button')?.click(); };

function peopleSection(photo, pending) {
  const faceOf = (name) => photo.faces.find((f) => f.name === name), facesOf = (name) => photo.faces.filter((f) => f.name === name).map((f) => f.id).join(' '), unnamed = photo.faces.filter((f) => !f.name && maySuggest()), chosen = unnamed.find((f) => f.id === state.edit?.face);
  if (chosen) setTimeout(() => $('#face-name')?.focus());
  return h('section', {}, h('h3', {}, 'People'),
    h('.row', {}, photo.people.map((name) => h('span.person', { 'data-face': facesOf(name) || null }, faceOf(name) && faceImage(faceOf(name).id), button([name, photo.ages?.[name] && h('span.small.muted', {}, `, ${photo.ages[name]}`), h('span.open', { 'aria-hidden': 'true' })], () => edit(state.edit?.who === name ? null : { who: name }), '', { 'aria-expanded': String(state.edit?.who === name) }),
      isOwner() && button('✕', () => act(() => api('POST', '/photos/change', { ids: [photo.id], remove_person: name }), `${name} was removed from this photo.`), '', { 'aria-label': `Remove ${name}` }))),
      unnamed.filter((f) => f !== chosen).map((f) => h('span.person.unnamed', { 'data-face': f.id }, faceImage(f.id), button(f.guess ? `${f.guess}?` : 'Who is this?', () => edit({ face: f.id }), ''), f.guess && yesOrNo(f, false)))),
    photo.people.includes(state.edit?.who) && personCard(photo, state.edit.who), mayFamily() && !state.edit?.who && !chosen && moreAboutThem(photo), chosen && faceForm(chosen, { cancel: () => edit(null) }),
    waitingFor(photo, pending, 'person', (s) => s.label, true), waitingFor(photo, pending, 'age', (s) => s.label, true),
    !photo.people.length && !photo.faces.length && h('p.muted', {}, isVideo(photo) ? 'Faces are not looked for in videos.' : 'No faces found in this photo.'),
    isOwner() && state.library.finder && !photo.deleted && !isVideo(photo) && button('Draw a frame around a missing face', drawInBig, 'link', { style: 'align-self: flex-start' }));
}

function descriptionSection(photo, pending) {
  const editing = state.edit?.description;
  const input = editing && h('textarea.field', { id: 'description', rows: 4, maxLength: 5000, value: photo.description });
  const save = () => (isOwner() ? act(() => api('POST', '/photos/change', { ids: [photo.id], description: input.value }), 'Description saved.')
    : act(() => api('POST', `/photos/${photo.id}/suggestions/description`, { value: input.value }), SAVED));
  return h('section' + (editing ? '.editing' : ''), {}, h('.spread', {}, h('h3', {}, 'Description'), !editing && maySuggest() && button(photo.description ? 'Edit' : 'Add', () => { edit({ description: true }); $('#description').focus(); }, 'link')),
    editing ? h('.stack', {}, labelled(isOwner() ? `Written into the ${kindOf(photo)}` : `Written into the ${kindOf(photo)} once the owner approves`, input), h('.row', {}, button(`Save to ${kindOf(photo)}`, save, 'button.primary'), button('Cancel', () => edit(null))))
      : h('p.wrap.written' + (photo.description ? '' : '.muted'), {}, photo.description || 'No description yet'),
    waitingFor(photo, pending, 'description', (s) => `“${s.label}”`));
}

// ---- comments: conversations about a photo or an album ---------------------

let draftsOf = null; // the user who is writing them
const drafts = new Map(); // what is being written in each conversation, and the message it answers

const timeOf = (seconds) => {
  const at = new Date(seconds * 1000), today = at.toDateString() === new Date().toDateString();
  return at.toLocaleString(undefined, today ? { timeStyle: 'short' } : { dateStyle: 'medium', timeStyle: 'short' });
};

// Draws a conversation. `messages` have id, by, mine, text, at and reply_to, and `key` names it, to keep what is being
// written. `send(text, replyTo)`, `change(message, text)` and `remove(message)` change it. Without `send` it can only be read.
// People change and remove their own messages, and with `removeAny` also remove those of others.
// The node has a function `show(messages)` to draw other messages without touching what is being written.
function conversation({ key, messages, send, change, remove, removeAny, empty = 'No comments yet', label = 'Write a comment' }) {
  const draft = drafts.get(key) ?? { text: '', to: null, edit: null }, list = h('.said', { role: 'log', tabIndex: 0, 'aria-label': 'Messages' }), answering = h('.answering');
  const keep = () => { if (draft.text || draft.to || draft.edit) drafts.set(key, draft); else drafts.delete(key); };
  const short = (text) => (text.length > 90 ? text.slice(0, 90).trimEnd() + '...' : text);
  const reply = (message) => { draft.to = message; keep(); answer(); input.focus(); };
  const answer = () => answering.replaceChildren(...(draft.to ? [h('span.wrap', {}, h('strong', {}, `Reply to ${draft.to.mine ? 'yourself' : draft.to.by}`), h('br'), short(draft.to.text)), button('Cancel', () => reply(null), 'link')] : []));
  const input = send && h('textarea.field', { id: 'comment', rows: 1, maxLength: 5000, value: draft.text, 'aria-label': label, placeholder: label,
    oninput: () => { draft.text = input.value; keep(); post.disabled = !input.value.trim(); },
    onkeydown: (event) => { // on a phone, Enter starts a new line
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229 || matchMedia('(pointer: coarse)').matches) return;
      event.preventDefault();
      post.click();
    } });
  const post = send && button('Send', () => attempt(async () => {
    if (!input.value.trim() || post.disabled) return;
    post.disabled = true;
    try { await send(input.value, draft.to?.id ?? null); } catch (error) { post.disabled = false; throw error; }
    Object.assign(draft, { text: '', to: null });
    input.value = '';
    keep();
    answer();
  }), 'button.primary', { disabled: !draft.text.trim() });
  // The box to change a message in. It is made once, so that it stays while other messages come in.
  let editor = null, shown = messages;
  const stopEditing = () => { draft.edit = editor = null; keep(); show(shown); };
  const startEditing = (message) => { draft.edit = { id: message.id, text: message.text }; editor = null; keep(); show(shown); const box = $('textarea', editor); box.focus(); box.setSelectionRange(box.value.length, box.value.length); editor.scrollIntoView({ block: 'nearest' }); };
  const makeEditor = (message) => {
    const box = h('textarea.field', { rows: 1, maxLength: 5000, value: draft.edit.text, 'aria-label': 'Edit your comment',
      oninput: () => { draft.edit.text = box.value; keep(); save.disabled = !box.value.trim(); },
      onkeydown: (event) => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); stopEditing(); } } });
    const save = button('Save', () => attempt(async () => {
      save.disabled = true;
      try { if (box.value.trim() !== message.text) await change(message, box.value); } catch (error) { save.disabled = false; throw error; }
      stopEditing();
    }), 'button.primary', { disabled: !draft.edit.text.trim() });
    return h('.message.mine.editing', {}, box, h('.row', {}, save, button('Cancel', stopEditing)));
  };
  const bubble = (message, all) => {
    if (draft.edit?.id === message.id) return editor ??= makeEditor(message);
    const to = message.reply_to && all.find((one) => one.id === message.reply_to);
    return h('.message' + (message.mine ? '.mine' : ''), {}, h('p.small.muted', {}, h('strong', {}, message.mine ? 'You' : message.by), ' ', h('time', { dateTime: new Date(message.at * 1000).toISOString() }, timeOf(message.at)), message.edited && ' (edited)', message.new && h('span.fresh', {}, 'New')),
      h('.bubble.wrap', {}, to && h('.quote', {}, h('strong', {}, to.mine ? 'You' : to.by), h('br'), short(to.text)), message.text),
      h('.row', {}, send && button('Reply', () => reply(message), 'link'), message.mine && change && button('Edit', () => startEditing(message), 'link'), (message.mine || removeAny) && remove && button('Delete', () => attempt(() => remove(message)), 'link')));
  };
  const show = (all) => {
    const atEnd = !list.isConnected || list.scrollHeight - list.scrollTop - list.clientHeight < 30, before = list.scrollTop, focused = editor?.contains(document.activeElement) && document.activeElement;
    shown = all;
    if (draft.edit && !all.some((one) => one.id === draft.edit.id)) { draft.edit = editor = null; keep(); }
    list.replaceChildren(...(all.length ? all.map((message) => bubble(message, all)) : [h('p.muted', {}, empty)]));
    if (focused && editor) focused.focus({ preventScroll: true });
    if (draft.to && !all.some((one) => one.id === draft.to.id)) { draft.to = null; keep(); answer(); }
    const settle = () => { list.scrollTop = atEnd ? list.scrollHeight : before; };
    if (list.isConnected) settle(); else queueMicrotask(settle);
  };
  answer();
  show(messages);
  return Object.assign(h('.conversation', {}, list, send && [answering, h('.writing', {}, input, post)]), { show });
}

// The comments on a photo or an album, which others may be writing at the same moment.
function talkSection(place, about) {
  const path = `/${place}s/${about.id}/comments`, last = () => about.comments.at(-1)?.id ?? 0;
  const load = async () => {
    const now = await api('GET', path), plain = (all) => JSON.stringify(all.map((one) => ({ ...one, new: false })));
    if (plain(now) === plain(about.comments)) return;
    about.comments = now;
    talk.show(now);
    count();
    look();
  };
  const talk = conversation({ key: `${place} ${about.id}`, messages: about.comments,
    send: mayComment() && (async (text, reply_to) => {
      await api('POST', path, { text, reply_to });
      await load();
      $('.said', node).scrollTop = $('.said', node).scrollHeight;
      await countNew();
    }),
    change: mayComment() && (async (message, text) => { await api('PATCH', '/comments/' + message.id, { text }); await load(); }),
    removeAny: isOwner(),
    remove: (message) => {
      const box = dialog('Delete this comment?', h('p', {}, h('strong', {}, message.mine ? 'You' : message.by), ': ', message.text.length > 200 ? message.text.slice(0, 200).trimEnd() + '...' : message.text),
        h('.row', {}, button('Delete', () => { box.close(); return attempt(async () => { await api('DELETE', '/comments/' + message.id); await load(); await countNew(); toast('The comment was deleted.'); }); }, 'button.danger'), button('Cancel', () => box.close())));
    } });
  // The section opens and closes, which this browser remembers. Closed, it still says how many comments there are.
  const name = h('span.name'), fold = h('button.fold', { type: 'button', 'aria-controls': 'talk', onclick: () => { localStorage.setItem('open comments', open() ? 'no' : 'yes'); toggle(); if (open()) $('.said', node).scrollTop = $('.said', node).scrollHeight; } }, name);
  const open = () => isOpen('comments', 'yes');
  let read = 0; // the newest one that was on the screen
  const count = () => {
    const all = about.comments.length, fresh = about.comments.filter((one) => one.new && one.id > read).length;
    name.textContent = 'Comments' + (all ? ` (${all.toLocaleString()})` : '');
    fold.replaceChildren(name, ...(fresh && !open() ? [' ', h('span.fresh', {}, `${fresh.toLocaleString()} new`)] : []));
  };
  const toggle = () => { inside.hidden = !open(); fold.setAttribute('aria-expanded', String(open())); count(); };
  // Comments count as read once they were on the screen.
  const look = () => { watcher.disconnect(); if (about.comments.some((one) => one.new)) watcher.observe(talk); };
  const watcher = new IntersectionObserver(async (seen) => {
    if (!seen.some((one) => one.isIntersecting) || document.hidden) return;
    watcher.disconnect();
    try {
      const newest = last();
      await api('POST', path + '/seen', { last: newest });
      read = newest;
      const tile = place === 'photo' && state.photos.find((one) => one.id === about.id);
      if (tile?.new) { tile.new = 0; if (!state.big) renderMain(); }
      await countNew();
    } catch { /* they stay new */ }
  });
  const inside = h('div', { id: 'talk' }, h('p.small.muted', {}, `Everyone who can see this ${place} can read them. They are not written into ${place === 'photo' ? 'the photo' : 'photos'}.`), talk);
  const node = h('section.talk', {}, h('h3', {}, fold), inside);
  node.load = load;
  toggle();
  look();
  return node;
}

setInterval(() => {
  const talk = $('.right .talk');
  if (!state.user || document.hidden) return;
  if (talk?.offsetParent) talk.load().catch(() => {}); // the next action reports a lost connection
  checkAlerts().catch(() => {});
}, 10000);

// The number on the account button says how much is new, and the lines in its menu lead there. `alerts` has a count of each kind.
// Messages have a line there that is always shown.
const ALERTS = { comments: ['new comment', () => go('comments')], resets: ['forgotten password', () => openSettings('users')], messages: null };
const countAlerts = () => ({ comments: state.library.new, resets: state.library.resets ?? 0 });

async function checkAlerts() {
  const before = state.alerts, alerts = await api('GET', '/alerts');
  if (!state.user) return;
  state.alerts = alerts;
  showAlerts();
  if ((alerts.comments !== before?.comments || (alerts.resets ?? 0) !== (before?.resets ?? 0)) && $('.app')) { state.library = await api('GET', '/library'); renderNav(); }
}

function showAlerts() {
  const waiting = Object.entries(state.alerts ?? {}).filter(([kind, count]) => count > 0 && kind in ALERTS), sum = waiting.reduce((all, [, count]) => all + count, 0);
  if (!$('.alerts')) return;
  $('.account .count')?.remove();
  if (sum) $('.account').append(h('span.count.hot', { 'aria-hidden': 'true' }, sum > 99 ? '99+' : String(sum)));
  $('.account').setAttribute('aria-label', `Account menu for ${state.user.username}${sum ? `, ${sum} new` : ''}`);
  const messages = $('.to-messages .count');
  messages.textContent = String(state.alerts?.messages ?? 0);
  messages.hidden = !state.alerts?.messages;
  $('.alerts').replaceChildren(...waiting.filter(([kind]) => ALERTS[kind]).map(([kind, count]) => button(plural(count, ALERTS[kind][0]), () => { $('#account-menu').hidePopover(); ALERTS[kind][1](); }, 'link')));
}

// After comments were seen, written or deleted.
async function countNew() {
  state.library = await api('GET', '/library');
  state.alerts = { ...state.alerts, ...countAlerts() };
  renderNav();
  showAlerts();
}

function showAlbum() {
  state.photo = state.edit = null;
  state.big = false;
  if (state.selecting) stopSelecting();
  renderMain();
  renderDetails();
  $('.right').classList.add('open');
  $('.right').scrollTop = 0;
}

function albumDetails(album) {
  const editing = state.edit?.album, input = editing && h('textarea.field', { id: 'album-details', rows: 5, maxLength: 5000, value: album.details });
  const save = () => attempt(async () => { await api('PATCH', '/albums/' + album.id, { details: input.value }); album.details = input.value.trim(); edit(null); if (!isOwner()) { state.library = await api('GET', '/library'); renderMain(); } toast(isOwner() ? 'Details saved.' : SAVED); });
  return [h('section.about', {}, button('Back to photos', () => $('.right').classList.remove('open'), 'button.phone', { style: 'align-self: flex-start' }), h('h2', {}, album.name),
    h('.spread', {}, h('h3', {}, 'Details'), !editing && mayChange(state.library.albums.find((a) => a.id === album.id)) && button(album.details ? 'Edit' : 'Add', () => { edit({ album: true }); $('#album-details').focus(); }, 'link')),
    editing ? h('.stack', {}, labelled('About this album. Not written into photos', input), h('.row', {}, button('Save', save, 'button.primary'), button('Cancel', () => edit(null))))
      : h('p.wrap.written' + (album.details ? '' : '.muted'), {}, album.details || 'No details yet')), talkSection('album', album)];
}

function fileSection(photo) {
  const at = (seconds) => new Date(seconds * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  const megabytes = photo.bytes / 1e6, digits = megabytes < 1 ? 2 : 1;
  const facts = [isVideo(photo) && photo.seconds > 0 && ['Length', lengthText(photo.seconds)], [isVideo(photo) ? 'Picture size' : 'Image size', `${photo.width} × ${photo.height} pixels`], photo.bytes !== null && ['File size', `${megabytes.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })} MB`],
    ['Added', at(photo.added_at)], ['Modified', at(photo.modified_at)], isOwner() && [photo.moved ? 'Imported as' : 'Original', photo.original, photo.moved ? 'It was moved in from the import folder' : 'This file is never changed'], ['Modified', `${photo.folder}/${photo.name}`, photo.moved ? 'The file that PhotoCollab changes' : 'The copy that PhotoCollab changes']].filter(Boolean);
  return h('section.file', {}, h('h3', {}, 'File'), h('dl.facts', {}, facts.map(([name, value, about]) => [h('dt', {}, name), h('dd', { title: about }, value)])));
}

function sourceSection(photo) {
  const source = h('input.field', { id: 'source', defaultValue: photo.source, maxLength: 20 });
  return h('section', {}, h('h3', {}, 'Source'), h('form.row', { style: 'align-items: flex-end', onsubmit: (e) => { e.preventDefault(); act(() => api('POST', '/photos/change', { ids: [photo.id], source: source.value }), 'Source saved.'); } },
    h('label.grow', {}, 'Added to the filename', source), h('button.button', { type: 'submit' }, 'Save')));
}

const deleteSection = (photo) => h('section', {}, button(`Delete ${kindOf(photo)}`, () => deleteDialog(1, () => deleteOne(photo)), 'button.danger', { style: 'align-self: flex-start' }));

// ---- dialogs --------------------------------------------------------------

function dialog(heading, ...content) {
  const box = $('#dialog');
  box.replaceChildren(h('.stack', {}, h('.spread', {}, h('h2', {}, heading), button('Close', () => box.close(), 'link')), content));
  if (!box.open) box.showModal();
  return box;
}

// Asks for one line of text, keeping the dialog open while the answer is refused. `field` makes another kind of box for it.
function ask(heading, text, start, label, action, field = (props) => h('input.field', { maxLength: 100, ...props })) {
  const input = field({ id: 'answer', value: start, required: true }), error = h('p.error', { role: 'alert' });
  const box = dialog(heading, h('form.stack', { onsubmit: async (e) => { e.preventDefault(); try { await action(input.value); box.close(); } catch (x) { error.replaceChildren(...errorText(x)); } } }, labelled(text, input), error, h('button.button.primary', { type: 'submit', style: 'align-self: flex-start' }, label)));
  input.focus();
}

// A new album, with these photos in it.
function newAlbum(ids = []) {
  ask('New album', 'Name', '', 'Create album', async (name) => { const { id } = await api('POST', '/albums', { name, add: ids }); state.library = await api('GET', '/library'); await go('album', id); });
  if (!isOwner()) $('#dialog form').append(h('p.small.muted', {}, 'The owner also sees your albums, and can show them to others.'));
}
async function renamePerson(person, name) {
  const { id, task } = await api('PATCH', '/people/' + person.id, { name });
  state.library = await api('GET', '/library');
  await loadPhoto(state.photo?.id);
  await go('person', id);
  if (task) await follow(task);
}

function bulkDate(ids, given, start) {
  const best = !start && bestDate(ids), editor = dateEditor(start?.k ? start : best || { k: 'year' }, null, false, 'New time'), error = h('p.error', { role: 'alert' });
  const box = dialog(`Set the date of ${plural(ids.length, 'photo')}`, editor.node, best && h('p.small.muted', {}, `This starts with ${best.label}, the most exact date among these photos.`), h('p.small.muted', {}, 'With an exact day, each photo keeps the time it has, unless you enter a new one. Photos with the same date and time are filed a second apart, in the order shown.'), error, button('Save to photos', async (e) => {
    e.target.disabled = true;
    const order = [...new Set([...state.photos.map((p) => p.id).filter((id) => ids.includes(id)), ...ids])]; // some may not be shown now
    try { await startTask('change', { ids: order, date: editor.value(), keep_time: true }); box.close(); given(); } catch (x) { error.replaceChildren(...errorText(x)); e.target.disabled = false; }
  }, 'button.primary', { style: 'align-self: flex-start' }));
}

function bulkPlace(ids, given, after) {
  const editor = placeEditor(null), error = h('p.error', { role: 'alert' });
  const box = dialog(`Set the place of ${plural(ids.length, 'photo')}`, editor.node, h('p.small.muted', {}, 'This replaces any place these photos already have.'), error, button('Save to photos', async (e) => {
    e.target.disabled = true;
    try { await startTask('change', { ids, location: await editor.value() }, { also: editor.said(), after }); box.close(); given(); } catch (x) { error.replaceChildren(...errorText(x)); e.target.disabled = false; }
  }, 'button.primary', { style: 'align-self: flex-start' }));
}

function removePlaces(ids, given, pressed) {
  pressed.disabled = true;
  return attempt(async () => { await startTask('change', { ids, clear_location: true }); given(); }).finally(() => { pressed.disabled = false; });
}

async function loadNames() {
  const users = await api('GET', '/users');
  state.names = Object.fromEntries(users.map((u) => [u.id, u.name]));
  return users;
}

const albumDialog = (album) => attempt(async () => {
  const users = isOwner() ? (await loadNames()).filter((u) => u.id !== album.maker) : [], chosen = new Set(album.users);
  const name = h('input.field', { id: 'album-name', value: album.name, maxLength: 100 }), error = h('p.error', { role: 'alert' });
  let sure = false;
  const remove = button('Delete album', () => attempt(async () => {
    if (!sure) { sure = true; remove.textContent = 'Delete it? The photos stay'; return; }
    await api('DELETE', '/albums/' + album.id); box.close(); state.library = await api('GET', '/library'); await go('all');
    if (!isOwner()) toast(SAVED.replace('Saved', 'Deleted'), () => api('DELETE', `/albums/${album.id}/changes`));
  }), 'button.danger');
  const box = dialog('Album settings', labelled('Name', name), isOwner() && h('strong', {}, 'Who can see this album?'),
    album.by && h('p.small.muted', {}, isOwner() ? `${album.by} made this album. Others you choose see only the photos in it that you also share with them in another way.` : 'The owner also sees this album, and can show it to others. What you change in it shows for them after the owner approves it.'),
    !isOwner() ? null : users.length ? h('ul', {}, users.map((u) => h('li', {}, h('label.check', {}, h('input', { type: 'checkbox', checked: chosen.has(u.id), onchange: (e) => (e.target.checked ? chosen.add(u.id) : chosen.delete(u.id)) }), u.name, !u.active && h('span.muted', {}, 'no access'))))) : h('p.muted', {}, 'Add users in Settings first. Open it from your picture at the top.'),
    error, h('.row', {}, button('Save', async () => { try { await api('PATCH', '/albums/' + album.id, { name: name.value, ...(isOwner() && { users: [...chosen] }) }); box.close(); await refresh(); if (!isOwner() && name.value.trim() !== album.name) toast(SAVED); } catch (e) { error.replaceChildren(...errorText(e)); } }, 'button.primary'), h('span.grow'), remove));
});

// ---- account menu and settings ---------------------------------------------

// Someone's round picture, or their initial until they choose one.
const profilePicture = (user) => (user.picture ? h('img.portrait', { src: `/api/users/${user.id}/picture?v=${user.picture}`, alt: '' })
  : h('span.portrait', { 'aria-hidden': 'true' }, [...(user.first_name || user.username)][0].toUpperCase()));

function accountMenu() {
  const user = state.user, close = () => menu.hidePopover();
  const menu = h('.menu', { id: 'account-menu', popover: 'auto' },
    h('button.link.who', { type: 'button', onclick: () => { close(); openSettings(); } }, profilePicture(user), h('span', {}, h('strong', {}, user.username), h('span.small.muted', {}, 'Settings'))),
    h('button.link.to-messages', { type: 'button', onclick: () => { close(); openMessages(); } }, h('span.grow', {}, 'Messages'), h('span.count.hot', { hidden: true })), h('.alerts'),
    button('History', () => { close(); openHistory(); }, 'link'), isOwner() && button('User activity', () => { close(); openActivity(); }, 'link'), button('', switchTheme, 'link.theme'), button('Sign out', () => attempt(async () => { close(); await api('POST', '/logout'); await boot(); }), 'link'));
  const open = h('button.account', { type: 'button', popovertarget: 'account-menu', 'aria-label': `Account menu for ${user.username}`, title: user.username }, profilePicture(user));
  menu.addEventListener('beforetoggle', () => { const box = open.getBoundingClientRect(); menu.style.top = box.bottom + 6 + 'px'; menu.style.right = document.documentElement.clientWidth - box.right + 'px'; });
  return [open, menu];
}

function drawAccount() {
  $('#account').replaceChildren(...accountMenu());
  showAlerts();
  applyTheme();
}

function openSettings(tab = 'profile') {
  if (state.view !== 'settings') state.before = [state.view, state.value];
  return go('settings', tab);
}

// Runs a form's action, showing beside its button that it is done or why it failed.
function settingsForm(action, label, ...content) {
  const said = h('span', { role: 'status' }), submit = h('button.button.primary', { type: 'submit' }, label);
  return h('form.stack', { onsubmit: async (event) => {
    event.preventDefault();
    submit.disabled = true;
    said.textContent = '';
    try { said.textContent = await action(event.target) ?? 'Saved.'; said.className = 'muted'; } catch (error) { said.replaceChildren(...errorText(error)); said.className = 'error'; }
    submit.disabled = false;
  } }, content, h('.row', {}, submit, said));
}

// The boxes for someone's names and email address. `value()` returns what is in them.
function profileFields(user) {
  const id = user.id === state.user.id ? 'my' : 'user-' + user.id;
  const box = (key, props) => h('input.field', { id: `${id}-${key}`, value: user[key], maxLength: 100, autocomplete: 'off', ...props });
  const fields = { first_name: box('first_name'), middle_name: box('middle_name'), last_name: box('last_name'), email: box('email', { type: 'email', maxLength: 254 }) };
  return { node: h('.stack', {}, h('.name-fields', {}, labelled('First name', fields.first_name), labelled('Middle name', fields.middle_name), labelled('Last name', fields.last_name)), labelled('Email', fields.email)),
    value: () => Object.fromEntries(Object.entries(fields).map(([key, input]) => [key, input.value])) };
}

async function reloadUser() {
  state.user = (await api('GET', '/me')).user;
  drawAccount();
}

function pictureSection() {
  const section = h('section.card'), draw = () => {
    const file = h('input', { type: 'file', accept: 'image/*', hidden: true, onchange: () => file.files[0] && change(() => api('PUT', '/me/picture', file.files[0]), 'Picture saved.') });
    const choose = button(state.user.picture ? 'Change picture' : 'Choose a picture', () => file.click());
    const change = (action, text) => attempt(async () => { choose.disabled = true; await action(); await reloadUser(); draw(); toast(text); }).finally(() => { choose.disabled = false; });
    section.replaceChildren(h('h3', {}, 'Picture'), h('.row', {}, profilePicture(state.user), choose, file,
      state.user.picture && button('Remove', () => change(() => api('DELETE', '/me/picture'), 'Picture removed.'), 'link')));
  };
  draw();
  return section;
}

// Where the details of a photo are shown. It is kept with the account, so it is the same on every computer.
const LAYOUTS = [['right', 'On the right', 'Enlarged photos are larger.'], ['below', 'Below the photos', 'The fields are side by side, and more photos fit in a row.']];

function layoutSection() {
  const section = h('section.card'), draw = () => section.replaceChildren(h('h3', {}, 'Photo details'),
    h('p.small.muted', {}, 'Where the date, place, people and comments of a photo are shown. On a phone they always have their own page.'),
    h('.layouts', { role: 'group', 'aria-label': 'Where photo details are shown' }, LAYOUTS.map(([value, name, detail]) => h('button', { type: 'button', 'aria-pressed': String(state.user.layout === value), onclick: () => attempt(async () => {
      await api('PATCH', '/me', { layout: value });
      await reloadUser();
      $('.app').classList.toggle('below', value === 'below');
      draw();
      section.querySelector('[aria-pressed=true]').focus();
    }) }, h(`span.sketch.${value}-sketch`, { 'aria-hidden': 'true' }, h('span'), h('span'), h('span')), h('strong', {}, name), h('span.small.muted', {}, detail)))));
  draw();
  return section;
}

function profileSettings() {
  const { user } = state, fields = profileFields(user);
  const current = passwordBox('Current password', { id: 'current', autocomplete: 'current-password' }), next = passwordBox('New password, at least 8 characters', { id: 'next', autocomplete: 'new-password', minLength: 8 });
  return [layoutSection(), pictureSection(),
    h('section.card', {}, h('h3', {}, 'Your details'), h('p.small.muted', {}, ['You sign in as ', h('strong.login', {}, user.username), `. Your comments and changes show your first and last name, or your username while those are empty. ${isOwner() ? 'Other users cannot see your middle name, email or picture.' : 'Only you and the owner can see your middle name, email and picture.'}`]),
      settingsForm(async () => { await api('PATCH', '/me', fields.value()); await reloadUser(); }, 'Save details', fields.node)),
    h('section.card', {}, h('h3', {}, 'Password'), settingsForm(async (form) => { await api('POST', '/password', { current: current.input.value, new: next.input.value }); form.reset(); return 'Password changed. Other devices were signed out.'; }, 'Change password',
      h('input', { type: 'text', autocomplete: 'username', value: user.username, hidden: true }), current.node, next.node))];
}

// Whether someone has to choose a new password at their next sign-in.
const renewBox = (checked, onchange) => h('label.check', {}, h('input', { type: 'checkbox', checked, onchange }), 'Ask for a new password at their next sign-in');

function renewSection(user) {
  const box = renewBox(user.renew_password, (event) => attempt(async () => {
    const input = event.target, on = input.checked;
    input.disabled = true;
    try { await api('PATCH', '/users/' + user.id, { renew_password: on }); user.renew_password = on; toast(on ? `${user.username} will be asked for a new password.` : `${user.username} keeps the password they have.`); } finally { input.checked = user.renew_password; input.disabled = false; }
  }));
  return h('div', {}, box, h('p.small.muted', {}, 'They sign in with the password they have, and then have to choose another one. Where they are signed in already, they stay signed in until they sign out.'));
}

// What someone signs in with. The password itself is not kept, only a scrambled form that cannot be turned back.
const signInSection = (user, redraw) => h('.stack.signs-in', {}, h('h3', {}, 'Signing in'),
  h('dl.facts', {}, h('dt', {}, 'Username'), h('dd.login', {}, h('strong', {}, user.username)), h('dt', {}, 'Password'), h('dd', {}, h('span.muted', {}, 'Nobody can look it up, not even you. If they forgot it, send them a reset link or set a new one.'))),
  user.asked && h('.asked-reset', {}, h('p', { role: 'status' }, `Someone asked for a new password for this account on ${new Date(user.asked * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}. If it was them, send them a reset link. If not, ignore it.`),
    button('Ignore', () => attempt(async () => { await api('DELETE', `/users/${user.id}/reset`); await afterReset(redraw); }))),
  h('.row', {}, user.active && button('Create reset link', () => attempt(() => resetLink(user, redraw)), user.asked ? 'button.primary' : 'button'), button('Set a new password', () => newPasswordDialog(user, redraw))), renewSection(user));

async function afterReset(redraw) {
  await countNew();
  await redraw();
}

// A link with which someone chooses a new password without the owner knowing it.
async function resetLink(user, redraw) {
  const { address, link } = await api('POST', `/users/${user.id}/reset`), said = h('span.small.muted', { role: 'status' });
  const input = h('input.field', { id: 'reset-link', readOnly: true, value: (address || location.origin) + link, onfocus: () => input.select() });
  dialog('Reset link', h('p', {}, 'Send this to the person who signs in as ', h('strong.login', {}, user.username), ', and to nobody else. Whoever opens it can choose a new password for the account. It works once, for 24 hours.'),
    labelled('Link', input), !address && h('p.small.muted', {}, `It starts with the address you are using now, ${location.origin}. If they use another one, replace that part, or set APP_ADDRESS in the settings of the app on your server.`),
    h('.row', {}, button('Copy link', async () => { said.textContent = await copyFrom(input) ? 'Copied.' : 'Your browser did not allow copying. Select the link and copy it yourself.'; }, 'button.primary'), said));
  await afterReset(redraw);
}

function newPasswordDialog(user, redraw) {
  const { input, node } = newPasswordBox('New password, at least 8 characters', { id: 'answer' }), error = h('p.error', { role: 'alert' }), renew = renewBox(user.renew_password);
  const box = dialog('New password', h('form.stack', { onsubmit: async (event) => {
    event.preventDefault();
    try { await api('PATCH', '/users/' + user.id, { password: input.value, renew_password: renew.firstChild.checked }); box.close(); toast(`${user.username} has a new password.`); await afterReset(redraw); } catch (x) { error.textContent = x.message; }
  } }, h('p', {}, 'For the username ', h('strong.login', {}, user.username), '. They are signed out everywhere, and sign in again with this password.'), node, renew, error, h('.row', {}, h('button.button.primary', { type: 'submit' }, 'Save password'))));
  input.focus();
}

function deleteUser(user) {
  const error = h('p.error', { role: 'alert' });
  const also = { comments: false, messages: false }, stays = h('ul.stays');
  const show = () => stays.replaceChildren(...['Everything you approved, and the record of what they did.', 'Their changes that still wait for you. You can approve, modify or ignore them as usual.',
    !also.comments && 'Their comments and replies.', !also.messages && 'Their messages to others.', 'The albums they made. You can change or delete those albums.'].filter(Boolean).map((text) => h('li', {}, text)));
  const choice = (key, text) => h('label.check', {}, h('input', { type: 'checkbox', onchange: (event) => { also[key] = event.target.checked; show(); } }), text);
  show();
  const sure = button(`Delete ${user.username}`, async () => {
    sure.disabled = true;
    try { await api('DELETE', `/users/${user.id}?comments=${also.comments}&messages=${also.messages}`); box.close(); state.library = await api('GET', '/library'); renderNav(); await showUsers(); toast(`${user.username} is deleted.`); } catch (x) { error.textContent = x.message; sure.disabled = false; }
  }, 'button.danger');
  const box = dialog(`Delete ${user.name}?`, h('p', {}, 'They are signed out everywhere and can never sign in with this account again. Their password, email address, middle name, picture and the record of their visits are deleted. This cannot be undone.'),
    h('p', {}, 'Do you also want to delete what they wrote?'), choice('comments', 'Delete their comments and replies'), choice('messages', 'Delete their messages to others'),
    h('p', {}, `This stays, under the name ${user.name}:`),
    stays,
    user.active && h('p.muted', {}, 'To keep them out only for a while, choose Remove access instead.'), error, h('.row', {}, sure, button('Cancel', () => box.close())));
}

// One user: a line that opens to their details, albums and permissions.
function userSection(user, open) {
  const albums = state.library.albums.filter((a) => a.maker !== user.id), seen = new Set(albums.filter((a) => a.users.includes(user.id)).map((a) => a.id)), fields = profileFields(user);
  const check = (text, checked, onchange) => h('label.check', {}, h('input', { type: 'checkbox', checked, onchange: (e) => onchange(e.target.checked) }), text);
  const may = { can_suggest: user.can_suggest, can_comment: user.can_comment, can_make_albums: user.can_make_albums, all_photos: user.all_photos, can_family: user.can_family };
  const can = [user.can_suggest && 'suggest changes', user.can_comment && 'comment', user.can_make_albums && 'make albums', user.can_family && 'see family details'].filter(Boolean);
  const redraw = () => showUsers(user.id);
  return h('details.card', { open, 'data-user': user.id }, h('summary', {}, profilePicture(user), h('span', {}, h('strong', {}, user.name), h('span.login', {}, 'Username ', h('strong', {}, user.username)), h('span.small.muted', {}, [!user.active ? 'no access' : `${user.all_photos ? 'all photos' : plural(seen.size, 'album')}, ${can.length ? 'can ' + new Intl.ListFormat('en').format(can) : 'can only look'}`]))),
    signInSection(user, redraw),
    settingsForm(async () => { await api('PATCH', '/users/' + user.id, { ...fields.value(), ...may, albums: [...seen] }); state.library = await api('GET', '/library'); renderNav(); await redraw(); toast(`Saved ${user.username}.`); }, 'Save',
      h('h3', {}, 'Details'), fields.node,
      h('fieldset', {}, h('legend', {}, 'Photos they can see'), check('All photos', may.all_photos, (on) => { may.all_photos = on; }), h('p.small.muted', {}, 'Every photo, also the ones added later, but not those you deleted. Without this, they see only the photos in your albums that you choose below.')),
      h('fieldset', {}, h('legend', {}, 'Albums they can see'), albums.length ? albums.map((a) => check(albumTitle(a), seen.has(a.id), (on) => (on ? seen.add(a.id) : seen.delete(a.id)))) : h('p.muted', {}, 'There are no albums yet. Make one in the left pane.')),
      h('fieldset', {}, h('legend', {}, 'What they can do there'), check('Change dates, places, names, descriptions and events', may.can_suggest, (on) => { may.can_suggest = on; }), check('Comment', may.can_comment, (on) => { may.can_comment = on; }), check('Make their own albums', may.can_make_albums, (on) => { may.can_make_albums = on; }), check('See the family tree, birth and death dates, and notes', may.can_family, (on) => { may.can_family = on; }), h('p.small.muted', {}, 'They see their changes at once. You approve, modify or ignore each one before others see it as done and before it goes into a photo. New albums and comments do not wait for you, but new events and changes to an album do. Only you and they see the albums they make, until you share one with others. The family tree shows everyone in it, also people in photos they cannot see, and who may change names may change this as well.'))),
    h('.row.access', {}, button(user.active ? 'Remove access' : 'Give access back', () => attempt(async () => { await api('PATCH', '/users/' + user.id, { active: !user.active }); await redraw(); toast(user.active ? `${user.username} can no longer sign in.` : `${user.username} can sign in again.`); })),
      button('Delete user', () => deleteUser(user), 'button.danger'),
      h('p.small.muted', {}, user.active ? 'Removing access signs them out until you give it back. Deleting is for good.' : 'They cannot sign in until you give access back. Deleting is for good.')));
}

// Fills in the users, opening the one with this id.
async function showUsers(open) {
  const users = await loadNames(), list = $('#users');
  if (!list) return;
  list.replaceChildren(...(users.length ? users.map((u) => userSection(u, u.id === open)) : [h('p.muted', {}, 'No users yet.')]));
}

function usersSettings() {
  const username = h('input.field', { id: 'new-username', autocomplete: 'off', autocapitalize: 'none', required: true, maxLength: 100 }), password = newPasswordBox('First password, at least 8 characters', { id: 'new-password' }), renew = renewBox(false);
  attempt(showUsers);
  return [h('p.muted', {}, 'Each user signs in with their own username and password, and sees all photos or only the albums you share. ', button('See what they do and how often they visit', () => openActivity(), 'link')), h('.stack', { id: 'users' }),
    h('section.card', {}, h('h3', {}, 'Add a user'), settingsForm(async (form) => {
      const { id } = await api('POST', '/users', { username: username.value, password: password.input.value, renew_password: renew.firstChild.checked });
      form.reset();
      password.reset();
      await showUsers(id);
      return 'Added. Now choose above what they can see.';
    }, 'Add user', labelled('Username', username), password.node, renew))];
}

// Whether the graphics card is used, in one line and an explanation.
function gpuState() {
  const { contents, finder, gpu_image: gpuImage } = state.library, jobs = [contents, finder].filter(Boolean), all = jobs.map((job) => job.processor);
  const failed = jobs.find((job) => !job.processor && job.error), why = all.find((one) => one?.why)?.why;
  if (!jobs.length) return ['Not used', 'Finding faces and learning what photos show are both turned off.'];
  if (failed) return ['Not working', failed.error];
  if (!all.every(Boolean)) return ['Checking', 'PhotoCollab has just started and is checking what it can use.'];
  if (all.every((one) => one.gpu)) return ['GPU active', `${all[0].gpu} is working. When PhotoCollab started, it gave the same results as the CPU.`];
  if (why) return [all.some((one) => one.gpu) ? 'GPU partly in use' : 'GPU not in use', `${why}. The CPU does the work instead.`, all.find((one) => one?.details)?.details];
  return ['CPU active', gpuImage ? 'No GPU is in use.' : 'This is the normal image, which only uses the CPU. The one with the tag gpu can use an NVIDIA graphics card.'];
}

function systemDetails() {
  const [short, long, details] = gpuState(), { contents, finder } = state.library;
  return [h('.spread', {}, h('h3', {}, 'Processing'), h('strong', { id: 'gpu-state' }, short)), h('p.wrap', {}, long),
    details && h('details', { id: 'gpu-details', open: $('#gpu-details')?.open }, h('summary', {}, 'Technical details'), h('p.small.muted.wrap', {}, details)),
    [[contents, 'Learning what photos show'], [finder, 'Finding faces']].map(([job, name]) => job && h('.spread', {}, h('span', {}, name), h('span.muted', {}, !job.processor ? '' : job.processor.gpu ? 'GPU' : 'CPU')))];
}

function systemSettings() {
  wake?.();
  return [h('section.card', { id: 'system' }, systemDetails()), importSection(), backupSection(), mailSection(), guessesSection()];
}

// Where photos can be put to have them moved in.
function importSection() {
  const { folder, usual } = state.library.inbox, readme = h('a', { href: 'https://github.com/ferretfritter/photocollab/blob/main/README.md#the-import-folder', target: '_blank', rel: 'noopener' }, 'How to choose another folder');
  return h('section.card', {}, h('h3', {}, 'Import folder'),
    h('p', {}, usual ? 'Put photos in “import” inside the data folder of the app, and PhotoCollab moves them in by itself.' : `Put photos in the folder that is connected to ${folder} in the settings of the app on your server, and PhotoCollab moves them in by itself.`,
      ' They are gone from that folder afterwards, so PhotoCollab then has the only copy.'),
    h('p.small.muted', {}, readme));
}

// Where everything is kept, and whether the daily copy of the database was made.
function backupSection() {
  const { last, error, details } = state.library.backup, readme = h('a', { href: 'https://github.com/ferretfritter/photocollab/blob/main/README.md#backups', target: '_blank', rel: 'noopener' }, 'How to back up, restore or move PhotoCollab');
  return h('section.card', {}, h('h3', {}, 'Backup'),
    h('p', {}, 'Everything is in the data folder of the app: the photos in “library”, and all comments, messages, names and other details in “photocollab.db”. To save or move PhotoCollab, stop the app and copy the whole folder.'),
    error ? h('p.error', { role: 'status' }, error, ' ', details) : h('p.small.muted', { role: 'status' }, last ? `Newest daily copy of the database: ${new Date(last * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}. It is in “backups”.` : 'The first daily copy of the database is not made yet.'),
    h('p.small.muted', {}, readme));
}

// Whether links for forgotten passwords go by email.
function mailSection() {
  const missing = state.library.mail_missing, readme = h('a', { href: 'https://github.com/ferretfritter/photocollab/blob/main/README.md#forgotten-passwords', target: '_blank', rel: 'noopener' }, 'How to set up email');
  return h('section.card', {}, h('.spread', {}, h('h3', {}, 'Email for forgotten passwords'), h('strong', {}, missing.length ? 'Not set up' : 'Set up')),
    missing.length ? h('p', {}, `When someone forgets their password, you see it in the left pane and send them a link yourself. To let PhotoCollab email the link, add ${new Intl.ListFormat('en').format(missing)} to the settings of the app on your server.`)
      : settingsForm(async () => `Sent to ${(await api('POST', '/mail/test')).to}.`, 'Send me a test email', h('p', {}, 'Users with an email address in their details get the link by email. For the others, you see it in the left pane and send them a link yourself.')),
    h('p.small.muted', {}, readme));
}

// Clearing all suggested names, so that people can name faces by hand without them.
function guessesSection() {
  const section = h('section.card', { id: 'guesses' }), draw = () => section.replaceChildren(...[h('h3', {}, 'Suggested names'),
    h('p.small.muted', {}, 'Names with a question mark, such as “Mary?”, that PhotoCollab suggests for faces it is not sure about.'),
    state.library.quiet > 0 && h('p', { role: 'status' }, `No names are suggested for ${plural(state.library.quiet, 'face')} without a name.`),
    h('.row', {}, button('Clear all suggested faces', clear, 'button.danger'), state.library.quiet > 0 && button('Suggest names again', () => attempt(async () => { await save('DELETE'); toast('Names are suggested again.'); })))].filter(Boolean));
  const save = async (method) => { await api(method, '/faces/quiet'); state.library = await api('GET', '/library'); draw(); renderNav(); };
  const clear = () => attempt(async () => {
    const { guesses } = await api('GET', '/faces/photos?guesses=true');
    if (!guesses) return toast('There are no suggested names to clear.');
    const sure = button('Clear all', () => attempt(async () => { sure.disabled = true; try { await save('POST'); box.close(); toast('All suggested names are cleared.'); } finally { sure.disabled = false; } }), 'button.danger');
    const box = dialog('Clear all suggested faces?', h('p', {}, `The suggested names in ${plural(guesses, 'photo')} will be removed. The faces stay, so you can type their names yourself.`),
      h('p.small.muted', {}, 'Names that are already on a face do not change. Photos added later can get suggestions again, and “Suggest names again” in the settings brings these back.'), h('.row', {}, sure, button('Cancel', () => box.close())));
  });
  draw();
  return section;
}

// Each tab is a name, a heading and what it shows. Only the owner gets those after the first.
const SETTINGS = [['profile', 'Your profile', profileSettings], ['users', 'Users', usersSettings], ['system', 'System', systemSettings]];

function settingsView() {
  const tabs = isOwner() ? SETTINGS : SETTINGS.slice(0, 1), [name, , show] = tabs.find(([tab]) => tab === state.value) ?? tabs[0];
  return h('.settings.stack', {}, h('.titlebar', {}, h('h2', {}, 'Settings'), button('Back to photos', () => go(...(state.before ?? ['all'])))),
    tabs.length > 1 && h('.choices', {}, tabs.map(([tab, heading]) => h('button', { type: 'button', 'aria-pressed': String(tab === name), onclick: () => go('settings', tab) }, heading))), show(),
    isOwner() && h('p.small.muted', {}, `PhotoCollab ${state.library.version}. `, h('a', { href: 'https://github.com/ferretfritter/photocollab/blob/main/RELEASES.md', target: '_blank', rel: 'noopener' }, "What's new")));
}

// ---- who visits, for the owner ---------------------------------------------

const PERIODS = [['7', '7 days'], ['30', '30 days'], ['365', '12 months'], ['', 'All time']];
const ABOUT = { dates: 'Dates', names: 'Names on faces', places: 'Places', descriptions: 'Descriptions', photos: 'Other changes to photos', people: 'People and family', albums: 'Albums', events: 'Events' };
const WEEKDAYS = ['Sundays', 'Mondays', 'Tuesdays', 'Wednesdays', 'Thursdays', 'Fridays', 'Saturdays'];
const openActivity = (id = '') => go('activity', id, id && onActivity() ? [here()] : []);

function periodStart() {
  if (!state.period) return 0;
  const day = new Date();
  day.setHours(0, 0, 0, 0);
  if (state.period === '365') { day.setDate(1); day.setMonth(day.getMonth() - 11); } else day.setDate(day.getDate() - state.period + 1);
  return day / 1000;
}

async function loadActivity() {
  const request = ++listRequest;
  const activity = await api('GET', '/activity?' + new URLSearchParams({ since: periodStart(), me: state.withMe, ...(state.value && { user: state.value }) }));
  if (request !== listRequest) return false;
  Object.assign(state, { activity, photos: [], total: 0, loading: '' });
  return true;
}

// How long someone was there, such as 2 h 5 min.
function spent(seconds) {
  const minutes = Math.round(seconds / 60);
  if (!minutes) return seconds > 0 ? 'under 1 min' : '0 min';
  return [minutes >= 60 && `${Math.floor(minutes / 60).toLocaleString()} h`, minutes % 60 && `${minutes % 60} min`].filter(Boolean).join(' ');
}

const dayText = (at) => new Date(at * 1000).toLocaleDateString([], { dateStyle: 'medium' });
const momentText = (at) => new Date(at * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
const lastHere = (one) => (one.here ? 'Here now' : one.last_at ? momentText(one.last_at) : 'Not yet');

// The time on each day, or in each month if that would be too many bars.
function timeChart({ times, visits_since: first }) {
  const now = new Date(), from = new Date((periodStart() || (first ?? now / 1000)) * 1000), months = (now - from) / 86400000 > 62, bars = [];
  const key = (day) => (months ? `${day.getFullYear()}-${day.getMonth()}` : day.toDateString()), at = new Map();
  for (const day = new Date(from.getFullYear(), from.getMonth(), months ? 1 : from.getDate()); day <= now; months ? day.setMonth(day.getMonth() + 1) : day.setDate(day.getDate() + 1)) {
    const bar = { day: new Date(day), seconds: 0, visits: 0 };
    bars.push(bar);
    at.set(key(day), bar);
  }
  for (const [slot, seconds, visits] of times) { const bar = at.get(key(new Date(slot * 1000))); if (bar) { bar.seconds += seconds; bar.visits += visits; } }
  const most = Math.max(...bars.map((bar) => bar.seconds)) / 60, top = [10, 20, 40, 60, 120, 240, 480, 960].find((one) => one >= most) ?? Math.ceil(most / 1200) * 1200;
  const long = (day) => day.toLocaleDateString([], months ? { month: 'long', year: 'numeric' } : { weekday: 'long', month: 'long', day: 'numeric' });
  const short = (day) => day.toLocaleDateString([], months ? { month: 'short', year: '2-digit' } : { month: 'short', day: 'numeric' });
  const every = Math.ceil(bars.length / 6);
  return h('section.card', {}, h('h3', {}, `Time on PhotoCollab each ${months ? 'month' : 'day'}`),
    h('.chart', {}, [1, .5, 0].map((part) => h('span.scale', { style: `bottom: ${part * 100}%` }, h('span', {}, part ? spent(top * part * 60) : '0'))),
      h('.bars', { role: 'list' }, bars.map((bar, i) => h('span.bar' + (i > bars.length / 2 ? '.late' : ''), { role: 'listitem', tabIndex: 0, 'aria-label': `${long(bar.day)}: ${spent(bar.seconds)}, ${plural(bar.visits, 'visit')}` },
        h('span.fill', { style: `height: ${bar.seconds / 60 / top * 100}%` }), i % every === 0 && h('span.day', { 'aria-hidden': 'true' }, short(bar.day)),
        h('span.tip', { 'aria-hidden': 'true' }, h('strong', {}, spent(bar.seconds)), h('span', {}, plural(bar.visits, 'visit')), h('span', {}, long(bar.day))))))));
}

// A few things that stand out. Who did most is only said where there is someone to compare with.
function standsOut({ people, times, recent }, one) {
  const lines = [], visits = people.reduce((sum, p) => sum + p.visits, 0), name = (p) => (p.id === state.user.id ? 'You' : p.name);
  if (visits >= 5) {
    const days = Array(7).fill(0), hours = Array(24).fill(0), most = (list) => list.indexOf(Math.max(...list));
    for (const [slot, seconds] of times) { const then = new Date(slot * 1000); days[then.getDay()] += seconds + 1; hours[then.getHours()] += seconds + 1; }
    lines.push(['Busiest times', `${WEEKDAYS[most(days)]}, and around ${new Date(2000, 0, 1, most(hours)).toLocaleTimeString([], { hour: 'numeric' })}`]);
  }
  const best = (key) => people.filter((p) => p[key] > 0).sort((a, b) => b[key] - a[key])[0], longest = best('longest');
  if (longest) lines.push(['Longest visit', spent(longest.longest) + (one ? '' : `, ${name(longest)}`)]);
  if (one?.visits) lines.push(['Usual visit', spent(one.seconds / one.visits)]);
  if (!one && people.length > 1) for (const [key, heading, unit] of [['photos', 'Looked at the most', 'photo'], ['comments', 'Wrote the most', 'comment'], ['changes', 'Changed the most', 'change']]) if (best(key)) lines.push([heading, `${name(best(key))}, ${plural(best(key)[key], unit)}`]);
  return lines.length > 0 && h('section.card', {}, h('h3', {}, 'What stands out'), h('dl.facts.wide-facts', {}, lines.flatMap(([what, text]) => [h('dt', {}, what), h('dd', {}, text)])));
}

// Photos with how often something happened to them. A click shows one among all photos, with a way back.
function topPhotos(heading, photos, one, said) {
  return photos.length > 0 && h('section.card', {}, h('h3', {}, heading), h('.top-photos', {}, photos.map((photo) => h('button', { type: 'button', onclick: () => attempt(() => showInAll(photo.id)) },
    h('span.cover', {}, h('img', { src: `/api/photos/${photo.id}/image`, alt: '', loading: 'lazy' }), videoMark(photo)), h('strong', {}, said(photo.times)), h('span.small.muted', {}, [!one && plural(photo.people, 'person', 'people'), photo.date_label || photo.name].filter(Boolean).join(', '))))));
}

function activityTable(heading, columns, rows) {
  return h('section.card', {}, h('h3', {}, heading), h('.scroll', {}, h('table', {}, h('thead', {}, h('tr', {}, columns.map((text) => h('th', { scope: 'col' }, text)))),
    h('tbody', {}, rows.map(([first, ...rest]) => h('tr', {}, h('th', { scope: 'row' }, first), rest.map((text) => h('td', {}, typeof text === 'number' ? text.toLocaleString() : text))))))));
}

function activityView() {
  const { activity } = state, { people, about } = activity, one = state.value ? people[0] : null, sum = (key) => people.reduce((all, p) => all + p[key], 0);
  const again = () => attempt(async () => { if (await loadActivity()) renderMain(); });
  const top = h('.titlebar', {}, h('div', {}, backButton(), h('h2', {}, title()), h('p.muted', {}, one ? (one.here ? 'Here now' : one.last_at ? `Last here ${momentText(one.last_at)}` : 'Not here yet') : 'Only you can see this page.')),
    h('.choices', { role: 'group', 'aria-label': 'Which time' }, PERIODS.map(([value, text]) => h('button', { type: 'button', 'aria-pressed': String(value === state.period), onclick: () => { state.period = value; again(); } }, text))),
    !state.value && h('label.check', {}, h('input', { type: 'checkbox', checked: state.withMe, onchange: (event) => { state.withMe = event.target.checked; again(); } }), 'Include me'));
  if (!people.length) return h('.activity.stack', {}, top, h('.empty', {}, h('strong', {}, state.value ? 'This user is gone' : 'No users yet'), !state.value && h('p.muted', {}, 'Add them in the settings, under Users.')));
  const number = (text, value) => h('.figure', {}, h('span.small.muted', {}, text), h('strong', {}, typeof value === 'number' ? value.toLocaleString() : value));
  const kinds = Object.entries(about).sort((a, b) => b[1] - a[1]), known = activity.faces.map((face) => ({ ...face, ...state.library.people.find((p) => p.id === face.id) })).filter((face) => face.name);
  const user = (id) => people.find((p) => p.id === id), whole = (p) => button([profilePicture(p), h('span', {}, p.name)], () => openActivity(p.id), 'link.user');
  const before = (at) => at && at > periodStart();
  return h('.activity.stack', {}, top,
    h('.figures', {}, !one && number('People who visited', people.filter((p) => p.visits > 0).length), number('Sign-ins', sum('sign_ins')), number('Visits', sum('visits')), number('Time', sum('seconds') < 36000 ? spent(sum('seconds')) : `${Math.round(sum('seconds') / 3600).toLocaleString()} h`),
      one && number('Photos looked at', one.photos), number('Comments', sum('comments')), number('Changes', sum('changes'))),
    timeChart(activity),
    !one && activityTable('Everyone', ['Name', 'Last here', 'Sign-ins', 'Visits', 'Time', 'Photos looked at', 'Comments', 'Changes'], [...people].sort((a, b) => (b.last_at ?? 0) - (a.last_at ?? 0)).map((p) => [whole(p), lastHere(p), p.sign_ins, p.visits, spent(p.seconds), p.photos, p.comments, p.changes])),
    topPhotos('Most looked at photos', activity.looked, one, (n) => `Seen on ${plural(n, 'visit')}`), topPhotos('Most comments', activity.talked, one, (n) => plural(n, 'comment')), topPhotos('Most changed photos', activity.changed, one, (n) => plural(n, 'change')),
    h('.beside', {}, standsOut(activity, one),
      kinds.length > 0 && h('section.card', {}, h('h3', {}, 'What was changed'), h('dl.facts.wide-facts', {}, kinds.flatMap(([kind, n]) => [h('dt', {}, ABOUT[kind]), h('dd', {}, n.toLocaleString())])))),
    known.length > 0 && h('section.card', {}, h('h3', {}, 'People in the photos that were looked at most'), h('.row', {}, known.map((p) => button([p.face ? faceImage(p.face) : null, p.name], () => go('person', p.id, [here()]), 'button.seen')))),
    activity.recent.length > 0 && activityTable('Latest visits', ['When', !one && 'Who', 'Time', 'Photos looked at'].filter(Boolean), activity.recent.map((visit) => [momentText(visit.started_at), ...(one ? [] : [user(visit.user_id)?.name]), spent(visit.seconds), visit.photos])),
    (before(activity.visits_since) || before(activity.actions_since) || !activity.visits_since) && h('p.small.muted', {}, activity.visits_since ? `Visits, time and photos looked at are counted since ${dayText(activity.visits_since)}.` : 'No visits have been counted yet.', activity.actions_since && ` Sign-ins and changes are counted since ${dayText(activity.actions_since)}.`),
    h('p.small.muted', {}, 'A new visit starts after a break of half an hour. Time only counts while PhotoCollab is on the screen and being used. A photo counts once for each visit, when it was open for two seconds. People can stay signed in for 60 days, so there are fewer sign-ins than visits.'));
}

// Says that somebody is using this page, and which photo is open. It is not an action, so it goes around api(), which
// takes away an Undo that is shown. If it fails, the next one says the same.
const AWAY = 5 * 60000;
let used = Date.now(), lookedAt = null, lookTimer, lookingAt = null;
for (const event of ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchmove']) addEventListener(event, () => { used = Date.now(); }, { capture: true, passive: true });
function stillHere() {
  if (!state.user || Date.now() - used > AWAY && (!player?.video || player.video.paused)) return;
  const photo = state.photo?.id === lookedAt ? lookedAt : null;
  fetch('/api/here', { method: 'POST', keepalive: true, headers: { 'X-PhotoCollab': '1', 'Content-Type': 'application/json' }, body: JSON.stringify({ photo }) }).catch(() => {});
}
function noteLook(id) {
  if (id === lookingAt) return; // it was only loaded again
  clearTimeout(lookTimer);
  lookingAt = id;
  if (id) lookTimer = setTimeout(() => { if (state.photo?.id !== id || document.hidden) { lookingAt = null; return; } lookedAt = id; stillHere(); }, 2000);
}
setInterval(() => { if (!document.hidden) stillHere(); }, 30000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) used = Date.now(); stillHere(); }); // also as it is left, so that the last seconds count

// ---- tasks ----------------------------------------------------------------

// Work on many photos is a task: PhotoCollab does it by itself, also after this page is closed.
async function startTask(kind, body, then) {
  const { task } = await api('POST', '/tasks/' + kind, body);
  await follow(task, then);
}

// Watches a task without keeping the user from going on. `also` is said with what it did. `after` runs then instead of
// `refresh`, unless it returns false, and `undone` does so after undoing it.
async function follow(id, then = {}) {
  state.following.set(id, then);
  state.library = await api('GET', '/library');
  const task = state.library.tasks.find((one) => one.id === id);
  if (task && !task.said) toast(`${task.doing}. This goes on if you close the page.`);
  renderNav();
  wake?.();
}

// Whether the screen can be drawn again without taking away something half done.
const free = () => !state.edit && !state.selecting && !onSettings() && !onMessages() && !$('#dialog').open && !(document.activeElement?.matches('input, textarea, select') && !['search', 'find', 'sort'].includes(document.activeElement.id))
  && ![...document.querySelectorAll('.right textarea, .right input.field')].some((field) => field.value !== field.defaultValue);

const undoTask = (id, then) => async () => { const { task } = await api('POST', `/tasks/${id}/undo`); await follow(task, { after: then?.undone }); return LATER; };

// Shows what the tasks that ended just now did.
async function endTasks() {
  const { tasks: all } = state.library, then = state.following, ended = all.filter((task) => task.said && then.has(task.id));
  state.following = new Map([...then].filter(([id]) => !ended.some((task) => task.id === id))); // also one given since the list was fetched
  for (const task of all) if (!task.said && !then.has(task.id)) state.following.set(task.id); // given on another page, or before this one was opened
  for (const task of ended) if (!await then.get(task.id)?.after?.()) state.stale = true;
  if (state.stale && free()) { state.stale = false; await refresh(); }
  if (!ended.length) return;
  const last = ended.at(-1);
  toast([last.said, last.failed && `${plural(last.failed, 'photo')} could not be changed. Click it at the lower left to see why.`, then.get(last.id)?.also].filter(Boolean).join(' '), last.can_undo && undoTask(last.id, then.get(last.id)));
}

// What is still going on or went wrong, for the window with details. What was done is only in the history.
const givenTasks = () => [state.library.tasks_error && stopped('Your changes', state.library.tasks_error), ...state.library.tasks.filter((task) => !task.said || task.failed).map((task) => givenTask(task, true))].filter(Boolean);

// What was done goes from the lower left after a moment, like other messages. What went wrong stays until someone closes it.
// The history still has it. Remembered in this browser, or it would be back with the next visit.
const SAID_FOR = 10000;
const saidBefore = new Set(JSON.parse(localStorage.getItem('tasks said') ?? '[]')), leaving = new Set();
function cornerTasks() {
  for (const { id, said, failed } of state.library.tasks) {
    if (!said) { saidBefore.delete(id); continue; } // it is being tried again
    if (failed || saidBefore.has(id) || leaving.has(id)) continue;
    leaving.add(id);
    const leave = () => {
      if (document.hidden || $('#tasks .given:is(:hover, :focus-within)')) return setTimeout(leave, 2000); // someone is about to use it, or has not seen it
      leaving.delete(id);
      saidBefore.add(id);
      localStorage.setItem('tasks said', JSON.stringify([...saidBefore].slice(-50)));
      renderTasks();
    };
    setTimeout(leave, SAID_FOR);
  }
  return [state.library.tasks_error && stopped('Your changes', state.library.tasks_error), ...state.library.tasks.filter((task) => !task.said || task.failed || !saidBefore.has(task.id)).map((task) => givenTask(task))].filter(Boolean);
}

// One task with its progress, or with what it did. With `full` also which photos something went wrong with.
function givenTask(task, full) {
  const press = (key, text, action) => button(text, (event) => { event.target.disabled = true; return attempt(action).finally(() => { event.target.disabled = false; }); }, 'link', { id: `task-${key}-${task.id}${full ? '-full' : ''}` });
  const tend = (action, text) => press(action, text, async () => { await api('POST', `/tasks/${task.id}/${action}`); state.library = await api('GET', '/library'); renderTasks(); wake?.(); });
  return h(full ? 'section.card.given' : '.given', {}, h('.task', {}, h('span.name.wrap', {}, task.said ?? task.doing),
    !task.said && [h('span.muted', {}, task.done ? `${task.done.toLocaleString()} of ${task.total.toLocaleString()}` : 'Waiting'), bar({ part: task.done / task.total, name: task.doing })]),
  full && task.file && h('p.small.wrap', {}, h('strong', {}, 'Now: '), task.file),
  full && !task.said && h('p.small', {}, timeLeft(task.seconds)),
  task.failed > 0 && h('p.small.error', {}, `${plural(task.failed, 'photo')} could not be changed.`),
  full && task.problems.map(problemLine),
  full && moreProblems(task.failed - task.problems.length, task.id),
  h('.row', {}, task.can_stop && tend('stop', 'Stop'), task.can_undo && press('undo', 'Undo', undoTask(task.id)),
    task.said && task.failed > 0 && [tend('retry', 'Try again'), !full && button('Why?', tasksDialog, 'link', { id: 'task-why-' + task.id })], task.said && tend('close', 'Close')));
}

// ---- history ----------------------------------------------------------------

// What people did, the newest first, with Undo for each. The owner sees everyone, and others only themselves.
async function openHistory() {
  const said = h('p', { role: 'status' }), list = h('.done-list'), foot = h('.row');
  let shown = [], whose = '', changed = false;
  const load = async (before) => {
    const asked = whose, page = await api('GET', '/history?' + new URLSearchParams({ ...(before && { before }), ...(whose && { by: whose }) }));
    if (asked !== whose) return page; // someone else was chosen meanwhile
    shown = before ? [...shown, ...page.actions] : page.actions;
    draw(page.more);
    return page;
  };
  const older = (event) => { event.target.disabled = true; return tryIt(() => load(shown.at(-1).id)).finally(() => { event.target.disabled = false; }); };
  const tryIt = async (action) => {
    said.className = 'muted';
    try { await action(); } catch (error) { said.className = 'error'; said.replaceChildren(...errorText(error)); }
  };
  const undo = (one, event) => {
    event.target.disabled = true;
    said.className = 'muted';
    said.textContent = 'Undoing...';
    return tryIt(async () => {
      const { stays, task } = await api('POST', `/history/${one.id}/undo`);
      changed = true;
      state.library = await api('GET', '/library');
      if (task) state.following.set(task, {});
      renderNav();
      wake?.();
      await load();
      list.scrollTop = 0;
      said.textContent = `Undone: ${one.what}.${stays ? ' What was changed again since then was kept.' : ''}${task ? ' The photos follow one by one, also if you close the page.' : ''}`;
    }).finally(() => { event.target.disabled = false; });
  };
  const entry = (one) => h('li.done' + (one.undone ? '.undone' : ''), {},
    h('time.small.muted', { dateTime: new Date(one.at * 1000).toISOString() }, new Date(one.at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })),
    h('.what', {}, h('strong', {}, `${one.by} ${one.what[0].toLowerCase()}${one.what.slice(1)}`),
      one.count > 1 && h('span.muted', {}, `, ${plural(one.count, 'photo')}`),
      one.lines.map((line) => h('div.small.wrap', {}, line)), one.more > 0 && h('div.small.muted', {}, 'and more'),
      one.photos.length > 0 && h('.small-photos', {}, one.photos.map((id) => h('img', { src: `/api/photos/${id}/image`, alt: '', loading: 'lazy' })))),
    one.undone ? h('span.muted', {}, 'Undone') : one.can_undo ? button('Undo', (event) => undo(one, event), 'button', { 'aria-label': `Undo: ${one.by} ${one.what}` })
      : one.waits ? button('Review', () => { $('#dialog').close(); go('review'); }, 'button') : '');
  const draw = (more) => {
    const days = new Map();
    for (const one of shown) { const day = new Date(one.at * 1000).toLocaleDateString([], { dateStyle: 'full' }); days.set(day, [...(days.get(day) ?? []), one]); }
    list.replaceChildren(...(shown.length ? [...days].map(([day, those]) => h('section', {}, h('h3', {}, day), h('ul', {}, those.map(entry)))) : [h('p.muted', {}, 'Nothing was changed yet.')]));
    foot.replaceChildren(...(more ? [button('Show older', older)] : []));
  };
  const choose = h('select.field', { id: 'history-by', 'aria-label': 'Whose changes', onchange: () => { whose = choose.value; said.textContent = ''; tryIt(() => load()); } });
  await attempt(async () => {
    const { users } = await load();
    choose.append(h('option', { value: '' }, 'Everyone'), ...users.map((user) => h('option', { value: user.id }, user.name)));
    const filter = users.length > 1 && choose;
    dialog('History', h('.stack.history', {}, h('p.small.muted', {}, isOwner() ? 'Undo puts back what was changed. What was changed again since then stays as it is now.' : 'What you did. You can undo what still waits for the owner.'), filter, said, list, foot));
    const box = $('#dialog');
    box.addEventListener('close', () => {
      if (!changed) return;
      const { view, value } = state, lib = state.library; // what is open may be gone now
      const gone = (view === 'album' && !lib.albums.some((one) => one.id === +value)) || (view === 'person' && !lib.people.some((one) => one.id === +value));
      attempt(() => (gone ? go('all') : refresh()));
    }, { once: true });
  });
}

// ---- importing ------------------------------------------------------------

// What a job runs its models on, known once it has started. The reason is only there when a GPU was expected.
const runsOn = (processor) => processor && (processor.gpu ? `Runs on the GPU, ${processor.gpu}` : `Runs on the CPU${processor.why ? `. ${processor.why}.` : ''}`);

// The estimated time that something still takes, in steps that suit how long it is.
function timeLeft(seconds) {
  if (seconds == null) return 'Working out how much time is left';
  if (seconds < 60) return 'Less than a minute left';
  let minutes = Math.round(seconds / 60);
  if (minutes < 60) return `About ${plural(minutes, 'minute')} left`;
  if (minutes < 1440) minutes = Math.round(minutes / 5) * 5;
  const [big, small, size] = minutes < 1440 ? ['hour', 'minute', 60] : ['day', 'hour', 1440];
  const rest = Math.floor(minutes % size / (size / (small === 'hour' ? 24 : 60)));
  return `About ${[plural(Math.floor(minutes / size), big), rest && plural(rest, small)].filter(Boolean).join(' ')} left`;
}

// The same for work that PhotoCollab does by itself, and why some of it waits. It cannot be done before photos that are still being copied are here.
function timeLines(task, list) {
  if (!['Working', 'Waiting'].includes(task.state) || task.result !== undefined) return [];
  const before = task.turns && task.state === 'Waiting' && list.find((other) => other.turns && other.state === 'Working');
  const coming = task.turns && list.some((other) => other.copies && other.job.running && other.job.total > other.job.done);
  const also = [before && 'the wait', coming && 'photos that are still being copied in'].filter(Boolean);
  return [before && `Waits for its turn, because “${before.name}” is working now.${task.part > 0 ? ' It will then do the photos that came in since its last turn.' : ''}`,
    timeLeft(task.job.seconds) + (task.job.seconds != null && also.length ? `, including ${also.join(' and ')}` : '')].filter(Boolean);
}

// The work PhotoCollab does by itself. `part` is how much is done, from 0 to 1.
function tasks() {
  const { scan, inbox, pictures, enlarged, contents, finder, writer, playing, all } = state.library;
  const list = state.again.map((one) => ({ name: 'Looking again for faces', now: 'Looking again for faces', job: { running: !one.result, file: one.name }, part: one.result ? 1 : null, result: one.result, photo: one.name, detail: [one.result && `${one.name}: ${one.result}`] }));
  list.push({ name: 'Copying photos', now: scan.step, job: scan, copies: true, part: !scan.running ? 1 : scan.total ? scan.done / scan.total : null,
    detail: [scan.running && scan.total > 0 && `${scan.done.toLocaleString()} of ${plural(scan.total, 'new photo')} looked at`, (scan.running || scan.added > 0) && `${scan.added.toLocaleString()} copied`,
      scan.done > scan.added + scan.problems && `${(scan.done - scan.added - scan.problems).toLocaleString()} skipped as exact copies of others`,
      scan.problems > 0 && `${plural(scan.problems, 'file')} could not be read`, scan.note, !scan.running && scan.finished_at && `Last checked ${new Date(scan.finished_at * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}`] });
  list.push({ name: 'Import folder', now: 'Moving photos in', job: inbox, copies: true, part: inbox.running ? inbox.done / inbox.total : 1,
    detail: [inbox.running && `${inbox.done.toLocaleString()} of ${plural(inbox.total, 'new photo')} looked at`, inbox.moved > 0 && `${plural(inbox.moved, 'photo')} moved in since PhotoCollab started`,
      inbox.aside > 0 && `${plural(inbox.aside, 'file')} in “Not imported” inside the import folder, because PhotoCollab has or had the same photo`,
      inbox.others > 0 && `${plural(inbox.others, 'file')} left in the import folder, because PhotoCollab cannot open that kind`, !inbox.running && !inbox.moved && 'Photos that you put there are moved in by themselves'] });
  for (const [job, name] of [[pictures, 'Preparing larger thumbnails'], [contents, 'Learning what photos show'], [finder, 'Finding faces'], [enlarged, 'Preparing enlarged photos']]) {
    if (job) list.push({ name, now: name, job, turns: true, part: all ? Math.max(0, 1 - job.left / all) : 1, detail: [`${(all - job.left).toLocaleString()} of ${plural(all, 'photo')} done`, runsOn(job.processor)] });
  }
  if (writer.left || writer.running || writer.total || writer.error) {
    list.push({ name: 'Writing details into files', now: 'Writing details into files', job: writer, part: writer.running ? writer.done / writer.total : writer.left ? 0 : 1,
      detail: [(writer.running || !writer.left) && `${(writer.done - writer.problems).toLocaleString()} of ${plural(writer.total, 'photo')} written`, writer.problems > 0 && `${plural(writer.problems, 'file')} could not be written`] });
  }
  if (playing.left || playing.running || playing.done || playing.error) {
    list.push({ name: 'Making videos ready to play', now: 'Making videos ready to play', job: playing, part: playing.left ? playing.done / (playing.done + playing.left) : 1,
      detail: [`${playing.done.toLocaleString()} of ${plural(playing.done + playing.left, 'video')} done`] });
  }
  for (const task of list) task.state = task.job.error ? 'Stopped' : task.job.running ? 'Working' : task.part < 1 ? 'Waiting' : 'Done';
  return list;
}

// Rounded down, so that 100% always means finished.
const percent = (task) => (task.part === null ? '' : Math.floor(task.part * 100) + '%');
const bar = (task) => h('progress', { max: 1, value: task.part ?? undefined, 'aria-label': task.name });

function renderTasks() {
  const box = $('#tasks');
  if (!box || !state.library.scan) return;
  const list = tasks(), open = list.filter((task) => task.state !== 'Done' || task.result), typing = box.contains(document.activeElement) ? document.activeElement.id : '';
  box.replaceChildren(...cornerTasks(), h('button.summary', { type: 'button', id: 'tasks-open', 'aria-haspopup': 'dialog', onclick: tasksDialog },
    open.length ? open.map((task) => h('span.task', {}, h('span.name', {}, task.job.running ? task.now : task.name), h('span' + (task.state === 'Stopped' ? '.error' : '.muted'), {}, task.state === 'Working' ? percent(task) : task.state), task.photo && h('span.small.muted.file', {}, task.photo), task.result && h('span.file', {}, task.result), task.state === 'Working' && bar(task)))
      : h('span.task', {}, h('span.name', {}, 'Up to date'), h('span.muted', {}, 'Details')),
    state.library.failed.count > 0 && h('span.task', {}, h('span.name.error', {}, `${plural(state.library.failed.count, 'problem')} with files`))),
  h('.row', {}, !state.library.scan.running && button('Check for new photos', checkForPhotos, 'link', { id: 'tasks-check' }), button('History', openHistory, 'link', { id: 'tasks-history', 'aria-haspopup': 'dialog' })));
  if (typing) document.getElementById(typing)?.focus();
  $('#system')?.replaceChildren(...systemDetails().flat().filter(Boolean));
  const details = $('#task-details');
  if (details && $('#dialog').open) {
    const at = details.contains(document.activeElement) ? document.activeElement.id : '';
    details.replaceChildren(...taskDetails(list));
    if (at) document.getElementById(at)?.focus();
  }
}

const checkForPhotos = () => attempt(async () => { await api('POST', '/scan'); Object.assign(state.library.scan, { running: true, step: 'Looking for new photos', done: 0, total: 0, added: 0, problems: 0, note: null, error: null }); renderTasks(); wake?.(); });
const tasksDialog = () => { dialog('What PhotoCollab is doing', h('.stack', { id: 'task-details' }, taskDetails(tasks()))); wake?.(); };

// One file that something went wrong with. A click shows everything about it.
const problemLine = (one) => h('button.problem', { type: 'button', id: `problem-${one.kind}-${one.ref}`, 'aria-haspopup': 'dialog', onclick: () => openProblem(one) },
  one.file && h('strong', {}, one.file), h('span.error', {}, [one.what, one.why].filter(Boolean).join('. ')), h('span.see', {}, 'See details'));
const openProblem = (one) => attempt(async () => showProblem(await api('GET', '/problem?' + new URLSearchParams({ kind: one.kind, ref: one.ref }))));
const moreProblems = (count, task) => count > 0 && button(`Show all, ${count.toLocaleString()} more`, () => attempt(async () => {
  const { files } = await api('GET', '/problems' + (task ? `?task=${task}` : ''));
  problemBox(plural(files.length, 'problem') + ' with files', files.map(problemLine));
}), 'link', { id: `problems-all-${task ?? ''}` });
// A job that stopped, with the reason for it.
const stopped = (name, job) => h('button.problem', { type: 'button', id: `stopped-${name}`, 'aria-haspopup': 'dialog', onclick: () => showProblem({ what: name, why: job.error, at: job.failed_at, details: job.details }) },
  h('span.error', {}, job.error), h('span.see', {}, 'See details'));

// A window of its own, so that what is half done in another one stays.
function problemBox(heading, ...content) {
  const box = h('dialog.what-happened', { 'aria-label': heading });
  box.append(h('.stack', {}, h('.spread', {}, h('h2', {}, heading), button('Close', () => box.close(), 'link')), content));
  box.addEventListener('close', () => box.remove());
  document.body.append(box);
  box.showModal();
  return box;
}

// Exactly what went wrong with one file, or with a job.
function showProblem(one) {
  const row = (name, value) => value && h('.fact', {}, h('strong', {}, name), h('span.wrap', {}, value));
  const again = async () => {
    await api('POST', one.kind === 'task' ? `/tasks/${one.ref.split(':')[0]}/retry` : '/retry');
    document.querySelectorAll('dialog.what-happened').forEach((other) => other.close());
    state.library = await api('GET', '/library');
    renderTasks();
    wake?.();
    toast('Trying again. If it does not work, the problem is shown again.');
  };
  const box = problemBox('What went wrong', row('File', one.file), row('Original', one.original !== one.file && one.original), row('Copy', one.path !== one.file && one.path),
    row('What', one.what), row('Why', one.why), row('When', one.at && new Date(one.at * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'medium' })), row('What to do', one.tip),
    one.details ? [h('strong', {}, 'The exact error'), h('pre.exact', { tabIndex: 0 }, one.details)] : h('p.small.muted', {}, 'The exact error was not kept. Try again to see it.'),
    h('.row', {}, one.kind && one.kind !== 'change' && button('Try again', () => attempt(again), 'button.primary'),
      one.photo && button('Open photo', () => { box.close(); $('#dialog').close(); return attempt(() => showBig(one.photo)); }),
      one.details && navigator.clipboard && button('Copy the error', () => attempt(async () => { await navigator.clipboard.writeText([one.file, one.what, one.why, one.details].filter(Boolean).join('\n')); toast('Copied.'); }))));
}

// The files that something went wrong with. They are also tried again at every start.
function failedDetails() {
  const { count, files } = state.library.failed;
  return !count ? [] : [h('section.card', {}, h('.spread', {}, h('strong', {}, `${plural(count, 'problem')} with files`), button('Try again', () => attempt(async () => { await api('POST', '/retry'); state.library.failed = { count: 0, files: [] }; renderTasks(); wake?.(); }), 'button', { id: 'tasks-retry' })),
    files.map(problemLine), moreProblems(count - files.length))];
}

const STORED = { photos: 'Photos in full size', thumb: 'Thumbnails', medium: 'Larger thumbnails', large: 'Enlarged photos', full: 'Photos opened for zooming in', play: 'Copies of MKV videos to play', faces: 'Pictures of faces', database: 'Database', backups: 'Daily copies of the database', import: 'Import folder', other: 'Other files' };

// A size like the ones that a computer shows, in steps of 1,000.
function sizeText(bytes) {
  const step = Math.min(4, Math.max(1, Math.floor(Math.log10(Math.max(1, bytes)) / 3))), size = bytes / 1000 ** step;
  return `${size.toLocaleString(undefined, { maximumFractionDigits: step < 2 || size >= 100 ? 0 : 1 })} ${['', 'KB', 'MB', 'GB', 'TB'][step]}`;
}

// How many photos of each type there are, and the room that everything takes.
function storageDetails() {
  const { found, error } = state.library.storage, kept = found?.kinds.find((one) => one.kind === 'photos')?.files ?? 0;
  const row = (tag, name, files, bytes) => h('tr', {}, h('th', { scope: 'row' }, name), h(tag, {}, files.toLocaleString()), h(tag, {}, sizeText(bytes)));
  return h('section.card.stored', {}, h('.spread', {}, h('strong', {}, 'Files and storage'), found && h('span', {}, sizeText(found.bytes))), error && h('p.small.error', {}, error),
    !found ? !error && h('p.small.muted', {}, 'Being measured') : [
      h('p.small', {}, h('strong', {}, plural(kept, 'photo')), found.types.length > 0 && `: ${found.types.map((one) => `${one.files.toLocaleString()} ${one.type}`).join(', ')}`),
      h('table.small', {}, h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'What'), h('th', { scope: 'col' }, 'Files'), h('th', { scope: 'col' }, 'Storage'))),
        h('tbody', {}, found.kinds.map((one) => row('td', STORED[one.kind], one.files, one.bytes))), h('tfoot', {}, row('td', 'Total', found.files, found.bytes))),
      h('p.small.muted', {}, `${sizeText(found.free)} free on this disk. Measured at ${new Date(found.at * 1000).toLocaleTimeString([], { timeStyle: 'short' })}.`),
      h('p.small.muted', {}, `The folder that PhotoCollab copies photos from is not counted.${state.library.deleted ? ` Photos in Recently deleted are.` : ''}`)]);
}

function taskDetails(list) {
  return [...givenTasks(), ...failedDetails(), ...list.map((task) => h('section.card', {}, h('.spread', {}, h('strong', {}, task.name), h('span', {}, task.state === 'Working' ? percent(task) || 'Working' : task.state === 'Waiting' ? `Waiting, ${percent(task)}` : task.state)),
    task.state === 'Done' ? '' : bar(task), task.job.error && stopped(task.name, task.job),
    task.job.running && h('p.small.wrap', {}, h('strong', {}, task.now === task.name ? 'Now: ' : `${task.now}: `), task.job.file || 'starting'),
    timeLines(task, list).map((line) => h('p.small', {}, line)),
    task.detail.filter(Boolean).map((line) => h('p.small.muted', {}, line)))), storageDetails()];
}

// Keeps the owner's library and the tasks up to date: often while something is going on, seldom otherwise.
let watching = false, wake;
async function watchScan() {
  if (watching || !isOwner()) return;
  watching = true;
  loadNames().then(() => { if (!onSettings() && !onMessages()) renderMain(); }).catch(() => {});
  const lists = () => JSON.stringify({ ...state.library, scan: 0, finder: 0, contents: 0, inbox: 0, pictures: 0, enlarged: 0, writer: 0, playing: 0, tasks: 0, storage: 0 });
  while (state.user) {
    const busy = tasks().some((task) => task.state === 'Working' || task.state === 'Waiting');
    await new Promise((resolve) => { wake = resolve; setTimeout(resolve, $('#task-details') && $('#dialog').open || state.library.tasks.some((task) => !task.said) ? 1000 : state.library.scan.running ? 2000 : busy ? 5000 : 30000); });
    if (!state.user) break;
    if (document.hidden) continue;
    try {
      const before = state.library.all, old = lists();
      state.library = await api('GET', '/library' + ($('#task-details') && $('#dialog').open ? '?details=true' : ''));
      if (lists() === old) renderTasks(); else renderNav();
      await endTasks();
      if (state.library.all !== before && state.photos.length < 200 && !state.edit && !state.big && !state.selecting && !state.q && !onSettings() && !onMessages()) { await loadPhotos(); renderMain(); }
    } catch { /* the next action reports a lost connection */ }
  }
  watching = false;
}

// ---- messages between users ------------------------------------------------

// While messages are open they are looked for more often than the badge is.
setInterval(() => { if (state.user && onMessages() && !document.hidden) $('.messages')?.update().catch(() => {}); }, 3000); // the next action reports a lost connection
document.addEventListener('visibilitychange', () => { if (state.user && !document.hidden) checkAlerts().catch(() => {}); });

function openMessages(id = '') {
  if (onMessages() && String(id) === state.value) return;
  return go('messages', id);
}

const chatName = (chat) => chat.name || (chat.people.length ? new Intl.ListFormat('en').format(chat.people.map((one) => one.name)) : 'Only you');
const chatPicture = (chat) => (chat.group ? h('span.portrait.group', { 'aria-hidden': 'true' }, String(chat.people.length + 1)) : profilePicture({ ...chat.people[0], username: chat.people[0].name }));
// The time if it was today, and otherwise the day.
const whenShort = (at) => { const then = new Date(at * 1000); return then.toDateString() === new Date().toDateString() ? then.toLocaleTimeString(undefined, { timeStyle: 'short' }) : then.toLocaleDateString(undefined, { dateStyle: 'medium' }); };

// Boxes to choose people with. `chosen` is the set of their numbers.
const peopleBoxes = (people, chosen, changed) => h('.people-boxes', {}, people.map((one) => h('label.check', {}, h('input', { type: 'checkbox', checked: chosen.has(one.id), onchange: (event) => { if (event.target.checked) chosen.add(one.id); else chosen.delete(one.id); changed?.(); } }), profilePicture({ ...one, username: one.name }), one.name)));

function messagesView() {
  const list = h('.chats'), pane = h('section.chat', { 'aria-label': 'Conversation' }), id = +state.value || null;
  const page = h('.messages' + (state.value ? '.opened' : ''), { 'data-chat': state.value }, h('.chat-list', {}, h('.spread', {}, h('h2', {}, 'Messages'), button('New message', () => openMessages('new'))), list), pane);
  const back = () => button('Back', () => openMessages(), 'button.phone'), nothing = (text) => h('p.muted.nothing', {}, text);
  let seen = '', limit = 100, request = 0, talk = null, open = null;

  const drawList = (chats) => list.replaceChildren(...(chats.length ? chats.map((chat) => h('button.nav', { type: 'button', 'aria-current': String(chat.id === id), onclick: () => openMessages(chat.id) }, chatPicture(chat),
    h('span.name', {}, h('strong', {}, chatName(chat)), h('span.small.muted', {}, chat.last ? `${chat.last.mine ? 'You: ' : chat.group ? chat.last.by + ': ' : ''}${chat.last.text}` : 'No messages yet')),
    h('span.when', {}, chat.last && h('span.small.muted', {}, whenShort(chat.last.at)), chat.unread > 0 && h('span.count.hot', { 'aria-label': plural(chat.unread, 'new message') }, String(chat.unread))))) : [h('p.muted', {}, 'No messages yet.')]));

  const earlier = button('Show earlier messages', () => attempt(async () => {
    limit += 200;
    const from = talk.scrollHeight - talk.scrollTop;
    await page.update();
    talk.scrollTop = talk.scrollHeight - from;
  }), 'link.earlier');

  const drawChat = (chat) => {
    const reach = chat.people.some((one) => one.active), atEnd = !talk || talk.scrollHeight - talk.scrollTop - talk.clientHeight < 60;
    if (!talk || reach !== open) { // what is being written stays when only the messages change
      open = reach;
      const node = conversation({ key: 'chat ' + id, messages: chat.messages, label: 'Write a message', empty: 'No messages yet.', remove: async (message) => { await api('DELETE', `/chats/${id}/messages/${message.id}`); await page.update(); },
        ...(reach && { send: async (text, reply_to) => { await api('POST', `/chats/${id}/messages`, { text, reply_to }); talk.scrollTop = talk.scrollHeight; await page.update(); } }) });
      pane.replaceChildren(h('.chat-head'), node, reach ? '' : h('p.muted.closed', {}, chat.group ? 'There is no one else in this group now.' : `${chat.people[0].name} can no longer sign in.`));
      talk = node.querySelector('.said');
      talk.before(earlier);
      if (matchMedia('(pointer: fine)').matches) node.querySelector('textarea')?.focus();
    } else talk.parentNode.show(chat.messages);
    earlier.hidden = !chat.more;
    pane.querySelector('.chat-head').replaceChildren(back(), chatPicture(chat), h('.grow', {}, h('h3', {}, chatName(chat)), chat.group && chat.name && h('p.small.muted', {}, ['You', ...chat.people.map((one) => one.name)].join(', '))),
      chat.group ? button('Group', () => groupDialog(chat)) : '');
    if (atEnd) talk.scrollTop = talk.scrollHeight;
  };

  const groupDialog = (chat) => attempt(async () => {
    const people = (await api('GET', '/chats/people')).filter((one) => !chat.people.some((other) => other.id === one.id)), add = new Set();
    const name = h('input.field', { value: chat.name, maxLength: 100, placeholder: chatName({ ...chat, name: '' }) }), error = h('p.error', { role: 'alert' });
    const save = async (event) => {
      event.preventDefault();
      try { await api('PATCH', '/chats/' + id, { ...(name.value !== chat.name && { name: name.value }), add: [...add] }); box.close(); await page.update(); } catch (e) { error.replaceChildren(...errorText(e)); }
    };
    const box = dialog('Group settings', h('form.stack', { onsubmit: save }, labelled('Name of the group', name), h('p.small.muted', {}, `In this group: ${['you', ...chat.people.map((one) => one.name)].join(', ')}`),
      people.length > 0 && h('fieldset', {}, h('legend', {}, 'Add people'), h('p.small.muted', {}, 'They see what is written from now on.'), peopleBoxes(people, add)), error,
      h('.row', {}, h('button.button.primary', { type: 'submit' }, 'Save'), h('span.grow'), button('Leave this group', () => attempt(async () => { await api('POST', `/chats/${id}/leave`); box.close(); await openMessages(); toast('You left the group.'); }), 'button.danger'))));
  });

  const drawNew = async () => {
    const people = await api('GET', '/chats/people'), chosen = new Set(), name = h('input.field', { maxLength: 100 }), named = h('label', { hidden: true }, 'Name of the group, if you like', name);
    const node = conversation({ key: 'new chat', messages: [], label: 'Write a message', empty: '', send: async (text) => {
      if (!chosen.size) throw new Error('Choose who to write to.');
      openMessages((await api('POST', '/chats', { users: [...chosen], name: chosen.size > 1 ? name.value : '', text })).id);
    } });
    pane.replaceChildren(h('.chat-head', {}, back(), h('h3', {}, 'New message')), ...(people.length ? [node] : [nothing(isOwner() ? 'There is no one to write to yet. Add users in the settings.' : 'There is no one to write to yet.')]));
    node.querySelector('.said').replaceChildren(h('fieldset', {}, h('legend', {}, 'To'), h('p.small.muted', {}, 'Choose one person, or more to make a group.'), peopleBoxes(people, chosen, () => { named.hidden = chosen.size < 2; })), named);
  };

  page.update = async () => {
    const mine = ++request, [chats, chat] = await Promise.all([api('GET', '/chats'), id && api('GET', `/chats/${id}?limit=${limit}`).catch((error) => { if (error.status === 404) return null; throw error; })]);
    if (mine !== request || !page.isConnected) return;
    if (id && !chat) return openMessages();
    const now = JSON.stringify([chats, chat, new Date().toDateString()]);
    if (now !== seen) { // drawing the same again would take away what is selected
      seen = now;
      drawList(chats);
      if (chat) drawChat(chat);
    }
    if (chat?.unread && chat.messages.length && !document.hidden) {
      state.alerts.messages = (await api('POST', `/chats/${id}/read`, { id: chat.messages.at(-1).id })).unread;
      showAlerts();
      await page.update();
    }
  };
  if (state.value === 'new') attempt(drawNew); else if (!id) pane.append(nothing('Choose a conversation, or start a new one. Only the people in a conversation can read it.'));
  queueMicrotask(() => attempt(page.update));
  return page;
}

attempt(() => (resetToken() ? resetPassword(resetToken()) : boot()));
