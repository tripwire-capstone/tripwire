import { useCallback, useEffect, useState } from 'react';
import {
  ActionIcon, Alert, Anchor, Box, Button, Code, CopyButton, Group, Loader, Paper, Stack, Text, Title, Tooltip,
} from '@mantine/core';
import { IconCheck, IconCopy, IconLock } from '@tabler/icons-react';
import { Link } from 'react-router-dom';
import { createAgentKey, loadAgent } from '../api';
import { agentPrompt, envBlock } from '../components/agentPrompt';
import { homeUrl, newTripwireUrl } from '../components/links';
import { useCurrentProject } from '../components/Project';
import { useSession } from '../components/Session';
import { SetupFrame } from './Setup';

const ICON_SIZE = 18;
const ICON_STROKE = 1.6;

// A project's agent setup prompt: shown right after the project is created or connected, and later
// from the project picker. The prompt carries the project's ingest-only key.
export default function ProjectSetup() {
  const session = useSession();
  const { project } = useCurrentProject();
  const [agent, setAgent] = useState(null);
  const [error, setError] = useState(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(() => {
    loadAgent(project.id === 'local' ? null : project.id).then(setAgent, (failure) => setError(failure.message));
  }, [project.id]);
  useEffect(load, [load]);

  const createKey = async () => {
    setCreating(true);
    setError(null);
    try {
      setAgent(await createAgentKey(project.id));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setCreating(false);
    }
  };

  const name = project.name ?? 'Laminar project';
  const loggedIn = session.data?.auth === 'cognito';
  const hasKey = Boolean(agent?.ingestKey);

  return (
    <SetupFrame>
      <Paper withBorder radius="md" p="xl">
        <Stack gap="lg">
          <div>
            <Title order={2}>Set up {name}</Title>
            <Text c="dimmed" mt={4}>Copy the setup prompt into your coding agent, or set the variables yourself.</Text>
          </div>
          {error && <Alert color="red" variant="light">{error}</Alert>}
          {!agent && !error && <Loader size="sm" />}
          {agent && (
            <>
              {!hasKey && (
                <Alert color="yellow" variant="light" title="No agent key yet">
                  {loggedIn
                    ? 'The prompt needs an ingest-only key: it can send traces but not read them.'
                    : 'Set LMNR_INGEST_API_KEY in the backend\'s .env to show one here.'}
                  {loggedIn && (
                    <Group mt="sm">
                      <Button size="xs" loading={creating} onClick={createKey}>Create agent key</Button>
                    </Group>
                  )}
                </Alert>
              )}
              <CopyBox label="Setup prompt" text={agentPrompt({ projectName: name, agent })} />
              <Group gap={6} wrap="nowrap">
                <IconLock size={14} stroke={ICON_STROKE} />
                <Text size="xs" c="dimmed">
                  {hasKey ? 'Your agent key is included. It can only send traces, but don\'t share this prompt publicly.'
                    : 'The prompt has no key yet.'}
                </Text>
              </Group>
              <CopyBox label="Or set these variables" text={envBlock(agent)} mono />
            </>
          )}
          <Group justify="space-between">
            <Anchor component={Link} to={homeUrl()} size="sm" c="dimmed">Go to Tripwire</Anchor>
            <Button component={Link} to={newTripwireUrl()}>Create your first signal</Button>
          </Group>
        </Stack>
      </Paper>
    </SetupFrame>
  );
}

function CopyBox({ label, text, mono }) {
  return (
    <Box>
      <Text size="sm" fw={500} mb={6}>{label}</Text>
      <Paper withBorder radius="md" p="md" pos="relative">
        <CopyButton value={text} timeout={1500}>
          {({ copied, copy }) => (
            <Tooltip label={copied ? 'Copied' : 'Copy'} withArrow position="left">
              <ActionIcon variant="subtle" color={copied ? 'teal' : 'gray'} onClick={copy} aria-label={`Copy ${label.toLowerCase()}`}
                pos="absolute" top={8} right={8}>
                {copied ? <IconCheck size={ICON_SIZE} /> : <IconCopy size={ICON_SIZE} stroke={ICON_STROKE} />}
              </ActionIcon>
            </Tooltip>
          )}
        </CopyButton>
        {mono
          ? <Code block pr={40} style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{text}</Code>
          : <Text size="sm" pr={40} style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{text}</Text>}
      </Paper>
    </Box>
  );
}
