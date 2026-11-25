import { useState } from 'react';
import { Alert, List, Loader, ThemeIcon } from '@mantine/core';
import { IconCheck } from '@tabler/icons-react';
import { runSetup } from '../api';

const STEPS = [
  { id: 'workspace', label: 'Create the project in Laminar' },
  { id: 'keys', label: 'Create its API keys' },
  { id: 'connect', label: 'Connect Tripwire' },
];

// Running the setup steps (src/api/session.js runSetup) from a form, a dialog or the Connect page.
// What a failed attempt already made is kept, so "Try again" picks up where it stopped.
//   const setup = useSetupRun();
//   const made = await setup.run({ workspace, projectName });   // null when it failed
//   <SetupProgress setup={setup} />
export function useSetupRun() {
  const [step, setStep] = useState(null);
  const [error, setError] = useState(null);
  const [created, setCreated] = useState({});

  const run = async (what) => {
    setError(null);
    try {
      const made = await runSetup(what, created, setStep);
      setStep(null);
      return made;
    } catch (failure) {
      if (failure.created) setCreated(failure.created);
      setError(failure.message);
      setStep(null);
      return null;
    }
  };

  return { run, step, error, running: step !== null, started: Boolean(created.projectId) };
}

export function SetupProgress({ setup, steps = STEPS }) {
  const { step, error, started } = setup;
  const current = steps.findIndex((s) => s.id === step);
  return (
    <>
      {step && (
        <List spacing={6} size="sm" center>
          {steps.map((s, i) => {
            const icon = i < current
              ? <ThemeIcon size={20} radius="xl" color="teal" variant="light"><IconCheck size={14} /></ThemeIcon>
              : i === current ? <Loader size={16} /> : <ThemeIcon size={20} radius="xl" color="gray" variant="light" />;
            return <List.Item key={s.id} icon={icon} c={i > current ? 'dimmed' : undefined}>{s.label}</List.Item>;
          })}
        </List>
      )}
      {error && (
        <Alert color="red" variant="light" title="Setup stopped">
          {error}
          {started && ' What was already created is kept: try again to finish.'}
        </Alert>
      )}
    </>
  );
}

// First-time setup and "Create workspace" make a workspace too.
export const WORKSPACE_STEPS = [
  { id: 'workspace', label: 'Create the workspace and project in Laminar' },
  ...STEPS.slice(1),
];
