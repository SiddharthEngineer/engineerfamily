import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { CATEGORIES, GROUPS } from './categories.js';
import { MAX_MISSES, activeTeam, buzzIn, endRound, guess, newGame, setControl, startRound } from './game.js';
import RumbleFinal, { FinalSetup } from './RumbleFinal.jsx';
import './rumble.css';

export const TITLE = 'Rangoli Rumble';
const SAVE_KEY = 'ef-rumble-v2';
const LEGACY_SAVE_KEY = 'ef-rumble-v1';

function load() {
  try {
    const saved = JSON.parse(localStorage.getItem(SAVE_KEY));
    if (saved?.names?.length === 2 && saved.scores?.length === 2 && saved.played
      && (!saved.round || CATEGORIES.some((c) => c.id === saved.round.id))) return saved;

    const legacy = JSON.parse(localStorage.getItem(LEGACY_SAVE_KEY));
    if (legacy?.names?.length === 2 && legacy.scores?.length === 2 && legacy.played) {
      return { ...newGame(legacy.names), scores: legacy.scores, played: legacy.played };
    }
  } catch {
    // Unreadable or blocked storage: start fresh.
  }
  return newGame();
}

let audio;
function play(kind) {
  const tunes = { buzz: [330], hit: [523, 659, 784], miss: [220, 165], win: [523, 659, 784, 1047] };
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

function Picker({ state, setState, reset }) {
  const [choosingFinal, setChoosingFinal] = useState(false);
  const playedCount = Object.keys(state.played).length;
  const [a, b] = state.scores;
  const over = playedCount === CATEGORIES.length;
  if (choosingFinal && a !== b) {
    return <FinalSetup state={state} setState={setState} close={() => setChoosingFinal(false)} />;
  }
  return (
    <>
      <p className="rumble-status" role="status">
        {over
          ? a === b ? "All rounds played. It's a tie!" : `${state.names[a > b ? 0 : 1]} wins the Rumble!`
          : `Round ${playedCount + 1} of ${CATEGORIES.length}. Pick a category.`}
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
          Pick a category, then buzz in. The first team gets the first guess. If it misses the top answer,
          the other team gets a guess and the higher-ranked answer takes control. If both teams miss,
          the first team keeps control. Three misses during play give the other team one guess to steal the pot.
          Every board has 100 points.
        </p>
      </details>
      <div className="rumble-actions">
        {playedCount > 0 && a !== b && (
          <button type="button" className="rumble-go"
            onClick={() => {
              if (over || window.confirm(`End regular play and send ${state.names[a > b ? 0 : 1]} to the final?`)) {
                setChoosingFinal(true);
              }
            }}>
            200-point final
          </button>
        )}
        <button type="button" className="rumble-quiet" onClick={reset}>New game</button>
      </div>
    </>
  );
}

function HostControls({ state, setState, clearUndo }) {
  const { names, scores, round } = state;
  const canControl = round && round.phase !== 'done';

  function updateScores(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const nextScores = ['score-0', 'score-1'].map((key) => Number(fields.get(key)));
    if (!nextScores.every((score) => Number.isSafeInteger(score) && score >= 0)) return;
    clearUndo?.();
    setState((s) => ({ ...s, scores: nextScores }));
  }

  return (
    <details className="rumble-host">
      <summary>Host controls</summary>
      {canControl && (
        <>
          <div className="rumble-actions">
            {names.map((name, team) => (
              <button key={team} type="button" className="rumble-quiet"
                onClick={() => {
                  clearUndo?.();
                  setState((s) => setControl(s, team));
                }}>
                Give control to {name}
              </button>
            ))}
          </div>
          <div className="rumble-actions">
            {names.map((name, team) => (
              <button key={team} type="button" className="rumble-quiet"
                onClick={() => {
                  if (!window.confirm(`End the round and award ${round.pot} points to ${name}?`)) return;
                  clearUndo?.();
                  setState((s) => endRound(s, team));
                }}>
                End round · award pot to {name}
              </button>
            ))}
          </div>
        </>
      )}
      <form className="rumble-score-edit" onSubmit={updateScores}>
        {names.map((name, team) => (
          <label key={team}>{name} total
            <input key={scores[team]} name={`score-${team}`} type="number" min="0" step="1" required
              max="99999" defaultValue={scores[team]} />
          </label>
        ))}
        <button type="submit" className="rumble-quiet">Save scores</button>
      </form>
    </details>
  );
}

function Buzzer({ names, onBuzz }) {
  useEffect(() => {
    function press(event) {
      if (event.repeat || event.altKey || event.ctrlKey || event.metaKey
        || event.target instanceof HTMLElement && (event.target.isContentEditable
          || event.target.closest('input, textarea, select'))) return;
      const team = ['ShiftLeft', 'ShiftRight'].indexOf(event.code);
      if (team < 0) return;
      event.preventDefault();
      onBuzz(team);
    }
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, [onBuzz]);

  return (
    <div className="rumble-buzzer">
      <p className="rumble-status" role="status">Buzz in for the first guess</p>
      <div className="rumble-buzzer-buttons">
        {names.map((name, team) => (
          <button key={team} type="button"
            onPointerDown={(event) => {
              if (event.button === 0) onBuzz(team);
            }}
            onClick={() => onBuzz(team)}>
            {name}
            <small>{team === 0 ? 'Left Shift' : 'Right Shift'}</small>
          </button>
        ))}
      </div>
    </div>
  );
}

function Board({ state, setState }) {
  const [text, setText] = useState('');
  const [previous, setPrevious] = useState(null);
  const input = useRef(null);
  const { round } = state;
  const category = CATEGORIES.find((c) => c.id === round.id);
  const done = round.phase === 'done';
  const waiting = round.phase === 'buzzer';
  const guessing = activeTeam(round);
  const lastBuzz = useRef(round.buzz);

  useEffect(() => {
    if (lastBuzz.current !== round.buzz && round.buzz !== null) play('buzz');
    lastBuzz.current = round.buzz;
  }, [round.buzz]);

  const submit = (event) => {
    event.preventDefault();
    if (!text.trim()) return;
    const next = guess(state, category, text);
    if (next === state) return;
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

      <ol className="rumble-board" style={{ '--board-rows': Math.ceil(category.answers.length / 2) }}>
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

      {waiting ? (
        <Buzzer names={state.names} onBuzz={(team) => setState((s) => buzzIn(s, team))} />
      ) : done ? (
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
              : round.phase === 'face-off'
                ? `${state.names[guessing]} buzzed first. Give the first answer.`
                : round.phase === 'reply'
                  ? `${state.names[guessing]}, give one answer to take control.`
                  : `${state.names[guessing]} has control. Type an answer.`}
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
        {waiting && (
          <button type="button" className="rumble-quiet"
            onClick={() => setState((s) => ({ ...s, round: null }))}>
            Back to categories
          </button>
        )}
      </div>
      <HostControls state={state} setState={setState} clearUndo={() => setPrevious(null)} />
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

  useEffect(() => {
    const previousTitle = document.title;
    document.title = TITLE;
    return () => { document.title = previousTitle; };
  }, []);

  const reset = () => {
    if (window.confirm('Start a new game? Scores go back to 0.')) setState((s) => newGame(s.names));
  };
  const { round, final } = state;
  const active = final ? final.team : activeTeam(round);
  return (
    <main className="page-shell rumble">
      <header className="rumble-head">
        <Link to="/games/">← Games</Link>
        <h1>{TITLE}</h1>
      </header>
      <Scores state={state} setState={setState} active={active} />
      {final ? (
        <RumbleFinal state={state} setState={setState} reset={reset} />
      ) : round ? (
        <Board key={round.id} state={state} setState={setState} />
      ) : (
        <>
          <Picker state={state} setState={setState} reset={reset} />
          <HostControls state={state} setState={setState} />
        </>
      )}
    </main>
  );
}
