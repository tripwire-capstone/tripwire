import { Badge, Box, Group, Text } from '@mantine/core';
import { IconAlertOctagon, IconAlertTriangle, IconInfoCircle } from '@tabler/icons-react';
import { SEVERITY_COLOR, KIND_COLOR, NOTIFICATION_LABEL, STATUS_OK_COLOR, cssColor } from '../theme';

// Small labels used on several screens. Colors come from theme.js conventions.

// Severity carries an icon and a word as well as a color, so it never depends on color alone.
const SEVERITY = {
  critical: { icon: IconAlertOctagon, label: 'Critical' },
  warning: { icon: IconAlertTriangle, label: 'Warning' },
  info: { icon: IconInfoCircle, label: 'Info' },
};

export function SeverityBadge({ severity }) {
  const s = SEVERITY[severity] ?? { icon: IconInfoCircle, label: severity };
  const Icon = s.icon;
  return (
    <Badge color={SEVERITY_COLOR[severity] ?? 'gray'} variant="light" tt="none" fw={600}
      leftSection={<Icon size={13} stroke={2} />} style={{ flexShrink: 0, overflow: 'visible' }}>
      {s.label}
    </Badge>
  );
}

export function KindBadge({ kind, size = 'sm' }) {
  return (
    <Badge color={KIND_COLOR[kind]} variant="outline" size={size} tt="none" fw={500}>
      {kind === 'preset' ? 'Preset' : kind === 'custom' ? 'Custom' : kind}
    </Badge>
  );
}

// A dot and a word: green when the signal is on (green means healthy/on only), gray when paused.
export function StatusBadge({ status }) {
  const on = status === 'active';
  return (
    <Group gap={6} wrap="nowrap">
      <Box w={8} h={8} style={{ borderRadius: 8, flexShrink: 0, background: on ? cssColor(`${STATUS_OK_COLOR}.6`) : 'var(--mantine-color-dimmed)' }} />
      <Text size="sm" c={on ? undefined : 'dimmed'}>{on ? 'Active' : status === 'paused' ? 'Paused' : status}</Text>
    </Group>
  );
}
