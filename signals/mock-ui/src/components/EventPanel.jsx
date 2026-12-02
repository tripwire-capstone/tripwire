import { Link } from 'react-router-dom';
import { Anchor, Box, Drawer, Group, Stack, Table, Text } from '@mantine/core';
import { useEventTrace } from '../api';
import { SeverityBadge } from './Badges';
import TraceView from './TraceView';
import { formatTime, formatRelative } from './format';

// Side panel for one event: its fields, its trace with evidence, and ids. Used on a signal's page and,
// on top of the trace panel, on the Traces page.
//   event:      from useEvents (a signal's list) or useEvent (one event by ID); null while loading
//   fields:     the field names to list, in order
//   signalUrl:  shown as a link to the event on its signal's page when set
//   linkState:  router state sent with that link (the Traces page sends { backTo } for a way back)
//   drawer:     extra Drawer props (size, zIndex, styles, ...) for placing it next to another panel
export default function EventPanel({ opened, event, error, fields, now, onClose, signalName, signalUrl, linkState, ...drawer }) {
  return (
    <Drawer opened={opened} onClose={onClose} position="right" size="lg" {...drawer}
      title={(
        <Group gap="xs">
          <Text fw={600}>Event</Text>
          {event && <SeverityBadge severity={event.severity} />}
        </Group>
      )}>
      {!event && (error
        ? <Text size="sm" c="red">Couldn&apos;t load this event: {error.message}</Text>
        : <Text size="sm" c="dimmed">Loading…</Text>)}
      {event && (
        <Stack gap="md">
          <Text size="sm" c="dimmed">{formatTime(event.time)} · {formatRelative(event.time, now)}</Text>

          {signalUrl && (
            <Box>
              <Label>Signal</Label>
              <Group gap={6}>
                <Text size="sm">{signalName}</Text>
                <Anchor component={Link} to={signalUrl} state={linkState} size="sm">Open on its page</Anchor>
              </Group>
            </Box>
          )}

          {fields.map((name) => (
            <Box key={name}>
              <Label>{name}</Label>
              <Text size="sm">{String(event.payload[name] ?? '—')}</Text>
            </Box>
          ))}

          <Box>
            <Label>Trace</Label>
            <EventTrace event={event} />
          </Box>

          <Table verticalSpacing={4}>
            <Table.Tbody>
              {[['Event ID', event.id], ['Run ID', event.runId], ['Trace ID', event.traceId],
                ['Session', event.conversationId ?? '—'], ['Evidence', event.evidenceLabels.join(', ') || '—'],
                ['Signal version', event.versionNumber]].map(([k, v]) => (
                <Table.Tr key={k}><Table.Td><Text size="xs" c="dimmed">{k}</Text></Table.Td><Table.Td><Text size="xs" ff="monospace">{v}</Text></Table.Td></Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Stack>
      )}
    </Drawer>
  );
}

// The event's trace, read live from Laminar when the panel opens, with this event's evidence flagged.
function EventTrace({ event }) {
  return <TraceView trace={useEventTrace(event)} />;
}

function Label({ children }) {
  return <Text size="xs" c="dimmed" tt="uppercase" fw={600} mb={2} style={{ letterSpacing: '0.04em' }}>{children}</Text>;
}
