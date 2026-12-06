// AudioWorklet: plays queued Float32 PCM chunks (posted from the page) at the context's rate.
// Messages in:  Float32Array buffer (append) | { type: 'clear' } (barge-in: drop everything queued)
// Messages out: { playing: true|false } when playback starts or drains.
class PcmPlayback extends AudioWorkletProcessor {
  constructor() {
    super();
    this.queue = [];
    this.offset = 0; // read position in queue[0]
    this.playing = false;
    this.port.onmessage = (e) => {
      if (e.data && e.data.type === 'clear') {
        this.queue = [];
        this.offset = 0;
      } else {
        this.queue.push(new Float32Array(e.data));
      }
    };
  }

  process(_inputs, outputs) {
    const out = outputs[0][0];
    let written = 0;
    while (written < out.length && this.queue.length) {
      const chunk = this.queue[0];
      const n = Math.min(out.length - written, chunk.length - this.offset);
      out.set(chunk.subarray(this.offset, this.offset + n), written);
      written += n;
      this.offset += n;
      if (this.offset === chunk.length) {
        this.queue.shift();
        this.offset = 0;
      }
    }
    out.fill(0, written);

    const playing = written > 0;
    if (playing !== this.playing) {
      this.playing = playing;
      this.port.postMessage({ playing });
    }
    return true;
  }
}

registerProcessor('pcm-playback', PcmPlayback);
