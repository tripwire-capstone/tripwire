import { useMemo, useState } from 'react';
import { Alert, Badge, Box, Collapse, Group, Loader, Stack, Text, UnstyledButton } from '@mantine/core';
import { IconChevronRight } from '@tabler/icons-react';
import { useVersions } from '../api';
import { formatRelative, formatTime, toDate } from './format';
import { sideBySide } from './textDiff';
import { cssColor } from '../theme';

// Settings → Versions, modeled on Laminar's: a timeline of a signal's versions, newest first. Each row
// says what changed from the version before; opening it shows a side-by-side diff of each changed field
// (the first version shows its whole definition). One version is open at a time; the newest starts open.

// The versioned fields, in the order Laminar lists them, with the signal form's labels.
const FIELDS = [
  ['name', 'Name'],
  ['instruction', 'Instruction'],
  ['output_schema', 'Output schema'],
  ['filters', 'Filters'],
  ['critical_guidance', 'Critical guidance'],
  ['model', 'Model'],
];
const LABEL = Object.fromEntries(FIELDS);

// A field as text: lists as indented JSON (as Laminar shows the schema), a missing value as "(none)".
const asText = (value) => {
  if (value === null || value === undefined || value === '') return '(none)';
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2);
};

// ['name', 'output_schema'] -> 'Name and Output schema changed'
function title(version) {
  if (version.number === 1) return 'Initial version';
  const labels = version.changed.map((f) => LABEL[f] ?? f);
  if (labels.length === 0) return 'No changes';
  const list = labels.length === 1 ? labels[0] : `${labels.slice(0, -1).join(', ')} and ${labels.at(-1)}`;
  return `${list} changed`;
}

const ICON = { size: 18, stroke: 1.6 };
const MOTION_MS = 200; // expand/collapse and the chevron's turn
const MONO = { fontFamily: 'var(--mantine-font-family-monospace)', fontSize: 'var(--mantine-font-size-xs)' };

export default function SignalVersions({ signalId }) {
  const { data: versions, error, loading } = useVersions(signalId);
  const [now] = useState(() => new Date().toISOString());
  // The one open version's number: undefined until the user clicks (= the newest), null = all closed.
  const [open, setOpen] = useState(undefined);

  if (loading) return <Loader size="sm" />;
  if (error) return <Alert color="red" title="Couldn't load versions">{error.message}</Alert>;

  const openNumber = open === undefined ? versions[0]?.number : open;
  // Opening a version closes the one that was open; clicking the open one closes it.
  const toggle = (number) => setOpen(number === openNumber ? null : number);

  return (
    <Stack gap="xs">
      <Text c="dimmed" size="sm">Track changes to your signal's definition, output schema and settings.</Text>
      <Stack gap={0} mt="sm">
        {versions.map((version, i) => (
          <VersionRow
            key={version.number}
            version={version}
            previous={versions[i + 1]}
            newest={i === 0}
            last={i === versions.length - 1}
            now={now}
            open={version.number === openNumber}
            onToggle={() => toggle(version.number)}
          />
        ))}
      </Stack>
    </Stack>
  );
}

function VersionRow({ version, previous, newest, last, now, open, onToggle }) {
  return (
    <Group align="stretch" gap="md" wrap="nowrap">
      {/* The timeline: the version's pill, and a line down to the next one */}
      <Stack align="center" gap={0} w={64} style={{ flexShrink: 0 }}>
        <Badge variant="dot" color={newest ? 'ink' : 'gray'} size="lg" radius="xl" tt="none" mt={2}
          style={{ overflow: 'visible' }} styles={{ label: { overflow: 'visible' } }}>
          v{version.number}
        </Badge>
        {!last && <Box style={{ flex: 1, width: 1, background: 'var(--mantine-color-default-border)' }} />}
      </Stack>
      <Stack gap="sm" pb="lg" style={{ flex: 1, minWidth: 0 }}>
        <UnstyledButton onClick={onToggle} aria-expanded={open}>
          <Group justify="space-between" wrap="nowrap">
            <div>
              <Text fw={600}>{title(version)}</Text>
              <Text size="sm" c="dimmed" title={formatTime(version.createdAt)}>
                {formatRelative(toDate(version.createdAt), now)}
              </Text>
            </div>
            {/* Turns to point down as the details open */}
            <IconChevronRight {...ICON} style={{ flexShrink: 0, transition: `transform ${MOTION_MS}ms ease`,
              transform: open ? 'rotate(90deg)' : 'none' }} />
          </Group>
        </UnstyledButton>
        {/* Slides open and shut (height + fade). Closed details stay mounted, so they don't recompute on reopen. */}
        <Collapse in={open} transitionDuration={MOTION_MS} transitionTimingFunction="ease">
          <Stack gap="sm">
            {previous ? <Changes version={version} previous={previous} /> : <Definition version={version} />}
          </Stack>
        </Collapse>
      </Stack>
    </Group>
  );
}

// The first version: its whole definition, read-only.
function Definition({ version }) {
  return FIELDS.map(([field, label]) => (
    <Stack key={field} gap={6}>
      <Text size="sm" fw={500}>{label}</Text>
      <Box p="sm" style={{ ...MONO, ...BOX, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
        {asText(version.fields[field])}
      </Box>
    </Stack>
  ));
}

// A later version: one side-by-side diff per field that changed.
function Changes({ version, previous }) {
  if (version.changed.length === 0) return <Text size="sm" c="dimmed">Nothing in the definition changed.</Text>;
  return FIELDS.filter(([field]) => version.changed.includes(field)).map(([field, label]) => (
    <Stack key={field} gap={6}>
      <Text size="sm" fw={500}>{label}</Text>
      <DiffTable
        before={asText(previous.fields[field])}
        after={asText(version.fields[field])}
        leftTitle={`v${previous.number}`}
        rightTitle={`v${version.number}`}
      />
    </Stack>
  ));
}

const BOX = {
  background: 'var(--tw-raised)',
  border: '1px solid var(--mantine-color-default-border)',
  borderRadius: 'var(--mantine-radius-md)',
};

const LINE_STYLE = {
  removed: { background: 'var(--mantine-color-red-light)', color: 'var(--mantine-color-red-light-color)' },
  added: { background: 'var(--mantine-color-green-light)', color: 'var(--mantine-color-green-light-color)' },
  same: {},
};
// The changed words: the line's color, stronger (mixed from the theme's colors, not hard-coded).
const WORD_STYLE = {
  removed: { background: `color-mix(in srgb, ${cssColor('red.7')} 45%, transparent)`, borderRadius: 2 },
  added: { background: `color-mix(in srgb, ${cssColor('green.7')} 45%, transparent)`, borderRadius: 2 },
};

function DiffTable({ before, after, leftTitle, rightTitle }) {
  const rows = useMemo(() => sideBySide(before, after), [before, after]);
  const [unfolded, setUnfolded] = useState(() => new Set()); // indexes of folds the user opened
  const cell = { padding: '2px 8px', verticalAlign: 'top' };
  const header = { ...cell, padding: '6px 8px', color: 'var(--mantine-color-dimmed)', borderBottom: '1px solid var(--mantine-color-default-border)' };
  const half = (side, divider = {}) => (
    <>
      <td style={{ ...cell, textAlign: 'right', color: 'var(--mantine-color-dimmed)', ...(side ? LINE_STYLE[side.kind] : {}), ...divider }}>
        {side?.number}
      </td>
      <td style={{ ...cell, whiteSpace: 'pre-wrap', wordBreak: 'break-word', ...(side ? LINE_STYLE[side.kind] : { background: 'var(--mantine-color-body)' }) }}>
        {side?.parts.map((part, k) => (
          <span key={k} style={part.changed ? WORD_STYLE[side.kind] : undefined}>{part.text}</span>
        ))}
      </td>
    </>
  );
  const line = (row, key) => (
    <tr key={key}>
      {half(row.left)}
      {half(row.right, { borderLeft: '1px solid var(--mantine-color-default-border)' })}
    </tr>
  );
  return (
    <Box style={{ ...BOX, overflow: 'hidden' }}>
      <table style={{ ...MONO, width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed' }}>
        <colgroup>
          <col style={{ width: 40 }} />
          <col />
          <col style={{ width: 40 }} />
          <col />
        </colgroup>
        <thead>
          <tr>
            <th colSpan={2} style={{ ...header, textAlign: 'left', fontWeight: 400 }}>{leftTitle}</th>
            <th colSpan={2} style={{ ...header, textAlign: 'left', fontWeight: 400, borderLeft: '1px solid var(--mantine-color-default-border)' }}>
              {rightTitle}
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.flatMap((row, i) => {
            if (row.type === 'line') return [line(row, i)];
            if (unfolded.has(i)) return row.rows.map((inner, k) => line(inner, `${i}-${k}`));
            return [
              <tr key={i}>
                <td colSpan={4} style={{ ...cell, padding: '4px 8px' }}>
                  <UnstyledButton
                    onClick={() => setUnfolded((s) => new Set(s).add(i))}
                    style={{ ...MONO, color: 'var(--mantine-color-dimmed)', fontStyle: 'italic' }}
                  >
                    … {row.count} unchanged lines
                  </UnstyledButton>
                </td>
              </tr>,
            ];
          })}
        </tbody>
      </table>
    </Box>
  );
}
