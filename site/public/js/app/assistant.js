// Household assistant page: talk or type to the agent on AgentCore Runtime.
//
// 1. POST /api/assistant/connect (session cookie) -> short-lived pre-signed wss:// URL.
// 2. Microphone -> capture worklet -> 16 kHz PCM16 frames -> {"type":"audio"} over the socket.
// 3. Agent frames: audio (24 kHz PCM16) -> playback worklet; transcripts; tool activity; barge-in.
// Rendering uses textContent only (CSP + no HTML injection from transcripts).
import { api } from './common.js';

const PLAYBACK_RATE = 24000;
const SPEAKING_TAIL_MS = 400; // keep the mic gated briefly after playback drains (room echo)

const el = (id) => document.getElementById(id);
const startBtn = el('start-btn');
const muteBtn = el('mute-btn');
const endBtn = el('end-btn');
const headphones = el('headphones');
const statusEl = el('status');
const transcriptEl = el('transcript');
const textForm = el('text-form');
const textInput = el('text-input');

let ws = null;
let captureCtx = null;
let playbackCtx = null;
let micStream = null;
let playbackNode = null;
let muted = false;
let speaking = false;
let speakingUntil = 0;
let connecting = null;
const lines = new Map(); // transcript content id -> <p>

function setStatus(text) {
  statusEl.textContent = text;
}

function setConnectedUi(connected) {
  startBtn.hidden = connected;
  muteBtn.hidden = !connected || !micStream;
  endBtn.hidden = !connected;
}

function addLine(role, text, id) {
  let p = id ? lines.get(id) : null;
  if (!p) {
    p = document.createElement('p');
    p.className = `line ${role}`;
    const who = document.createElement('strong');
    who.textContent = role === 'user' ? 'You: ' : 'Assistant: ';
    p.append(who, document.createElement('span'));
    transcriptEl.append(p);
    if (id) lines.set(id, p);
  }
  return p;
}

function setLineText(p, text, append) {
  const span = p.querySelector('span');
  span.textContent = append ? span.textContent + text : text;
  transcriptEl.scrollTop = transcriptEl.scrollHeight;
}

function b64FromBuffer(buffer) {
  const bytes = new Uint8Array(buffer);
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

function float32FromB64Pcm16(b64) {
  const bin = atob(b64);
  const pcm = new Int16Array(bin.length >> 1);
  for (let i = 0; i < pcm.length; i++) {
    const v = bin.charCodeAt(2 * i) | (bin.charCodeAt(2 * i + 1) << 8);
    pcm[i] = v >= 0x8000 ? v - 0x10000 : v;
  }
  const out = new Float32Array(pcm.length);
  for (let i = 0; i < pcm.length; i++) out[i] = pcm[i] / 0x8000;
  return out;
}

function send(msg) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

function micGated() {
  // Without headphones, don't let the assistant hear itself through the speakers.
  return muted || (!headphones.checked && (speaking || performance.now() < speakingUntil));
}

async function setUpAudio(withMic) {
  // Both contexts are created inside the click handler (required on iOS).
  playbackCtx = new AudioContext({ sampleRate: PLAYBACK_RATE });
  await playbackCtx.audioWorklet.addModule('/js/app/pcm-playback-worklet.js');
  playbackNode = new AudioWorkletNode(playbackCtx, 'pcm-playback', { outputChannelCount: [1] });
  playbackNode.connect(playbackCtx.destination);
  playbackNode.port.onmessage = (e) => {
    speaking = e.data.playing;
    if (!speaking) speakingUntil = performance.now() + SPEAKING_TAIL_MS;
    if (ws && ws.readyState === WebSocket.OPEN) setStatus(speaking ? 'Speaking…' : (micStream ? 'Listening…' : 'Ready.'));
  };

  if (!withMic) return;
  micStream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  captureCtx = new AudioContext();
  await captureCtx.audioWorklet.addModule('/js/app/pcm-capture-worklet.js');
  const source = captureCtx.createMediaStreamSource(micStream);
  const capture = new AudioWorkletNode(captureCtx, 'pcm-capture');
  capture.port.onmessage = (e) => {
    if (!micGated()) send({ type: 'audio', data: b64FromBuffer(e.data) });
    // While gated we send nothing; the agent feeds Nova silence so turn-taking still works.
  };
  source.connect(capture);
}

function handleFrame(msg) {
  switch (msg.type) {
    case 'audio':
      playbackNode.port.postMessage(float32FromB64Pcm16(msg.data).buffer);
      break;
    case 'transcript': {
      const p = addLine(msg.role, '', msg.id);
      setLineText(p, msg.text, !msg.final);
      break;
    }
    case 'tool':
      setStatus('Checking the household records…');
      break;
    case 'interrupted':
      playbackNode.port.postMessage({ type: 'clear' });
      break;
    case 'status':
      setStatus(msg.text);
      break;
    case 'error':
      setStatus(`Problem: ${msg.text}`);
      break;
  }
}

async function connect(withMic) {
  if (connecting) return connecting;
  connecting = (async () => {
    setStatus('Connecting…');
    try {
      await setUpAudio(withMic);
    } catch (err) {
      if (withMic) {
        setStatus('Microphone unavailable; you can still type.');
        micStream = null;
      } else {
        throw err;
      }
    }
    const { url } = await api('POST', '/api/assistant/connect');
    await new Promise((resolve, reject) => {
      ws = new WebSocket(url);
      ws.onopen = resolve;
      ws.onerror = () => reject(new Error('Could not reach the assistant'));
      ws.onmessage = (e) => handleFrame(JSON.parse(e.data));
      ws.onclose = () => {
        teardown();
        setStatus('Conversation ended.');
      };
    });
    setConnectedUi(true);
    setStatus(micStream ? 'Listening… go ahead and talk.' : 'Ready. Type a message.');
  })();
  try {
    await connecting;
  } catch (err) {
    teardown();
    setStatus(`Could not start: ${err.message}`);
  } finally {
    connecting = null;
  }
}

function teardown() {
  if (micStream) micStream.getTracks().forEach((t) => t.stop());
  for (const ctx of [captureCtx, playbackCtx]) if (ctx && ctx.state !== 'closed') ctx.close();
  micStream = captureCtx = playbackCtx = playbackNode = null;
  speaking = false;
  muted = false;
  muteBtn.textContent = 'Mute mic';
  if (ws && ws.readyState === WebSocket.OPEN) ws.close();
  ws = null;
  setConnectedUi(false);
}

startBtn.addEventListener('click', () => connect(true));

muteBtn.addEventListener('click', () => {
  muted = !muted;
  muteBtn.textContent = muted ? 'Unmute mic' : 'Mute mic';
  setStatus(muted ? 'Mic muted. You can still type.' : 'Listening…');
});

endBtn.addEventListener('click', () => {
  send({ type: 'stop' });
  teardown();
  setStatus('Conversation ended.');
});

textForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const text = textInput.value.trim();
  if (!text) return;
  if (!ws) await connect(false); // typing alone doesn't need the microphone
  if (!ws) return;
  setLineText(addLine('user', ''), text, false);
  send({ type: 'text', text });
  textInput.value = '';
  setStatus('Thinking…');
});

window.addEventListener('pagehide', () => {
  send({ type: 'stop' });
  teardown();
});
