import { findAnswer, normalize } from './match.js';

export const FINAL_TARGET = 200;
export const FINAL_SECONDS = [20, 25];

export function startFinal(state, pack, players) {
  const names = players.map((name) => name.trim());
  if (state.round || state.final || state.scores[0] === state.scores[1] || !names.every(Boolean)) return state;
  return {
    ...state,
    final: {
      team: state.scores[0] > state.scores[1] ? 0 : 1,
      pack: pack.id,
      players: names,
      runs: [],
      draft: pack.questions.map(() => ''),
      deadline: null,
    },
  };
}

export function scoreRun(pack, entries, earlier = []) {
  return pack.questions.map(({ answers }, i) => {
    const text = entries[i].trim();
    const index = findAnswer(text, answers);
    const duplicate = Boolean(text && earlier[i]?.text && (
      (index >= 0 && findAnswer(earlier[i].text, answers) === index)
      || (normalize(text) && normalize(text) === normalize(earlier[i].text))
    ));
    const answer = duplicate ? null : answers[index];
    return { text, duplicate, answer: answer?.text ?? '', points: answer?.points ?? 0 };
  });
}
