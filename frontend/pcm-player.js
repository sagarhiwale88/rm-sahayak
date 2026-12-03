// AudioWorklet: plays 16-bit PCM from the agent through a ring buffer. "clear" stops playback instantly
// (used when the RM interrupts the agent).
class PcmPlayer extends AudioWorkletProcessor {
  constructor() {
    super();
    this.size = 24000 * 180; // up to 3 minutes of audio
    this.ring = new Float32Array(this.size);
    this.w = 0;
    this.r = 0;
    this.port.onmessage = (e) => {
      if (e.data === "clear") {
        this.r = this.w;
        return;
      }
      const pcm = new Int16Array(e.data);
      for (let i = 0; i < pcm.length; i++) {
        this.ring[this.w] = pcm[i] / 32768;
        this.w = (this.w + 1) % this.size;
        if (this.w === this.r) this.r = (this.r + 1) % this.size; // overwrite oldest
      }
    };
  }
  process(_inputs, outputs) {
    const out = outputs[0][0];
    let playing = false;
    for (let i = 0; i < out.length; i++) {
      if (this.r !== this.w) {
        out[i] = this.ring[this.r];
        this.r = (this.r + 1) % this.size;
        playing = true;
      } else {
        out[i] = 0;
      }
    }
    if (outputs[0][1]) outputs[0][1].set(out);
    if (playing !== this.wasPlaying) {
      this.wasPlaying = playing;
      this.port.postMessage(playing); // tell the page only when speaking starts/stops
    }
    return true;
  }
}
registerProcessor("pcm-player", PcmPlayer);
