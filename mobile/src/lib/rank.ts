import type { StoreResult } from './api';
import { colors } from './ui';

// Colour of a branch by price, relative to the branches that have the whole list:
// cheapest third green, middle orange, priciest red; incomplete baskets grey.
export function priceColor(r: StoreResult, all: StoreResult[]): string {
  if (r.missing.length) return colors.none;
  const totals = all.filter((x) => !x.missing.length).map((x) => x.total);
  const min = Math.min(...totals);
  const max = Math.max(...totals);
  if (max - min < 0.01) return colors.good;
  const t = (r.total - min) / (max - min);
  return t < 1 / 3 ? colors.good : t < 2 / 3 ? colors.mid : colors.bad;
}

export function cheapestComplete(all: StoreResult[]): StoreResult | undefined {
  return all.filter((x) => !x.missing.length).sort((a, b) => a.total - b.total)[0];
}
