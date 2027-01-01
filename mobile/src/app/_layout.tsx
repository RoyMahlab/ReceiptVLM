import { Tabs } from 'expo-router';
import { StatusBar } from 'expo-status-bar';

import { ListProvider } from '@/lib/list';
import { colors } from '@/lib/ui';

export default function RootLayout() {
  return (
    <ListProvider>
      <StatusBar style="dark" />
      <Tabs
        screenOptions={{
          tabBarActiveTintColor: colors.accent,
          headerTitleAlign: 'center',
          tabBarIconStyle: { display: 'none' },
          tabBarLabelStyle: { fontSize: 15, fontWeight: '600' },
        }}>
        <Tabs.Screen name="index" options={{ title: 'הרשימה שלי' }} />
        <Tabs.Screen name="compare" options={{ title: 'השוואה' }} />
      </Tabs>
    </ListProvider>
  );
}
