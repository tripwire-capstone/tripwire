import { useState } from 'react';
import { useElementSize } from '@mantine/hooks';
import { Link } from 'react-router-dom';
import { Anchor, Box, Paper, Text, Group, Stack, ColorSwatch, Tooltip, UnstyledButton } from '@mantine/core';
import { AreaChart, BarChart, LineChart, Sparkline } from '@mantine/charts';
import { formatTime, plural, toDate } from './format';
import { bucketIndex, makeBuckets } from './timeRange';
import { DATA_COLOR } from '../theme';

// Small trend line for tables and cards. `data` is a list of numbers (one per day).
export function ActivitySparkline({ data, w = 100, h = 28 }) {
  return <Sparkline w={w} h={h} data={data} curveType="monotone" color={DATA_COLOR} fillOpacity={0.15} />;
}

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

// Axis label for a bucket start, depending on bar size (like Laminar: "Thu 29", "12 PM", "Aug 09").
// compact (narrow charts): fewer labels: days only for hourly bars, every 14th day for daily bars.
function tickLabel(iso, minutes, i, compact = false) {
  // Labels are on the local clock (buckets start on local hours and local midnight).
  const local = toDate(iso);
  const [mo, d, hh, mm, dow] = [local.getMonth() + 1, local.getDate(), local.getHours(), local.getMinutes(), local.getDay()];
  // Day bars: a date every 7 bars (weekly); 2-day and week bars: every 4 bars. Narrow charts: half as many.
  if (minutes >= 1440) {
    const every = (minutes === 1440 ? 7 : 4) * (compact ? 2 : 1);
    return i % every === 0 ? `${MONTHS[mo - 1]} ${String(d).padStart(2, '0')}` : '';
  }
  // 6- and 12-hour bars (custom ranges of 2-3 weeks): each day; narrow charts every other day.
  if (minutes >= 360) return hh === 0 && (!compact || d % 2 === 1) ? `${WEEKDAYS[dow]} ${d}` : '';
  if (minutes >= 60) {
    if (hh === 0 && mm === 0) return `${WEEKDAYS[dow]} ${d}`;
    return !compact && hh === 12 && mm === 0 ? '12 PM' : '';
  }
  // Short ranges: about 4-8 labels: every 15 min (2-min bars), 30 min (5-min), hour (10-min), 3 hours (30-min).
  const every = (minutes <= 2 ? 15 : minutes <= 5 ? 30 : minutes <= 10 ? 60 : 180) * (compact ? 2 : 1);
  if ((hh * 60 + mm) % every !== 0) return '';
  if (hh === 0 && mm === 0) return `${WEEKDAYS[dow]} ${d}`;
  const h12 = hh % 12 || 12;
  return `${h12}${mm ? `:${String(mm).padStart(2, '0')}` : ''} ${hh >= 12 ? 'PM' : 'AM'}`;
}

// Stacked bars over time (Events and Runs tabs).
//   data:    one row per bucket: { bucket: <bucket start ISO>, <series name>: count, ... }
//   series:  [{ name, label, color }] stacked bottom to top
//   minutes: bucket size, for the axis labels
//   markers: [{ at: <bucket start ISO>, label: 'v1.4.1' }] drawn as vertical lines (app versions).
//            A label that would crowd the previous one is left off (the line still shows).
export function TimeBarChart({ data, series, minutes, markers = [], h = 200 }) {
  const ticks = data.map((row, i) => ({ v: row.bucket, label: tickLabel(row.bucket, minutes, i) }));
  const labelOf = Object.fromEntries(ticks.map((t) => [t.v, t.label]));
  return (
    <BarChart h={h} data={data} dataKey="bucket" type="stacked" series={series} gridAxis="x" withLegend={false}
      barProps={{ maxBarSize: 24 }}
      xAxisProps={{ interval: 0, tickLine: false, tickFormatter: (v) => labelOf[v] ?? '', tick: { fontSize: 13, fill: 'var(--mantine-color-dimmed)' } }}
      yAxisProps={{ allowDecimals: false, tick: { fontSize: 13, fill: 'var(--mantine-color-dimmed)' } }}
      referenceLines={spacedMarkers(markers, data).map((m) => ({ x: m.at, label: m.label ? `▼ ${m.label}` : undefined, color: 'gray.6', labelPosition: 'insideTopLeft' }))}
      tooltipProps={{ content: ({ label, payload }) => <BucketTooltip label={label} payload={payload} series={series} /> }} />
  );
}

// Lines over time (Home dashboard cards, like Laminar's dashboard charts). Same data shape as TimeBarChart.
export function TimeLineChart({ data, series, minutes, h = 180 }) {
  const ticks = data.map((row, i) => ({ v: row.bucket, label: tickLabel(row.bucket, minutes, i, true) }));
  const labelOf = Object.fromEntries(ticks.map((t) => [t.v, t.label]));
  return (
    <LineChart h={h} data={data} dataKey="bucket" series={series} gridAxis="x" withLegend={false} withDots={false}
      curveType="linear" strokeWidth={1.5}
      xAxisProps={{ interval: 0, tickLine: false, tickFormatter: (v) => labelOf[v] ?? '', tick: { fontSize: 13, fill: 'var(--mantine-color-dimmed)' } }}
      yAxisProps={{ allowDecimals: false, tick: { fontSize: 13, fill: 'var(--mantine-color-dimmed)' } }}
      tooltipProps={{ content: ({ label, payload }) => <BucketTooltip label={label} payload={payload} series={series} /> }} />
  );
}

// TimeLineChart plus a legend whose items show or hide their line. The y-axis rescales to the lines still shown,
// so hiding the busiest series makes the small ones readable. Hidden lines reset on reload.
//   linkFor (optional): series -> a link (e.g. to that signal), shown as a small ↗ after the name.
//   A series' `description` (optional) shows as a tooltip on its legend item.
export function ToggleLineChart({ data, series, minutes, h = 180, linkFor }) {
  const [hidden, setHidden] = useState([]);
  const visible = series.filter((s) => !hidden.includes(s.name));
  const toggle = (name) => setHidden((cur) => (cur.includes(name) ? cur.filter((n) => n !== name) : [...cur, name]));
  return (
    <>
      {visible.length > 0
        ? <TimeLineChart data={data} series={visible} minutes={minutes} h={h} />
        : (
          <Box h={h} style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <Text size="sm" c="dimmed" ta="center">All lines hidden. Click a legend item to show it.</Text>
          </Box>
        )}
      <Group gap="sm" mt="xs">
        {series.map((s) => {
          const off = hidden.includes(s.name);
          const to = linkFor?.(s);
          return (
            <Group key={s.name} gap={4} wrap="nowrap">
              <Tooltip label={s.description} disabled={!s.description} multiline w={240} withArrow>
                <UnstyledButton onClick={() => toggle(s.name)} aria-pressed={!off} aria-label={`${off ? 'Show' : 'Hide'} ${s.label}`}>
                  <Group gap={6} wrap="nowrap" style={{ opacity: off ? 0.45 : 1 }}>
                    <ColorSwatch size={10} radius="xs" color={`var(--mantine-color-${s.color.replace('.', '-')})`} withShadow={false} />
                    <Text size="xs" td={off ? 'line-through' : undefined}>{s.label}</Text>
                  </Group>
                </UnstyledButton>
              </Tooltip>
              {to && <Anchor component={Link} to={to} size="xs" aria-label={`Open ${s.label}`}>↗</Anchor>}
            </Group>
          );
        })}
      </Group>
    </>
  );
}

function BucketTooltip({ label, payload, series }) {
  if (!payload?.length) return null;
  const rows = series.map((s) => ({ ...s, value: payload.find((p) => p.dataKey === s.name)?.value ?? 0 })).filter((r) => r.value > 0);
  return (
    <Paper withBorder p="xs" shadow="md">
      <Text size="xs" c="dimmed" mb={4}>{formatTime(label)}</Text>
      {rows.length === 0 ? <Text size="xs">None</Text> : (
        <Stack gap={2}>
          {rows.map((r) => (
            <Group key={r.name} gap={6} wrap="nowrap">
              <ColorSwatch size={10} color={`var(--mantine-color-${r.color.replace('.', '-')})`} />
              <Text size="xs" style={{ flex: 1 }}>{r.label}</Text>
              <Text size="xs" fw={600}>{r.value}</Text>
            </Group>
          ))}
        </Stack>
      )}
    </Paper>
  );
}

// Leave a marker's label off when it sits within 8% of the chart of the previous labeled marker.
function spacedMarkers(markers, data) {
  const index = Object.fromEntries(data.map((row, i) => [row.bucket, i]));
  const gap = Math.max(1, Math.round(data.length * 0.08));
  let last = -Infinity;
  return markers.map((m) => {
    const i = index[m.at] ?? 0;
    if (i - last < gap) return { ...m, label: null };
    last = i;
    return m;
  });
}

// ---- Traces page: traces over time, those with a problem (warning or critical
//   event, as on Home) stacked in red on top (the demo's chart).
//   counts:  [{ bucket, traces, withProblems }] from useTraceCounts (empty buckets left out)
//   range:   the page's range; minutes: bar size (the API grouped by the same local-clock buckets)
const CHART_H = 160;
const MAX_TIME_LABELS = 5;
const LABEL_ROOM = 150; // px per time label, so they never overlap in a narrow window

const dayOf = (iso) => toDate(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
const timeOf = (iso) => toDate(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
const barSize = (minutes) => (minutes >= 1440 ? plural(minutes / 1440, 'day')
  : minutes >= 60 ? plural(minutes / 60, 'hour') : plural(minutes, 'minute'));

export function TraceCountChart({ counts, range, minutes }) {
  const [hover, setHover] = useState(null);
  const { ref: axis, width } = useElementSize();
  const buckets = makeBuckets(range.start, range.end, minutes).map((b) => ({ ...b, all: 0, flagged: 0 }));
  for (const c of counts) {
    const i = bucketIndex(buckets, c.bucket);
    if (i >= 0) { buckets[i].all += c.traces; buckets[i].flagged += c.withProblems; }
  }
  const n = buckets.length;
  if (n === 0) return null;
  const top = Math.max(2, Math.ceil(Math.max(...buckets.map((b) => b.all)) / 2) * 2);
  const ticks = [top, top / 2, 0];
  // Up to 5 time labels spread along the bars; a label shows the date when it's the first or the day changed.
  const shown = Math.min(MAX_TIME_LABELS, n, Math.max(2, Math.floor(width / LABEL_ROOM)));
  const labelAt = [...new Set(Array.from({ length: shown }, (_, k) => Math.round((k * (n - 1)) / Math.max(1, shown - 1))))];
  const total = buckets.reduce((sum, b) => sum + b.all, 0);
  const hovered = hover == null ? null : buckets[hover];

  return (
    <Paper withBorder p="md">
      <Group justify="space-between" gap="md" mb="xs">
        <Text size="xs" c="dimmed">One bar per {barSize(minutes).replace(/^1 /, '')} · {plural(total, 'trace')}</Text>
        <Group gap="md">
          <Group gap={4}><Box w={10} h={10} bg="var(--tw-quiet)" style={{ borderRadius: 2 }} /><Text size="xs" c="dimmed">No signal fired</Text></Group>
          <Group gap={4}><Box w={10} h={10} bg={DATA_COLOR} style={{ borderRadius: 2 }} /><Text size="xs" c="dimmed">Signal fired</Text></Group>
        </Group>
      </Group>
      <Box style={{ display: 'grid', gridTemplateColumns: '28px 1fr', columnGap: 8 }}>
        <Box h={CHART_H} style={{ display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
          {ticks.map((v) => <Text key={v} size="xs" c="dimmed" ta="right" lh={1}>{v}</Text>)}
        </Box>
        <Box h={CHART_H} pos="relative">
          {ticks.map((v, i) => (
            <Box key={v} pos="absolute" left={0} right={0}
              style={{ top: `${(i / 2) * 100}%`, borderTop: '1px dashed var(--mantine-color-default-border)' }} />
          ))}
          <Group gap={n > 40 ? 1 : 3} align="flex-end" h="100%" wrap="nowrap" pos="relative">
            {buckets.map((b, i) => (
              <Stack key={b.start} gap={0} justify="flex-end" h="100%" style={{ flex: 1, minWidth: 0 }}
                bg={hover === i ? 'var(--tw-selected)' : undefined} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                <Box bg="var(--tw-quiet)" h={`${((b.all - b.flagged) / top) * 100}%`} style={{ borderRadius: b.flagged ? '3px 3px 0 0' : 3 }} />
                <Box bg={DATA_COLOR} h={`${(b.flagged / top) * 100}%`} style={{ borderRadius: b.all === b.flagged ? '3px 3px 0 0' : 0 }} />
              </Stack>
            ))}
          </Group>
          {hovered && (
            <Paper shadow="md" withBorder p="sm" pos="absolute"
              style={{ top: 8, left: `min(calc(${((hover + 0.5) / n) * 100}% + 12px), calc(100% - 210px))`, width: 200, pointerEvents: 'none', zIndex: 2 }}>
              <Text size="sm" fw={700}>{minutes >= 1440 ? dayOf(hovered.start) : `${dayOf(hovered.start)}, ${timeOf(hovered.start)}`}</Text>
              <Text size="sm">{plural(hovered.all, 'trace')}</Text>
              <Text size="xs" c="dimmed">{plural(hovered.flagged, 'trace')} where a signal fired</Text>
            </Paper>
          )}
        </Box>
        <Box />
        <Box ref={axis} pos="relative" h={18} mt={6}>
          {labelAt.map((i, k) => {
            const at = buckets[i].start;
            const showDay = minutes >= 1440 || k === 0 || dayOf(at) !== dayOf(buckets[labelAt[k - 1]].start);
            const text = minutes >= 1440 ? dayOf(at) : `${showDay ? `${dayOf(at)} · ` : ''}${timeOf(at)}`;
            return (
              <Text key={i} size="xs" c="dimmed" pos="absolute" style={{
                left: `${((i + 0.5) / n) * 100}%`, whiteSpace: 'nowrap',
                transform: k === 0 ? 'none' : k === labelAt.length - 1 ? 'translateX(-100%)' : 'translateX(-50%)',
              }}>{text}</Text>
            );
          })}
        </Box>
      </Box>
    </Paper>
  );
}
