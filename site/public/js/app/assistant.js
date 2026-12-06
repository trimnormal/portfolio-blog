// Household assistant page. Two ways in, one shared transcript:
//
//  Type  -> POST /api/assistant/message (text in, text out). No audio, no live session.
//  Voice -> "Start voice chat": POST /api/assistant/connect -> pre-signed wss:// URL -> live
//           conversation with the voice model (mic -> 16 kHz PCM16, 24 kHz speech back).
//
// Both use one AgentCore session per page (chatId), so they share the conversation, and keeping
// that session warm means neither the first message nor "Start voice chat" waits for a cold start.
//
// Rendering uses textContent only (CSP, and no HTML injection from transcripts or replies).
import { api } from './common.js';

const PLAYBACK_RATE = 24000;
const SPEAKING_TAIL_MS = 400; // keep the mic gated briefly after the assistant stops (room echo)

const el = (id) => document.getElementById(id);
const transcriptEl = el('transcript');
const emptyNote = el('empty-note');
const textForm = el('text-form');
const textInput = el('text-input');
const sendBtn = el('send-btn');
const voiceStart = el('voice-start');
const voiceLive = el('voice-live');
const voiceState = el('voice-state');
const voiceMute = el('voice-mute');
const voiceEnd = el('voice-end');
const voiceNote = el('voice-note');
const bargeIn = el('barge-in');
const voiceChoice = el('voice-choice');

// The chosen voice is remembered on this device; the API and agent both check it's a known one.
const VOICE_KEY = 'assistant-voice';
try {
  const saved = localStorage.getItem(VOICE_KEY);
  if (saved && [...voiceChoice.options].some((o) => o.value === saved)) voiceChoice.value = saved;
} catch {} // storage blocked: fall back to the default
voiceChoice.addEventListener('change', () => {
  try {
    localStorage.setItem(VOICE_KEY, voiceChoice.value);
  } catch {}
});

const chatId = crypto.randomUUID(); // this page's session: shared by typing and voice

// --- Keep the session warm while someone is around -------------------------------------------
// AgentCore reclaims a session after 5 idle minutes. Re-warm every 4 minutes, but only within
// 20 minutes of the last activity, so an abandoned tab stops keeping a microVM alive.
const WARM_EVERY_MS = 4 * 60 * 1000;
const STAY_WARM_FOR_MS = 20 * 60 * 1000;
let lastActivity = Date.now();
let lastWarm = 0;

function warm() {
  if (document.hidden || Date.now() - lastActivity > STAY_WARM_FOR_MS) return;
  if (Date.now() - lastWarm < 30 * 1000) return;
  lastWarm = Date.now();
  api('POST', '/api/assistant/message', { warm: true, chatId }).catch(() => {}); // best effort
}

function touch() {
  lastActivity = Date.now();
}

warm();
setInterval(warm, WARM_EVERY_MS);
document.addEventListener('visibilitychange', () => { if (!document.hidden) { touch(); warm(); } });
for (const evt of ['pointerdown', 'keydown']) document.addEventListener(evt, touch, { passive: true });

// --- Transcript ------------------------------------------------------------------------------

const voiceLines = new Map(); // voice transcript content id -> line

function addLine(role, { voice = false, pending = false, photoUrls = [] } = {}) {
  if (emptyNote) emptyNote.remove();
  const p = document.createElement('p');
  p.className = `line ${role}${pending ? ' pending' : ''}`;
  const who = document.createElement('strong');
  who.textContent = (role === 'user' ? 'You' : 'Assistant') + (voice ? ' (voice)' : '') + ': ';
  const text = document.createElement('span');
  text.className = 'line-text';
  p.append(who);
  if (photoUrls.length) {
    const strip = document.createElement('span');
    strip.className = 'line-photos';
    photoUrls.forEach((url, i) => {
      const img = document.createElement('img');
      img.className = 'line-photo';
      img.src = url;
      img.alt = photoUrls.length > 1 ? `Photo ${i + 1} you sent` : 'Photo you sent';
      strip.append(img);
    });
    p.append(strip);
  }
  p.append(text);
  transcriptEl.append(p);
  transcriptEl.scrollTop = transcriptEl.scrollHeight;
  return p;
}

function setLineText(p, text, { append = false, pending = false } = {}) {
  const span = p.querySelector('.line-text');
  span.textContent = append ? span.textContent + text : text;
  p.classList.toggle('pending', pending);
  transcriptEl.scrollTop = transcriptEl.scrollHeight;
}

// --- Photos ----------------------------------------------------------------------------------
// Downscale and re-encode in the browser: smaller uploads, and drawing to a canvas drops the
// photo's EXIF metadata (camera, time, GPS location) before anything leaves the device.

const MAX_EDGE = 1600;
const MAX_PHOTOS = 5; // the API and agent accept at most five per message
const photoInput = el('photo-input');
const photoBtn = el('photo-btn');
const photoChips = el('photo-chips');
const photoNote = el('photo-note');
let pendingPhotos = []; // [{ blob, url }]

function loadImage(url) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("couldn't read that image"));
    img.src = url;
  });
}

async function prepareJpeg(file) {
  const source = URL.createObjectURL(file);
  try {
    const img = await loadImage(source); // browsers apply EXIF orientation when decoding
    const scale = Math.min(1, MAX_EDGE / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
    return await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.85));
  } finally {
    URL.revokeObjectURL(source);
  }
}

function renderPhotoChips() {
  photoChips.replaceChildren();
  pendingPhotos.forEach((photo, i) => {
    const chip = document.createElement('span');
    chip.className = 'photo-chip';
    const img = document.createElement('img');
    img.src = photo.url;
    img.alt = `Photo ${i + 1} to send`;
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = '✕';
    remove.title = `Remove photo ${i + 1}`;
    remove.addEventListener('click', () => {
      URL.revokeObjectURL(photo.url);
      pendingPhotos = pendingPhotos.filter((p) => p !== photo);
      photoNote.textContent = '';
      renderPhotoChips();
    });
    chip.append(img, remove);
    photoChips.append(chip);
  });
  photoChips.hidden = pendingPhotos.length === 0;
  photoBtn.textContent = pendingPhotos.length ? `\u{1F4F7} Photos (${pendingPhotos.length}/${MAX_PHOTOS})` : '\u{1F4F7} Photos';
}

function takePendingPhotos() {
  const photos = pendingPhotos; // the transcript now owns the preview URLs
  pendingPhotos = [];
  photoInput.value = '';
  photoNote.textContent = '';
  renderPhotoChips();
  return photos;
}

photoBtn.addEventListener('click', () => {
  if (pendingPhotos.length >= MAX_PHOTOS) {
    photoNote.textContent = `Up to ${MAX_PHOTOS} photos per message.`;
    return;
  }
  photoInput.click();
});
photoInput.addEventListener('change', async () => {
  const files = [...(photoInput.files || [])];
  photoInput.value = ''; // picking the same photo again still fires change
  const room = MAX_PHOTOS - pendingPhotos.length;
  const notes = [];
  if (files.length > room) notes.push(`Only ${MAX_PHOTOS} photos fit in one message, so I kept the first ${room}.`);
  const results = await Promise.allSettled(files.slice(0, room).map(prepareJpeg));
  for (const r of results) {
    if (r.status === 'fulfilled' && r.value) pendingPhotos.push({ blob: r.value, url: URL.createObjectURL(r.value) });
  }
  const failed = results.filter((r) => r.status !== 'fulfilled' || !r.value).length;
  if (failed) notes.push(`${failed === 1 ? "One photo couldn't" : `${failed} photos couldn't`} be read; try a JPEG or PNG.`);
  photoNote.textContent = notes.join(' ');
  renderPhotoChips();
  textInput.focus();
});

async function uploadPhoto(blob) {
  const upload = await api('POST', '/api/assistant/upload-url', { chatId });
  if (blob.size > upload.maxBytes) throw new Error('photo is too large');
  const form = new FormData();
  for (const [k, v] of Object.entries(upload.fields)) form.append(k, v);
  form.append('file', blob, 'photo.jpg'); // the file must be the last field
  const res = await fetch(upload.url, { method: 'POST', body: form });
  if (!res.ok) throw new Error('upload failed');
  return upload.key;
}

// --- Proposal card -----------------------------------------------------------------------------
// For photos, the assistant proposes changes instead of making them. Each row has a checkbox and
// editable fields; Apply sends only the ticked rows, and the agent applies them once.
// The session has one open draft that photos, typing and voice all add to, so the same proposal
// arrives again as it grows: its card is replaced, keeping the rows' ticks and edits (by rowId),
// and Apply names the revision it showed so rows it never showed can't be applied.

const LOCATIONS = ['pantry', 'fridge', 'freezer', 'spices', 'other'];
const ACTION_LABELS = { add: 'Add', increase: 'Add to', decrease: 'Use from', remove: 'Remove' };

function make(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function fmt(n) {
  return String(Math.round(Number(n) * 1000) / 1000);
}

function proposalRow(row) {
  const li = make('li', { className: `proposal-row ${row.action}` });
  const pick = make('input', { type: 'checkbox', checked: true });
  pick.setAttribute('aria-label', `${ACTION_LABELS[row.action]} ${row.name}`);
  const head = make('label', { className: 'row-pick' }, pick, make('span', { className: 'row-action', textContent: ACTION_LABELS[row.action] }));
  li.append(head);
  const fields = {};
  const dirty = new Set(); // fields the person changed: kept when the card is redrawn
  const qty = () => {
    const input = make('input', { type: 'number', min: '0', step: 'any', inputMode: 'decimal', value: fmt(row.quantity), className: 'row-qty' });
    input.setAttribute('aria-label', `Amount for ${row.name}`);
    fields.quantity = input;
    return input;
  };
  if (row.action === 'add') {
    fields.name = make('input', { value: row.name, maxLength: 100, className: 'row-name' });
    fields.name.setAttribute('aria-label', 'Item name');
    fields.unit = make('input', { value: row.unit || '', maxLength: 20, placeholder: 'unit', className: 'row-unit' });
    fields.unit.setAttribute('aria-label', `Unit for ${row.name}`);
    fields.location = make('select', { className: 'row-loc' }, ...LOCATIONS.map((l) => make('option', { value: l, textContent: l })));
    fields.location.value = row.location;
    fields.location.setAttribute('aria-label', `Location for ${row.name}`);
    li.append(fields.name, qty(), fields.unit, fields.location);
  } else {
    const have = `${row.location}, have ${fmt(row.current)}${row.unit ? ' ' + row.unit : ''}`;
    li.append(make('span', { className: 'row-name', textContent: row.name }));
    if (row.action !== 'remove') li.append(qty(), make('span', { className: 'row-unit', textContent: row.unit || '' }));
    li.append(make('span', { className: 'row-have meta', textContent: `(${have})` }));
  }
  if (row.note) li.append(make('span', { className: 'row-note meta', textContent: row.note }));
  pick.addEventListener('change', () => li.classList.toggle('unpicked', !pick.checked));
  for (const [key, input] of Object.entries(fields)) input.addEventListener('input', () => dirty.add(key));
  return { li, pick, fields, dirty, row };
}

const cards = new Map(); // proposal id -> { card, rows, finish }

function renderProposal(proposal) {
  const prev = cards.get(proposal.id);
  if (proposal.status !== 'pending') {
    // Applied or dismissed in words: close the card the page already shows.
    if (prev && !prev.card.classList.contains('done')) {
      prev.finish(proposal.status === 'applied' ? 'Applied.' : 'Dismissed. Nothing changed.');
    }
    return;
  }
  const rows = proposal.rows.map(proposalRow);
  let focusTarget = null;
  if (prev) {
    const kept = new Map(prev.rows.map((r) => [r.row.rowId, r]));
    for (const r of rows) {
      const old = kept.get(r.row.rowId);
      if (!old) continue;
      r.pick.checked = old.pick.checked;
      r.li.classList.toggle('unpicked', !r.pick.checked);
      if (old.pick === document.activeElement) focusTarget = r.pick;
      for (const [key, input] of Object.entries(r.fields)) {
        if (old.fields[key] === document.activeElement) focusTarget = input;
        // Keep an edit unless the draft changed that value since (e.g. a second sighting added one).
        if (!old.dirty.has(key) || String(old.row[key] ?? '') !== String(r.row[key] ?? '')) continue;
        input.value = old.fields[key].value;
        r.dirty.add(key);
      }
    }
  }
  const apply = make('button', { type: 'button', className: 'proposal-apply' });
  const dismiss = make('button', { type: 'button', textContent: 'Dismiss' });
  const result = make('p', { className: 'proposal-result' });
  result.setAttribute('role', 'status');
  const count = () => {
    const n = rows.filter((r) => r.pick.checked).length;
    apply.textContent = `Apply ${n} change${n === 1 ? '' : 's'}`;
    apply.disabled = n === 0;
  };
  rows.forEach((r) => r.pick.addEventListener('change', count));
  count();

  const card = make(
    'section',
    { className: 'proposal' },
    make('p', { className: 'proposal-head', textContent: 'Proposed changes. Untick anything wrong and fix the amounts, then apply.' }),
    make('ul', { className: 'proposal-rows' }, ...rows.map((r) => r.li)),
    make('p', { className: 'proposal-actions' }, apply, dismiss),
    result,
  );
  card.setAttribute('aria-label', 'Proposed inventory changes');

  const finish = (text) => {
    card.classList.add('done');
    for (const r of rows) {
      r.pick.disabled = true;
      Object.values(r.fields).forEach((f) => (f.disabled = true));
    }
    apply.hidden = dismiss.hidden = true;
    result.textContent = text;
  };

  async function send(dismissing) {
    const selected = [];
    if (!dismissing) {
      for (const r of rows.filter((x) => x.pick.checked)) {
        const edit = { index: r.row.index };
        for (const [key, input] of Object.entries(r.fields)) {
          if (key === 'quantity') {
            const n = Number(input.value);
            if (input.value.trim() === '' || !Number.isFinite(n) || n < 0) {
              result.textContent = `Check the amount for ${r.row.name}.`;
              input.focus();
              return;
            }
            edit.quantity = n;
          } else {
            edit[key] = input.value.trim();
          }
        }
        if (edit.name === '') {
          result.textContent = 'Every new item needs a name.';
          r.fields.name.focus();
          return;
        }
        selected.push(edit);
      }
    }
    apply.disabled = dismiss.disabled = true;
    result.textContent = dismissing ? 'Dismissing…' : 'Saving…';
    try {
      const body = {
        chatId,
        proposalId: proposal.id,
        revision: proposal.revision,
        rows: selected,
        ...(dismissing ? { dismiss: true } : {}),
      };
      const res = await api('POST', '/api/assistant/apply', body);
      finish(res.status === 'dismissed' ? 'Dismissed. Nothing changed.' : res.summary);
    } catch (err) {
      if (/already|expired/i.test(err.message)) finish(err.message);
      else if (/changed since/i.test(err.message)) {
        // A photo or request added to the draft meanwhile; its updated card is on the way.
        result.textContent = err.message;
        count();
        dismiss.disabled = false;
      } else {
        result.textContent = `Couldn't save (${err.message}). Try again.`;
        count();
        dismiss.disabled = false;
      }
    }
  }
  apply.addEventListener('click', () => { touch(); send(false); });
  dismiss.addEventListener('click', () => { touch(); send(true); });

  if (prev) prev.card.remove();
  cards.set(proposal.id, { card, rows, finish });
  transcriptEl.append(card);
  transcriptEl.scrollTop = transcriptEl.scrollHeight;
  if (focusTarget) focusTarget.focus();
}

// --- Text chat -------------------------------------------------------------------------------

textForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const text = textInput.value.trim();
  if (!text && !pendingPhotos.length) return;
  const photos = takePendingPhotos();
  setLineText(addLine('user', { photoUrls: photos.map((p) => p.url) }), text);
  const reply = addLine('assistant', { pending: true });
  const many = photos.length > 1;
  setLineText(reply, photos.length ? `uploading ${many ? `${photos.length} photos` : 'photo'}…` : 'thinking…', { pending: true });
  textInput.value = '';
  textInput.disabled = sendBtn.disabled = photoBtn.disabled = true;
  try {
    const body = { text, chatId };
    if (photos.length) {
      body.imageKeys = await Promise.all(photos.map((p) => uploadPhoto(p.blob)));
      setLineText(reply, `looking at your photo${many ? 's' : ''}…`, { pending: true });
    }
    const res = await api('POST', '/api/assistant/message', body);
    setLineText(reply, res.reply);
    if (res.proposal) renderProposal(res.proposal);
  } catch (err) {
    setLineText(reply, `Sorry, something went wrong (${err.message}). Try again.`);
  } finally {
    textInput.disabled = sendBtn.disabled = photoBtn.disabled = false;
    textInput.focus();
  }
});

// --- Voice chat ------------------------------------------------------------------------------

let ws = null;
let captureCtx = null;
let playbackCtx = null;
let playbackNode = null;
let micStream = null;
let muted = false;
let speaking = false;
let speakingUntil = 0;
let toolBusy = false;

function showVoice(on) {
  voiceStart.hidden = on;
  voiceLive.hidden = !on;
  voiceLive.classList.toggle('active', on);
}

function refreshVoiceState() {
  if (!ws) return;
  if (speaking) voiceState.textContent = 'Speaking…';
  else if (toolBusy) voiceState.textContent = 'Checking the household records…';
  else if (muted) voiceState.textContent = 'Mic muted';
  else voiceState.textContent = 'Listening…';
}

function micGated() {
  // Unless the family member opted in to interrupting (headphones), don't let the
  // assistant hear itself through the speakers.
  return muted || (!bargeIn.checked && (speaking || performance.now() < speakingUntil));
}

function b64FromBuffer(buffer) {
  const bytes = new Uint8Array(buffer);
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

function float32FromB64Pcm16(b64) {
  const bin = atob(b64);
  const out = new Float32Array(bin.length >> 1);
  for (let i = 0; i < out.length; i++) {
    let v = bin.charCodeAt(2 * i) | (bin.charCodeAt(2 * i + 1) << 8);
    if (v >= 0x8000) v -= 0x10000;
    out[i] = v / 0x8000;
  }
  return out;
}

function send(msg) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

async function setUpAudio() {
  // Created inside the click handler (required on iOS).
  playbackCtx = new AudioContext({ sampleRate: PLAYBACK_RATE });
  await playbackCtx.audioWorklet.addModule('/js/app/pcm-playback-worklet.js');
  playbackNode = new AudioWorkletNode(playbackCtx, 'pcm-playback', { outputChannelCount: [1] });
  playbackNode.connect(playbackCtx.destination);
  playbackNode.port.onmessage = (e) => {
    speaking = e.data.playing;
    if (speaking) toolBusy = false;
    else speakingUntil = performance.now() + SPEAKING_TAIL_MS;
    refreshVoiceState();
  };

  micStream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  captureCtx = new AudioContext();
  await captureCtx.audioWorklet.addModule('/js/app/pcm-capture-worklet.js');
  const capture = new AudioWorkletNode(captureCtx, 'pcm-capture');
  capture.port.onmessage = (e) => {
    // While gated nothing is sent; the agent feeds the voice model silence instead.
    if (!micGated()) send({ type: 'audio', data: b64FromBuffer(e.data) });
  };
  captureCtx.createMediaStreamSource(micStream).connect(capture);
}

function handleVoiceFrame(msg) {
  switch (msg.type) {
    case 'audio':
      playbackNode.port.postMessage(float32FromB64Pcm16(msg.data).buffer);
      break;
    case 'transcript': {
      let line = voiceLines.get(msg.id);
      if (!line) {
        line = addLine(msg.role, { voice: true });
        voiceLines.set(msg.id, line);
      }
      setLineText(line, msg.text, { append: !msg.final });
      break;
    }
    case 'tool':
      toolBusy = true;
      refreshVoiceState();
      break;
    case 'proposal':
      renderProposal(msg.proposal);
      break;
    case 'interrupted':
      playbackNode.port.postMessage({ type: 'clear' });
      break;
    case 'status':
      voiceNote.textContent = msg.text;
      break;
    case 'error':
      voiceNote.textContent = `Problem: ${msg.text}`;
      break;
  }
}

function stopVoice(note) {
  if (micStream) micStream.getTracks().forEach((t) => t.stop());
  for (const ctx of [captureCtx, playbackCtx]) if (ctx && ctx.state !== 'closed') ctx.close();
  micStream = captureCtx = playbackCtx = playbackNode = null;
  const socket = ws;
  ws = null;
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ type: 'stop' }));
    socket.close();
  }
  speaking = toolBusy = muted = false;
  voiceMute.textContent = 'Mute mic';
  showVoice(false);
  if (note !== undefined) voiceNote.textContent = note;
}

voiceStart.addEventListener('click', async () => {
  voiceNote.textContent = '';
  showVoice(true);
  voiceState.textContent = 'Connecting…';
  try {
    await setUpAudio();
  } catch {
    stopVoice('Voice chat needs microphone access. You can still type.');
    return;
  }
  try {
    const { url } = await api('POST', '/api/assistant/connect', {
      chatId,
      ...(voiceChoice.value ? { voice: voiceChoice.value } : {}),
    });
    await new Promise((resolve, reject) => {
      ws = new WebSocket(url);
      ws.onopen = resolve;
      ws.onerror = () => reject(new Error('could not reach the assistant'));
      ws.onmessage = (e) => handleVoiceFrame(JSON.parse(e.data));
      ws.onclose = () => {
        if (ws) stopVoice(voiceNote.textContent || 'Voice chat ended.');
      };
    });
    refreshVoiceState();
  } catch (err) {
    stopVoice(`Couldn't start voice chat: ${err.message}.`);
  }
});

voiceMute.addEventListener('click', () => {
  muted = !muted;
  voiceMute.textContent = muted ? 'Unmute mic' : 'Mute mic';
  refreshVoiceState();
});

voiceEnd.addEventListener('click', () => stopVoice('Voice chat ended.'));
window.addEventListener('pagehide', () => stopVoice());
