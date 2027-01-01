// Client for the grocery-compare server (server/api.py).

export const API_URL = (process.env.EXPO_PUBLIC_API_URL ?? '').replace(/\/$/, '');

export type Product = {
  code: string;
  name: string;
  manufacturer: string | null;
  unit_qty: string | null;
  is_weighted: boolean;
  n_chains: number;
  n_stores: number;
  min_price: number;
  max_price: number;
};

export type ListItem = {
  code: string;
  name: string;
  qty: number; // units, or kg for weighted items
  is_weighted: boolean;
};

export type BasketLine = {
  code: string;
  name: string;
  price: number;
  qty: number;
  line_total: number;
};

export type StoreResult = {
  store_pk: number;
  chain: string;
  chain_he: string;
  branch: string;
  address: string;
  lat: number;
  lon: number;
  geo_quality: 'address' | 'city';
  distance_km: number;
  band: number;
  band_label: string;
  total: number;
  n_found: number;
  n_wanted: number;
  missing: string[];
  prices_at: string | null;
  items: BasketLine[];
};

export type BasketResponse = { bands: string[]; results: StoreResult[] };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  if (!API_URL) throw new Error('EXPO_PUBLIC_API_URL is not set (see mobile/.env.example)');
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
  return res.json() as Promise<T>;
}

export function searchProducts(q: string, signal?: AbortSignal) {
  return request<Product[]>(`/search?q=${encodeURIComponent(q)}&limit=25`, { signal });
}

export function compareBasket(items: ListItem[], lat: number, lon: number, radiusKm: number) {
  return request<BasketResponse>('/basket', {
    method: 'POST',
    body: JSON.stringify({
      items: items.map(({ code, qty }) => ({ code, qty })),
      lat,
      lon,
      radius_km: radiusKm,
      max_results: 100,
    }),
  });
}
