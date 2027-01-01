// Branches on a map, coloured by basket price; tap a pin for the total.

import { useMemo } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import MapView, { Callout, Circle, Marker } from 'react-native-maps';

import type { StoreResult } from '@/lib/api';
import { priceColor } from '@/lib/rank';
import { base, colors, shekel } from '@/lib/ui';

type Props = { results: StoreResult[]; me: { lat: number; lon: number }; radiusKm: number };

export default function ResultsMap({ results, me, radiusKm }: Props) {
  const region = useMemo(() => {
    const d = (radiusKm / 111) * 2.2; // show the whole search circle
    return { latitude: me.lat, longitude: me.lon, latitudeDelta: d, longitudeDelta: d };
  }, [me, radiusKm]);

  return (
    <MapView style={StyleSheet.absoluteFill} initialRegion={region} showsUserLocation>
      <Circle
        center={{ latitude: me.lat, longitude: me.lon }}
        radius={radiusKm * 1000}
        strokeColor="rgba(15,118,110,0.5)"
        fillColor="rgba(15,118,110,0.05)"
      />
      {results.map((r) => (
        <Marker
          key={r.store_pk}
          coordinate={{ latitude: r.lat, longitude: r.lon }}
          pinColor={priceColor(r, results)}
          title={`${r.chain_he} · ${r.branch}`}
          description={`${shekel(r.total)} · ${r.distance_km.toFixed(1)} ק"מ`}>
          <Callout tooltip={false}>
            <View style={styles.callout}>
              <Text style={[base.text, styles.title]}>
                {r.chain_he} · {r.branch}
              </Text>
              <Text style={[base.text, styles.total]}>{shekel(r.total)}</Text>
              <Text style={base.muted}>
                {r.distance_km.toFixed(1)} ק"מ{r.geo_quality === 'city' ? ' (מיקום משוער)' : ''}
              </Text>
              <Text style={[base.muted, r.missing.length ? { color: colors.bad } : null]}>
                {r.missing.length ? `חסרים ${r.missing.length} מוצרים` : 'כל המוצרים במלאי'}
              </Text>
            </View>
          </Callout>
        </Marker>
      ))}
    </MapView>
  );
}

const styles = StyleSheet.create({
  callout: { minWidth: 170, padding: 4 },
  title: { fontWeight: '700' },
  total: { fontSize: 18, fontWeight: '700', color: colors.accent },
});
