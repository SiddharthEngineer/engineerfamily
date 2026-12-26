// Round rules as plain functions on a plain state object, which the page keeps in localStorage.
import { findAnswer } from './match.js';

export const MAX_MISSES = 3;

export const newGame = (names = ['Team Marigold', 'Team Peacock']) => ({
  names,
  scores: [0, 0],
  played: {},
  turn: 0,
  round: null,
});

export function startRound(state, category) {
  return {
    ...state,
    round: {
      id: category.id, team: state.turn, phase: 'play', found: [], misses: 0, pot: 0, winner: null, note: null,
    },
  };
}

function finish(state, round, winner, note) {
  const scores = state.scores.map((score, i) => (i === winner ? score + round.pot : score));
  return {
    ...state,
    scores,
    played: { ...state.played, [round.id]: { team: winner, points: round.pot } },
    turn: 1 - state.turn,
    round: { ...round, phase: 'done', winner, note },
  };
}

export function guess(state, category, text) {
  const { round } = state;
  if (!round || round.phase === 'done' || !text.trim()) return state;
  const index = findAnswer(text, category.answers);

  if (round.found.includes(index)) {
    return { ...state, round: { ...round, note: { kind: 'again', text: `“${text.trim()}” is already on the board` } } };
  }

  if (index >= 0) {
    const answer = category.answers[index];
    const next = { ...round, found: [...round.found, index], pot: round.pot + answer.points };
    const note = { kind: 'hit', text: `${answer.text}! +${answer.points}` };
    if (round.phase === 'steal') return finish(state, next, 1 - round.team, note);
    if (next.found.length === category.answers.length) return finish(state, next, round.team, note);
    return { ...state, round: { ...next, note } };
  }

  const note = { kind: 'miss', text: `“${text.trim()}” isn't on the board` };
  if (round.phase === 'steal') return finish(state, round, round.team, note);
  const misses = round.misses + 1;
  return { ...state, round: { ...round, misses, phase: misses >= MAX_MISSES ? 'steal' : 'play', note } };
}

/** Ends the round early; the team that was playing keeps what it found. */
export const endRound = (state) =>
  finish(state, state.round, state.round.team, { kind: 'end', text: 'Round over. Here is the full board.' });
