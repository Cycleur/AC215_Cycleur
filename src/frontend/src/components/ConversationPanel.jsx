'use client';
// The conversation, in a floating panel next to the sidebar: plain text on frosted white, with no bubbles or boxes.
// It holds what you asked, the thinking while routes are planned (collapsible, like a reasoning trace), the result in
// words, and the follow-up questions and answers. New lines rise in with a spring. Under each message, a row of small
// actions (copy, quote into the message box, retry), shown on hover and always on the latest reply.
// What the app says by itself is fixed text (lib/conversation.mjs): the replies while the points are set up, the round of
// questions for a ride back to the start (each pick adds the rider's answer and a new card, and an earlier card can still be
// picked again), the guide once the shortest route is in, the choice card for a change to the routes when none is ticked,
// and the Next line under the newest reply: what to do now.
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { Icon, Spinner } from './icons';
import { ROUTE_LABELS } from './palette';
import { askedOf, isLoopResult, labelsFor, lineage, originLabel, promptOf, recap, restoreNote, withoutPlainLoop } from '@/lib/versions.mjs';
import { LOOP_ASK, LOOP_LENGTH_ASK, LOOP_PICKS, LOOP_PRESETS, TICK_TEXT, loopRange } from '@/lib/conversation.mjs';
import { LOOP_DEFAULT_KM, LOOP_MAX_KM, LOOP_MIN_KM, hasLength } from '@/lib/ride-points.mjs';
import { rideTime, routeDetails, whyRoute } from '@/lib/route-words.mjs';
import { useRouteColours } from './routeColours';
import MemoryCard from '@/components/MemoryCard';
import { plainText } from '@/lib/advisor.mjs';
import { track } from '@/lib/analytics';
import { usePrivacy } from './PrivacyProvider';

const pretty = name => name.replace(/_/g, ' ');
const pct = value => `${Math.round(value * 100)}%`;
const km = metres => `${(metres / 1000).toFixed(1)} km`;
const signed = value => `${value > 0 ? '+' : '−'}${Math.abs(value).toFixed(2)}`;

function list(parts) {
    return parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}` : parts[0];
}

// What Gemini understood, in words: "more tree canopy, less traffic"
function wishes(weights) {
    return list([...weights].sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight)).slice(0, 4)
        .map(w => `${w.weight > 0 ? 'more' : 'less'} ${pretty(w.dimension)}`));
}

// The thinking steps so far, each with a stable key so a line keeps its place while its text updates
// loop: a loop of a length (no place to pass), whose first route is the plain loop rather than the shortest ride
// hidePlain: the plain loop is not shown (a loop of a length): only the places around the start are told
function thinkingSteps({ plan, understood, progress, expand, result, running, photo, loop = false, hidePlain = false }) {
    const steps = [];
    const refine = result?.refine;
    if (plan && !refine) {
        steps.push({ key: 'plan', text: loop && hidePlain ? `Found ${plan.cells.length} places around your start to look at.`
            : `Found ${loop ? 'a plain loop' : 'the shortest route'}: ${km(plan.shortest.distance_m)} on bike-friendly roads, with ${plan.cells.length} places around it to look at.` });
    }
    if (understood) {
        const weights = [...(understood.weights || [])].sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight));
        steps.push({
            key: 'wish',
            text: weights.length ? `You want ${wishes(weights)}.` : `No clear wish found in your ${photo ? (photo === 'only' ? 'photo' : 'words or photo') : 'words'}, so only the shortest route can be offered.`,
            // What Gemini returned: a weight per quality (−1 avoid … +1 seek), how strongly the ride should follow them,
            // and any must-haves
            scores: weights.length ? [
                ...weights.map(w => [pretty(w.dimension), signed(w.weight)]),
                ...(understood.intensity !== undefined ? [['strength of the wish', understood.intensity.toFixed(2)]] : []),
                ...(understood.must_have?.length ? [['must have', understood.must_have.map(pretty).join(', ')]] : []),
            ] : null,
            note: understood.used_fallback ? 'Gemini was not reachable, so a simple keyword reader filled in.' : '',
        });
    } else if (running) steps.push({ key: 'wish', text: 'Reading your description…', live: true });
    if (refine) {
        const unsupported = refine.unsupported?.length ? ` I cannot change ${list(refine.unsupported)} yet.` : '';
        steps.push({ key: 'compare', text: `Kept to your route (${km(refine.original_m)}) and looked for ways that fit better, up to ${km(refine.limit_m)} long: compared ${result.candidates.length} routes.${unsupported}` });
        return steps;
    }
    if (understood && progress.total > 0) {
        const busy = running && progress.done < progress.total;
        steps.push({ key: 'scan', text: `Reading the satellite images of every place around ${loop && hidePlain ? 'your start' : 'the route'}: ${Math.min(progress.done, progress.total)} of ${progress.total}.`, live: busy });
    }
    if (expand) steps.push({ key: 'wider', text: `Looking further, allowing routes up to ${pct(expand.max_detour)} longer to find more options.` });
    if (result) steps.push({ key: 'compare', text: `Compared ${result.candidates.length} candidate routes and kept ${(hidePlain ? withoutPlainLoop(result) : result.routes).length} that differ.` });
    else if (running && understood && progress.total > 0 && progress.done >= progress.total) steps.push({ key: 'compare', text: 'Weighing length against how well each road fits…', live: true });
    return steps;
}

// The result of a turn in a few lines of text: kept in the history when the ride is described again
export function resultSummary(result) {
    const labels = labelsFor(result, ROUTE_LABELS);
    const shortest = result.routes.find(r => r.kind === 'shortest');
    const best = result.routes.find(r => r.kind === result.recommended) || shortest;
    const lead = result.refine
        ? `I changed your route into ${result.routes.length - 1} option${result.routes.length > 2 ? 's' : ''}.`
        : `I found ${result.routes.length} route${result.routes.length > 1 ? 's' : ''}.`;
    const why = r => whyRoute(r, shortest, result.weights, { refine: !!result.refine, loop: isLoopResult(result) });
    return [
        `${lead} ${labels[best.kind]}: ${km(best.distance_m)}, about ${rideTime(best.distance_m)}. ${why(best)}`,
        ...result.routes.map(r => `- ${labels[r.kind]}: ${km(r.distance_m)} · ${rideTime(r.distance_m)}. ${why(r)}`),
    ].join('\n');
}

// Copy / quote / retry under a message
// Thumbs for an advisor's answer. Only the rating is sent, never the answer, so they show only while analytics are allowed.
function Feedback() {
    const [rating, setRating] = useState(null);
    if (!usePrivacy()?.analyticsOn) return null;
    const rate = value => { if (!rating) { setRating(value); track('assistant_feedback', { rating: value }); } };
    return [['up', 'Good answer', 'thumbUp'], ['down', 'Bad answer', 'thumbDown']].map(([value, label, icon]) => (
        <button key={value} type="button" className={rating === value ? 'on' : ''} aria-pressed={rating === value} disabled={!!rating && rating !== value}
            onClick={() => rate(value)} aria-label={label} title={rating === value ? 'Thanks for telling us' : label}>
            <Icon name={icon} size={15} />
        </button>
    ));
}

function Actions({ text, onQuote, onRetry, retryLabel = 'Retry', always, feedback }) {
    const [copied, setCopied] = useState(false);
    useEffect(() => {
        if (!copied) return undefined;
        const t = setTimeout(() => setCopied(false), 1500);
        return () => clearTimeout(t);
    }, [copied]);
    async function copy() {
        try { await navigator.clipboard.writeText(text); setCopied(true); } catch { /* clipboard blocked */ }
    }
    return (
        <div className={always ? 'msg-actions always' : 'msg-actions'}>
            <button type="button" onClick={copy} aria-label={copied ? 'Copied' : 'Copy'} title={copied ? 'Copied' : 'Copy'}>
                <Icon name={copied ? 'check' : 'copy'} size={15} />
            </button>
            {onQuote && (
                <button type="button" onClick={() => onQuote(text)} aria-label="Quote in your message" title="Quote">
                    <Icon name="quote" size={15} />
                </button>
            )}
            {onRetry && (
                <button type="button" onClick={onRetry} aria-label={retryLabel} title={retryLabel}>
                    <Icon name="retry" size={15} />
                </button>
            )}
            {feedback && <Feedback />}
        </div>
    );
}

function Thinking({ running, steps, seconds }) {
    const [open, setOpen] = useState(true);
    useEffect(() => { setOpen(running); }, [running]);
    return (
        <section className="think rise">
            <button type="button" className="think-head" aria-expanded={open} onClick={() => setOpen(o => !o)}>
                {running ? <><Spinner /><span className="shimmer">Thinking</span></> : <span>Thought for {seconds}s</span>}
                <Icon name="chevron" size={14} />
            </button>
            <div className="think-body" data-open={open}>
                <ol>
                    {steps.map(step => (
                        <li key={step.key} className="rise">
                            <span className={step.live ? 'shimmer' : undefined}>{step.text}</span>
                            {step.scores && (
                                <dl className="scores">
                                    {step.scores.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
                                </dl>
                            )}
                            {step.note && <small>{step.note}</small>}
                        </li>
                    ))}
                </ol>
            </div>
        </section>
    );
}

// The versions this one came from, as chips under its routes ("Built from v1 → v2 → v3 now"). A chip shows that version
// on the map (pressed again: back to the latest); the message it was asked with appears under the chips, and under that
// which version is on the map (note). The last chip is this version, and shows what was asked for it.
function Lineage({ trail, current, viewing, onView, prompt, note }) {
    const [own, setOwn] = useState(false);
    const open = trail.find(v => v.id === viewing?.id);
    const said = open && note ? { name: open.name, text: prompt(open) } : !viewing && own ? { name: current.name, text: prompt(current) } : null;
    return (
        <div className="lineage">
            <div className="lineage-row" role="group" aria-label="Versions this one came from">
                <span className="lineage-label">Built from</span>
                {trail.map(v => (
                    <Fragment key={v.id}>
                        <button type="button" className="lineage-chip" aria-pressed={viewing?.id === v.id}
                            title={viewing?.id === v.id ? 'Back to the latest' : `Show ${v.name} on the map`}
                            onClick={() => { setOwn(false); onView(viewing?.id === v.id ? null : v.id); }}>{v.name}</button>
                        <span className="lineage-arrow" aria-hidden="true">→</span>
                    </Fragment>
                ))}
                {/* this version: back to it from any earlier one on the map (shown from here or from the conversation) */}
                <button type="button" className="lineage-chip now" aria-pressed={!viewing && own} title={viewing ? 'Back to the latest' : undefined}
                    onClick={() => { if (viewing) { onView(null); setOwn(true); } else setOwn(o => !o); }}>{current.name} now</button>
            </div>
            {said && <p key={said.name} className="lineage-prompt"><b>{said.name}</b> {said.text}</p>}
            {open && note}
        </div>
    );
}

// The result in words: how many routes, then the routes as a list. Each row has its length, about how long it takes and
// one sentence on why it is offered; a click shows it on the map and opens its details under it (a second click closes
// them). With the pointer over a row (and on the selected one) the row lifts into a card and its tick flows out of the
// card's right end as a drop, as on the map's route card (the same "goo" filter): it makes the conversation about that route.
function Result({ result, selected, chosen, onSelect, onChoose, mobile = false, onQuote, onRetry, latest, points, lineage: trail }) {
    const labels = labelsFor(result, ROUTE_LABELS);
    const refine = result.refine;
    const shortest = result.routes.find(r => r.kind === 'shortest');
    const loop = isLoopResult(result);           // its first route is the plain loop, not the shortest ride
    // A loop of a length: the plain loop is not shown (withoutPlainLoop), so the routes are told by what they pass, not by
    // how they differ from it
    const routes = withoutPlainLoop(result);
    const plainHidden = routes !== result.routes;
    const noBetter = !refine && result.weights.length > 0 && !result.improved;
    const colours = useRouteColours().ui;
    const [open, setOpen] = useState(null);
    useEffect(() => { setOpen(null); }, [result]);
    // On a phone the cards are side by side: the selected one (a tap on it, or on its line on the map) slides to the middle
    const cards = useRef(null);
    useEffect(() => {
        const list = cards.current, card = list?.querySelector(`li[data-kind="${selected}"]`);
        if (!mobile || !card) return;
        const box = list.getBoundingClientRect(), at = card.getBoundingClientRect();
        const left = list.scrollLeft + at.left - box.left - (list.clientWidth - at.width) / 2;
        list.scrollTo({ left: Math.max(0, left), behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    }, [selected, mobile]);
    let i = 0;
    const rise = () => ({ '--i': i++ });
    const why = r => whyRoute(r, shortest, result.weights, { refine: !!refine, loop, hideBase: plainHidden });

    const options = result.routes.length - 1;
    const lead = refine
        ? `I changed your route${options > 1 ? ' two ways: a small change and a bigger one' : ''}.`
        : plainHidden ? `I found ${routes.length} loop${routes.length > 1 ? 's' : ''} for you.`
            : `I found ${result.routes.length} route${result.routes.length > 1 ? 's' : ''}.`;
    const unsupported = refine?.unsupported?.length ? `I cannot change ${list(refine.unsupported)} yet, only the scenery and the length, so I left that out.` : '';
    const nothingBetter = !noBetter ? '' : plainHidden ? 'None of them fits your ride much better than a plain loop would, so they simply take different streets.'
        : `No route a little longer fits your ride better than the ${loop ? 'plain loop' : 'shortest one'}, so the others simply take different streets.`;
    const recapped = recap(points, result);
    const plain = [
        recapped, lead, unsupported, nothingBetter,
        ...routes.map(r => `${labels[r.kind]}: ${km(r.distance_m)} · ${rideTime(r.distance_m)}. ${why(r)}`),
    ].filter(Boolean).join('\n');

    return (
        <section className="result msg">
            {recapped && <p className="recap rise" style={rise()}>{recapped}</p>}
            <p className="rise" style={rise()}>{lead}</p>
            {unsupported && <p className="rise" style={rise()}>{unsupported}</p>}
            {nothingBetter && <p className="rise" style={rise()}>{nothingBetter}</p>}
            <ul className="route-list rise" style={rise()} ref={cards}>
                {routes.map(r => {
                    if (mobile) return <li key={r.kind} data-kind={r.kind} data-selected={r.kind === selected || undefined}>
                        <button type="button" aria-pressed={r.kind === selected} onClick={() => onSelect(r.kind)}>
                            <span className={r.kind === 'shortest' ? 'route-name dashed' : 'route-name'} style={{ '--c': colours[r.kind] }}>{labels[r.kind]}</span>
                            <span>{km(r.distance_m)} · {rideTime(r.distance_m)}</span>
                            <span className="mobile-route-why">{why(r)}</span>
                        </button>
                        {onChoose && <button type="button" className="mobile-route-choose" aria-pressed={chosen === r.kind}
                            onClick={() => onChoose(r.kind)}>{chosen === r.kind ? 'Unchoose route' : 'Choose this route'}</button>}
                    </li>;
                    const name = labels[r.kind], isOpen = open === r.kind, ticked = chosen === r.kind;
                    return (
                        <li key={r.kind} className="route-row" data-kind={r.kind} data-selected={r.kind === selected || undefined} data-open={isOpen || undefined}
                            data-ticked={ticked || undefined} data-tick={onChoose ? '' : undefined} style={{ '--c': colours[r.kind] }}>
                            <div className="rr-shadow" aria-hidden="true">
                                <div className="rr-goo"><span className="rr-blob rr-card" />{onChoose && <span className="rr-blob rr-dot" />}</div>
                            </div>
                            <button type="button" className="route-main" aria-pressed={r.kind === selected} aria-expanded={isOpen}
                                onClick={() => { onSelect(r.kind); setOpen(isOpen ? null : r.kind); }}>
                                <span className="route-head">
                                    <span className={r.kind === 'shortest' ? 'route-name dashed' : 'route-name'}>{name}</span>
                                    <span className="route-size">{km(r.distance_m)} · {rideTime(r.distance_m)}</span>
                                </span>
                                <span className="route-why">{why(r)}</span>
                                <span className="route-details" aria-hidden={!isOpen}>
                                    <span>{routeDetails(r, shortest, result.weights, { refine: !!refine, loop, hideBase: plainHidden }).map(line => <span key={line}>{line}</span>)}</span>
                                </span>
                            </button>
                            {onChoose && (
                                <button type="button" className="route-tick" aria-pressed={ticked}
                                    aria-label={ticked ? `Untick the ${name} route` : `Tick the ${name} route`}
                                    title={ticked ? 'Ticked: the conversation is about this route' : 'Tick this route to ask about it or fine-tune it'}
                                    onClick={() => onChoose(r.kind)}>
                                    <Icon name="check" size={17} />
                                </button>
                            )}
                        </li>
                    );
                })}
            </ul>
            {trail && <div className="rise" style={rise()}><Lineage {...trail} /></div>}
            <p className="note rise" style={rise()}>
                {chosen
                    ? `${mobile ? 'You chose' : 'You ticked'} the ${labels[chosen].toLowerCase()}${refine ? '' : ' route'}: the conversation is about it now.`
                    : refine
                        ? 'The original is the dashed line; the stretches that changed are lit up.'
                        : 'The selected route is coloured from its weakest stretch to its best.'}
            </p>
            <Actions text={plain} onQuote={onQuote} onRetry={refine ? null : onRetry} retryLabel="Plan the routes again" always={latest} />
        </section>
    );
}

function safeUrl(value) {
    try {
        const url = new URL(value);
        return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
    } catch { return null; }
}

const TOPICS = { weather: 'Weather', sunset: 'Sunset', elevation: 'Hills' };

// The advisor's ride advice: always the three topics, each with the numbers it rests on
function Recommendations({ items }) {
    return (
        <ul className="advice" aria-label="Ride advice">
            {items.map(item => (
                <li key={item.topic} data-status={item.status} tabIndex={item.facts ? 0 : undefined}>
                    <b>{TOPICS[item.topic] || item.topic}</b>
                    <p>{item.text}</p>
                    {item.facts && <small>{item.facts.map(([name, value]) => `${name}: ${value}`).join(' · ')}</small>}
                </li>
            ))}
        </ul>
    );
}

function Sources({ sources = [] }) {
    const unique = sources.filter((s, i) => sources.findIndex(o =>
        (o.metadata?.source_id || o.metadata?.source_url || o.chunk_id) === (s.metadata?.source_id || s.metadata?.source_url || s.chunk_id)) === i);
    if (!unique.length) return null;
    return (
        <details className="sources">
            <summary>Sources · {unique.length}</summary>
            <ul>
                {unique.map((s, i) => {
                    const meta = s.metadata || {};
                    const href = safeUrl(meta.source_url);
                    const title = meta.title || meta.publisher || 'Cycling reference';
                    return (
                        <li key={s.chunk_id || i}>
                            {href ? <a href={href} target="_blank" rel="noopener noreferrer">{title}</a> : <span>{title}</span>}
                            {meta.publisher && <small> · {meta.publisher}</small>}
                        </li>
                    );
                })}
            </ul>
        </details>
    );
}

// The rider's own words, with the photo they sent above them (a ride can be described by a photo alone)
function Asked({ text, image, onQuote, actions = true }) {
    return (
        <div className="msg msg-user">
            {image && <img className="ask-photo rise" src={image} alt="The photo sent with the ride" />}
            {text && <p className="ask rise">{text}</p>}
            {actions && text && <Actions text={text} onQuote={onQuote} />}
        </div>
    );
}

// A change to the routes on the map while none is ticked: plan a new set with it, or tick a route and change that one. The
// buttons are on the last message only (choice: {id, ticking}); an older card keeps its words.
function Choice({ message, choice, onPlan, onTick, findRoutes }) {
    const live = choice?.id === message.id;
    return (
        <div className="answer msg choice">
            <p className="rise">{message.text}</p>
            {live && !choice.ticking && (
                <div className="choice-actions rise" style={{ '--i': 1 }}>
                    <button type="button" className="pill" onClick={() => onPlan(message)}>Plan a new set</button>
                    <button type="button" className="pill" onClick={() => { onTick(message); findRoutes?.(); }}>Tick a route</button>
                </div>
            )}
            {live && choice.ticking && (
                <p className="note rise">{TICK_TEXT} <button type="button" className="text-button" onClick={() => onPlan(message)}>Plan a new set instead</button></p>
            )}
        </div>
    );
}

// A ride back to the start with no place to pass, as soon as it is set: a place to pass, or a loop of a length (two equal answers)? The card
// stays live while the loop has no stop, so the other answer can still be picked (loop: the live cards and their actions).
function LoopAsk({ message, loop }) {
    const live = loop?.askId === message.id;
    return (
        <div className="answer msg setup">
            <p className="guide rise">{LOOP_ASK}</p>
            <div className="choice-actions loop-ask rise" style={{ '--i': 1 }}>
                {Object.entries(LOOP_PICKS).map(([how, label]) => (
                    <button key={how} type="button" className="pill" disabled={!live}
                        aria-pressed={message.picked === how} onClick={() => loop.onPick(how)}>
                        {label}
                    </button>
                ))}
            </div>
        </div>
    );
}

// The loop's length: a few lengths to pick, the slider under them, and the button that plans it. No length is chosen to
// begin with (unless one was typed); an earlier card keeps only its question and the length chosen.
function LoopLength({ message, loop }) {
    const live = loop?.lengthId === message.id;
    if (!live) {
        return <p className="answer guide rise">{LOOP_LENGTH_ASK}{message.km ? <b> {message.km} km</b> : null}</p>;
    }
    const km = loop.km;
    const pick = e => loop.onKm(Number(e.currentTarget.value));
    return (
        <div className="answer msg setup">
            <p className="guide rise">{LOOP_LENGTH_ASK}</p>
            <div className="choice-actions rise" style={{ '--i': 1 }} role="group" aria-label="Loop length">
                {LOOP_PRESETS.map(v => (
                    <button key={v} type="button" className="pill" aria-pressed={km === v} onClick={() => loop.onKm(v)}>{v} km</button>
                ))}
            </div>
            <label className="loop-length rise" style={{ '--i': 2 }} data-empty={!km || undefined}>
                {/* a press on the slider where it rests also chooses that length (no change event fires) */}
                <input type="range" min={LOOP_MIN_KM} max={LOOP_MAX_KM} step={1} value={km || LOOP_DEFAULT_KM}
                    aria-label="Loop length in kilometres" onChange={pick} onPointerUp={pick} onKeyUp={pick} />
                <output>{km ? loopRange(km) : 'Pick a length'}</output>
            </label>
            <div className="choice-actions rise" style={{ '--i': 3 }}>
                <button type="button" className="pill solid" disabled={!loop.canGo} onClick={loop.onGo}>Find my loop</button>
            </div>
            {km ? <p className="note rise">The dashed circle on the map shows about how far it reaches.</p> : null}
        </div>
    );
}

// What to do now, under the newest reply (lib/conversation.mjs nextStep): one line, or several, beside a compass whose
// needle swings round each time the step changes (the box is keyed by its words)
function NextStep({ next, action = null, compact = false }) {
    const lines = Array.isArray(next) ? next : [next];
    if (compact) return <p className="mobile-setup-guide">{lines.join(' ')}</p>;
    return (
        <div className="next rise">
            <span className="next-ico" aria-hidden="true">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" strokeLinecap="round" strokeLinejoin="round">
                    <circle cx="12" cy="12" r="10" stroke="#3f74ff" strokeWidth="2" />
                    <g className="next-needle">
                        <path className="next-sway" d="m16.24 7.76-2.12 6.36-6.36 2.12 2.12-6.36z" fill="#ff8a3d" stroke="#ff8a3d" strokeWidth="1.6" />
                    </g>
                </svg>
            </span>
            <b className="next-title">Next</b>
            <div className="next-body">
                {lines.map(line => <p key={line}>{line}</p>)}
                {action && <div className="next-actions"><button type="button" className="pill solid go" onClick={action.onClick}>{action.label}</button></div>}
            </div>
        </div>
    );
}

function Message({ message, onRetry, onQuote, pending, latest, memories = [], onRemember, choice, onPlanChange, onTickChange, loop, findRoutes }) {
    if (message.role === 'user') return <Asked text={message.text} image={message.image} onQuote={onQuote} actions={!message.setup} />;
    if (message.choice) return <Choice message={message} choice={choice} onPlan={onPlanChange} onTick={onTickChange} findRoutes={findRoutes} />;
    // a question kept until a route is ticked, with routes on the map: on a phone, a button up to their cards
    if (message.kept && findRoutes && latest) {
        return (
            <div className="answer msg choice">
                <p className="rise">{message.text}</p>
                <div className="choice-actions rise" style={{ '--i': 1 }}>
                    <button type="button" className="pill" onClick={findRoutes}>Choose a route</button>
                </div>
            </div>
        );
    }
    if (message.loop === 'ask') return <LoopAsk message={message} loop={loop} />;
    if (message.loop === 'length') return <LoopLength message={message} loop={loop} />;
    // the app's own fixed replies (while the points are set up; a question kept until a route is ticked): plain text
    if (message.setup || message.fixed) return <p className="answer rise">{message.text}</p>;
    if (message.error) {
        return (
            <p className="answer error rise" role="alert">
                {message.text}{onRetry && message.question && <> <button type="button" className="text-button" disabled={pending} onClick={() => onRetry(message)}>Try again</button></>}
            </p>
        );
    }
    return (
        <div className="answer msg">
            {message.steps?.length > 0 && <Thinking running={false} steps={message.steps} seconds={message.seconds} />}
            <div className="md">
                <ReactMarkdown skipHtml components={{
                    a: ({ node, href, title, children, ...props }) => href === '#'
                        ? (title && title !== String(children) ? <Note figures={title}>{children}</Note> : children)
                        : <a href={href} title={title} {...props} target="_blank" rel="noopener noreferrer">{children}</a>,
                    img: () => null,
                }}>{message.text}</ReactMarkdown>
            </div>
            {message.recommendations && <Recommendations items={message.recommendations} />}
            {message.memory?.length > 0 && onRemember && <MemoryCard items={message.memory} onRemember={() => onRemember(message.turn_id)}
                saved={memories.some(m => m.id.startsWith(`${message.turn_id}-`))} />}
            <Sources sources={message.sources} />
            <Actions text={plainText(message.text)} onQuote={onQuote} onRetry={!pending && message.question ? () => onRetry(message) : null} always={latest}
                feedback={!message.note} />
        </div>
    );
}

// Figures the advisor said in plain words ("in the early afternoon"): the words look like something to press, and the
// exact figures ("14:00–14:37") show above them on hover, or on a tap, which focuses them.
function Note({ figures, children }) {
    return (
        <span className="note" tabIndex={0}>
            {children}
            <span className="note-tip" role="tooltip">{figures}</span>
        </span>
    );
}

// The start of each version's turn: a bar across the conversation with its number and what it was asked with (up to two
// lines, then "…"), and under that where it came from: v3 “more trees along the river” / changed from v2. The whole bar is
// a button that puts the version on the map: an earlier one alone (pressed again: back to the latest), the newest one back
// to the latest. The bar of the version on the map is lit and says so.
function VersionTag({ version, summary, nameOf, shown, onView }) {
    const label = originLabel(version.origin, nameOf);
    const back = shown || version.current;
    return (
        <button type="button" className="version-tag rise" aria-pressed={shown}
            title={shown ? (version.current ? 'On the map' : 'Back to the latest') : version.current ? `Back to ${version.name}, the latest` : `Show ${version.name} on the map`}
            onClick={() => onView?.(back ? null : version.id)}>
            <span className="version-n">{version.name}</span>
            <span className="version-text">
                {summary && <span className="version-said">{summary}</span>}
                {(label || shown) && <span className="version-from">{label}{label && shown && ' · '}{shown && <b>On the map</b>}</span>}
            </span>
            {!shown && <span className="version-go"><Icon name="chevron" size={16} /></span>}
        </button>
    );
}

// Looking at an earlier version (only it is on the map): which route, and what can be done. The tick on one of its routes
// goes back to it (a copy becomes the newest version); a message changes it into a new version after the latest.
function ViewingNote({ viewing }) {
    const result = viewing.ride?.result;
    const kind = viewing.ride ? (viewing.pick?.kind || viewing.ride.chosen || viewing.ride.selected || result?.recommended) : null;
    const route = result?.routes.find(r => r.kind === kind);
    const labels = labelsFor(result, ROUTE_LABELS);
    return (
        <div className="viewing-note" role="status">
            <p>
                <b>Viewing {viewing.name}</b>
                {viewing.error ? ` · ${viewing.error}` : !viewing.ride ? ' · loading…'
                    : route ? ` · ${labels[route.kind]}: ${km(route.distance_m)} · ${rideTime(route.distance_m)}` : ''}
            </p>
            {viewing.ride && <small>Click one of its routes and tick ✓ to go back to {viewing.name}, or type a change. Press it again for the latest.</small>}
        </div>
    );
}

// The layers of the panel's light (global.css): the wash and the white shine that rise through the panel as it lights up,
// the steady light (the swells that roll round, the closed band of colour, the fine line on the edge), and the band of
// colour that runs up the edges as it lights up
function GlowLayers() {
    return (
        <>
            <i className="cg-wash" />
            <i className="cg-shine"><b /></i>
            <i className="cg-lit">
                <i className="cg-wave"><u className="w1"><b /></u><u className="w2"><b /></u></i>
                <i className="cg-band"><b /></i>
                <i className="cg-rim" />
            </i>
            <i className="cg-sweep"><b /></i>
        </>
    );
}

export default function ConversationPanel({
    open, history = [], asked, askedImage, askedEcho = false, phase, plan, points = null, understood, progress, expand, result, selected, chosen, thinking, failure,
    rideId = null, messages, pending, advisorSteps = [], onSelect, onRetry, onRetryRoutes, onQuote, onClose, memories, onRemember, glow = 'off', pulse = 0,
    versions = [], viewing = null, onView,
    loop = null, guide = null, next = null, nextAction = null, choice = null, onChoose = null, onPlanChange, onTickChange,
    mobile = false, mobileVersion = null,
}) {
    const versionOf = id => versions.find(v => v.id === id);
    const nameOf = id => versionOf(id)?.name;
    // what a version was asked with, for its bar: the words quoted (the bar cuts them short), "A photo", or nothing
    const quoted = q => (!q ? '' : q.text ? `“${q.text}”` : q.photo ? 'A photo' : '');
    const tagged = new Set();
    // The tag of a version goes before the first line of its turn (its question, or its result when it has none)
    const tagFor = m => {
        const id = m.route_version_id;
        if (!id || tagged.has(id) || ![`${id}-question`, `${id}-restore`, `${id}-result`].includes(m.id)) return null;
        const version = versionOf(id);
        if (!version) return null;
        tagged.add(id);
        return <VersionTag key={`tag-${id}`} version={version} nameOf={nameOf} summary={quoted(askedOf(history, version, versions))}
            shown={viewing?.id === id} onView={viewFrom('tag')} />;
    };
    // "Back to v6": said from the version it copies, so its number is always the one shown now
    const restoredText = m => {
        const from = versionOf(versionOf(m.route_version_id)?.origin?.from);
        return m.id?.endsWith('-restore') && from ? { ...m, text: restoreNote(from.n) } : m;
    };
    const current = versions.find(v => v.current);
    // An earlier version is shown from its number in the conversation (tag) or from the chips under the answer (chips): the
    // note saying which one is on the map goes there (under the tag, below the message it was asked with)
    const [viewedFrom, setViewedFrom] = useState('chips');
    const viewFrom = where => id => { setViewedFrom(where); onView?.(id); };
    const note = viewing ? <ViewingNote key={`note-${viewing.id}`} viewing={viewing} /> : null;
    const noteAfter = viewing && viewedFrom === 'tag'
        ? ['question', 'restore', 'result'].map(k => `${viewing.id}-${k}`).find(id => history.some(m => m.id === id)) || null : null;
    // the versions the routes on show came from (chips under them), with the message each was asked with
    const built = current ? lineage(versions, current.id) : [];
    const trail = built.length && onView ? {
        trail: built, current, viewing, onView: viewFrom('chips'), note: viewedFrom === 'chips' ? note : null,
        prompt: v => (v.current ? (asked?.trim() ? `“${asked.trim()}”` : askedImage ? 'A photo' : 'No message') : promptOf(history, v, nameOf, versions)),
    } : null;
    // the newest version is an earlier one used again: said so, instead of its old question and thinking
    const restoredFrom = result && current?.origin?.kind === 'restore' ? versionOf(current.origin.from)?.n : null;
    const scroll = useRef(null);
    const followBottom = useRef(true);
    const lastTop = useRef(0);
    const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    // On a phone, the route cards of the routes on the map, brought into view (a reply saying none is ticked yet)
    const findRoutes = mobile && result && !chosen ? () => {
        scroll.current?.querySelector('.result .route-list')?.scrollIntoView({ block: 'center', behavior: reducedMotion() ? 'auto' : 'smooth' });
    } : null;
    // Light inside the panel's edges while the app works, as on a phone with Siri (global.css .convo-glow): glow 'on'
    // rises from the bottom and runs round the edges, 'settle' swells once and fades; each new pulse (a route
    // chosen) sends the wash and the band once more
    const [flash, setFlash] = useState(0);
    useEffect(() => {
        if (mobile || !pulse) return undefined;
        setFlash(pulse);
        const t = setTimeout(() => setFlash(0), 1600);
        return () => clearTimeout(t);
    }, [pulse, mobile]);
    const running = phase === 'running';
    const described = !!(asked || askedImage);     // words, a photo, or both
    const currentTag = described && current && versions.length > 1;   // the newest version's line starts its turn
    const steps = thinkingSteps({ plan, understood, progress, expand, result, running, photo: askedImage ? (asked ? 'with words' : 'only') : null,
        loop: !!points && hasLength(points), hidePlain: true });
    const seconds = thinking?.end ? Math.max(1, Math.round((thinking.end - thinking.start) / 1000)) : 0;

    // Trying the light outside the panel (as round the message box); ?glow=inside in the address brings back the light
    // inside its edges, to compare (global.css)
    useEffect(() => {
        if (new URLSearchParams(window.location.search).get('glow') === 'inside') document.documentElement.dataset.glowPlace = 'inside';
    }, []);

    // Keep the newest line in view (also when a card, the guide or the Next line comes or changes). Putting a version on the
    // map, or going back to the latest, moves nothing: the bar or chip pressed stays where it was (the Next line it hides
    // would scroll the conversation down otherwise); a turn added meanwhile (a version used again) still scrolls.
    const said = [loop?.askId, loop?.lengthId, !!guide, [next].flat().join(' '), !!choice?.ticking, phase].join();
    const viewedId = viewing?.id || null;
    const seen = useRef({ viewedId, turns: history.length });
    useEffect(() => {
        const was = seen.current;
        seen.current = { viewedId, turns: history.length };
        if (was.viewedId !== viewedId && was.turns === history.length) return;
        const el = scroll.current;
        if (!el) return;
        if (mobile && !followBottom.current && was.turns === history.length) return;
        // the phone's sheet is placing the conversation itself for a moment (MobileRideSheet: settling)
        if (mobile && el.closest('[data-settling]')) return;
        el.scrollTo({ top: el.scrollHeight, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    }, [messages.length, pending, !!result, steps.length, advisorSteps.length, open, said, viewedId, history.length, mobile]);
    // While the app works, its thinking grows in place (a step's figures, the weather table) without a new line: the newest
    // line stays in view as it grows, unless the rider has scrolled up to read (followBottom: cleared by a scroll up, set
    // again near the bottom; the app's own scrolls go down, so they never clear it)
    const working = running || !!pending;
    useEffect(() => {
        const el = scroll.current, inner = el?.firstElementChild;
        if (!working || !el || !inner || typeof ResizeObserver === 'undefined') return undefined;
        let last = inner.offsetHeight;
        const watch = new ResizeObserver(() => {
            const h = inner.offsetHeight, grew = h > last;
            last = h;
            if (!grew || !followBottom.current || (mobile && el.closest('[data-settling]'))) return;
            el.scrollTo({ top: el.scrollHeight, behavior: reducedMotion() ? 'auto' : 'smooth' });
        });
        watch.observe(inner);
        return () => watch.disconnect();
    }, [working, mobile]);
    const onScroll = e => {
        const el = e.currentTarget, top = el.scrollTop;
        if (el.scrollHeight - top - el.clientHeight < 100) followBottom.current = true;
        else if (top < lastTop.current - 2) followBottom.current = false;
        lastTop.current = top;
    };
    // A ride opened from the list starts at its newest line, put there before it is drawn (not scrolled down to)
    const shownRide = useRef(rideId);
    useLayoutEffect(() => {
        if (shownRide.current === rideId) return;
        shownRide.current = rideId;
        if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
    });
    // ...and it stays put on screen even when the note of the version on show closes above it: the button pressed last is
    // measured on the press and put back where it was before the change is drawn
    const pressed = useRef(null);
    const holdPlace = e => {
        const el = e.target.closest?.('button');
        pressed.current = el ? { el, top: el.getBoundingClientRect().top, at: Date.now() } : null;
    };
    useLayoutEffect(() => {
        const p = pressed.current;
        pressed.current = null;
        if (!p || !p.el.isConnected || Date.now() - p.at > 1000 || !scroll.current) return;
        const moved = p.el.getBoundingClientRect().top - p.top;
        if (moved) scroll.current.scrollTop += moved;
    }, [viewedId]);

    return (
        <aside id="conversation" className="convo" data-open={open} aria-label="Conversation" inert={!open || undefined}>
            <button type="button" className="convo-close" onClick={onClose} aria-label="Hide the conversation" title="Hide">
                <Icon name="close" size={16} />
            </button>
            {!mobile && <span className="convo-glow" data-glow={glow} aria-hidden="true"><GlowLayers /></span>}
            {/* not while the working light is up: a tick that starts work (a kept question, a change waiting for a tick) lights
                it up the same way, and the two full-panel lights at once repaint every frame and stutter */}
            {flash && glow === 'off' ? <span key={flash} className="convo-flash" aria-hidden="true"><GlowLayers /></span> : null}
            <div className="convo-scroll" ref={scroll} onClickCapture={holdPlace} onScroll={onScroll}>
                <div className="convo-text" role="log" aria-live="polite" aria-relevant="additions">
                    {history.map(m => [tagFor(m), <Message key={m.id} message={restoredText(m)} onQuote={onQuote} pending={pending} memories={memories} onRemember={onRemember} />,
                        noteAfter === m.id ? note : null])}
                    {history.length > 0 && !currentTag && (described || messages.length > 0 || guide || phase === 'planning') && <hr className="turn-break" />}
                    {phase === 'planning' && <p className="answer working rise" role="status"><Spinner /><span className="shimmer">{points && hasLength(points) ? 'Getting your loop ready…' : 'Finding the shortest route…'}</span></p>}
                    {guide && <p className="answer guide rise">{guide}</p>}
                    {currentTag && <VersionTag version={current} nameOf={nameOf} shown={!viewing} onView={viewFrom('tag')}
                        summary={quoted(asked?.trim() || askedImage ? { text: asked?.trim() || '', photo: !!askedImage } : null)} />}
                    {restoredFrom ? <p className="answer guide rise">{restoreNote(restoredFrom)}</p> : <>
                        {described && !askedEcho && <Asked text={asked} image={askedImage} onQuote={onQuote} />}   {/* askedEcho: already shown above */}
                        {described && <Thinking running={running} steps={steps} seconds={seconds} />}
                    </>}
                    {failure && <p className="answer error rise" role="alert">{failure}</p>}
                    {mobileVersion && <section className="mobile-version-routes" aria-label="Routes in the viewed version">
                        <p>Preview this version, then choose a route to use it again.</p>
                        <ul className="route-list">{withoutPlainLoop(mobileVersion.result).map(r => <li key={r.kind}>
                            <button type="button" aria-pressed={mobileVersion.selected === r.kind} onClick={() => mobileVersion.onSelect(r.kind)}>
                                <span>{labelsFor(mobileVersion.result, ROUTE_LABELS)[r.kind]}</span><span>{km(r.distance_m)} · {pct(r.match)} match</span>
                            </button>
                            <button type="button" onClick={() => mobileVersion.onChoose(r.kind)}>Use this version and route</button>
                        </li>)}</ul>
                    </section>}
                    {result && <Result result={result} selected={selected} chosen={chosen} onSelect={onSelect} points={points} mobile={mobile} onChoose={onChoose}
                        onQuote={onQuote} onRetry={running ? null : onRetryRoutes} latest={!messages.length && !pending} lineage={trail} />}
                    {messages.map((m, i) => (
                        <Message key={m.id} message={m} onRetry={onRetry} onQuote={onQuote} pending={pending} memories={memories} onRemember={onRemember}
                            latest={i === messages.length - 1 && m.role === 'assistant' && !pending}
                            choice={choice} onPlanChange={onPlanChange} onTickChange={onTickChange} loop={loop} findRoutes={findRoutes} />
                    ))}
                    {pending && (advisorSteps.length > 0
                        ? <Thinking running steps={advisorSteps} seconds={0} />
                        : <p className="answer working rise" role="status"><Spinner /><span className="shimmer">Finding guidance…</span></p>)}
                    {next && <NextStep key={[next].flat().join(' ')} next={next} action={nextAction} compact={mobile && phase === 'idle'} />}
                </div>
            </div>
        </aside>
    );
}
