// CRITICAL: Import storage first to initialize it before any stores are created
// This import has a side-effect that sets up AsyncStorage for Zustand persist
import '@/lib/storage';

// Initialize i18n for internationalization
import '@/i18n';

import { useEffect, useState, useCallback, useRef } from 'react';
import { View, Text, StyleSheet } from 'react-native';
import { Stack, router, usePathname } from 'expo-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StatusBar } from 'expo-status-bar';
import { useAuthStore } from '@watchsphere/shared/stores';
import { ThemeProvider, useTheme } from '@/contexts/ThemeContext';
import { ChatProvider, setNotificationCallback } from '@/contexts/ChatContext';
import { NotificationProvider, useNotification } from '@/contexts/NotificationContext';
import { AIButtonProvider } from '@/contexts/AIButtonContext';
import { FilterProvider } from '@/contexts/FilterContext';
import { ConfigProvider } from '@/contexts/ConfigContext';
import { GuideProvider, useGuide } from '@/contexts/GuideContext';
import { SubscriptionProvider } from '@/contexts/SubscriptionContext';
import { V2Provider } from '@/contexts/V2Context';
import { CurrencyProvider } from '@/contexts/CurrencyContext';
import { AnimatedSplashScreen } from '@/components/AnimatedSplashScreen';
import { NotificationBanner } from '@/components/NotificationBanner';
import { useFonts } from 'expo-font';
import {
  HankenGrotesk_300Light,
  HankenGrotesk_400Regular,
  HankenGrotesk_500Medium,
  HankenGrotesk_600SemiBold,
  HankenGrotesk_700Bold,
} from '@expo-google-fonts/hanken-grotesk';
import * as SplashScreen from 'expo-splash-screen';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { api, onAccountPendingApproval } from '@/services/api';
import { useAlertPushHandling } from '@/hooks/useAlertPushHandling';
import { syncPushToken } from '@/services/pushToken';

// Keep splash screen visible while fonts load
SplashScreen.preventAutoHideAsync();

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
      staleTime: 5 * 60 * 1000, // 5 minutes
    },
  },
});

// Component to connect notification context with chat context and render banner
// This MUST be rendered inside NotificationProvider
function NotificationHandler() {
  const notificationContext = useNotification();
  const { currentNotification, showNotification, dismissNotification } = notificationContext;

  // Connect the notification callback from ChatContext to NotificationContext
  useEffect(() => {
    setNotificationCallback((data) => {
      showNotification({
        type: 'message',  // Set type to 'message' so avatar is displayed
        title: data.title,
        body: data.body,
        avatar: data.avatar,
        conversationId: data.conversationId,
        isGroup: data.isGroup,
      });
    });

    return () => {
      setNotificationCallback(null);
    };
  }, [showNotification]);

  const handleNotificationPress = useCallback((notification: any) => {
    // Navigate based on notification type
    if (notification.type === 'buy_offer' && notification.orderId) {
      // Navigate to order details for buy offer notifications
      router.push(`/order/${notification.orderId}` as any);
    } else if (notification.conversationId) {
      // Navigate to chat conversation
      if (notification.isGroup) {
        router.push({
          pathname: '/chat/group/[id]',
          params: {
            id: notification.conversationId,
            name: notification.title,
          },
        });
      } else {
        router.push({
          pathname: '/chat/[id]',
          params: {
            id: notification.conversationId,
            name: notification.title,
          },
        });
      }
    }
  }, []);

  return (
    <NotificationBanner
      notification={currentNotification}
      onPress={handleNotificationPress}
      onDismiss={dismissNotification}
    />
  );
}

function RootLayoutNav({ onSessionRestoreDone }: { onSessionRestoreDone: () => void }) {
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated);
  const hasHydrated = useAuthStore((state) => state._hasHydrated);
  const login = useAuthStore((state) => state.login);
  const updateUser = useAuthStore((state) => state.updateUser);
  // Spec 10.2: unapproved accounts only ever see the pending-approval screen.
  const isPending = useAuthStore((state) => state.isAuthenticated && state.user?.approved === false);
  const pathname = usePathname();
  const { colorScheme } = useTheme();
  const { checkFirstLogin, startGuide } = useGuide();
  const insets = useSafeAreaInsets();
  const [isRestoringSession, setIsRestoringSession] = useState(true);
  const [hasAttemptedRestore, setHasAttemptedRestore] = useState(false);
  const [hasCheckedFirstLogin, setHasCheckedFirstLogin] = useState(false);
  const hasNavigatedRef = useRef(false);
  const isFreshLoginRef = useRef(false);
  const sessionRestoreHandledRef = useRef(false);
  const splashDismissedRef = useRef(false);

  // Try to restore session from stored tokens on app startup
  useEffect(() => {
    const restoreSession = async () => {
      // Prevent multiple attempts
      if (hasAttemptedRestore) return;
      setHasAttemptedRestore(true);

      // If already authenticated from zustand persist, we're done
      // This is a session restore, NOT a fresh login
      if (isAuthenticated) {
        sessionRestoreHandledRef.current = true;
        isFreshLoginRef.current = false;
        setIsRestoringSession(false);
        // Refresh the approval state in the background (every launch while pending).
        api
          .get('/auth/me')
          .then((res) => {
            if (typeof res.data?.approved === 'boolean') {
              updateUser({ approved: res.data.approved });
            }
          })
          .catch(() => {});
        return;
      }

      try {
        // Check if we have a stored token in AsyncStorage
        const token = await AsyncStorage.getItem('auth_token');
        const refreshToken = await AsyncStorage.getItem('refresh_token');

        console.log('Session restore: token exists:', !!token, 'refreshToken exists:', !!refreshToken);

        if (token) {
          // Try to get current user with the stored token
          try {
            const response = await api.get('/auth/me');
            if (response.data) {
              console.log('Session restore: /auth/me successful');
              // Restore the session — NOT a fresh login
              sessionRestoreHandledRef.current = true;
              isFreshLoginRef.current = false;
              login(response.data, token);
              setIsRestoringSession(false);
              return;
            }
          } catch (error: any) {
            console.log('Session restore: /auth/me failed with status:', error.response?.status);
            // Token might be expired, try refresh if we have refresh token
            if (refreshToken && error.response?.status === 401) {
              try {
                console.log('Session restore: attempting token refresh');
                const refreshResponse = await api.post('/auth/refresh', {
                  refresh_token: refreshToken,
                });
                const { user, access_token, refresh_token: newRefreshToken } = refreshResponse.data;

                await AsyncStorage.setItem('auth_token', access_token);
                await AsyncStorage.setItem('refresh_token', newRefreshToken);

                console.log('Session restore: refresh successful');
                // Restored via token refresh — NOT a fresh login
                sessionRestoreHandledRef.current = true;
                isFreshLoginRef.current = false;
                login(user, access_token);
                setIsRestoringSession(false);
                return;
              } catch (refreshError: any) {
                console.log('Session restore: refresh failed:', refreshError.message);
                // Refresh failed, clear tokens
                await AsyncStorage.multiRemove(['auth_token', 'refresh_token']);
              }
            } else if (!refreshToken) {
              console.log('Session restore: no refresh token available');
            }
          }
        }
      } catch (error) {
        console.error('Error restoring session:', error);
      }

      setIsRestoringSession(false);
    };

    // Wait for hydration before attempting restore
    if (hasHydrated && !hasAttemptedRestore) {
      restoreSession();
    }
  }, [hasHydrated, hasAttemptedRestore, isAuthenticated, login]);

  // Detect fresh login: if isAuthenticated transitions to true AFTER session restore is complete
  // and the restore path didn't explicitly handle it, it means the user just logged in fresh
  const prevAuthRef = useRef(isAuthenticated);
  useEffect(() => {
    if (!sessionRestoreHandledRef.current && !isRestoringSession && !prevAuthRef.current && isAuthenticated) {
      isFreshLoginRef.current = true;
    }
    prevAuthRef.current = isAuthenticated;
  }, [isAuthenticated, isRestoringSession]);

  useEffect(() => {
    // Wait for hydration and session restore before checking auth state
    if (!hasHydrated || isRestoringSession) return;

    // Redirect based on authentication state
    if (isAuthenticated) {
      // Check if notification prompt needs to be shown (only on fresh login, never on session restore)
      const navigateAfterAuth = async () => {
        // Prevent duplicate navigation (ref avoids stale closure issues)
        if (hasNavigatedRef.current) return;
        hasNavigatedRef.current = true;

        const notificationPromptShown = await AsyncStorage.getItem('notification_prompt_shown');
        if (useAuthStore.getState().user?.approved === false) {
          router.replace('/pending' as never);
        } else if (isFreshLoginRef.current && !notificationPromptShown) {
          router.replace('/(auth)/notifications');
        } else {
          router.replace('/(tabs)');

          // Only check guide when going to tabs (not notifications screen)
          if (!hasCheckedFirstLogin) {
            setHasCheckedFirstLogin(true);
            checkFirstLogin().then((isFirstLogin) => {
              if (isFirstLogin) {
                setTimeout(() => {
                  startGuide();
                }, 1000);
              }
            });
          }
        }

        // Dismiss splash after navigation commit
        if (!splashDismissedRef.current) {
          splashDismissedRef.current = true;
          setTimeout(() => onSessionRestoreDone(), 150);
        }
      };
      navigateAfterAuth();
    } else {
      // Not authenticated — reset so navigation fires again on next login
      hasNavigatedRef.current = false;
      router.replace('/(auth)');
      // Dismiss splash
      if (!splashDismissedRef.current) {
        splashDismissedRef.current = true;
        setTimeout(() => onSessionRestoreDone(), 150);
      }
    }
  }, [isAuthenticated, hasHydrated, isRestoringSession]);

  // Any 403 "account_pending_approval" flips the account back to pending.
  useEffect(
    () =>
      onAccountPendingApproval(() => {
        if (useAuthStore.getState().user?.approved !== false) updateUser({ approved: false });
      }),
    [updateUser]
  );

  useEffect(() => {
    if (!hasHydrated || isRestoringSession || !isPending) return;
    if (pathname !== '/pending' && pathname !== '/contact') router.replace('/pending' as never);
  }, [isPending, pathname, hasHydrated, isRestoringSession]);

  // Alert-match push: iOS categories, tap / "View listing(s)" → detail page, Activity badge.
  useAlertPushHandling(hasHydrated && !isRestoringSession && isAuthenticated && !isPending);

  // This phone's push token belongs to the account signed in now (re-sent on every start and
  // after a login as another account), so it never keeps receiving another account's alerts.
  const userId = useAuthStore((state) => state.user?.id);
  useEffect(() => {
    if (hasHydrated && !isRestoringSession && isAuthenticated && userId) syncPushToken();
  }, [hasHydrated, isRestoringSession, isAuthenticated, userId]);

  return (
    <>
      <StatusBar style={colorScheme === 'dark' ? 'light' : 'dark'} />
      <Stack
        screenOptions={{
          headerShown: false,
        }}
      >
        <Stack.Screen name="(auth)" />
        <Stack.Screen name="(tabs)" options={{ animation: 'none' }} />
        <Stack.Screen name="pending" options={{ animation: 'fade', gestureEnabled: false }} />
        <Stack.Screen
          name="search"
          options={{
            animation: 'fade',
            animationDuration: 150,
          }}
        />
      </Stack>
      {__DEV__ && !/railway\.app|api\.watchsphere\.io/.test(process.env.EXPO_PUBLIC_API_BASE_URL ?? '') && (
        <View style={[devBannerStyles.banner, { top: insets.top }]} pointerEvents="none">
          <Text style={devBannerStyles.text}>DEV</Text>
        </View>
      )}
    </>
  );
}

export default function RootLayout() {
  const [splashAnimationDone, setSplashAnimationDone] = useState(false);
  const [sessionRestoreDone, setSessionRestoreDone] = useState(false);
  const [fontsLoaded] = useFonts({
    HankenGrotesk_300Light,
    HankenGrotesk_400Regular,
    HankenGrotesk_500Medium,
    HankenGrotesk_600SemiBold,
    HankenGrotesk_700Bold,
  });

  const onLayoutRootView = useCallback(async () => {
    if (fontsLoaded) {
      await SplashScreen.hideAsync();
    }
  }, [fontsLoaded]);

  useEffect(() => {
    if (fontsLoaded) {
      onLayoutRootView();
    }
  }, [fontsLoaded, onLayoutRootView]);

  const handleSplashComplete = () => {
    setSplashAnimationDone(true);
  };

  // Callback for RootLayoutNav to signal navigation has committed
  const handleSessionRestoreDone = useCallback(() => {
    setSessionRestoreDone(true);
  }, []);

  // Show splash until both animation is done AND initial navigation is done
  const showSplash = !splashAnimationDone || !sessionRestoreDone;

  if (!fontsLoaded) {
    return <View style={{ flex: 1, backgroundColor: '#000000' }} />;
  }

  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <V2Provider>
          <ConfigProvider>
            <FilterProvider>
              <SubscriptionProvider>
                <AIButtonProvider>
                  <NotificationProvider>
                    <ChatProvider>
                      <CurrencyProvider>
                        <GuideProvider>
                          <RootLayoutNav onSessionRestoreDone={handleSessionRestoreDone} />
                          {/* In-app notification banner - must be inside NotificationProvider */}
                          <NotificationHandler />
                        </GuideProvider>
                      </CurrencyProvider>
                    </ChatProvider>
                  </NotificationProvider>
                </AIButtonProvider>
              </SubscriptionProvider>
            </FilterProvider>
          </ConfigProvider>
        </V2Provider>
      </ThemeProvider>
      {/* Splash overlay — covers everything until auth decision + navigation commit */}
      {showSplash && (
        <View style={[StyleSheet.absoluteFill, { zIndex: 9999 }]}>
          <AnimatedSplashScreen onAnimationComplete={handleSplashComplete} />
        </View>
      )}
    </QueryClientProvider>
  );
}

const devBannerStyles = StyleSheet.create({
  banner: {
    position: 'absolute',
    right: 8,
    backgroundColor: '#F59E0B',
    paddingHorizontal: 8,
    paddingVertical: 3,
    borderRadius: 4,
    zIndex: 9999,
    opacity: 0.85,
  },
  text: {
    color: '#FFFFFF',
    fontSize: 10,
    fontWeight: '700',
    letterSpacing: 0.5,
  },
});
