'use client';
// The whole page: a full-screen map. Left: the sidebar with the rides (each ride is one conversation) and settings, and
// next to it a floating panel with the ride's conversation, written as plain text over a soft aurora. Both push the
// message box and the map to the right as they open. The selected route is drawn in the heatmap's colours (which stretches
// match best); click a route to pin its card, and from the pinned card choose it (the others fade).
import dynamic from 'next/dynamic';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { flushSync, preconnect } from 'react-dom';
import { useAuth } from '@/components/AuthProvider';
import DataService from '@/services/DataService';
import useRideHistory from '@/hooks/useRideHistory';
import useMemories from '@/hooks/useMemories';
import useGpuWarm from '@/hooks/useGpuWarm';
import useLocation from '@/hooks/useLocation';
import usePageEngagement from '@/hooks/usePageEngagement';
import TrafficLegend from '@/components/TrafficLegend';
import Composer from '@/components/Composer';
import MobileRideSheet from '@/components/MobileRideSheet';
import { latestBatch, newsLine } from '@/lib/mobile-layout.mjs';
import ConversationPanel, { resultSummary } from '@/components/ConversationPanel';
import RouteInfo from '@/components/RouteInfo';
import HomeScreen from '@/components/Home';
import RoutePicker from '@/components/RoutePicker';
import Sidebar from '@/components/Sidebar';
import MapCorner from '@/components/MapCorner';
import MapBar from '@/components/MapBar';
import MapOptions from '@/components/MapOptions';
import LocationBlocked from '@/components/LocationBlocked';
import StreetViewer from '@/components/StreetViewer';
import Tutorial, { TourRing, TourTrace } from '@/components/Tutorial';
import { loadCustomAvatar } from '@/components/Avatar';
import { RouteColours } from '@/components/routeColours';
import SearchMenu, { DEFAULT_LIMITS, tierOf } from '@/components/SearchMenu';
import { Icon, Spinner } from '@/components/icons';
import { DEFAULT_CUSTOM, ROUTE_LABELS, ROUTE_LINES, isRouteColours, makeScale, routePalette, stopColour } from '@/components/palette';
import { DEFAULT_MAP_COLOURS } from '@/components/mapStyle';
import { timed, track } from '@/lib/analytics';
import { distanceBand, endedAs, rideShape } from '@/lib/analytics-events.mjs';
import { applyStep, buildRequest } from '@/lib/advisor.mjs';
import { readPhoto } from '@/lib/photo.mjs';
import { areaOf, areasOf, holds, searchArea } from '@/lib/areas.mjs';
import { OPEN_BOX_M, OPEN_ON_RIDER, OPEN_PLACE, OPEN_PLACE_BOX_M, OPEN_PLACE_PHONE_BOX_M, FAILURE_TEXT, boxAround, browserOf, deviceOf, failureText } from '@/lib/location.mjs';
import { askPlacesOf, pickShots, routeId } from '@/lib/street-photos.mjs';
import { changedStretches, labelsFor, refineNote, restoreNote, versionList, wishChain, withoutPlainLoop } from '@/lib/versions.mjs';
import { MAX_VIA, NEW_RIDE_POINTS, NO_POINTS, addStop, backToStart, effective, getPoint, hasLength, isComplete, kindOf, movePoint, namePoint, needsLength, placesOf,
    reachOf, removeStop, rideFields, sameRide, setLoop, setPoint, viaId, viaIndex, withDefaults } from '@/lib/ride-points.mjs';
import { DEMO, TOUR, TOUR_KEY, advance, fillOf, forPhone, near, sameWords, settle, shouldOffer, stepAt, tourWords, typingDelays } from '@/lib/tutorial.mjs';
import { meanAlong, pathLength } from '@/lib/route-heat.mjs';
import { whyRoute } from '@/lib/route-words.mjs';
import { guardTaps, tapGuarded } from '@/lib/tap-guard.mjs';
import { CHOICE_TEXT, LOOP_ASK, LOOP_LENGTH_ASK, LOOP_PICKS, earlierOf, holdsWish, keptReply, lengthIn, lengthReply, loopAfter, LOOP_STOP_REPLY, nextStep, quoteWish, setupReply,
    loopGuide, shortestGuide, wishOf, withLimits } from '@/lib/conversation.mjs';

// Leaflet needs the browser's window, so the map is only rendered in the browser
const loadMap = () => import('@/components/HexMap');
const HexMap = dynamic(loadMap, { ssr: false });

const THEME_KEY = 'cycleur-theme';                       // read before the first paint by app/layout.jsx
const ADVISOR_HOLD_MS = 2 * 60 * 1000;   // longer than an advisor turn may run (ADVISOR_BUDGET_S, 60 s)
const toLatLng = routes => routes.flatMap(r => r.geometry.coordinates.map(([lon, lat]) => [lat, lon]));
// The corners of the box round some points ([[lat, lng], ...]), and the same box made bigger by a share of its size each way
const boundsOf = pts => [[Math.min(...pts.map(p => p[0])), Math.min(...pts.map(p => p[1]))], [Math.max(...pts.map(p => p[0])), Math.max(...pts.map(p => p[1]))]];
const grow = ([[s, w], [n, e]], k) => [[s - (n - s) * k, w - (e - w) * k], [n + (n - s) * k, e + (e - w) * k]];
const TWEAK_MIN_M = 300;      // a fine-tune's stretch shorter than this is a kink, not a change worth showing
const TOUR_CARD_ROOM = 388 + 14 - 40;   // a computer's tour card left of the routes on the map, past the 40px the map keeps anyway
const DOCK_BOTTOM = 20;                 // a computer's dock: this far above the window's bottom (global.css .dock)
const TOUR_SHOT_ROOM = 13 + 100;        // a street photo's card may hang below its dot (HexMap, shots): kept clear of the message box
const TOUR_SPILL = 80;                  // a card on the map runs this far past the route's side (a street photo's, the route's own)
const TOUR_GLIDE_S = 1.6;               // the tour's map glides this slowly to the routes a step is about (s), so it can be followed
const TOUR_WHOLE_S = 1.1;               // a fine-tune: the map first shows the whole ride with the change on it (s),
const TOUR_WHOLE_MS = 800;              //   holds it this long, then glides in to the stretch
const TYPE_AFTER_MS = 420;              // the tour starts typing its words this long after its card shows
const ROUTE_DOUBLE_TAP_MS = 400;        // a phone: a second tap on the same route this soon opens the conversation to it

// The phone's drawer: the strip of the screen left in view when it is open, and the edge a finger pulls it open from
const DRAWER_STRIP = 64, DRAWER_EDGE = 22;
const SIDE_DEFAULT = 272, SIDE_MIN = 220, SIDE_MAX = 420, SIDE_RAIL = 60, SIDE_COLLAPSE = 150;   // dragged narrower than SIDE_COLLAPSE: rail
// What the Layers menu can hide (place names and traffic have their own settings)
const DEFAULT_LAYERS = { routes: true, points: true, areas: true, photos: true };
// A destination this close to the start (metres) means "back to the start": a round trip
const SAME_PLACE_M = 30;
// There is no Confirm: the shortest route is planned this long after the last change to a ride whose points are all set
const AUTO_PLAN_MS = 400;
const metresApart = (a, b) => Math.hypot((a.lat - b.lat) * 111320, (a.lng - b.lng) * 111320 * Math.cos((a.lat * Math.PI) / 180));
const newId = () => `ride-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
const uid = () => (typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : newId());

// Words (or a photo) sent before the points are set, and the fixed reply they get (lib/conversation.mjs): shown, never saved
function setupPair(sent, picture = null, reply = setupReply(sent, !!picture)) {
    const id = uid();
    return [{ id: `setup-${id}-user`, role: 'user', text: sent, setup: true, ...(picture ? { image: picture.thumb } : {}) },
        { id: `setup-${id}-reply`, role: 'assistant', text: reply, setup: true }];
}

// Words typed before the map opens (the home screen, or the entry page), handled as waitForPoints handles words typed on
// the map: a length in them ("a 6 km loop") is where the loop's slider starts (km), and words that are only a length are
// not a wish (ask stays empty) and get the length's own reply.
function firstWords(text) {
    const length = lengthIn(text);
    if (length?.only) return { messages: setupPair(text, null, lengthReply(length.km, null)), ask: '', km: length.km };
    return { messages: setupPair(text), ask: text, km: length?.km ?? null };
}
const panelWidth = () => Math.min(420, Math.max(340, window.innerWidth * 0.28));   // matches --panel-w in the CSS
const PANEL_GAP = 20;                                                                 // the panel floats this far from the sidebar (--panel-gap)

// The route a saved version follows. Older versions of the app could also lock the selected route: that counts as chosen.
const chosenOf = v => v.chosen || (v.locked ? v.selected || null : null);

// A setting kept in this browser under `key` (value: a string, or null to remove it), once `ready` (the saved ones are read
// first, so the defaults never overwrite them)
function useKept(key, value, ready) {
    useEffect(() => {
        if (!ready) return;
        try {
            if (value === null) localStorage.removeItem(key);
            else localStorage.setItem(key, value);
        } catch { /* not kept */ }
    }, [key, value, ready]);
}

// A point about halfway along a route: where its card is pinned when the results arrive
function middleOf(route) {
    const c = route.geometry.coordinates;
    const [lon, lat] = c[Math.floor(c.length / 2)];
    return { lat, lng: lon };
}

export default function Home() {
    const { user, entry, consumeEntry } = useAuth();
    useEffect(() => { consumeEntry(); }, []);
    // The map opens quicker: the connections to the imagery hosts (HexMap.jsx) are opened at once, and the map's code is
    // fetched while the page is idle (on the home screen it is not shown yet)
    preconnect('https://server.arcgisonline.com');
    preconnect('https://services.arcgisonline.com');
    useEffect(() => {
        const fetchMap = () => { loadMap().catch(() => {}); };
        if (!window.requestIdleCallback) { const timer = setTimeout(fetchMap, 1500); return () => clearTimeout(timer); }
        const idle = window.requestIdleCallback(fetchMap, { timeout: 4000 });
        return () => window.cancelIdleCallback(idle);
    }, []);
    const WIDTH_KEY = 'cycleur-sidebar-width' + ':' + user.uid;
    const SCHEME_KEY = 'cycleur-cell-colours' + ':' + user.uid;
    const MAP_COLOURS_KEY = 'cycleur-map-colours' + ':' + user.uid;
    const SOURCE_KEY = 'cycleur-score-source' + ':' + user.uid;
    const LIMITS_KEY = 'cycleur-detour-limits' + ':' + user.uid;
    const TRAFFIC_KEY = 'cycleur-traffic-colours' + ':' + user.uid;
    const ROUTE_COLOURS_KEY = 'cycleur-route-colours' + ':' + user.uid;
    const LAYERS_KEY = 'cycleur-layers' + ':' + user.uid;
    const { rides, loaded: ridesLoaded, saveRide, persistRide, getRide, cachedRide, prefetchRide, holdRide, releaseRide, adoptRide, deleteRide,
        clearRides: clearSavedRides, error: persistenceError } = useRideHistory(user.uid);
    const { memories, error: memoryError, remember, forget, forgetAll } = useMemories(user.uid);
    // The ride on screen. A ride starts with two taps on the map and a description; later messages are questions.
    const [rideId, setRideId] = useState(null);
    const rideRef = useRef(null);
    rideRef.current = rideId;
    const [points, setPoints] = useState(NO_POINTS);       // the planned ride: start, stops, destination, or a start and a loop length
    const [draft, setDraft] = useState(NEW_RIDE_POINTS);     // what the fields show; becomes `points` once planned (by itself)
    const [phase, setPhase] = useState('idle');              // idle (picking points) | planning | ready | running | done
    const [versionId, setVersionId] = useState(null);
    const restored = useRef(null);
    const savedActivity = useRef(null);
    const [plan, setPlan] = useState(null);                  // {shortest, cells}
    const [values, setValues] = useState({});                // H3 cell -> match (0 poor .. 1 good, null = no score)
    const valueUpdates = useMemo(() => latestBatch(setValues), []);
    useEffect(() => () => valueUpdates.cancel(), [valueUpdates]);
    const collected = useRef({});                            // the same values, readable from inside the stream callback
    const [progress, setProgress] = useState({ done: 0, total: 0 });
    const [understood, setUnderstood] = useState(null);      // the preference event: what Gemini understood
    const [expand, setExpand] = useState(null);              // the latest expand event: the search allowed longer routes
    const [result, setResult] = useState(null);
    const [asked, setAsked] = useState('');                  // the description the routes were planned for
    // the description is already in the conversation (sent while the points were set or the shortest route was found):
    // the planning turn does not show it a second time
    const [askedEcho, setAskedEcho] = useState(false);
    const [askedPhoto, setAskedPhoto] = useState(null);      // ... and the photo sent with it: {image, thumb} (lib/photo.mjs)
    const [thinking, setThinking] = useState(null);          // {start, end} of the route planning, for "Thought for 8s"
    const [failure, setFailure] = useState('');              // the route planning failed
    const [message, setMessage] = useState('');              // a hint shown at the top of the map (wrong tap, no route)
    const [focus, setFocus] = useState(() => (OPEN_ON_RIDER ? null : { key: 'open', points: boxAround(OPEN_PLACE, OPEN_PLACE_BOX_M) }));
    const job = useRef({ id: 0, abort: null });

    // Route cards: the pinned (selected) route and where its card sits, the route under the pointer, and the route the
    // conversation follows (the other routes fade once one is chosen).
    const [selected, setSelected] = useState(null);
    const [pin, setPin] = useState(null);                    // {latlng, delay}
    const [chosen, setChosen] = useState(null);
    const [unlit, setUnlit] = useState(false);             // a tap on the map put the selected route back among the others
    useEffect(() => { setUnlit(false); }, [selected, result]);
    // Traffic the advisor last looked at, for colouring the route it was about. Never saved: it is old in minutes.
    const [traffic, setTraffic] = useState(null);
    const [trafficColours, setTrafficColours] = useState(true);
    // Appearance: light | dark, for this browser (not per account: it applies before anyone signs in, see app/layout.jsx)
    const [theme, setTheme] = useState('light');

    // Follow-up conversation. Once a route is chosen, questions go to the ride advisor, which is given that
    // route and the earlier turns of the ride.
    const [entryWords] = useState(() => (entry?.view === 'map' && entry.text ? firstWords(entry.text) : null));
    const [messages, setMessages] = useState(() => entryWords?.messages || []);
    const [advisorSteps, setAdvisorSteps] = useState([]);    // the "Thinking" lines of the answer being worked on
    const advisorJob = useRef(null);                         // AbortController of that answer
    useEffect(() => () => { job.current.abort?.abort(); advisorJob.current?.abort(); }, []);
    // Earlier turns of this ride (a description and its result, or questions and answers), kept when the ride is
    // described again or its points are moved
    const [history, setHistory] = useState([]);
    // Versions (lib/versions.mjs): where the version on screen came from, the earlier version shown alone on the map
    // ({id, n, ride, error}; ride is null while it is read), and the versions made or read on this page (version id -> its
    // snapshot), so showing one again does not wait for the API
    const [origin, setOrigin] = useState(null);
    const [viewing, setViewing] = useState(null);
    const versionCache = useRef(new Map());
    const viewJob = useRef(null);
    // Moving a point: the field being filled ('origin', 'destination', 'via0', ...), and the point under the
    // pointer whose "Adjust" button is showing
    const [adjusting, setAdjusting] = useState(null);
    // Bumps when a route is chosen: the message box ripples once, and from then on messages are questions
    const [pulse, setPulse] = useState(0);
    const [pending, setPending] = useState(false);
    const [text, setText] = useState('');
    const [photo, setPhoto] = useState(null);                // the photo in the message box: {image, thumb}, or {busy} while it is read
    const photoJob = useRef(0);
    // The home screen (view 'home') or the map (view 'map'). A ride described on the home screen waits in pendingAsk
    // until its start and destination are tapped, then it is planned.
    const [view, setView] = useState(entry?.view || 'home');
    usePageEngagement(view);
    const [homeText, setHomeText] = useState(entry?.view === 'home' ? entry.text : '');
    const [pendingAsk, setPendingAsk] = useState(entryWords ? entryWords.ask : '');
    const [pendingPhoto, setPendingPhoto] = useState(null);  // a photo sent with it, waiting the same way
    // The description the routes on screen were planned for, kept when the points move after them: {text, photo, wish}. With
    // the new shortest route in, "Plan my ride" plans it again for the new points (the wish as understood, not read again).
    const [reuse, setReuse] = useState(null);
    const goAfterPlan = useRef(false);                       // a waiting description goes on once the shortest route is in ("Find my loop")
    const planFrom = useRef(null);                           // {before, had}: what the shortest route being found was planned from
    const inFlight = useRef(null);                           // {job, text, photo, wish, mine, started}: a description being read or planned
    // A ride back to the start with no place to pass: its round of questions, asked as soon as it is set (lib/conversation.mjs).
    // null before, 'asked' while the card waits, then what was picked: 'loop' (a length: its card holds the slider) or 'stop'
    // (a place to pass). And a length typed before (the length card starts at it).
    const [loopRound, setLoopRound] = useState(null);
    const planTried = useRef(null);                          // the draft planned last: one that failed is not tried again as it is
    const [typedKm, setTypedKm] = useState(entryWords?.km ?? null);
    // A question that needs a route (the weather, the sunset, ...) asked while none is ticked: {text, topic}, asked once a
    // route is ticked
    const [kept, setKept] = useState(null);
    // A change to the routes on the map while none is ticked (lib/conversation.mjs): the choice card it got is the last message
    // (message.choice); `ticking` is its id once "Tick a route" was pressed. The photo sent with it, by card id (only its small
    // copy is saved).
    const [ticking, setTicking] = useState(null);
    const choicePhotos = useRef(new Map());

    // The cells on the map. heat: off | scan (predicting) | settle (done, fading by itself) | hidden | shown (toggle)
    const [heat, setHeat] = useState('off');
    const [scanKey, setScanKey] = useState(null);
    const [scoring, setScoring] = useState(null);            // {done, total} while the places are scored ahead of planning
    const [basemap, setBasemap] = useState('satellite');        // a computer and a phone both open on the satellite view
    const pickBasemap = style => { track('map_layer_change', { layer: 'basemap' }); setBasemap(style); };
    const [labels, setLabels] = useState(true);
    const [layers, setLayers] = useState(DEFAULT_LAYERS);   // which of the map's layers are drawn (Layers menu)
    // Every switch of a layer by the rider goes through here
    const showLayer = (key, on) => {
        track('map_layer_change', { layer: key, shown: on });
        if (key === 'labels') setLabels(on);
        else if (key === 'traffic') setTrafficColours(on);
        else setLayers(current => ({ ...current, [key]: on }));
    };
    // Reported once per visit for each preference: a colour picker changes many times a second
    const reported = useRef(new Set());
    const prefer = (preference, set) => value => {
        if (!reported.current.has(preference)) { reported.current.add(preference); track('preference_update', { preference }); }
        set(value);
    };
    const [heatWanted, setHeatWanted] = useState(true);      // phone: the Heatmap setting, on unless turned off (see mapHeat)
    const [regions, setRegions] = useState([]);              // the areas we cover (lib/areas.mjs), each outlined on the map
    const mapCentre = useRef(null);                          // the middle of the map, for searching typed places
    // The rider's own position, as in Google Maps: the first press asks for it, flies there and makes it the start (while
    // the fields can change); the next ones do the same when the map has moved away or the start is somewhere else, and a
    // press while the map is on the rider (already the start) turns it off
    const location = useLocation();
    const flyToMe = useRef(false);                           // the next position fix centres the map
    const startToMe = useRef(false);                         // ... and becomes the start (startHere)
    const quietAsk = useRef(false);                          // asked when the map opened, not from a press: a "no" is not told
    const meCentred = useRef(false);                         // the rider is in the middle of the open part of the map (HexMap tells)
    const greeted = useRef(false);                           // the map has opened on the rider (autoStart), once per page load
    const [locBlocked, setLocBlocked] = useState(null);      // a phone, the position refused from a press: {here, browser} (LocationBlocked)
    const pressLocate = () => {
        track('feature_use', { feature: 'locate_me' });
        quietAsk.current = false;
        if (location.status === 'on' && location.me) {
            // nothing but the compass prompt, if iOS has not asked yet (the map opened without a tap): then this press is
            // for the way the rider faces, and does not turn the position off
            const askedCompass = location.start();
            const moved = startHere(location.me, true);
            if (!moved && meCentred.current && !askedCompass) location.stop();
            else setFocus({ key: `me-${Date.now()}`, points: boxAround(location.me) });
            return;
        }
        flyToMe.current = true;
        startToMe.current = true;
        greeted.current = true;                              // the press flies close in; the map does not open on the city too
        if (location.status === 'asking') return;
        setMessage('');
        location.start();
    };
    useEffect(() => {
        if (!location.me) return;
        if (hereFor) { placeHere(hereFor, location.me); setHereFor(null); }
        if (startToMe.current) { startToMe.current = false; startHere(location.me, true); }
        if (flyToMe.current) { flyToMe.current = false; setFocus({ key: `me-${Date.now()}`, points: boxAround(location.me) }); }
    }, [!!location.me]);  // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => {
        if (!FAILURE_TEXT[location.status]) return;
        const here = hereFor;
        setHereFor(null);
        flyToMe.current = false;
        startToMe.current = false;
        // Asked when the map opened, a "no" is not told; on a phone, a position that could not be found is (nothing else
        // would show why the map is not on the rider). An iPhone is told where its Settings switch is.
        // On a phone a "no" to a press opens a window over everything that says where the switch is, and asks again from it
        const device = deviceOf(navigator);
        if (narrow && location.status === 'denied' && !quietAsk.current) setLocBlocked({ here, browser: browserOf(navigator) });
        else if (!quietAsk.current || (device.handheld && location.status !== 'denied')) setMessage(failureText(location.status, device));
        quietAsk.current = false;
    }, [location.status]);
    // With OPEN_ON_RIDER only (off: the map opens on OPEN_PLACE, and the position is asked for when a locate button is
    // pressed). Once the map opens (from the home screen, "Open the map first", or a ride described there): the rider's position is
    // asked for straight away, so the ride starts there and the map opens on it (see autoStart). Allowed already, it is
    // just used; refused in this browser, nothing is asked (the button still asks). Once per page load; turned off with
    // the button, it stays off.
    const locationTried = useRef(false);
    useEffect(() => {
        if (!OPEN_ON_RIDER || view !== 'map' || locationTried.current || location.status !== 'off') return;
        locationTried.current = true;
        const ask = () => { quietAsk.current = true; location.start(); };
        if (!navigator.permissions?.query) { ask(); return; }
        navigator.permissions.query({ name: 'geolocation' }).then(permission => {
            if (permission.state === 'granted') location.start();
            else if (permission.state === 'prompt') ask();
        }, ask);
    }, [view]);  // eslint-disable-line react-hooks/exhaustive-deps
    const [scoreSource, setScoreSource] = useState('precomputed');   // precomputed (scores made in advance, fast) | live (by the model, now)
    const [liveScores, setLiveScores] = useState(true);       // false where the deployment offers precomputed scores only (GKE)
    const [about, setAbout] = useState(false);                // About (How Cycleur works) offered: Cloud Run, once /api/config says so
    // How much longer than the shortest route the options may be: {detour: share of it, km}, the smaller one wins; one of
    // the searches in SearchMenu (Close, Balanced, Wide)
    const [limits, setLimits] = useState(DEFAULT_LIMITS);
    // Live scores run on all 6 GPUs: the switch in Help (or choosing Live while they are off) turns them on for 1.5 hours
    // with the password, typed into the message box; only the switch turns them off
    const gpu = useGpuWarm(liveScores, scoreSource === 'live');
    // {purpose: 'on' | 'off', attempt, error, busy, live} while the box asks for the GPU password (live: Live was chosen,
    // so cancelling goes back to precomputed scores)
    const [secret, setSecret] = useState(null);
    const limitFields = { max_detour: limits.detour, max_extra_m: limits.km * 1000 };
    // Cell colours: {id: aurora | viridis | custom, custom: {poor, middle, good}}; blue to orange unless chosen otherwise
    const [scheme, setScheme] = useState({ id: 'custom', custom: DEFAULT_CUSTOM });
    const scale = useMemo(() => makeScale(scheme), [scheme]);
    // The phone's key to the heatmap (MapCorner): the scale's colours from good to poor
    const heatKeyColours = useMemo(() => ({ good: scale.color(1), q1: scale.color(0.75), mid: scale.color(0.5), q3: scale.color(0.25), poor: scale.color(0) }), [scale]);
    // Colours of the Map basemap, one per kind of feature (mapStyle.js)
    const [mapColours, setMapColours] = useState(DEFAULT_MAP_COLOURS);
    // Route line colours (Settings > Appearance): null keeps the built-in palette
    const [routeColours, setRouteColours] = useState(null);
    const routeLook = useMemo(() => routePalette(routeColours), [routeColours]);
    const zoom = useRef(null);                               // {zoomIn, zoomOut}, given by the map
    const composerInput = useRef(null);

    // Layout. sidebarOpen is null until the screen size is known (CSS decides meanwhile). The sidebar's width can be
    // dragged; the conversation on the right can be hidden.
    const [sidebarOpen, setSidebarOpen] = useState(null);
    const [sideWidth, setSideWidth] = useState(SIDE_DEFAULT);
    const [resizing, setResizing] = useState(false);
    const [convoHidden, setConvoHidden] = useState(false);
    const appRef = useRef(null);
    const [narrow, setNarrow] = useState(false);
    // A phone's first view is framed behind the home screen, before its own layout is known: OPEN_PLACE is framed again
    // when the map opens, unless the map has been sent somewhere else (a ride)
    useEffect(() => {
        if (narrow && view === 'map') setFocus(f => (f?.key === 'open' ? { key: 'open-phone', points: boxAround(OPEN_PLACE, OPEN_PLACE_PHONE_BOX_M) } : f));
    }, [narrow, view]);
    const [panelW, setPanelW] = useState(380);
    const sideOpen = sidebarOpen ?? !narrow;
    const [sheetLayout, setSheetLayout] = useState({ height: 200, expanded: false });
    const [restoreSheet, setRestoreSheet] = useState(0);
    const [mapSheet, setMapSheet] = useState(false);              // the phone map's layers button: the map style and the heatmap
    const layersButton = useRef(null);
    const [mobileField, setMobileField] = useState(null);         // the chip open in the phone's row of points
    const [addressTyping, setAddressTyping] = useState(false);    // ...and typed in (the keyboard is up for it)
    const pointsExpanded = mobileField !== null && addressTyping;
    const onSheetLayout = useCallback(layout => setSheetLayout(layout), []);
    // The phone's rides drawer, as in Claude's app: the whole screen (.stage) slides right as a card with rounded corners,
    // leaving a strip of it in view, and uncovers the rides underneath, which brighten as it goes (.drawer-dim). A finger
    // pulls it from the left edge, or back from the rides or the strip, and the screen follows the finger, either way, as
    // long as it is down; let go, it finishes the way it was going (or, held still, the nearer way).
    // The screen's rounded corners are a clip (iOS does not round what the map draws with overflow alone), so its shadow is
    // a box of its own behind it (.stage-shadow), moved with it.
    const stage = useRef(null);
    const stageShadow = useRef(null);
    const drawerDim = useRef(null);
    const unclipRef = useRef(null);         // takes the clip off once the screen is back in place
    useEffect(() => {
        if (!narrow) return undefined;
        const app = appRef.current;
        let g = null;
        const travel = () => stage.current.offsetWidth - DRAWER_STRIP;
        const moving = [stage, stageShadow];
        const place = x => {
            const w = travel(), at = x > w ? w + (x - w) * 0.2 : Math.max(x, 0);     // past open it gives a little, then stops
            moving.forEach(r => { if (r.current) r.current.style.transform = `translateX(${at}px)`; });
            drawerDim.current.style.opacity = String(1 - Math.min(at / w, 1));
        };
        const start = e => {
            if (e.touches.length !== 1 || app.dataset.view !== 'map' || !stage.current || !drawerDim.current) return;
            const open = app.dataset.side === 'open';
            if (!e.target.closest(open ? '.sidebar, .drawer-catch' : '.drawer-edge')) return;
            const t = e.touches[0];
            g = { x: t.clientX, y: t.clientY, open, active: false, last: t.clientX, at: performance.now(), v: 0 };
        };
        const move = e => {
            if (!g || e.touches.length !== 1) return;
            const t = e.touches[0], dx = t.clientX - g.x, dy = t.clientY - g.y;
            if (!g.active) {
                if (Math.abs(dy) > 10 && Math.abs(dy) > Math.abs(dx)) { g = null; return; }      // the rides list scrolls
                if (Math.abs(dx) < 8) return;
                g.active = true;
                g.x = t.clientX;
                app.dataset.drawerMoving = '';
                app.dataset.drawerClip = '';
                [...moving.map(r => r.current), drawerDim.current].forEach(el => { if (el) el.style.transition = 'none'; });
            }
            e.preventDefault();
            const now = performance.now();
            g.v = 0.8 * (t.clientX - g.last) / Math.max(now - g.at, 1) + 0.2 * g.v;          // px per ms, rightwards positive
            g.last = t.clientX; g.at = now;
            place((g.open ? travel() : 0) + t.clientX - g.x);
        };
        const end = () => {
            const was = g;
            g = null;
            if (!was?.active) return;
            const x = (was.open ? travel() : 0) + was.last - was.x;
            const v = performance.now() - was.at > 90 ? 0 : was.v;
            const open = Math.abs(v) > 0.3 ? v > 0 : x > travel() / 2;
            // From where the finger left it, the CSS transition takes the screen the rest of the way
            delete app.dataset.drawerMoving;
            app.dataset.side = open ? 'open' : 'closed';
            moving.forEach(r => { if (r.current) r.current.style.transition = r.current.style.transform = ''; });
            drawerDim.current.style.transition = drawerDim.current.style.opacity = '';
            setSidebarOpen(open);
            if (!open) unclip();
        };
        // the rounded clip stays until the screen is back in place (its corners square as it lands)
        let unclipping = null;
        const unclip = () => {
            clearTimeout(unclipping);
            unclipping = setTimeout(() => { if (app.dataset.side !== 'open' && !('drawerMoving' in app.dataset)) delete app.dataset.drawerClip; }, 420);
        };
        unclipRef.current = unclip;
        app.addEventListener('touchstart', start, { passive: true });
        app.addEventListener('touchmove', move, { passive: false });
        app.addEventListener('touchend', end);
        app.addEventListener('touchcancel', end);
        return () => {
            clearTimeout(unclipping);
            app.removeEventListener('touchstart', start); app.removeEventListener('touchmove', move);
            app.removeEventListener('touchend', end); app.removeEventListener('touchcancel', end);
        };
    }, [narrow]);
    // opened or closed by a button (not a finger): clipped as it goes, unclipped once it is back
    useEffect(() => {
        const app = appRef.current;
        if (!narrow || !app) return;
        if (sideOpen) app.dataset.drawerClip = '';
        else if ('drawerClip' in app.dataset) unclipRef.current?.();
    }, [narrow, sideOpen]);
    // A tap that only puts something away (a sheet, a dialog, a menu, the drawer; on a touch screen also the keyboard) does
    // not also drop a point on the map under it (lib/tap-guard.mjs; pickPoint)
    useEffect(() => {
        const BACKDROPS = '.phone-sheet-backdrop, .dialog-backdrop, .auth-backdrop';
        const MENUS = '.map-legend, .help-menu, .ride-menu, .account-card, .mb-panel, .sm-menu, .route-picker[data-list]';
        const down = e => {
            const target = e.target;
            if (!(target instanceof Element)) return;
            const field = document.activeElement;
            const typing = e.pointerType === 'touch' && field !== target && field?.matches?.('input:not([type="checkbox"]):not([type="radio"]):not([type="range"]), textarea')
                // ...but a point being edited (its chip typed in) goes where the map is tapped: that is what editing it is for
                && !(field.closest('.route-picker') && target.closest('.map-area'));
            const backdrop = [...document.querySelectorAll(BACKDROPS)].some(box => box === target);
            const menu = [...document.querySelectorAll(MENUS)].some(box => !box.contains(target));
            if (typing || backdrop || menu || target.closest('.drawer-catch')) guardTaps();
        };
        document.addEventListener('pointerdown', down, true);
        return () => document.removeEventListener('pointerdown', down, true);
    }, []);
    // A chip opened on a phone (no keyboard yet) waits for a tap on the map; a press anywhere else closes it again
    useEffect(() => {
        if (!narrow || mobileField === null || addressTyping) return undefined;
        const app = appRef.current;
        const away = e => {
            if (e.target.closest?.('.map-area')) return;
            setMobileField(null);
            setAdjusting(null);
        };
        app.addEventListener('pointerdown', away, true);
        return () => app.removeEventListener('pointerdown', away, true);
    }, [narrow, mobileField, addressTyping]);
    const [settingsLoaded, setSettingsLoaded] = useState(false);
    // The tour (lib/tutorial.mjs, components/Tutorial.jsx): {i} the step shown, or null. The rider's own search settings while
    // the tour plans with its own.
    const [tour, setTour] = useState(null);
    const tourKept = useRef(null);
    const tourIndex = tour?.i;
    // (a phone lays each step out for its small screen: lib/tutorial.mjs forPhone)
    const tourStep = useMemo(() => {
        const step = tourIndex === undefined ? null : stepAt(tourIndex);
        return narrow ? forPhone(step) : step;
    }, [tourIndex, narrow]);
    // On a phone: where the tour's card is (so the map frames the step's places clear of it; a computer: a card at the top of
    // the map), and how the conversation is set for the step ('away', 'closed', 'half')
    const [tourCard, setTourCard] = useState(null);
    const tourSheet = narrow && tourStep ? tourStep.sheet || null : null;

    // Light around the message box while the app works: 'on' springs in and turns, 'settle' swells once and fades
    const busy = phase === 'running' || pending;
    const [glow, setGlow] = useState('off');
    useEffect(() => {
        if (busy) setGlow('on');
        else setGlow(g => (g === 'on' ? 'settle' : g));
    }, [busy]);
    useEffect(() => {
        if (glow !== 'settle') return undefined;
        const t = setTimeout(() => setGlow('off'), 900);
        return () => clearTimeout(t);
    }, [glow]);

    useEffect(() => {
        // Discard legacy ride storage without reading or uploading its contents.
        try {
            for (let i = localStorage.length - 1; i >= 0; i--) {
                const key = localStorage.key(i);
                if (key === 'cycleur-rides-v2' || key?.startsWith('cycleur-rides-v2:')) localStorage.removeItem(key);
            }
        } catch { /* Device settings and Firebase auth storage are left intact. */ }
        setRideId(newId());
        const phone = window.matchMedia('(max-width: 600px)');
        const apply = () => { setNarrow(phone.matches); setSidebarOpen(!phone.matches); };
        const resize = () => setPanelW(panelWidth());
        apply();
        resize();
        phone.addEventListener('change', apply);
        window.addEventListener('resize', resize);
        try {
            const width = Number(localStorage.getItem(WIDTH_KEY));
            if (width >= SIDE_MIN && width <= SIDE_MAX) setSideWidth(width);
            if (localStorage.getItem(SOURCE_KEY) === 'live') setScoreSource('live');
            if (localStorage.getItem(TRAFFIC_KEY) === 'off') setTrafficColours(false);
            if (localStorage.getItem(THEME_KEY) === 'dark') setTheme('dark');
            const savedLimits = JSON.parse(localStorage.getItem(LIMITS_KEY) || 'null');
            const savedTier = tierOf(savedLimits);
            if (savedTier) setLimits({ detour: savedTier.detour, km: savedTier.km });
            const painted = JSON.parse(localStorage.getItem(MAP_COLOURS_KEY) || 'null');
            if (painted && typeof painted === 'object') setMapColours({ ...DEFAULT_MAP_COLOURS, ...painted });
            const colours = JSON.parse(localStorage.getItem(SCHEME_KEY) || 'null');
            if (colours && ['aurora', 'viridis', 'custom'].includes(colours.id)) setScheme({ id: colours.id, custom: { ...DEFAULT_CUSTOM, ...colours.custom } });
            const lines = JSON.parse(localStorage.getItem(ROUTE_COLOURS_KEY) || 'null');
            if (isRouteColours(lines)) setRouteColours(lines);
            const shown = JSON.parse(localStorage.getItem(LAYERS_KEY) || 'null');
            if (shown && typeof shown === 'object') {
                setLayers(Object.fromEntries(Object.keys(DEFAULT_LAYERS).map(key => [key, shown[key] !== false])));
                if (shown.labels === false) setLabels(false);
                if (shown.heatOn === false) setHeatWanted(false);   // (heatOn: kept since it is on by default; the old heat key was the off default)
            }
        } catch { /* Device settings are unavailable. */ }
        setSettingsLoaded(true);
        return () => { phone.removeEventListener('change', apply); window.removeEventListener('resize', resize); };
    }, []);

    // The settings of this browser, kept once the saved ones are read (above)
    useKept(WIDTH_KEY, String(sideWidth), settingsLoaded);
    useKept(SCHEME_KEY, JSON.stringify(scheme), settingsLoaded);
    useKept(MAP_COLOURS_KEY, JSON.stringify(mapColours), settingsLoaded);
    // (while the tour runs it plans with its own settings: the rider's are put back after it, and never overwritten meanwhile)
    useKept(SOURCE_KEY, scoreSource, settingsLoaded && !tour);
    useKept(ROUTE_COLOURS_KEY, routeColours ? JSON.stringify(routeColours) : null, settingsLoaded);
    useKept(LAYERS_KEY, JSON.stringify({ ...layers, labels, heatOn: heatWanted }), settingsLoaded);
    useKept(LIMITS_KEY, JSON.stringify(limits), settingsLoaded && !tour);
    useKept(TRAFFIC_KEY, trafficColours ? 'on' : 'off', settingsLoaded);

    // The picture the rider chose in the app (Settings, or the account card), for every Avatar
    useEffect(() => {
        const read = new AbortController();
        loadCustomAvatar(user.uid, read.signal).catch(() => { /* their Google photo or initials stay */ });
        return () => read.abort();
    }, [user.uid]);

    // A deployment without live scores (GKE): precomputed only, whatever this browser chose before, and no About
    useEffect(() => {
        let alive = true;
        DataService.Config().then(config => {
            if (!alive) return;
            setAbout(config.live_scores !== false);
            if (config.live_scores !== false) return;
            setLiveScores(false);
            setScoreSource('precomputed');
        }).catch(() => { /* keep both */ });
        return () => { alive = false; };
    }, []);

    // The theme lives on <html> (global.css: :root[data-theme="dark"]), so the sidebar, menus and dialogs all follow it
    useEffect(() => {
        if (!settingsLoaded) return;
        if (theme === 'dark') document.documentElement.dataset.theme = 'dark';
        else delete document.documentElement.dataset.theme;
        try { localStorage.setItem(THEME_KEY, theme); } catch { /* not kept */ }
    }, [theme, settingsLoaded]);

    useEffect(() => {
        DataService.Regions().then(found => setRegions(areasOf(found)), () => setMessage('Could not load the areas we cover. Please reload the page.'));
    }, []);

    // Drag the sidebar's edge: it follows the pointer 1:1 (no animation while dragging) anywhere between its narrowest and
    // widest, and simply stops at the ends. Dragged well past the narrow end it becomes the icon rail (and back): that one
    // change is animated, while the pointer is still down. Letting go changes nothing: the sidebar stays exactly where it is.
    function startResize(event) {
        if (narrow || event.button !== 0) return;
        event.preventDefault();
        const handle = event.currentTarget;
        handle.setPointerCapture(event.pointerId);
        const startX = event.clientX;
        const startW = sideOpen ? sideWidth : SIDE_RAIL;
        const app = appRef.current;
        let width = startW, open = sideOpen, snap = 0;
        setResizing(true);
        const move = e => {
            const raw = startW + e.clientX - startX;
            const nowOpen = raw >= SIDE_COLLAPSE;
            width = nowOpen ? Math.round(Math.min(SIDE_MAX, Math.max(SIDE_MIN, raw))) : SIDE_RAIL;
            if (nowOpen !== open) {
                open = nowOpen;
                app.dataset.resizing = 'snap';                  // global.css animates this step only
                clearTimeout(snap);
                snap = setTimeout(() => { if (app.dataset.resizing === 'snap') app.dataset.resizing = 'true'; }, 320);
            }
            app.style.setProperty('--left', `${width}px`);
            app.dataset.side = open ? 'open' : 'closed';
        };
        const end = () => {
            handle.removeEventListener('pointermove', move);
            clearTimeout(snap);
            app.dataset.side = open ? 'open' : 'closed';      // React only writes the attribute when its value changes
            // The new width is in the page before the dragged one is let go of, so not a frame shows the old width
            flushSync(() => {
                setResizing(false);
                setSidebarOpen(open);
                if (open) setSideWidth(width);
            });
            app.style.removeProperty('--left');
        };
        handle.addEventListener('pointermove', move);
        handle.addEventListener('pointerup', end, { once: true });
        handle.addEventListener('pointercancel', end, { once: true });
    }

    function resizeByKey(event) {
        const step = event.key === 'ArrowRight' ? 16 : event.key === 'ArrowLeft' ? -16 : 0;
        if (!step) return;
        event.preventDefault();
        if (!sideOpen) { if (step > 0) setSidebarOpen(true); return; }
        const next = sideWidth + step;
        if (next < SIDE_MIN) setSidebarOpen(false);
        else setSideWidth(Math.min(SIDE_MAX, next));
    }

    // The version on screen on its own: its points, routes and scores, the route chosen in it, and where it came from
    function versionSnapshot() {
        return { version_id: versionId, points, plan, result, values: result ? collected.current : {}, understood, expand, thinking, progress,
            // locked: false clears the lock older versions of the app saved (choosing a route replaced it)
            selected, chosen, locked: false, asked, asked_image: askedPhoto?.thumb || null, origin };
    }
    function rideSnapshot() {
        const activity = { id: rideId, versionId, count: history.length + messages.length };
        const previous = savedActivity.current;
        const grew = previous?.id !== rideId || previous?.versionId !== versionId || previous?.count !== activity.count;
        const at = grew ? Date.now() : previous.at;
        savedActivity.current = { ...activity, at };
        return { ...versionSnapshot(), id: rideId, at,
            // named after the ride's first description (a version's question), else the first thing asked (not a length typed
            // while the points were set up)
            text: history.find(m => m.role === 'user' && /-question$/.test(m.id || ''))?.text || asked
                || [...history, ...messages].find(m => m.role === 'user' && !m.setup)?.text
                || (askedPhoto || history.some(m => m.image) ? 'Ride from a photo' : 'Ride'),
            messages: messages.filter(m => !m.error), history, summary: result ? resultSummary(result) : '',
        };
    }
    // Persist route snapshots; Advisor conversations are written by the API.
    useEffect(() => {
        if (!rideId || !versionId || !plan || phase === 'running' || phase === 'planning' || pending || ((asked || askedPhoto) && !result)) return;
        if (restored.current === rideId) { restored.current = null; return; }
        saveRide(rideSnapshot());
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [rideId, versionId, plan, asked, askedPhoto, result, messages, history, selected, chosen, phase, pending]);

    // Choosing a route turns the message box from "describe a ride" into "ask about this route" (or change it): ripple once,
    // when the rider ticks it (not when a ride opens with a route ticked already)
    const talking = !!chosen;
    const wasTalking = useRef({ talking: false, rideId: null, chosen: null });
    useEffect(() => {
        const was = wasTalking.current;
        if (talking && !was.talking && was.rideId === rideId) { setPulse(n => n + 1); detachPhoto(); }
        if (chosen && chosen !== was.chosen && was.rideId === rideId) track('route_choose', { route_kind: chosen });
        wasTalking.current = { talking, rideId, chosen };
    }, [talking, rideId, chosen]);  // eslint-disable-line react-hooks/exhaustive-deps

    // Esc gives up point changes that were not confirmed
    useEffect(() => {
        const key = e => { if (e.key === 'Escape') cancelPoints(); };
        window.addEventListener('keydown', key);
        return () => window.removeEventListener('keydown', key);
    }, [adjusting, draft, points, phase]);      // eslint-disable-line react-hooks/exhaustive-deps

    function nextJob() {
        valueUpdates.cancel();
        job.current.abort?.abort();
        job.current = { id: job.current.id + 1, abort: new AbortController() };
        return job.current;
    }

    // Drop an answer that is still being worked on: the ride or its route is about to change
    function stopAdvisor() {
        if (!advisorJob.current) return;
        advisorJob.current.abort();
        advisorJob.current = null;
        setAdvisorSteps([]);
        setPending(false);
    }

    // Clear the ride on screen (the history keeps it)
    function clearRide() {
        nextJob();
        stopAdvisor();
        setVersionId(null);
        setMobileField(null);
        setAdvisorSteps([]);
        collected.current = {};
        setPoints(NO_POINTS); setDraft(NEW_RIDE_POINTS); setPhase('idle'); setPlan(null); valueUpdates.flush({});
        setProgress({ done: 0, total: 0 }); setUnderstood(null); setExpand(null); setResult(null); setAsked(''); setAskedPhoto(null); setScoring(null);
        setThinking(null); setFailure(''); setMessage(''); setSelected(null); setPin(null);
        setChosen(null); setMessages([]); setPending(false); setHeat('off'); setScanKey(null);
        setTraffic(null);
        setConvoHidden(false); setPendingAsk(''); setPendingPhoto(null); setReuse(null); setHistory([]); setAdjusting(null);
        setLoopRound(null); setTypedKm(null); setKept(null); setTicking(null); choicePhotos.current = new Map();
        viewJob.current?.abort();
        setOrigin(null); setViewing(null);
        versionCache.current = new Map();
    }

    // Move the current turn (description and result, and any questions) into the history, before a new one starts
    // drop: a description that was being read or planned when the points moved ({mine, started}): it is not put away, as it is
    // planned again for the new points
    function archiveTurn(drop = null) {
        stopAdvisor();
        setViewing(null);
        if (result && versionId) versionCache.current.set(versionId, versionSnapshot());
        const items = [];
        // a version used again says so (its question was the earlier version's)
        const restored = result && origin?.kind === 'restore' ? versions.find(v => v.id === origin.from)?.n : null;
        if (restored) items.push({ id: `${versionId}-restore`, route_version_id: versionId, role: 'assistant', fixed: true, text: restoreNote(restored) });
        else if ((asked || askedPhoto) && !drop?.started) items.push({ id: result ? `${versionId}-question` : uid(), route_version_id: versionId, role: 'user', text: asked,
            ...(askedPhoto ? { image: askedPhoto.thumb } : {}) });
        if (result) items.push({ id: `${versionId}-result`, route_version_id: versionId, role: 'assistant', text: resultSummary(result),
            ...(origin ? { origin } : {}) });
        else if (failure) items.push({ id: uid(), role: 'assistant', text: failure, error: true });
        items.push(...messages.filter(m => !m.error && m.id !== drop?.mine));
        if (items.length) setHistory(list => [...list, ...items]);
        setMessages([]);
    }

    function newRide() {
        clearRide();
        setText('');
        detachPhoto();
        setRideId(newId());
        setView('map');
        if (narrow) setSidebarOpen(false);
    }

    // The Cycleur logo: back to the home screen with a fresh ride
    function goHome() {
        newRide();
        setHomeText('');
        setView('home');
    }

    // A ride described on the home screen: open the map and wait for the two taps
    function startFromHome(description) {
        newRide();
        setHomeText('');
        const words = firstWords(description);
        setPendingAsk(words.ask);
        setMessages(words.messages);
        setTypedKm(words.km);
    }

    // The points are set and the shortest route is in. Words sent before (or on the home screen) that are only questions are
    // read now, as any message in ③ is. A wish (or a photo) waits for "Plan my ride", so the points can still be moved for
    // free; so does the description of earlier routes after their points moved (reuse). "Find my loop" goes on at once.
    useEffect(() => {
        if (phase !== 'ready' || asked || askedPhoto || !plan) return;
        const go = goAfterPlan.current;
        goAfterPlan.current = false;
        if (pendingAsk || pendingPhoto) {
            if (!holdsWish(pendingAsk, pendingPhoto) || go) planPending();
        } else if (reuse && go) planReuse();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [phase, plan, pendingAsk, pendingPhoto]);

    // "Plan my ride": the waiting description is planned for the points on the map
    function planPending(more = '', morePhoto = null) {
        const description = [pendingAsk, more].filter(Boolean).join('\n'), picture = morePhoto || pendingPhoto;
        setPendingAsk('');
        setPendingPhoto(null);
        // only what was already shown (nothing added now): not shown again
        planRoutes(description, picture, { triage: true, echoed: !more && !morePhoto });
    }
    function planReuse() {
        const again = reuse;
        setReuse(null);
        planRoutes(again.text, again.photo, again.wish ? { wish: again.wish } : { triage: true });
    }
    const planMyRide = () => (pendingAsk || pendingPhoto ? planPending() : reuse ? planReuse() : null);

    // Fork (a ride's menu in the sidebar): a new ride with the same start, destination, routes and scores, saved and
    // opened; the advisor's conversation stays with the original
    async function forkRide(summary) {
        try {
            const ride = await getRide(summary.id);
            const copy = { ...ride, id: newId(), at: Date.now(), messages: [], history: [], summary: ride.result ? resultSummary(ride.result) : '' };
            await persistRide(copy);
            await restore({ ...summary, id: copy.id, points: copy.points });
            track('feature_use', { feature: 'ride_fork' });
        } catch (error) {
            if (error.name !== 'AbortError') setMessage(error.message || 'Could not fork that ride. Please try again.');
        }
    }

    async function restore(summary) {
        const current = nextJob();
        stopAdvisor();
        // A ride read before (or while the pointer rested on it) opens at once; any other is read first, and meanwhile
        // the map flies to its two ends from the list, so the click is answered at once
        let ride = cachedRide(summary);
        let peeked = false;
        if (!ride) {
            const places = placesOf(withDefaults(summary.points));
            if (places.length > 1) {
                setFocus({ key: `peek-${current.id}`, points: places.map(p => [p.lat, p.lng]) });
                peeked = true;
            }
            try { ride = await getRide(summary.id); }
            catch (error) { if (current.id === job.current.id && error.name !== 'AbortError') setMessage(error.message); return; }
            if (current.id !== job.current.id) return;
        }
        adoptRide(ride);
        clearRide();
        setView('map');
        const restoredJob = job.current;
        restored.current = ride.id;
        savedActivity.current = { id: ride.id, versionId: ride.version_id, count: (ride.history?.length || 0) + (ride.messages?.length || 0), at: ride.at };
        setVersionId(ride.version_id);
        setRideId(ride.id);
        loadVersion(ride);
        setOrigin(ride.origin || null);
        setMessages(ride.messages || []);
        setHistory(ride.history || []);
        if (ride.result) {
            // the selected route shows in the heatmap's colours; its card waits for a click
            setSelected(ride.selected || ride.result.recommended);
            setPhase('done');
            setHeat('hidden');
            setScanKey(`ride-${restoredJob.id}`);
            setFocus({ key: `ride-${restoredJob.id}`, points: toLatLng(ride.result.routes), settle: peeked });
        } else if (ride.plan) {
            setPhase('ready');
            setFocus({ key: `ride-${restoredJob.id}`, points: toLatLng([ride.plan.shortest]), settle: peeked });
        }
        if (narrow) { setSidebarOpen(false); setRestoreSheet(n => n + 1); }
    }

    // Put a saved version on screen: its points, routes and scores, what it was asked for, and the route chosen in it
    function loadVersion(v) {
        collected.current = v.values || {};
        valueUpdates.flush(collected.current);
        setPoints(withDefaults(v.points)); setDraft(withDefaults(v.points)); setPlan(v.plan || null); setReuse(null);
        setUnderstood(v.understood || null); setExpand(v.expand || null); setResult(v.result || null);
        setAsked(v.result ? (v.asked ?? v.text) : ''); setAskedEcho(false);
        // only the small copy of a photo is kept: planning the routes again sends that one
        setAskedPhoto(v.result && v.asked_image ? { image: v.asked_image, thumb: v.asked_image } : null);
        setThinking(v.thinking || null); setProgress(v.progress || { done: 0, total: 0 });
        setChosen(chosenOf(v));
    }

    // A point can be used if it is inside one of the outlines
    const covered = point => regions.some(r => holds(r, point));

    // The rider's position as the start ("Your location", with the locate mark in the fields), while the fields can change:
    // no routes yet, or the fields already differ from the routes on screen. It stays a start like any other (typed over,
    // cleared, dragged). False when nothing changed: it is the start already, or it cannot be (`tell` says why).
    function startHere(me, tell) {
        if (view !== 'map' || !regions.length || phase === 'planning' || phase === 'running') return false;
        if (phase !== 'idle' && sameRide(draft, points)) return false;
        const here = { lat: me.lat, lng: me.lng, name: 'Your location', here: true };
        if (!covered(here)) {
            if (tell) setMessage('You are outside the areas we cover, so your location cannot be the start.');
            return false;
        }
        autoStart.current = rideId;
        if (draft.origin?.here && metresApart(draft.origin, here) < SAME_PLACE_M) return false;
        const next = setPoint(draft, 'origin', here);
        setMessage('');
        setDraft(next);
        if (adjusting === 'origin') setAdjusting(fieldIds(next).find(id => !getPoint(next, id)) || null);
        return true;
    }

    // "Your location" picked in a field (its locate button): the rider's position fills it, asked for first when it is not
    // known yet (the field waits, hereFor). In the destination on the start it is a round trip, as "Same as start" is.
    const [hereFor, setHereFor] = useState(null);
    function placeHere(which, me) {
        const here = { lat: me.lat, lng: me.lng, name: 'Your location', here: true };
        if (!covered(here)) { setMessage('You are outside the areas we cover, so your location cannot be used.'); return; }
        if (which === 'origin') autoStart.current = rideId;
        setDraftPoint(which, here);
    }
    // "Try again" in that window: the same press again, from its tap (a browser set back to Ask asks again)
    const retryLocation = () => {
        const which = locBlocked?.here;
        setLocBlocked(null);
        if (which) pickHere(which); else pressLocate();
    };
    function pickHere(which) {
        if (location.status === 'on' && location.me) { placeHere(which, location.me); return; }
        setHereFor(which);
        quietAsk.current = false;
        setMessage('');
        if (location.status !== 'asking') location.start();
    }

    // Where the rider is (location shared) the ride starts there: the start is filled in once per ride, and the map goes
    // there, so only the destination is left. Chosen, cleared or changed by hand, it is not filled in again for that ride
    // (the locate button still fills it). The map opens on the rider close in, the buildings plain (OPEN_BOX_M), also when the
    // start cannot be there (outside the areas): once per page load, while nothing else is set up.
    const autoStart = useRef(null);
    useEffect(() => {
        if (view !== 'map' || !location.me || tour) return;
        let started = false;
        if (rideId && autoStart.current !== rideId && phase === 'idle' && adjusting !== 'origin') {
            if (draft.origin) autoStart.current = rideId;
            else started = startHere(location.me, false);
        }
        const blank = phase === 'idle' && !draft.destination && !draft.via.some(Boolean) && (!draft.origin || draft.origin.here);
        if (started || (!greeted.current && blank && !flyToMe.current)) {
            setFocus({ key: `start-${rideId}-${Date.now()}`, points: boxAround(location.me, OPEN_BOX_M) });
        }
        greeted.current = true;
    }, [location.me, rideId, phase, view, regions, draft.origin, adjusting, !!tour]);  // eslint-disable-line react-hooks/exhaustive-deps

    // Typed places are searched in the area of a point already set (the others first), else of the middle of the map,
    // the places near that point first; with neither inside an area, in every area (searchArea)
    function searchPlaces(which) {
        const near = placesOf({ ...draft, loop: null }).find(p => p !== getPoint(draft, which))
            || getPoint(draft, which) || mapCentre.current;
        return searchArea(regions, near);
    }

    // The Areas menu (MapBar): fly to the whole of an area; and which area the middle of the map is in
    function showArea({ region_id: id, bbox: [w, s, e, n] }) {
        setFocus({ key: `area-${id}-${Date.now()}`, points: [[s, w], [n, e]] });
    }
    const areaHere = () => (mapCentre.current ? areaOf(regions, mapCentre.current)?.region_id ?? null : null);
    // Presentation mode (Help) warms the roads and scores around the middle of the map, in the area there
    const showcaseArea = () => {
        const region = areaHere();
        return region ? { region_id: region, lon: mapCentre.current.lng, lat: mapCentre.current.lat } : {};
    };

    // The fields in the order they are filled: start, stops, destination (a round trip has no destination)
    const fieldIds = d => ['origin', ...d.via.map((p, i) => viaId(i)), ...(d.loop ? [] : ['destination'])];

    // A point tapped (or dragged) on the map shows as a dropped pin until its name comes (the API's reverse lookup)
    function nameDropped(point) {
        DataService.PlaceName(point).then(found => {
            if (!found?.name) return;
            setDraft(d => namePoint(d, point, found.name));
            setPoints(p => namePoint(p, point, found.name));
        }, () => { /* it stays a dropped pin */ });
    }

    // The fields (RoutePicker) and map taps only fill a draft; once it is complete it is planned by itself (the effect below).
    function setDraftPoint(which, point) {
        if (point && !covered(point)) { setMessage('Choose a spot inside a dashed outline: those are the areas we cover.'); return false; }
        setMessage('');
        if (narrow && point) setMobileField(null);
        // A destination on the start itself is a round trip (as "Same as start" is)
        if (which === 'destination' && point && draft.origin && metresApart(point, draft.origin) < SAME_PLACE_M) {
            startLoopDraft();
            return;
        }
        if (point && !point.name && !point.here) nameDropped(point);
        const next = setPoint(draft, which, point);
        setDraft(next);
        // a typed place may be out of view: show every point (a tapped one is on screen already); with all of them in view
        // the map stays where the rider put it
        const shown = placesOf(next);
        if (point?.name && shown.length > 1) {
            setFocus({ key: `points-${point.lat},${point.lng}`, points: shown.map(p => [p.lat, p.lng]), ifHidden: true });
        }
        // the next tap fills what is still missing; with everything the ride needs set (an empty stop left over is not waited
        // for: the route is planned without it), taps do nothing until a field is picked again. On a phone that field opens
        // (the start, then the place to pass, then the destination), without the keyboard.
        const waiting = !point ? which : isComplete(next) ? null : fieldIds(next).find(id => !getPoint(next, id)) || null;
        setAdjusting(waiting);
        if (narrow && point && waiting) setMobileField(waiting);
    }

    // A tap on the map fills the field that is waiting for it (also while the shortest route is being found: the newest
    // points are planned instead)
    function pickPoint(latlng) {
        if (pointsLocked || tapGuarded()) return;
        // a phone: a point's chip opened only to read its name (not tapped again to edit it) closes, and nothing moves
        if (narrow && mobileField !== null && adjusting !== mobileField) { setMobileField(null); return; }
        // a phone: a point once placed moves only by dragging its pin or typing a new place. A tap on the map while it is
        // being edited only ends the editing (the keyboard put away), and the pin stays where it was
        if (narrow && adjusting && getPoint(draft, adjusting)) {
            if (document.activeElement?.closest?.('.route-picker')) document.activeElement.blur();
            setMobileField(null);
            setAdjusting(null);
            return;
        }
        // with the routes out, a tap on the map (not on a route) lets the selected one go: none stands out, no card
        if (!adjusting && result && phase !== 'idle' && !chosen) { setPin(null); setUnlit(true); return; }
        const which = adjusting || (phase === 'idle' ? fieldIds(draft).find(id => !getPoint(draft, id)) : null);
        if (which) setDraftPoint(which, { lat: latlng.lat, lng: latlng.lng });
    }

    // A point held and dragged on the map moves there (a planned ride is planned again, as when a field changes)
    function dragPoint(which, latlng) {
        return setDraftPoint(which, { lat: latlng.lat, lng: latlng.lng });
    }

    // A point dragged to another place in the fields (riding order): the first is the start, the last the destination
    function moveDraftPoint(from, to) {
        setMessage('');
        setAdjusting(null);
        setDraft(movePoint(draft, from, to));
    }

    // A new empty stop: the next tap on the map fills it
    function addDraftStop() {
        setMessage('');
        const next = addStop(draft);
        if (next === draft) return;
        setDraft(next);
        setAdjusting(`via${next.via.length - 1}`);
    }

    function removeDraftStop(i) {
        setMessage('');
        setAdjusting(null);
        setMobileField(null);
        setDraft(removeStop(draft, i));
    }

    // Back to the start ("Same as start", or a destination tapped on the start): a round trip whose length is not chosen yet.
    // With stops it is planned through them by itself; without any the conversation asks at once (askLoop, from the effect
    // that plans the points). × on "Back to start" makes it a route with a destination again.
    function startLoopDraft() {
        setMessage('');
        setDraft(backToStart(draft));
        setLoopRound(null);
        setAdjusting(!draft.origin ? 'origin' : null);
        setMobileField(null);
    }
    function endElsewhere() {
        setMessage('');
        setDraft(setLoop(draft, null));
        setLoopRound(null);
        setAdjusting('destination');
    }
    // The loop's length, from its card (one of the lengths offered, or the slider)
    const setLoopKm = km => setDraft(d => (d.loop ? backToStart(d, km) : d));

    // A ride back to the start with no place to pass asks first, each time it is set: a place to pass (recommended), or a
    // loop of a length (lib/conversation.mjs). Its length card plans it ("Find my loop").
    function askLoop() {
        setMessages(list => [...list, { id: `setup-${uid()}-ask`, role: 'assistant', setup: true, loop: 'ask', picked: null }]);
        setLoopRound('asked');
        setConvoHidden(false);
        setAdjusting(null);
    }

    // A pick on the loop's card adds the rider's answer and the next card: the length (a few lengths and the slider) or where
    // to put the place to pass (the empty stop, which the next tap on the map fills). The card stays live while the loop has
    // no place to pass, so the other answer can still be picked.
    function pickLoop(how) {
        if (how === loopRound) return;
        const id = uid();
        const answer = { id: `setup-${id}-pick`, role: 'user', text: LOOP_PICKS[how], setup: true };
        let next = draft, card;
        if (how === 'loop') {
            next = backToStart({ ...draft, via: draft.via.filter(Boolean) }, draft.loop.km || typedKm);
            card = { id: `setup-${id}-length`, role: 'assistant', setup: true, loop: 'length' };
            setAdjusting(null);
        } else {
            const empty = draft.via.findIndex(v => !v);
            if (empty < 0) next = addStop(draft);
            const n = empty >= 0 ? empty : next.via.length - 1;
            card = { id: `setup-${id}-stop`, role: 'assistant', setup: true, text: LOOP_STOP_REPLY };
            setAdjusting(viaId(n));
        }
        setDraft(next);
        setLoopRound(how);
        setMessages(list => [...list.map(m => (m.id === loopAskId ? { ...m, picked: how } : m)), answer, card]);
    }

    // Give up the changes that were not confirmed
    function cancelPoints() {
        setMessage('');
        setAdjusting(null);
        if (phase !== 'idle') setDraft(points);
    }

    // Score the places around the confirmed points straight away, so a description is answered from what is already there.
    // The same signal as the planning job: new points or a description end the progress report (the server finishes and
    // keeps what it scored, so after moving a point only the places not covered before are new).
    async function scoreAhead(next, planned, current) {
        setScoring({ done: 0, total: planned.cells.length });
        setScanKey(`score-${current.id}`);
        setHeat('scan');
        try {
            await DataService.Prescore({
                ...rideFields(next),
                region_id: planned.region_id, score_source: scoreSource, ...limitFields,
            }, e => {
                if (current.id === job.current.id && e.type === 'progress') setScoring({ done: e.done, total: e.total });
            }, current.abort.signal);
        } catch {
            if (current.id !== job.current.id) return;      // nothing to tell: planning scores whatever is missing
        }
        if (current.id !== job.current.id) return;
        setScoring(null);
        setHeat('hidden');
    }

    // Plan the shortest route between the drafted points: by itself once they are all set (the effect below the derived
    // state), or from a loop's length card. A ride that already had routes keeps its earlier turn in the history, and gets
    // new routes once it is described again; the map only moves to the route the first time (later changes leave it where
    // the rider put it). The ride stays in the largest region that holds both points; the plan carries its id (region_id)
    // to the later requests of the ride.
    async function confirmPoints() {
        const next = effective(draft);
        if (!isComplete(next) || needsLength(next)) return;
        const region = areaOf(regions, ...placesOf(next));
        if (!region) { setMessage(next.loop ? 'The start must be inside an outlined area.' : 'Start, stops and destination must be inside the same outlined area.'); return; }
        // A point moved again while the shortest route was being found: that one is dropped and this one takes its place (the
        // turn was put away already, and what waited for that route waits for this one)
        const again = phase === 'planning' ? planFrom.current : null;
        // a description being read or planned when a point moved: it goes on, at once, for the new points (the last place wins)
        const moving = !again && inFlight.current?.job === job.current.id ? inFlight.current : null;
        const { before, had } = again || { before: points, had: phase !== 'idle' };
        planFrom.current = { before, had };
        inFlight.current = null;
        if (moving) {
            setReuse({ text: moving.text, photo: moving.photo, wish: moving.wish || (moving.started && understood ? wishOf(understood) : null) });
            goAfterPlan.current = true;
        // routes planned for a description: it waits for "Plan my ride" with the new points (as understood, not read again)
        } else if (!again) setReuse(result && (asked || askedPhoto) ? { text: asked, photo: askedPhoto, wish: understood ? wishOf(understood) : null } : had ? reuse : null);
        if (!again && had) archiveTurn(moving);
        // what was said while the points were set up goes above the shortest route's guide (a length card with the length chosen)
        else if (!again && messages.length) {
            setHistory(list => [...list, ...messages.map(m => (m.loop === 'length' && next.loop?.km ? { ...m, km: next.loop.km } : m))]);
            setMessages([]);
        }
        setTicking(null);
        setLoopRound(null);                         // a loop set up again later asks again
        // the routes planned next come from new points (an earlier version is where they were moved from)
        setOrigin(latestId ? { kind: 'points', from: latestId } : null);
        const current = nextJob();                  // a message still being read (or the plan before) is dropped with it
        setPending(false); setAdvisorSteps([]);
        collected.current = {};
        setMessage(''); setAdjusting(null);
        setVersionId(null);
        setConvoHidden(false);                      // the conversation says it is finding the shortest route
        planTried.current = next;                   // the draft from now on: not planned again by itself unless it changes
        setPoints(next); setDraft(next); setPhase('planning');
        setResult(null); valueUpdates.flush({}); setUnderstood(null); setExpand(null); setAsked(''); setAskedPhoto(null); setThinking(null); setFailure('');
        setSelected(null); setPin(null); setChosen(null); setHeat('off'); setScanKey(null); setScoring(null);
        const finish = timed('route_generate', { mode: 'shortest', ...rideShape(next), in_tutorial: !!tour });
        try {
            const planned = await DataService.RoutePlan({
                ...rideFields(next),
                region_id: region.region_id, ...limitFields,
            }, current.abort.signal);
            finish('success', { route_count: 1, distance: distanceBand(planned.shortest.distance_m) });
            if (current.id !== job.current.id) return;
            setVersionId(uid());
            setPlan(planned);
            if (!had) setFocus({ key: `plan-${current.id}`, points: toLatLng([planned.shortest]) });
            setPhase('ready');
            // precomputed scores are read ahead while a description waits (unless it goes on at once: "Find my loop"); live
            // scores are only made when the ride is described, so each live request really asks the GPUs (and nothing is
            // scored twice)
            if (!goAfterPlan.current && scoreSource !== 'live') scoreAhead(next, planned, current);
        } catch (error) {
            finish(current.id !== job.current.id || error.name === 'AbortError' ? 'cancelled' : 'error');
            if (current.id !== job.current.id) return;
            goAfterPlan.current = false;
            setPoints(before);                      // the fields keep what was typed, so it can be corrected
            setPhase(had ? 'ready' : 'idle');
            // a 422 says in a sentence why (no road near a point, no loop of that length, nothing connects them)
            setMessage(error.status === 422 ? (error.message || 'No route between those spots.') : 'Could not plan a route. Please try again.');
        }
    }

    // The description of the ride: the cells around the route are scanned and coloured as predictions arrive, then the
    // routes grow in, the recommended one's card pops up, and the heatmap fades away
    // picture: a photo sent with the words ({image, thumb}) or null; either one alone describes the ride. how (all optional):
    //   triage: no route is ticked (③④), so the API reads the message first: a question goes to the advisor, and a change to the
    //     routes on the map waits for the rider's choice (a new set, or tick a route: the choice card); a wish is planned at once
    //   wish: a wish read before (wishOf), planned without reading the words again
    //   settings: the scores and limits to plan with (a change to the set on the map: those it was planned with)
    //   chain: what the routes on the map were found for, when this set builds on them (versions.mjs wishChain)
    async function planRoutes(description, picture = null, how = {}) {
        const kept = plan, from = points;
        // what these routes come from: new points (planned since the points changed, no routes yet), else described again (or the first plan)
        const next = origin?.kind === 'points' && !result ? origin
            : { kind: 'plan', ...(latestId ? { from: latestId } : {}), ...(how.chain ? { chain: how.chain } : {}) };
        const settings = how.settings || { score_source: scoreSource, ...limitFields };
        // the wish behind the routes on the map (④), for the API to tell a change to them from a ride of its own
        const earlier = how.triage && result ? earlierOf(wishChain(origin, asked), result) : {};
        const current = nextJob();
        const turnId = uid();
        const mine = how.triage ? { id: `ask-${turnId}-user`, turn_id: turnId, route_version_id: versionId, role: 'user', text: description,
            ...(picture ? { image: picture.thumb } : {}) } : null;
        let started = false;
        inFlight.current = { job: current.id, text: description, photo: picture, wish: how.wish || null, mine: mine?.id, started };
        // The routes are planned: the turn on screen moves into the history and this one starts
        const begin = () => {
            started = true;
            if (inFlight.current?.job === current.id) inFlight.current.started = true;
            if (asked || askedPhoto || messages.length || failure) archiveTurn();
            if (mine) setMessages(list => list.filter(m => m.id !== mine.id));     // it is what these routes are asked for now
            setOrigin(next);
            collected.current = {};
            setSelected(null); setPin(null); setChosen(null); setAdjusting(null); setScoring(null); setTicking(null);
            setVersionId(null);
            setReuse(null);                         // a new description replaces the one kept from the earlier routes
            setAsked(description);
            setAskedEcho(!!how.echoed);
            setAskedPhoto(picture);
            setFailure('');
            setThinking({ start: Date.now(), end: null });
            valueUpdates.flush({}); setUnderstood(null); setExpand(null); setResult(null);
            setPhase('running');
            setHeat('scan');
            setScanKey(`scan-${current.id}`);
            // The conversation opens on the right: frame the route again so it stays clear of it
            setFocus({ key: `ask-${current.id}`, points: toLatLng([kept.shortest]) });
            setProgress({ done: 0, total: kept.cells.length });
        };
        const reading = on => { setPending(on); setAdvisorSteps(on ? [{ key: 'read', text: 'Reading your message…', live: true }] : []); };
        setText('');
        detachPhoto();
        if (mine) {
            // read first: the message shows while the API decides what it is for (nothing changes on the map meanwhile)
            setMessage('');
            setTicking(null);
            reading(true);
            setMessages(list => [...list, mine]);
        } else begin();
        let decided = null;
        const finish = timed('route_generate', { mode: 'scenic', ...rideShape(from), used_photo: !!picture, again: !!(asked || askedPhoto), in_tutorial: !!tour });
        try {
            await DataService.RouteStream({
                ...rideFields(from),
                text: description, region_id: kept.region_id, ...settings, ride_id: rideRef.current,
                ...(picture && !how.wish ? { image: picture.image } : {}),
                ...(how.triage ? { triage: true, ...earlier } : {}),
                ...(how.wish ? { wish: how.wish } : {}),
            }, (e) => {
                if (current.id !== job.current.id) return;
                if (e.type === 'understood') {
                    decided = e;
                    if (e.next === 'plan') { reading(false); begin(); }
                    return;
                }
                if (!started) return;
                if (e.type === 'start') setProgress({ done: 0, total: e.cells_total });
                else if (e.type === 'preference') setUnderstood(e);
                else if (e.type === 'expand') {
                    setExpand(e);
                    setProgress(p => ({ ...p, total: p.total + e.cells_added }));
                } else if (e.type === 'cells') {
                    // Live colours: each event colours every cell scored so far again, or none while too few are back
                    if (e.values.length) {
                        collected.current = { ...collected.current, ...Object.fromEntries(e.values) };
                        if (narrow) valueUpdates.push(collected.current);
                        else valueUpdates.flush(collected.current);
                    }
                    setProgress(p => ({ ...p, done: e.done ?? p.done + e.values.length }));
                } else if (e.type === 'result') {
                    valueUpdates.flush(collected.current);
                    const recommended = e.routes.find(r => r.kind === e.recommended) || e.routes[0];
                    finish('success', { route_count: e.routes.length, distance: distanceBand(recommended?.distance_m) });
                    setVersionId(uid());
                    // the scores and limits it was planned with (a shorter or longer set: the API's), so a change to it later
                    // asks for the same ones; a loop planned shorter or longer shows its new length
                    setResult({ ...e, settings: withLimits(settings, e.planned_with) });
                    setPoints(p => loopAfter(p, e.planned_with));
                    setDraft(d => loopAfter(d, e.planned_with));
                    setSelected(recommended.kind);          // drawn in the heatmap's colours; no card until it is clicked
                    setFocus({ key: `result-${current.id}`, points: toLatLng(e.routes) });
                    setThinking(t => ({ ...t, end: Date.now() }));
                    setPhase('done');
                    setHeat('settle');
                    inFlight.current = null;
                }
            }, current.abort.signal);
            if (current.id !== job.current.id || started || !mine) return;
            // Nothing was planned: a question, or a change to the routes on the map with none ticked
            reading(false);
            if (decided?.next === 'answer' && description && decided.route_topic && decided.route_topic !== 'none') {
                // it needs a route (the weather, the sunset, ...): kept, and asked once a route is ticked (see below)
                setKept({ text: description, topic: decided.route_topic });
                setMessages(list => [...list, { id: `ask-${turnId}-kept`, turn_id: turnId, route_version_id: versionId, role: 'assistant',
                    fixed: true, ...(result ? { kept: true } : {}), text: keptReply(decided.route_topic, !!result) }]);
            } else if (decided?.next === 'answer') {
                setMessages(list => list.filter(m => m.id !== mine.id));
                if (description) ask(description);
                else { setText(description); setPhoto(picture); setMessage('Questions take words, not only a photo.'); }
            } else if (decided?.next === 'confirm') {
                const card = { id: `ask-${turnId}-choice`, turn_id: turnId, route_version_id: versionId, role: 'assistant', note: true,
                    text: CHOICE_TEXT, choice: { text: description, wish: wishOf(decided), settings: result?.settings || settings,
                        chain: wishChain(origin, asked), ...(picture ? { image: picture.thumb } : {}) } };
                if (picture) choicePhotos.current.set(card.id, picture);
                setMessages(list => [...list.filter(m => m.id !== mine.id), { ...mine, noted: true }, card]);
            } else {
                setMessages(list => list.filter(m => m.id !== mine.id));
                setText(description); setPhoto(picture);
            }
        } catch (error) {
            const ended = endedAs({ started, read: !!decided, stopped: current.id !== job.current.id || error.name === 'AbortError' });
            if (ended) finish(ended);
            if (current.id !== job.current.id) return;
            if (!started) {
                // the message was not planned: it goes back into the box, with what went wrong
                reading(false);
                const stopped = error.name === 'AbortError';
                setMessages(list => [...list.filter(m => m.id !== mine?.id), ...(stopped ? [] : [{ id: `ask-${turnId}-error`, turn_id: turnId,
                    route_version_id: versionId, role: 'assistant', error: true, text: error.message || 'Something went wrong. Please try again.' }])]);
                setText(description);
                setPhoto(picture);
                return;
            }
            setPhase('ready');
            setHeat('hidden');
            setThinking(t => (t ? { ...t, end: Date.now() } : t));
            setFailure(error.message || 'Something went wrong. Please try again.');
            setText(description);
            setPhoto(picture);
        } finally {
            if (inFlight.current?.job === current.id) inFlight.current = null;
        }
    }

    // The choice card's buttons (a change to the routes on the map, none ticked). A new set: the earlier wish with the change,
    // planned without reading it again, with the limits the routes on the map were planned with (so "shorter" is shorter than
    // these). Tick a route: its card opens on the map; once a route is ticked the message changes it (see below).
    function planChange(card) {
        const c = card.choice;
        planRoutes(c.text, choicePhotos.current.get(card.id) || (c.image ? { image: c.image, thumb: c.image } : null),
            { wish: c.wish, settings: c.settings, chain: c.chain });
    }
    function tickChange(card) {
        setTicking(card.id);
        if (result) selectRoute(selected || result.recommended);
    }
    // The message the choice card is about changes the route ticked after it (in this version, by the rider: not a route that
    // was ticked already when the ride was opened)
    const lastTick = useRef({ version: null, chosen: null });
    // A question kept until a route is ticked (the weather, the sunset, ...) is asked then, about that route (unless the tick
    // is for a choice card's change: the question waits for the next tick)
    useEffect(() => {
        const before = lastTick.current;
        lastTick.current = { version: versionId, chosen };
        const card = messages.at(-1);
        if (!chosen || before.chosen || before.version !== versionId || pending || viewing || phase !== 'done') return;
        if (card?.choice) {
            const c = card.choice;
            setTicking(null);
            followUp(c.text, choicePhotos.current.get(card.id) || (c.image ? { image: c.image, thumb: c.image } : null));
        } else if (kept) {
            setKept(null);
            ask(kept.text);
        }
    }, [chosen, versionId]);  // eslint-disable-line react-hooks/exhaustive-deps

    // Plan the routes on screen again: the same wish, scores and limits (the wish is not read again, so a set built on an earlier
    // one keeps it), unless the words were never read by Gemini (it was not reachable)
    function retryRoutes() {
        const again = understood && !understood.used_fallback;
        planRoutes(asked, askedPhoto, again ? { wish: wishOf(understood, 'same'), settings: result?.settings, chain: origin?.chain } : {});
    }

    // Route/selection writes must finish before the API loads context for this turn.
    async function ask(question, retryId) {
        const id = rideRef.current;
        if (!versionId) { setMessage('Finish planning or restore a saved ride before asking.'); return; }
        const previous = messages.find(m => m.id === retryId);
        const turnId = previous?.turn_id || uid();
        setText('');
        setPending(true);
        setAdvisorSteps([]);
        setMessages(list => retryId ? list.filter(m => m.id !== retryId) : [...list, {
            id: `advisor-${turnId}-user`, turn_id: turnId, route_version_id: versionId, role: 'user', text: question,
        }]);
        const abort = new AbortController();
        advisorJob.current = abort;
        const current = () => rideRef.current === id && advisorJob.current === abort;
        let steps = [];
        // The API writes this turn into the ride: a copy read now would miss it. Released once the API has answered;
        // if the page stops waiting, the API may still write, so nothing is kept for a while.
        holdRide(id, ADVISOR_HOLD_MS);
        const finish = timed('assistant_request');
        try {
            await persistRide(rideSnapshot());
            abort.signal.throwIfAborted();
            if (!current()) return;
            const reply = await DataService.AgentChat(buildRequest({
                question, turnId, rideId: id, versionId,
            }), event => {
                if (!current() || event.type !== 'step') return;
                steps = applyStep(steps, event);
                setAdvisorSteps(steps);
            }, abort.signal);
            finish('success');
            releaseRide(id);
            if (!current()) return;
            if (reply.traffic) setTraffic({ ...reply.traffic, version_id: versionId });
            setMessages(list => [...list.filter(m => m.id !== reply.message_id), {
                id: reply.message_id, turn_id: turnId, route_version_id: versionId,
                role: 'assistant', text: reply.text, question,
                sources: Array.isArray(reply.sources) ? reply.sources : [],
                recommendations: reply.recommendations, memory: reply.memory, steps: reply.steps || [], seconds: reply.seconds,
            }]);
        } catch (error) {
            finish(error.name === 'AbortError' ? 'cancelled' : 'error');
            // The API sent an error, so the turn is over; a stopped or broken connection may leave it running
            if (error.name !== 'AbortError' && !(error instanceof TypeError)) releaseRide(id);
            if (!current()) return;
            setMessages(list => [...list, { id: `advisor-${turnId}-error`, turn_id: turnId, route_version_id: versionId,
                role: 'assistant', error: true, text: error.message || 'Could not connect. Please try again.', question }]);
        } finally {
            finish('cancelled');                    // left for another ride before it was asked
            if (current()) {
                advisorJob.current = null;
                setAdvisorSteps([]);
                setPending(false);
            }
        }
    }

    // A message after a route was chosen, or while an earlier version is shown: Gemini reads it first (refine.py). A question
    // goes to the advisor; a change gives a new version, changed from the chosen route of the version it came from, with the
    // same area and scores (nothing is planned again). A message that changes nothing gets a note saying why.
    async function followUp(sent, picture) {
        const from = viewing?.ride || versionSnapshot();
        const fromId = viewing ? viewing.id : versionId;
        const kind = from.chosen || from.selected || from.result?.recommended;
        const route = from.result?.routes.find(r => r.kind === kind);
        if (!route || !from.plan) return;
        const id = rideRef.current, current = nextJob(), turnId = uid(), started = Date.now();
        const settings = from.result.settings || { score_source: scoreSource, ...limitFields };
        const mine = { id: `refine-${turnId}-user`, turn_id: turnId, route_version_id: versionId, role: 'user', text: sent,
            ...(picture ? { image: picture.thumb } : {}) };
        const step = text => [{ key: 'refine', text, live: true }];
        const live = () => current.id === job.current.id && rideRef.current === id;
        const putBack = () => { setText(sent); setPhoto(picture); };
        let handedOver = false;
        setText(''); detachPhoto(); setMessage('');
        setPending(true);
        setAdvisorSteps(step('Reading your message…'));
        setMessages(list => [...list, mine]);
        const finish = timed('route_generate', { mode: 'refine', ...rideShape(withDefaults(from.points)), used_photo: !!picture, in_tutorial: !!tour });
        try {
            const out = await DataService.RouteRefine({
                ...rideFields(withDefaults(from.points)), region_id: from.plan.region_id, ...settings, ride_id: id,
                text: sent, ...(picture ? { image: picture.image } : {}),
                earlier_text: wishChain(from.origin, from.asked),
                earlier: { weights: from.result.weights || [], must_have: from.result.must_have || [] },
                route: { coordinates: route.geometry.coordinates },
            }, e => {
                if (live() && e.type === 'understood' && e.intent === 'refine') setAdvisorSteps(step('Looking for ways along your route that fit better…'));
            }, current.abort.signal);
            if (!live()) return;
            setMessages(list => list.filter(m => m.id !== mine.id));
            if (out.understood?.intent !== 'refine') {
                // the advisor answers about the latest version, in words
                if (viewing) { putBack(); setMessage('Questions are about the latest version: use this version first to ask about it.'); }
                else if (!sent) { putBack(); setMessage('Questions about the route take words, not only a photo.'); }
                else { handedOver = true; ask(sent); }
                return;
            }
            const changed = out.result;
            finish(changed.refine.reason === 'changed' ? 'success' : 'no_change', { route_count: changed.routes?.length,
                distance: distanceBand(changed.routes?.find(r => r.kind === changed.recommended)?.distance_m) });
            if (changed.refine.reason !== 'changed') {
                setMessages(list => [...list, { ...mine, noted: true }, { id: `refine-${turnId}-note`, turn_id: turnId, route_version_id: versionId,
                    role: 'assistant', note: true, text: refineNote(changed.refine) }]);
                return;
            }
            const values = Object.fromEntries(out.cells || []);
            archiveTurn();
            collected.current = values;
            if (viewing) { setPoints(withDefaults(from.points)); setDraft(withDefaults(from.points)); setPlan(from.plan); }
            valueUpdates.flush(values);
            setAsked(sent); setAskedEcho(false); setAskedPhoto(picture); setUnderstood(out.understood); setExpand(null); setFailure('');
            setProgress({ done: out.cells?.length || 0, total: out.cells?.length || 0 });
            setThinking({ start: started, end: Date.now() });
            setResult({ ...changed, settings });
            setSelected(changed.recommended); setChosen(null); setPin(null); setTraffic(null);
            setVersionId(uid());
            setOrigin({ kind: 'refine', from: fromId, from_route: kind, chain: wishChain(from.origin, from.asked) });
            setPhase('done'); setHeat('hidden'); setScanKey(`refine-${current.id}`);
            setFocus({ key: `refine-${current.id}`, points: toLatLng(changed.routes) });
        } catch (error) {
            finish(!live() || error.name === 'AbortError' ? 'cancelled' : 'error');
            if (!live()) return;
            setMessages(list => [...list.filter(m => m.id !== mine.id), { id: `refine-${turnId}-error`, turn_id: turnId, route_version_id: versionId,
                role: 'assistant', error: true, text: error.code === 'scores_expired'
                    ? 'The live scores of this ride are kept for 30 minutes, and these are gone, so the route cannot be changed now. Unchoose the route and describe the ride again.'
                    : error.message || 'Could not change the route. Please try again.' }]);
            putBack();
        } finally {
            if (live() && !handedOver) { setPending(false); setAdvisorSteps([]); }
        }
    }

    // Show an earlier version alone on the map (the latest one, or null: back to the latest). Read from this page's copy when
    // it was made or read here, else from the saved ride.
    async function viewVersion(id) {
        viewJob.current?.abort();
        viewJob.current = null;
        const version = versions.find(v => v.id === id);
        if (!version || version.current) { backToLatest(); return; }
        track('feature_use', { feature: 'version_view' });
        const kept = versionCache.current.get(id);
        const show = ride => setFocus({ key: `view-${id}-${Date.now()}`, points: toLatLng(ride.result.routes) });
        setViewing({ id, n: version.n, name: version.name, ride: kept || null, error: '' });
        setPin(null);
        if (kept) { show(kept); return; }
        const abort = new AbortController();
        viewJob.current = abort;
        try {
            const ride = await DataService.GetRideVersion(rideRef.current, id, abort.signal, user.uid);
            if (abort.signal.aborted) return;
            if (!ride.result) throw new Error('That version has no routes.');
            versionCache.current.set(id, ride);
            setViewing(v => (v?.id === id ? { ...v, ride } : v));
            show(ride);
        } catch (error) {
            if (!abort.signal.aborted) setViewing(v => (v?.id === id ? { ...v, error: error.message || 'Could not open that version.' } : v));
        }
    }
    function backToLatest() {
        if (!viewing) return;
        setViewing(null);
        if (routes.length) setFocus({ key: `latest-${Date.now()}`, points: toLatLng(routes) });
    }

    // Use the version on show again: a copy of it becomes the newest version (nothing is planned or scored again). The tick
    // on one of its routes does it, and that route is the one ticked in the copy (its card stays where it was clicked).
    function reuseVersion(kind) {
        const v = viewing?.ride;
        if (!v?.result) return;
        const from = viewing.id, at = viewing.pick?.latlng;
        archiveTurn();
        const current = nextJob();
        loadVersion(v);
        const pick = kind && v.result.routes.some(r => r.kind === kind) ? kind : null;
        setSelected(pick || v.selected || v.result.recommended);
        if (pick) setChosen(pick);
        setPin(pick && at ? { latlng: at, delay: 0 } : null);
        setFailure(''); setTraffic(null);
        setVersionId(uid());
        setOrigin({ kind: 'restore', from, ...(v.origin?.chain ? { chain: v.origin.chain } : {}) });
        setPhase('done'); setHeat('hidden'); setScanKey(`use-${current.id}`);
        setFocus({ key: `use-${current.id}`, points: toLatLng(v.result.routes) });
    }

    // A route of the version on show, clicked on the map: its card, whose tick uses that version again
    function pickViewed(kind, latlng) {
        const route = viewing?.ride?.result?.routes.find(r => r.kind === kind);
        if (!route) return;
        setViewing(v => (v ? { ...v, pick: { kind, latlng: latlng || middleOf(route) } } : v));
    }

    // A photo for the message box (the "+", a paste or a drop), shrunk in the browser first; a newer one replaces one still being read
    async function attachPhoto(file) {
        const id = ++photoJob.current;
        setPhoto({ busy: true });
        try {
            const read = await readPhoto(file);
            if (!tour) track('feature_use', { feature: 'ride_photo' });             // the tour brings its own
            if (id === photoJob.current) setPhoto(read);
        } catch (error) {
            if (id !== photoJob.current) return;
            setPhoto(null);
            setMessage(error.message || 'This photo could not be opened.');
        }
    }
    function detachPhoto() {
        photoJob.current += 1;
        setPhoto(null);
    }

    function submit(event) {
        event.preventDefault();
        // sent while the tour is still typing its words: the words, whole
        const typed = stopTyping();
        const sent = (typed ? typed.words : text).trim();
        const picture = photo && !photo.busy ? photo : null;
        // sent while the shortest route is still being found: it waits in line, and goes as soon as the route is in
        if ((sent || picture) && queueable) { queueForShortest(sent, picture); return; }
        if ((!sent && !picture) || phase === 'planning' || phase === 'running' || pending || editing || (viewing && !viewing.ride)) return;
        setConvoHidden(false);
        if (tourId === 'describe' && plan && phase === 'ready') { planTour(sent, picture); return; }
        // the tour typed a question (or a change) in the box: it is asked (or made) as the step asks
        if ((tourId === 'ask' || tourId === 'refine') && sent && !picture) { tourChip(sent); return; }
        // Before the points are set (①②) the words (and the photo) wait for them, read by no model; with a route but none
        // ticked (③④) the API reads them first (a wish, a question, or a change to these routes); once a route is ticked (or
        // an earlier version is shown) they are a question about it or a change to it (⑤)
        if (phase === 'idle' && !isComplete(points)) waitForPoints(sent, picture);
        else if (viewing || talking) followUp(sent, picture);
        // more words while the description sent before the points waits: added to it, and sending is the go
        else if (plan && phase === 'ready' && (pendingAsk || pendingPhoto)) planPending(sent, picture);
        else if (plan && (phase === 'ready' || phase === 'done')) planRoutes(sent, picture, { triage: true });
        else ask(sent);
    }

    // Words sent while the points are set up: each gets its own fixed reply (a question waits for the route, a wish for the
    // points), and they are kept as the ride's wish (added to any sent before), read once the shortest route is in. A length
    // in them ("20 km") moves the loop's slider there once its card is open, else it is where the slider starts; a message
    // that is only a length is not a wish, and gets its own short reply.
    function waitForPoints(sent, picture) {
        setText('');
        detachPhoto();
        const length = lengthIn(sent);
        const slider = hasLength(draft) && loopRound === 'loop';
        if (length) {
            setTypedKm(length.km);
            if (slider) setLoopKm(length.km);
        }
        if (length?.only && !picture) {
            setMessages(list => [...list, ...setupPair(sent, null, lengthReply(length.km, slider ? 'slider' : draft.loop ? 'loop' : null))]);
            return;
        }
        setMessages(list => [...list, ...setupPair(sent, picture)]);
        if (sent) setPendingAsk(before => (before ? `${before}\n${sent}` : sent));
        if (picture) setPendingPhoto(picture);
    }

    // Words (or a photo) sent while the shortest route is being found: shown with a short reply, kept as the description
    // waiting for the route (pendingAsk), and sent on by themselves once it is in (goAfterPlan: the effect above)
    function queueForShortest(sent, picture) {
        setText('');
        detachPhoto();
        setMessages(list => [...list, ...setupPair(sent, picture, 'Got it. The shortest route is almost in: I\'ll plan your ride from this as soon as it is.')]);
        if (sent) setPendingAsk(before => (before ? `${before}\n${sent}` : sent));
        if (picture) setPendingPhoto(picture);
        goAfterPlan.current = true;
    }

    // Scores: Live runs on all 6 GPUs, so choosing it while they are off asks for the password; precomputed scores leave
    // them as they are (only the switch in Help turns them off)
    const askSecret = (purpose, live = false) => setSecret({ purpose, live, attempt: 0, error: '', busy: false });
    function chooseSource(source) {
        setScoreSource(source);
        if (source === 'live' && gpu.configured && !gpu.on) askSecret('on', true);
        else setSecret(null);
    }
    // The Live mode switch in Help: off at once when turned on in this tab, else the password first (true: it is asked for)
    async function toggleGpus() {
        if (!gpu.on) { askSecret('on'); return true; }
        try { await gpu.off(); setSecret(null); return false; } catch { askSecret('off'); return true; }
    }
    async function sendSecret(password) {
        const purpose = secret?.purpose;
        setSecret(s => ({ ...s, busy: true, error: '' }));
        try {
            await (purpose === 'off' ? gpu.off(password) : gpu.warm(password));
            setSecret(null);
        } catch (error) {
            setSecret(s => s && { ...s, attempt: s.attempt + 1, busy: false, error: error.message || 'That did not work. Please try again.' });
        }
    }
    function cancelSecret() {
        if (secret?.live && !gpu.on) setScoreSource('precomputed');
        setSecret(null);
    }

    // The status line sits just above everything in the dock (fields, message box, search menu), however tall it is
    // (and on a computer the tour keeps what it frames on the map clear of it: dockH)
    const dock = useRef(null);
    const [dockH, setDockH] = useState(0);
    useEffect(() => {
        const el = dock.current;
        if (!el || typeof ResizeObserver === 'undefined') return undefined;
        const measure = () => { el.parentElement?.style.setProperty('--dock-h', `${el.offsetHeight}px`); setDockH(el.offsetHeight); };
        measure();                                   // at once, not only when the first resize report comes in
        const observer = new ResizeObserver(measure);
        observer.observe(el);
        return () => observer.disconnect();
    }, []);

    // Quote a piece of the conversation in the message box, Markdown style, and put the cursor after it
    function quote(passage) {
        const lines = passage.trim().split('\n').filter(Boolean).slice(0, 6).map(line => `> ${line}`);
        if (!lines.length) return;
        setText(current => `${lines.join('\n')}\n\n${current}`);
        requestAnimationFrame(() => {
            const el = composerInput.current;
            if (!el) return;
            el.focus();
            el.setSelectionRange(el.value.length, el.value.length);
        });
    }

    function selectRoute(kind, latlng) {
        const route = result?.routes.find(r => r.kind === kind);
        if (!route) return;
        setSelected(kind);
        setUnlit(false);
        setShotKind(kind);
        setPin({ latlng: latlng || middleOf(route), delay: 0 });
    }
    // A route tapped on the map (a phone) is only chosen on the map: the conversation stays as it is. Tapped twice in a row
    // (the same route, quickly), the conversation opens to its card, in the middle of what shows (sheetWake, reveal; the
    // card list centres the selected card itself), and the map does not zoom (HexMap)
    const [routeTap, setRouteTap] = useState(0);
    const lastRouteTap = useRef({ kind: null, at: 0 });
    // the route last tapped on the map (a phone), in this version: the sheet's line offers to choose it (sheetChoose)
    const [mapPick, setMapPick] = useState(null);
    function tapRoute(kind, latlng) {
        selectRoute(kind, latlng);
        if (!narrow || !result?.routes.some(r => r.kind === kind)) return;
        setMapPick({ version: versionId, kind });
        const now = performance.now(), last = lastRouteTap.current;
        const twice = last.kind === kind && now - last.at < ROUTE_DOUBLE_TAP_MS;
        lastRouteTap.current = twice ? { kind: null, at: 0 } : { kind, at: now };
        if (twice) setRouteTap(t => t + 1);
    }

    // What the map marks: the start, the stops (an empty one keeps its place) and the destination (a round trip has none)
    const mapPoints = useMemo(() => ({ origin: draft.origin, destination: draft.loop ? null : draft.destination, via: draft.via }), [draft]);
    const areas = useMemo(() => regions.flatMap(r => r.rings), [regions]);
    // A loop of a length: the plain loop (the loop without the wish) is worked out but never shown. The rider describes the
    // loop first, and its routes come without the plain one (unless nothing else was found: withoutPlainLoop)
    const plainLoop = hasLength(points);
    const routes = useMemo(() => (result ? withoutPlainLoop(result) : plan && !plainLoop ? [plan.shortest] : []), [result, plan, plainLoop]);
    // The versions of the ride, and the earlier one shown alone on the map instead of the latest (read-only)
    const versions = useMemo(() => versionList(history, { id: versionId, hasResult: !!result, origin }), [history, versionId, result, origin]);
    const latestId = versions.at(-1)?.id || null;
    const shown = viewing?.ride?.result ? viewing.ride : null;
    const shownKind = shown ? viewing.pick?.kind || shown.chosen || shown.selected || shown.result.recommended : null;
    const shownPoints = useMemo(() => {
        if (!shown) return null;
        const p = withDefaults(shown.points);
        return { origin: p.origin, destination: p.loop ? null : p.destination, via: p.via };
    }, [shown]);
    // Where the selected route of a changed version leaves its original: lit up under it
    const changed = useMemo(() => {
        const of = (res, kind) => {
            const route = res?.refine && res.routes.find(r => r.kind === kind);
            const original = res?.routes.find(r => r.kind === 'shortest');
            return route && original && route !== original ? changedStretches(route.geometry.coordinates, original.geometry.coordinates) : [];
        };
        return shown ? of(shown.result, shownKind) : of(result, chosen ?? selected);
    }, [shown, shownKind, result, chosen, selected]);
    const routeLabels = labelsFor(result, ROUTE_LABELS);
    const scan = useMemo(() => (scanKey && plan
        // (the heatmap grows out from the shortest route; a loop of a length with no stops from the start itself, where its
        // scored area is centred, not from a loop drawn off to one side of it. A round trip through stops has a real route
        // out to them, and grows from it like any other ride.)
        // (fill: live scores come back from all over the area, so the cells the front passes before theirs is back are
        // coloured with their patch's mean so far, HexField.js)
        ? { key: scanKey, cells: plan.cells, fill: scoreSource === 'live', route: plainLoop
            ? [0, 0].map(() => [plan.shortest.geometry.coordinates[0][1], plan.shortest.geometry.coordinates[0][0]])
            : plan.shortest.geometry.coordinates.map(([lon, lat]) => [lat, lon]) }
        : null), [scanKey, plan]);  // eslint-disable-line react-hooks/exhaustive-deps
    const hasValues = useMemo(() => Object.keys(values).length > 0, [values]);
    const unconfirmed = !sameRide(draft, points);
    const editing = phase !== 'idle' && unconfirmed;         // routes on screen, and the fields no longer match them
    // the shortest route of new points is being found (not an edit of planned routes, not the tour): words can wait in line
    const queueable = phase === 'planning' && !pending && !editing && !tour && !viewing && !talking;
    // What the conversation says by itself (lib/conversation.mjs): the loop's cards while a ride back to the start is set up
    // (②), the guide once the shortest route is in (③), the choice card's buttons while it is the last message (④), and the
    // Next line under the newest reply: what to do now
    const setupBusy = phase === 'planning' || phase === 'running';
    const settingUp = view === 'map' && (phase === 'idle' || editing) && !setupBusy;
    const lastCard = kind => [...messages].reverse().find(m => m.loop === kind)?.id || null;
    const loopAskId = lastCard('ask');
    const stoplessLoop = settingUp && hasLength(draft);
    // the loop's question is live while the loop has no place to pass; its length card once "Just ride a loop" is picked
    const loopLengthId = stoplessLoop && loopRound === 'loop' ? lastCard('length') : null;
    const loopCards = (stoplessLoop && loopAskId) || loopLengthId ? {
        askId: stoplessLoop ? loopAskId : null, lengthId: loopLengthId, km: draft.loop?.km || null,
        onPick: pickLoop, onKm: setLoopKm, onGo: () => { goAfterPlan.current = true; confirmPoints(); }, canGo: !!draft.loop?.km,
    } : null;
    // A loop with no place to pass is not planned by itself: it waits for the loop's round (a pick, then the length and
    // "Find my loop", or the place to pass)
    const roundWaiting = hasLength(draft);
    const roundHint = loopRound === 'loop' ? 'Pick a length in the conversation, then Find my loop'
        : loopRound === 'stop' ? 'Set the place to pass: type it or tap the map' : 'Choose in the conversation how to ride the loop';
    // (it stays while the points are being changed: the new route follows by itself a moment later, and the conversation
    // must not close and open again meanwhile, nor the map fit a typed place as if it were closed)
    const guide = phase === 'ready' && plan && !asked && !askedPhoto && !failure
        ? (plainLoop ? loopGuide(points.loop.km) : shortestGuide(plan.shortest.distance_m, kindOf(points) === 'loop')) : null;
    // A description waiting for the points (a wish, not only questions), or the last one carried over to new points: the
    // routes for it are planned only when the rider presses Plan my ride, so the points can still be moved first
    const goWish = phase !== 'ready' || !plan || asked || askedPhoto || failure ? {}
        : (pendingAsk || pendingPhoto) && holdsWish(pendingAsk, pendingPhoto) ? { go: quoteWish(pendingAsk, pendingPhoto), goKind: 'pending' }
            : !pendingAsk && !pendingPhoto && reuse ? { go: quoteWish(reuse.text, reuse.photo), goKind: 'reuse' } : {};
    const liveChoice = phase === 'done' && !viewing && !pending && !editing && messages.at(-1)?.choice ? messages.at(-1) : null;
    const next = pending || liveChoice || viewing || setupBusy ? null
        : phase === 'idle' ? nextStep({ stage: 'setup', origin: !!draft.origin, destination: !!draft.destination, loop: !!draft.loop,
            emptyStop: draft.via.findIndex(v => !v) + 1, stops: draft.via.filter(Boolean).length, round: loopRound })
            : editing ? null
                : phase === 'ready' && plan && !asked && !askedPhoto && !failure ? nextStep({ stage: 'shortest', kept: kept?.text, ...goWish, phone: narrow, loopKm: plainLoop ? points.loop.km : null })
                    : phase === 'done' && result ? nextStep({ stage: talking ? 'ticked' : 'routes', kept: kept?.text, phone: narrow }) : null;
    const hasConvo = !!asked || !!askedPhoto || messages.length > 0 || !!failure || !!pendingAsk || !!pendingPhoto || history.length > 0
        || !!guide || phase === 'planning';
    const convoOpen = hasConvo && !convoHidden;
    // The phone's conversation closed shows one line (newsLine): what the app is doing, else the newest thing said (once
    // routes are on screen, not the replies from while the points were set), else the routes, the guide or the Next line
    const reading = !!pending && advisorSteps[0]?.key === 'read';
    const lastSaid = [...messages].reverse().find(m => m.role === 'assistant' && (phase === 'idle' || !m.setup));
    // A route tapped on the map and not chosen yet: the sheet's line chooses it (not while the app reads or answers)
    const sheetChoose = narrow && hasConvo && phase === 'done' && result && !viewing && !chosen && !pending && !reading
        && mapPick?.version === versionId && mapPick.kind === selected && routeLabels[selected]
        ? { label: routeLabels[selected], onChoose: () => setChosen(selected) } : null;
    const sheetNews = narrow && hasConvo ? newsLine({ reading, pending: !!pending, phase, failure,
        said: lastSaid && (lastSaid.loop === 'ask' ? LOOP_ASK : lastSaid.loop === 'length' ? LOOP_LENGTH_ASK : lastSaid.text),
        routes: phase === 'done' && result ? routes.length : 0, chosen: chosen && routeLabels[chosen],
        guide, next: [next].flat()[0] }) : null;
    // ...and opens by itself (to half the screen, each key once) only where the rider waits for it: new routes (compared on
    // the map), an answer once it is complete, a card waiting for a pick (the loop's, a choice), "Plan my ride", a route
    // tapped on the map (its card is brought to the middle). Not while an answer is on its way, nor for the replies while
    // the points are set: otherwise it stays as the rider left it.
    const lastMessage = messages.at(-1);
    const answered = !pending && lastMessage?.role === 'assistant' && !lastMessage.setup && !!lastMessage.turn_id;
    const sheetWake = !narrow ? null : [
        lastMessage?.role === 'assistant' && (lastMessage.loop || lastMessage.choice) && { key: `card:${lastMessage.id}`, size: 'half' },
        answered && { key: `answer:${lastMessage.id}`, size: 'half' },
        phase === 'done' && result && !viewing && { key: `routes:${versionId}`, size: 'half' },
        next && goWish.go && { key: `go:${versionId}:${goWish.go}`, size: 'half' },
        // a loop of a length waits for its description (the plain loop is not shown): the sheet asks for it
        next && plainLoop && !goWish.go && phase === 'ready' && { key: `describe:${versionId}`, size: 'half' },
        routeTap > 0 && { key: `tap:${routeTap}`, size: 'half' },
        tourSheet === 'half' && { key: `tour:${tour?.i}`, size: 'half' },
    ].filter(Boolean);

    // Street photos: once a route is clicked, the best places along it that have a photo (the API lists the places that fit
    // the preference best, most have no photo, so all are asked for and the first three with one are shown). Asked once per route.
    const [shotKind, setShotKind] = useState(null);           // the route the rider clicked: its photos are shown
    const [shots, setShots] = useState([]);
    const photoCache = useRef(new Map());
    // A photo opened in the street viewer (under the map's menus), and where the photo it shows now was taken
    const [viewerShot, setViewerShot] = useState(null);
    const [viewerAt, setViewerAt] = useState(null);
    const closeViewer = useCallback(() => { setViewerShot(null); setViewerAt(null); }, []);
    useEffect(() => { setShotKind(null); }, [result]);
    const shotRoute = !editing && pin && shotKind && shotKind === selected ? result?.routes.find(r => r.kind === shotKind) : null;
    const [shotsAnswered, setShotsAnswered] = useState(false);   // the photos of shotRoute are in (none found counts)
    useEffect(() => {
        setShotsAnswered(false);
        if (!shotRoute?.spots?.length) { setShots([]); setShotsAnswered(!!shotRoute); return undefined; }
        const id = routeId(result.region_id, shotRoute);
        const known = photoCache.current.get(id);
        if (known) { setShots(pickShots(shotRoute.spots, known)); setShotsAnswered(true); return undefined; }
        setShots([]);
        const abort = new AbortController();
        DataService.StreetPhotos(askPlacesOf(shotRoute.spots), abort.signal).then(photos => {
            photoCache.current.set(id, photos);
            setShots(pickShots(shotRoute.spots, photos));
            setShotsAnswered(true);
        }, () => { if (!abort.signal.aborted) setShotsAnswered(true); });   // no photos (not set up, or Mapillary is down): the route just has none
        return () => abort.abort();
    }, [shotRoute]);  // eslint-disable-line react-hooks/exhaustive-deps
    // The viewer belongs to the photos of one route: it closes when they go (another route, the layer switched off)
    // (the tour shows only the 360° ones when the route has any: the rider is asked to look around in one)
    const shownShots = useMemo(() => {
        if (!layers.photos) return [];
        const panos = tour ? shots.filter(s => s.photo?.is_pano) : [];
        return panos.length ? panos : shots;
    }, [layers.photos, shots, !!tour]);  // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => { if (!shownShots.length) closeViewer(); }, [shownShots.length, closeViewer]);
    const planningBusy = phase === 'planning' || phase === 'running';
    // The points can be changed while the shortest route is being found: that search is dropped and the newest points are
    // planned (confirmPoints). Only routes being planned for a description hold them.
    const pointsLocked = phase === 'running';
    // the circle a loop's length reaches, while the length is being chosen (not over the routes once they are planned); a
    // loop of a length keeps it until its routes are in (the plain loop is not shown: plainLoop)
    const reach = useMemo(() => (phase === 'idle' || editing || (plainLoop && !result) ? reachOf(draft) : null),
        [draft, phase, editing, plainLoop, result]);
    const bothDrafted = isComplete(draft);                   // every point the ride needs is set (a loop needs only its start)
    // a stop just added ("+ Stop") or picked, still empty: the rider is about to fill it, so the route waits for it
    const holding = !!adjusting && viaIndex(adjusting) >= 0 && !getPoint(draft, adjusting);

    // No Confirm: once every point the ride needs is set, the shortest route is planned by itself, AUTO_PLAN_MS after the
    // last change (a chip dragged or a point moved again starts the wait over; Esc in the wait gives the change up). A ride
    // back to the start with no place to pass asks in the conversation instead, at once (its length card plans it). A draft
    // that could not be planned (no route, outside the areas) is not tried again until it changes.
    // While a route is being found or planned a point can still be moved: that work is dropped and planned again from where
    // the point was left (the last place wins). A loop already planned keeps its length when its start moves.
    useEffect(() => {
        if (view !== 'map' || !unconfirmed || !bothDrafted) return undefined;
        if (hasLength(draft) && !(phase !== 'idle' && draft.loop?.km)) {
            if (!loopRound && !planningBusy) askLoop();
            return undefined;
        }
        if (holding || planTried.current === draft) return undefined;
        const timer = setTimeout(() => { planTried.current = draft; confirmPoints(); }, AUTO_PLAN_MS);
        return () => clearTimeout(timer);
    }, [view, planningBusy, unconfirmed, bothDrafted, draft, loopRound, holding]);  // eslint-disable-line react-hooks/exhaustive-deps

    // ---- The tour (lib/tutorial.mjs): a first ride, step by step. Offered by itself to a rider with no rides yet (once per
    // account in this browser), and again from Help. It plans the demo loop with its own settings (precomputed scores: the same
    // routes in seconds), and the rider's are put back after it. Its ride stays in the list like any other.
    // The routes just planned, against the shortest way: the one looked at (Best match, unless another was clicked), how much
    // better it fits the wish, and where both are (the box the map shows)
    const tourCompare = useMemo(() => {
        if (!tour || !result || result.refine) return null;
        const shortest = result.routes.find(r => r.kind === 'shortest');
        const kind = selected && selected !== 'shortest' ? selected : result.routes.some(r => r.kind === 'preferred') ? 'preferred' : result.recommended;
        const best = result.routes.find(r => r.kind === kind);
        if (!shortest || !best || best === shortest || !(best.match > shortest.match)) return null;
        const why = whyRoute(best, shortest, result.weights);
        return {
            text: `Next to the shortest way (the dashed line), ${ROUTE_LABELS[best.kind]} has ${why.charAt(0).toLowerCase()}${why.slice(1)}`,
            caption: 'How well each fits your wish',
            rows: [{ label: ROUTE_LABELS.shortest, colour: routeLook.ui.shortest, fit: shortest.match },
                { label: ROUTE_LABELS[best.kind], colour: routeLook.ui[best.kind], fit: best.match, strong: true }],
            box: boundsOf(toLatLng([shortest, best])),
            trace: [toLatLng([shortest]), toLatLng([best])],
        };
    }, [!!tour, result, selected, routeLook]);  // eslint-disable-line react-hooks/exhaustive-deps
    // What a fine-tune changed: the stretches the new route takes instead of the old (the main ones), how long they are against
    // the whole ride, how well they fit the change against the old ones, and where they are
    const tourTweak = useMemo(() => {
        if (!tour || !result?.refine) return null;
        const route = result.routes.find(r => r.kind === (chosen ?? selected));
        const original = result.routes.find(r => r.kind === 'shortest');
        if (!route || !original || route === original) return null;
        const main = paths => paths.filter(p => pathLength(p) >= TWEAK_MIN_M);
        const fresh = main(changedStretches(route.geometry.coordinates, original.geometry.coordinates));
        const old = main(changedStretches(original.geometry.coordinates, route.geometry.coordinates));
        const metres = fresh.reduce((sum, p) => sum + pathLength(p), 0);
        if (!fresh.length || metres > original.distance_m * 0.6) return null;
        const before = meanAlong(old, values), now = meanAlong(fresh, values);
        const one = fresh.length === 1;
        const box = boundsOf([...fresh, ...old].flat());
        return {
            text: `The fine-tune changed ${(metres / 1000).toFixed(1)} km of your ${(original.distance_m / 1000).toFixed(1)} km ${points.loop ? 'loop' : 'ride'}: `
                + `the ${one ? 'stretch' : 'stretches'} lit in yellow. The dashed line is how it went before; the rest of the ride is as it was.`,
            ...(before !== null && now !== null && now > before ? {
                caption: `How well ${one ? 'that stretch fits' : 'those stretches fit'} your change`,
                rows: [{ label: 'Before', colour: routeLook.ui.shortest, fit: before }, { label: 'Now', colour: routeLook.ui[route.kind], fit: now, strong: true }],
            } : { rows: [] }),
            box, view: grow(box, 0.12), trace: [...fresh, ...old],
            whole: boundsOf(toLatLng([route, original])),            // the whole ride, before and after, shown first
        };
    }, [!!tour, result, chosen, selected, values, routeLook, points.loop]);  // eslint-disable-line react-hooks/exhaustive-deps
    const tourState = {
        narrow,
        origin: near(draft.origin, DEMO.start), stop: near(draft.via[0], DEMO.stop), loop: !!draft.loop,
        km: (phase === 'ready' || phase === 'done') && plan ? Math.round(plan.shortest.distance_m / 1000) : null,
        photo: !!photo && !photo.busy,
        sent: (pending && phase === 'ready') || phase === 'running' || (phase === 'done' && !!result),
        progress: phase === 'running' && progress.total ? `${progress.done} of ${progress.total} places` : '',
        result: phase === 'done' && !!result,
        pinned: !!pin, viewer: !!viewerShot, pano: !!viewerShot?.photo?.is_pano, noShots: !layers.photos || (!!shotRoute && shotsAnswered && !shots.length),
        chosen: !!chosen,
        answered: !pending && messages.some(m => m.role === 'assistant' && m.question),
        refined: !pending && (origin?.kind === 'refine' || !!messages.at(-1)?.note),
        versions: versions.length,
        compare: tourCompare, tweak: tourTweak,
    };
    // a step done (the start tapped, the routes in, ...) goes on to the next by itself
    useEffect(() => {
        if (!tour) return;
        const n = advance(tour.i, tourState);
        if (n !== tour.i) setTour(n < TOUR.length ? { i: n } : null);
    });
    const tourId = tourStep?.id;
    useEffect(() => {
        if ((tourId === 'sidebar' || tourId === 'finish') && !narrow) setSidebarOpen(true);
        if (['shortest', 'routes', 'ask', 'refine', 'versions'].includes(tourId)) setConvoHidden(false);
        if (narrow && tourId === 'loop') setMobileField('destination');
        else if (narrow && tourId) setMobileField(null);
        // the step's words are typed into the message box for the rider to send (on a computer the box has the focus, its
        // caret running ahead of them; on a phone not: no keyboard over the screen)
        const fill = fillOf(tourStep);
        if (fill) typeIn(fill, !narrow);
        else stopTyping();
        // a phone: the map frames the step's places above the card (the card is measured before this runs: Tutorial tells
        // where it is as it lays out, and the map reads that as it flies). A computer: the street photos and the tick frame the
        // chosen route in the open part, right of the card and clear of the message box (the photos' cards too), so nothing
        // the step is about is under a panel and the map never needs moving by hand. While the satellite images are read,
        // both frame the shortest way round under the card at the top (inset, below)
        const frame = narrow ? tourStep?.map : tourId === 'photos' || tourId === 'tick' ? 'route' : tourId === 'scoring' ? 'shortest' : null;
        const route = frame === 'route' ? result?.routes.find(r => r.kind === selected) : frame === 'shortest' ? plan?.shortest : null;
        const room = narrow || tourId === 'scoring' ? null : { ...tourCardRoom(TOUR_SPILL), ...(tourId === 'photos' && { bottom: TOUR_SHOT_ROOM }) };
        if (frame === 'demo') setFocus({ key: `tour-${tourId}-${Date.now()}`, points: DEMO.view });
        else if (route) setFocus({ key: `tour-${tourId}-${Date.now()}`, points: boundsOf(toLatLng([route])), ...(room && { room }) });
    }, [tourId]);  // eslint-disable-line react-hooks/exhaustive-deps
    // (a computer) room left of the routes for the tour's card (and for the cards on the map that run past them: spill), when
    // the open part of the map has enough
    function tourCardRoom(spill = 0) {
        const open = window.innerWidth - inset.left - inset.right;
        return !narrow && open - TOUR_CARD_ROOM - spill >= 320 ? { left: TOUR_CARD_ROOM + spill } : {};
    }
    // The map's part of a step (the routes compared, the stretch a fine-tune changed): the map goes there first, and the routes
    // are traced for the tour to light once it has (spotFor: the step they are shown for), so the light never travels with the map
    const [spotFor, setSpotFor] = useState(null);
    const spotWait = useRef(null);
    // (a phone lights the shortest way round on the map too, once it is in)
    const tourShortest = useMemo(() => (narrow && tourId === 'shortest' && plan
        ? { box: boundsOf(toLatLng([plan.shortest])), trace: [toLatLng([plan.shortest])] } : null), [narrow, tourId, plan]);
    const tourAt = tourId === 'compare' ? tourCompare : tourId === 'changed' ? tourTweak : tourId === 'shortest' ? tourShortest : null;
    useEffect(() => {
        setSpotFor(null);
        spotWait.current = null;
        const at = tourAt, id = tourId;
        if (!at) return undefined;
        // on a computer the card goes left of the routes, over the map: they are framed in the room right of it (when there
        // is enough), so they show large
        const room = tourCardRoom();
        let timer = 0;
        // the map glides there slowly; once it rests (or after the glide's time anyway), `then`
        const glide = (points, seconds, then) => {
            setFocus({ key: `tour-${id}-${Date.now()}`, points, glide: seconds, ...(room.left && { room }) });
            const go = () => { clearTimeout(timer); spotWait.current = null; then(); };
            spotWait.current = { since: performance.now(), go };
            clearTimeout(timer);
            timer = setTimeout(go, seconds * 1000 + 600);
        };
        const light = () => setSpotFor(id);
        // a fine-tune: the whole ride with the change on it first, then in to the stretch
        if (at.whole) glide(at.whole, TOUR_WHOLE_S, () => { timer = setTimeout(() => glide(at.view || at.box, TOUR_GLIDE_S, light), TOUR_WHOLE_MS); });
        else glide(at.view || at.box, TOUR_GLIDE_S, light);
        return () => { clearTimeout(timer); spotWait.current = null; };
    }, [tourId, narrow && !!tourAt]);  // eslint-disable-line react-hooks/exhaustive-deps
    const mapSettled = () => {
        const wait = spotWait.current;
        if (wait && performance.now() - wait.since > 120) wait.go();
    };
    const tourTrace = spotFor && spotFor === tourId ? tourAt?.trace : null;
    // offered by itself once the list of rides is in and empty, on a blank page
    const tourOffered = useRef(false);
    useEffect(() => {
        if (tourOffered.current || tour || !settingsLoaded || !ridesLoaded) return;
        tourOffered.current = true;
        let seen = true;
        try { seen = !!localStorage.getItem(TOUR_KEY(user.uid)); } catch { /* storage off: not offered */ }
        const blank = phase === 'idle' && !messages.length && !pendingAsk && !pendingPhoto;
        if (blank && shouldOffer({ seen, loaded: ridesLoaded, rides: rides.length })) setTour({ i: 0 });
    }, [ridesLoaded, settingsLoaded]);  // eslint-disable-line react-hooks/exhaustive-deps
    function beginTour() {
        track('feature_use', { feature: 'tutorial' });
        tourKept.current = { scoreSource, limits };
        newRide();
        setScoreSource(DEMO.settings.score_source);
        setLimits({ detour: DEMO.settings.max_detour, km: DEMO.settings.max_extra_m / 1000 });
        if (!narrow) setSidebarOpen(true);
        setFocus({ key: `tour-${Date.now()}`, points: DEMO.view });
    }
    function endTour(planOwn) {
        try { localStorage.setItem(TOUR_KEY(user.uid), 'seen'); } catch { /* offered again next time */ }
        // words the tour typed in the message box and left unsent go with it (whole, or part way)
        stopTyping();
        if (tourWords(text.trim())) setText('');
        setTourCard(null);
        const kept = tourKept.current;
        tourKept.current = null;
        if (kept) { setScoreSource(kept.scoreSource); setLimits(kept.limits); }
        closeViewer();
        setTour(null);
        if (planOwn) newRide();
    }
    function tourNext() {
        if (tourId === 'welcome') beginTour();
        if (tourId === 'look') closeViewer();
        if (tourId === 'versions' && viewing) viewVersion(null);
        setTour({ i: settle(tour.i + 1, tourState) });
    }
    // the photo the tour gives, attached as if it were dropped on the message box
    async function tourPhoto() {
        try {
            const blob = await (await fetch(DEMO.photo)).blob();
            await attachPhoto(new File([blob], 'demo-photo.jpg', { type: blob.type || 'image/jpeg' }));
        } catch { setMessage('The demo photo could not be loaded.'); }
    }
    // The demo's words are planned with the wish read from them before (the same routes every time); other words are read as usual
    function planTour(sent, picture) {
        const fixed = DEMO.wish && sameWords(sent, DEMO.text);
        planRoutes(sent, picture, fixed ? { wish: DEMO.wish, settings: DEMO.settings } : { triage: true, settings: DEMO.settings });
    }
    // The tour types its words into the message box a letter at a time (typingDelays), as the rider would; a key the rider
    // presses meanwhile makes the box theirs (the typing stops), and sending (or "Do it for me") sends the words whole
    const typer = useRef(null);         // {words, shown, timer}: the words being typed and what the box shows of them so far
    function stopTyping() {
        const t = typer.current;
        if (t) clearTimeout(t.timer);
        typer.current = null;
        return t;
    }
    function typeIn(words, focus) {
        stopTyping();
        setText('');
        if (focus) requestAnimationFrame(() => composerInput.current?.focus({ preventScroll: true }));
        if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { setText(words); return; }
        const delays = typingDelays(words);
        const t = { words, shown: '', timer: 0 };
        let n = 0;
        const tick = () => {
            if (typer.current !== t) return;
            const box = composerInput.current;
            if (box && box.value !== t.shown) { typer.current = null; return; }
            n += 1;
            t.shown = words.slice(0, n);
            setText(t.shown);
            if (n >= words.length) typer.current = null;
            else t.timer = setTimeout(tick, delays[n]);
        };
        typer.current = t;
        t.timer = setTimeout(tick, TYPE_AFTER_MS);
    }
    // what "Do it for me" sends: the words being typed (whole), else what the box has, else the step's own
    const typedOr = words => stopTyping()?.words || text.trim() || words;
    function tourChip(words) {
        if (pending) return;
        if (tourId === 'ask') ask(words);
        else followUp(words, null);
    }
    function tourDo() {
        if (tourId === 'start') setDraftPoint('origin', DEMO.start);
        else if (tourId === 'stop') setDraftPoint(viaId(0), DEMO.stop);
        else if (tourId === 'loop') startLoopDraft();
        else if (tourId === 'photo') tourPhoto();
        else if (tourId === 'describe' && plan && phase === 'ready' && !pending) planTour(typedOr(DEMO.text), photo && !photo.busy ? photo : null);
        else if (tourId === 'routes' && result) {
            // Best match: the route the tour fine-tunes later (the planner's pick when there is none)
            const kind = result.routes.some(r => r.kind === 'preferred') ? 'preferred' : result.recommended;
            const row = document.querySelector(`.route-row[data-kind="${kind}"] .route-main`);
            if (row) row.click(); else selectRoute(kind);
        } else if (tourId === 'photos' && shownShots.length) setViewerShot(shownShots[0]);
        else if (tourId === 'tick' && selected) setChosen(selected);
        else if (tourId === 'ask') tourChip(typedOr(DEMO.questions[0]));
        else if (tourId === 'refine') tourChip(typedOr(DEMO.refine));
    }
    // the place a step asks to tap on the map
    const tourRing = tourId === 'start' ? { point: DEMO.start, which: 'origin', colour: ROUTE_LINES.light.shortest, label: `Start at ${DEMO.start.name}` }
        : tourId === 'stop' ? { point: DEMO.stop, which: viaId(0), colour: stopColour(0), label: `Pass ${DEMO.stop.name}` } : null;

    const loopRide = kindOf(points) === 'loop';
    const fieldName = id => (id === 'origin' ? 'start' : id === 'destination' ? 'destination' : `stop ${Number(id.slice(3)) + 1}`);
    // what an empty field asks for: a stop is a place to pass (recommended)
    const askFor = id => (narrow ? (id.startsWith('via') ? 'Add a place to pass' : `Set ${fieldName(id)}`) : id.startsWith('via') ? 'Add a place to pass (recommended): type it or tap the map' : `Set the ${fieldName(id)}: type it or tap the map`);
    // a phone, a set point open to edit: its pin can be dragged on the map instead (said in bold over the map)
    const dragHint = narrow && mobileField !== null && !pointsLocked && !!getPoint(draft, mobileField);
    const hint = message || persistenceError
        || (dragHint ? 'Or drag its pin on the map' : null)
        || (adjusting && phase !== 'idle' && !pointsLocked ? (narrow ? `Set ${fieldName(adjusting)}` : `Tap the map to set the ${fieldName(adjusting)} · Esc to cancel`)
        : editing ? (roundWaiting ? roundHint : bothDrafted ? 'Finding the new route…' : 'Set every point, or press Esc to cancel')
        : phase === 'idle' ? (bothDrafted ? (roundWaiting ? roundHint : holding ? askFor(adjusting) : 'Finding the shortest route…')
            : askFor(adjusting || fieldIds(draft).find(id => !getPoint(draft, id)) || 'origin'))
            : phase === 'planning' ? (plainLoop ? 'Getting your loop ready…' : 'Finding the shortest route…')
                // the shortest route is in: the conversation says what to do next (③); here only how the scoring goes, or the
                // same words while the conversation is hidden
                : phase === 'ready' && !asked && !askedPhoto ? (scoring ? `Reading the satellite images ${scoring.done} of ${scoring.total}`
                    : convoOpen ? '' : `${plainLoop ? `Loop of about ${points.loop.km}` : `${loopRide ? 'Loop' : 'Shortest route'} ${(plan.shortest.distance_m / 1000).toFixed(1)}`} km. ${goWish.go ? 'Press Plan my ride when the points look right' : 'Now describe your ride'}`) : '');
    // What the words (or photo) sent before the points are waiting for: only the part still missing, which the fields light up
    const missingField = fieldIds(draft).find(id => !getPoint(draft, id));
    // the field to fill next pulses (in a new ride: the start, then a place to pass, then the destination)
    const wanted = phase === 'idle' && !setupBusy ? (adjusting && !getPoint(draft, adjusting) ? adjusting : missingField) || null : null;
    // a tap on the map would place a point now (the map shows the crosshair)
    const tapFills = view === 'map' && !shown && !pointsLocked && !!(adjusting || (phase === 'idle' && missingField && !roundWaiting));
    // the point a click on the map drops now: rings ripple from the mouse pointer over the map, in that point's colour
    const tapWhich = tapFills ? adjusting || missingField : null;
    const tapColour = !tapWhich ? null : tapWhich === 'origin' ? ROUTE_LINES.light.shortest
        : tapWhich === 'destination' ? ROUTE_LINES.light.preferred : stopColour(viaIndex(tapWhich));
    // they follow a mouse over the map itself (not over a point, a card or a control); a finger has none: the line above the
    // message box says what a tap does
    const tapCursor = useRef(null);
    const tapOn = !!tapColour;
    useEffect(() => {
        const ring = tapCursor.current, area = ring?.parentElement;
        if (!ring || !area) return undefined;
        const move = e => {
            const t = e.target;
            const over = e.pointerType === 'mouse' && !!t.closest?.('.leaflet-container') && !t.closest('.leaflet-marker-icon, .leaflet-control, .map-overlay');
            if (over) {
                const box = area.getBoundingClientRect();
                ring.style.translate = `${e.clientX - box.left}px ${e.clientY - box.top}px`;
            }
            ring.toggleAttribute('data-on', over);
        };
        const away = () => ring.removeAttribute('data-on');
        area.addEventListener('pointermove', move);
        area.addEventListener('pointerleave', away);
        return () => { area.removeEventListener('pointermove', move); area.removeEventListener('pointerleave', away); };
    }, [tapOn]);
    const placeholder = goWish.goKind === 'pending' ? 'Add to your description, or press Plan my ride…'
        : goWish.goKind === 'reuse' ? 'Describe a different ride, or press Plan my ride…'
        : pendingAsk || pendingPhoto ? (bothDrafted ? (roundWaiting ? 'Choose how to ride the loop…' : 'Finding the shortest route…')
        : (missingField || 'origin').startsWith('via') ? 'Now add a place to pass, or the destination…' : `Now set the ${fieldName(missingField || 'origin')}…`)
        : phase === 'planning' ? (plainLoop ? 'Getting your loop ready…' : 'Finding the shortest route…')
        : phase === 'running' ? 'Working on your routes…'
            : viewing ? `Say how to change ${viewing.name}…`
            : talking ? 'Ask about this route, or say how to change it…'
                : phase === 'ready' && !asked && !askedPhoto ? 'What would you like to ride past? Or add a photo'
                    : phase === 'done' ? 'Describe another ride, ask, or say how to change these…'
                        : "Describe the scenery you'd like to see";
    // On a phone the box is one row until it is typed in (as Claude's is): a hint short enough for that row
    const phoneHint = goWish.goKind === 'pending' ? 'Add more, or Plan my ride'
        : goWish.goKind === 'reuse' ? 'Describe a different ride'
        : pendingAsk || pendingPhoto ? (bothDrafted ? (roundWaiting ? 'Choose how to ride the loop' : 'Finding the shortest route…') : 'Now set your points')
        : phase === 'planning' ? (plainLoop ? 'Getting your loop ready…' : 'Finding the shortest route…')
        : phase === 'running' ? 'Working on your routes…'
            : viewing ? `Change ${viewing.name}`
            : talking ? 'Ask or change this route'
                : phase === 'ready' && !asked && !askedPhoto ? 'What would you like to pass?'
                    : phase === 'done' ? 'Ask, or say what to change'
                        : 'Ride past… or add a photo';
    const canSend = (!!text.trim() || (!!photo && !photo.busy)) && (queueable || phase !== 'planning') && phase !== 'running' && !pending && !editing && !(viewing && !viewing.ride);
    // The selected route is drawn in the heatmap's colours once the routes are in, from its weakest stretch to its best; the
    // legend card explains them (the places' scores while the heatmap is on, the route's own range once it is off)
    const routeHeat = shown ? Object.keys(shown.values || {}).length > 0 && layers.routes : !!result && hasValues && !editing && layers.routes;
    // On a phone the heatmap is a setting that holds for every ride: off, only the routes show (no colours while they are
    // found either); on, the places' colours show while the routes are found and stay once they are in
    // a phone, as a computer: the heatmap shows while the routes are searched, then fades once they are in (the Heatmap
    // setting off: never shown); the setting's switch, once routes are in, shows it or puts it away again
    const mapHeat = !narrow || heatWanted ? heat : heat === 'off' ? 'off' : 'hidden';
    const heatOnMap = !shown && (mapHeat === 'scan' || mapHeat === 'settle' || mapHeat === 'shown');
    // a phone, the heatmap coming in: the heaviest thing on the map, so the top line says where to turn it off
    const heatTip = narrow && heatWanted && mapHeat === 'scan' && !shown && !message && !persistenceError;
    const routesIn = hasValues && phase === 'done';
    const phoneHeatOn = routesIn ? heatOnMap : heatWanted;
    const setPhoneHeat = on => { track('map_layer_change', { layer: 'heatmap', shown: on }); setHeatWanted(on); if (routesIn) setHeat(on ? 'shown' : 'hidden'); };
    const legendOn = shown ? routeHeat : hasValues && (heatOnMap || routeHeat);
    const legendEnds = heatOnMap || !routeHeat ? ['Poor match', 'Good match'] : ['Weakest stretch', 'Best stretch'];
    // Colours only for the route the traffic was checked on, while that route is still the one on screen
    const trafficShown = useMemo(() => (trafficColours && !editing && traffic && traffic.version_id === versionId
        && traffic.route_kind === (chosen ?? selected) ? traffic : null), [trafficColours, editing, traffic, versionId, chosen, selected]);
    const heatToggle = phase === 'done' && hasValues && (heat === 'hidden' || heat === 'shown');
    // Pixels the panels cover, so the map frames the routes in the open part
    // (a tour step on the map, on a phone: the conversation is away and the tour's card is at the bottom)
    // (and a step that frames the map under a card at the top, a phone's or a computer's: the routes are framed below it)
    const tourLow = narrow && tourSheet === 'away' && tourCard ? tourCard.H - tourCard.top : null;
    const tourHigh = tourCard && (narrow ? tourStep?.map && tourStep.dock === 'top' : tourId === 'scoring') ? tourCard.bottom - 24 : 0;
    const inset = narrow
        ? { top: Math.max(90, tourHigh), right: 16, bottom: (tourLow ?? sheetLayout.height) + 16, left: 16 }
        : { top: Math.max(phase === 'idle' ? 72 : 190, tourHigh), right: 16, bottom: tour ? Math.max(120, DOCK_BOTTOM + dockH) : 120,
            left: (sideOpen ? sideWidth : SIDE_RAIL) + (convoOpen ? PANEL_GAP + panelW : 0) + 16 };

    // The cards over the route lines: the pinned one. An earlier version on show has the card of the route clicked on it,
    // whose tick uses that version again (it becomes the newest, with that route ticked).
    const viewedCard = project => {
        const pick = viewing?.pick, r = pick && shown.result.routes.find(x => x.kind === pick.kind);
        if (!r) return null;
        const name = labelsFor(shown.result, ROUTE_LABELS)[r.kind];
        return (
            <RouteInfo key={`v-${viewing.id}-${r.kind}`} route={r} label={name} show point={project(pick.latlng)} pinned
                detour={withoutPlainLoop(shown.result) === shown.result.routes} chosen={false} actionLabel={`Go back to ${viewing.name} with the ${name} route`} onChoose={() => reuseVersion(r.kind)} />
        );
    };
    const routeCards = project => (shown ? !editing && layers.routes && viewedCard(project) : !editing && layers.routes && result && result.routes.map(r => {
        // Only a clicked route has a card (hovering a line just thickens it)
        const pinned = r.kind === selected && !!pin;
        const anchor = pinned ? pin.latlng : null;
        return (
            <RouteInfo key={r.kind} route={r} label={routeLabels[r.kind]} show={pinned} point={anchor && project(anchor)} pinned={pinned}
                delay={pinned ? pin.delay : 0} chosen={chosen === r.kind} detour={routes === result.routes}
                onChoose={() => setChosen(c => (c === r.kind ? null : r.kind))} />
        );
    }));

    const editMobilePoint = which => {
        setMobileField(which);
        setAdjusting(which);
    };
    // A set point's chip tapped once (a phone): it opens to show the whole name, and the map waits for nothing (pickPoint):
    // a tap there closes it again. A second tap on it edits it (RoutePicker: the keyboard, and the map armed for it).
    // The point bar's X (as in a maps app): every point off at once, and the start field open for the new one. With routes
    // on screen it is an edit like any other: Cancel puts the old points back; complete points are planned automatically.
    const clearMobilePoints = () => {
        setMessage('');
        setDraft(NEW_RIDE_POINTS);
        if (phase === 'idle') setLoopRound(null);
        setMobileField('origin');
        setAdjusting('origin');
    };
    const pointActions = narrow && editing && !pointsLocked && (!bothDrafted || roundWaiting || holding) && (
        <div className="mobile-point-actions">
            <button type="button" className="mobile-point-cancel" onClick={() => { setMobileField(null); cancelPoints(); }}>Cancel</button>
        </div>
    );
    const addMobileStop = () => {
        const empty = draft.via.findIndex(p => !p);
        if (empty >= 0) editMobilePoint(viaId(empty));
        else if (draft.via.length < MAX_VIA) { addDraftStop(); setMobileField(viaId(draft.via.length)); }
    };
    const searchMenu = <SearchMenu mobile={narrow} limits={limits} onLimits={setLimits}
        source={scoreSource} onSource={chooseSource} gpu={gpu} liveScores={liveScores} />;
    const composer = (<>
        <Composer simplified={narrow} tools={narrow ? searchMenu : null} inputRef={composerInput} pulse={pulse} value={text} onChange={setText} onSubmit={submit}
            placeholder={narrow ? phoneHint : placeholder} disabled={false}
            canSend={canSend} running={busy || (narrow && phase === 'planning' && !canSend)} glow={glow} failed={!narrow && !!message}
            secret={secret && { ...secret, placeholder: secret.purpose === 'off' ? `Password to turn the ${gpu.gpus} GPUs off`
                : `Password to keep ${gpu.gpus} GPUs on for 1.5 hours \u00b7 about $8.50 an hour` }}
            onSecret={sendSecret} onSecretCancel={cancelSecret}
            onAttach={attachPhoto} onDetach={detachPhoto} attachment={photo} />
        {!narrow && searchMenu}
    </>);
    const conversation = (
        <ConversationPanel rideId={rideId} open={narrow ? view === 'map' : convoOpen} mobile={narrow} onChoose={phase === 'done' && !shown && !editing ? narrow ? kind => {
                    selectRoute(kind); setChosen(c => c === kind ? null : kind);
                } : kind => setChosen(c => c === kind ? null : kind) : null} history={history} asked={asked}
                askedImage={askedPhoto?.thumb} askedEcho={askedEcho} phase={phase} plan={plan} points={points} understood={understood} progress={progress}
                expand={expand} result={result} selected={selected} chosen={chosen} thinking={thinking} failure={failure}
                messages={messages} pending={pending} advisorSteps={advisorSteps} onSelect={kind => { if (narrow && viewing) backToLatest(); selectRoute(kind); }} onRetry={m => ask(m.question, m.id)}
                onRetryRoutes={phase === 'done' && plan ? retryRoutes : null} onQuote={quote} onClose={() => setConvoHidden(true)}
                memories={memories} onRemember={turnId => { track('feature_use', { feature: 'memory' }); return remember(turnId, rideRef.current); }} glow={glow} pulse={pulse}
                versions={versions} viewing={viewing} onView={viewVersion}
                loop={loopCards} guide={guide} next={next} nextAction={next && goWish.go ? { label: 'Plan my ride', onClick: planMyRide } : null}
                mobileVersion={narrow && viewing?.ride?.result ? { result: viewing.ride.result, selected: shownKind, onSelect: kind => pickViewed(kind, middleOf(viewing.ride.result.routes.find(r => r.kind === kind))), onChoose: reuseVersion } : null}
                choice={liveChoice && { id: liveChoice.id, ticking: ticking === liveChoice.id }} onPlanChange={planChange} onTickChange={tickChange} />
    );
    const mapDisplay = narrow ? { layers, onLayer: showLayer,
        heat: { on: phoneHeatOn, available: true, onChange: setPhoneHeat } } : null;

    return (
        <RouteColours.Provider value={routeLook}>
        <main ref={appRef} className="app" data-view={view} data-side={sidebarOpen === null ? 'auto' : sideOpen ? 'open' : 'closed'} data-convo={convoOpen ? 'open' : 'closed'}
            data-map-tight={narrow && sheetLayout.tight || undefined} data-sheet-expanded={narrow && sheetLayout.expanded || undefined} data-mobile={narrow || undefined} data-points-expanded={pointsExpanded || undefined}
            data-tone={basemap === 'satellite' || theme === 'dark' ? 'dark' : 'light'} data-base={basemap} data-resizing={resizing || undefined} data-adjusting={tapFills || undefined} style={{ '--side-w': `${sideWidth}px`, '--sheet-h': `${sheetLayout.height}px` }}>
            {/* The phone's screen as one card (.stage), which slides aside over the rides drawer; on a computer it is no box */}
            {narrow && <div className="stage-shadow" ref={stageShadow} aria-hidden="true" />}
            <div className="stage" ref={stage}>
            <div className="map-area" inert={narrow && sideOpen || undefined} data-hide={[!layers.routes && 'routes', !layers.points && phase !== 'idle' && !adjusting && 'points', !layers.areas && 'areas']
                .filter(Boolean).join(' ') || undefined}>
                <HexMap simplified={narrow} paused={narrow && (view !== 'map' || sideOpen || sheetLayout.expanded)} traffic={shown ? null : trafficShown} scan={shown ? null : scan} values={shown ? shown.values || {} : values} heat={shown ? 'hidden' : mapHeat}
                    colors={scale.color} onHeatSettled={() => setHeat(h => (h === 'settle' ? 'hidden' : h))}
                    points={shownPoints || mapPoints} reach={shown ? null : reach} me={location.me} onMeCentred={c => { meCentred.current = c; }} onPick={pickPoint}
                    shots={shown ? [] : shownShots} onShot={shot => { track('feature_use', { feature: 'street_view' }); setViewerShot(shot); }} viewer={viewerShot && viewerAt} routeHeat={routeHeat}
                    routes={shown ? withoutPlainLoop(shown.result) : routes} changed={changed} selected={shown ? shownKind : unlit ? '' : selected ?? 'shortest'}
                    chosen={shown ? (viewing.pick ? null : chosenOf(shown)) : chosen}
                    onRouteSelect={shown ? pickViewed : tapRoute}
                    onPointMove={!shown && !tour ? dragPoint : null} faded={editing || phase === 'planning'}
                    basemap={basemap} labels={labels} mapColours={mapColours} areas={areas} onCentre={c => { mapCentre.current = c; mapSettled(); }}
                    routeColours={routeLook} zoomRef={zoom} focus={focus} inset={inset} overlay={project => (
                        <>
                            {!narrow && routeCards(project)}
                            {tourRing && <TourRing at={project(tourRing.point)} colour={tourRing.colour} label={tourRing.label}
                                onPress={() => setDraftPoint(tourRing.which, tourRing.point)} />}
                            {tourTrace && <TourTrace lines={tourTrace.map(path => path.map(p => project(p)))} />}
                        </>
                    )} />

                {tapColour && <div ref={tapCursor} className="tap-cursor" style={{ '--tap-c': tapColour }} aria-hidden="true" />}
                {(hint || heatTip) && (
                    <div key={`${phase}-${message || persistenceError ? 'm' : ''}`} className={message || persistenceError ? 'status warn' : 'status'} role="status"
                        data-ask={(narrow && (adjusting || dragHint) && !message && !persistenceError) || undefined}>
                        {(phase === 'planning' || scoring) && <Spinner />}
                        {heatTip ? <span className="status-lines">{hint && <span>{hint}</span>}<small className="heat-tip">If the map lags, turn off Heatmap in Map layers</small></span> : hint}
                    </div>
                )}

                <div className="map-controls">
                    <MapBar mobile={narrow} basemap={basemap} setBasemap={pickBasemap} scheme={scheme} setScheme={prefer('heatmap_colours', setScheme)} routeColours={routeLook}
                        areas={regions} onArea={showArea} whereNow={areaHere}
                        layers={{ ...layers, labels, traffic: trafficColours }}
                        onLayer={showLayer}
                        heat={{ on: heat === 'shown' || heat === 'scan' || heat === 'settle', available: heatToggle,
                            onChange: on => { track('map_layer_change', { layer: 'heatmap', shown: on }); setHeat(on ? 'shown' : 'hidden'); } }} />
                    <div className="legend" data-visible={legendOn} aria-hidden={!legendOn}>
                        <i style={{ background: scale.gradient }} />
                        <span>{legendEnds[0]}</span><span>{legendEnds[1]}</span>
                    </div>
                    {viewerShot && !narrow && <StreetViewer shot={viewerShot} onAt={setViewerAt} onClose={closeViewer} />}
                </div>

                {trafficShown && <TrafficLegend traffic={trafficShown} />}

                <MapCorner basemap={basemap} labels={labels} mapColours={mapColours} routeColours={routeLook} gradient={scale.gradient}
                    onZoomIn={() => zoom.current?.zoomIn()} onZoomOut={() => zoom.current?.zoomOut()}
                    locate={{ status: location.status, onPress: pressLocate }}
                    photos={shots.length || narrow ? { on: layers.photos, onToggle: () => showLayer('photos', !layers.photos) } : null}
                    onTour={() => { if (!tour) setTour({ i: 0 }); }} showcase={liveScores ? showcaseArea : undefined} about={about}
                    gpu={liveScores && gpu.configured ? { ...gpu, onToggle: toggleGpus } : null}
                    mobile={narrow} onLayers={e => { layersButton.current = e.currentTarget; setMapSheet(true); }}
                    heatKey={narrow ? { on: !!legendOn, colours: heatKeyColours, ends: legendEnds } : null} />
                {narrow && locBlocked && <LocationBlocked browser={locBlocked.browser} onRetry={retryLocation} onClose={() => setLocBlocked(null)} />}
                {narrow && mapSheet && <MapOptions basemap={basemap} onBasemap={pickBasemap} heat={phoneHeatOn} onHeat={setPhoneHeat}
                    traffic={trafficColours} onTraffic={on => showLayer('traffic', on)}
                    onClose={() => setMapSheet(false)} trigger={layersButton} />}

                {hasConvo && convoHidden && (
                    <button type="button" className="ctl-button convo-tab pop" onClick={() => setConvoHidden(false)} aria-controls="conversation">
                        <Icon name="chat" size={18} />Conversation
                    </button>
                )}

                {/* Bottom up: how to search, the message box, and the ride's points just above it (on a phone: the points
                    alone, at the top; the message box is in the sheet) */}
                <div className="dock" ref={dock}>
                    {view === 'map' && (
                        <RoutePicker mobile={narrow} mobileField={mobileField} onFieldDone={() => setMobileField(null)} draft={draft} armed={adjusting} wanted={wanted} busy={pointsLocked}
                            canCancel={!narrow && editing && !pointsLocked && (!bothDrafted || roundWaiting || holding)} within={covered} searchArea={searchPlaces}
                            onArm={which => { setAdjusting(which); if (narrow) setMobileField(which); }} onFieldFocus={setAddressTyping} onSet={setDraftPoint}
                            onMove={moveDraftPoint} onCancel={cancelPoints} onClearAll={clearMobilePoints}
                            onAddStop={narrow ? addMobileStop : addDraftStop} onRemoveStop={removeDraftStop} onBackToStart={startLoopDraft} onEndElsewhere={endElsewhere} onHere={pickHere} locating={location.status === 'asking' ? hereFor : null} />
                    )}
                    {!narrow && composer}
                </div>
            </div>
            {narrow && view === 'map' && (
                <MobileRideSheet key={rideId + '-' + restoreSheet} content={hasConvo} news={sheetNews} wake={sheetWake} choose={sheetChoose}
                    blocked={sideOpen} thinking={phase === 'running' || !!pending} glow={glow} onLayout={onSheetLayout} footer={<>{pointActions}{composer}</>}
                    away={pointsExpanded || !!viewerShot || tourSheet === 'away'} shut={tourSheet === 'closed'}
                    reveal={phase === 'done' && result && !viewing ? `${versionId}:${routeTap}` : null}>
                    {conversation}
                </MobileRideSheet>
            )}
            {/* a street photo on a phone: a card at the foot of the screen, the sheet stepping down out of its way */}
            {narrow && view === 'map' && viewerShot && <StreetViewer mobile shot={viewerShot} onAt={setViewerAt} onClose={closeViewer} />}
            {narrow && <>
                <button type="button" className="menu-button" onClick={() => setSidebarOpen(true)} aria-label="Open rides" aria-controls="sidebar"
                    inert={sideOpen || undefined}>
                    <Icon name="menu" size={22} />
                </button>
                {/* the left edge pulls the drawer open; the strip of the screen left in view closes it */}
                <div className="drawer-edge" aria-hidden="true" />
                <div className="drawer-catch" onClick={() => setSidebarOpen(false)} aria-hidden="true" />
            </>}
            </div>

            {(!narrow || view === 'home') && <HomeScreen open={view === 'home'} value={homeText} onChange={setHomeText} onStart={startFromHome} onExplore={() => { setSidebarOpen(false); setView('map'); }} about={about} />}

            {!narrow && conversation}

            {tourStep && (
                <Tutorial step={tourStep} index={tour.i} state={tourState} busy={pending || (tourId === 'describe' && phase !== 'ready')}
                    onNext={tourNext} onSkip={() => endTour(false)} onDo={tourDo} onPhoto={tourPhoto} onPlan={() => endTour(true)}
                    mobile={narrow} onCard={setTourCard} />
            )}

            <div className="side-resizer" role="separator" aria-orientation="vertical" aria-label="Sidebar width" tabIndex={0}
                aria-valuemin={SIDE_RAIL} aria-valuemax={SIDE_MAX} aria-valuenow={sideOpen ? sideWidth : SIDE_RAIL}
                onPointerDown={startResize} onKeyDown={resizeByKey} onDoubleClick={() => { setSidebarOpen(true); setSideWidth(SIDE_DEFAULT); }}
                title="Drag to resize · double-click to reset" />
            <Sidebar open={sideOpen} onToggle={() => setSidebarOpen(!sideOpen)} rides={rides} currentId={rideId}
                onRestore={ride => { track('feature_use', { feature: 'ride_open' }); restore(ride); }} onPrefetch={prefetchRide} onNewRide={newRide}
                onDeleteRide={async id => { if (id === rideId) { clearRide(); setRideId(newId()); } await deleteRide(id); }}
                basemap={basemap} setBasemap={pickBasemap} labels={labels} setLabels={on => showLayer('labels', on)}
                theme={theme} setTheme={prefer('theme', setTheme)} scheme={scheme} setScheme={prefer('heatmap_colours', setScheme)} gradient={scale.gradient}
                mapColours={mapColours} setMapColours={prefer('map_colours', setMapColours)}
                routeColours={routeColours} setRouteColours={prefer('route_colours', setRouteColours)} onForkRide={forkRide}
                onClearRides={async () => { clearRide(); setRideId(newId()); await clearSavedRides(); }} onHome={goHome}
                memories={memories} memoryError={memoryError} onForget={forget} onForgetAll={forgetAll}
                trafficColours={trafficColours} setTrafficColours={on => showLayer('traffic', on)} mobile={narrow} mapDisplay={mapDisplay}
                onTour={narrow ? () => { setSidebarOpen(false); if (!tour) setTour({ i: 0 }); } : null} />
            {narrow && <div className="drawer-dim" ref={drawerDim} aria-hidden="true" />}

            {/* The "goo" filter behind the route card's liquid buttons: blur the shapes, then sharpen the alpha again (in sRGB: in
                the default linear colours a dark card's edges came out in bands) */}
            <svg className="svg-defs" width="0" height="0" aria-hidden="true" focusable="false">
                <defs>
                    <filter id="goo" colorInterpolationFilters="sRGB">
                        <feGaussianBlur in="SourceGraphic" stdDeviation="5" result="blur" />
                        <feColorMatrix in="blur" mode="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 18 -7.5" />
                    </filter>
                </defs>
            </svg>
        </main>
        </RouteColours.Provider>
    );
}
