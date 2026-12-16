'use client';
// A street photo opened from the map, in a box under the map's menus (large at first, smaller with its button), like Mapillary's own viewer: the photo, and
// back and forward to step along the street through the photos taken just before and after it (its Mapillary sequence,
// asked for a window at a time), or play to walk on by itself. The map marks where the photo shown was taken and the way
// the camera faced (onAt). The arrow keys step while the box has focus, Space plays, Esc closes. A 360-degree panorama
// opens in PanoView, to look around by dragging; the walk keeps facing the way the rider turned, and the map's cone follows.
// On a phone (mobile) it is a card at the foot of the screen in place of the ride's sheet, as wide as the screen allows:
// it has no larger size, and its controls are finger-sized.
import { useEffect, useRef, useState } from 'react';
import DataService from '@/services/DataService';
import { Icon, Spinner } from './icons';
import PanoView from './PanoView';
import { dayOf, edgeToLoad, mergeSequence } from '@/lib/street-photos.mjs';

const AROUND = 15;          // photos asked for on each side at a time
const PLAY_MS = 1200;       // a step every so often while playing
const secure = url => typeof url === 'string' && url.startsWith('https://');

// shot: {lat, lng, photo: {id, thumb, large, captured_at, link, is_pano, pano, compass}} the photo opened from the map.
// onAt({lat, lng, compass}): where the photo on screen was taken and the way the view faces. onClose(). mobile: a phone.
export default function StreetViewer({ shot, onAt, onClose, mobile = false }) {
    const [seq, setSeq] = useState(null);           // {total, images}: what is known of the sequence
    const [pos, setPos] = useState(0);              // the photo shown, in seq.images
    const [walk, setWalk] = useState('loading');    // loading | ready | none (this photo cannot be walked from)
    const [playing, setPlaying] = useState(false);
    const [big, setBig] = useState(true);           // opens large on a computer (the button makes it smaller)
    const [shown, setShown] = useState(null);       // the address of the photo fully loaded and on screen
    const [panoShown, setPanoShown] = useState(null);   // the panorama on screen (PanoView loaded it)
    const [flat, setFlat] = useState(() => new Set());  // panoramas that cannot be turned around in here: shown flat
    const [looked, setLooked] = useState(false);    // the rider has turned the view once (the hint goes)
    const heading = useRef(null);                   // the way the panorama view faces, kept along the walk
    const asking = useRef(new Set());               // photos a window is being asked around
    const box = useRef(null);
    const latest = useRef({});
    latest.current = { seq, pos, id: shot.photo.id };

    // The photo opened: show it at once, and ask for its sequence
    useEffect(() => {
        setSeq(null); setPos(0); setWalk('loading'); setPlaying(false);
        asking.current = new Set();
        heading.current = shot.facing ?? null;      // a panorama opens toward the place's sight (the water beside the road), else along its middle
        const abort = new AbortController();
        DataService.StreetSequence(shot.photo.id, AROUND, abort.signal).then(answer => {
            const merged = mergeSequence(null, answer);
            const at = answer.images[answer.index]?.at;
            setSeq(merged);
            setPos(Math.max(0, merged.images.findIndex(image => image.at === at)));
            setWalk(merged.images.length > 1 ? 'ready' : 'none');
        }, error => { if (error.name !== 'AbortError') setWalk('none'); });
        box.current?.focus({ preventScroll: true });
        return () => abort.abort();
    }, [shot.photo.id]);

    const images = seq?.images || [];
    const current = images[pos] || { ...shot.photo, lat: shot.lat, lon: shot.lng, compass: shot.photo.compass ?? null, creator: null, at: null };
    // the panorama's picture (the one the map gave for the photo opened: the sequence's own address is another download)
    const panoOf = image => (image?.is_pano ? (image.id === shot.photo.id && secure(shot.photo.pano) ? shot.photo.pano : image.pano) : null);
    const pano = secure(panoOf(current)) && !flat.has(panoOf(current)) ? panoOf(current) : null;
    const atStart = !images.length || (pos === 0 && images[0].at === 0);
    const atEnd = !images.length || (pos === images.length - 1 && images[images.length - 1].at >= seq.total - 1);

    // The map follows; the photos either side are fetched ahead, so a step shows the next one at once
    useEffect(() => {
        onAt?.({ lat: current.lat, lng: current.lon, compass: pano && heading.current !== null ? heading.current : current.compass ?? null });
        for (const near of [pos + 1, pos - 1, pos + 2]) {
            const image = images[near];
            const ahead = new Image();
            if (secure(panoOf(image))) { ahead.crossOrigin = 'anonymous'; ahead.src = panoOf(image); }     // as PanoView asks for it
            else if (secure(image?.large)) ahead.src = image.large;
        }
    }, [current.id]);  // eslint-disable-line react-hooks/exhaustive-deps

    // Near the end of what is known: ask for the next window (once per photo)
    useEffect(() => {
        const edge = edgeToLoad(seq, pos);
        if (!edge || asking.current.has(edge)) return;
        asking.current.add(edge);
        const opened = shot.photo.id;
        DataService.StreetSequence(edge, AROUND).then(answer => {
            const now = latest.current;
            if (now.id !== opened) return;                  // another photo was opened meanwhile
            const merged = mergeSequence(now.seq, answer);
            const onScreen = now.seq?.images[now.pos]?.id;
            setSeq(merged);
            const i = merged.images.findIndex(image => image.id === onScreen);
            if (i >= 0) setPos(i);                          // the photo on screen keeps its place in the longer list
        }, () => { /* the walk stops where the photos run out */ });
    }, [seq, pos]);  // eslint-disable-line react-hooks/exhaustive-deps

    const step = by => setPos(p => Math.max(0, Math.min(images.length - 1, p + by)));

    // Playing: a step at a time to the end
    useEffect(() => {
        if (!playing) return undefined;
        if (atEnd) { setPlaying(false); return undefined; }
        const t = setTimeout(() => step(1), PLAY_MS);
        return () => clearTimeout(t);
    }, [playing, pos, atEnd]);  // eslint-disable-line react-hooks/exhaustive-deps

    function keys(e) {
        if (e.key === 'ArrowRight' && !atEnd) { e.preventDefault(); setPlaying(false); step(1); }
        else if (e.key === 'ArrowLeft' && !atStart) { e.preventDefault(); setPlaying(false); step(-1); }
        else if (e.key === ' ' && walk === 'ready') { e.preventDefault(); setPlaying(p => !p); }
        else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onClose(); }
    }

    const large = secure(current.large) ? current.large : secure(current.thumb) ? current.thumb : null;
    const day = dayOf(current);
    // The panorama view turned: the map's cone follows (PanoView reports about ten times a second while it moves)
    const turned = (towards, byRider) => {
        heading.current = towards;
        if (byRider && !looked) setLooked(true);
        onAt?.({ lat: current.lat, lng: current.lon, compass: towards });
    };
    return (
        <section className={big && !mobile ? 'street-viewer big' : 'street-viewer'} ref={box} tabIndex={-1} onKeyDown={keys} data-mobile={mobile || undefined}
            aria-label="Street photo" aria-roledescription="street viewer">
            <div className={pano ? 'sv-frame pano' : 'sv-frame'}>
                {pano ? (
                    <PanoView src={pano} compass={current.compass ?? null} facing={heading} onTurn={turned}
                        label={`360-degree street photo${day ? ` from ${day}` : ''}. Drag to look around.`}
                        onLoad={setPanoShown} onFail={() => setFlat(f => new Set(f).add(pano))} />
                ) : (
                    <>
                        {shown && <img className="sv-under" src={shown} alt="" aria-hidden="true" draggable={false} />}
                        {large && (
                            <img key={large} className={shown === large ? 'sv-photo in' : 'sv-photo'} src={large} draggable={false}
                                alt={`Street photo${day ? ` from ${day}` : ''}`} onLoad={() => setShown(large)} />
                        )}
                    </>
                )}
                {(pano ? panoShown !== pano : shown !== large) && <span className="sv-wait"><Spinner /></span>}
                {current.is_pano && <span className="sv-badge">{pano && !looked ? '360° · Drag to look around' : '360°'}</span>}
                <div className="sv-top">
                    <button type="button" className="sv-icon" onClick={onClose} aria-label="Close the street photo" title="Close (Esc)">
                        <Icon name="close" size={mobile ? 20 : 16} />
                    </button>
                    <div className="sv-nav" role="group" aria-label="Walk along the street">
                        <button type="button" onClick={() => { setPlaying(false); step(-1); }} disabled={walk !== 'ready' || atStart}
                            aria-label="Back along the street" title="Back (←)"><Icon name="chevronLeft" size={mobile ? 20 : 16} /></button>
                        <button type="button" onClick={() => setPlaying(p => !p)} disabled={walk !== 'ready' || (atEnd && !playing)}
                            aria-label={playing ? 'Pause' : 'Walk on by itself'} aria-pressed={playing} title={playing ? 'Pause (Space)' : 'Play (Space)'}>
                            <Icon name={playing ? 'pause' : 'play'} size={mobile ? 18 : 14} />
                        </button>
                        <button type="button" onClick={() => { setPlaying(false); step(1); }} disabled={walk !== 'ready' || atEnd}
                            aria-label="Forward along the street" title="Forward (→)"><Icon name="chevron" size={mobile ? 20 : 16} /></button>
                        {walk === 'loading' && <Spinner className="sv-nav-wait" />}
                    </div>
                    {mobile ? <span className="sv-icon sv-spacer" aria-hidden="true" /> : (
                        <button type="button" className="sv-icon" onClick={() => setBig(b => !b)} aria-label={big ? 'Smaller' : 'Larger'} title={big ? 'Smaller' : 'Larger'}>
                            <Icon name={big ? 'shrink' : 'expand'} size={15} />
                        </button>
                    )}
                </div>
                <div className="sv-foot">
                    <span>{current.creator ? `Image by ${current.creator}` : 'Mapillary'}{walk === 'ready' && seq?.total ? ` · ${current.at + 1} of ${seq.total}` : ''}</span>
                    <span>{day}</span>
                    {secure(current.link) && (
                        <a href={current.link} target="_blank" rel="noopener noreferrer" aria-label="Open on Mapillary (CC BY-SA)" title="Open on Mapillary · CC BY-SA">
                            <Icon name="external" size={mobile ? 16 : 13} />
                        </a>
                    )}
                </div>
            </div>
            {walk === 'none' && <p className="sv-note">This photo is on its own: there are no others to walk to.</p>}
        </section>
    );
}
