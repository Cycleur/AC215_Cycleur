// The laptop opening and the phone turning to face us. Both are modelled, and rendered beforehand in the light of the pale
// valley at a few angles only (hero/devices/), the lid and the lower part of the laptop each on its own. Every pose between
// them is drawn here by the graphics card: each point of the body is looked up where it lies in the two nearest pictures, and
// what is found there is mixed. So a pose between two pictures is as exact as the pictures are, the movement has no steps
// however slowly the hand goes, and nothing is unpacked while it runs. What runs on the screens is the page's own clips, laid
// behind the bodies in the same perspective and seen through them where the screens are.
const soft = (t) => t * t * (3 - 2 * t), part = (a, b, x) => Math.min(1, Math.max(0, (x - a) / (b - a))), two = (i) => String(i).padStart(2, "0"), rad = Math.PI / 180;
const canvas_ = (name) => Object.assign(document.createElement("canvas"), { className: name, ariaHidden: "true" });
const sharp = (width, most) => Math.min(devicePixelRatio || 1, 3, most / width);          // pixels to a unit of the page

// The pictures (model/pack3.py): the angle, how wide the whole picture was, and for each part (of the laptop: the lower one, the lid) where its cutting lay in that and how far down it lies in the file
const SHOTS = {
  laptop: [[0, 1400, [137, 776, 204], [136, 776, 0]], [4, 1400, [137, 776, 151], [135, 775, 0]], [8, 1400, [137, 776, 95], [135, 775, 0]], [11, 1400, [137, 776, 54], [134, 774, 0]], [13, 1400, [137, 776, 28], [134, 773, 0]], [15, 1400, [137, 776, 55], [135, 745, 0]], [18, 1400, [137, 776, 97], [135, 703, 0]], [22, 1400, [137, 776, 155], [136, 645, 0]], [27, 1400, [137, 776, 229], [137, 571, 0]], [33, 1400, [136, 776, 319], [140, 481, 0]], [40, 1400, [136, 776, 420], [144, 380, 0]], [48, 1400, [136, 776, 524], [151, 276, 0]], [56, 1400, [135, 776, 609], [160, 191, 0]], [64, 1400, [135, 776, 671], [169, 129, 0]], [72, 1400, [135, 776, 710], [179, 90, 0]], [79, 1400, [135, 776, 726], [187, 74, 0]], [85, 1400, [135, 776, 728], [194, 73, 0]], [90, 2344, [228, 1302, 1200], [336, 133, 0]]],
  phone: [[0, 588, [91, 71, 0]], [4, 588, [86, 70, 0]], [8, 588, [83, 70, 0]], [12, 588, [80, 70, 0]], [16, 588, [78, 69, 0]], [20, 588, [77, 69, 0]], [24, 588, [77, 69, 0]], [28, 588, [78, 69, 0]], [31, 648, [20, 21, 0]]],
}, HIGH = { 1400: 1084, 2344: 1814, 588: 1025, 648: 1304 };          // how high the whole pictures were

// The shapes the pictures are laid on: a slab with round corners and rounded edges, from the measures of the models. rings: how
// far in, and at what height, its outline is drawn, from the bottom to the top. A hair larger than the bodies are, so that
// their edges are the ones in the pictures.
const HAIR = 0.0018;
const outline = (w, d, r, far = r, n = 7) => [[w / 2 - r, r, -90, r], [w / 2 - far, d - far, 0, far], [-w / 2 + far, d - far, 90, far], [-w / 2 + r, r, 180, r]].flatMap(([x, y, from, q]) => Array.from({ length: n + 1 }, (_, i) => { const a = (from + (90 * i) / n) * rad; return [x + q * Math.cos(a), y + q * Math.sin(a)]; }));
const face = (points, up) => { const [x, y, z] = [0, 1, 2].map((k) => points.reduce((sum, p) => sum + p[k], 0) / points.length); return points.flatMap((p, i) => [[x, y, z], p, points[(i + 1) % points.length]].flatMap((q) => [...q, 0, 0, up])); };
function slab(w, d, r, far, shift, rings) {
  const drawn = rings.map(([inset, z], i) => outline(w + 2 * (HAIR - inset), d + 2 * (HAIR - inset), Math.max(0.0005, r + HAIR - inset), Math.max(0.0005, far + HAIR - inset)).map(([x, y]) => [x, y - HAIR + inset + shift, z + (i === 0 ? -HAIR : i === rings.length - 1 ? HAIR : 0)])), out = [...face(drawn[0], -1), ...face(drawn.at(-1), 1)];
  for (let k = 1; k < drawn.length; k++) drawn[0].forEach((_, i) => {
    const j = (i + 1) % drawn[0].length, a = drawn[k - 1][i], b = drawn[k - 1][j], c = drawn[k][j], e = drawn[k][i], u = [0, 1, 2].map((m) => b[m] - a[m]), v = [0, 1, 2].map((m) => e[m] - a[m]), n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]], long = Math.hypot(...n) || 1;
    [a, b, c, a, c, e].forEach((p) => out.push(...p, ...n.map((m) => m / long)));
  });
  return out;
}
const curve = (b, z, up) => [0, 22, 45, 68, 90].map((a) => [b * (1 - Math.cos(a * rad)), z - up * b * (1 - Math.sin(a * rad))]);          // a rounded edge that ends at the height z

const LENS = { laptop: 5.228, phone: 8 };          // how far away the lens stands, in widths of the device
// Where a point of the laptop is seen when its plane is tipped up by this angle round the hinge, with the lens level with the hinge: across, up, and how far away it is
const tipped = (angle) => { const c = Math.cos(angle * rad), s = Math.sin(angle * rad), P = LENS.laptop; return { x: [P, 0, 0, 0], y: [0, -P * s, P * c, 0], w: [0, c, s, P], eye: [0, -P * c, -P * s] }; };
const turned = (t) => { const a = -36 * (1 - t) * rad, b = 6 * (1 - t) * rad, P = LENS.phone, [ca, sa, cb, sb] = [Math.cos(a), Math.sin(a), Math.cos(b), Math.sin(b)]; return { x: [P * ca * cb, P * sb, P * sa * cb, 0], y: [-P * ca * sb, P * cb, -P * sa * sb, 0], w: [sa, 0, -ca, P], eye: [-P * sa, 0, P * ca] }; };
const above = (t) => 13 * (1 - soft(part(0.18, 1, t)));          // from how far above we look at the laptop, in degrees

const VERTEX = `#version 300 es
in vec3 p, n; uniform vec4 now[3], a[3], b[3]; uniform vec3 eye, eyeA, eyeB; uniform float f; out vec3 inA, inB; out float useB;
vec3 seen(vec4 m[3], vec4 q) { return vec3(dot(m[0], q), dot(m[1], q), dot(m[2], q)); }
void main() {
  vec4 q = vec4(p, 1.); vec3 s = seen(now, q); inA = seen(a, q); inB = seen(b, q);
  gl_Position = dot(n, eye - p) > 0. ? vec4(2. * s.x - s.z, s.z - 2. * s.y, 0., s.z) : vec4(2., 2., 2., 1.);          // only what faces us
  float ga = (1. - f) * smoothstep(-.01, .06, dot(n, normalize(eyeA - p))) + 1e-5 * (1. - f), gb = f * smoothstep(-.01, .06, dot(n, normalize(eyeB - p))) + 1e-5 * f; useB = gb / max(ga + gb, 1e-7);          // a picture that does not show this side has no say
}`;
const FRAGMENT = `#version 300 es
precision highp float; uniform sampler2D A, B; uniform bool cut; in vec3 inA, inB; in float useB; out vec4 o;
void main() { o = cut ? vec4(1.) : mix(texture(A, inA.xy / inA.z, -.5), texture(B, inB.xy / inB.z, -.5), useB); }`;

// The clip of a device is drawn at the size it is seen at, except in Safari. Chrome lays a video at a slant by picking single
// pixels out of it, and does so at half the size where it has round corners: the writing in it turns ragged. And it slows a
// page with two videos in sight down to their 30 pictures a second, and with it all that moves. Safari does neither, but
// drawing a video there costs so much that the page falls behind; it plays its videos itself.
function film(video, corners) {
  const canvas = canvas_("film"), pen = canvas.getContext("2d"); let last = -1;
  const draw = () => {
    if (video.readyState < 2 || !video.offsetWidth) return false;
    const k = sharp(video.offsetWidth, video.videoWidth), w = Math.round(video.offsetWidth * k), h = Math.round(video.offsetHeight * k), other = canvas.width !== w || canvas.height !== h;
    if (!other && last === video.currentTime) return true;
    if (other) {
      const [top, foot] = corners.map((of) => of * w); canvas.width = w; canvas.height = h;
      pen.beginPath(); pen.moveTo(top, 0); pen.arcTo(w, 0, w, h, top); pen.arcTo(w, h, 0, h, foot); pen.arcTo(0, h, 0, 0, foot); pen.arcTo(0, 0, w, 0, top); pen.clip(); pen.imageSmoothingQuality = "high";
    }
    last = video.currentTime; const near = Math.max(w / video.videoWidth, h / video.videoHeight), a = video.videoWidth * near, b = video.videoHeight * near;
    pen.drawImage(video, (w - a) / 2, (h - b) / 2, a, b); return true;
  };
  const show = () => { const on = draw(); canvas.style.visibility = on ? "inherit" : "hidden"; video.style.opacity = on ? 0 : ""; };
  const next = () => (video.requestVideoFrameCallback ? video.requestVideoFrameCallback(each) : requestAnimationFrame(each)), each = () => { show(); next(); };
  video.after(canvas); show(); next(); new ResizeObserver(show).observe(video);
}

// One body: parts are drawn one after another, each [its shape, where it is seen in the pose t, which cutting it is in, what is cut out of all before it, whether it is drawn in the pose t];
// size: how much the canvas takes in, in widths of the device; hub: how far the middle of a picture lies above the point all is measured from
function body(box, name, last, size, end, hub, parts) {
  const still = box.querySelector(".model"), canvas = canvas_("moving"), gl = canvas.getContext("webgl2", { antialias: true, premultipliedAlpha: true }); if (!gl) throw new Error("no graphics card for the devices");
  const program = gl.createProgram(); for (const [kind, text] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) { const s = gl.createShader(kind); gl.shaderSource(s, text); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); gl.attachShader(program, s); }
  gl.linkProgram(program); if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program)); gl.useProgram(program);
  const at = Object.fromEntries(["now", "a", "b", "eye", "eyeA", "eyeB", "f", "cut", "A", "B"].map((u) => [u, gl.getUniformLocation(program, u)])); gl.uniform1i(at.A, 0); gl.uniform1i(at.B, 1); gl.enable(gl.BLEND);
  const shape = (points) => { const vao = gl.createVertexArray(); gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(points), gl.STATIC_DRAW); ["p", "n"].forEach((v, i) => { const l = gl.getAttribLocation(program, v); gl.enableVertexAttribArray(l); gl.vertexAttribPointer(l, 3, gl.FLOAT, false, 24, 12 * i); }); return { vao, count: points.length / 6 }; };
  const drawn = parts.map(([points, seen, cut = 0, hole, there = () => true]) => ({ ...shape(points), seen, cut, hole: hole && shape(hole), there })), fine = gl.getExtension("EXT_texture_filter_anisotropic");
  const shots = SHOTS[name].map(([i, wide, ...cuts]) => { const k = wide / (wide === SHOTS[name][0][1] ? size : end)[0]; return { i, t: i / last, k, x: wide / 2, y: HIGH[wide] / 2 + hub * k, cuts }; });
  let now = 1, shown = -1, moved = 0;
  const load = async (shot) => {
    const image = new Image(); image.src = new URL(`devices/${name}-${two(shot.i)}.webp${new URL(import.meta.url).search}`, import.meta.url); await image.decode();
    const map = gl.createTexture(); gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, map); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image); gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE); if (fine) gl.texParameterf(gl.TEXTURE_2D, fine.TEXTURE_MAX_ANISOTROPY_EXT, 4);
    shot.w = image.naturalWidth; shot.h = image.naturalHeight; shot.map = map; shown = -1; draw();
  };
  // From where a point is seen to where that is in a picture, or on the canvas: k pixels to a width of the device, the hub at x, y
  const rows = (m, k, x, y, w, h) => Float32Array.from([...m.x.map((v, i) => (v * k + x * m.w[i]) / w), ...m.y.map((v, i) => (y * m.w[i] - v * k) / h), ...m.w]);
  const draw = () => {
    if (now === shown || !canvas.width || gl.isContextLost()) return; const there = shots.filter((s) => s.map); if (!there.length) return; shown = now;
    const after = there.find((s) => s.t >= now - 1e-6) ?? there.at(-1), before = there.findLast((s) => s.t <= after.t && s !== after && s.t <= now) ?? after, f = before === after ? 1 : (now - before.t) / (after.t - before.t);
    gl.viewport(0, 0, canvas.width, canvas.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); [before, after].forEach((s, i) => { gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, s.map); }); gl.uniform1f(at.f, f);
    const k = canvas.width / size[0];
    drawn.forEach(({ vao, count, seen, cut, hole, there }) => {
      if (!there(now)) return; const m = seen(now); gl.uniform4fv(at.now, rows(m, k, canvas.width / 2, canvas.height / 2 + hub * k, canvas.width, canvas.height)); gl.uniform3fv(at.eye, m.eye);
      if (hole) { gl.uniform1i(at.cut, 1); gl.blendFunc(gl.ZERO, gl.ONE_MINUS_SRC_ALPHA); gl.bindVertexArray(hole.vao); gl.drawArrays(gl.TRIANGLES, 0, hole.count); gl.uniform1i(at.cut, 0); }
      for (const [s, to, eye] of [[before, at.a, at.eyeA], [after, at.b, at.eyeB]]) { const q = seen(s.t), [x, y, down] = s.cuts[cut]; gl.uniform4fv(to, rows(q, s.k, s.x - x, s.y - y + down, s.w, s.h)); gl.uniform3fv(eye, q.eye); }
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA); gl.bindVertexArray(vao); gl.drawArrays(gl.TRIANGLES, 0, count);
    });
  };
  const fit = () => { const w = Math.round(box.offsetWidth * size[0] * sharp(box.offsetWidth, shots.at(-1).k)); if (w && canvas.width !== w) { canvas.width = w; canvas.height = Math.round((w * size[1]) / size[0]); shown = -1; draw(); } };
  const start = async () => {
    const [first, half] = [shots[0], shots[shots.length >> 1]]; for (const s of [shots.at(-1), first, half]) await load(s);
    box.append(canvas); fit(); still.style.visibility = "hidden"; new ResizeObserver(fit).observe(box); canvas.addEventListener("webglcontextlost", () => { canvas.style.display = "none"; still.style.visibility = ""; });
    // the others one by one, from coarse to fine, and none while something moves: unpacking a picture would hold it up
    (async () => { for (const every of [4, 2, 1]) for (const s of shots.filter((s, i) => i % every === 0 && !s.map)) { do await new Promise((f) => setTimeout(f, 50)); while (performance.now() - moved < 160); await load(s).catch(() => {}); } })();
  };
  return { start, pose: (t) => { if (t !== now) moved = performance.now(); now = t; draw(); } };
}

export async function devices(laptop, handset) {
  const screen = laptop.querySelector(".screen"), glass = handset.querySelector(".body"), piece = (name) => Object.assign(document.createElement("i"), { className: name }), dusk = piece("dusk"), floor = piece("floor"), ground = laptop.querySelector(".ground");
  const DEEP = 0.6274, lid = slab(0.88, DEEP, 0.027, 0.006, -DEEP, [[0.0009, 0.0011], [0, 0.002], ...curve(0.0046, 0.0103, 1)]), low = slab(0.88, DEEP, 0.03, 0.03, -DEEP, [...curve(0.0095, -0.0176, -1).reverse(), [0, -0.0016], [0.0016, 0]]), hole = face(outline(0.859, 0.6064, 0.0165, 0.0065).map(([x, y]) => [x, y - DEEP + 0.0105, 0.00015]), -1), bar = slab(0.73, 0.0144, 0.002, 0.002, -0.005, [[0, 0], [0, 0.0055], [0.002, 0.0084]]);          // the bar of the hinge: behind the lid at first, in front of its foot once it is up
  const flat = (t) => tipped(-above(t)), up = (t) => 90 * t - above(t) > 36, tall = 2.093, phone = slab(1, tall, 0.164, 0.164, -tall / 2, [...curve(0.022, -0.108, -1).reverse(), ...curve(0.022, 0, 1)]);
  const open = body(laptop, "laptop", 90, [1.24, 0.96], [1.24, 0.96], 0.22, [[low, flat], [bar, flat, 0, null, (t) => !up(t)], [lid, (t) => tipped(90 * t - above(t)), 1, hole], [bar, flat, 0, null, up]]), turn = body(handset, "phone", 31, [1.40, 2.44], [1.08, 2.173], 0, [[phone, turned]]);
  await Promise.all([open.start(), turn.start()]); screen.append(dusk); ground.before(floor);          // floor: what it throws on the ground under the keys, while they are seen from above; ground: under the whole of it at the end
  if (!/Apple/.test(navigator.vendor)) { film(screen.querySelector("video"), [0.0175, 0.0058]); film(glass.querySelector("video"), [0.1395, 0.1395]); }
  const pose = (t, r) => {
    const up = 90 * t, high = above(t), late = soft(part(0.5, 1, t)); open.pose(t); turn.pose(r);
    screen.style.transform = t === 1 ? "none" : `perspective(${(LENS.laptop * laptop.offsetWidth).toFixed(1)}px) rotateX(${(up - 90 - high).toFixed(3)}deg)`; screen.style.visibility = up > 14 ? "visible" : "hidden"; dusk.style.opacity = (0.88 * (1 - soft(part(14, 62, up)))).toFixed(3);
    ground.style.opacity = late.toFixed(3); floor.style.opacity = (1 - late).toFixed(3); floor.style.transform = `translateY(${(0.713 * Math.sin(high * rad) * laptop.offsetWidth).toFixed(1)}px)`;
    glass.style.transform = r === 1 ? "none" : `perspective(${(LENS.phone * handset.offsetWidth).toFixed(1)}px) rotateZ(${(6 * (1 - r)).toFixed(3)}deg) rotateY(${(-36 * (1 - r)).toFixed(3)}deg)`;
  };
  return { pose };
}
