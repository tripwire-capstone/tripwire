import { useState } from 'react';
import { Alert } from '@mantine/core';

// Making a workspace or project from a form or dialog: one call to the API, which also makes its
// Laminar side (a Laminar project and its two keys) through Tripwire's own Laminar account.
//   const setup = useSetupRun();
//   const made = await setup.run(() => createProject(workspaceId, name));   // null when it failed
//   <SetupProgress setup={setup} />                                          // says why it failed
export function useSetupRun() {
  const [running, setRunning] = useState(false);
  const [error, setError] = useState(null);

  const run = async (call) => {
    setRunning(true);
    setError(null);
    try {
      return await call();
    } catch (failure) {
      setError(failure.message);
      return null;
    } finally {
      setRunning(false);
    }
  };

  return { run, running, error };
}

export function SetupProgress({ setup }) {
  if (!setup.error) return null;
  return <Alert color="red" variant="light" title="Nothing was made">{setup.error}</Alert>;
}
