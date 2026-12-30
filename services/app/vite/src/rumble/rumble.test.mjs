// cd services/app/vite && node --test src/rumble/rumble.test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { activeTeam, buzzIn, endRound, guess, newGame, setControl, startRound } from './game.js';
import { FINAL_TARGET, scoreRun, startFinal } from './final.js';
import { findAnswer, normalize } from './match.js';

const packs = JSON.parse(readFileSync(new URL('./data/final.json', import.meta.url), 'utf8'));
const categories = ['desi', 'sports', 'general'].flatMap((name) =>
  JSON.parse(readFileSync(new URL(`./data/${name}.json`, import.meta.url), 'utf8')));

test('15 categories, each with 4–8 ranked answers worth 100', () => {
  assert.equal(categories.length, 15);
  assert.equal(new Set(categories.map((c) => c.id)).size, 15);
  for (const { id, name, emoji, question, answers } of categories) {
    assert.ok(name && emoji && question, id);
    assert.ok(answers.length >= 4 && answers.length <= 8, id);
    assert.equal(answers.reduce((sum, a) => sum + a.points, 0), 100, id);
    answers.forEach((a, i) => assert.ok(Number.isInteger(a.points) && (!i || a.points <= answers[i - 1].points), id));
  }
});

test('every accepted guess reaches its own answer', () => {
  const wrong = [];
  const boards = [...categories, ...packs.flatMap((pack) => pack.questions)];
  for (const { id, answers } of boards) {
    answers.forEach((answer, i) => [answer.text, ...answer.accept].forEach((text) => {
      const got = findAnswer(text, answers);
      if (got !== i) wrong.push(`${id}: "${text}" -> ${answers[got]?.text}, not ${answer.text}`);
    }));
  }
  assert.deepEqual(wrong, []);
});

const sample = {
  id: 'x',
  answers: [
    { text: 'Fruit', points: 60, accept: ['apple', 'mango'] },
    { text: 'Butter chicken', points: 40, accept: ['murgh makhani'] },
  ],
};

test('matching: examples, plurals, typos and near misses', () => {
  assert.equal(normalize("The Mom's Berries!"), 'mom berry');
  assert.equal(findAnswer('Apples', sample.answers), 0);
  assert.equal(findAnswer('buter chiken', sample.answers), 1);
  assert.equal(findAnswer("grandma's butter chicken", sample.answers), 1);
  for (const no of ['chicken', 'pizza', '', '!!']) assert.equal(findAnswer(no, sample.answers), -1, no);
});

const faceOff = () => buzzIn(startRound(newGame(), sample), 0);
const run = (...guesses) => guesses.reduce((s, g) => guess(s, sample, g), faceOff());

test('face-off is locked to the first buzz and gives control to the stronger guess', () => {
  const waiting = startRound(newGame(), sample);
  assert.equal(guess(waiting, sample, 'mango'), waiting);
  const firstBuzz = faceOff();
  assert.equal(buzzIn(firstBuzz, 1), firstBuzz, 'second buzz leaves the winner unchanged');
  assert.equal(run('mango').round.phase, 'play');
  assert.equal(activeTeam(run('mango').round), 0);
  assert.equal(run('butter chicken').round.phase, 'reply');
  assert.equal(activeTeam(run('butter chicken').round), 1);
  assert.equal(run('butter chicken', 'butter chicken').round.phase, 'reply');
  assert.deepEqual(run('butter chicken', 'mango').scores, [0, 100]);
  assert.equal(activeTeam(run('butter chicken', 'wrong').round), 0);
  assert.equal(activeTeam(run('wrong', 'mango').round), 1);
  assert.equal(activeTeam(run('wrong', 'wrong').round), 0);
  assert.equal(run('wrong', 'wrong').round.misses, 0);
});

test('rounds: clear, repeat, steal, failed steal, end early', () => {
  assert.deepEqual(run('mango', 'butter chicken').scores, [100, 0]);
  assert.equal(run('mango', 'apple').round.misses, 0);
  assert.equal(run('mango', 'no', 'nah', 'nope').round.phase, 'steal');
  assert.deepEqual(run('mango', 'no', 'nah', 'nope', 'murgh makhani').scores, [0, 100]);
  assert.deepEqual(run('mango', 'no', 'nah', 'nope', 'zilch').scores, [60, 0]);
  const changed = setControl(run('mango', 'no', 'nah', 'nope'), 1);
  assert.equal(activeTeam(changed.round), 1);
  assert.equal(changed.round.misses, 0);
  assert.equal(changed.round.pot, 60);
  assert.deepEqual(guess(changed, sample, 'butter chicken').scores, [0, 100]);
  const ended = endRound(run('mango'), 1);
  assert.deepEqual([ended.scores, ended.round.phase], [[0, 60], 'done']);
  assert.equal(endRound(ended, 0), ended);
});

test('all final sets have five shared questions and a reachable target', () => {
  assert.equal(packs.length, 3);
  for (const pack of packs) {
    assert.equal(pack.questions.length, 5);
    const first = scoreRun(pack, pack.questions.map(({ answers }) => answers[0].text));
    const second = scoreRun(pack, pack.questions.map(({ answers }) => answers[1].text), first);
    assert.ok([...first, ...second].reduce((sum, { points }) => sum + points, 0) >= FINAL_TARGET);
    const duplicate = scoreRun(pack, pack.questions.map(({ answers }) => answers[0].accept[0] ?? answers[0].text), first);
    assert.ok(duplicate.every(({ duplicate, points }) => duplicate && points === 0));
    const pass = scoreRun(pack, Array(5).fill(''), first);
    assert.ok(pass.every(({ points }) => points === 0));
  }
  const tied = newGame();
  assert.equal(startFinal(tied, packs[0], ['A', 'B']), tied);
  const started = startFinal({ ...tied, scores: [40, 60] }, packs[0], [' A ', 'B']);
  assert.equal(started.final.team, 1);
  assert.deepEqual(started.final.players, ['A', 'B']);
  assert.equal(startRound(started, sample), started);
});
