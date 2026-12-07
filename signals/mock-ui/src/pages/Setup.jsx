import { useState } from 'react';
import { Alert, Anchor, Button, Center, Group, Paper, PasswordInput, Stack, Text, Title } from '@mantine/core';
import { Navigate, useNavigate } from 'react-router-dom';
import { connectWithKeys, createWorkspace, defaultProject, logOut } from '../api';
import { WorkspaceFields } from '../components/CreateDialogs';
import { SessionWait, useSession } from '../components/Session';
import { useSetupRun } from '../components/SetupSteps';
import { projectSetupUrl, projectUrl } from '../components/links';

// First-time setup: the page people land on when there's nothing for them to open yet.
//   logged in, the account owner      the form: name a workspace and its first project; Tripwire makes
//   (or nobody is owner yet)           both, and their Laminar side
//   logged in, anyone else            "ask the account owner to invite you"
//   something to open                 straight to their project (more come from the project picker)
//   no login (locally)                paste two keys of a project made in Laminar
// A project's own agent setup prompt is ProjectSetup.jsx.
export default function Setup() {
  const session = useSession();
  if (session.status !== 'ready') return <SessionWait session={session} />;
  const data = session.data;

  const id = defaultProject(data);
  if (id) return <Navigate to={projectUrl(id)} replace />;

  let content;
  if (data.auth !== 'cognito') content = <LocalNotConnected />;
  else if (data.isOwner || !data.owner) content = <SetupForm />;
  else content = <NotInvited owner={data.owner} />;

  return (
    <SetupFrame>
      <Paper withBorder radius="md" p="xl">{content}</Paper>
    </SetupFrame>
  );
}

// The full-screen frame of the setup pages, with "Log out" when there's a way to.
export function SetupFrame({ children }) {
  const session = useSession();
  return (
    <Center mih="100vh" p="lg">
      <Stack w="100%" maw={720} gap="xs">
        {children}
        {session.data?.logout && (
          <Text size="xs" c="dimmed" ta="center">
            {session.data.email} ·{' '}
            <Anchor component="button" size="xs" onClick={() => logOut(session.data).then(session.reload)}>Log out</Anchor>
          </Text>
        )}
      </Stack>
    </Center>
  );
}

function SetupForm() {
  const session = useSession();
  const navigate = useNavigate();
  const setup = useSetupRun();

  const submit = async (name, projectName) => {
    const made = await setup.run(() => createWorkspace(name, projectName));
    if (made) {
      await session.reload();
      navigate(projectSetupUrl(made.projectId));
    }
  };

  return (
    <Stack gap="lg">
      <div>
        <Title order={2}>Set up Tripwire</Title>
        <Text c="dimmed" mt={4}>
          Name your first workspace and the project your agent will send traces to. You can add more workspaces
          and projects later, and invite your team from Members.
        </Text>
      </div>
      <WorkspaceFields setup={setup} onSubmit={submit} />
    </Stack>
  );
}

function NotInvited({ owner }) {
  return (
    <Stack gap="sm">
      <Title order={2}>You&apos;re not in a workspace yet</Title>
      <Text c="dimmed">
        Ask <Text span fw={600} c="bright">{owner}</Text>, who runs this Tripwire, to invite you from the Members page.
      </Text>
    </Stack>
  );
}

function LocalNotConnected() {
  const session = useSession();
  const navigate = useNavigate();
  const [laminarKey, setLaminarKey] = useState('');
  const [ingestKey, setIngestKey] = useState('');
  const [running, setRunning] = useState(false);
  const [error, setError] = useState(null);

  const submit = async (event) => {
    event.preventDefault();
    setRunning(true);
    setError(null);
    try {
      const projectId = await connectWithKeys(laminarKey.trim(), ingestKey.trim());
      await session.reload();
      navigate(projectSetupUrl(projectId));
    } catch (failure) {
      setError(failure.message);
      setRunning(false);
    }
  };

  return (
    <form onSubmit={submit}>
      <Stack gap="lg">
        <div>
          <Title order={2}>Connect a Laminar project</Title>
          <Text c="dimmed" mt={4}>
            Running without a login, Tripwire can&apos;t create the project for you. In Laminar, open the project
            (Settings → Project API keys) and create two keys: a full one for Tripwire, and an ingest-only one for
            your agent. Tripwire checks the first with Laminar and saves both, encrypted.
          </Text>
        </div>
        <PasswordInput label="Project API key" placeholder="Paste the full key" value={laminarKey} autoComplete="off"
          data-autofocus disabled={running} onChange={(e) => setLaminarKey(e.currentTarget.value)} />
        <PasswordInput label="Ingest-only key, for your agent" placeholder="Paste the ingest-only key" value={ingestKey}
          autoComplete="off" disabled={running} onChange={(e) => setIngestKey(e.currentTarget.value)} />
        {error && <Alert color="red" variant="light">{error}</Alert>}
        <Group justify="flex-end">
          <Button type="submit" loading={running} disabled={!laminarKey.trim() || !ingestKey.trim()}>Connect</Button>
        </Group>
      </Stack>
    </form>
  );
}
