import { useState } from 'react';
import { useDebouncedValue } from '@mantine/hooks';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import {
  Alert, Anchor, Badge, Box, Button, CloseButton, Drawer, Group, Menu, Pagination, SegmentedControl, Stack, Table, Text,
  TextInput, Tooltip,
} from '@mantine/core';
import { IconAlertCircle, IconAlertTriangle, IconSearch } from '@tabler/icons-react';
import { useConversationSpans, useConversations, useEvent, useTrace, useTraceCounts, useTraceSpans, useTraces } from '../api';
import PageHeader from '../components/PageHeader';
import TimeRangePicker from '../components/TimeRangePicker';
import EventPanel from '../components/EventPanel';
import { TraceCountChart } from '../components/Charts';
import TraceView, { ConversationView } from '../components/TraceView';
import { formatCost, formatTime, formatRelative, plural, shortId } from '../components/format';
import { projectSetupUrl, tripwireUrl } from '../components/links';
import { rangeFromParams, shortLabel } from '../components/timeRange';
import { SEVERITY_COLOR, cssColor } from '../theme';

// Every trace the poller stored, so people rarely need Laminar's trace pages (SPEC.md, Traces).
// Kept simple on purpose: one Filter button; the ID columns are narrow so the text keeps the room.
// The list and its previews come from Tripwire's database; opening a trace reads it live from Laminar.
// Code says "conversation" where the UI says "session" (the glossary's word for one whole chat).
// Address: /traces?view=sessions&conversation=&trace=&event=&session=&user=&signals=&pastHours=&pageNumber=
// With `trace` open, `event` or `conversation` opens a second panel on top of the trace panel.

const PAGE_SIZE = 25;
const DEFAULT_HOURS = 168; // the past 7 days, like the API's default
const SEARCH_PAUSE_MS = 300; // search runs after a short pause in typing, not on every keystroke
const SIGNAL_BADGES = 2; // badges shown in a row before "+N more"
const CONVO_ID_CHARS = 13; // "convo-0af29b3…", as Raindrop abbreviates it
const USER_ID_CHARS = 18; // fits the User column ("visitor-s0001" whole)
const ICON = { size: 18, stroke: 1.6 };

// An error shows as a red mark next to the time (no Status column).
const COLUMNS = [
  { key: 'time', label: 'Time', w: 170 },
  { key: 'input', label: 'Input' },
  { key: 'output', label: 'Output' },
  { key: 'events', label: 'Events', w: 150 },
  // Narrow, so Input and Output keep the room: long values are clipped (full value on hover).
  { key: 'name', label: 'Name', w: 150 },
  { key: 'user', label: 'User', w: 160 },
  { key: 'session', label: 'Session', w: 170 },
];

// The Filter button's choice: traces where a signal fired, or none did. User and conversation are set by
// clicking one in a row or the panel. Errors show as a red mark, so there's no status filter.
const FILTERS = [
  { key: 'signals', label: 'Signals', options: [{ value: 'fired', label: 'A signal fired' }, { value: 'none', label: 'No signal fired' }] },
];
const CHIPS = [
  ...FILTERS,
  { key: 'user', label: 'User' },
  { key: 'session', label: 'Session' },
];
const CONVERSATION_CHIPS = CHIPS.filter((c) => c.key !== 'session');
const VIEWS = [{ value: 'traces', label: 'All traces' }, { value: 'sessions', label: 'By session' }];

// "Now" in the pages' time format (UTC, no zone). Read once, and again when Refresh is clicked.
const currentTime = () => new Date().toISOString().slice(0, 19);

export default function Traces() {
  const [params, setParams] = useSearchParams();
  const [now, setNow] = useState(currentTime);
  const [search, setSearch] = useState('');
  const [q] = useDebouncedValue(search.trim(), SEARCH_PAUSE_MS);
  const range = rangeFromParams(params, now, DEFAULT_HOURS);
  const page = Math.max(0, Number(params.get('pageNumber')) || 0);

  // Change some params, keep the rest. Changing anything but the page (or the open trace) resets paging.
  const update = (changes) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) (v === null || v === undefined || v === '' ? next.delete(k) : next.set(k, v));
    if (!('pageNumber' in changes) && !('trace' in changes) && !('conversation' in changes)) next.delete('pageNumber');
    setParams(next);
  };

  // All traces, or grouped by conversation (?view=conversations). Each list loads only its own data.
  const view = params.get('view') === 'sessions' ? 'conversations' : 'traces';
  const listProps = { params, update, range, now, q, page };

  return (
    <Stack gap="md">
      <PageHeader title="Traces" description="Every message your agent answered. Open one to read the whole trace." />

      <Group gap="sm">
        <SegmentedControl value={view === 'conversations' ? 'sessions' : view} data={VIEWS}
          onChange={(v) => update({ view: v === 'traces' ? null : v, trace: null, session: null, conversation: null })} />
        <TimeRangePicker defaultHours={DEFAULT_HOURS} now={now} />
        <TextInput flex={1} miw={240} value={search}
          placeholder={view === 'traces' ? 'Search messages, replies, users, IDs…' : 'Search sessions…'}
          leftSection={<IconSearch size={14} stroke={ICON.stroke} />}
          onChange={(e) => { setSearch(e.currentTarget.value); if (page) update({ pageNumber: null }); }} />
        <Button variant="default" size="sm" onClick={() => setNow(currentTime())}>↻ Refresh</Button>
      </Group>

      <Toolbar params={params} update={update} chips={view === 'traces' ? CHIPS : CONVERSATION_CHIPS} />
      {view === 'traces' ? <TraceList {...listProps} /> : <ConversationList {...listProps} />}
    </Stack>
  );
}

// ---------------------------------------------------------------- all traces

function TraceList({ params, update, range, now, q, page }) {
  const filters = {
    signals: params.get('signals'), user_id: params.get('user'),
    session_id: params.get('session'), q, offset: page * PAGE_SIZE, limit: PAGE_SIZE,
  };
  const { data, error, loading } = useTraces(range, filters);
  const rows = data?.traces ?? [];
  const filtered = Boolean(filters.signals || filters.user_id || filters.session_id || q);

  // The open trace: its row from this page when it's here, else loaded on its own (e.g. from a link).
  const openId = params.get('trace');
  const openRow = rows.find((t) => String(t.id) === openId) ?? null;
  const loaded = useTrace(openId && !openRow ? openId : null);
  const open = openRow ?? loaded.data;

  // The trace panel opens one more panel on top of itself: one of its events ("Events on this trace")
  // or its whole session ("whole session"). Escape and clicks outside close the top panel first.
  const eventId = openId ? params.get('event') : null;
  const event = useEvent(eventId);
  const sessionOnTop = openId ? params.get('conversation') : null;
  const onTop = { zIndex: 300 };
  // While a panel is on top, the trace panel leaves scroll locking to it: only the newest lock lets its
  // panel scroll, and when both open at once (e.g. browser Back) the trace panel's could win.
  const backHere = useBackHere();
  const traceSizing = eventId || sessionOnTop ? { closeOnEscape: false, trapFocus: false, lockScroll: false } : {};

  const showConversation = (sessionId) => update({ session: sessionId, trace: null });
  const closeTrace = () => update({ trace: null, event: null, conversation: null });

  return (
    <>
      {error && <Alert color="red" title="Couldn't load traces">{error.message}</Alert>}
      {data?.llmCallOnTop > 0 && <MissingObserveNotice count={data.llmCallOnTop} total={data.total} />}
      <TraceChart range={range} filters={filters} />
      {/* Wide enough that Input and Output keep ~250px each; narrower windows scroll sideways. */}
      <Table.ScrollContainer minWidth={1300}>
        <Table highlightOnHover verticalSpacing="sm" layout="fixed">
          <Table.Thead>
            <Table.Tr>{COLUMNS.map((c) => <Table.Th key={c.key} w={c.w}>{c.label}</Table.Th>)}</Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.length === 0 && (
              <EmptyRow columns={COLUMNS.length} loading={loading && !data} filtered={filtered} range={range} what="traces" />
            )}
            {rows.map((t) => (
              <Table.Tr key={t.id} onClick={() => update({ trace: String(t.id), event: null, conversation: null })} style={{ cursor: 'pointer' }}
                bg={String(t.id) === openId ? 'var(--mantine-color-dark-5)' : undefined}>
                {COLUMNS.map((c) => (
                  <Table.Td key={c.key}>
                    <Cell column={c.key} trace={t} now={now} onConversation={showConversation}
                      onUser={(userId) => update({ user: userId, trace: null })} />
                  </Table.Td>
                ))}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <Paging total={data?.total ?? 0} page={page} update={update} />

      <TraceDrawer opened={Boolean(openId)} trace={open} error={loaded.error} now={now}
        onClose={closeTrace} onConversation={(sessionId) => update({ conversation: sessionId, event: null })}
        onEvent={(id) => update({ event: String(id), conversation: null })} {...traceSizing} />
      {openId && (
        <EventPanel opened={Boolean(eventId)} event={event.data} error={event.error} fields={event.data?.fields ?? []}
          now={now} signalName={event.data?.signalName}
          signalUrl={event.data && tripwireUrl(event.data.tripwireId, { eventId: event.data.id, range })}
          linkState={backHere} onClose={() => update({ event: null })} {...onTop} />
      )}
      {sessionOnTop && (
        <LookedUpConversation sessionId={sessionOnTop} range={range} now={now} {...onTop}
          onClose={() => update({ conversation: null })}
          onShowTraces={(sessionId) => update({ trace: null, event: null, conversation: null, session: sessionId })} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- grouped by conversation
// One row per conversation (session ID) with traces in the range. Clicking one opens the whole conversation.

const CONVERSATION_COLUMNS = [
  { key: 'last', label: 'Last activity', w: 150 },
  { key: 'session', label: 'Session', w: 170 },
  { key: 'user', label: 'User', w: 160 },
  { key: 'turns', label: 'Traces', w: 80 },
  { key: 'first', label: 'First message' },
  { key: 'signals', label: 'Signals', w: 220 },
];

function ConversationList({ params, update, range, now, q, page }) {
  const filters = { signals: params.get('signals'), user_id: params.get('user'), q, offset: page * PAGE_SIZE, limit: PAGE_SIZE };
  const { data, error, loading } = useConversations(range, filters);
  const rows = data?.conversations ?? [];
  const filtered = Boolean(filters.signals || filters.user_id || q);
  const openId = params.get('conversation');
  const openRow = rows.find((c) => c.sessionId === openId) ?? null;
  const showTraces = (sessionId) => update({ view: null, conversation: null, session: sessionId });

  return (
    <>
      {error && <Alert color="red" title="Couldn't load sessions">{error.message}</Alert>}
      <Table.ScrollContainer minWidth={1080}>
        <Table highlightOnHover verticalSpacing="sm" layout="fixed">
          <Table.Thead>
            <Table.Tr>{CONVERSATION_COLUMNS.map((c) => <Table.Th key={c.key} w={c.w}>{c.label}</Table.Th>)}</Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.length === 0 && (
              <EmptyRow columns={CONVERSATION_COLUMNS.length} loading={loading && !data} filtered={filtered} range={range}
                what="sessions" />
            )}
            {rows.map((c) => (
              <Table.Tr key={c.sessionId} onClick={() => update({ conversation: c.sessionId })} style={{ cursor: 'pointer' }}
                bg={c.sessionId === openId ? 'var(--mantine-color-dark-5)' : undefined}>
                <Table.Td>
                  <Tooltip label={formatTime(c.lastActivity)} withArrow>
                    <Text size="sm" style={{ whiteSpace: 'nowrap' }}>{formatRelative(c.lastActivity, now)}</Text>
                  </Tooltip>
                </Table.Td>
                <Table.Td>
                  <Tooltip label={c.sessionId} withArrow disabled={c.sessionId.length <= CONVO_ID_CHARS}>
                    <Text size="sm" ff="monospace" lineClamp={1}>{shortId(c.sessionId, CONVO_ID_CHARS)}</Text>
                  </Tooltip>
                </Table.Td>
                <Table.Td>
                  {c.userId ? (
                    <Anchor size="sm" ff="monospace" lineClamp={1} title={c.userId}
                      onClick={(e) => { e.stopPropagation(); update({ user: c.userId }); }}>
                      {shortId(c.userId, USER_ID_CHARS)}
                    </Anchor>
                  ) : <Text size="sm" c="dimmed">—</Text>}
                </Table.Td>
                <Table.Td><Text size="sm">{c.traces}</Text></Table.Td>
                <Table.Td><Clipped text={c.firstInput} /></Table.Td>
                <Table.Td>
                  <SignalBadges signals={c.signals} limit={SIGNAL_BADGES} />
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <Paging total={data?.total ?? 0} page={page} update={update} />

      {/* A conversation that isn't on this page (e.g. opened from a trace) is looked up on its own. */}
      {openId && !openRow && !loading ? (
        <LookedUpConversation sessionId={openId} range={range} now={now}
          onClose={() => update({ conversation: null })} onShowTraces={showTraces} />
      ) : (
        <ConversationDrawer conversation={openRow} range={range} now={now}
          onClose={() => update({ conversation: null })} onShowTraces={showTraces} />
      )}
    </>
  );
}

function EmptyRow({ columns, loading, filtered, range, what }) {
  return (
    <Table.Tr><Table.Td colSpan={columns}>
      <Text ta="center" c="dimmed" py="md">
        {loading ? 'Loading…'
          : !filtered ? `No ${what} in the last ${range.absolute ? 'selected range' : shortLabel(range.hours)}`
            : `No ${what} match these filters`}
      </Text>
    </Table.Td></Table.Tr>
  );
}

// A preview or an ID, or "—" when there's none (traces from before previews, or the app sent nothing).
function Clipped({ text, lines = 2, mono = false }) {
  if (!text) return <Text size="sm" c="dimmed">—</Text>;
  return <Text size="sm" lineClamp={lines} ff={mono ? 'monospace' : undefined} title={text} style={{ wordBreak: 'break-word' }}>{text}</Text>;
}

function Cell({ column, trace, now, onConversation, onUser }) {
  // A click on a user or conversation filters to it instead of opening the row. `short` abbreviates a
  // long ID like Raindrop does ("convo-0af29b3…"); the full ID is in the tooltip.
  const filterLink = (value, onClick, short) => (value ? (
    <Tooltip label={value} withArrow disabled={!short || value.length <= short}>
      <Anchor size="sm" ff="monospace" lineClamp={1} onClick={(e) => { e.stopPropagation(); onClick(value); }}>
        {short ? shortId(value, short) : value}
      </Anchor>
    </Tooltip>
  ) : <Text size="sm" c="dimmed">—</Text>);
  switch (column) {
    case 'time':
      return (
        <Group gap={6} wrap="nowrap">
          {trace.status === 'error' && <ErrorMark />}
          <Tooltip label={formatTime(trace.time)} withArrow>
            <Text size="sm" style={{ whiteSpace: 'nowrap' }}>{formatRelative(trace.time, now)}</Text>
          </Tooltip>
        </Group>
      );
    case 'input':
      return trace.llmCallOnTop ? (
        <Stack gap={4}>
          <Tooltip label="This trace has no @observe step, so Tripwire can't see the agent's reply" withArrow>
            <Badge size="sm" variant="light" color="yellow" tt="none" w="fit-content">No @observe</Badge>
          </Tooltip>
          <Clipped text={trace.inputPreview} lines={1} />
        </Stack>
      ) : <Clipped text={trace.inputPreview} />;
    case 'output': return <Clipped text={trace.outputPreview} />;
    case 'events': return <EventDots events={trace.events} />;
    case 'name': return <Clipped text={trace.name} lines={1} mono />;
    case 'user': return filterLink(trace.userId, onUser, USER_ID_CHARS);
    case 'session': return filterLink(trace.sessionId, onConversation, CONVO_ID_CHARS);
    default: return null;
  }
}

// The demo's Events column: one badge per severity with a dot and a count, worst first ("—" for none).
const SEVERITIES = ['critical', 'warning', 'info'];

function EventDots({ events }) {
  if (events.length === 0) return <Text size="sm" c="dimmed">—</Text>;
  const count = {};
  for (const e of events) count[e.severity] = (count[e.severity] ?? 0) + 1;
  return (
    <Group gap={4} wrap="nowrap">
      {SEVERITIES.filter((s) => count[s]).map((s) => (
        <Tooltip key={s} label={`${count[s]} ${s}`} withArrow>
          <Badge size="sm" variant="light" color={SEVERITY_COLOR[s]} tt="none"
            leftSection={<Box w={6} h={6} bg={`${SEVERITY_COLOR[s]}.5`} style={{ borderRadius: '50%' }} />}>
            {count[s]}
          </Badge>
        </Tooltip>
      ))}
    </Group>
  );
}

// "Events on this trace" in the trace panel: each event's severity, signal, and a link that opens it in
// a second panel.
function TraceEvents({ events, onOpen }) {
  return (
    <Stack gap={4}>
      <Text size="xs" c="dimmed" tt="uppercase" fw={600}>Events on this trace</Text>
      {events.map((e) => (
        <Group key={e.id} gap="xs" wrap="nowrap">
          <Badge size="sm" variant="light" color={SEVERITY_COLOR[e.severity]}>{e.severity}</Badge>
          <Text size="sm" lineClamp={1}>{e.signal}</Text>
          <Anchor size="xs" ml="auto" style={{ whiteSpace: 'nowrap' }} onClick={() => onOpen(e.id)}>Open event {e.id}</Anchor>
        </Group>
      ))}
    </Stack>
  );
}

// Bar size for the chart, as in the demo: the smallest step that keeps it to about 60 bars.
const CHART_STEPS = [1, 5, 15, 60, 180, 360, 720, 1440, 2880, 10080];
const chartMinutes = (hours) => CHART_STEPS.find((m) => (hours * 60) / m <= 60) ?? 10080;

function TraceChart({ range, filters }) {
  const minutes = chartMinutes(range.hours);
  const { signals, user_id, session_id, q } = filters;
  const counts = useTraceCounts(range, minutes, { signals, user_id, session_id, q });
  if (counts.error) return <Alert color="red" title="Couldn't load the chart">{counts.error.message}</Alert>;
  return <TraceCountChart counts={counts.data ?? []} range={range} minutes={minutes} />;
}

// Trace shapes Tripwire can't judge well. The setup page has the agent prompt that wraps each turn in
// its own step (one trace per back-and-forth, with a session ID).
function FixSetupLink() {
  return <Anchor component={Link} to={projectSetupUrl()} size="sm" fw={600}>Fix your setup →</Anchor>;
}

// Above the list: how many of the listed traces start with an LLM call (counted by the API, filters included).
function MissingObserveNotice({ count, total }) {
  const all = count === total;
  return (
    <Alert color="yellow" variant="light" icon={<IconAlertTriangle {...ICON} />}
      title={all ? 'These traces are missing the @observe step' : 'Some traces are missing the @observe step'}>
      <Text size="sm" mb={6}>
        {all ? 'They start' : `${count} of ${plural(total, 'trace')} ${count === 1 ? 'starts' : 'start'}`} with an LLM call instead of your app's own
        step. Tripwire can't see the agent's reply in these traces, so their results may be wrong.
      </Text>
      <FixSetupLink />
    </Alert>
  );
}

// Inside an open trace: what's wrong with its shape. `llmCallOnTop` is the trace row's (the same rule as
// the list's tag); `wholeConversation` is read from the trace itself once it loads.
function TraceShapeNotice({ llmCallOnTop, wholeConversation }) {
  if (!llmCallOnTop && !wholeConversation) return null;
  const [title, body] = wholeConversation
    ? ['This trace holds a whole conversation',
      "Tripwire checks one back-and-forth per trace, so it misses the user's later messages here."]
    : ['This trace is missing the @observe step',
      "It starts with an LLM call instead of your app's own step, so Tripwire can't see the agent's reply."];
  return (
    <Alert color="yellow" variant="light" icon={<IconAlertTriangle {...ICON} />} title={title}>
      <Text size="sm" mb={6}>{body}</Text>
      <FixSetupLink />
    </Alert>
  );
}

function ErrorMark() {
  return (
    <Tooltip label="This trace ended with an error" withArrow>
      <IconAlertCircle {...ICON} color={cssColor('red.5')} style={{ flexShrink: 0 }} aria-label="Error" />
    </Tooltip>
  );
}

// One badge per signal that fired, colored by its worst event. `limit` = how many before "+N more".
// `links` (the panels) makes each badge open the signal's page: at its newest event when the badge has
// event IDs (a trace), else the signal's events in the range (a conversation).
function SignalBadges({ signals, limit, links }) {
  if (signals.length === 0) return <Text size="sm" c="dimmed">—</Text>;
  const shown = limit ? signals.slice(0, limit) : signals;
  const rest = signals.length - shown.length;
  return (
    <Group gap={4}>
      {shown.map((s) => {
        const events = s.eventIds?.length ?? s.events; // a trace's event IDs, or a conversation's count
        const badge = (
          <Badge key={s.signalId} color={SEVERITY_COLOR[s.severity]} variant="light" tt="none" maw={200}
            style={links ? { cursor: 'pointer' } : undefined}>
            {s.name}{events > 1 ? ` · ${events}` : ''}
          </Badge>
        );
        return links ? (
          <Anchor key={s.signalId} component={Link} underline="never" onClick={(e) => e.stopPropagation()}
            to={tripwireUrl(s.signalId, { eventId: s.eventIds?.[0], range: links.range })} state={links.state}>{badge}</Anchor>
        ) : badge;
      })}
      {rest > 0 && (
        <Tooltip label={signals.slice(limit).map((s) => s.name).join(', ')} withArrow>
          <Badge color="gray" variant="outline" tt="none">+{rest} more</Badge>
        </Tooltip>
      )}
    </Group>
  );
}

// Filter (signals fired or not), plus the active filters as removable chips.
function Toolbar({ params, update, chips }) {
  const active = chips.filter((c) => params.get(c.key));
  return (
    <Group gap="xs">
      <Menu position="bottom-start" withinPortal>
        <Menu.Target><Button variant="default" size="xs">+ Filter</Button></Menu.Target>
        <Menu.Dropdown>
          {FILTERS.map((f) => (
            <div key={f.key}>
              <Menu.Label>{f.label}</Menu.Label>
              {f.options.map((o) => <Menu.Item key={o.value} onClick={() => update({ [f.key]: o.value })}>{o.label}</Menu.Item>)}
            </div>
          ))}
        </Menu.Dropdown>
      </Menu>
      {active.map((c) => {
        const value = params.get(c.key);
        const label = c.options?.find((o) => o.value === value)?.label ?? shortId(value, 24);
        return (
          <Badge key={c.key} variant="light" color="gray" size="lg" tt="none"
            rightSection={<CloseButton size="xs" aria-label={`Remove ${c.label} filter`} onClick={() => update({ [c.key]: null })} />}>
            {c.label}: {label}
          </Badge>
        );
      })}
    </Group>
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

// The open trace: one line of time · user · conversation, the signals that fired (each opens its event),
// then the trace itself, read live from Laminar (Transcript first; Steps one click away).
function TraceDrawer({ opened, trace, error, now, onClose, onConversation, onEvent, ...drawer }) {
  return (
    <Drawer opened={opened} onClose={onClose} position="right" size="lg" {...drawer}
      title={<Group gap="xs"><Text fw={600}>Trace</Text>{trace?.status === 'error' && <ErrorMark />}</Group>}>
      {!trace && error && <Alert color="red" title="Couldn't open this trace">{error.message}</Alert>}
      {!trace && !error && <Text size="sm" c="dimmed">Loading…</Text>}
      {trace && (
        <Stack gap="md">
          <Group gap={6} wrap="wrap">
            <Text size="sm" c="dimmed">{formatTime(trace.time)} · {formatRelative(trace.time, now)}</Text>
            {trace.userId && <Text size="sm" c="dimmed">· {trace.userId}</Text>}
            {trace.sessionId && (
              <Text size="sm" c="dimmed">
                · <Anchor size="sm" onClick={() => onConversation(trace.sessionId)}>whole session</Anchor>
              </Text>
            )}
          </Group>
          {trace.events.length > 0 && <TraceEvents events={trace.events} onOpen={onEvent} />}
          <OpenTrace trace={trace} />
        </Stack>
      )}
    </Drawer>
  );
}

function OpenTrace({ trace }) {
  const spans = useTraceSpans(trace);
  return (
    <Stack gap="md">
      <TraceShapeNotice llmCallOnTop={trace.llmCallOnTop} wholeConversation={spans.data?.wholeConversation} />
      <TraceView trace={spans} />
    </Stack>
  );
}

function LookedUpConversation({ sessionId, range, ...drawer }) {
  const { data } = useConversations(range, { session_id: sessionId, limit: 1 });
  const row = data?.conversations[0] ?? { sessionId };
  return <ConversationDrawer conversation={row} range={range} {...drawer} />;
}

// A whole conversation: its facts, the signals that fired in it, then every turn read live from Laminar.
// `conversation` is its list row (just { sessionId } until a looked-up row arrives).
function ConversationDrawer({ conversation, range, now, onClose, onShowTraces, ...drawer }) {
  const backHere = useBackHere();
  const spans = useConversationSpans(conversation?.sessionId ?? null);
  const loaded = spans.data;
  const c = conversation;
  const seconds = c?.startedAt && c?.lastActivity ? (toTime(c.lastActivity) - toTime(c.startedAt)) / 1000 : null;
  const facts = c ? [
    ['User', c.userId ?? '—'],
    ['Started', c.startedAt ? formatTime(c.startedAt) : '—'],
    ['Last activity', c.lastActivity ? formatRelative(c.lastActivity, now) : '—'],
    ['Duration', seconds == null ? '—' : formatDuration(seconds)],
    ['Traces', c.traces ?? (loaded ? loaded.turns.length + loaded.earlierLeftOut : '—')],
    ['Total cost', loaded?.cost != null ? formatCost(loaded.cost) : '—'],
    ['Model', loaded?.models.length ? loaded.models.join(', ') : '—'],
    ['Session', c.sessionId],
  ] : [];
  return (
    <Drawer opened={Boolean(c)} onClose={onClose} position="right" size="xl" {...drawer} title={<Text fw={600}>Session</Text>}>
      {c && (
        <Stack gap="md">
          <Table verticalSpacing={4} withRowBorders={false}>
            <Table.Tbody>
              {facts.map(([k, v]) => (
                <Table.Tr key={k}>
                  <Table.Td w={130}><Text size="sm" c="dimmed">{k}</Text></Table.Td>
                  <Table.Td><Text size="sm" ff={k === 'Session' || k === 'User' ? 'monospace' : undefined}
                    style={{ wordBreak: 'break-all' }}>{v}</Text></Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
          {c.signals?.length > 0 && (
            <Stack gap={4}>
              <Text size="xs" c="dimmed">{plural(c.signals.length, 'signal')} fired · click one to open the signal</Text>
              <SignalBadges signals={c.signals} links={{ range, state: backHere }} />
            </Stack>
          )}
          <Anchor size="sm" onClick={() => onShowTraces(c.sessionId)}>Show its traces one by one</Anchor>
          <ConversationView conversation={spans} />
        </Stack>
      )}
    </Drawer>
  );
}

// Router state for links that leave this page: the signal page shows "← Back to Traces" to this exact
// address, so the same trace, panels and filters reopen.
function useBackHere() {
  const { pathname, search } = useLocation();
  return { backTo: pathname + search };
}

const toTime = (pageIso) => Date.parse(`${pageIso}Z`);

function formatDuration(seconds) {
  if (seconds < 60) return plural(Math.round(seconds), 'second');
  if (seconds < 3600) return plural(Math.round(seconds / 60), 'minute');
  return plural(Math.round(seconds / 3600), 'hour');
}
