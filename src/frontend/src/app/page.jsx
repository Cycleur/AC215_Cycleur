'use client';
// The whole page: a full-screen map. Left: the sidebar with the rides (each ride is one conversation) and settings, and
// next to it a floating panel with the ride's conversation, written as plain text over a soft aurora. Both push the
// message box and the map to the right as they open. Routes carry their own details: hover a line to see them, click it
// to pin its card, and from the pinned card lock the route or choose it.
import dynamic from 'next/dynamic';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useAuth } from '@/components/AuthProvider';
import DataService from '@/services/DataService';
import useRideHistory from '@/hooks/useRideHistory';
import useMemories from '@/hooks/useMemories';
import useGpuWarm from '@/hooks/useGpuWarm';
import useLocation from '@/hooks/useLocation';
import TrafficLegend from '@/components/TrafficLegend';
import Composer from '@/components/Composer';
import ConversationPanel, { resultSummary } from '@/components/ConversationPanel';
import PointMenu from '@/components/PointMenu';
import RouteInfo from '@/components/RouteInfo';
import HomeScreen from '@/components/Home';
import RoutePicker from '@/components/RoutePicker';
import Sidebar from '@/components/Sidebar';
import MapCorner from '@/components/MapCorner';
import MapBar from '@/components/MapBar';
import { loadCustomAvatar } from '@/components/Avatar';
import { RouteColours } from '@/components/routeColours';
import SearchMenu, { DEFAULT_LIMITS, tierOf } from '@/components/SearchMenu';
import { Icon } from '@/components/icons';
import { DEFAULT_CUSTOM, ROUTE_LABELS, isRouteColours, makeScale, routePalette } from '@/components/palette';
import { DEFAULT_MAP_COLOURS } from '@/components/mapStyle';
import { applyStep, buildRequest } from '@/lib/advisor.mjs';
import { areaOf, areasOf, holds } from '@/lib/areas.mjs';
import { FAILURE_TEXT, boxAround } from '@/lib/location.mjs';
import { askPlacesOf, pickShots, routeId } from '@/lib/street-photos.mjs';
import { NO_POINTS, addStop, effective, getPoint, isComplete, kindOf, placesOf, reachOf, removeStop, rideFields, sameRide, setLoop, setPoint,
    swapPoints, withDefaults } from '@/lib/ride-points.mjs';

// Leaflet needs the browser's window, so the map is only rendered in the browser
const HexMap = dynamic(() => import('@/components/HexMap'), { ssr: false });

const THEME_KEY = 'cycleur-theme';                       // read before the first paint by app/layout.jsx
const ADVISOR_HOLD_MS = 2 * 60 * 1000;   // longer than an advisor turn may run (ADVISOR_BUDGET_S, 60 s)
const toLatLng = routes => routes.flatMap(r => r.geometry.coordinates.map(([lon, lat]) => [lat, lon]));

const SIDE_DEFAULT = 272, SIDE_MIN = 220, SIDE_MAX = 420, SIDE_RAIL = 60, SIDE_COLLAPSE = 150;   // narrower than SIDE_COLLAPSE on release: rail
// What the Layers menu can hide (place names and traffic have their own settings)
const DEFAULT_LAYERS = { routes: true, points: true, areas: true };
// Past the ends of the drag range the sidebar follows less and less, like a rubber band
const rubber = (over, size = 120) => (over * size * 0.55) / (size + 0.55 * Math.abs(over));
const newId = () => `ride-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
const uid = () => (typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : newId());
const panelWidth = () => Math.min(420, Math.max(340, window.innerWidth * 0.28));   // matches --panel-w in the CSS
const PANEL_GAP = 12;                                                                 // the panel floats this far from the edges

// A point about halfway along a route: where its card is pinned when the results arrive
function middleOf(route) {
    const c = route.geometry.coordinates;
    const [lon, lat] = c[Math.floor(c.length / 2)];
    return { lat, lng: lon };
}

export default function Home() {
    const { user, entry, consumeEntry } = useAuth();
    useEffect(() => { consumeEntry(); }, []);
    const WIDTH_KEY = 'cycleur-sidebar-width' + ':' + user.uid;
    const SCHEME_KEY = 'cycleur-cell-colours' + ':' + user.uid;
    const MAP_COLOURS_KEY = 'cycleur-map-colours' + ':' + user.uid;
    const SOURCE_KEY = 'cycleur-score-source' + ':' + user.uid;
    const LIMITS_KEY = 'cycleur-detour-limits' + ':' + user.uid;
    const TRAFFIC_KEY = 'cycleur-traffic-colours' + ':' + user.uid;
    const ROUTE_COLOURS_KEY = 'cycleur-route-colours' + ':' + user.uid;
    const LAYERS_KEY = 'cycleur-layers' + ':' + user.uid;
    const { rides, saveRide, persistRide, getRide, cachedRide, prefetchRide, holdRide, releaseRide, adoptRide, deleteRide,
        clearRides: clearSavedRides, error: persistenceError } = useRideHistory(user.uid);
    const { memories, error: memoryError, remember, forget, forgetAll } = useMemories(user.uid);
    // The ride on screen. A ride starts with two taps on the map and a description; later messages are questions.
    const [rideId, setRideId] = useState(null);
    const rideRef = useRef(null);
    rideRef.current = rideId;
    const [points, setPoints] = useState(NO_POINTS);       // the confirmed ride: start, stops, destination, or a start and a loop length
    const [draft, setDraft] = useState(NO_POINTS);           // what the fields show; becomes `points` on Confirm
    const [phase, setPhase] = useState('idle');              // idle (picking points) | planning | ready | running | done
    const [versionId, setVersionId] = useState(null);
    const restored = useRef(null);
    const savedActivity = useRef(null);
    const [plan, setPlan] = useState(null);                  // {shortest, cells}
    const [values, setValues] = useState({});                // H3 cell -> match (0 poor .. 1 good, null = no score)
    const collected = useRef({});                            // the same values, readable from inside the stream callback
    const [progress, setProgress] = useState({ done: 0, total: 0 });
    const [understood, setUnderstood] = useState(null);      // the preference event: what Gemini understood
    const [expand, setExpand] = useState(null);              // the latest expand event: the search allowed longer routes
    const [result, setResult] = useState(null);
    const [asked, setAsked] = useState('');                  // the description the routes were planned for
    const [thinking, setThinking] = useState(null);          // {start, end} of the route planning, for "Thought for 8s"
    const [failure, setFailure] = useState('');              // the route planning failed
    const [message, setMessage] = useState('');              // a hint shown at the top of the map (wrong tap, no route)
    const [focus, setFocus] = useState(null);
    const job = useRef({ id: 0, abort: null });

    // Route cards: the pinned (selected) route and where its card sits, the route under the pointer, and the route the
    // conversation follows. Locked: only the selected route stays on the map.
    const [selected, setSelected] = useState(null);
    const [pin, setPin] = useState(null);                    // {latlng, delay}
    const [hover, setHover] = useState(null);                // {kind, latlng}
    const [chosen, setChosen] = useState(null);
    const [locked, setLocked] = useState(false);
    // Traffic the advisor last looked at, for colouring the route it was about. Never saved: it is old in minutes.
    const [traffic, setTraffic] = useState(null);
    const [trafficColours, setTrafficColours] = useState(true);
    // Appearance: light | dark, for this browser (not per account: it applies before anyone signs in, see app/layout.jsx)
    const [theme, setTheme] = useState('light');

    // Follow-up conversation. Once a route is chosen or locked, questions go to the ride advisor, which is given that
    // route and the earlier turns of the ride.
    const [messages, setMessages] = useState([]);
    const [advisorSteps, setAdvisorSteps] = useState([]);    // the "Thinking" lines of the answer being worked on
    const advisorJob = useRef(null);                         // AbortController of that answer
    useEffect(() => () => { job.current.abort?.abort(); advisorJob.current?.abort(); }, []);
    // Earlier turns of this ride (a description and its result, or questions and answers), kept when the ride is
    // described again or its points are moved
    const [history, setHistory] = useState([]);
    // Moving a point: the field being filled ('origin', 'destination', 'via0', ...), and the point under the
    // pointer whose "Adjust" button is showing
    const [adjusting, setAdjusting] = useState(null);
    const [pointHover, setPointHover] = useState(null);
    const pointTimer = useRef(0);
    // Bumps when a route is locked or chosen: the message box ripples once, and from then on messages are questions
    const [pulse, setPulse] = useState(0);
    const [pending, setPending] = useState(false);
    const [text, setText] = useState('');
    // The home screen (view 'home') or the map (view 'map'). A ride described on the home screen waits in pendingAsk
    // until its start and destination are tapped, then it is planned.
    const [view, setView] = useState(entry?.view || 'home');
    const [homeText, setHomeText] = useState(entry?.view === 'home' ? entry.text : '');
    const [pendingAsk, setPendingAsk] = useState(entry?.view === 'map' ? entry.text : '');

    // The cells on the map. heat: off | scan (predicting) | settle (done, fading by itself) | hidden | shown (toggle)
    const [heat, setHeat] = useState('off');
    const [scanKey, setScanKey] = useState(null);
    const [scoring, setScoring] = useState(null);            // {done, total} while the places are scored ahead of planning
    const [basemap, setBasemap] = useState('satellite');
    const [labels, setLabels] = useState(true);
    const [layers, setLayers] = useState(DEFAULT_LAYERS);   // which of the map's layers are drawn (Layers menu)
    const [regions, setRegions] = useState([]);              // the areas we cover (lib/areas.mjs), each outlined on the map
    const mapCentre = useRef(null);                          // the middle of the map, for searching typed places
    // The rider's own position: the first press asks for it and flies there, the next ones fly back when the map has moved
    // away, and a press while the map is on the rider turns it off
    const location = useLocation();
    const flyToMe = useRef(false);                           // the next position fix centres the map
    const meCentred = useRef(false);                         // the rider is in the middle of the open part of the map (HexMap tells)
    const pressLocate = () => {
        if (location.status === 'on' && location.me) {
            if (meCentred.current) location.stop();
            else setFocus({ key: `me-${Date.now()}`, points: boxAround(location.me) });
            return;
        }
        if (location.status === 'asking') return;
        flyToMe.current = true;
        setMessage('');
        location.start();
    };
    useEffect(() => {
        if (location.me && flyToMe.current) {
            flyToMe.current = false;
            setFocus({ key: `me-${Date.now()}`, points: boxAround(location.me) });
        }
    }, [!!location.me]);  // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => {
        if (FAILURE_TEXT[location.status]) { flyToMe.current = false; setMessage(FAILURE_TEXT[location.status]); }
    }, [location.status]);
    const [scoreSource, setScoreSource] = useState('precomputed');   // precomputed (scores made in advance, fast) | live (by the model, now)
    const [liveScores, setLiveScores] = useState(true);       // false where the deployment offers precomputed scores only (GKE)
    // How much longer than the shortest route the options may be: {detour: share of it, km}, the smaller one wins; one of
    // the searches in SearchMenu (Close, Balanced, Wide)
    const [limits, setLimits] = useState(DEFAULT_LIMITS);
    // Live scores: Medium uses the GPUs that are up, Extra warms all of them (password, typed into the message box)
    const gpu = useGpuWarm(scoreSource === 'live');
    const [effortPick, setEffortPick] = useState(null);      // 'medium' once chosen while the GPUs are still warm
    const effort = gpu.on && effortPick !== 'medium' ? 'extra' : 'medium';
    const [secret, setSecret] = useState(null);              // {attempt, error, busy} while the box asks for the GPU password
    const limitFields = { max_detour: limits.detour, max_extra_m: limits.km * 1000 };
    // Cell colours: {id: aurora | viridis | custom, custom: {poor, middle, good}}; blue to orange unless chosen otherwise
    const [scheme, setScheme] = useState({ id: 'custom', custom: DEFAULT_CUSTOM });
    const scale = useMemo(() => makeScale(scheme), [scheme]);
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
    const [panelW, setPanelW] = useState(380);
    const sideOpen = sidebarOpen ?? !narrow;

    const [settingsLoaded, setSettingsLoaded] = useState(false);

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
            }
        } catch { /* Device settings are unavailable. */ }
        setSettingsLoaded(true);
        return () => { phone.removeEventListener('change', apply); window.removeEventListener('resize', resize); };
    }, []);

    useEffect(() => {
        if (!settingsLoaded) return;
        try { localStorage.setItem(WIDTH_KEY, String(sideWidth)); } catch { /* not kept */ }
    }, [sideWidth, settingsLoaded]);

    useEffect(() => {
        if (!settingsLoaded) return;
        try { localStorage.setItem(SCHEME_KEY, JSON.stringify(scheme)); } catch { /* not kept */ }
    }, [scheme, settingsLoaded]);

    useEffect(() => {
        if (!settingsLoaded) return;
        try { localStorage.setItem(MAP_COLOURS_KEY, JSON.stringify(mapColours)); } catch { /* not kept */ }
    }, [mapColours, settingsLoaded]);

    useEffect(() => {
        if (!settingsLoaded) return;
        try { localStorage.setItem(SOURCE_KEY, scoreSource); } catch { /* not kept */ }
    }, [scoreSource, settingsLoaded]);

    useEffect(() => {
        if (!settingsLoaded) return;
        try {
            if (routeColours) localStorage.setItem(ROUTE_COLOURS_KEY, JSON.stringify(routeColours));
            else localStorage.removeItem(ROUTE_COLOURS_KEY);
        } catch { /* not kept */ }
    }, [routeColours, settingsLoaded]);

    useEffect(() => {
        if (!settingsLoaded) return;
        try { localStorage.setItem(LAYERS_KEY, JSON.stringify({ ...layers, labels })); } catch { /* not kept */ }
    }, [layers, labels, settingsLoaded]);

    // The picture the rider chose in the app (Settings, or the account card), for every Avatar
    useEffect(() => {
        const read = new AbortController();
        loadCustomAvatar(user.uid, read.signal).catch(() => { /* their Google photo or initials stay */ });
        return () => read.abort();
    }, [user.uid]);

    // A deployment without live scores (GKE): precomputed only, whatever this browser chose before
    useEffect(() => {
        let alive = true;
        DataService.Config().then(config => {
            if (!alive || config.live_scores !== false) return;
            setLiveScores(false);
            setScoreSource('precomputed');
        }).catch(() => { /* keep both */ });
        return () => { alive = false; };
    }, []);

    useEffect(() => {
        if (!settingsLoaded) return;
        try { localStorage.setItem(LIMITS_KEY, JSON.stringify(limits)); } catch { /* not kept */ }
    }, [limits, settingsLoaded]);

    useEffect(() => {
        if (!settingsLoaded) return;
        try { localStorage.setItem(TRAFFIC_KEY, trafficColours ? 'on' : 'off'); } catch { /* not kept */ }
    }, [trafficColours, settingsLoaded]);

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

    // Drag the sidebar's edge: it follows the pointer 1:1 (no animation while dragging), resists past the ends, and on
    // release either settles at the new width or, dragged most of the way closed, springs into the icon rail.
    function startResize(event) {
        if (narrow || event.button !== 0) return;
        event.preventDefault();
        const handle = event.currentTarget;
        handle.setPointerCapture(event.pointerId);
        const startX = event.clientX;
        const startW = sideOpen ? sideWidth : SIDE_RAIL;
        const app = appRef.current;
        let width = startW;
        setResizing(true);
        const move = e => {
            const raw = startW + e.clientX - startX;
            width = raw > SIDE_MAX ? SIDE_MAX + rubber(raw - SIDE_MAX) : raw < SIDE_RAIL ? SIDE_RAIL - rubber(SIDE_RAIL - raw, 40) : raw;
            app.style.setProperty('--left', `${width}px`);
            app.dataset.side = width < SIDE_COLLAPSE ? 'closed' : 'open';
        };
        const end = () => {
            handle.removeEventListener('pointermove', move);
            const open = width >= SIDE_COLLAPSE;
            app.dataset.side = open ? 'open' : 'closed';      // React only writes the attribute when its value changes
            app.style.removeProperty('--left');
            setResizing(false);
            setSidebarOpen(open);
            if (open) setSideWidth(Math.round(Math.min(SIDE_MAX, Math.max(SIDE_MIN, width))));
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

    function rideSnapshot() {
        const activity = { id: rideId, versionId, count: history.length + messages.length };
        const previous = savedActivity.current;
        const grew = previous?.id !== rideId || previous?.versionId !== versionId || previous?.count !== activity.count;
        const at = grew ? Date.now() : previous.at;
        savedActivity.current = { ...activity, at };
        return { id: rideId, at, version_id: versionId,
            text: history.find(m => m.role === 'user')?.text || asked || messages.find(m => m.role === 'user')?.text || 'Ride',
            points, plan, result, values: result ? collected.current : {}, understood, expand, thinking, progress,
            selected, chosen, locked, messages: messages.filter(m => !m.error), history, asked,
            summary: result ? resultSummary(result) : '',
        };
    }
    // Persist route snapshots; Advisor conversations are written by the API.
    useEffect(() => {
        if (!rideId || !versionId || !plan || phase === 'running' || phase === 'planning' || pending || (asked && !result)) return;
        if (restored.current === rideId) { restored.current = null; return; }
        saveRide(rideSnapshot());
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [rideId, versionId, plan, asked, result, messages, history, selected, chosen, locked, phase, pending]);

    // Locking or choosing a route turns the message box from "describe a ride" into "ask about this route": ripple once
    const talking = !!(locked || chosen);
    const wasTalking = useRef(false);
    useEffect(() => {
        if (talking && !wasTalking.current) setPulse(n => n + 1);
        wasTalking.current = talking;
    }, [talking]);

    // Esc gives up point changes that were not confirmed
    useEffect(() => {
        const key = e => { if (e.key === 'Escape') cancelPoints(); };
        window.addEventListener('keydown', key);
        return () => window.removeEventListener('keydown', key);
    }, [adjusting, draft, points, phase]);      // eslint-disable-line react-hooks/exhaustive-deps

    function nextJob() {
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
        setAdvisorSteps([]);
        collected.current = {};
        setPoints(NO_POINTS); setDraft(NO_POINTS); setPhase('idle'); setPlan(null); setValues({});
        setProgress({ done: 0, total: 0 }); setUnderstood(null); setExpand(null); setResult(null); setAsked(''); setScoring(null);
        setThinking(null); setFailure(''); setMessage(''); setSelected(null); setPin(null); setHover(null);
        setChosen(null); setLocked(false); setMessages([]); setPending(false); setHeat('off'); setScanKey(null);
        setTraffic(null);
        setConvoHidden(false); setPendingAsk(''); setHistory([]); setAdjusting(null); setPointHover(null);
    }

    // Move the current turn (description and result, and any questions) into the history, before a new one starts
    function archiveTurn() {
        stopAdvisor();
        const items = [];
        if (asked) items.push({ id: result ? `${versionId}-question` : uid(), route_version_id: versionId, role: 'user', text: asked });
        if (result) items.push({ id: `${versionId}-result`, route_version_id: versionId, role: 'assistant', text: resultSummary(result) });
        else if (failure) items.push({ id: uid(), role: 'assistant', text: failure, error: true });
        items.push(...messages.filter(m => !m.error));
        if (items.length) setHistory(list => [...list, ...items]);
        setMessages([]);
    }

    function newRide() {
        clearRide();
        setText('');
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
        setPendingAsk(description);
    }

    // The two taps are done and the shortest route is in: plan the ride that was described on the home screen
    useEffect(() => {
        if (phase !== 'ready' || !pendingAsk || asked || !plan) return;
        const description = pendingAsk;
        setPendingAsk('');
        planRoutes(description);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [phase, plan, pendingAsk]);

    // Fork (a ride's menu in the sidebar): a new ride with the same start, destination, routes and scores, saved and
    // opened; the advisor's conversation stays with the original
    async function forkRide(summary) {
        try {
            const ride = await getRide(summary.id);
            const copy = { ...ride, id: newId(), at: Date.now(), messages: [], history: [], summary: ride.result ? resultSummary(ride.result) : '' };
            await persistRide(copy);
            await restore({ ...summary, id: copy.id, points: copy.points });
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
        setProgress(ride.progress || { done: 0, total: 0 });
        collected.current = ride.values || {};
        setRideId(ride.id);
        setPoints(withDefaults(ride.points));
        setDraft(withDefaults(ride.points));
        setPlan(ride.plan || null);
        setValues(collected.current);
        setUnderstood(ride.understood || null);
        setExpand(ride.expand || null);
        setResult(ride.result || null);
        setAsked(ride.result ? (ride.asked ?? ride.text) : '');
        setThinking(ride.thinking || null);
        setMessages(ride.messages || []);
        setHistory(ride.history || []);
        setChosen(ride.chosen || null);
        setLocked(!!ride.locked);
        if (ride.result) {
            const kind = ride.selected || ride.result.recommended;
            setSelected(kind);
            const route = ride.result.routes.find(r => r.kind === kind);
            if (route) setPin({ latlng: middleOf(route), delay: 700 });
            setPhase('done');
            setHeat('hidden');
            setScanKey(`ride-${restoredJob.id}`);
            setFocus({ key: `ride-${restoredJob.id}`, points: toLatLng(ride.result.routes), settle: peeked });
        } else if (ride.plan) {
            setPhase('ready');
            setFocus({ key: `ride-${restoredJob.id}`, points: toLatLng([ride.plan.shortest]), settle: peeked });
        }
        if (narrow) setSidebarOpen(false);
    }

    // A point can be used if it is inside one of the outlines
    const covered = point => regions.some(r => holds(r, point));

    // Typed places are searched in one region: that of a point already set (the others first), else the largest one
    // under the middle of the map, else the first
    function searchRegion(which) {
        const near = placesOf({ ...draft, loop: null }).find(p => p !== getPoint(draft, which))
            || getPoint(draft, which) || mapCentre.current;
        return ((near && areaOf(regions, near)) || regions[0])?.region_id;
    }

    // The Areas menu (MapBar): fly to the whole of an area; and which area the middle of the map is in
    function showArea({ region_id: id, bbox: [w, s, e, n] }) {
        setFocus({ key: `area-${id}-${Date.now()}`, points: [[s, w], [n, e]] });
    }
    const areaHere = () => (mapCentre.current ? areaOf(regions, mapCentre.current)?.region_id ?? null : null);

    // The fields in the order they are filled: start, stops, destination (a round trip has no destination)
    const fieldIds = d => ['origin', ...d.via.map((_, i) => `via${i}`), ...(d.loop ? [] : ['destination'])];

    // The fields (RoutePicker) and map taps only fill a draft; Confirm turns it into the ride's points and plans.
    function setDraftPoint(which, point) {
        if (point && !covered(point)) { setMessage('Choose a spot inside a dashed outline: those are the areas we cover.'); return; }
        setMessage('');
        const next = setPoint(draft, which, point);
        setDraft(next);
        // a typed place may be out of view: show every point (a tapped one is on screen already)
        const shown = placesOf(next);
        if (point?.name && shown.length > 1) {
            setFocus({ key: `points-${point.lat},${point.lng}`, points: shown.map(p => [p.lat, p.lng]) });
        }
        // the next tap fills what is still missing; with everything set, taps do nothing until a field is picked again
        setAdjusting(!point ? which : fieldIds(next).find(id => !getPoint(next, id)) || null);
    }

    // A tap on the map fills the field that is waiting for it
    function pickPoint(latlng) {
        if (phase === 'planning' || phase === 'running') return;
        const which = adjusting || (phase === 'idle' ? fieldIds(draft).find(id => !getPoint(draft, id)) : null);
        if (which) setDraftPoint(which, { lat: latlng.lat, lng: latlng.lng });
    }

    function swapDraft() {
        setMessage('');
        setAdjusting(null);
        setDraft(swapPoints(draft));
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
        setDraft(removeStop(draft, i));
    }

    // Loop: one start and a length (km); null goes back to a route with a destination
    function changeLoop(km) {
        setMessage('');
        setDraft(setLoop(draft, km));
        setAdjusting(draft.origin ? null : 'origin');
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

    // Confirm: plan the shortest route between the two drafted points. A ride that already had routes keeps its earlier
    // turn in the history, and gets new routes once it is described again. The ride stays in the largest region that
    // holds both points; the plan carries its id (region_id) to the later requests of the ride.
    async function confirmPoints() {
        const next = effective(draft);
        if (!isComplete(next)) return;
        const region = areaOf(regions, ...placesOf(next));
        if (!region) { setMessage(next.loop ? 'The start must be inside an outlined area.' : 'Start, stops and destination must be inside the same outlined area.'); return; }
        const before = points, had = phase !== 'idle';
        if (had) archiveTurn();
        const current = nextJob();
        collected.current = {};
        setMessage(''); setAdjusting(null); setPointHover(null);
        setVersionId(null);
        setPoints(next); setDraft(next); setPhase('planning');
        setResult(null); setValues({}); setUnderstood(null); setExpand(null); setAsked(''); setThinking(null); setFailure('');
        setSelected(null); setPin(null); setHover(null); setChosen(null); setLocked(false); setHeat('off'); setScanKey(null); setScoring(null);
        try {
            const planned = await DataService.RoutePlan({
                ...rideFields(next),
                region_id: region.region_id, ...limitFields,
            }, current.abort.signal);
            if (current.id !== job.current.id) return;
            setVersionId(uid());
            setPlan(planned);
            setFocus({ key: `plan-${current.id}`, points: toLatLng([planned.shortest]) });
            setPhase('ready');
            // a waiting description is planned right away instead; live scores are only made when the ride is described,
            // so each live request really asks the GPUs (and nothing is scored twice)
            if (!pendingAsk && scoreSource !== 'live') scoreAhead(next, planned, current);
        } catch (error) {
            if (current.id !== job.current.id) return;
            setPoints(before);                      // the fields keep what was typed, so it can be corrected
            setPhase(had ? 'ready' : 'idle');
            // a 422 says in a sentence why (no road near a point, no loop of that length, nothing connects them)
            setMessage(error.status === 422 ? (error.message || 'No route between those spots.') : 'Could not plan a route. Please try again.');
        }
    }

    // The pointer over the start or the destination shows its "Adjust" button; it stays a moment so the pointer can reach it
    function hoverPoint(which, latlng) {
        clearTimeout(pointTimer.current);
        if (which) setPointHover({ which, latlng });
        else pointTimer.current = setTimeout(() => setPointHover(null), 320);
    }

    // The description of the ride: the cells around the route are scanned and coloured as predictions arrive, then the
    // routes grow in, the recommended one's card pops up, and the heatmap fades away
    async function planRoutes(description) {
        const kept = plan, from = points;
        if (asked || messages.length || failure) archiveTurn();
        const current = nextJob();
        collected.current = {};
        setSelected(null); setPin(null); setHover(null); setChosen(null); setLocked(false); setAdjusting(null); setScoring(null);
        setVersionId(null);
        setAsked(description);
        setText('');
        setFailure('');
        setThinking({ start: Date.now(), end: null });
        setValues({}); setUnderstood(null); setExpand(null); setResult(null);
        setPhase('running');
        setHeat('scan');
        setScanKey(`scan-${current.id}`);
        // The conversation opens on the right: frame the route again so it stays clear of it
        setFocus({ key: `ask-${current.id}`, points: toLatLng([kept.shortest]) });
        setProgress({ done: 0, total: kept.cells.length });
        try {
            await DataService.RouteStream({
                ...rideFields(from),
                text: description, region_id: kept.region_id, score_source: scoreSource, ...limitFields,
            }, (e) => {
                if (current.id !== job.current.id) return;
                if (e.type === 'start') setProgress({ done: 0, total: e.cells_total });
                else if (e.type === 'preference') setUnderstood(e);
                else if (e.type === 'expand') {
                    setExpand(e);
                    setProgress(p => ({ ...p, total: p.total + e.cells_added }));
                } else if (e.type === 'cells') {
                    // Live colours: each event colours every cell scored so far again, or none while too few are back
                    if (e.values.length) {
                        collected.current = { ...collected.current, ...Object.fromEntries(e.values) };
                        setValues(collected.current);
                    }
                    setProgress(p => ({ ...p, done: e.done ?? p.done + e.values.length }));
                } else if (e.type === 'result') {
                    const recommended = e.routes.find(r => r.kind === e.recommended) || e.routes[0];
                    setVersionId(uid());
                    setResult(e);
                    setSelected(recommended.kind);
                    setPin({ latlng: middleOf(recommended), delay: 900 });
                    setFocus({ key: `result-${current.id}`, points: toLatLng(e.routes) });
                    setThinking(t => ({ ...t, end: Date.now() }));
                    setPhase('done');
                    setHeat('settle');
                }
            }, current.abort.signal);
        } catch (error) {
            if (current.id !== job.current.id) return;
            setPhase('ready');
            setHeat('hidden');
            setThinking(t => (t ? { ...t, end: Date.now() } : t));
            setFailure(error.message || 'Something went wrong. Please try again.');
            setText(description);
        }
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
            // The API sent an error, so the turn is over; a stopped or broken connection may leave it running
            if (error.name !== 'AbortError' && !(error instanceof TypeError)) releaseRide(id);
            if (!current()) return;
            setMessages(list => [...list, { id: `advisor-${turnId}-error`, turn_id: turnId, route_version_id: versionId,
                role: 'assistant', error: true, text: error.message || 'Could not connect. Please try again.', question }]);
        } finally {
            if (current()) {
                advisorJob.current = null;
                setAdvisorSteps([]);
                setPending(false);
            }
        }
    }

    function submit(event) {
        event.preventDefault();
        const sent = text.trim();
        if (!sent || phase === 'planning' || phase === 'running' || pending || editing) return;
        setConvoHidden(false);
        // Before the points are set, the words wait for them; with a route but nothing locked or chosen, they describe
        // the ride again for the same points; once a route is locked or chosen, they are questions about it
        if (phase === 'idle' && !isComplete(points)) { setPendingAsk(sent); setText(''); }
        else if (plan && (phase === 'ready' || phase === 'done') && !talking) planRoutes(sent);
        else ask(sent);
    }

    // Effort (live scores): Extra asks for the password in the message box; Medium never does: GPUs warmed here go back
    // at once, any others when the server lets them go (5 minutes without a ride request)
    function chooseEffort(choice) {
        if (choice === 'medium') {
            setSecret(null);
            setEffortPick('medium');
            if (gpu.on) gpu.off();
        } else {
            setEffortPick(null);
            if (!gpu.on) setSecret({ attempt: 0, error: '', busy: false });
        }
    }
    function chooseSource(source) {
        setScoreSource(source);
        if (source === 'precomputed') {
            setSecret(null);
            if (gpu.on) gpu.off();               // precomputed scores need no GPU
        }
    }
    async function sendSecret(password) {
        setSecret(s => ({ ...s, busy: true, error: '' }));
        try {
            await gpu.warm(password);
            setSecret(null);
        } catch (error) {
            setSecret(s => s && { attempt: s.attempt + 1, busy: false, error: error.message || 'That did not work. Please try again.' });
        }
    }
    useEffect(() => { if (!gpu.on) setEffortPick(null); }, [gpu.on]);

    // The status line sits just above everything in the dock (fields, message box, search menu), however tall it is
    const dock = useRef(null);
    useEffect(() => {
        const el = dock.current;
        if (!el || typeof ResizeObserver === 'undefined') return undefined;
        const measure = () => el.parentElement?.style.setProperty('--dock-h', `${el.offsetHeight}px`);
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
        if (locked && kind !== selected) return;
        const route = result?.routes.find(r => r.kind === kind);
        if (!route) return;
        setSelected(kind);
        setShotKind(kind);
        setPin({ latlng: latlng || middleOf(route), delay: 0 });
    }

    // What the map marks: the start, the stops (an empty one keeps its place) and the destination (a round trip has none)
    const mapPoints = useMemo(() => ({ origin: draft.origin, destination: draft.loop ? null : draft.destination, via: draft.via }), [draft]);
    const areas = useMemo(() => regions.flatMap(r => r.rings), [regions]);
    const routes = useMemo(() => result?.routes ?? (plan ? [plan.shortest] : []), [result, plan]);
    const scan = useMemo(() => (scanKey && plan
        ? { key: scanKey, cells: plan.cells, route: plan.shortest.geometry.coordinates.map(([lon, lat]) => [lat, lon]) }
        : null), [scanKey, plan]);
    const hasValues = useMemo(() => Object.keys(values).length > 0, [values]);
    const hasConvo = !!asked || messages.length > 0 || !!failure || !!pendingAsk || history.length > 0;
    const convoOpen = hasConvo && !convoHidden;
    const unconfirmed = !sameRide(draft, points);
    const editing = phase !== 'idle' && unconfirmed;         // routes on screen, and the fields no longer match them

    // Street photos: once a route is clicked, the best places along it that have a photo (the API lists the places that fit
    // the preference best, most have no photo, so all are asked for and the first three with one are shown). Asked once per route.
    const [shotKind, setShotKind] = useState(null);           // the route the rider clicked: its photos are shown
    const [shots, setShots] = useState([]);
    const photoCache = useRef(new Map());
    useEffect(() => { setShotKind(null); }, [result]);
    const shotRoute = !editing && pin && shotKind && shotKind === selected ? result?.routes.find(r => r.kind === shotKind) : null;
    useEffect(() => {
        if (!shotRoute?.spots?.length) { setShots([]); return undefined; }
        const id = routeId(result.region_id, shotRoute);
        const known = photoCache.current.get(id);
        if (known) { setShots(pickShots(shotRoute.spots, known)); return undefined; }
        setShots([]);
        const abort = new AbortController();
        DataService.StreetPhotos(askPlacesOf(shotRoute.spots), abort.signal).then(photos => {
            photoCache.current.set(id, photos);
            setShots(pickShots(shotRoute.spots, photos));
        }, () => {});                                         // no photos (not set up, or Mapillary is down): the route just has none
        return () => abort.abort();
    }, [shotRoute]);  // eslint-disable-line react-hooks/exhaustive-deps
    const planningBusy = phase === 'planning' || phase === 'running';
    // the circle a loop's length reaches, while the length is being chosen (not over the routes once they are planned)
    const reach = useMemo(() => (phase === 'idle' || editing ? reachOf(draft) : null), [draft, phase, editing]);
    const bothDrafted = isComplete(draft);                   // every point the ride needs is set (a loop needs only its start)
    const loopRide = kindOf(points) === 'loop';
    const fieldName = id => (id === 'origin' ? 'start' : id === 'destination' ? 'destination' : `stop ${Number(id.slice(3)) + 1}`);
    const hint = message || persistenceError
        || (adjusting && phase !== 'idle' && !planningBusy ? `Tap the map to set the ${fieldName(adjusting)} · Esc to cancel`
        : editing ? (bothDrafted ? 'Confirm to update the routes · Esc to cancel' : 'Set every point, or press Esc to cancel')
        : phase === 'idle' ? (bothDrafted ? (draft.loop ? (draft.via.some(Boolean) ? 'Check the start and the stops, then Confirm' : 'Check the start and the length, then Confirm') : 'Check the points, then Confirm')
            : `Set the ${fieldName(adjusting || fieldIds(draft).find(id => !getPoint(draft, id)) || 'origin')}: type it or tap the map`)
            : phase === 'planning' ? 'Finding the shortest route…'
                : phase === 'ready' && !asked ? `${loopRide ? 'Loop' : 'Shortest route'} ${(plan.shortest.distance_m / 1000).toFixed(1)} km. Now describe your ride`
                    + (scoring ? ` · reading the satellite images ${scoring.done} of ${scoring.total}` : '') : '');
    const placeholder = pendingAsk ? (bothDrafted ? 'Confirm the points…' : `Now set the ${fieldName(fieldIds(draft).find(id => !getPoint(draft, id)) || 'origin')}…`)
        : phase === 'planning' ? 'Finding the shortest route…'
        : phase === 'running' ? 'Working on your routes…'
            : talking ? `Ask for advice on the ${ROUTE_LABELS[chosen || selected] || 'chosen'} route…`
                : phase === 'ready' && !asked ? 'Describe the ride you want'
                    : phase === 'done' ? 'Describe a different ride for these two points…'
                        : 'Describe the ride you want';
    const canSend = !!text.trim() && phase !== 'planning' && phase !== 'running' && !pending && !editing;
    const legendOn = hasValues && (heat === 'scan' || heat === 'settle' || heat === 'shown');
    // Colours only for the route the traffic was checked on, while that route is still the one on screen
    const trafficShown = useMemo(() => (trafficColours && !editing && traffic && traffic.version_id === versionId
        && traffic.route_kind === (chosen ?? selected) ? traffic : null), [trafficColours, editing, traffic, versionId, chosen, selected]);
    const heatToggle = phase === 'done' && hasValues && (heat === 'hidden' || heat === 'shown');
    // Pixels the panels cover, so the map frames the routes in the open part
    const inset = narrow
        ? { top: phase === 'idle' ? 130 : 250, right: 16, bottom: convoOpen ? window.innerHeight * 0.48 : 40, left: 16 }
        : { top: phase === 'idle' ? 72 : 190, right: 16, bottom: 120, left: (sideOpen ? sideWidth : SIDE_RAIL) + (convoOpen ? PANEL_GAP + panelW : 0) + 16 };

    // The cards over the route lines: the pinned one, and the one under the pointer
    const routeCards = project => !editing && layers.routes && result && result.routes.map(r => {
        if (locked && r.kind !== selected) return null;
        const pinned = r.kind === selected && !!pin;
        const hovered = hover?.kind === r.kind;
        const anchor = pinned ? pin.latlng : hovered ? hover.latlng : null;
        return (
            <RouteInfo key={r.kind} route={r} show={pinned || hovered} point={anchor && project(anchor)} pinned={pinned}
                delay={pinned ? pin.delay : 0} chosen={chosen === r.kind} locked={locked && r.kind === selected}
                onChoose={() => setChosen(c => (c === r.kind ? null : r.kind))} onLock={() => setLocked(l => !l)} />
        );
    });

    return (
        <RouteColours.Provider value={routeLook}>
        <main ref={appRef} className="app" data-view={view} data-side={sidebarOpen === null ? 'auto' : sideOpen ? 'open' : 'closed'} data-convo={convoOpen ? 'open' : 'closed'}
            data-tone={basemap === 'satellite' || theme === 'dark' ? 'dark' : 'light'} data-base={basemap} data-resizing={resizing || undefined} data-adjusting={(adjusting && phase !== 'idle') || undefined} style={{ '--side-w': `${sideWidth}px` }}>
            <div className="map-area" data-hide={[!layers.routes && 'routes', !layers.points && phase !== 'idle' && !adjusting && 'points', !layers.areas && 'areas']
                .filter(Boolean).join(' ') || undefined}>
                <HexMap traffic={trafficShown} scan={scan} values={values} heat={heat} colors={scale.color} onHeatSettled={() => setHeat(h => (h === 'settle' ? 'hidden' : h))}
                    points={mapPoints} reach={reach} me={location.me} onMeCentred={c => { meCentred.current = c; }} shots={shots} onPick={pickPoint} routes={routes} selected={selected ?? 'shortest'} chosen={chosen} locked={locked}
                    onRouteHover={(kind, latlng) => setHover(kind ? { kind, latlng } : null)} onRouteSelect={selectRoute}
                    adjustable={isComplete(points) && (phase === 'ready' || phase === 'done') && !adjusting && !editing} onPointHover={hoverPoint} faded={editing || phase === 'planning'}
                    basemap={basemap} labels={labels} mapColours={mapColours} areas={areas} onCentre={c => { mapCentre.current = c; }}
                    routeColours={routeLook} zoomRef={zoom} focus={focus} inset={inset} overlay={project => (
                        <>
                            {routeCards(project)}
                            {pointHover && !adjusting && (
                                <PointMenu which={pointHover.which} point={project(pointHover.latlng)}
                                    onEnter={() => clearTimeout(pointTimer.current)} onLeave={() => hoverPoint(null)}
                                    onAdjust={() => { setAdjusting(pointHover.which); setPointHover(null); }} />
                            )}
                        </>
                    )} />

                {hint && (
                    <div key={`${phase}-${message || persistenceError ? 'm' : ''}`} className={message || persistenceError ? 'status warn' : 'status'} role="status">
                        {phase === 'planning' && <span className="spinner" />}{hint}
                    </div>
                )}

                <div className="map-controls">
                    <MapBar basemap={basemap} setBasemap={setBasemap} scheme={scheme} setScheme={setScheme} routeColours={routeLook}
                        areas={regions} onArea={showArea} whereNow={areaHere}
                        layers={{ ...layers, labels, traffic: trafficColours }}
                        onLayer={(key, on) => {
                            if (key === 'labels') setLabels(on);
                            else if (key === 'traffic') setTrafficColours(on);
                            else setLayers(current => ({ ...current, [key]: on }));
                        }}
                        heat={{ on: heat === 'shown' || heat === 'scan' || heat === 'settle', available: heatToggle,
                            onChange: on => setHeat(on ? 'shown' : 'hidden') }} />
                    <div className="legend" data-visible={legendOn} aria-hidden={!legendOn}>
                        <i style={{ background: scale.gradient }} />
                        <span>Poor match</span><span>Good match</span>
                    </div>
                </div>

                {trafficShown && <TrafficLegend traffic={trafficShown} />}

                <MapCorner basemap={basemap} labels={labels} mapColours={mapColours} routeColours={routeLook} gradient={scale.gradient}
                    onZoomIn={() => zoom.current?.zoomIn()} onZoomOut={() => zoom.current?.zoomOut()}
                    locate={{ status: location.status, onPress: pressLocate }} />

                {hasConvo && convoHidden && (
                    <button type="button" className="ctl-button convo-tab pop" onClick={() => setConvoHidden(false)} aria-controls="conversation">
                        <Icon name="chat" size={18} />Conversation
                    </button>
                )}

                {/* Bottom up: how to search, the message box, and the two ends of the ride just above it */}
                <div className="dock" ref={dock}>
                    {view === 'map' && (
                        <RoutePicker draft={draft} armed={adjusting} busy={planningBusy} canConfirm={unconfirmed && bothDrafted && !planningBusy}
                            canCancel={editing && !planningBusy} within={covered} regionFor={searchRegion} onArm={which => setAdjusting(which)} onSet={setDraftPoint}
                            onSwap={swapDraft} onConfirm={confirmPoints} onCancel={cancelPoints}
                            onAddStop={addDraftStop} onRemoveStop={removeDraftStop} onLoop={changeLoop} />
                    )}
                    <Composer inputRef={composerInput} pulse={pulse} value={text} onChange={setText} onSubmit={submit} placeholder={placeholder} disabled={false}
                        canSend={canSend} running={busy} glow={glow} failed={!!message}
                        secret={secret && { ...secret, placeholder: `Password to warm up ${gpu.gpus} GPUs · about $8.50 an hour` }}
                        onSecret={sendSecret} onSecretCancel={() => setSecret(null)} />
                    <SearchMenu limits={limits} onLimits={setLimits} source={scoreSource} onSource={chooseSource} gpu={gpu}
                        effort={effort} onEffort={chooseEffort} liveScores={liveScores} />
                </div>
            </div>

            <HomeScreen open={view === 'home'} value={homeText} onChange={setHomeText} onStart={startFromHome} onExplore={() => setView('map')} />

            <ConversationPanel open={convoOpen} history={history} waiting={pendingAsk} asked={asked} phase={phase} plan={plan} understood={understood} progress={progress}
                expand={expand} result={result} selected={selected} chosen={chosen} locked={locked} thinking={thinking} failure={failure}
                messages={messages} pending={pending} advisorSteps={advisorSteps} onSelect={kind => selectRoute(kind)} onRetry={m => ask(m.question, m.id)}
                onRetryRoutes={phase === 'done' && plan ? () => planRoutes(asked) : null} onQuote={quote} onClose={() => setConvoHidden(true)}
                memories={memories} onRemember={turnId => remember(turnId, rideRef.current)} />

            <div className="side-scrim" onClick={() => setSidebarOpen(false)} aria-hidden="true" />
            <div className="side-resizer" role="separator" aria-orientation="vertical" aria-label="Sidebar width" tabIndex={0}
                aria-valuemin={SIDE_RAIL} aria-valuemax={SIDE_MAX} aria-valuenow={sideOpen ? sideWidth : SIDE_RAIL}
                onPointerDown={startResize} onKeyDown={resizeByKey} onDoubleClick={() => { setSidebarOpen(true); setSideWidth(SIDE_DEFAULT); }}
                title="Drag to resize · double-click to reset" />
            <Sidebar open={sideOpen} onToggle={() => setSidebarOpen(!sideOpen)} rides={rides} currentId={rideId}
                onRestore={restore} onPrefetch={prefetchRide} onNewRide={newRide}
                onDeleteRide={async id => { if (id === rideId) { clearRide(); setRideId(newId()); } await deleteRide(id); }}
                basemap={basemap} setBasemap={setBasemap} labels={labels} setLabels={setLabels}
                theme={theme} setTheme={setTheme} scheme={scheme} setScheme={setScheme} gradient={scale.gradient} mapColours={mapColours} setMapColours={setMapColours}
                routeColours={routeColours} setRouteColours={setRouteColours} onForkRide={forkRide}
                onClearRides={async () => { clearRide(); setRideId(newId()); await clearSavedRides(); }} onHome={goHome}
                memories={memories} memoryError={memoryError} onForget={forget} onForgetAll={forgetAll}
                trafficColours={trafficColours} setTrafficColours={setTrafficColours} />
            <button type="button" className="menu-button" onClick={() => setSidebarOpen(true)} aria-label="Open rides" aria-controls="sidebar">
                <Icon name="sidebar" />
            </button>

            {/* The "goo" filter behind the route card's liquid buttons: blur the shapes, then sharpen the alpha again */}
            <svg className="svg-defs" width="0" height="0" aria-hidden="true" focusable="false">
                <defs>
                    <filter id="goo">
                        <feGaussianBlur in="SourceGraphic" stdDeviation="5" result="blur" />
                        <feColorMatrix in="blur" mode="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 18 -7.5" />
                    </filter>
                </defs>
            </svg>
        </main>
        </RouteColours.Provider>
    );
}
