'use client';
// The points of the ride, just above the message box: a start, stops in between (up to MAX_VIA, added with "Add stop"), and a
// destination, or in Loop mode a start and a length. Type a place (or tap the map) in a field, change them as often as you
// like, swap them, and confirm. Nothing is planned until Confirm is pressed.
import { useEffect, useRef, useState } from 'react';
import DataService from '@/services/DataService';
import { LOOP_DEFAULT_KM, LOOP_MAX_KM, LOOP_MIN_KM, MAX_VIA, getPoint, hasLength, reachM, viaId, viaIndex } from '@/lib/ride-points.mjs';

const WAIT_MS = 350;      // after the last keystroke
const MIN_CHARS = 3;
const fieldInfo = id => (id === 'origin' ? { name: 'Start', placeholder: 'Choose a starting point' }
    : id === 'destination' ? { name: 'Destination', placeholder: 'Choose a destination' }
        : { name: `Stop ${viaIndex(id) + 1}`, placeholder: 'Choose a stop' });

export const pointLabel = point => (point ? point.name || `Pin ${point.lat.toFixed(4)}, ${point.lng.toFixed(4)}` : '');

// draft: {origin, destination, via: [...], loop: {km} or null} as shown, each point {lat, lng, name?} or null (ride-points.mjs).
// armed: the id of the field the next map tap fills. within(point): inside an outline on the map. regionFor(id): the region id
// to search the places typed in that field. onArm(id|null), onSet(id, point|null), onSwap, onConfirm, onCancel,
// onAddStop(), onRemoveStop(i), onLoop(km or null: back to a route with a destination). A round trip ends where it started:
// with stops it goes through them and back, without any the length slider says how far (the map shows the reach).
export default function RoutePicker({ draft, armed, busy, canConfirm, canCancel, within, regionFor, onArm, onSet, onSwap, onConfirm, onCancel,
    onAddStop, onRemoveStop, onLoop }) {
    const loop = !!draft.loop;
    const ids = ['origin', ...draft.via.map((_, i) => viaId(i)), ...(loop ? [] : ['destination'])];
    const lengthAsked = hasLength(draft);
    const [typing, setTyping] = useState(null);     // {which, text} while a field is being typed in
    const [places, setPlaces] = useState([]);
    const [active, setActive] = useState(0);
    const [note, setNote] = useState('');
    const inputs = useRef({});
    const query = typing?.text.trim() ?? '';

    useEffect(() => {
        setPlaces([]);
        setNote('');
        if (query.length < MIN_CHARS) return undefined;
        const abort = new AbortController();
        const timer = setTimeout(async () => {
            try {
                const found = (await DataService.Geocode(query, regionFor(typing.which), abort.signal)).filter(p => within({ lat: p.lat, lng: p.lon }));
                if (abort.signal.aborted) return;
                setPlaces(found);
                setActive(0);
                if (!found.length) setNote('No match inside the area we cover.');
            } catch (error) {
                if (!abort.signal.aborted) setNote(error.message);
            }
        }, WAIT_MS);
        return () => { clearTimeout(timer); abort.abort(); };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [query, typing?.which]);

    function choose(which, place) {
        setTyping(null);
        onSet(which, { lat: place.lat, lng: place.lon, name: place.name });
        const next = ids.find(id => id !== which && !getPoint(draft, id));        // the next field still empty
        if (next) inputs.current[next]?.focus();
        else inputs.current[which]?.blur();
    }

    function keys(which, event) {
        if (event.nativeEvent.isComposing) return;
        const listed = typing?.which === which && places.length > 0;
        if (event.key === 'ArrowDown' && listed) { event.preventDefault(); setActive(i => Math.min(i + 1, places.length - 1)); }
        else if (event.key === 'ArrowUp' && listed) { event.preventDefault(); setActive(i => Math.max(i - 1, 0)); }
        else if (event.key === 'Enter') {
            event.preventDefault();
            if (listed) choose(which, places[active]);
            else if (!typing && canConfirm) onConfirm();
        } else if (event.key === 'Escape' && typing) {
            event.stopPropagation();
            setTyping(null);
        }
    }

    return (
        <form className="route-picker" aria-label={loop ? 'Start, stops and loop length' : 'Start, stops and destination'}
            onSubmit={e => { e.preventDefault(); if (canConfirm) onConfirm(); }}>
            <div className="rp-fields" data-stacked={(loop || draft.via.length > 0) || undefined}>
                {ids.map(which => {
                    const { name, placeholder } = fieldInfo(which);
                    const own = typing?.which === which;
                    const stop = viaIndex(which) >= 0;
                    const point = getPoint(draft, which);
                    return (
                        <div key={which} className="rp-row" data-armed={armed === which || undefined} data-kind={stop ? 'via' : which}>
                            <i className={`rp-dot ${stop ? 'via' : which}`} aria-hidden="true" />
                            <input ref={el => { inputs.current[which] = el; }} type="text" autoComplete="off" maxLength={100} disabled={busy}
                                aria-label={name} placeholder={placeholder} value={own ? typing.text : pointLabel(point)}
                                onFocus={e => { onArm(which); e.target.select(); }}
                                onChange={e => setTyping({ which, text: e.target.value })}
                                onBlur={() => setTyping(current => (current?.which === which ? null : current))}
                                onKeyDown={e => keys(which, e)} />
                            {(own ? typing.text : point) && !busy && (
                                <button type="button" className="rp-clear" aria-label={`Clear the ${name.toLowerCase()}`}
                                    onMouseDown={e => e.preventDefault()}
                                    onClick={() => { setTyping(null); onSet(which, null); inputs.current[which]?.focus(); }}>×</button>
                            )}
                            {stop && !busy && (
                                <button type="button" className="rp-remove" aria-label={`Remove ${name.toLowerCase()}`} title="Remove this stop"
                                    onMouseDown={e => e.preventDefault()} onClick={() => { setTyping(null); onRemoveStop(viaIndex(which)); }}>−</button>
                            )}
                            {own && (places.length > 0 || note) && (
                                <ul className="rp-list" role="listbox" aria-label={`Places for the ${name.toLowerCase()}`}>
                                    {places.map((place, i) => (
                                        <li key={`${place.lat},${place.lon},${place.name}`} role="option" aria-selected={i === active}>
                                            {/* mousedown must not blur the field, or the list would close before the click */}
                                            <button type="button" className={i === active ? 'on' : ''} onMouseDown={e => e.preventDefault()}
                                                onClick={() => choose(which, place)} onMouseEnter={() => setActive(i)}>
                                                <span>{place.name}</span>
                                                {place.detail && <small>{place.detail}</small>}
                                            </button>
                                        </li>
                                    ))}
                                    {note && <li className="rp-note" role="status">{note}</li>}
                                    {places.length > 0 && <li className="rp-note">Search by Photon · © OpenStreetMap contributors</li>}
                                </ul>
                            )}
                        </div>
                    );
                })}
                {loop && (
                    <div className="rp-row rp-back" data-kind="destination">
                        <i className="rp-dot destination" aria-hidden="true" />
                        <span>Back to the start</span>
                    </div>
                )}
                {!loop && (
                    <button type="button" className="rp-swap" aria-label="Swap start and destination" title="Swap" onClick={onSwap}
                        disabled={busy || (!draft.origin && !draft.destination)}>⇄</button>
                )}
            </div>
            <div className="rp-tools">
                <div className="rp-mode" role="group" aria-label="Kind of ride">
                    <button type="button" className={!loop ? 'on' : ''} aria-pressed={!loop} disabled={busy} onClick={() => loop && onLoop(null)}>Route</button>
                    <button type="button" className={loop ? 'on' : ''} aria-pressed={loop} disabled={busy}
                        onClick={() => !loop && onLoop(LOOP_DEFAULT_KM)}>Round trip</button>
                </div>
                {lengthAsked && (
                    <label className="rp-length" title={`About how long the loop should be. It usually reaches ${(reachM(draft.loop.km) / 1000).toFixed(1)} km from the start (the dashed circle)`}>
                        <span>Length</span>
                        <input type="range" min={LOOP_MIN_KM} max={LOOP_MAX_KM} step={1} value={draft.loop.km} disabled={busy}
                            aria-label="Loop length in kilometres" onChange={e => onLoop(Number(e.target.value))} />
                        <output>{draft.loop.km} km</output>
                    </label>
                )}
                <button type="button" className="rp-add" disabled={busy || draft.via.length >= MAX_VIA} onClick={onAddStop}
                    title={draft.via.length >= MAX_VIA ? `At most ${MAX_VIA} stops` : loop ? 'Go through a place before coming back: the stops set the length' : 'Ride through another place on the way'}>+ Add stop</button>
            </div>
            {(canConfirm || canCancel || busy) && (
                <div className="rp-actions">
                    {canCancel && <button type="button" className="rp-cancel" onClick={() => { setTyping(null); onCancel(); }}>Cancel</button>}
                    <button type="submit" className="rp-confirm" disabled={!canConfirm}>
                        {busy ? <><span className="spinner" />Working…</> : 'Confirm'}
                    </button>
                </div>
            )}
        </form>
    );
}
