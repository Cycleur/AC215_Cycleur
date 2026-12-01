'use client';
// The home screen: a soft white landscape flying down a winding river, with a scanning light passing over it
// (HomeLandscape), the logo, a question, and the message box.
// Describing a ride here opens the map; once the start and the destination are tapped, the routes are planned for it.
// Clicking into the box drops a list of ideas below it, like a search box's suggestions: they narrow as you type,
// ↑/↓ pick one, Enter or a click starts it, Esc closes the list.
// Each time the scanning light fades out in the distance, the box catches it (catchLight.js).
import { useEffect, useRef, useState } from 'react';
import { useAuth } from './AuthProvider';
import { passedCue, playCatch } from './catchLight';
import Composer from './Composer';
import AuthCallout from './AuthCallout';
import HomeLandscape from './HomeLandscape';
import { Icon } from './icons';
import Wordmark from './Wordmark';

const IDEAS = ['Quiet streets under big trees', 'Along the water, away from traffic', 'Wide, calm roads through parks'];

// One layer of the caught light: a band from each end, each holding the light in its three colours
function CatchLayer({ kind }) {
    return (
        <span className={`catch ${kind}`} aria-hidden="true">
            {['l', 'r'].map(side => (
                <i key={side} className={`sweep ${side}`}><b className="c0" /><b className="c1" /><b className="c2" /></i>
            ))}
        </span>
    );
}

export default function Home({ open, value, onChange, onStart, onExplore }) {
    const { user } = useAuth();
    const input = useRef(null);
    const video = useRef(null);
    const search = useRef(null);
    const [focused, setFocused] = useState(false);
    const [dismissed, setDismissed] = useState(false);   // closed with Esc; opens again on the next click or keystroke
    const [active, setActive] = useState(-1);            // the idea picked with the arrow keys

    const query = value.trim().toLowerCase();
    const ideas = query ? IDEAS.filter(idea => idea.toLowerCase().includes(query) && idea.toLowerCase() !== query) : IDEAS;
    const listOpen = open && focused && !dismissed && ideas.length > 0;

    useEffect(() => { setActive(-1); }, [query, listOpen]);

    // The box announces the list to screen readers
    useEffect(() => {
        const el = input.current;
        if (!el) return;
        el.setAttribute('role', 'combobox');
        el.setAttribute('aria-autocomplete', 'list');
        el.setAttribute('aria-controls', 'home-ideas');
        el.setAttribute('aria-expanded', String(listOpen));
        if (active >= 0) el.setAttribute('aria-activedescendant', `home-idea-${active}`);
        else el.removeAttribute('aria-activedescendant');
    }, [listOpen, active]);

    // Follow the video's clock while the home screen is open, and catch the light as each sweep fades out (not while
    // the ideas are open, nor with reduced motion). Checked once per video frame where the browser can tell us.
    useEffect(() => {
        const v = video.current, box = search.current;
        if (!open || !v || !box) return undefined;
        const reduce = matchMedia('(prefers-reduced-motion: reduce)');
        const perFrame = typeof v.requestVideoFrameCallback === 'function';
        let prev = v.currentTime, handle = 0, stopped = false, running = [];
        const check = (_, frame) => {
            if (stopped) return;
            handle = perFrame ? v.requestVideoFrameCallback(check) : requestAnimationFrame(check);
            const now = frame?.mediaTime ?? v.currentTime;   // the time of the frame on screen, where the browser gives it
            if (!v.paused && passedCue(prev, now) && !reduce.matches && !box.hasAttribute('data-list')) {
                running.forEach(a => a.cancel());
                running = playCatch(box);
            }
            prev = now;
        };
        handle = perFrame ? v.requestVideoFrameCallback(check) : requestAnimationFrame(check);
        return () => {
            stopped = true;
            if (perFrame) v.cancelVideoFrameCallback(handle); else cancelAnimationFrame(handle);
            running.forEach(a => a.cancel());
        };
    }, [open]);

    function submit(event) {
        event.preventDefault();
        if (value.trim()) onStart(value.trim());
    }

    // Runs before the box's own keys (Enter sends), so a picked idea wins over the typed text
    function keys(event) {
        if (event.nativeEvent.isComposing) return;
        if (event.key === 'Escape' && listOpen) {
            event.preventDefault();
            setDismissed(true);
        } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            if (!listOpen) {
                if (dismissed && ideas.length) { event.preventDefault(); setDismissed(false); }
                return;
            }
            event.preventDefault();
            const step = event.key === 'ArrowDown' ? 1 : -1;
            // -1 is the typed text: down from the last idea goes back to it, up from it goes to the last idea
            setActive(i => {
                const next = i + step;
                if (next >= ideas.length) return -1;
                if (next < -1) return ideas.length - 1;
                return next;
            });
        } else if (event.key === 'Enter' && !event.shiftKey && listOpen && active >= 0) {
            event.preventDefault();
            event.stopPropagation();
            onStart(ideas[active]);
        }
    }

    return (
        <section className="home" data-open={open} aria-label="Start a ride" inert={!open || undefined}>
            <HomeLandscape running={open} videoRef={video} />
            {/* the ideas list is 40px a row plus 14px of padding; the link below moves down by that much */}
            <div className="home-center" style={listOpen ? { '--ideas-h': `${ideas.length * 40 + 14}px` } : undefined}>
                <Wordmark height={40} />
                <h1>What <span>scenery</span> would you like to see?</h1>
                <div className="home-search" ref={search} data-list={listOpen || undefined}
                    onFocus={() => setFocused(true)}
                    onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setFocused(false); }}
                    onMouseDown={() => setDismissed(false)}
                    onKeyDownCapture={keys}>
                    <CatchLayer kind="halo far" />
                    <CatchLayer kind="halo near" />
                    <Composer inputRef={input} value={value} onChange={text => { setDismissed(false); onChange(text); }}
                        onSubmit={submit} placeholder="Describe the ride you want…"
                        disabled={false} canSend={!!value.trim()} running={false} glow="off" failed={false} />
                    <CatchLayer kind="rim thick" />
                    <CatchLayer kind="rim thin" />
                    {listOpen ? (
                        <ul className="home-ideas" id="home-ideas" role="listbox" aria-label="Ideas" onMouseLeave={() => setActive(-1)}>
                            {ideas.map((idea, i) => (
                                <li key={idea} id={`home-idea-${i}`} role="option" aria-selected={i === active}
                                    onMouseDown={event => event.preventDefault()}   // keep the box focused
                                    onMouseEnter={() => setActive(i)}
                                    onClick={() => onStart(idea)}>
                                    <Icon name="search" size={18} />
                                    <span>{idea}</span>
                                </li>
                            ))}
                        </ul>
                    ) : null}
                </div>
                {user && <button type="button" className="home-explore" onClick={onExplore}>
                    Or open the map first <Icon name="chevron" size={18} />
                </button>}
                <AuthCallout onGuest={() => value.trim() ? onStart(value.trim()) : onExplore()} onExplore={onExplore} />
            </div>
        </section>
    );
}
