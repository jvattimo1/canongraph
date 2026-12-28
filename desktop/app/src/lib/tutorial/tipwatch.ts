// s8: the tutorial's tip look. It polls only while some tip is still unseen; `sync(pending)` is called whenever that
// boolean may have changed, and only a change starts or stops the interval (one more tip seen while others remain
// does not restart it).
export class TipLook {
  private timer: ReturnType<typeof setInterval> | null = null;
  constructor(private tick: () => void, private ms = 900) {}
  sync(pending: boolean) {
    if (pending && !this.timer) this.timer = setInterval(this.tick, this.ms);
    else if (!pending && this.timer) this.stop();
  }
  stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }
}
