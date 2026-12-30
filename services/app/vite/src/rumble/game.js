import { findAnswer } from './match.js';

export const MAX_MISSES = 3;

export const newGame = (names = ['Team Marigold', 'Team Peacock']) => ({
  names,
  scores: [0, 0],
  played: {},
  round: null,
  final: null,
});

export function startRound(state, category) {
  if (state.round || state.final || state.played[category.id]) return state;
  return {
    ...state,
    round: {
      id: category.id, team: null, phase: 'buzzer', buzz: null, firstRank: null,
      found: [], misses: 0, pot: 0, winner: null, note: null,
    },
  };
}

export function buzzIn(state, team) {
  if (state.round?.phase !== 'buzzer') return state;
  return {
    ...state,
    round: { ...state.round, team, buzz: team, phase: 'face-off', note: null },
  };
}

export function setControl(state, team) {
  const { round } = state;
  if (!round || round.phase === 'done') return state;
  return { ...state, round: { ...round, team, phase: 'play', misses: 0, note: null } };
}

export function activeTeam(round) {
  if (!round) return null;
  if (round.phase === 'done') return round.winner;
  if (round.phase === 'steal') return 1 - round.team;
  if (round.phase === 'reply') return 1 - round.buzz;
  return round.team;
}

function finish(state, round, winner, note) {
  return {
    ...state,
    scores: state.scores.map((score, i) => (i === winner ? score + round.pot : score)),
    played: { ...state.played, [round.id]: { team: winner, points: round.pot } },
    round: { ...round, phase: 'done', winner, note },
  };
}

export function guess(state, category, text) {
  const { round } = state;
  if (!round || round.id !== category.id || round.phase === 'buzzer' || round.phase === 'done' || !text.trim()) {
    return state;
  }
  const index = findAnswer(text, category.answers);
  if (round.found.includes(index)) {
    return { ...state, round: { ...round, note: { kind: 'again', text: `“${text.trim()}” is already on the board` } } };
  }

  const answer = category.answers[index];
  const note = answer
    ? { kind: 'hit', text: `${answer.text}! +${answer.points}` }
    : { kind: 'miss', text: `“${text.trim()}” isn't on the board` };
  const next = answer
    ? { ...round, found: [...round.found, index], pot: round.pot + answer.points, note }
    : { ...round, note };

  if (round.phase === 'face-off') {
    return { ...state, round: { ...next, firstRank: index, phase: index === 0 ? 'play' : 'reply' } };
  }
  if (round.phase === 'reply') {
    const replyWins = index >= 0 && (round.firstRank < 0 || index < round.firstRank);
    const team = replyWins ? 1 - round.buzz : round.buzz;
    if (next.found.length === category.answers.length) return finish(state, next, team, note);
    return { ...state, round: { ...next, team, phase: 'play' } };
  }
  if (round.phase === 'steal') return finish(state, next, answer ? 1 - round.team : round.team, note);
  if (next.found.length === category.answers.length) return finish(state, next, round.team, note);
  if (answer) return { ...state, round: next };

  const misses = round.misses + 1;
  return { ...state, round: { ...next, misses, phase: misses >= MAX_MISSES ? 'steal' : 'play' } };
}

export function endRound(state, winner) {
  if (!state.round || state.round.phase === 'done' || (winner !== 0 && winner !== 1)) return state;
  return finish(state, state.round, winner, { kind: 'end', text: 'Round over. Here is the full board.' });
}
