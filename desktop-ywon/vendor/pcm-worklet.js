// AudioWorklet: копит звук микрофона (16 кГц) кусками по 100 мс и отдаёт в звуковое окно.
class YwonPcm extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.size = (options && options.processorOptions && options.processorOptions.chunk) || 1600;
    this.buf = new Float32Array(this.size);
    this.n = 0;
    // Движок живёт между репликами (D-065): новая реплика начинается с пустого куска.
    this.sid = 0;
    this.port.onmessage = (e) => { this.n = 0; this.sid = e.data.sid; };
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this.buf[this.n++] = ch[i];
      if (this.n === this.size) {
        const out = this.buf;
        this.port.postMessage({ sid: this.sid, samples: out }, [out.buffer]);
        this.buf = new Float32Array(this.size);
        this.n = 0;
      }
    }
    return true;
  }
}
registerProcessor('ywon-pcm', YwonPcm);
