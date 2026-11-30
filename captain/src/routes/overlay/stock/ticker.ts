export interface TickerPrice {
  value: number;
  up: boolean;
}

export function formatTickerValue(value: number): string {
  if (!Number.isFinite(value)) return '—';
  return Number.isInteger(value) ? String(value) : value.toFixed(2);
}

export function nextTickerPrice(previous: number | undefined, value: number): TickerPrice {
  return { value, up: previous === undefined || value >= previous };
}
