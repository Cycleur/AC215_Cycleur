// The home message box "catching" the scanning light. As each sweep in the home video fades out, light flows from both
// ends of the box to the middle, shifting from blue to pink to yellow, while the box swells and springs back.
// The layers are in Home.jsx and styled in global.css (.catch); only transforms and opacity animate, so it stays smooth.

// Must match SECONDS and SWEEPS in render.html (tools/landscape-video)
export const SCAN = {
    seconds: 81,
    sweeps: 13,
    catchAt: 2.4,       // seconds into each sweep: the far light is fading, so the two overlap
};

// The moments in the loop when the box catches the light
export const CUES = Array.from({ length: SCAN.sweeps }, (_, k) => (k * SCAN.seconds / SCAN.sweeps + SCAN.catchAt) % SCAN.seconds)
    .sort((a, b) => a - b);

// Did the video's clock pass a cue between two readings (also across the loop's end)?
export function passedCue(prev, now) {
    if (now === prev) return false;
    const looped = now < prev;
    return CUES.some(c => (looped ? c > prev || c <= now : c > prev && c <= now));
}

const TRAVEL = 1300;                                  // ms from the ends to the middle
const TOTAL = 1750;                                   // until the last of the light has faded
const FLOW = 'cubic-bezier(0.55, 0.04, 0.82, 0.55)';  // slow off the ends, quicker towards the middle
// Opacity keyframes per layer as [offset of TOTAL, opacity]. The thick light at the ends hands over to the halo and the
// fine line towards the middle, which fade as the light arrives.
const LIT = {
    'halo near': [[0, 0], [0.12, 0.62], [0.48, 0.62], [0.76, 0]],
    'halo far': [[0, 0], [0.16, 0], [0.46, 0.6], [0.8, 0.6], [0.98, 0]],
    'rim thick': [[0, 0], [0.1, 0.8], [0.44, 0.8], [0.72, 0]],
    'rim thin': [[0, 0], [0.2, 0], [0.46, 1], [0.84, 1], [0.97, 0]],
};
// Blue, then pink, then pale yellow; each colour lies over the one before and comes in fully before that one goes
const COLOURS = [
    [[0, 1], [0.5, 1], [0.56, 0], [1, 0]],
    [[0, 0], [0.26, 0], [0.48, 1], [0.86, 1], [0.92, 0], [1, 0]],
    [[0, 0], [0.62, 0], [0.84, 1], [1, 1]],
];
// The box's swell and spring back: damping 0.4, so it settles with a soft bounce
const SPRING = 'linear(0, 0.0597, 0.2115, 0.4147, 0.6332, 0.8383, 1.0099, 1.137, 1.2163, 1.2509, 1.2482, 1.2179, 1.1705, 1.1156, 1.0614, 1.0139, 0.9769, 0.9518, 0.9386, 0.9357, 0.9409, 0.9515, 0.9649, 0.979, 0.9919, 1.0024, 1.01, 1.0146, 1.0163, 1.0157, 1.0135, 1.0103, 1.0068, 1.0033, 1.0004, 0.9981, 0.9967, 0.996, 0.9959, 0.9963, 1)';

const frames = list => list.map(([offset, opacity]) => ({ offset, opacity }));

// Play the catch once on the box wrapper that holds the .catch layers. Returns the animations so they can be cancelled.
export function playCatch(search) {
    const running = [];
    const run = (el, keyframes, options) => running.push(el.animate(keyframes, options));
    for (const layer of search.querySelectorAll('.catch')) {
        const kind = [...layer.classList].filter(c => c !== 'catch').join(' ');
        run(layer, frames(LIT[kind]), { duration: TOTAL, easing: 'ease-in-out' });
        for (const [side, from, to] of [['l', -88, -4], ['r', 88, 4]]) {
            const sweep = layer.querySelector(`.sweep.${side}`);
            run(sweep, [{ transform: `translateX(${from}%)` }, { transform: `translateX(${to}%)` }],
                { duration: TRAVEL, easing: FLOW, fill: 'forwards' });
            [...sweep.children].forEach((b, i) => run(b, frames(COLOURS[i]), { duration: TRAVEL, easing: 'ease-in-out', fill: 'forwards' }));
        }
    }
    // Swell the box and its list with `scale`, which leaves the page's rise-in transform alone. Fullest as the light
    // arrives, then spring back.
    run(search, [
        { scale: '1', easing: 'cubic-bezier(0.37, 0, 0.63, 1)' },
        { scale: '1.016', offset: 0.4, easing: SPRING },
        { scale: '1' },
    ], { duration: 2400, delay: 280 });
    return running;
}
