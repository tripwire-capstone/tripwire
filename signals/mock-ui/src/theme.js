import {
  ActionIcon, Anchor, Button, Checkbox, createTheme, List, Pagination, Radio, Table, virtualColor,
} from '@mantine/core';

// The only shared styling decisions. Everything else is Mantine's default (plus theme.css).

// Dark surfaces ("Refined dark"): graphite page, cards set apart by shade rather than outlines.
// Mantine's dark scale is built from them, so every existing dark.N color follows.
// [0] text, [2] dimmed text, [3] quiet marks (e.g. "no events" bars), [4] borders, [5] hover/selected,
// [6] inputs and raised chips, [7] cards (Mantine's body color), [8]/[9] page.
const DARK = { page: '#141518', card: '#1d1e22', raised: '#26282d', border: '#2e3036', text: '#e7e7ea', dimmed: '#a0a2a9' };
const DARK_SCALE = [DARK.text, '#c9ccd3', DARK.dimmed, '#6c707a', DARK.border, DARK.border, DARK.raised, DARK.card, DARK.page, DARK.page];

// Neutral accent ("ink"): near-black controls in light mode, near-white in dark. Orange stays in the logo.
// A virtual color picks a scale per mode. Mantine reads [6]/[7] (filled/hover) in light mode and
// [8]/[9] (filled/hover), [6] (light tint), [3]/[4] (text, links) in dark mode.
const INK_LIGHT = ['#f1f0f3', '#dcdadf', '#bdbac2', '#8f8c95', '#615e67', '#3b3940', '#1d1b1f', '#35333a', '#141215', '#0b0a0c'];
const INK_DARK = ['#ffffff', '#f4f4f6', '#ededf0', '#e7e7ea', '#e7e7ea', '#d6d8dd', '#c9ccd3', '#d6d8dd', '#e7e7ea', '#ffffff'];

// Mantine puts white text/icons on filled accent controls. On the near-white dark-mode accent that would
// vanish, so accent-colored controls use --tw-on-accent instead (theme.css: white in light, graphite in dark).
const ON_ACCENT = 'var(--tw-on-accent)';
const accentFilled = (props) => (!props.color || props.color === 'ink') && (props.variant ?? 'filled') === 'filled';

export const theme = createTheme({
  // Inter for text, JetBrains Mono for IDs and code (loaded in index.html; system fonts if they don't load).
  fontFamily: 'Inter, system-ui, -apple-system, "Segoe UI", sans-serif',
  fontFamilyMonospace: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace',
  headings: { fontFamily: 'Inter, system-ui, -apple-system, "Segoe UI", sans-serif', fontWeight: '650' },
  // One readable minimum: xs is 13px (Mantine's default is 12px).
  fontSizes: { xs: '0.8125rem', sm: '0.875rem', md: '0.9375rem', lg: '1.0625rem', xl: '1.25rem' },
  components: {
    // Digits line up in table columns (counts, costs, times).
    Table: Table.extend({ styles: { table: { fontVariantNumeric: 'tabular-nums' } } }),
    // Mantine's list items don't wrap inside a narrower box (the item is nowrap, its text an inline-flex),
    // so long bullets ran past chat bubbles on the right. Let them wrap like normal text.
    List: List.extend({ styles: { item: { whiteSpace: 'normal' }, itemWrapper: { display: 'inline' } } }),
    // Links are text-colored with the neutral accent, so they're told apart by an underline.
    Anchor: Anchor.extend({ defaultProps: { underline: 'always' } }),
    Button: Button.extend({ vars: (_, props) => (accentFilled(props) ? { root: { '--button-color': ON_ACCENT } } : { root: {} }) }),
    ActionIcon: ActionIcon.extend({ vars: (_, props) => (accentFilled(props) ? { root: { '--ai-color': ON_ACCENT } } : { root: {} }) }),
    Checkbox: Checkbox.extend({ vars: (_, props) => (!props.color ? { root: { '--checkbox-icon-color': ON_ACCENT } } : { root: {} }) }),
    Radio: Radio.extend({ vars: (_, props) => (!props.color ? { root: { '--radio-icon-color': ON_ACCENT } } : { root: {} }) }),
    Pagination: Pagination.extend({ vars: (_, props) => (!props.color ? { root: { '--pagination-active-color': ON_ACCENT } } : { root: {} }) }),
  },
  primaryColor: 'ink',    // accent: main buttons, active nav, selected tab, focus rings, switches
  defaultRadius: 'md',    // corner roundness everywhere
  colors: {
    dark: DARK_SCALE,
    inkLight: INK_LIGHT,
    inkDark: INK_DARK,
    ink: virtualColor({ name: 'ink', light: 'inkLight', dark: 'inkDark' }),
  },
});

// Conventions both AIs follow (also listed in AGENTS.md).
export const SEVERITY_COLOR = { critical: 'red', warning: 'yellow', info: 'gray' };
export const KIND_COLOR = { preset: 'gray', custom: 'gray' }; // the word says which
export const NOTIFICATION_LABEL = { 'new-cluster': 'New cluster', 'critical-event': 'Critical event' };

// Cluster colors ("Vibrant 8"): one per mode in theme.css, so they adapt when light mode arrives.
// No red, orange, yellow or green (those mean severity or health). Checked for color-blind readers:
// neighbors in this order stay apart under protanopia and deuteranopia.
// Which cluster gets which color: components/clusterColors.ts. Clusters past the 8 are "Other clusters".
export const CLUSTER_COLORS = Array.from({ length: 8 }, (_, i) => `var(--tw-cluster-${i + 1})`);
export const OTHER_CLUSTERS_COLOR = 'var(--tw-cluster-other)';
export const UNCLUSTERED_COLOR = 'var(--tw-quiet)';
// The i-th series of a chart that isn't about clusters (e.g. Home's per-signal lines).
export const clusterColor = (i) => CLUSTER_COLORS[i % CLUSTER_COLORS.length];
// 'violet.7' -> 'var(--mantine-color-violet-7)', for plain CSS (backgrounds, borders).
// CSS colors ('var(--…)', '#…') pass through unchanged.
export const cssColor = (color) => (/^(var\(|#)/.test(color) ? color : `var(--mantine-color-${color.replace('.', '-')})`);

// Color rules: red = critical severity and real failures only; yellow = warning only; green = healthy/on
// only; orange = the logo only. Data (counts, charts, sparklines) uses cool hues.
export const STATUS_OK_COLOR = 'green';   // Active, Saved, Connected, success notices
export const DATA_COLOR = 'blue.6';        // one-series data: "found an event" bars, sparklines, "signal fired"

// Run outcomes on the Runs chart.
export const RUN_COLORS = { event: DATA_COLOR, noEvent: 'var(--tw-quiet)', failed: 'red.7' };
