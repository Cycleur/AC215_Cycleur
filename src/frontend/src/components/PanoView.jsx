'use client';
// A Mapillary 360-degree panorama to turn around in: drag to look around (let go, it coasts and slows), pinch or the wheel to
// come closer. Drawn with WebGL: every pixel of the view looks up the point of the equirectangular picture its ray points at
// (lib/pano.mjs does the same arithmetic, tested). The picture is loaded with CORS, as WebGL needs; where that cannot work
// (no WebGL, the picture refused, the context lost) onFail() is called and the street viewer shows the picture flat.
// facing: a ref to the way to face when a new picture opens (degrees from north; null: along its middle), so a walk keeps
// looking the same way. onTurn(heading, byRider): the way the view faces now, at most about ten times a second while it moves.
import { useEffect, useRef } from 'react';
import { reducedMotion } from './spring';
import { FOV_START, clampPitch, coast, dragged, headingOf, signed, yawFor, zoomed } from '@/lib/pano.mjs';

const VERTEX = 'attribute vec2 p; void main() { gl_Position = vec4(p, 0.0, 1.0); }';
const FRAGMENT = `precision highp float;
uniform sampler2D picture;
uniform vec2 size;
uniform float yaw, pitch, tanHalf;
void main() {
    vec2 p = gl_FragCoord.xy / size * 2.0 - 1.0;
    vec3 d = normalize(vec3(p.x * tanHalf * size.x / size.y, p.y * tanHalf, 1.0));
    float cp = cos(pitch), sp = sin(pitch);
    d = vec3(d.x, d.y * cp + d.z * sp, d.z * cp - d.y * sp);
    float cy = cos(yaw), sy = sin(yaw);
    d = vec3(d.x * cy + d.z * sy, d.y, d.z * cy - d.x * sy);
    vec2 uv = vec2(0.5 + atan(d.x, d.z) / 6.2831853, 0.5 - asin(clamp(d.y, -1.0, 1.0)) / 3.1415927);
    gl_FragColor = texture2D(picture, uv);
}`;
const REPORT_MS = 100;
const RAD = Math.PI / 180;

function setup(canvas) {
    const options = { alpha: false, antialias: false, depth: false, stencil: false };
    const gl = canvas.getContext('webgl2', options) || canvas.getContext('webgl', options);
    if (!gl) return null;
    const shader = (type, source) => {
        const s = gl.createShader(type);
        gl.shaderSource(s, source);
        gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || 'shader');
        return s;
    };
    const program = gl.createProgram();
    gl.attachShader(program, shader(gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, shader(gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) || 'program');
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);    // one triangle over the view
    const at = gl.getAttribLocation(program, 'p');
    gl.enableVertexAttribArray(at);
    gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    const u = name => gl.getUniformLocation(program, name);
    const webgl2 = typeof WebGL2RenderingContext !== 'undefined' && gl instanceof WebGL2RenderingContext;
    return { gl, webgl2, size: u('size'), yaw: u('yaw'), pitch: u('pitch'), tanHalf: u('tanHalf') };
}

// The picture into the texture. It wraps across, so the place where its two ends meet (behind) shows no seam; WebGL 1 can
// only wrap pictures whose sides are powers of two (Mapillary's 2048 x 1024 are).
function upload(g, image) {
    const { gl } = g;
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, image);      // throws for a picture CORS refused
    const pot = n => n > 0 && (n & (n - 1)) === 0;
    const wraps = g.webgl2 || (pot(image.naturalWidth) && pot(image.naturalHeight));
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, wraps ? gl.REPEAT : gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
}

export default function PanoView({ src, compass, facing, label, onTurn, onLoad, onFail }) {
    const canvas = useRef(null);
    const engine = useRef(null);                     // {draw, turn, ...}: made once the canvas is there
    const latest = useRef({});
    latest.current = { compass, facing, onTurn, onLoad, onFail };

    // WebGL, the gestures and the drawing, made once
    useEffect(() => {
        const c = canvas.current;
        let g = null;
        try { g = setup(c); } catch { g = null; }
        if (!g) { latest.current.onFail?.(); return undefined; }
        const view = { yaw: 0, pitch: 0, fov: FOV_START, ready: false, compass: null };
        let frame = 0, coasting = 0, reported = 0;
        const pointers = new Map();
        let pinch = null, samples = [];

        const render = () => {
            frame = 0;
            if (!g || !view.ready) return;
            const dpr = Math.min(2, window.devicePixelRatio || 1);
            const w = Math.max(1, Math.round(c.clientWidth * dpr)), h = Math.max(1, Math.round(c.clientHeight * dpr));
            if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
            const { gl } = g;
            gl.viewport(0, 0, w, h);
            gl.uniform2f(g.size, w, h);
            gl.uniform1f(g.yaw, view.yaw * RAD);
            gl.uniform1f(g.pitch, view.pitch * RAD);
            gl.uniform1f(g.tanHalf, Math.tan((view.fov * RAD) / 2));
            gl.drawArrays(gl.TRIANGLES, 0, 3);
        };
        const draw = () => { if (!frame) frame = requestAnimationFrame(render); };
        const report = (byRider, now = performance.now()) => {
            if (!view.ready || (now - reported < REPORT_MS && byRider !== 'end')) return;
            reported = now;
            latest.current.onTurn?.(headingOf(view.compass, view.yaw), !!byRider);
        };
        const stopCoasting = () => { cancelAnimationFrame(coasting); coasting = 0; };

        // A new picture: keep facing the way the last one faced
        const show = (image, compassOf) => {
            upload(g, image);
            view.compass = compassOf;
            view.yaw = yawFor(latest.current.facing?.current ?? null, compassOf);
            view.ready = true;
            stopCoasting();
            render();
            report(false, Infinity);
        };

        const down = e => {
            if (e.pointerType === 'mouse' && e.button !== 0) return;
            try { c.setPointerCapture(e.pointerId); } catch { /* a pointer that is already gone */ }
            pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
            stopCoasting();
            if (pointers.size === 2) {
                const [a, b] = [...pointers.values()];
                pinch = { dist: Math.hypot(a.x - b.x, a.y - b.y) || 1, fov: view.fov };
            } else {
                samples = [{ t: e.timeStamp, x: e.clientX, y: e.clientY }];
            }
        };
        const move = e => {
            const last = pointers.get(e.pointerId);
            if (!last || !view.ready) return;
            pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
            if (pointers.size >= 2 && pinch) {
                const [a, b] = [...pointers.values()];
                view.fov = zoomed(pinch.fov, pinch.dist / (Math.hypot(a.x - b.x, a.y - b.y) || 1));
                draw();
                return;
            }
            Object.assign(view, dragged(view, e.clientX - last.x, e.clientY - last.y, view.fov, c.clientHeight));
            samples.push({ t: e.timeStamp, x: e.clientX, y: e.clientY });
            while (samples.length > 2 && e.timeStamp - samples[0].t > 100) samples.shift();
            draw();
            report(true, e.timeStamp);
        };
        const up = e => {
            if (!pointers.delete(e.pointerId)) return;
            if (pointers.size) { samples = []; return; }        // one finger of a pinch lifted: no coasting
            const wasPinch = !!pinch;
            pinch = null;
            const first = samples[0], last = samples[samples.length - 1];
            samples = [];
            const dt = last && first ? last.t - first.t : 0;
            if (wasPinch || !dt || e.timeStamp - last.t > 60 || reducedMotion()) { report('end'); return; }
            // Coast on at the speed of the finger (degrees per ms), across and up and down apart, slowing as a page does
            const k = view.fov / Math.max(1, c.clientHeight);
            let vYaw = (-(last.x - first.x) / dt) * k, vPitch = ((last.y - first.y) / dt) * k;
            let then = performance.now();
            const step = now => {
                const elapsed = Math.min(64, now - then);
                then = now;
                vYaw = coast(vYaw, elapsed);
                vPitch = coast(vPitch, elapsed);
                if (!vYaw && !vPitch) { coasting = 0; report('end'); return; }
                view.yaw = signed(view.yaw + vYaw * elapsed);
                view.pitch = clampPitch(view.pitch + vPitch * elapsed);
                render();
                report(true, now);
                coasting = requestAnimationFrame(step);
            };
            coasting = requestAnimationFrame(step);
        };
        const wheel = e => {
            if (!view.ready) return;
            e.preventDefault();
            view.fov = zoomed(view.fov, Math.exp(e.deltaY * 0.0015));
            draw();
        };
        const lost = e => { e.preventDefault(); g = null; latest.current.onFail?.(); };

        c.addEventListener('pointerdown', down);
        c.addEventListener('pointermove', move);
        c.addEventListener('pointerup', up);
        c.addEventListener('pointercancel', up);
        c.addEventListener('wheel', wheel, { passive: false });
        c.addEventListener('webglcontextlost', lost);
        const observer = new ResizeObserver(draw);
        observer.observe(c);
        engine.current = { show, isLive: () => !!g };
        return () => {
            engine.current = null;
            cancelAnimationFrame(frame);
            stopCoasting();
            observer.disconnect();
            c.removeEventListener('pointerdown', down);
            c.removeEventListener('pointermove', move);
            c.removeEventListener('pointerup', up);
            c.removeEventListener('pointercancel', up);
            c.removeEventListener('wheel', wheel);
            c.removeEventListener('webglcontextlost', lost);
        };
    }, []);

    // The picture: loaded with CORS (WebGL may only use pictures the server allows), then shown in place of the last one
    useEffect(() => {
        if (!src) return undefined;
        let gone = false;
        const image = new Image();
        image.crossOrigin = 'anonymous';
        image.decoding = 'async';
        image.onload = () => {
            const e = engine.current;
            if (gone || !e?.isLive()) return;
            try { e.show(image, latest.current.compass ?? null); } catch { latest.current.onFail?.(); return; }
            latest.current.onLoad?.(src);
        };
        image.onerror = () => { if (!gone) latest.current.onFail?.(); };
        image.src = src;
        return () => { gone = true; image.onload = null; image.onerror = null; };
    }, [src]);

    return <canvas ref={canvas} className="sv-pano" role="img" aria-label={label} />;
}
