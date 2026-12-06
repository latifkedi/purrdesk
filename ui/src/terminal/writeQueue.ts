// Yazma tamponu: gelen çıktı parçaları birleştirilir, xterm'e bir seferde tek yazma gider; bir sonraki yazma
// öncekinin geri çağrısını bekler. Böylece 5 MB'lık bir çıktı ana iş parçacığını kilitlemez (xterm dilimler).
export const WRITE_CHUNK = 256 * 1024;
export const QUEUE_CAP = 32 * 1024 * 1024;

export type Sink = (data: Uint8Array, done: () => void) => void;

export class WriteQueue {
  private chunks: Uint8Array[] = [];
  private queued = 0;
  private busy = false;

  /** `onOverflow`: kuyruk sınırı aştı, bekleyen çıktı atıldı; çağıran ekranı tampondan yeniden kurar. */
  constructor(private readonly sink: Sink, private readonly onOverflow: () => void, private readonly cap = QUEUE_CAP) {}

  get pending(): number { return this.queued; }

  push(data: Uint8Array): void {
    if (!data.length) return;
    this.chunks.push(data);
    this.queued += data.length;
    if (this.queued > this.cap) {
      this.clear();
      this.onOverflow();
      return;
    }
    this.pump();
  }

  clear(): void {
    this.chunks = [];
    this.queued = 0;
  }

  private pump(): void {
    if (this.busy || this.chunks.length === 0) return;
    let size = 0, n = 0;
    while (n < this.chunks.length && (n === 0 || size + this.chunks[n].length <= WRITE_CHUNK)) size += this.chunks[n++].length;
    const parts = this.chunks.splice(0, n);
    this.queued -= size;
    let data = parts[0];
    if (n > 1) {
      data = new Uint8Array(size);
      let at = 0;
      for (const p of parts) { data.set(p, at); at += p.length; }
    }
    this.busy = true;
    this.sink(data, () => {
      this.busy = false;
      this.pump();
    });
  }
}
