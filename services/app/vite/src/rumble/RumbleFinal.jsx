import { useEffect, useState } from 'react';
import { FINAL_SECONDS, FINAL_TARGET, scoreRun, startFinal } from './final.js';
import packs from './data/final.json';

export function FinalSetup({ state, setState, close }) {
  const team = state.scores[0] > state.scores[1] ? 0 : 1;

  function submit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const pack = packs.find(({ id }) => id === fields.get('pack'));
    const players = [fields.get('first'), fields.get('second')];
    setState((s) => startFinal(s, pack, players));
  }

  return (
    <section className="rumble-final">
      <h2>{state.names[team]} · 200-point final</h2>
      <p>Pick two players and a question set. Each player answers the same five questions. Reach {FINAL_TARGET} points together.</p>
      <form className="rumble-fields" onSubmit={submit}>
        <label>Question set
          <select name="pack">{packs.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}</select>
        </label>
        <label>First player<input name="first" required pattern=".*\S.*" maxLength={24} /></label>
        <label>Second player<input name="second" required pattern=".*\S.*" maxLength={24} /></label>
        <div className="rumble-actions">
          <button type="submit" className="rumble-go">Set up final</button>
          <button type="button" className="rumble-quiet" onClick={close}>Back to categories</button>
        </div>
      </form>
    </section>
  );
}

function Results({ final, pack, reset }) {
  const totals = final.runs.map((run) => run.reduce((sum, answer) => sum + answer.points, 0));
  const total = totals[0] + totals[1];
  return (
    <section className="rumble-final">
      <h2>{total >= FINAL_TARGET ? 'Final won!' : 'Final complete'} · {total} / {FINAL_TARGET} points</h2>
      <div className="rumble-final-results">
        <table>
          <thead><tr><th scope="col">Question</th>
            {final.players.map((name, i) => <th key={i} scope="col">{name}</th>)}
          </tr></thead>
          <tbody>{pack.questions.map(({ question }, i) => (
            <tr key={question}>
              <th scope="row">{question}</th>
              {final.runs.map((run, j) => {
                const { text, answer, points, duplicate } = run[i];
                return <td key={j}>{text || 'Pass'} · <strong>{points}</strong>
                  {duplicate && <small>Duplicate</small>}
                  {answer && answer.toLowerCase() !== text.toLowerCase() && <small>{answer}</small>}
                </td>;
              })}
            </tr>
          ))}</tbody>
          <tfoot><tr><th scope="row">Total</th>{totals.map((points, i) => <td key={i}><strong>{points}</strong></td>)}</tr></tfoot>
        </table>
      </div>
      <button type="button" className="rumble-quiet" onClick={reset}>New game</button>
    </section>
  );
}

function lockRun(state, pack, deadline) {
  const { final } = state;
  if (final?.deadline !== deadline) return state;
  const run = scoreRun(pack, final.draft, final.runs[0]);
  return {
    ...state,
    final: { ...final, deadline: null, runs: [...final.runs, run], draft: pack.questions.map(() => '') },
  };
}

export default function RumbleFinal({ state, setState, reset }) {
  const { final } = state;
  const pack = packs.find(({ id }) => id === final.pack);
  const player = final.runs.length;
  const [now, setNow] = useState(Date.now);
  const remaining = final.deadline ? Math.max(0, Math.ceil((final.deadline - now) / 1000)) : 0;
  const preview = final.deadline && player === 1 ? scoreRun(pack, final.draft, final.runs[0]) : [];
  const hasDuplicate = preview.some((entry) => entry.duplicate);

  useEffect(() => {
    if (!final.deadline) return undefined;
    const advanceClock = () => {
      const currentTime = Date.now();
      setNow(currentTime);
      if (currentTime < final.deadline) return;
      setState((s) => lockRun(s, pack, final.deadline));
    };
    advanceClock();
    const timer = window.setInterval(advanceClock, 200);
    return () => window.clearInterval(timer);
  }, [final.deadline, pack, setState]);

  function begin() {
    const start = Date.now();
    const deadline = start + FINAL_SECONDS[player] * 1000;
    setNow(start);
    setState((s) => s.final === final ? { ...s, final: { ...final, deadline } } : s);
  }

  function submit(event) {
    event.preventDefault();
    if (hasDuplicate) return;
    setState((s) => lockRun(s, pack, final.deadline));
  }

  if (player === 2) return <Results final={final} pack={pack} reset={reset} />;

  return (
    <section className="rumble-final">
      <h2>{pack.name} · {final.players[player]} (player {player + 1} of 2)</h2>
      {final.deadline ? (
        <form key={player} className="rumble-fields" onSubmit={submit}>
          <p className="rumble-clock" role="timer">{remaining}s</p>
          <p>Type an answer for each question. Leave a blank to pass.</p>
          {pack.questions.map(({ question }, i) => (
            <label key={question}>{i + 1}. {question}
              <input autoFocus={i === 0} value={final.draft[i]} autoComplete="off" maxLength={60}
                aria-invalid={preview[i]?.duplicate || undefined}
                onChange={(event) => {
                  const value = event.target.value;
                  const typedAt = Date.now();
                  setState((s) => {
                    if (s.final?.deadline !== final.deadline || typedAt >= s.final.deadline) return s;
                    const draft = s.final.draft.map((text, j) => i === j ? value : text);
                    return { ...s, final: { ...s.final, draft } };
                  });
                }} />
              {preview[i]?.duplicate && <small role="status">That answer is taken. Try another or leave it blank.</small>}
            </label>
          ))}
          <button type="submit" className="rumble-go" disabled={hasDuplicate}>Lock in answers</button>
        </form>
      ) : (
        <>
          <p>{player === 0
            ? `Ask ${final.players[1]} to step away while ${final.players[0]} answers.`
            : `${final.players[0]}'s answers are locked. Bring ${final.players[1]} back to play.`}</p>
          <button type="button" className="rumble-go" onClick={begin}>
            Start {final.players[player]}’s {FINAL_SECONDS[player]} seconds
          </button>
          <div className="rumble-actions">
            <button type="button" className="rumble-quiet"
              onClick={() => window.confirm('Leave the final and discard any final answers?')
                && setState((s) => ({ ...s, final: null }))}>
              Back to categories
            </button>
          </div>
        </>
      )}
    </section>
  );
}
