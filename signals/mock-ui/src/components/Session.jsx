import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { Alert, Button, Center, Loader, Stack, Text } from '@mantine/core';
import { loadSession } from '../api';
import DevLogin from './DevLogin';

// The session for the whole app: who is logged in, what is connected, and their workspaces and projects.
// Loaded once (signing in to Laminar on the way, see src/api/session.js); pages read it with useSession().
const SessionContext = createContext(null);
const REFRESH_AFTER_MS = 3000; // focus and visibilitychange fire together; one refresh is enough

export function SessionProvider({ children }) {
  const [state, setState] = useState({ status: 'loading', data: null, error: null });
  // Returns a promise, so callers can go on once the new session is in (after creating a project, say).
  const load = useCallback(() => {
    setState((s) => ({ ...s, status: 'loading', error: null }));
    return loadSession().then(
      (data) => setState({ status: 'ready', data, error: null }),
      (error) => setState({ status: 'error', data: null, error }),
    );
  }, []);
  useEffect(() => { load(); }, [load]);

  // Coming back to the tab: read workspaces and projects again without a spinner, so what changed in
  // Laminar meanwhile shows (a new project, a rename, a switch: components/Project.jsx follows it).
  // A failed refresh keeps what's on screen.
  useEffect(() => {
    let last = Date.now();
    const refresh = () => {
      if (document.visibilityState !== 'visible' || Date.now() - last < REFRESH_AFTER_MS) return;
      last = Date.now();
      loadSession().then((data) => {
        setState((s) => (s.status === 'ready' && !data.needsLogin ? { ...s, data } : s));
      }, () => {});
    };
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, []);
  // Local development's pretend login stands in for Cognito's page, in front of everything.
  if (state.status === 'ready' && state.data.needsLogin) return <DevLogin anyEmail={state.data.anyEmail} onLoggedIn={load} />;
  return <SessionContext.Provider value={{ ...state, reload: load }}>{children}</SessionContext.Provider>;
}

// { status: 'loading' | 'ready' | 'error', data: { auth, email, dev, setup, workspaces }, error, reload }
// (src/api/session.js describes data)
export const useSession = () => useContext(SessionContext);

// Shown while the session loads, or when it can't.
export function SessionWait({ session }) {
  if (session.status === 'error') {
    return (
      <Center mih="100vh" p="lg">
        <Stack maw={480}>
          <Alert color="red" title="Couldn't start Tripwire">{session.error.message}</Alert>
          <Button variant="light" onClick={session.reload}>Try again</Button>
        </Stack>
      </Center>
    );
  }
  return (
    <Center mih="100vh">
      <Stack align="center" gap="sm">
        <Loader size="sm" />
        <Text c="dimmed" size="sm">Signing you in…</Text>
      </Stack>
    </Center>
  );
}
