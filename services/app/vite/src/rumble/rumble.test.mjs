// cd services/app/vite && node --test src/rumble/rumble.test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { endRound, guess, newGame, startRound } from './game.js';
import { findAnswer, normalize } from './match.js';

const categories = ['desi', 'sports', 'general'].flatMap((name) =>
  JSON.parse(readFileSync(new URL(`./data/${name}.json`, import.meta.url), 'utf8')));

test('15 categories, each with up to 8 ranked answers worth 100', () => {
  assert.equal(categories.length, 15);
  assert.equal(new Set(categories.map((c) => c.id)).size, 15);
  for (const { id, name, emoji, question, answers } of categories) {
    assert.ok(name && emoji && question, id);
    assert.ok(answers.length >= 5 && answers.length <= 8, id);
    assert.equal(answers.reduce((sum, a) => sum + a.points, 0), 100, id);
    answers.forEach((a, i) => assert.ok(Number.isInteger(a.points) && (!i || a.points <= answers[i - 1].points), id));
  }
});

test('every accepted guess reaches its own answer', () => {
  const wrong = [];
  for (const { id, answers } of categories) {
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

const run = (...guesses) => guesses.reduce((s, g) => guess(s, sample, g), startRound(newGame(), sample));

test('rounds: clear, repeat, steal, failed steal, end early', () => {
  assert.deepEqual(run('mango', 'butter chicken').scores, [100, 0]);
  assert.equal(run('mango', 'apple').round.misses, 0);
  assert.equal(run('mango', 'no', 'nah', 'nope').round.phase, 'steal');
  assert.deepEqual(run('mango', 'no', 'nah', 'nope', 'murgh makhani').scores, [0, 100]);
  assert.deepEqual(run('mango', 'no', 'nah', 'nope', 'zilch').scores, [60, 0]);
  const ended = endRound(run('mango'));
  assert.deepEqual([ended.scores, ended.turn, ended.round.phase], [[60, 0], 1, 'done']);
});
