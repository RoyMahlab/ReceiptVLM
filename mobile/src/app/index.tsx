// "My list": search products (from the chains' price files) and build the shopping list.

import { useEffect, useState } from 'react';
import { ActivityIndicator, FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import { Product, searchProducts } from '@/lib/api';
import { useList } from '@/lib/list';
import { base, colors, shekel } from '@/lib/ui';

export default function ListScreen() {
  const list = useList();
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Product[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // debounced search; a newer query cancels the previous request
  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setResults([]);
      return;
    }
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      setLoading(true);
      setError(null);
      searchProducts(q, ctrl.signal)
        .then(setResults)
        .catch((e) => !ctrl.signal.aborted && setError(String(e.message ?? e)))
        .finally(() => !ctrl.signal.aborted && setLoading(false));
    }, 300);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [query]);

  const searching = query.trim().length >= 2;

  return (
    <View style={base.screen}>
      <View style={styles.searchBox}>
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder="חיפוש מוצר (למשל: חלב 3%, במבה) או ברקוד"
          placeholderTextColor={colors.muted}
          style={[base.text, styles.input]}
          autoCorrect={false}
          clearButtonMode="while-editing"
        />
        {loading && <ActivityIndicator style={styles.spinner} color={colors.accent} />}
      </View>
      {error && <Text style={[base.text, styles.error]}>{error}</Text>}

      {searching ? (
        <FlatList
          data={results}
          keyExtractor={(p) => p.code}
          keyboardShouldPersistTaps="handled"
          ListEmptyComponent={!loading ? <Text style={[base.muted, styles.empty]}>לא נמצאו מוצרים</Text> : undefined}
          renderItem={({ item: p }) => {
            const inList = list.items.find((i) => i.code === p.code);
            return (
              <Pressable style={base.card} onPress={() => list.add(p)}>
                <View style={base.row}>
                  <View style={{ flex: 1 }}>
                    <Text style={[base.text, styles.name]}>{p.name}</Text>
                    <Text style={base.muted}>
                      {[p.manufacturer, `${p.n_chains} רשתות`, `${shekel(p.min_price)}–${shekel(p.max_price)}`]
                        .filter(Boolean)
                        .join(' · ')}
                    </Text>
                  </View>
                  <Text style={[styles.addBtn, inList && styles.addBtnOn]}>{inList ? `✓ ${inList.qty}` : '+'}</Text>
                </View>
              </Pressable>
            );
          }}
        />
      ) : (
        <FlatList
          data={list.items}
          keyExtractor={(i) => i.code}
          ListHeaderComponent={
            list.items.length ? (
              <View style={[base.row, styles.listHeader]}>
                <Text style={[base.text, styles.h2]}>{list.items.length} מוצרים ברשימה</Text>
                <Pressable onPress={list.clear}>
                  <Text style={styles.link}>ניקוי</Text>
                </Pressable>
              </View>
            ) : undefined
          }
          ListEmptyComponent={
            <Text style={[base.muted, styles.empty]}>
              הרשימה ריקה. חפשו מוצר למעלה והוסיפו אותו, ואז עברו ללשונית "השוואה".
            </Text>
          }
          renderItem={({ item }) => {
            const step = item.is_weighted ? 0.5 : 1;
            return (
              <View style={[base.card, base.row]}>
                <View style={{ flex: 1 }}>
                  <Text style={[base.text, styles.name]}>{item.name}</Text>
                  <Text style={base.muted}>{item.is_weighted ? `${item.qty} ק"ג` : `${item.qty} יח'`}</Text>
                </View>
                <View style={[base.row, styles.stepper]}>
                  <Pressable onPress={() => list.setQty(item.code, +(item.qty + step).toFixed(2))} hitSlop={8}>
                    <Text style={styles.stepBtn}>+</Text>
                  </Pressable>
                  <Text style={styles.qty}>{item.qty}</Text>
                  <Pressable onPress={() => list.setQty(item.code, +(item.qty - step).toFixed(2))} hitSlop={8}>
                    <Text style={styles.stepBtn}>−</Text>
                  </Pressable>
                </View>
              </View>
            );
          }}
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  searchBox: { padding: 12, paddingBottom: 6 },
  input: {
    backgroundColor: colors.card,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: colors.border,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 16,
  },
  spinner: { position: 'absolute', left: 24, top: 24 },
  error: { color: colors.bad, marginHorizontal: 12 },
  empty: { textAlign: 'center', margin: 24, fontSize: 15 },
  name: { fontSize: 16, fontWeight: '600', marginBottom: 2 },
  h2: { fontSize: 15, fontWeight: '600' },
  listHeader: { justifyContent: 'space-between', marginHorizontal: 14, marginVertical: 6 },
  link: { color: colors.accent, fontSize: 15 },
  addBtn: {
    fontSize: 18,
    color: colors.accent,
    borderWidth: 1,
    borderColor: colors.accent,
    borderRadius: 16,
    minWidth: 32,
    textAlign: 'center',
    paddingHorizontal: 8,
    paddingVertical: 2,
    overflow: 'hidden',
  },
  addBtnOn: { backgroundColor: colors.accent, color: '#fff' },
  stepper: { gap: 12 },
  stepBtn: { fontSize: 22, color: colors.accent, width: 28, textAlign: 'center' },
  qty: { fontSize: 16, minWidth: 28, textAlign: 'center', color: colors.text },
});
