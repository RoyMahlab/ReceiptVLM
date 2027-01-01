// Branches grouped into distance bands (closest band first), cheapest first inside a band.
// Tap a branch to see the price of each item there.

import { useMemo, useState } from 'react';
import { Pressable, SectionList, StyleSheet, Text, View } from 'react-native';

import type { ListItem, StoreResult } from '@/lib/api';
import { priceColor } from '@/lib/rank';
import { base, colors, shekel } from '@/lib/ui';

type Props = { results: StoreResult[]; list: ListItem[]; header?: React.ReactElement };

export default function ResultsTable({ results, list, header }: Props) {
  const [open, setOpen] = useState<number | null>(null);
  const names = useMemo(() => Object.fromEntries(list.map((i) => [i.code, i.name])), [list]);

  const sections = useMemo(() => {
    const byBand = new Map<number, { title: string; data: StoreResult[] }>();
    for (const r of results) {
      if (!byBand.has(r.band)) byBand.set(r.band, { title: r.band_label, data: [] });
      byBand.get(r.band)!.data.push(r);
    }
    return [...byBand.entries()].sort((a, b) => a[0] - b[0]).map(([, s]) => s);
  }, [results]);

  return (
    <SectionList
      sections={sections}
      keyExtractor={(r) => String(r.store_pk)}
      ListHeaderComponent={header}
      stickySectionHeadersEnabled
      renderSectionHeader={({ section }) => (
        <View style={styles.band}>
          <Text style={[base.text, styles.bandText]}>
            {section.title} · {section.data.length} סניפים
          </Text>
        </View>
      )}
      renderItem={({ item: r }) => {
        const expanded = open === r.store_pk;
        return (
          <Pressable style={base.card} onPress={() => setOpen(expanded ? null : r.store_pk)}>
            <View style={base.row}>
              <View style={[styles.dot, { backgroundColor: priceColor(r, results) }]} />
              <View style={{ flex: 1 }}>
                <Text style={[base.text, styles.store]}>
                  {r.chain_he} · {r.branch}
                </Text>
                <Text style={base.muted} numberOfLines={1}>
                  {r.distance_km.toFixed(1)} ק"מ{r.geo_quality === 'city' ? ' (משוער)' : ''} · {r.address}
                </Text>
              </View>
              <View style={styles.totalBox}>
                <Text style={styles.total}>{shekel(r.total)}</Text>
                <Text style={[styles.found, r.missing.length ? { color: colors.bad } : null]}>
                  {r.missing.length ? `חסרים ${r.missing.length}` : 'הכל במלאי'}
                </Text>
              </View>
            </View>
            {expanded && (
              <View style={styles.details}>
                {r.items.map((it) => (
                  <View key={it.code} style={[base.row, styles.line]}>
                    <Text style={[base.text, { flex: 1 }]} numberOfLines={1}>
                      {names[it.code] ?? it.name}
                    </Text>
                    <Text style={styles.lineNum}>
                      {it.qty} × {shekel(it.price)} = {shekel(it.line_total)}
                    </Text>
                  </View>
                ))}
                {r.missing.map((code) => (
                  <View key={code} style={[base.row, styles.line]}>
                    <Text style={[base.text, { flex: 1, color: colors.bad }]} numberOfLines={1}>
                      {names[code] ?? code}
                    </Text>
                    <Text style={[styles.lineNum, { color: colors.bad }]}>לא נמכר בסניף</Text>
                  </View>
                ))}
              </View>
            )}
          </Pressable>
        );
      }}
    />
  );
}

const styles = StyleSheet.create({
  band: { backgroundColor: colors.bg, paddingHorizontal: 14, paddingTop: 12, paddingBottom: 4 },
  bandText: { fontWeight: '700', fontSize: 15, color: colors.accent },
  dot: { width: 12, height: 12, borderRadius: 6, marginHorizontal: 8 },
  store: { fontSize: 16, fontWeight: '600' },
  totalBox: { alignItems: 'center', minWidth: 84 },
  total: { fontSize: 17, fontWeight: '700', color: colors.text },
  found: { fontSize: 12, color: colors.good },
  details: { marginTop: 8, borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border, paddingTop: 6 },
  line: { paddingVertical: 3, gap: 8 },
  lineNum: { fontSize: 13, color: colors.muted },
});
