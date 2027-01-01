// The shopping list, shared by both tabs and saved on the phone.

import AsyncStorage from '@react-native-async-storage/async-storage';
import { createContext, ReactNode, useContext, useEffect, useState } from 'react';

import type { ListItem, Product } from './api';

const KEY = 'grocery-list-v1';

type ListApi = {
  items: ListItem[];
  add: (p: Product) => void;
  setQty: (code: string, qty: number) => void;
  remove: (code: string) => void;
  clear: () => void;
};

const ListContext = createContext<ListApi | null>(null);

export function ListProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ListItem[]>([]);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    AsyncStorage.getItem(KEY)
      .then((raw) => raw && setItems(JSON.parse(raw)))
      .finally(() => setLoaded(true));
  }, []);

  useEffect(() => {
    if (loaded) AsyncStorage.setItem(KEY, JSON.stringify(items));
  }, [items, loaded]);

  const api: ListApi = {
    items,
    add: (p) =>
      setItems((cur) =>
        cur.some((i) => i.code === p.code)
          ? cur.map((i) => (i.code === p.code ? { ...i, qty: i.qty + (p.is_weighted ? 0.5 : 1) } : i))
          : [...cur, { code: p.code, name: p.name, qty: 1, is_weighted: p.is_weighted }],
      ),
    setQty: (code, qty) =>
      setItems((cur) =>
        qty <= 0 ? cur.filter((i) => i.code !== code) : cur.map((i) => (i.code === code ? { ...i, qty } : i)),
      ),
    remove: (code) => setItems((cur) => cur.filter((i) => i.code !== code)),
    clear: () => setItems([]),
  };

  return <ListContext.Provider value={api}>{children}</ListContext.Provider>;
}

export function useList() {
  const ctx = useContext(ListContext);
  if (!ctx) throw new Error('useList must be used inside ListProvider');
  return ctx;
}
