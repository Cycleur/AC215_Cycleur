// Small line icons in the spirit of SF Symbols: 20 x 20, drawn with the current text colour.
const PATHS = {
    account: <><circle cx="10" cy="6" r="3" /><path d="M3.5 17v-1.5a6.5 6.5 0 0 1 13 0V17" /></>,
    map: <><path d="m2.5 4.5 5-2 5 2 5-2v13l-5 2-5-2-5 2Z" /><path d="M7.5 2.5v13M12.5 4.5v13" /></>,
    sidebar: <><rect x="2.75" y="3.75" width="14.5" height="12.5" rx="3" /><path d="M8 4v12" /></>,
    menu: <path d="M3.5 7.25h13M3.5 12.75h8.5" />,                 // Claude's: two bars, the lower one shorter
    grip: <path d="M4.5 7h11M4.5 10h11M4.5 13h11" />,                // a handle to drag a line by (iOS's reorder control)
    compose: <><path d="M9.5 4.25H6.5a2.75 2.75 0 0 0-2.75 2.75v6.5A2.75 2.75 0 0 0 6.5 16.25H13a2.75 2.75 0 0 0 2.75-2.75v-3" /><path d="m8.75 11.25.4-2.1 6.1-6.1a1.2 1.2 0 0 1 1.7 1.7l-6.1 6.1-2.1.4Z" /></>,
    arrowUp: <path d="M10 15.5v-11M5.25 9 10 4.25 14.75 9" />,
    arrowDown: <path d="M10 4.5v11M5.25 11 10 15.75 14.75 11" />,
    locate: <><circle cx="10" cy="10" r="3.25" /><circle cx="10" cy="10" r="6.5" /><path d="M10 1.75v2.5M10 15.75v2.5M1.75 10h2.5M15.75 10h2.5" /></>,
    hex: <><path d="m10 2.75 6.25 3.6v7.3L10 17.25l-6.25-3.6v-7.3Z" /><path d="m10 7.25 2.4 1.38v2.74L10 12.75l-2.4-1.38V8.63Z" /></>,
    labels: <><path d="M3.75 15.25 7.5 4.75h.5l3.75 10.5" /><path d="M5.1 11.5h5.3" /><path d="M13.25 9.5c.5-.6 1.2-.9 2-.9 1.3 0 2 .8 2 2v4.65" /><path d="M17.25 12.25h-1.9c-1.2 0-2.1.6-2.1 1.55 0 .9.7 1.5 1.7 1.5 1.3 0 2.3-.9 2.3-2.3" /></>,
    lock: <><rect x="4.75" y="8.75" width="10.5" height="8" rx="2.25" /><path d="M7 8.75V6.5a3 3 0 0 1 6 0v2.25" /></>,
    check: <path d="m4.75 10.5 3.5 3.5 7-8" />,
    thumbUp: <><path d="M5.83 8.33v10" /><path d="M12.5 4.9 11.67 8.33h4.86a1.67 1.67 0 0 1 1.6 2.13l-1.94 6.67a1.67 1.67 0 0 1-1.6 1.2H3.33a1.67 1.67 0 0 1-1.66-1.66v-6.67a1.67 1.67 0 0 1 1.66-1.67h2.3a1.67 1.67 0 0 0 1.5-.92L10 1.67a2.6 2.6 0 0 1 2.5 3.23Z" /></>,
    thumbDown: <g transform="rotate(180 10 10)"><path d="M5.83 8.33v10" /><path d="M12.5 4.9 11.67 8.33h4.86a1.67 1.67 0 0 1 1.6 2.13l-1.94 6.67a1.67 1.67 0 0 1-1.6 1.2H3.33a1.67 1.67 0 0 1-1.66-1.66v-6.67a1.67 1.67 0 0 1 1.66-1.67h2.3a1.67 1.67 0 0 0 1.5-.92L10 1.67a2.6 2.6 0 0 1 2.5 3.23Z" /></g>,          // thumbUp turned over
    search: <><circle cx="8.75" cy="8.75" r="5" /><path d="m12.5 12.5 4 4" /></>,
    gear: <><circle cx="10" cy="10" r="2.5" /><path d="M10 2.75v1.6M10 15.65v1.6M17.25 10h-1.6M4.35 10h-1.6M15.13 4.87l-1.13 1.13M6 14l-1.13 1.13M15.13 15.13 14 14M6 6 4.87 4.87" /></>,
    chevron: <path d="m7.5 5 5 5-5 5" />,
    trash: <><path d="M3.5 5.5h13M8 3h4l1 2.5M5 5.5l1 11h8l1-11M8.5 8.5v5M11.5 8.5v5" /></>,
    close: <path d="m5.5 5.5 9 9M14.5 5.5l-9 9" />,
    enter: <><path d="M15.75 4.5v5.25a2.5 2.5 0 0 1-2.5 2.5H4.75" /><path d="m8.25 8.75-3.5 3.5 3.5 3.5" /></>,
    copy: <><rect x="7.25" y="7.25" width="9" height="9" rx="2" /><path d="M12.75 7.25V5.5a1.75 1.75 0 0 0-1.75-1.75H5.5A1.75 1.75 0 0 0 3.75 5.5V11a1.75 1.75 0 0 0 1.75 1.75h1.75" /></>,
    quote: <><path d="M4.25 9.25c0-2.2 1.2-3.75 3-4.5M4.25 9.25v3.5h3.5v-3.5Z" /><path d="M11.25 9.25c0-2.2 1.2-3.75 3-4.5M11.25 9.25v3.5h3.5v-3.5Z" /></>,
    retry: <><path d="M15.25 10a5.25 5.25 0 1 1-1.54-3.71" /><path d="M15.5 3.75v3h-3" /></>,
    chat: <path d="M10 3.75c-3.6 0-6.25 2.3-6.25 5.2 0 1.6.8 3 2.1 3.95l-.5 2.6 2.9-1.45c.55.1 1.15.15 1.75.15 3.6 0 6.25-2.3 6.25-5.25S13.6 3.75 10 3.75Z" />,
    move: <><circle cx="10" cy="10" r="2" /><path d="M10 2.75v3.5M10 13.75v3.5M2.75 10h3.5M13.75 10h3.5" /><circle cx="10" cy="10" r="5.75" /></>,
    wheel: <><circle cx="10" cy="10" r="7" /><circle cx="10" cy="10" r="1.6" /><path d="M10 3v5.4M10 11.6V17M3.94 6.5l4.67 2.7M11.39 10.8l4.67 2.7M3.94 13.5l4.67-2.7M11.39 9.2l4.67-2.7" /></>,
    bike: <><circle cx="5.25" cy="13" r="3" /><circle cx="14.75" cy="13" r="3" /><path d="M5.25 13 8.5 7.5h4.25l2 5.5M8.5 7.5 10.5 13h-5.25M11.25 5.25h2" /></>,
    plus: <path d="M10 4.25v11.5M4.25 10h11.5" />,
    minus: <path d="M4.25 10h11.5" />,
    more: <><circle cx="4.75" cy="10" r="0.6" fill="currentColor" /><circle cx="10" cy="10" r="0.6" fill="currentColor" /><circle cx="15.25" cy="10" r="0.6" fill="currentColor" /></>,
    legend: <><path d="M3.25 5.5h2.5M3.25 10h2.5M3.25 14.5h2.5" strokeWidth="2.4" /><path d="M8.75 5.5h8M8.75 10h8M8.75 14.5h8" /></>,
    palette: <><path d="M10 3.25a6.75 6.75 0 1 0 0 13.5c1 0 1.5-.6 1.5-1.35 0-.9-.75-1.2-.75-2.1 0-.8.65-1.3 1.45-1.3h1.6a3.2 3.2 0 0 0 3.2-3.2C17 5.9 13.9 3.25 10 3.25Z" /><circle cx="6.5" cy="9.25" r="0.9" fill="currentColor" stroke="none" /><circle cx="8.75" cy="6.25" r="0.9" fill="currentColor" stroke="none" /><circle cx="12.5" cy="6.5" r="0.9" fill="currentColor" stroke="none" /></>,
    shield: <><path d="M10 2.75 4.25 5v4.5c0 3.6 2.4 6.3 5.75 7.75 3.35-1.45 5.75-4.15 5.75-7.75V5Z" /><path d="m7.5 10 1.75 1.75L12.75 8.5" /></>,
    sparkle: <path d="M10 3.25c.5 3.1 1.95 4.6 5 5.1-3.05.5-4.5 2-5 5.1-.5-3.1-1.95-4.6-5-5.1 3.05-.5 4.5-2 5-5.1ZM15.25 13.25c.2 1.2.75 1.8 1.95 2-1.2.2-1.75.8-1.95 2-.2-1.2-.75-1.8-1.95-2 1.2-.2 1.75-.8 1.95-2Z" />,
    doc: <><path d="M5.75 2.75h5.5l3.5 3.5v11h-9Z" /><path d="M11 2.75v3.75h3.75M8 10h4.5M8 13h4.5" /></>,
    signOut: <><path d="M8.25 3.75H5.5a1.75 1.75 0 0 0-1.75 1.75v9a1.75 1.75 0 0 0 1.75 1.75h2.75" /><path d="M12.5 6.5 16 10l-3.5 3.5M16 10H8" /></>,
    addPerson: <><circle cx="8.25" cy="6.5" r="2.75" /><path d="M3 16.25v-.75a5.25 5.25 0 0 1 8.4-4.2M14.75 11.5v5M12.25 14h5" /></>,
    fork: <><circle cx="5.75" cy="4.5" r="1.75" /><circle cx="14.25" cy="4.5" r="1.75" /><circle cx="10" cy="15.5" r="1.75" /><path d="M5.75 6.25v1.5c0 1.5 1 2.5 2.5 2.5h3.5c1.5 0 2.5-1 2.5-2.5v-1.5M10 10.25v3.5" /></>,
    chevronUpDown: <path d="m6.75 8 3.25-3.25L13.25 8M6.75 12l3.25 3.25L13.25 12" />,
    chevronDown: <path d="m5.5 7.75 4.5 4.5 4.5-4.5" />,
    sliders: <><path d="M3.75 6h6.5M14.25 6h2M3.75 14h2M9.75 14h6.5" /><circle cx="12.25" cy="6" r="2" /><circle cx="7.75" cy="14" r="2" /></>,
    layers: <><path d="m10 3 7 3.75-7 3.75-7-3.75Z" /><path d="m3 10.25 7 3.75 7-3.75" /><path d="m3 13.75 7 3.75 7-3.75" /></>,
    help: <><circle cx="10" cy="10" r="7.25" /><path d="M7.85 7.9a2.2 2.2 0 0 1 4.3.6c0 1.5-2.15 1.85-2.15 3.1" /><path d="M10 14.25v.1" /></>,
    mail: <><rect x="2.75" y="4.75" width="14.5" height="10.5" rx="2.5" /><path d="m3.75 6.5 6.25 4.75 6.25-4.75" /></>,
    camera: <><path d="M3.25 7.25A1.75 1.75 0 0 1 5 5.5h1.6l1.15-1.75h4.5L13.4 5.5H15a1.75 1.75 0 0 1 1.75 1.75v7A1.75 1.75 0 0 1 15 16H5a1.75 1.75 0 0 1-1.75-1.75Z" /><circle cx="10" cy="10.5" r="2.75" /></>,
    route: <><circle cx="5" cy="15" r="1.75" /><circle cx="15" cy="5" r="1.75" /><path d="M6.75 15h5.5a2.75 2.75 0 0 0 0-5.5h-4.5a2.75 2.75 0 0 1 0-5.5h5.5" /></>,
    city: <><path d="M2.75 17.25h14.5" /><path d="M4.25 17.25V9.25l4.5-2.5v10.5" /><path d="M8.75 17.25V3.75h7v13.5" /><path d="M11.25 7h2M11.25 10h2M11.25 13h2M6.5 11.5v.5M6.5 14.25v.5" /></>,
    pin: <><path d="M10 17.25s5.25-4.6 5.25-9a5.25 5.25 0 0 0-10.5 0c0 4.4 5.25 9 5.25 9Z" /><circle cx="10" cy="8.25" r="1.85" /></>,
    outline: <><path d="M3.5 6.5v-3h3M13.5 3.5h3v3M16.5 13.5v3h-3M6.5 16.5h-3v-3" /><path d="M9 3.5h2M9 16.5h2M3.5 9v2M16.5 9v2" /></>,
    chevronLeft: <path d="m12.5 5-5 5 5 5" />,
    play: <path d="M6.75 4.6v10.8a.6.6 0 0 0 .9.52l8.6-5.4a.6.6 0 0 0 0-1.04l-8.6-5.4a.6.6 0 0 0-.9.52Z" fill="currentColor" />,
    pause: <><rect x="5.5" y="4.25" width="3" height="11.5" rx="0.9" fill="currentColor" stroke="none" /><rect x="11.5" y="4.25" width="3" height="11.5" rx="0.9" fill="currentColor" stroke="none" /></>,
    expand: <path d="M11.75 3.75h4.5v4.5M8.25 16.25h-4.5v-4.5M16.25 3.75 11 9M3.75 16.25 9 11" />,
    shrink: <path d="M15.75 8.75h-4.5v-4.5M4.25 11.25h4.5v4.5M11.25 8.75l5-5M8.75 11.25l-5 5" />,
    external: <><path d="M11.25 3.75h5v5M16.25 3.75 9.5 10.5" /><path d="M14.25 11.75v3a1.5 1.5 0 0 1-1.5 1.5h-7.5a1.5 1.5 0 0 1-1.5-1.5v-7.5a1.5 1.5 0 0 1 1.5-1.5h3" /></>,
    loop: <><path d="M15.5 8.25A5.75 5.75 0 1 0 15.6 12" /><path d="M16 4.5v3.75h-3.75" /></>,
    traffic: <><rect x="6.75" y="2.75" width="6.5" height="14.5" rx="3.25" /><circle cx="10" cy="6.5" r="1" /><circle cx="10" cy="10" r="1" /><circle cx="10" cy="13.5" r="1" /></>,
};

// Loading, everywhere in the app: the bicycle wheel of "New ride", turning (global.css .spinner sets its size and speed;
// it takes the colour of the text around it)
export function Spinner({ className }) {
    return (
        <span className={className ? `spinner ${className}` : 'spinner'} aria-hidden="true">
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" focusable="false">
                {PATHS.wheel}
            </svg>
        </span>
    );
}

export function Icon({ name, size = 20 }) {
    return (
        <svg className="icon" width={size} height={size} viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
            {PATHS[name]}
        </svg>
    );
}
