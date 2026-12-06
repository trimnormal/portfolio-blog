// AudioWorklet: microphone -> 16 kHz mono PCM16, posted in 40 ms frames (640 samples).
// Runs at the AudioContext's native rate (usually 48 kHz) and resamples with linear interpolation.
const TARGET_RATE = 16000;
const FRAME_SAMPLES = 640;

class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / TARGET_RATE; // input samples per output sample
    this.pos = 0; // fractional read position into the carried-over input
    this.carry = new Float32Array(0);
    this.frame = new Int16Array(FRAME_SAMPLES);
    this.filled = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;

    const input = new Float32Array(this.carry.length + channel.length);
    input.set(this.carry);
    input.set(channel, this.carry.length);

    while (this.pos + 1 < input.length) {
      const i = Math.floor(this.pos);
      const frac = this.pos - i;
      const s = input[i] + (input[i + 1] - input[i]) * frac;
      const clamped = Math.max(-1, Math.min(1, s));
      this.frame[this.filled++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
      if (this.filled === FRAME_SAMPLES) {
        this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
        this.frame = new Int16Array(FRAME_SAMPLES);
        this.filled = 0;
      }
      this.pos += this.step;
    }

    const consumed = Math.floor(this.pos);
    this.carry = input.slice(consumed);
    this.pos -= consumed;
    return true;
  }
}

registerProcessor('pcm-capture', PcmCapture);
