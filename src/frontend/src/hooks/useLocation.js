'use client';
// The rider's live position and the way they face. Nothing is asked until `start()` is called. iOS asks for the compass
// only inside a tap: started without one (when the map opens), the compass is asked for again by the next `start()` from
// a tap, while the position keeps coming. While started, the position comes from watchPosition and the heading from the
// direction of travel (while moving) or the compass.
// status: off | asking (waiting for the first fix) | on | denied | unavailable | timeout | unsupported
// me: {lat, lng, accuracy, heading} or null; heading is degrees clockwise from north, or null when it is not known.
import { useCallback, useEffect, useRef, useState } from 'react';
import { compassOf, courseOf, fixOf, failureOf, nearestTurn, pickHeading, turned } from '@/lib/location.mjs';

const WATCH = { enableHighAccuracy: true, maximumAge: 2000, timeout: 20000 };
const COMPASS_EVENTS = ['deviceorientationabsolute', 'deviceorientation'];

export default function useLocation() {
    const [status, setStatus] = useState('off');
    const [me, setMe] = useState(null);
    const watch = useRef(null);                 // the watchPosition id
    const compass = useRef(null);               // {event, handler} while listening to the compass
    const state = useRef({ course: null, compass: null, heading: null });     // what is drawn now, and its two sources

    // Set the heading (the angle nearest to the last one, so the cone turns the short way); a change under 2 degrees is skipped
    const show = useCallback(() => {
        const s = state.current;
        const next = pickHeading({ course: s.course, compass: s.compass, last: s.heading });
        if (next === s.heading || (s.heading !== null && !turned(s.heading, next))) return;
        s.heading = s.heading === null ? next : nearestTurn(s.heading, next);
        setMe(m => (m ? { ...m, heading: s.heading } : m));
    }, []);

    const stop = useCallback(() => {
        if (watch.current !== null) navigator.geolocation?.clearWatch(watch.current);
        watch.current = null;
        if (compass.current) window.removeEventListener(compass.current.event, compass.current.handler);
        compass.current = null;
        state.current = { course: null, compass: null, heading: null };
        setMe(null);
        setStatus('off');
    }, []);

    const listenToCompass = useCallback(() => {
        // The absolute event is the true compass; where it does not exist (iOS) the plain event carries webkitCompassHeading
        const event = 'ondeviceorientationabsolute' in window ? COMPASS_EVENTS[0] : COMPASS_EVENTS[1];
        const handler = e => {
            state.current.compass = compassOf(e, window.screen?.orientation?.angle ?? 0);
            show();
        };
        window.addEventListener(event, handler);
        compass.current = { event, handler };
    }, [show]);

    // iOS asks for the compass in a separate prompt, and only from inside a tap; elsewhere there is nothing to ask
    const askCompass = useCallback(() => {
        const ask = typeof DeviceOrientationEvent !== 'undefined' && DeviceOrientationEvent.requestPermission;
        let allowed = Promise.resolve('granted');
        if (ask) {
            try { allowed = Promise.resolve(DeviceOrientationEvent.requestPermission()).catch(() => 'denied'); }   // called inside the tap
            catch { allowed = Promise.resolve('denied'); }
        }
        allowed.then(answer => { if (answer === 'granted' && watch.current !== null && !compass.current) listenToCompass(); });
    }, [listenToCompass]);

    // Returns true when it only asked for the compass (the position was already coming): that tap was for the compass
    const start = useCallback(() => {
        if (watch.current !== null) {
            if (compass.current) return false;
            askCompass();
            return true;
        }
        if (!navigator.geolocation) { setStatus('unsupported'); return; }
        setStatus('asking');
        watch.current = navigator.geolocation.watchPosition(position => {
            const fix = fixOf(position);
            if (!fix) return;
            state.current.course = courseOf(position.coords);
            const s = state.current;
            const heading = pickHeading({ course: s.course, compass: s.compass, last: s.heading });
            if (heading !== null) s.heading = s.heading === null ? heading : nearestTurn(s.heading, heading);
            setMe({ ...fix, heading: s.heading });
            setStatus('on');
        }, error => {
            if (watch.current !== null) navigator.geolocation.clearWatch(watch.current);
            watch.current = null;
            setMe(null);
            setStatus(failureOf(error));
        }, WATCH);
        askCompass();
        return false;
    }, [askCompass]);

    useEffect(() => () => {
        if (watch.current !== null) navigator.geolocation?.clearWatch(watch.current);
        if (compass.current) window.removeEventListener(compass.current.event, compass.current.handler);
    }, []);

    return { status, me, start, stop };
}
