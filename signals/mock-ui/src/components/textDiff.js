import { diffLines, diffWordsWithSpace } from 'diff';

// A side-by-side diff of two texts, as rows for a two-column table (old on the left, new on the right),
// like Laminar's Versions view. Built on the `diff` package: it finds the changed lines, then the changed
// words inside a changed line.
//
// Each row is one of:
//   { type: 'line', left, right }  left/right: { number, kind: 'same' | 'removed' | 'added', parts } or null
//                                  parts: [{ text, changed }] (changed = the words that differ)
//   { type: 'skip', count, rows }  `count` unchanged lines folded away (`rows` holds them, to unfold)
//
// Unchanged lines more than `context` lines away from a change are folded, as in Laminar
// ("… 14 unchanged lines").

const lines = (text) => {
  const all = text.split('\n');
  return all[all.length - 1] === '' ? all.slice(0, -1) : all;
};

// The words of `before` and `after` that differ, as parts for each side.
function wordParts(before, after) {
  const left = [];
  const right = [];
  for (const piece of diffWordsWithSpace(before, after)) {
    if (!piece.added) left.push({ text: piece.value, changed: Boolean(piece.removed) });
    if (!piece.removed) right.push({ text: piece.value, changed: Boolean(piece.added) });
  }
  return [left, right];
}

const whole = (text) => [{ text, changed: false }];

function lineRows(before, after) {
  // A trailing newline on both keeps "last line has no newline" from counting as a change.
  const chunks = diffLines(`${before}\n`, `${after}\n`);
  const rows = [];
  let leftNumber = 0;
  let rightNumber = 0;
  for (let i = 0; i < chunks.length; i += 1) {
    const chunk = chunks[i];
    if (!chunk.added && !chunk.removed) {
      for (const text of lines(chunk.value)) {
        leftNumber += 1;
        rightNumber += 1;
        rows.push({
          type: 'line',
          left: { number: leftNumber, kind: 'same', parts: whole(text) },
          right: { number: rightNumber, kind: 'same', parts: whole(text) },
        });
      }
      continue;
    }
    // A block of removed lines followed by added lines replaced them: pair them up row by row, so a
    // reworded line sits next to its new version with the changed words marked.
    const removed = chunk.removed ? lines(chunk.value) : [];
    const added = chunk.added ? lines(chunk.value) : [];
    if (chunk.removed && chunks[i + 1]?.added) {
      added.push(...lines(chunks[i + 1].value));
      i += 1;
    }
    for (let j = 0; j < Math.max(removed.length, added.length); j += 1) {
      const old = removed[j];
      const now = added[j];
      const [leftParts, rightParts] =
        old !== undefined && now !== undefined ? wordParts(old, now) : [whole(old ?? ''), whole(now ?? '')];
      rows.push({
        type: 'line',
        left: old === undefined ? null : { number: (leftNumber += 1), kind: 'removed', parts: leftParts },
        right: now === undefined ? null : { number: (rightNumber += 1), kind: 'added', parts: rightParts },
      });
    }
  }
  return rows;
}

export function sideBySide(before, after, context = 3) {
  const rows = lineRows(before, after);
  const changed = rows.map((row) => row.left?.kind !== 'same');
  const near = (i) => {
    for (let k = Math.max(0, i - context); k <= Math.min(rows.length - 1, i + context); k += 1) {
      if (changed[k]) return true;
    }
    return false;
  };
  const out = [];
  let folded = [];
  const flush = () => {
    // Folding a single line saves nothing: show it.
    if (folded.length === 1) out.push(folded[0]);
    else if (folded.length > 1) out.push({ type: 'skip', count: folded.length, rows: folded });
    folded = [];
  };
  rows.forEach((row, i) => {
    if (changed[i] || near(i)) {
      flush();
      out.push(row);
    } else {
      folded.push(row);
    }
  });
  flush();
  return out;
}
