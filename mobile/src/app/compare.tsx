// "Compare": the cost of the list at every nearby branch, as a table (by distance band,
// then price) or on a map.

import * as Location from 'expo-location';
import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import ResultsMap from '@/components/ResultsMap';
import ResultsTable from '@/components/ResultsTable';
import { compareBasket, StoreResult } from '@/lib/api';
import { useList } from '@/lib/list';
import { cheapestComplete } from '@/lib/rank';
import { base, colors, shekel } from '@/lib/ui';

const RADII = [3, 5, 10, 20];

type Me = { lat: number; lon: number };

async function locate(): Promise<Me> {
  const { status } = await Location.requestForegroundPermissionsAsync();
  if (status !== 'granted') throw new Error('אין הרשאת מיקום. אפשרו גישה למיקום בהגדרות הטלפון.');
  const last = await Location.getLastKnownPositionAsync({ maxAge: 5 * 60_000 });
  const pos = last ?? (await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced }));
  return { lat: pos.coords.latitude, lon: pos.coords.longitude };
}

export default function CompareScreen() {
  const { items } = useList();
  const [me, setMe] = useState<Me | null>(null);
  const [radius, setRadius] = useState(10);
  const [view, setView] = useState<'table' | 'map'>('table');
  const [results, setResults] = useState<StoreResult[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = useCallback(async (relocate = false) => {
    if (!items.length) return;
    setLoading(true);
    setError(null);
    try {
      const here = (!relocate && me) || (await locate());
      setMe(here);
      const res = await compareBasket(items, here.lat, here.lon, radius);
      setResults(res.results);
    } catch (e: any) {
      setError(String(e?.message ?? e));
    } finally {
      setLoading(false);
    }
  }, [items, me, radius]);

  // re-run when the list or the radius changes
  useEffect(() => {
    run();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, radius]);

  if (!items.length) {
    return (
      <View style={[base.screen, styles.center]}>
        <Text style={[base.muted, styles.centerText]}>הוסיפו מוצרים ברשימה כדי להשוות מחירים.</Text>
      </View>
    );
  }

  const best = results ? cheapestComplete(results) : undefined;

  const controls = (
    <View style={styles.controls}>
      <View style={[base.row, styles.segment]}>
        {(['table', 'map'] as const).map((v) => (
          <Pressable key={v} onPress={() => setView(v)} style={[styles.segBtn, view === v && styles.segOn]}>
            <Text style={[styles.segText, view === v && styles.segTextOn]}>{v === 'table' ? 'טבלה' : 'מפה'}</Text>
          </Pressable>
        ))}
      </View>
      <View style={[base.row, styles.radii]}>
        <Text style={base.muted}>רדיוס:</Text>
        {RADII.map((r) => (
          <Pressable key={r} onPress={() => setRadius(r)} style={[styles.chip, radius === r && styles.chipOn]}>
            <Text style={[styles.chipText, radius === r && styles.segTextOn]}>{r} ק"מ</Text>
          </Pressable>
        ))}
        <Pressable onPress={() => run(true)} hitSlop={8}>
          <Text style={styles.refresh}>↻</Text>
        </Pressable>
      </View>
      {best && (
        <Text style={[base.text, styles.best]}>
          הזול ביותר עם כל המוצרים: {best.chain_he} {best.branch} · {shekel(best.total)} ·{' '}
          {best.distance_km.toFixed(1)} ק"מ
        </Text>
      )}
      {results && !results.length && (
        <Text style={[base.muted, styles.centerText]}>לא נמצאו סניפים ברדיוס {radius} ק"מ. נסו רדיוס גדול יותר.</Text>
      )}
      {error && <Text style={[base.text, { color: colors.bad }]}>{error}</Text>}
    </View>
  );

  return (
    <View style={base.screen}>
      {view === 'table' || !me ? (
        <ResultsTable results={results ?? []} list={items} header={controls} />
      ) : (
        <View style={{ flex: 1 }}>
          <ResultsMap results={results ?? []} me={me} radiusKm={radius} />
          <View style={styles.overlay}>{controls}</View>
        </View>
      )}
      {loading && (
        <View style={styles.loading}>
          <ActivityIndicator size="large" color={colors.accent} />
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  center: { alignItems: 'center', justifyContent: 'center' },
  centerText: { textAlign: 'center', margin: 24, fontSize: 15 },
  controls: { padding: 12, gap: 10 },
  overlay: { position: 'absolute', top: 0, left: 0, right: 0, backgroundColor: 'rgba(246,247,249,0.92)' },
  segment: { backgroundColor: colors.border, borderRadius: 10, padding: 3 },
  segBtn: { flex: 1, paddingVertical: 7, borderRadius: 8, alignItems: 'center' },
  segOn: { backgroundColor: colors.card },
  segText: { fontSize: 15, color: colors.muted },
  segTextOn: { color: colors.accent, fontWeight: '700' },
  radii: { gap: 6, flexWrap: 'wrap' },
  chip: { borderWidth: 1, borderColor: colors.border, borderRadius: 14, paddingHorizontal: 10, paddingVertical: 4 },
  chipOn: { borderColor: colors.accent },
  chipText: { fontSize: 13, color: colors.text },
  refresh: { fontSize: 20, color: colors.accent, marginHorizontal: 6 },
  best: { fontSize: 14, color: colors.good, fontWeight: '600' },
  loading: { ...StyleSheet.absoluteFill, alignItems: 'center', justifyContent: 'center', backgroundColor: 'rgba(255,255,255,0.4)' },
});
