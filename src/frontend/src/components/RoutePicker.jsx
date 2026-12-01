'use client';
// The two ends of the ride, in one row just above the message box (start on the left): type a place (or tap the map) in
// either field, change them as often as you like, swap them, and confirm. Nothing is planned until Confirm is pressed.
import { useEffect, useRef, useState } from 'react';
import DataService from '@/services/DataService';

const WAIT_MS = 350;      // after the last keystroke
const MIN_CHARS = 3;
const FIELDS = [['origin', 'Start', 'Choose a starting point'], ['destination', 'Destination', 'Choose a destination']];

export const pointLabel = point => (point ? point.name || `Pin ${point.lat.toFixed(4)}, ${point.lng.toFixed(4)}` : '');

// draft: {origin, destination} as shown, each {lat, lng, name?} or null. armed: the field the next map tap fills.
// within(point): inside an outline on the map. regionFor(which): the region id to search the places typed in that field.
// onArm(which|null), onSet(which, point|null), onSwap, onConfirm, onCancel.
export default function RoutePicker({ draft, armed, busy, canConfirm, canCancel, within, regionFor, onArm, onSet, onSwap, onConfirm, onCancel }) {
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
        const other = which === 'origin' ? 'destination' : 'origin';
        if (!draft[other]) inputs.current[other]?.focus();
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
        <form className="route-picker" aria-label="Start and destination" onSubmit={e => { e.preventDefault(); if (canConfirm) onConfirm(); }}>
            <div className="rp-fields">
                {FIELDS.map(([which, name, placeholder]) => {
                    const own = typing?.which === which;
                    return (
                        <div key={which} className="rp-row" data-armed={armed === which || undefined}>
                            <i className={`rp-dot ${which}`} aria-hidden="true" />
                            <input ref={el => { inputs.current[which] = el; }} type="text" autoComplete="off" maxLength={100} disabled={busy}
                                aria-label={name} placeholder={placeholder} value={own ? typing.text : pointLabel(draft[which])}
                                onFocus={e => { onArm(which); e.target.select(); }}
                                onChange={e => setTyping({ which, text: e.target.value })}
                                onBlur={() => setTyping(current => (current?.which === which ? null : current))}
                                onKeyDown={e => keys(which, e)} />
                            {(own ? typing.text : draft[which]) && !busy && (
                                <button type="button" className="rp-clear" aria-label={`Clear the ${name.toLowerCase()}`}
                                    onMouseDown={e => e.preventDefault()}
                                    onClick={() => { setTyping(null); onSet(which, null); inputs.current[which]?.focus(); }}>×</button>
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
                <button type="button" className="rp-swap" aria-label="Swap start and destination" title="Swap" onClick={onSwap}
                    disabled={busy || (!draft.origin && !draft.destination)}>⇄</button>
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
