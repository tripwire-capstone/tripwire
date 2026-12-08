import { useState } from 'react';
import {
  Alert, Anchor, Badge, Box, Button, Code, Collapse, Divider, Group, List, Paper, SegmentedControl, Skeleton, Stack,
  Text, UnstyledButton,
} from '@mantine/core';
import {
  IconAlertCircle, IconAlertTriangle, IconChevronDown, IconChevronRight, IconFlag, IconRefresh, IconRobot, IconTool,
  IconUser,
} from '@tabler/icons-react';
import { formatCost, plural } from './format';
import { cssColor } from '../theme';

// One trace, read live from Laminar: Transcript shows the turn as a chat; Steps shows every span with
// timing. Spans a signal cited carry a red flag. Used by a signal's event panel (that event's evidence)
// and the Traces page (every event's evidence on the trace). Moved from pages/TripwireDetail.jsx.
// ConversationView draws a whole conversation the same way, one turn after another.

function Label({ children }) {
  return <Text size="xs" c="dimmed" tt="uppercase" fw={600} mb={2} style={{ letterSpacing: '0.04em' }}>{children}</Text>;
}


const ICON = { size: 18, stroke: 1.6 };
const SPAN_COLOR = { Trace: 'gray', LLM: 'violet', Tool: 'cyan', Step: 'gray' };
const SPAN_BAR = { Trace: 'var(--tw-quiet)', LLM: 'violet.7', Tool: 'cyan.7', Step: 'var(--tw-quiet)' };
const TRACE_VIEWS = [{ value: 'transcript', label: 'Transcript' }, { value: 'steps', label: 'Steps' }];
const seconds = (n) => `${n.toFixed(1)} s`;

const Flag = () => <IconFlag {...ICON} color={cssColor('red.5')} style={{ flexShrink: 0 }} aria-label="Evidence" />;
const Failed = () => <IconAlertCircle {...ICON} color={cssColor('red.5')} style={{ flexShrink: 0 }} aria-label="Error" />;

// `trace` is what useEventTrace or useTraceSpans returns ({ data, error, loading, reload }). Each place
// picks how much to show: `views` (which of Transcript and Steps, the first one opens) and `summary`
// (the steps · seconds · tokens · cost line). The defaults show everything.
export default function TraceView({ trace: query, views = ['transcript', 'steps'], summary = true }) {
  const { data: trace, error, loading, reload } = query;
  const [view, setView] = useState(views[0]);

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
        <Text size="sm" mb="sm">{error.message} The details above are still correct.</Text>
        <Group gap="sm">
          <Button size="xs" variant="light" leftSection={<IconRefresh {...ICON} />} onClick={reload}>Try again</Button>
        </Group>
      </Alert>
    );
  }
  return (
    <Stack gap="xs">
      {views.length > 1 && (
        <SegmentedControl size="xs" w={220} value={view} onChange={setView}
          data={TRACE_VIEWS.filter((v) => views.includes(v.value))} />
      )}
      {summary && <TraceSummary totals={trace.totals} spans={trace.spans.length} />}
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
        {totals.errors > 0 && <Group gap={4}><Failed /><Text size="xs" c="red">{plural(totals.errors, 'error')}</Text></Group>}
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
            {chat.olderLeftOut && (
              <Text size="xs" c="dimmed">Older traces not shown (the judge sees only the last 5).</Text>
            )}
            {chat.earlier.map((turn, i) => (
              <Stack key={i} gap={6}>
                <Bubble user muted>{turn.user}</Bubble>
                {turn.tools.length > 0 && <EarlierTools tools={turn.tools} />}
                <Bubble muted>{turn.assistant}</Bubble>
              </Stack>
            ))}
            {chat.earlier.some((turn) => turn.tools.length > 0) && (
              <Text size="xs" c="dimmed">Tool outputs aren&apos;t shown for earlier traces (the judge doesn&apos;t see them either).</Text>
            )}
            <Divider label={<Text size="xs" fw={600}>This trace · judged by the signal</Text>} labelPosition="center" />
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

// ---- a whole conversation: every turn's chat in order (useConversationSpans), for the Traces page's
// conversation panel. The system prompt shows once; each turn's cited messages and tools are flagged.

export function ConversationView({ conversation: query }) {
  const { data: conversation, error, loading, reload } = query;
  if (loading) {
    return (
      <Stack gap={6}>
        {[0, 1, 2, 3].map((i) => <Skeleton key={i} h={26} />)}
        <Text size="xs" c="dimmed">Loading the session from Laminar…</Text>
      </Stack>
    );
  }
  if (error) {
    return (
      <Alert color="yellow" variant="light" icon={<IconAlertTriangle {...ICON} />} title="Couldn't load this session">
        <Text size="sm" mb="sm">{error.message} The details above are still correct.</Text>
        <Button size="xs" variant="light" leftSection={<IconRefresh {...ICON} />} onClick={reload}>Try again</Button>
      </Alert>
    );
  }
  if (!conversation) return null;
  const system = conversation.turns.find((t) => t.chat?.system)?.chat.system;
  return (
    <Paper withBorder p="sm">
      <Stack gap="sm">
        {system && <Folder label="System prompt"><Code block style={{ whiteSpace: 'pre-wrap' }}>{system}</Code></Folder>}
        {conversation.earlierLeftOut > 0 && (
          <Text size="xs" c="dimmed">{plural(conversation.earlierLeftOut, 'earlier trace')} not shown (only the newest are loaded).</Text>
        )}
        {conversation.turns.map((turn, i) => (
          <Stack key={turn.traceId} gap="sm">
            {i > 0 && <Divider />}
            {turn.chat ? (
              <>
                <Bubble user flagged={turn.chat.userFlagged}>{turn.chat.user}</Bubble>
                {turn.chat.items.map((item) => (item.kind === 'tool'
                  ? <ToolCard key={item.id} tool={item} />
                  : <Bubble key={item.id} flagged={item.flagged}>{item.text}</Bubble>))}
              </>
            ) : <Text size="sm" c="dimmed">This trace is no longer in Laminar.</Text>}
          </Stack>
        ))}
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
      {!user && <IconRobot {...ICON} color="var(--mantine-color-dimmed)" style={{ flexShrink: 0, marginTop: 6 }} />}
      <Box px="sm" py={8} maw="80%" bg={user ? 'var(--mantine-color-blue-light)' : 'var(--tw-raised)'}
        style={{ borderRadius: 'var(--mantine-radius-lg)', opacity: muted ? 0.6 : 1,
          border: `1px solid ${flagged ? cssColor('red.6') : 'transparent'}` }}>
        <Markdown text={children} />
        {flagged && <Group gap={4} mt={4}><Flag /><Text size="xs" c="red">Evidence</Text></Group>}
      </Box>
      {user && <IconUser {...ICON} color="var(--mantine-color-dimmed)" style={{ flexShrink: 0, marginTop: 6 }} />}
    </Group>
  );
}

// SIG-122: an earlier trace's tool calls as the judge sees them: name and input, no output. One line each,
// cut off at the panel's edge; hover for the whole input.
function EarlierTools({ tools }) {
  return (
    <Box ml="lg" pl="sm" style={{ borderLeft: `2px solid ${cssColor('cyan.8')}`, opacity: 0.6 }}>
      <Stack gap={2}>
        {tools.map((tool, i) => (
          <Group key={i} gap={6} wrap="nowrap" title={`${tool.name}(${tool.args})`}>
            <IconTool {...ICON} color={cssColor('cyan.5')} style={{ flexShrink: 0 }} />
            <Text size="xs" ff="monospace" truncate="end" style={{ minWidth: 0 }}>{tool.name}({tool.args})</Text>
            {tool.failed && <Badge size="xs" variant="light" color="red" style={{ flexShrink: 0 }}>failed</Badge>}
          </Group>
        ))}
      </Stack>
    </Box>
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
          <Text size="xs" ff="monospace" c={tool.failed ? 'red' : undefined}>{tool.name}</Text>
          {tool.failed && <Failed />}
          {tool.flagged && <Flag />}
          <Text size="xs" c="dimmed">{seconds(tool.seconds)}</Text>
        </Group>
      </UnstyledButton>
      <Collapse in={open}>
        <Stack gap={4} mt={6}>
          <Code block style={{ whiteSpace: 'pre-wrap' }}>{tool.args || '(no arguments)'}</Code>
          {tool.failed
            ? <Code block c="red" style={{ whiteSpace: 'pre-wrap' }}>{tool.error || 'The call failed.'}</Code>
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
      style={{ background: selected ? 'var(--mantine-primary-color-light)' : failed ? 'var(--mantine-color-red-light)' : undefined,
        display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 7.5rem 6rem', gap: 'var(--mantine-spacing-sm)',
        alignItems: 'center', borderTop: '1px solid var(--mantine-color-default-border)' }}>
      <Group gap={6} wrap="nowrap" pl={span.depth * 16} style={{ minWidth: 0 }}>
        <Badge size="xs" variant="light" color={SPAN_COLOR[span.type]}>{span.type}</Badge>
        <Text size="xs" ff="monospace" truncate c={failed ? 'red' : undefined}>{span.model || span.name}</Text>
        {failed && <Failed />}
        {span.evidence && <Flag />}
      </Group>
      <Box h={6} bg="var(--tw-selected)" style={{ position: 'relative', borderRadius: 'var(--mantine-radius-xs)' }}>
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
            <Text size="sm" c={k === 'Status' && failed ? 'red' : undefined}>{v}</Text>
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
