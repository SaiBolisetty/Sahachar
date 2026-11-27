// The microphone, as the live model wants it: one channel, 16,000 samples a second, 16 bits each,
// handed over in 40 ms pieces. Runs on the audio thread, so it does nothing else.
class Mic extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / 16000;     // how many samples of the device make one of ours
    this.due = this.step;               // device samples still to gather before the next one of ours
    this.sum = 0;
    this.count = 0;
    this.out = new Int16Array(640);
    this.n = 0;
  }

  process(inputs) {
    const sound = inputs[0] && inputs[0][0];
    if (!sound) return true;
    for (let i = 0; i < sound.length; i++) {
      this.sum += sound[i];
      this.count += 1;
      this.due -= 1;
      if (this.due <= 0) {
        // The average of the samples it stands for: a plain low-pass, enough for speech.
        const v = Math.max(-1, Math.min(1, this.sum / this.count));
        this.out[this.n++] = v < 0 ? v * 0x8000 : v * 0x7fff;
        this.sum = 0;
        this.count = 0;
        this.due += this.step;
        if (this.n === this.out.length) {
          this.port.postMessage(this.out.buffer.slice(0));
          this.n = 0;
        }
      }
    }
    return true;
  }
}

registerProcessor("mic", Mic);
