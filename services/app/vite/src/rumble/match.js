// Decides whether a typed guess counts for a hidden answer. No DOM, so `node --test` can load it.

const FILLER = new Set(['a', 'an', 'the', 'my', 'our', 'your', 'their', 'some', 'lots', 'of', 'to', 'lot', 'is', 'its']);

function singular(word) {
  if (word.length > 4 && word.endsWith('ies')) return `${word.slice(0, -3)}y`;
  if (word.length > 4 && /(ch|sh|x|z|ss)es$/.test(word)) return word.slice(0, -2);
  if (word.length > 3 && word.endsWith('s') && !word.endsWith('ss')) return word.slice(0, -1);
  return word;
}

export function normalize(text) {
  const words = String(text)
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/&/g, ' and ')
    .replace(/['’]/g, '')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()
    .split(' ')
    .filter(Boolean);
  const kept = words.filter((word) => !FILLER.has(word));
  return (kept.length ? kept : words).map(singular).join(' ');
}

function distance(a, b) {
  let row = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i += 1) {
    const next = [i];
    for (let j = 1; j <= b.length; j += 1) {
      next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    }
    row = next;
  }
  return row[b.length];
}

const typosAllowed = (length) => (length >= 9 ? 2 : length >= 5 ? 1 : 0);

/** The index of the answer the guess counts for, or -1. */
export function findAnswer(guess, answers) {
  const typed = normalize(guess);
  if (!typed) return -1;
  const options = answers.flatMap((answer, index) =>
    [answer.text, ...answer.accept].map((text) => ({ index, text: normalize(text) })),
  );

  const squash = (text) => text.replaceAll(' ', '');
  const exact = options.find((o) => o.text === typed || squash(o.text) === squash(typed));
  if (exact) return exact.index;

  // "grandma's butter chicken" holds "butter chicken". Two words at least: "Rohit Shetty" is not "Rohit".
  const inside = options
    .filter((o) => o.text.includes(' ') && ` ${typed} `.includes(` ${o.text} `))
    .sort((a, b) => b.text.length - a.text.length)[0];
  if (inside) return inside.index;

  // Typos: the same first letter, and only if one answer is clearly the closest.
  const close = options
    .filter((o) => o.text[0] === typed[0])
    .map((o) => ({ ...o, off: distance(typed, o.text), max: typosAllowed(Math.min(typed.length, o.text.length)) }))
    .filter((o) => o.off <= o.max)
    .sort((a, b) => a.off - b.off);
  if (!close.length) return -1;
  return close.some((o) => o.off === close[0].off && o.index !== close[0].index) ? -1 : close[0].index;
}
