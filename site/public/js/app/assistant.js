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

function addLine(role, { voice = false, pending = false, photoUrl = null } = {}) {
  if (emptyNote) emptyNote.remove();
  const p = document.createElement('p');
  p.className = `line ${role}${pending ? ' pending' : ''}`;
  const who = document.createElement('strong');
  who.textContent = (role === 'user' ? 'You' : 'Assistant') + (voice ? ' (voice)' : '') + ': ';
  const text = document.createElement('span');
  p.append(who);
  if (photoUrl) {
    const img = document.createElement('img');
    img.className = 'line-photo';
    img.src = photoUrl;
    img.alt = 'Photo you sent';
    p.append(img);
  }
  p.append(text);
  transcriptEl.append(p);
  transcriptEl.scrollTop = transcriptEl.scrollHeight;
  return p;
}

function setLineText(p, text, { append = false, pending = false } = {}) {
  const span = p.querySelector('span');
  span.textContent = append ? span.textContent + text : text;
  p.classList.toggle('pending', pending);
  transcriptEl.scrollTop = transcriptEl.scrollHeight;
}

// --- Photos ----------------------------------------------------------------------------------
// Downscale and re-encode in the browser: smaller uploads, and drawing to a canvas drops the
// photo's EXIF metadata (camera, time, GPS location) before anything leaves the device.

const MAX_EDGE = 1600;
const photoInput = el('photo-input');
const photoBtn = el('photo-btn');
const photoChip = el('photo-chip');
const photoPreview = el('photo-preview');
const photoRemove = el('photo-remove');
let pendingPhoto = null; // { blob, url }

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

function clearPhoto() {
  if (pendingPhoto) URL.revokeObjectURL(pendingPhoto.url);
  pendingPhoto = null;
  photoInput.value = '';
  photoChip.hidden = true;
}

photoBtn.addEventListener('click', () => photoInput.click());
photoRemove.addEventListener('click', clearPhoto);
photoInput.addEventListener('change', async () => {
  const file = photoInput.files && photoInput.files[0];
  if (!file) return;
  try {
    const blob = await prepareJpeg(file);
    clearPhoto();
    pendingPhoto = { blob, url: URL.createObjectURL(blob) };
    photoPreview.src = pendingPhoto.url;
    photoChip.hidden = false;
    textInput.focus();
  } catch (err) {
    clearPhoto();
    alert(`Sorry, ${err.message}.`);
  }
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

// --- Text chat -------------------------------------------------------------------------------

textForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const text = textInput.value.trim();
  const photo = pendingPhoto;
  if (!text && !photo) return;
  setLineText(addLine('user', { photoUrl: photo && photo.url }), text);
  const reply = addLine('assistant', { pending: true });
  setLineText(reply, photo ? 'uploading photo…' : 'thinking…', { pending: true });
  textInput.value = '';
  pendingPhoto = null; // the transcript now owns the preview URL
  photoChip.hidden = true;
  photoInput.value = '';
  textInput.disabled = sendBtn.disabled = photoBtn.disabled = true;
  try {
    const body = { text, chatId };
    if (photo) {
      body.imageKey = await uploadPhoto(photo.blob);
      setLineText(reply, 'looking at your photo…', { pending: true });
    }
    const res = await api('POST', '/api/assistant/message', body);
    setLineText(reply, res.reply);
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
    const { url } = await api('POST', '/api/assistant/connect', { chatId });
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
