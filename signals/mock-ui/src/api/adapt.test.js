// Tests for the trace shape rule in adapt.js, with Node's built-in test runner: `npm test` (no packages).
// Spans are in the API's shape (GET /api/traces/{id}/spans); inputs use the formats Laminar records.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { holdsWholeConversation, traceFromApi } from './adapt.js';

let clock = 0;
const span = (id, parentId, type, input, output = null) => ({
  span_id: id, parent_span_id: parentId, name: id, span_type: type,
  started_at: new Date(Date.UTC(2026, 11, 4, 10, 0, clock++)).toISOString(),
  ended_at: new Date(Date.UTC(2026, 11, 4, 10, 1)).toISOString(),
  status: 'success', input, output, evidence: false,
});
const root = (input = 'Cancel order 12') => span('root', null, 'DEFAULT', input, 'Done.');
const llm = (id, input) => span(id, 'root', 'LLM', input, [{ role: 'assistant', content: 'ok' }]);

const system = { role: 'system', content: 'You are support.' };
const developer = { role: 'developer', content: 'Answer from the context.' };
const ask = { role: 'user', content: 'Cancel order 12' };
const askAgain = { role: 'user', content: 'Actually, keep it' };
const reply = { role: 'assistant', content: 'Which reason?' };
const toolCall = { role: 'assistant', content: null, tool_calls: [{ id: 't1', function: { name: 'cancel', arguments: '{}' } }] };
const toolResult = { role: 'tool', tool_call_id: 't1', content: 'ok' };
const anthropicToolResult = { role: 'user', content: [{ type: 'tool_result', tool_use_id: 't1', content: 'ok' }] };
// Laminar records an embedding call as an LLM call whose input has no role.
const embedding = (id, text) => span(id, 'root', 'LLM', [{ content: text }], null);
// OpenAI's Responses API: tool calls and their results are input items without a role.
const functionCall = { type: 'function_call', call_id: 'c1', name: 'cancel', arguments: '{}' };
const functionResult = { type: 'function_call_output', call_id: 'c1', output: 'ok' };

const oneTurn = {
  'an OpenAI tool loop': [root(), llm('l1', [system, ask]), llm('l2', [system, ask, toolCall, toolResult])],
  'an Anthropic tool loop (tool results come back as user messages)':
    [root(), llm('l1', [ask]), llm('l2', [ask, toolCall, anthropicToolResult])],
  'an embedding call before the chat call': [root(), embedding('e', 'Cancel order 12'), llm('l', [developer, ask])],
  'a rewrite call, an embedding call, then a main call with the history': [root('Actually, keep it'),
    llm('w', [{ role: 'system', content: 'Rewrite the question.' }, { role: 'user', content: 'History: ... Follow-up: keep it?' }]),
    embedding('e', 'Keep order 12?'),
    llm('l', [developer, ask, reply, askAgain])],
  'a call with only instructions, then a chat call': [root(), llm('l1', [system]), llm('l2', [system, ask])],
  'a Responses API tool loop': [root(), llm('l1', [developer, ask]),
    llm('l2', [developer, ask, functionCall, functionResult])],
  'a single LLM call': [root(), llm('l', [system, ask])],
  'an LLM call as the top step': [span('l', null, 'LLM', [system, ask], [{ role: 'assistant', content: 'Done.' }])],
};

const wholeConversation = {
  'the user speaks again': [root(), llm('l1', [system, ask]), llm('l2', [system, ask, reply, askAgain])],
  'the instructions change each turn (retrieved context)': [root(),
    llm('l1', [{ role: 'system', content: 'Context: refunds' }, ask]),
    llm('l2', [{ role: 'system', content: 'Context: orders' }, ask, reply, askAgain])],
  'embedding calls between the turns': [root(), embedding('e1', 'Cancel order 12'), llm('l1', [developer, ask]),
    embedding('e2', 'Keep it'), llm('l2', [developer, ask, reply, askAgain])],
  'a Responses API agent with a tool call in the first turn': [root(), llm('l1', [ask]),
    llm('l2', [ask, functionCall, functionResult]), llm('l3', [ask, functionCall, functionResult, reply, askAgain])],
};

for (const [name, spans] of Object.entries(oneTurn)) {
  test(`one back-and-forth is not a whole conversation: ${name}`, () => {
    assert.equal(holdsWholeConversation(spans), false);
  });
}

for (const [name, spans] of Object.entries(wholeConversation)) {
  test(`a whole conversation is spotted: ${name}`, () => {
    assert.equal(holdsWholeConversation(spans), true);
  });
}

test('a long agent trace is checked quickly (each call repeats the chat so far)', () => {
  // One back-and-forth with 300 tool calls, each result 2 KB: comparing every pair of calls took about a
  // minute; the tree takes under a second. The limit leaves room for a slow or busy machine.
  const spans = [root()];
  let chat = [system, ask];
  for (let i = 0; i < 300; i++) {
    spans.push(llm(`l${i}`, chat));
    chat = [...chat, { role: 'assistant', content: null, tool_calls: [{ id: `t${i}`, function: { name: 'run', arguments: '{}' } }] },
      { role: 'tool', tool_call_id: `t${i}`, content: 'x'.repeat(2000) + i }];
  }
  const started = performance.now();
  assert.equal(holdsWholeConversation(spans), false);
  assert.ok(performance.now() - started < 10000, `took ${Math.round(performance.now() - started)} ms`);
  // The same trace where the user speaks again at the end is still spotted.
  assert.equal(holdsWholeConversation([...spans, llm('last', [...chat, reply, askAgain])]), true);
});

test('traceFromApi passes the rule on to the page', () => {
  const trace = (spans) => traceFromApi({ laminar_trace_id: 'x', spans, earlier_turns: [] });
  assert.equal(trace(wholeConversation['the user speaks again']).wholeConversation, true);
  assert.equal(trace(oneTurn['an OpenAI tool loop']).wholeConversation, false);
});

test('earlier traces carry their tool calls (name and input, no output) and the older-traces flag', () => {
  const trace = traceFromApi({
    laminar_trace_id: 'x', spans: [root()], older_turns_left_out: true,
    earlier_turns: [
      { input: 'my order?', output: 'It shipped.', tool_calls: [
        { name: 'get_order', input: { order_id: '#W1' }, failed: false },
        { name: 'get_user', input: '{"id": 1}', failed: true }] },
      { input: 'thanks', output: 'Welcome!', tool_calls: [] },
    ],
  });
  assert.deepEqual(trace.chat.earlier[0].tools, [
    { name: 'get_order', args: '{"order_id":"#W1"}', failed: false },
    { name: 'get_user', args: '{"id": 1}', failed: true },
  ]);
  assert.deepEqual(trace.chat.earlier[1].tools, []);
  assert.equal(trace.chat.olderLeftOut, true);
});

test('earlier traces from an API without tool calls still read', () => {
  const trace = traceFromApi({ laminar_trace_id: 'x', spans: [root()], earlier_turns: [{ input: 'hi', output: 'hello' }] });
  assert.deepEqual(trace.chat.earlier[0].tools, []);
  assert.equal(trace.chat.olderLeftOut, false);
});
