import { useState } from 'react';
import { notifications } from '@mantine/notifications';
import { useDebouncedValue } from '@mantine/hooks';
import { Link, useOutletContext, useParams, useSearchParams } from 'react-router-dom';
import {
  Alert, Anchor, Badge, Box, Breadcrumbs, Button, Checkbox, CloseButton, Code, Collapse, Divider, Drawer, Group, Kbd,
  List, Menu, Pagination, Paper, SegmentedControl, Skeleton, Stack, Table, Text, TextInput, Title, Tooltip, UnstyledButton,
} from '@mantine/core';
import {
  IconAlertCircle, IconAlertTriangle, IconChevronDown, IconChevronRight, IconFlag, IconRefresh, IconRobot, IconTool,
  IconUser,
} from '@tabler/icons-react';
import {
  FEATURES, editSignal, setActive, testRun, useClusters, useEventCounts, useEventTrace, useEvents, useRunCounts, useRuns,
  useSignal, useVersions,
} from '../api';
import { SeverityBadge, KindBadge, StatusBadge } from '../components/Badges';
import { TimeBarChart } from '../components/Charts';
import TimeRangePicker from '../components/TimeRangePicker';
import PageHeader from '../components/PageHeader';
import TripwireForm from '../components/TripwireForm';
import SignalVersions from '../components/SignalVersions';
import { useOpenAIKeyGate } from '../components/OpenAIKeyGate';
import { formatTime, formatRelative, formatCost, shortId, plural } from '../components/format';
import { tripwireListUrl } from '../components/links';
import { rangeFromParams, bucketMinutesFor, makeBuckets, bucketIndex, shortLabel } from '../components/timeRange';
import { clusterColor, cssColor, UNCLUSTERED_COLOR, RUN_COLORS, CLUSTER_COLORS } from '../theme';

// A signal's page, modeled on Laminar's Signal page: Events, Runs and Settings tabs with a time range.
// Address: /signals/<id>?tab=&event=&pastHours=&pageNumber=&severity=...
// Reads the real API. Counts, charts, filters, search and paging all happen in the database, so every
// number covers the whole time range, not just the rows loaded. App versions stay hidden (src/api/features.js).

const PAGE_SIZE = 25;
const DEFAULT_HOURS = 72; // a signal's page opens on the past 3 days
const SEVERITIES = ['critical', 'warning', 'info'];
const SEARCH_PAUSE_MS = 300; // search runs after a short pause in typing, not on every keystroke
const OTHER_CLUSTERS_COLOR = 'gray.6';

// "Now" in the pages' time format (UTC, no zone). Read once, and again when Refresh is clicked.
const currentTime = () => new Date().toISOString().slice(0, 19);

export default function TripwireDetail() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const { data: tripwire, error, loading, reload } = useSignal(id);
  const [now, setNow] = useState(currentTime);
  const [notice, setNotice] = useState('');
  const [toggling, setToggling] = useState(false);
  // Turning a signal on needs the OpenAI key first.
  const { settings } = useOutletContext();
  const { requireOpenAI, modal } = useOpenAIKeyGate(settings);

  if (!tripwire && loading) return <Text c="dimmed">Loading…</Text>;
  if (!tripwire && (error?.status === 404 || error?.status === 422)) {
    return (
      <PageHeader title="Signal not found" description={`There's no signal "${id}".`}
        actions={<Button component={Link} to={tripwireListUrl()}>All signals</Button>} />
    );
  }
  if (!tripwire) {
    return (
      <Alert color="red" title="Couldn't load this signal">
        <Group justify="space-between"><Text size="sm">{error?.message}</Text>
          <Button variant="light" color="gray" onClick={reload}>Try again</Button></Group>
      </Alert>
    );
  }

  const tab = ['events', 'runs', 'settings'].includes(params.get('tab')) ? params.get('tab') : 'events';
  // Change some params, keep the rest. Changing anything but the page resets paging.
  const update = (changes) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) (v === null || v === undefined || v === '' ? next.delete(k) : next.set(k, v));
    if (!('pageNumber' in changes)) next.delete('pageNumber');
    setParams(next);
  };
  const refresh = () => setNow(currentTime());

  async function toggleActive() {
    setToggling(true);
    const turningOn = tripwire.status !== 'active';
    try {
      const change = () => setActive(tripwire.id, turningOn);
      const saved = await (turningOn ? requireOpenAI(change) : change());
      setNotice(saved.status === 'active' ? 'Signal turned on: it judges new traces again.' : 'Signal turned off: new traces get no runs.');
      reload();
    } catch (e) {
      setNotice(e.cancelled ? 'Still off: it needs an OpenAI key to turn on.' : `Couldn't change it: ${e.message}`);
    } finally {
      setToggling(false);
    }
  }

  // A popup, since the Save button is at the bottom of a long form and this page's notice is at the top.
  function saved(signal) {
    notifications.show({
      color: 'teal',
      message: signal.versionNumber === tripwire.versionNumber
        ? `Saved. Nothing in the definition changed, so ${signal.name} stays on version ${signal.versionNumber}.`
        : `Saved: ${signal.name} is now on version ${signal.versionNumber}.`,
    });
    setNotice('');
    reload();
  }

  return (
    <Stack gap="md">
      <Stack gap={4}>
        <Group justify="space-between">
          <Group gap="xs" align="baseline">
            <Breadcrumbs separator="/">
              <Anchor component={Link} to={tripwireListUrl()} c="dimmed" size="lg">Signals</Anchor>
              <Title order={3}>{tripwire.name}</Title>
            </Breadcrumbs>
            <KindBadge kind={tripwire.kind} />
            <StatusBadge status={tripwire.status} />
          </Group>
          <Button variant="light" color="gray" size="xs" loading={toggling} onClick={toggleActive}>
            {tripwire.status === 'active' ? 'Turn off' : 'Turn on'}
          </Button>
        </Group>
        {/* The judge model: worth noticing, not a headline (changed in Settings → General). */}
        <Text size="xs" c="dimmed">Model <Text span inherit ff="monospace">{tripwire.model}</Text></Text>
      </Stack>
      {notice && <Text role="status" size="sm" c="dimmed">{notice}</Text>}

      <Group gap="sm">
        <SegmentedControl value={tab} onChange={(v) => update({ tab: v === 'events' ? null : v, event: null, section: null })}
          data={[{ value: 'events', label: 'Events' }, { value: 'runs', label: 'Runs' }, { value: 'settings', label: 'Settings' }]} />
        {tab !== 'settings' && <TimeRangePicker defaultHours={DEFAULT_HOURS} now={now} />}
      </Group>

      {tab === 'events' && <EventsTab tripwire={tripwire} params={params} update={update} now={now} onRefresh={refresh} />}
      {tab === 'runs' && <RunsTab tripwire={tripwire} params={params} update={update} now={now} onRefresh={refresh} />}
      {tab === 'settings' && <SettingsTab tripwire={tripwire} params={params} update={update} onSaved={saved} />}
      {modal}
    </Stack>
  );
}

// Where the signal changed (a new version: its model, instruction, schema…), as chart markers, so a jump
// in events or cost right after an edit reads as "the signal changed", not "the app changed". Version 1
// is the signal's creation, not a change. Several versions in one bar show as the newest ("v4").
// The charts count by when the turn happened, so a backfill run on old turns can land left of its marker.
function useVersionMarkers(signalId, buckets) {
  const { data: versions } = useVersions(signalId);
  const newestPerBucket = new Map();
  for (const v of versions ?? []) {
    const i = v.number > 1 ? bucketIndex(buckets, v.createdAt) : -1;
    if (i >= 0 && v.number > (newestPerBucket.get(i) ?? 0)) newestPerBucket.set(i, v.number);
  }
  return [...newestPerBucket].sort(([a], [b]) => a - b).map(([i, n]) => ({ at: buckets[i].start, label: `v${n}` }));
}

function LoadError({ error }) {
  return error ? <Alert color="red" title="Couldn't load">{error.message}</Alert> : null;
}

// ---------------------------------------------------------------- Events tab

// Colors by rank: the top clusters (most events in the range) get their own color, the rest share
// "Other clusters", events in no cluster are gray. The strip and the chart use the same function.
function clusterColors(clusters) {
  const top = new Map(clusters.slice(0, CLUSTER_COLORS.length).map((c, i) => [c.id, clusterColor(i)]));
  return (clusterId) => (clusterId == null ? UNCLUSTERED_COLOR : top.get(clusterId) ?? OTHER_CLUSTERS_COLOR);
}

function EventsTab({ tripwire, params, update, now, onRefresh }) {
  const range = rangeFromParams(params, now, DEFAULT_HOURS);
  const severity = params.get('severity');
  const clusterId = params.get('cluster') ? Number(params.get('cluster')) : null;
  const [search, setSearch] = useState('');
  const [q] = useDebouncedValue(search.trim(), SEARCH_PAUSE_MS);
  const page = Math.max(0, Number(params.get('pageNumber')) || 0);

  const clustersQuery = useClusters(tripwire.id, range);
  const clusterData = clustersQuery.data ?? { events: 0, clusteredEvents: 0, clusters: [] };
  const colorOf = clusterColors(clusterData.clusters);

  // Table: one page from the database, with every filter applied there.
  const { data, error, loading } = useEvents(tripwire.id, range, {
    severity, cluster: clusterId, q, offset: page * PAGE_SIZE, limit: PAGE_SIZE,
  });
  const total = data?.total ?? 0;
  const pageRows = data?.events ?? [];

  // Chart: events per bucket and cluster, same severity and search filters. A selected cluster shows alone.
  const minutes = bucketMinutesFor(range.hours);
  const buckets = makeBuckets(range.start, range.end, minutes);
  const counts = useEventCounts(tripwire.id, range, minutes, { severity, q });
  const markers = useVersionMarkers(tripwire.id, buckets);
  const keyOf = (id) => {
    if (id == null) return 'none';
    return clusterData.clusters.slice(0, CLUSTER_COLORS.length).some((c) => c.id === id) ? `c${id}` : 'other';
  };
  const named = clusterData.clusters.slice(0, CLUSTER_COLORS.length)
    .map((c) => ({ name: `c${c.id}`, label: c.name, color: colorOf(c.id) }));
  const series = clusterId != null
    ? [{ name: 'selected', label: clusterData.clusters.find((c) => c.id === clusterId)?.name ?? 'Cluster', color: colorOf(clusterId) }]
    : [...named, { name: 'other', label: 'Other clusters', color: OTHER_CLUSTERS_COLOR },
      { name: 'none', label: 'Not in a cluster', color: UNCLUSTERED_COLOR }];
  const rows = buckets.map((b) => Object.fromEntries([['bucket', b.start], ...series.map((x) => [x.name, 0])]));
  for (const c of counts.data ?? []) {
    const i = bucketIndex(buckets, c.bucket);
    if (i < 0) continue;
    if (clusterId != null) { if (c.clusterId === clusterId) rows[i].selected += c.count; } else rows[i][keyOf(c.clusterId)] += c.count;
  }

  // Table columns: time, severity, the signal's own fields, trace, id.
  const allColumns = [
    { key: 'time', label: 'Timestamp' }, { key: 'severity', label: 'Severity', w: 110 },
    ...tripwire.payloadFields.map((f) => ({ key: `payload.${f.name}`, label: f.name, payload: f.name })),
    { key: 'model', label: 'Model' }, { key: 'trace', label: 'Trace ID' }, { key: 'id', label: 'ID' },
  ];
  const [hidden, setHidden] = useState(['model']); // Model starts hidden: usually the same on every row
  const columns = allColumns.filter((c) => !hidden.includes(c.key));
  const openEventId = params.get('event');
  const openEvent = pageRows.find((e) => String(e.id) === openEventId) ?? null;

  const filterGroups = [
    { key: 'severity', label: 'Severity', options: SEVERITIES },
    // Shown whenever a cluster is selected, even one with no events in this range, so a filter is never invisible.
    ...(clusterData.clusters.length || clusterId != null ? [{
      key: 'cluster', label: 'Cluster',
      options: clusterData.clusters.map((c) => c.name), values: clusterData.clusters.map((c) => String(c.id)),
    }] : []),
  ];
  const filtered = Boolean(severity || clusterId != null || q);

  return (
    <Stack gap="sm">
      <Stack gap={4}>
        <ClusterStrip clusters={clusterData.clusters} colorOf={colorOf} selectedId={clusterId}
          onSelect={(c) => update({ cluster: c.id === clusterId ? null : String(c.id), event: null })} />
        {clusterData.events > 0 && (
          <Text size="xs" c="dimmed">
            {clusterData.clusteredEvents.toLocaleString()} of {plural(clusterData.events, 'event')} in this range {clusterData.clusteredEvents === 1 ? 'is' : 'are'} in a cluster
          </Text>
        )}
      </Stack>
      <LoadError error={error ?? counts.error ?? clustersQuery.error} />

      <Paper withBorder p="md">
        <TimeBarChart data={rows} series={series} minutes={minutes} markers={markers} h={190} />
      </Paper>

      <Toolbar filterGroups={filterGroups} params={params} update={update} columns={allColumns} hidden={hidden}
        setHidden={setHidden} onRefresh={onRefresh} />
      <SearchBox value={search} onChange={(v) => { setSearch(v); if (page) update({ pageNumber: null }); }}
        placeholder="Search events by field values, severity, trace id, evidence…" />

      <Table.ScrollContainer minWidth={900}>
        <Table highlightOnHover verticalSpacing="sm">
          <Table.Thead>
            <Table.Tr>{columns.map((c) => <Table.Th key={c.key} w={c.w}>{c.label}</Table.Th>)}</Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {pageRows.length === 0 && (
              <Table.Tr><Table.Td colSpan={columns.length}>
                <Text ta="center" c="dimmed" py="md">
                  {loading && !data ? 'Loading…'
                    : !filtered ? `No events in the last ${range.absolute ? 'selected range' : shortLabel(range.hours)}`
                      : 'No events match these filters'}
                </Text>
              </Table.Td></Table.Tr>
            )}
            {pageRows.map((e) => (
              <Table.Tr key={e.id} onClick={() => update({ event: String(e.id), pageNumber: String(page) })} style={{ cursor: 'pointer' }}
                bg={String(e.id) === openEventId ? 'var(--mantine-color-dark-5)' : undefined}>
                {columns.map((c) => <Table.Td key={c.key} style={c.payload ? { maxWidth: 460 } : undefined}>{eventCell(c, e, now)}</Table.Td>)}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <Paging total={total} page={page} update={update} />

      <EventDrawer tripwire={tripwire} event={openEvent} now={now} update={update} />
    </Stack>
  );
}

function TraceLink({ traceId, url }) {
  return url ? (
    <Anchor href={url} target="_blank" rel="noreferrer" size="sm" ff="monospace"
      onClick={(ev) => ev.stopPropagation()} style={{ whiteSpace: 'nowrap' }}>{shortId(traceId, 13)} ↗</Anchor>
  ) : <Text size="sm" ff="monospace">{shortId(traceId, 13)}</Text>;
}

// The model a row was judged with: the one its signal version asked for, so it matches the picker and
// stays right after the signal's model changes. OpenAI's exact (often dated) model is in the tooltip.
function ModelCell({ model, exactModel }) {
  const cell = <Text size="sm" ff="monospace" style={{ whiteSpace: 'nowrap' }}>{model}</Text>;
  return exactModel && exactModel !== model
    ? <Tooltip label={`OpenAI ran ${exactModel}`}>{cell}</Tooltip>
    : cell;
}

function eventCell(column, e, now) {
  switch (column.key) {
    case 'time': return <Tooltip label={formatTime(e.time)}><Text size="sm" style={{ whiteSpace: 'nowrap' }}>{formatRelative(e.time, now)}</Text></Tooltip>;
    case 'severity': return <SeverityBadge severity={e.severity} />;
    case 'model': return <ModelCell model={e.model} exactModel={e.exactModel} />;
    case 'trace': return <TraceLink traceId={e.traceId} url={e.laminarUrl} />;
    case 'id': return <Text size="sm" ff="monospace" c="dimmed">{e.id}</Text>;
    default: return <Text size="sm" lineClamp={3}>{String(e.payload[column.payload] ?? '—')}</Text>;
  }
}

// Colored bars, one per cluster with events in the range, sized by its share of the clustered events
// (Laminar's cluster strip). Events in no cluster aren't in the strip; the caption below it counts them.
// Clicking a cluster filters the chart and table to it; clicking it again clears the filter.
function ClusterStrip({ clusters, colorOf, selectedId, onSelect }) {
  if (clusters.length === 0) {
    return <Text size="sm" c="dimmed">No clusters in this time range.</Text>;
  }
  return (
    <Group gap={6} wrap="nowrap" style={{ overflow: 'hidden' }}>
      {clusters.map((c) => (
        <Tooltip key={c.id} label={`${c.name} · ${plural(c.count, 'event')}`} withArrow>
          <UnstyledButton onClick={() => onSelect(c)} aria-pressed={selectedId === c.id}
            style={{
              flex: `${c.count} 1 0`, minWidth: 48, padding: '3px 10px', borderRadius: 'var(--mantine-radius-xl)',
              background: cssColor(colorOf(c.id)), opacity: selectedId != null && selectedId !== c.id ? 0.45 : 1,
              outline: selectedId === c.id ? '2px solid var(--mantine-color-gray-3)' : 'none',
            }}>
            <Text size="sm" c="white" truncate="end">{c.name}</Text>
          </UnstyledButton>
        </Tooltip>
      ))}
    </Group>
  );
}

// ---------------------------------------------------------------- Runs tab

const RUN_STATUSES = ['completed', 'failed', 'pending', 'running'];

function RunsTab({ tripwire, params, update, now, onRefresh }) {
  const range = rangeFromParams(params, now, DEFAULT_HOURS);
  const [search, setSearch] = useState('');
  const [q] = useDebouncedValue(search.trim(), SEARCH_PAUSE_MS);
  const filters = { status: params.get('status'), source: params.get('source'), outcome: params.get('outcome'), q };
  const page = Math.max(0, Number(params.get('pageNumber')) || 0);
  const { data, error, loading } = useRuns(tripwire.id, range, { ...filters, offset: page * PAGE_SIZE, limit: PAGE_SIZE });
  const total = data?.total ?? 0;
  const pageRows = data?.runs ?? [];

  // Chart: finished runs per bucket by outcome, same filters (pending and running runs aren't in it).
  const minutes = bucketMinutesFor(range.hours);
  const buckets = makeBuckets(range.start, range.end, minutes);
  const counts = useRunCounts(tripwire.id, range, minutes, filters);
  const markers = useVersionMarkers(tripwire.id, buckets);
  const series = [
    { name: 'event', label: 'Event', color: RUN_COLORS.event },
    { name: 'noEvent', label: 'No event', color: RUN_COLORS.noEvent },
    { name: 'failed', label: 'Failed', color: RUN_COLORS.failed },
  ];
  const rows = buckets.map((b) => ({ bucket: b.start, event: 0, noEvent: 0, failed: 0 }));
  for (const c of counts.data ?? []) {
    const i = bucketIndex(buckets, c.bucket);
    if (i >= 0) for (const k of ['event', 'noEvent', 'failed']) rows[i][k] += c[k];
  }

  const allColumns = [
    { key: 'status', label: 'Status' }, { key: 'source', label: 'Source' }, { key: 'event', label: 'Events' },
    { key: 'model', label: 'Model' }, { key: 'cost', label: 'Cost' }, { key: 'time', label: 'Updated at' }, { key: 'runId', label: 'Run ID' },
  ];
  const [hidden, setHidden] = useState([]);
  const columns = allColumns.filter((c) => !hidden.includes(c.key));
  const filterGroups = [
    { key: 'status', label: 'Status', options: RUN_STATUSES },
    { key: 'source', label: 'Source', options: ['trigger', 'backfill'] },
    { key: 'outcome', label: 'Event', options: ['event', 'no event'], values: ['event', 'none'] },
  ];
  const filtered = Boolean(filters.status || filters.source || filters.outcome || q);

  return (
    <Stack gap="sm">
      <LoadError error={error ?? counts.error} />
      <Toolbar filterGroups={filterGroups} params={params} update={update} columns={allColumns} hidden={hidden}
        setHidden={setHidden} onRefresh={onRefresh} />
      <SearchBox value={search} onChange={(v) => { setSearch(v); if (page) update({ pageNumber: null }); }}
        placeholder="Search by status, run id, trace id, error…" />
      <Paper withBorder p="md">
        <TimeBarChart data={rows} series={series} minutes={minutes} markers={markers} h={170} />
        <Text size="sm" c="dimmed" mt="xs">Total: {total.toLocaleString()}</Text>
      </Paper>

      <Table.ScrollContainer minWidth={900}>
        <Table highlightOnHover verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>{columns.map((c) => <Table.Th key={c.key}>{c.label}</Table.Th>)}</Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {pageRows.length === 0 && (
              <Table.Tr><Table.Td colSpan={columns.length}>
                <Text ta="center" c="dimmed" py="md">
                  {loading && !data ? 'Loading…' : !filtered ? 'No runs in this time range' : 'No runs match these filters'}
                </Text>
              </Table.Td></Table.Tr>
            )}
            {pageRows.map((r) => <Table.Tr key={r.id}>{columns.map((c) => <Table.Td key={c.key}>{runCell(c, r)}</Table.Td>)}</Table.Tr>)}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <Paging total={total} page={page} update={update} />
    </Stack>
  );
}

function runCell(column, r) {
  switch (column.key) {
    case 'status':
      if (r.status === 'failed') return <Tooltip label={r.error ?? 'Failed'} multiline w={320}><Text size="sm" c="red.5">✕ Failed</Text></Tooltip>;
      if (r.status === 'completed') return <Text size="sm" c="dimmed">✓ Completed</Text>;
      return <Text size="sm" c="dimmed">⋯ {r.status === 'running' ? 'Running' : 'Pending'}</Text>;
    case 'source': return <Text size="sm">{r.source === 'backfill' ? 'Backfill' : 'Trigger'}</Text>;
    case 'event': return r.events
      ? <Text size="sm">{plural(r.events, 'event')}</Text>
      : r.laminarUrl
        ? <Anchor size="sm" c="dimmed" href={r.laminarUrl} target="_blank" rel="noreferrer">No event ↗</Anchor>
        : <Text size="sm" c="dimmed">No event</Text>;
    case 'model': return <ModelCell model={r.model} exactModel={r.exactModel} />;
    case 'cost': return <Text size="sm" ff="monospace">{r.cost == null ? '—' : formatCost(r.cost)}</Text>;
    case 'time': return <Text size="sm" style={{ whiteSpace: 'nowrap' }}>{formatTime(r.time)}</Text>;
    case 'runId': return <Text size="sm" ff="monospace" c="dimmed">{r.id}</Text>;
    default: return null;
  }
}

// ---------------------------------------------------------------- Settings tab
// Laminar's section menu (General / Versions / Alerts / Backfill). General is the shared form in edit
// mode, saving through the API; Versions is the signal's version history; Alerts and Backfill stay
// hidden until they have endpoints.

const SECTIONS = [
  { id: 'general', label: 'General', shown: true },
  { id: 'versions', label: 'Versions', shown: FEATURES.versionsTab },
  { id: 'alerts', label: 'Alerts', shown: FEATURES.alertsTab },
  { id: 'backfill', label: 'Backfill', shown: FEATURES.backfill },
].filter((x) => x.shown);

function SettingsTab({ tripwire, params, update, onSaved }) {
  const section = SECTIONS.find((x) => x.id === params.get('section')) ?? SECTIONS[0];
  return (
    <Group align="flex-start" gap="xl" wrap="nowrap">
      <Stack gap={2} w={180} style={{ flexShrink: 0 }}>
        {SECTIONS.map((x) => (
          <UnstyledButton key={x.id} onClick={() => update({ section: x.id === 'general' ? null : x.id })} px="sm" py={6}
            style={{ borderRadius: 'var(--mantine-radius-md)', background: x.id === section.id ? 'var(--mantine-color-dark-5)' : undefined }}>
            <Text size="sm" fw={x.id === section.id ? 600 : 400}>{x.label}</Text>
          </UnstyledButton>
        ))}
      </Stack>
      <Stack gap="xs" style={{ flex: 1, minWidth: 0 }}>
        <Title order={3}>{section.label}</Title>
        {section.id === 'general' && <TripwireForm mode="edit" initialValues={tripwire} onTest={testRun}
          onSubmit={(values) => editSignal(tripwire.id, values).then(onSaved)} />}
        {section.id === 'versions' && <SignalVersions signalId={tripwire.id} />}
        {!['general', 'versions'].includes(section.id) && <Text c="dimmed">Placeholder</Text>}
      </Stack>
    </Group>
  );
}

// ---------------------------------------------------------------- shared bits of this page

// Add filter · Columns · Refresh, plus the active filters as removable chips.
function Toolbar({ filterGroups, params, update, columns, hidden, setHidden, onRefresh }) {
  const active = filterGroups.filter((g) => params.get(g.key));
  return (
    <Group gap="xs">
      <Menu position="bottom-start" withinPortal>
        <Menu.Target><Button variant="default" size="xs">+ Add filter</Button></Menu.Target>
        <Menu.Dropdown>
          {filterGroups.map((g) => (
            <div key={g.key}>
              <Menu.Label>{g.label}</Menu.Label>
              {g.options.map((o, i) => (
                <Menu.Item key={o} onClick={() => update({ [g.key]: g.values ? g.values[i] : o })}>{o}</Menu.Item>
              ))}
            </div>
          ))}
        </Menu.Dropdown>
      </Menu>
      <Menu position="bottom-start" closeOnItemClick={false} withinPortal>
        <Menu.Target><Button variant="default" size="xs">Columns</Button></Menu.Target>
        <Menu.Dropdown>
          {columns.map((c) => (
            <Menu.Item key={c.key}>
              <Checkbox size="xs" label={c.label} checked={!hidden.includes(c.key)}
                onChange={() => setHidden(hidden.includes(c.key) ? hidden.filter((k) => k !== c.key) : [...hidden, c.key])} />
            </Menu.Item>
          ))}
        </Menu.Dropdown>
      </Menu>
      <Button variant="default" size="xs" onClick={onRefresh}>↻ Refresh</Button>
      {active.map((g) => {
        const value = params.get(g.key);
        const label = (g.values ? g.options[g.values.indexOf(value)] : value) ?? value;
        return (
          <Badge key={g.key} variant="light" color="gray" size="lg" tt="none"
            rightSection={<CloseButton size="xs" aria-label={`Remove ${g.label} filter`} onClick={() => update({ [g.key]: null })} />}>
            {g.label}: {label}
          </Badge>
        );
      })}
    </Group>
  );
}

function SearchBox({ value, onChange, placeholder }) {
  return (
    <TextInput id="detail-search" value={value} onChange={(e) => onChange(e.currentTarget.value)} placeholder={placeholder}
      leftSection={<SearchIcon />} rightSection={<Kbd size="xs">⌘K</Kbd>} rightSectionWidth={44} />
  );
}

function SearchIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" />
    </svg>
  );
}

function Paging({ total, page, update }) {
  const pages = Math.ceil(total / PAGE_SIZE);
  if (pages <= 1) return null;
  return (
    <Group justify="space-between">
      <Text size="sm" c="dimmed">{page * PAGE_SIZE + 1}–{Math.min(total, (page + 1) * PAGE_SIZE)} of {total}</Text>
      <Pagination size="sm" total={pages} value={page + 1} onChange={(p) => update({ pageNumber: String(p - 1) })} />
    </Group>
  );
}

// Side panel for one event: its fields, evidence, ids, and a link to the trace in Laminar.
function EventDrawer({ tripwire, event, now, update }) {
  return (
    <Drawer opened={Boolean(event)} onClose={() => update({ event: null, pageNumber: undefined })} position="right" size="lg"
      title={<Group gap="xs"><Text fw={600}>Event</Text>{event && <SeverityBadge severity={event.severity} />}</Group>}>
      {event && (
        <Stack gap="md">
          <Text size="sm" c="dimmed">{formatTime(event.time)} · {formatRelative(event.time, now)}</Text>

          {tripwire.payloadFields.map((f) => (
            <Box key={f.name}>
              <Label>{f.name}</Label>
              <Text size="sm">{String(event.payload[f.name] ?? '—')}</Text>
            </Box>
          ))}

          <Box>
            <Label>Trace</Label>
            <TraceSection eventId={event.id} laminarUrl={event.laminarUrl} />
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

          {event.laminarUrl && (
            <Group>
              <Anchor size="xs" c="dimmed" href={event.laminarUrl} target="_blank" rel="noreferrer">Open trace in Laminar ↗</Anchor>
            </Group>
          )}
        </Stack>
      )}
    </Drawer>
  );
}

function Label({ children }) {
  return <Text size="xs" c="dimmed" tt="uppercase" fw={600} mb={2} style={{ letterSpacing: '0.04em' }}>{children}</Text>;
}

// ------------------------------------------------------------------ the event's trace, in the panel
// Read live from Laminar when the panel opens (GET /api/events/{id}/trace). Transcript shows the turn
// as a chat; Steps shows every span with timing. Spans the judge cited carry a red flag.

const ICON = { size: 18, stroke: 1.6 };
const SPAN_COLOR = { Trace: 'gray', LLM: 'violet', Tool: 'cyan', Step: 'gray' };
const SPAN_BAR = { Trace: 'dark.3', LLM: 'violet.7', Tool: 'cyan.7', Step: 'dark.3' };
const TRACE_VIEWS = [{ value: 'transcript', label: 'Transcript' }, { value: 'steps', label: 'Steps' }];
const seconds = (n) => `${n.toFixed(1)} s`;

const Flag = () => <IconFlag {...ICON} color={cssColor('red.5')} style={{ flexShrink: 0 }} aria-label="Evidence" />;
const Failed = () => <IconAlertCircle {...ICON} color={cssColor('red.5')} style={{ flexShrink: 0 }} aria-label="Error" />;

function TraceSection({ eventId, laminarUrl }) {
  const { data: trace, error, loading, reload } = useEventTrace(eventId);
  const [view, setView] = useState('transcript');

  if (loading) {
    return (
      <Stack gap={6}>
        {[0, 1, 2, 3].map((i) => <Skeleton key={i} h={26} />)}
        <Text size="xs" c="dimmed">Loading the trace from Laminar…</Text>
      </Stack>
    );
  }
  if (error) {
    return (
      <Alert color="yellow" variant="light" icon={<IconAlertTriangle {...ICON} />} title="Couldn't load this trace">
        <Text size="sm" mb="sm">{error.message} The event details above are still correct.</Text>
        <Group gap="sm">
          <Button size="xs" variant="light" leftSection={<IconRefresh {...ICON} />} onClick={reload}>Try again</Button>
          {laminarUrl && <Anchor size="xs" href={laminarUrl} target="_blank" rel="noreferrer">Open in Laminar ↗</Anchor>}
        </Group>
      </Alert>
    );
  }
  return (
    <Stack gap="xs">
      <SegmentedControl size="xs" w={220} value={view} onChange={setView} data={TRACE_VIEWS} />
      <TraceSummary totals={trace.totals} spans={trace.spans.length} />
      {view === 'transcript' ? <TranscriptView chat={trace.chat} /> : <StepsView spans={trace.spans} total={trace.totals.seconds} />}
    </Stack>
  );
}

function TraceSummary({ totals, spans }) {
  const parts = [plural(spans, 'step'), seconds(totals.seconds)];
  if (totals.tokens) parts.push(`${totals.tokens.toLocaleString()} tokens`);
  if (totals.cost != null) parts.push(formatCost(totals.cost));
  return (
    <Group justify="space-between">
      <Text size="xs" c="dimmed">{parts.join(' · ')}</Text>
      <Group gap="sm">
        {totals.errors > 0 && <Group gap={4}><Failed /><Text size="xs" c="red.4">{plural(totals.errors, 'error')}</Text></Group>}
        <Group gap={4}><Flag /><Text size="xs" c="dimmed">Evidence</Text></Group>
      </Group>
    </Group>
  );
}

// ---- Transcript: the turn as a chat, earlier turns one click away

function TranscriptView({ chat }) {
  const [showEarlier, setShowEarlier] = useState(false);
  const earlier = chat.earlier.length;
  return (
    <Paper withBorder p="sm">
      <Stack gap="sm">
        <Group gap="lg">
          {chat.system && <Folder label="System prompt"><Code block style={{ whiteSpace: 'pre-wrap' }}>{chat.system}</Code></Folder>}
          {earlier > 0 && (
            <UnstyledButton onClick={() => setShowEarlier((v) => !v)}>
              <Group gap={4}>
                {showEarlier ? <IconChevronDown {...ICON} /> : <IconChevronRight {...ICON} />}
                <Text size="xs" c="dimmed">{showEarlier ? 'Hide' : 'Show'} {plural(earlier, 'earlier trace')}</Text>
              </Group>
            </UnstyledButton>
          )}
        </Group>
        {showEarlier && (
          <Stack gap={6}>
            {chat.earlier.map((turn, i) => (
              <Stack key={i} gap={6}>
                <Bubble user muted>{turn.user}</Bubble>
                <Bubble muted>{turn.assistant}</Bubble>
              </Stack>
            ))}
            <Divider label={<Text size="xs" c="teal.4">This trace · judged by the signal</Text>} labelPosition="center" />
          </Stack>
        )}
        <Bubble user flagged={chat.userFlagged}>{chat.user}</Bubble>
        {chat.items.map((item) => (item.kind === 'tool'
          ? <ToolCard key={item.id} tool={item} />
          : <Bubble key={item.id} flagged={item.flagged}>{item.text}</Bubble>))}
      </Stack>
    </Paper>
  );
}

function Folder({ label, children, open: startOpen = false }) {
  const [open, setOpen] = useState(startOpen);
  return (
    <Box>
      <UnstyledButton onClick={() => setOpen((o) => !o)}>
        <Group gap={4}>
          {open ? <IconChevronDown {...ICON} /> : <IconChevronRight {...ICON} />}
          <Text size="xs" c="dimmed">{label}</Text>
        </Group>
      </UnstyledButton>
      <Collapse in={open}><Box mt={4}>{children}</Box></Collapse>
    </Box>
  );
}

// A small Markdown reader for chat text: paragraphs, headings, lists, code blocks, and **bold**, *italic*,
// `code` and [links](https://...). It builds React elements, so text from a trace is never run as HTML.
const MD_INLINE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\([^)\s]+\)|\*[^*\s][^*\n]*\*)/g;
const MD_BULLET = /^\s*[-*•]\s+/;
const MD_NUMBER = /^\s*\d+[.)]\s+/;
const MD_BLOCK_START = /^(#{1,6}\s|\s*```|\s*[-*•]\s|\s*\d+[.)]\s)/;

function mdInline(text) {
  return text.split(MD_INLINE).map((part, i) => {
    if (i % 2 === 0) return part;
    if (part.startsWith('**')) return <strong key={i}>{mdInline(part.slice(2, -2))}</strong>;
    if (part.startsWith('`')) return <Code key={i}>{part.slice(1, -1)}</Code>;
    if (part.startsWith('[')) {
      const [, label, url] = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      return /^https?:\/\//.test(url)
        ? <Anchor key={i} href={url} target="_blank" rel="noreferrer" inherit>{label}</Anchor>
        : label;
    }
    return <em key={i}>{mdInline(part.slice(1, -1))}</em>;
  });
}

function Markdown({ text }) {
  const lines = String(text ?? '').split('\n');
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const key = blocks.length;
    if (!line.trim()) { i += 1; continue; }
    if (line.trim().startsWith('```')) {
      const code = [];
      for (i += 1; i < lines.length && !lines[i].trim().startsWith('```'); i += 1) code.push(lines[i]);
      i += 1;
      blocks.push(<Code key={key} block style={{ whiteSpace: 'pre-wrap' }}>{code.join('\n')}</Code>);
      continue;
    }
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    if (heading) {
      blocks.push(<Text key={key} size="sm" fw={700}>{mdInline(heading[1])}</Text>);
      i += 1;
      continue;
    }
    if (MD_BULLET.test(line) || MD_NUMBER.test(line)) {
      const ordered = MD_NUMBER.test(line);
      const marker = ordered ? MD_NUMBER : MD_BULLET;
      const items = [];
      for (; i < lines.length && marker.test(lines[i]); i += 1) items.push(lines[i].replace(marker, ''));
      blocks.push(
        <List key={key} size="sm" type={ordered ? 'ordered' : 'unordered'} spacing={2}>
          {items.map((item, j) => <List.Item key={j}>{mdInline(item)}</List.Item>)}
        </List>,
      );
      continue;
    }
    const para = [line];
    for (i += 1; i < lines.length && lines[i].trim() && !MD_BLOCK_START.test(lines[i]); i += 1) para.push(lines[i]);
    blocks.push(
      <Text key={key} size="sm" style={{ wordBreak: 'break-word' }}>
        {para.map((p, j) => <span key={j}>{j > 0 && <br />}{mdInline(p)}</span>)}
      </Text>,
    );
  }
  return <Stack gap={6}>{blocks}</Stack>;
}

function Bubble({ user = false, flagged = false, muted = false, children }) {
  return (
    <Group justify={user ? 'flex-end' : 'flex-start'} align="flex-start" gap={6} wrap="nowrap">
      {!user && <IconRobot {...ICON} color={cssColor('dark.2')} style={{ flexShrink: 0, marginTop: 6 }} />}
      <Box px="sm" py={8} maw="80%" bg={user ? 'teal.9' : 'dark.5'}
        style={{ borderRadius: 'var(--mantine-radius-lg)', opacity: muted ? 0.6 : 1,
          border: `1px solid ${flagged ? cssColor('red.6') : 'transparent'}` }}>
        <Markdown text={children} />
        {flagged && <Group gap={4} mt={4}><Flag /><Text size="xs" c="red.4">Evidence</Text></Group>}
      </Box>
      {user && <IconUser {...ICON} color={cssColor('dark.2')} style={{ flexShrink: 0, marginTop: 6 }} />}
    </Group>
  );
}

function ToolCard({ tool }) {
  const [open, setOpen] = useState(false);
  return (
    <Box ml="lg" pl="sm" style={{ borderLeft: `2px solid ${cssColor(tool.failed ? 'red.7' : 'cyan.8')}` }}>
      <UnstyledButton onClick={() => setOpen((o) => !o)}>
        <Group gap={6} wrap="nowrap">
          {open ? <IconChevronDown {...ICON} /> : <IconChevronRight {...ICON} />}
          <IconTool {...ICON} color={cssColor('cyan.5')} />
          <Text size="xs" ff="monospace" c={tool.failed ? 'red.4' : undefined}>{tool.name}</Text>
          {tool.failed && <Failed />}
          {tool.flagged && <Flag />}
          <Text size="xs" c="dimmed">{seconds(tool.seconds)}</Text>
        </Group>
      </UnstyledButton>
      <Collapse in={open}>
        <Stack gap={4} mt={6}>
          <Code block style={{ whiteSpace: 'pre-wrap' }}>{tool.args || '(no arguments)'}</Code>
          {tool.failed
            ? <Code block c="red.4" style={{ whiteSpace: 'pre-wrap' }}>{tool.error || 'The call failed.'}</Code>
            : <Code block style={{ whiteSpace: 'pre-wrap' }}>→ {tool.result ?? '(no result)'}</Code>}
        </Stack>
      </Collapse>
    </Box>
  );
}

// ---- Steps: every span with timing, then the selected span's details

function StepsView({ spans, total }) {
  const [selected, setSelected] = useState(() => Math.max(spans.findIndex((s) => s.evidence), 0));
  return (
    <Stack gap="sm">
      <Paper withBorder style={{ overflow: 'hidden' }}>
        {spans.map((s, i) => <SpanRow key={s.id} span={s} total={total} selected={i === selected} onClick={() => setSelected(i)} />)}
      </Paper>
      <SpanDetail span={spans[selected]} />
    </Stack>
  );
}

function SpanRow({ span, total, selected, onClick }) {
  const failed = span.status === 'error';
  const left = total ? (span.start / total) * 100 : 0;
  const width = total ? Math.max(((span.end - span.start) / total) * 100, 2) : 100;
  return (
    <UnstyledButton onClick={onClick} px="sm" py={6} w="100%"
      style={{ background: selected ? 'var(--mantine-color-teal-light)' : failed ? 'var(--mantine-color-red-light)' : undefined,
        display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 7.5rem 6rem', gap: 'var(--mantine-spacing-sm)',
        alignItems: 'center', borderTop: `1px solid ${cssColor('dark.4')}` }}>
      <Group gap={6} wrap="nowrap" pl={span.depth * 16} style={{ minWidth: 0 }}>
        <Badge size="xs" variant="light" color={SPAN_COLOR[span.type]}>{span.type}</Badge>
        <Text size="xs" ff="monospace" truncate c={failed ? 'red.4' : undefined}>{span.model || span.name}</Text>
        {failed && <Failed />}
        {span.evidence && <Flag />}
      </Group>
      <Box h={6} bg="dark.5" style={{ position: 'relative', borderRadius: 'var(--mantine-radius-xs)' }}>
        <Box h={6} bg={failed ? 'red.7' : SPAN_BAR[span.type]}
          style={{ position: 'absolute', left: `${left}%`, width: `${width}%`, borderRadius: 'var(--mantine-radius-xs)' }} />
      </Box>
      <Text size="xs" c="dimmed" ta="right">{seconds(span.end - span.start)}{span.cost != null ? ` · ${formatCost(span.cost)}` : ''}</Text>
    </UnstyledButton>
  );
}

// A tool result longer than this shows as a short preview in a step's input, with "Show all".
const LONG_TOOL_RESULT = 300;
const TOOL_PREVIEW = 100;

// One message in a step's input or output: "role: text", then each tool call it makes, folded to its name.
function MessagePart({ part }) {
  return (
    <>
      {part.role ? `${part.role}: ` : ''}
      <PartText part={part} />
      {part.calls.map((call, i) => (
        <span key={i}>{(part.text || i > 0) && '\n'}<ToolCallLine call={call} /></span>
      ))}
    </>
  );
}

// A message's text; a long tool result shows a short preview with "Show all".
function PartText({ part }) {
  const [open, setOpen] = useState(false);
  if (part.role !== 'tool' || part.text.length <= LONG_TOOL_RESULT) return part.text;
  return (
    <>
      {open ? part.text : `${part.text.slice(0, TOOL_PREVIEW)}…`}
      {'\n'}
      <Anchor component="button" type="button" size="xs" onClick={() => setOpen((o) => !o)}>
        {open ? 'Show less' : `Show all (${part.text.length.toLocaleString()} characters)`}
      </Anchor>
    </>
  );
}

// A tool call, folded to its name until clicked.
function ToolCallLine({ call }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <UnstyledButton onClick={() => setOpen((o) => !o)}
        style={{ font: 'inherit', color: 'inherit', display: 'inline-flex', alignItems: 'center', gap: 4, verticalAlign: 'bottom' }}>
        {open ? <IconChevronDown {...ICON} /> : <IconChevronRight {...ICON} />}
        <IconTool {...ICON} color={cssColor('cyan.5')} />
        {open ? call.name : `${call.name}(…)`}
      </UnstyledButton>
      {open && `(${call.args})`}
    </>
  );
}

function MessageParts({ parts, empty }) {
  if (!parts?.length) return empty;
  return parts.map((part, i) => <span key={i}>{i > 0 && '\n\n'}<MessagePart part={part} /></span>);
}

function SpanDetail({ span }) {
  const failed = span.status === 'error';
  const facts = [
    ['Duration', seconds(span.end - span.start)],
    span.model && ['Model', span.model],
    span.tokens && ['Tokens', span.tokens.toLocaleString()],
    span.cost != null && ['Cost', formatCost(span.cost)],
    ['Status', span.status],
  ].filter(Boolean);
  return (
    <Paper withBorder p="sm">
      <Group gap="xs" mb="xs">
        <Badge size="sm" variant="light" color={SPAN_COLOR[span.type]}>{span.type}</Badge>
        <Text size="sm" fw={600} ff="monospace">{span.name}</Text>
        {failed && <Badge size="sm" variant="light" color="red">error</Badge>}
        {span.evidence && <Badge size="sm" variant="light" color="red">evidence</Badge>}
      </Group>
      <Group gap="lg" mb="sm">
        {facts.map(([k, v]) => (
          <Box key={k}>
            <Text size="xs" c="dimmed">{k}</Text>
            <Text size="sm" c={k === 'Status' && failed ? 'red.4' : undefined}>{v}</Text>
          </Box>
        ))}
      </Group>
      {failed && span.error && (
        <Alert color="red" variant="light" p="xs" mb="sm" icon={<Failed />}>
          <Text size="xs" ff="monospace">{span.error}</Text>
        </Alert>
      )}
      <Label>Input</Label>
      {span.system && (
        <Box mb="xs">
          <Folder label={`System prompt · ${plural(span.system.trim().split(/\s+/).length, 'word')}`}>
            <Code block style={{ whiteSpace: 'pre-wrap' }}>{span.system}</Code>
          </Folder>
        </Box>
      )}
      {span.earlier && (
        <Box mb="xs">
          <Folder label={plural(span.earlierCount, 'earlier message')}>
            <Code block style={{ whiteSpace: 'pre-wrap' }}>{span.earlier}</Code>
          </Folder>
        </Box>
      )}
      <Code block mb="sm" style={{ whiteSpace: 'pre-wrap' }}>
        <MessageParts parts={span.input} empty="(empty)" />
      </Code>
      <Label>Output</Label>
      <Code block style={{ whiteSpace: 'pre-wrap' }}>
        <MessageParts parts={span.output} empty={failed ? '(no output: the call failed)' : '(empty)'} />
      </Code>
    </Paper>
  );
}
