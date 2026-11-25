import { useEffect, useMemo, useState } from 'react';
import { Alert, Button, Code, Group, Loader, Paper, Select, Stack, Text, Title } from '@mantine/core';
import { useSearchParams } from 'react-router-dom';
import { LOCAL, approveDevice, defaultProject, denyDevice, loadDevice } from '../api';
import { SessionWait, useSession } from '../components/Session';
import { SetupFrame } from './Setup';

// Where the install script's sign-in is approved: the script shows a code and opens this page. The
// person checks the code matches their terminal and picks the project to connect; the script then
// collects that project's agent settings. Only connected projects can be picked: a project made in
// Laminar is connected from the app first.
export default function Device() {
  const session = useSession();
  const [params] = useSearchParams();
  const code = params.get('code') ?? '';
  const [device, setDevice] = useState(null);
  const [error, setError] = useState(null);
  const [project, setProject] = useState(null);
  const [busy, setBusy] = useState(false);

  const options = useMemo(() => (session.status === 'ready' ? projectOptions(session.data) : []), [session]);

  useEffect(() => {
    if (!code) return;
    loadDevice(code).then(setDevice, (failure) => setError(failure.message));
  }, [code]);

  useEffect(() => {
    if (project || session.status !== 'ready' || !options.length) return;
    const preferred = defaultProject(session.data);
    setProject(options.some((o) => o.value === preferred) ? preferred : options[0].value);
  }, [options, project, session]);

  if (session.status !== 'ready') return <SessionWait session={session} />;

  const act = async (action) => {
    setBusy(true);
    setError(null);
    try {
      setDevice(await action());
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  };

  let body;
  if (!code) body = <Text c="dimmed">Open this page from the link the install script printed in your terminal.</Text>;
  else if (!device && !error) body = <Loader size="sm" />;
  else if (device?.status === 'approved') {
    body = <Alert color="teal" variant="light" title="Approved">Go back to your terminal: the script carries on from there.</Alert>;
  } else if (device?.status === 'denied') {
    body = <Alert color="gray" variant="light" title="Denied">The script stops. Nothing was handed over.</Alert>;
  } else if (device?.status === 'expired') {
    body = <Alert color="yellow" variant="light" title="This code expired">Run the install script again for a new one.</Alert>;
  } else if (device) {
    body = (
      <Stack gap="md">
        <Text>Check this matches the code in your terminal:</Text>
        <Code fz="xl" fw={700} ta="center" py="sm" block>{device.userCode}</Code>
        {options.length ? (
          <Select label="Project to connect" data={options} value={project} onChange={setProject}
            allowDeselect={false} searchable={options.length > 6} />
        ) : (
          <Alert color="yellow" variant="light">No project is connected to Tripwire yet. Set one up first.</Alert>
        )}
        <Text size="sm" c="dimmed">
          Approving gives the script this project&apos;s Laminar address and its agent key, which can only send
          traces. Deny if you didn&apos;t run the script yourself.
        </Text>
        <Group justify="flex-end">
          <Button variant="subtle" color="gray" disabled={busy} onClick={() => act(() => denyDevice(code))}>Deny</Button>
          <Button loading={busy} disabled={!project} onClick={() => act(() => approveDevice(code, project))}>Approve</Button>
        </Group>
      </Stack>
    );
  }

  return (
    <SetupFrame>
      <Paper withBorder radius="md" p="xl">
        <Stack gap="lg">
          <Title order={2}>Connect a project from your terminal</Title>
          {error && <Alert color="red" variant="light">{error}</Alert>}
          {body}
        </Stack>
      </Paper>
    </SetupFrame>
  );
}

// Connected projects the person can see: "Workspace / project" when logged in; locally, the deploy's
// connected projects (their names are Laminar's, which there's no session to ask for).
function projectOptions(data) {
  if (data.auth !== 'cognito') {
    const ids = data.setup.projects.length ? data.setup.projects : [LOCAL];
    return ids.map((id) => ({ value: id, label: id === LOCAL ? 'This Tripwire\'s project' : `Laminar project ${id.slice(0, 8)}` }));
  }
  return data.workspaces.flatMap((w) => w.projects.filter((p) => p.connected)
    .map((p) => ({ value: p.id, label: `${w.name} / ${p.name}` })));
}
