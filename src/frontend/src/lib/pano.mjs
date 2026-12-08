// The arithmetic of the 360-degree viewer (components/PanoView.jsx), apart from WebGL so it can be tested.
// A Mapillary panorama is an equirectangular picture: across, the whole way round (its middle faces `compass`, degrees from
// north); down, from straight up to straight down. The view is turned by yaw (degrees right of the middle) and pitch
// (degrees up), and shows `fov` degrees from top to bottom.

export const FOV_START = 62, FOV_MIN = 30, FOV_MAX = 95;
export const PITCH_MAX = 82;
// Let go while turning, the view coasts and slows as a scrolled page does (Apple's deceleration rate, per millisecond)
export const DECELERATION = 0.995;
export const COAST_STOP = 0.004;        // degrees per millisecond: slower than this, it stops
export const COAST_MAX = 0.8;           // degrees per millisecond: a flick never spins the view round more than about half a turn

/** Degrees in 0..360. */
export const wrap = deg => ((deg % 360) + 360) % 360;
/** Degrees in -180..180, the short way round. */
export const signed = deg => wrap(deg + 180) - 180;
export const clampPitch = pitch => Math.max(-PITCH_MAX, Math.min(PITCH_MAX, pitch));
export const clampFov = fov => Math.max(FOV_MIN, Math.min(FOV_MAX, fov));

/** The way the view faces, degrees from north. */
export const headingOf = (compass, yaw) => wrap((compass ?? 0) + yaw);
/** The turn that faces `heading` in a panorama whose middle faces `compass` (0 without a heading to keep). */
export const yawFor = (heading, compass) => (heading === null || heading === undefined ? 0 : signed(heading - (compass ?? 0)));

/** Degrees turned per pixel dragged, in a view `height` px tall showing `fov` degrees top to bottom: the picture follows the
 * finger (drag right: the view turns left; drag down: it looks up). */
export const degreesPerPixel = (fov, height) => fov / Math.max(1, height);
export function dragged({ yaw, pitch }, dx, dy, fov, height) {
    const k = degreesPerPixel(fov, height);
    return { yaw: signed(yaw - dx * k), pitch: clampPitch(pitch + dy * k) };
}

/** A pinch or the wheel: the field of view scaled (smaller is closer). */
export const zoomed = (fov, factor) => clampFov(fov * factor);

/** Where in the picture (0..1 across from the left, 0..1 down from the top) a view ray points: what the shader does. */
export function texCoord(yawDeg, pitchDeg) {
    return [wrap(180 + yawDeg) / 360, 0.5 - clampPitch(pitchDeg) / 180];
}

/** One step of coasting: the velocity (degrees per ms) after `dt` ms, or 0 once it is too slow to see. */
export function coast(velocity, dt) {
    const v = Math.max(-COAST_MAX, Math.min(COAST_MAX, velocity)) * DECELERATION ** dt;
    return Math.abs(v) < COAST_STOP ? 0 : v;
}
