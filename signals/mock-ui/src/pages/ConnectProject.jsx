import { Button, Group, Paper, Stack, Text, Title } from '@mantine/core';
import { useNavigate } from 'react-router-dom';
import { canManage } from '../api';
import { useCurrentProject } from '../components/Project';
import { useSession } from '../components/Session';
import { SetupProgress, useSetupRun } from '../components/SetupSteps';
import { projectSetupUrl } from '../components/links';
import { SetupFrame } from './Setup';

const STEPS = [
  { id: 'keys', label: 'Create its API keys' },
  { id: 'connect', label: 'Connect Tripwire' },
];

// A project made in Laminar itself, which Tripwire has no keys for. Laminar shows a key's value
// only once, so Tripwire can't use the project's existing keys: connecting makes two new ones.
// Owners and admins can connect it; everyone else is told whom to ask.
export default function ConnectProject() {
  const session = useSession();
  const navigate = useNavigate();
  const { workspace, project } = useCurrentProject();
  const setup = useSetupRun();
  const manager = canManage(workspace);

  const connect = async () => {
    const made = await setup.run({ projectId: project.id });
    if (made) {
      await session.reload();
      navigate(projectSetupUrl(project.id));
    }
  };

  return (
    <SetupFrame>
      <Paper withBorder radius="md" p="xl">
        <Stack gap="lg">
          <div>
            <Title order={2}>{project.name} isn&apos;t connected to Tripwire</Title>
            <Text c="dimmed" mt={4}>
              {manager
                ? 'It was made in Laminar, so Tripwire has no keys for it yet. Connecting creates two: one for '
                  + 'Tripwire to read traces, and one for your agent to send them.'
                : `It was made in Laminar. Ask an owner or admin of ${workspace.name} to connect it from here.`}
            </Text>
          </div>
          <SetupProgress setup={setup} steps={STEPS} />
          {manager && (
            <Group justify="flex-end">
              <Button loading={setup.running} onClick={connect}>{setup.error ? 'Try again' : 'Connect to Tripwire'}</Button>
            </Group>
          )}
        </Stack>
      </Paper>
    </SetupFrame>
  );
}
