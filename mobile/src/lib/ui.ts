// Shared styling. The UI is Hebrew (right-to-left) whatever the phone's language:
// when the phone itself is in an RTL language React Native already mirrors rows,
// so the row direction is chosen accordingly.

import { I18nManager, StyleSheet } from 'react-native';

export const ROW = I18nManager.isRTL ? 'row' : 'row-reverse';

export const colors = {
  bg: '#F6F7F9',
  card: '#FFFFFF',
  text: '#1B1F24',
  muted: '#6B7280',
  border: '#E3E6EA',
  accent: '#0F766E',
  good: '#15803D',
  mid: '#B45309',
  bad: '#B91C1C',
  none: '#9CA3AF',
};

export const shekel = (n: number) => `₪${n.toFixed(2)}`;

export const base = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.bg },
  text: { color: colors.text, textAlign: 'right', writingDirection: 'rtl' },
  muted: { color: colors.muted, textAlign: 'right', writingDirection: 'rtl', fontSize: 13 },
  row: { flexDirection: ROW, alignItems: 'center' },
  card: {
    backgroundColor: colors.card,
    borderRadius: 12,
    padding: 12,
    marginHorizontal: 12,
    marginVertical: 4,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
  },
});
