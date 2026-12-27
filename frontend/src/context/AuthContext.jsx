import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api, ApiError } from '../services/api';

const STORAGE_KEY = 'krikbuzz.auth';

function readStoredAuth() {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed?.token && parsed?.user?.id) return { token: parsed.token, user: parsed.user };
  } catch {
    /* corrupted storage is ignored */
  }
  return null;
}

function persist(auth) {
  try {
    if (auth) window.localStorage.setItem(STORAGE_KEY, JSON.stringify(auth));
    else window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    /* private mode or quota: session simply won't persist across reloads */
  }
}

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  // Read once synchronously so the first paint already knows who is logged in.
  const [auth, setAuth] = useState(readStoredAuth);
  const [initializing, setInitializing] = useState(() => Boolean(readStoredAuth()?.token));

  // Validate a cached token with the server on first load. A 401 clears the
  // session; a network failure keeps it so the app still works offline.
  useEffect(() => {
    const stored = readStoredAuth();
    if (!stored?.token) {
      setInitializing(false);
      return undefined;
    }
    let cancelled = false;
    (async () => {
      try {
        const user = await api.me(stored.token);
        if (cancelled) return;
        const next = { token: stored.token, user };
        persist(next);
        setAuth(next);
      } catch (error) {
        if (cancelled) return;
        if (error instanceof ApiError && (error.status === 401 || error.status === 404)) {
          persist(null);
          setAuth(null);
        }
      } finally {
        if (!cancelled) setInitializing(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const applySession = useCallback((payload) => {
    const next = { token: payload.token, user: payload.user };
    persist(next);
    setAuth(next);
    setInitializing(false);
    return next.user;
  }, []);

  const login = useCallback(
    async (email, password) => {
      const payload = await api.login({ email, password });
      return applySession(payload);
    },
    [applySession],
  );

  const signup = useCallback(
    async ({ email, password, name }) => {
      const payload = await api.signup({ email, password, name });
      return applySession(payload);
    },
    [applySession],
  );

  const logout = useCallback(() => {
    persist(null);
    setAuth(null);
  }, []);

  // Keep tabs in sync when the fan logs out in another tab.
  useEffect(() => {
    const onStorage = (event) => {
      if (event.key !== STORAGE_KEY) return;
      const stored = readStoredAuth();
      setAuth(stored);
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const value = useMemo(
    () => ({
      user: auth?.user ?? null,
      token: auth?.token ?? null,
      isAuthenticated: Boolean(auth?.token && auth?.user),
      initializing,
      login,
      signup,
      logout,
    }),
    [auth, initializing, login, signup, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used inside an AuthProvider');
  return context;
}
