import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { CATEGORIES, GROUPS } from './categories.js';
import { MAX_MISSES, endRound, guess, newGame, startRound } from './game.js';
import './rumble.css';

export const TITLE = 'Engineer Family Rumble';
const SAVE_KEY = 'ef-rumble-v1';

function load() {
  try {
    const saved = JSON.parse(localStorage.getItem(SAVE_KEY));
    if (saved?.names?.length === 2 && saved.scores?.length === 2 && saved.played
      && (!saved.round || CATEGORIES.some((c) => c.id === saved.round.id))) return saved;
  } catch {
    // Unreadable or blocked storage: start fresh.
  }
  return newGame();
}

let audio;
function play(kind) {
  const tunes = { hit: [523, 659, 784], miss: [220, 165], win: [523, 659, 784, 1047] };
  if (!tunes[kind]) return;
  try {
    audio ??= new AudioContext();
    audio.resume();
    tunes[kind].forEach((pitch, i) => {
      const start = audio.currentTime + i * 0.11;
      const osc = audio.createOscillator();
      const gain = audio.createGain();
      osc.type = 'triangle';
      osc.frequency.value = pitch;
      gain.gain.setValueAtTime(0.18, start);
      gain.gain.exponentialRampToValueAtTime(0.001, start + 0.28);
      osc.connect(gain).connect(audio.destination);
      osc.start(start);
      osc.stop(start + 0.3);
    });
  } catch {
    // No audio on this device: the game works without it.
  }
}

function Diya({ lit }) {
  return (
    <svg className={lit ? 'rumble-diya lit' : 'rumble-diya'} viewBox="0 0 48 48" aria-hidden="true">
      <path className="flame" d="M24 4c6 8 8 12 8 16a8 8 0 0 1-16 0c0-4 2-8 8-16z" />
      <path className="bowl" d="M4 28h40c-2 10-10 16-20 16S6 38 4 28z" />
    </svg>
  );
}

function Scores({ state, setState, active }) {
  return (
    <div className="rumble-scores">
      {state.names.map((name, i) => (
        <div key={i} className={`rumble-team team-${i}${active === i ? ' active' : ''}`}>
          <input
            aria-label={`Team ${i + 1} name`}
            value={name}
            maxLength={24}
            onChange={(e) => setState((s) => ({ ...s, names: s.names.map((n, j) => (j === i ? e.target.value : n)) }))}
          />
          <strong data-testid={`score-${i}`}>{state.scores[i]}</strong>
        </div>
      ))}
    </div>
  );
}

function Picker({ state, setState }) {
  const playedCount = Object.keys(state.played).length;
  const [a, b] = state.scores;
  const over = playedCount === CATEGORIES.length;
  const reset = () => {
    if (window.confirm('Start a new game? Scores go back to 0.')) setState((s) => newGame(s.names));
  };
  return (
    <>
      <p className="rumble-status" role="status">
        {over
          ? a === b ? "All 15 rounds done: it's a tie!" : `${state.names[a > b ? 0 : 1]} wins the Rumble!`
          : `Round ${playedCount + 1} of ${CATEGORIES.length}. ${state.names[state.turn]}, pick a category.`}
      </p>
      {GROUPS.map((group) => (
        <section key={group.name}>
          <h2>{group.name}</h2>
          <div className="rumble-grid">
            {group.categories.map((category) => {
              const result = state.played[category.id];
              return (
                <button key={category.id} type="button" className="rumble-pick" disabled={Boolean(result)}
                  onClick={() => setState((s) => startRound(s, category))}>
                  <span aria-hidden="true">{category.emoji}</span>
                  {category.name}
                  {result && <small>{state.names[result.team]} +{result.points}</small>}
                </button>
              );
            })}
          </div>
        </section>
      ))}
      <details className="rumble-help">
        <summary>How to play</summary>
        <p>
          One team picks a category and types guesses for the hidden answers. Every board adds up to 100 points. Three
          misses put out all three diyas, and the other team gets one guess to steal the points.
        </p>
      </details>
      <button type="button" className="rumble-quiet" onClick={reset}>New game</button>
    </>
  );
}

function Board({ state, setState }) {
  const [text, setText] = useState('');
  const [previous, setPrevious] = useState(null);
  const input = useRef(null);
  const { round } = state;
  const category = CATEGORIES.find((c) => c.id === round.id);
  const done = round.phase === 'done';
  const guessing = round.phase === 'steal' ? 1 - round.team : round.team;

  const submit = (event) => {
    event.preventDefault();
    if (!text.trim()) return;
    const next = guess(state, category, text);
    play(next.round.phase === 'done' && next.round.note.kind === 'hit' ? 'win' : next.round.note.kind);
    setPrevious(next.round.note.kind === 'miss' ? state : null);
    setState(next);
    setText('');
    input.current?.focus();
  };

  return (
    <>
      <div className="rumble-question">
        <span aria-hidden="true">{category.emoji}</span>
        <h2>{category.question}</h2>
      </div>

      <ol className="rumble-board">
        {category.answers.map((answer, i) => {
          const found = round.found.includes(i);
          const open = found || done;
          return (
            <li key={answer.text} className={`rumble-answer${found ? ' found' : ''}${open ? ' open' : ''}`}>
              <span className="rumble-number">{i + 1}</span>
              <span className="rumble-text">{open ? answer.text : <span className="users-sr">Hidden</span>}</span>
              {open && <b>{answer.points}</b>}
            </li>
          );
        })}
      </ol>

      <div className="rumble-meter">
        <span role="img" aria-label={`${MAX_MISSES - round.misses} misses left`}>
          {Array.from({ length: MAX_MISSES }, (_, i) => <Diya key={i} lit={i < MAX_MISSES - round.misses} />)}
        </span>
        <span>This round: <strong data-testid="pot">{round.pot}</strong></span>
      </div>

      <p className={`rumble-note ${round.note?.kind ?? ''}`} role="status">{round.note?.text ?? ' '}</p>

      {done ? (
        <div className="rumble-done">
          <p>{state.names[round.winner]} banks {round.pot} points.</p>
          <button type="button" className="rumble-go" autoFocus
            onClick={() => setState((s) => ({ ...s, round: null }))}>
            Next category
          </button>
        </div>
      ) : (
        <form className="rumble-form" onSubmit={submit}>
          <label htmlFor="rumble-guess">
            {round.phase === 'steal'
              ? `${state.names[guessing]}: one guess to steal ${round.pot} points`
              : `${state.names[guessing]}, type an answer`}
          </label>
          <div>
            <input id="rumble-guess" ref={input} value={text} onChange={(e) => setText(e.target.value)} autoFocus
              autoComplete="off" autoCorrect="off" spellCheck="false" enterKeyHint="go" maxLength={60} />
            <button type="submit" className="rumble-go">Guess</button>
          </div>
        </form>
      )}

      <div className="rumble-actions">
        {previous && (
          <button type="button" className="rumble-quiet"
            onClick={() => { setState((s) => ({ ...previous, names: s.names })); setPrevious(null); }}>
            Undo that miss
          </button>
        )}
        {!done && round.found.length === 0 && round.misses === 0 && (
          <>
            <button type="button" className="rumble-quiet"
              onClick={() => setState((s) => ({ ...s, round: { ...s.round, team: 1 - s.round.team } }))}>
              Other team plays
            </button>
            <button type="button" className="rumble-quiet" onClick={() => setState((s) => ({ ...s, round: null }))}>
              Back to categories
            </button>
          </>
        )}
        {!done && (
          <button type="button" className="rumble-quiet"
            onClick={() => window.confirm('End this round and show every answer?') && setState(endRound)}>
            End round
          </button>
        )}
      </div>
    </>
  );
}

export default function RumblePage() {
  const [state, setState] = useState(load);
  useEffect(() => {
    try {
      localStorage.setItem(SAVE_KEY, JSON.stringify(state));
    } catch {
      // Storage blocked: the game still works until the page closes.
    }
  }, [state]);

  const { round } = state;
  const active = !round ? state.turn : round.phase === 'done' ? round.winner
    : round.phase === 'steal' ? 1 - round.team : round.team;
  return (
    <main className="page-shell rumble">
      <header className="rumble-head">
        <Link to="/games/">← Games</Link>
        <h1>{TITLE}</h1>
      </header>
      <Scores state={state} setState={setState} active={active} />
      {round ? <Board key={round.id} state={state} setState={setState} /> : <Picker state={state} setState={setState} />}
    </main>
  );
}
