import { streamPitch } from '$lib/api/pitch';
import { GLOBAL_PROVIDER_REGISTRY, type StockProvider } from './providers';
import { PTCH_ICON } from './icons';
import { createPubSub } from '../stores/pubsub';

export class PitchStock implements StockProvider {
  readonly symbol = 'PTCH';
  readonly label = 'Pitch';
  readonly icon = PTCH_ICON;
  readonly color = 'rgb(0, 229, 255)';
  private pub = createPubSub<number>();
  private _current = 0;

  constructor() {
    GLOBAL_PROVIDER_REGISTRY.register(this);
    void streamPitch('/api/pitch', (hz) => {
      const next = Math.round(hz * 100) / 100;
      if (next === this._current) return;
      this._current = next;
      this.pub.notify(next);
    });
  }

  get current(): number {
    return this._current;
  }

  subscribe(fn: (value: number) => void) {
    fn(this._current);
    return this.pub.subscribe(fn);
  }
}
