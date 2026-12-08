'use client';
// The conversation, in a floating panel next to the sidebar: plain text on frosted white, with no bubbles or boxes.
// It holds what you asked, the thinking while routes are planned (collapsible, like a reasoning trace), the result in
// words, and the follow-up questions and answers. New lines rise in with a spring. Under each message, a row of small
// actions (copy, quote into the message box, retry), shown on hover and always on the latest reply.
import { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { Icon, Spinner } from './icons';
import { ROUTE_LABELS } from './palette';
import { useRouteColours } from './routeColours';
import MemoryCard from '@/components/MemoryCard';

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
function thinkingSteps({ plan, understood, progress, expand, result, running, photo }) {
    const steps = [];
    if (plan) steps.push({ key: 'plan', text: `Found the shortest route: ${km(plan.shortest.distance_m)} on bike-friendly roads, with ${plan.cells.length} places around it to look at.` });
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
    if (understood && progress.total > 0) {
        const busy = running && progress.done < progress.total;
        steps.push({ key: 'scan', text: `Reading the satellite images of every place around the route: ${Math.min(progress.done, progress.total)} of ${progress.total}.`, live: busy });
    }
    if (expand) steps.push({ key: 'wider', text: `Looking further, allowing routes up to ${pct(expand.max_detour)} longer to find more options.` });
    if (result) steps.push({ key: 'compare', text: `Compared ${result.candidates.length} candidate routes and kept ${result.routes.length} that differ.` });
    else if (running && understood && progress.total > 0 && progress.done >= progress.total) steps.push({ key: 'compare', text: 'Weighing length against how well each road fits…', live: true });
    return steps;
}

// The result of a turn in a few lines of text: kept in the history when the ride is described again
export function resultSummary(result) {
    const shortest = result.routes.find(r => r.kind === 'shortest');
    const best = result.routes.find(r => r.kind === result.recommended) || shortest;
    return [
        `I found ${result.routes.length} route${result.routes.length > 1 ? 's' : ''}. ${ROUTE_LABELS[best.kind]}: ${km(best.distance_m)}, ${pct(best.match)} match${best.kind !== 'shortest' ? ` (shortest ${km(shortest.distance_m)}, ${pct(shortest.match)})` : ''}.`,
        ...result.routes.map(r => `- ${ROUTE_LABELS[r.kind]}: ${km(r.distance_m)}${r.kind !== 'shortest' ? `, +${pct(r.detour)}` : ''}, ${pct(r.match)} match`),
    ].join('\n');
}

// Copy / quote / retry under a message
function Actions({ text, onQuote, onRetry, retryLabel = 'Retry', always }) {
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

// The result in words: how many routes, why the selected one, and the options as a short list
function Result({ result, selected, chosen, locked, onSelect, onQuote, onRetry, latest }) {
    const shortest = result.routes.find(r => r.kind === 'shortest');
    const route = result.routes.find(r => r.kind === selected) || shortest;
    const name = ROUTE_LABELS[route.kind];
    const noBetter = result.weights.length > 0 && !result.improved;
    const colours = useRouteColours().ui;
    let i = 0;
    const rise = () => ({ '--i': i++ });

    let summary;
    if (route.kind === 'shortest') summary = `The shortest route matches your ride ${pct(route.match)}.`;
    else if (route.alternative) summary = `The ${name} route takes different streets: ${km(route.distance_m - shortest.distance_m)} longer, ${pct(route.match)} match.`;
    else summary = `The ${name} route adds ${km(route.distance_m - shortest.distance_m)} (${pct(route.detour)}) and raises the match from ${pct(shortest.match)} to ${pct(route.match)}.`;

    const compared = route.kind === 'shortest' ? [] : [...result.weights]
        .sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight)).slice(0, 3)
        .filter(w => shortest.profile?.[w.dimension] !== undefined && route.profile?.[w.dimension] !== undefined)
        .map(w => {
            const a = shortest.profile[w.dimension], b = route.profile[w.dimension];
            const way = b > a + 0.01 ? 'more' : b < a - 0.01 ? 'less' : 'about the same';
            return `${way} ${pretty(w.dimension)} (${a.toFixed(2)} → ${b.toFixed(2)})`;
        });

    const lead = `I found ${result.routes.length} route${result.routes.length > 1 ? 's' : ''}. ${summary}`;
    const plain = [
        lead,
        compared.length ? `Compared with the shortest route it has ${list(compared)}.` : '',
        ...result.routes.map(r => `${ROUTE_LABELS[r.kind]}: ${km(r.distance_m)}${r.kind !== 'shortest' ? `, +${pct(r.detour)}` : ''}, ${pct(r.match)} match`),
    ].filter(Boolean).join('\n');

    return (
        <section className="result msg">
            <p className="rise" style={rise()}>{lead}</p>
            {compared.length > 0 && <p className="rise" style={rise()}>Compared with the shortest route it has {list(compared)}.</p>}
            {noBetter && (
                <p className="rise" style={rise()}>
                    No route within {pct(result.max_detour)} extra length fits your ride better than the shortest one, so the others are simply different streets.
                </p>
            )}
            <ul className="route-list rise" style={rise()}>
                {result.routes.map(r => (
                    <li key={r.kind}>
                        <button type="button" aria-pressed={r.kind === selected} onClick={() => onSelect(r.kind)}>
                            <span className={r.kind === 'shortest' ? 'route-name dashed' : 'route-name'} style={{ '--c': colours[r.kind] }}>{ROUTE_LABELS[r.kind]}</span>
                            <span>{km(r.distance_m)}{r.kind !== 'shortest' && ` · +${pct(r.detour)}`} · {pct(r.match)} match</span>
                        </button>
                    </li>
                ))}
            </ul>
            <p className="note rise" style={rise()}>
                {chosen
                    ? `You chose the ${ROUTE_LABELS[chosen]} route, so I will keep the conversation on it.${locked ? ' It is locked: the other routes are hidden.' : ''}`
                    : 'The selected route is coloured from its weakest stretch to its best. Click a route on the map for its card, then choose it with ✓ and I will focus on it.'}
            </p>
            <Actions text={plain} onQuote={onQuote} onRetry={onRetry} retryLabel="Plan the routes again" always={latest} />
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
                <li key={item.topic} data-status={item.status}>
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

function Message({ message, onRetry, onQuote, pending, latest, memories = [], onRemember }) {
    if (message.role === 'user') return <Asked text={message.text} image={message.image} onQuote={onQuote} />;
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
                    a: ({ node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />,
                    img: () => null,
                }}>{message.text}</ReactMarkdown>
            </div>
            {message.recommendations && <Recommendations items={message.recommendations} />}
            {message.memory?.length > 0 && onRemember && <MemoryCard items={message.memory} onRemember={() => onRemember(message.turn_id)}
                saved={memories.some(m => m.id.startsWith(`${message.turn_id}-`))} />}
            <Sources sources={message.sources} />
            <Actions text={message.text} onQuote={onQuote} onRetry={!pending && message.question ? () => onRetry(message) : null} always={latest} />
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
    open, history = [], waiting, waitingImage, asked, askedImage, phase, plan, understood, progress, expand, result, selected, chosen, locked, thinking, failure,
    messages, pending, advisorSteps = [], onSelect, onRetry, onRetryRoutes, onQuote, onClose, memories, onRemember, glow = 'off', pulse = 0,
}) {
    const scroll = useRef(null);
    // Light inside the panel's edges while the app works, as on a phone with Siri (global.css .convo-glow): glow 'on'
    // rises from the bottom and runs round the edges, 'settle' swells once and fades; each new pulse (a route locked or
    // chosen) sends the wash and the band once more
    const [flash, setFlash] = useState(0);
    useEffect(() => {
        if (!pulse) return undefined;
        setFlash(pulse);
        const t = setTimeout(() => setFlash(0), 1600);
        return () => clearTimeout(t);
    }, [pulse]);
    const running = phase === 'running';
    const described = !!(asked || askedImage), waits = !!(waiting || waitingImage);     // words, a photo, or both
    const steps = thinkingSteps({ plan, understood, progress, expand, result, running, photo: askedImage ? (asked ? 'with words' : 'only') : null });
    const seconds = thinking?.end ? Math.max(1, Math.round((thinking.end - thinking.start) / 1000)) : 0;

    // Trying the light outside the panel (as round the message box); ?glow=inside in the address brings back the light
    // inside its edges, to compare (global.css)
    useEffect(() => {
        if (new URLSearchParams(window.location.search).get('glow') === 'inside') document.documentElement.dataset.glowPlace = 'inside';
    }, []);

    // Keep the newest line in view
    useEffect(() => {
        const el = scroll.current;
        if (!el) return;
        el.scrollTo({ top: el.scrollHeight, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    }, [messages.length, pending, !!result, steps.length, advisorSteps.length, open]);

    return (
        <aside id="conversation" className="convo" data-open={open} aria-label="Conversation" inert={!open || undefined}>
            <button type="button" className="convo-close" onClick={onClose} aria-label="Hide the conversation" title="Hide">
                <Icon name="close" size={16} />
            </button>
            <span className="convo-glow" data-glow={glow} aria-hidden="true"><GlowLayers /></span>
            {flash ? <span key={flash} className="convo-flash" aria-hidden="true"><GlowLayers /></span> : null}
            <div className="convo-scroll" ref={scroll}>
                <div className="convo-text" role="log" aria-live="polite" aria-relevant="additions">
                    {history.map(m => <Message key={m.id} message={m} onQuote={onQuote} pending={pending} memories={memories} onRemember={onRemember} />)}
                    {history.length > 0 && (described || waits || messages.length > 0) && <hr className="turn-break" />}
                    {waits && !described && (
                        <>
                            <Asked text={waiting} image={waitingImage} actions={false} />
                            <p className="note rise">Set the start and the destination (or a loop) on the map, and I will plan this ride.</p>
                        </>
                    )}
                    {described && <Asked text={asked} image={askedImage} onQuote={onQuote} />}
                    {described && <Thinking running={running} steps={steps} seconds={seconds} />}
                    {failure && <p className="answer error rise" role="alert">{failure}</p>}
                    {result && <Result result={result} selected={selected} chosen={chosen} locked={locked} onSelect={onSelect}
                        onQuote={onQuote} onRetry={running ? null : onRetryRoutes} latest={!messages.length && !pending} />}
                    {messages.map((m, i) => (
                        <Message key={m.id} message={m} onRetry={onRetry} onQuote={onQuote} pending={pending} memories={memories} onRemember={onRemember}
                            latest={i === messages.length - 1 && m.role === 'assistant' && !pending} />
                    ))}
                    {pending && (advisorSteps.length > 0
                        ? <Thinking running steps={advisorSteps} seconds={0} />
                        : <p className="answer working rise" role="status"><Spinner /><span className="shimmer">Finding guidance…</span></p>)}
                </div>
            </div>
        </aside>
    );
}
