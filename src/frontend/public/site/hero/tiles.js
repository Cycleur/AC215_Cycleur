// The hero's photo as a mosaic. Every hexagon lies on the relief of the photo, the comb runs on over the ridges, and each
// piece has one colour of its own: what the photo has there. As the page moves down, a front of light goes over the whole
// valley, turns the pieces over one by one, and leaves them in the pale greys of the app's opening page. There a softer light
// comes by every few seconds, warm only at its front, then pink, violet and a long pale blue. It is nothing laid over the
// pieces: each of them takes its shade from it at its own moment and keeps it for a while, close to the shades beside it.
// How far the front has come depends only on the scroll; the slow breath and the light that comes by run by the clock. The
// cells were laid and coloured beforehand (tiles.bin); here nothing is measured but the words' place.
const LOOK = { seam: 0.030, seamReal: 0.42, breath: 0.17, ribbon: 0.92, lead: 0.80, band: 1.0, ray: 0.92, warmth: 1.30, coolness: 1.85, scatter: 0.36, head: 0.075, tail: 0.17, warm: 0.15, cool: 0.165, beat: 0.045, asks: 2, tone: 0.03, quiet: 0.82 };
const SIZE = [2880, 1620], EVERY = 9, LASTS = 6.8, MOST = 2880;

const HEAD = `#version 300 es
precision highp float; precision highp int; uniform float front, time, pixel, tall, settled, lean, ${Object.keys(LOOK).map((k) => k + "_").join(", ")}; uniform vec2 beam; uniform vec4 fit, words;
const vec2 SIZE = vec2(2880., 1620.); const float TAU = 6.2831853; const vec3 LUMA = vec3(.2627, .678, .0593);
// The light, from its front (1) to its tail (0): orange, a cream gold heart, pink, lilac, icy blue, as on the app's opening page
vec3 hue(float k) {
  const vec3 ICE = vec3(.80, .93, .99), BLUE = vec3(.78, .84, 1.), LILAC = vec3(.90, .82, .99), PINK = vec3(1., .82, .87), PEACH = vec3(1., .86, .76), GOLD = vec3(1., .92, .71), ORANGE = vec3(1., .80, .60);
  k = clamp(k, 0., 1.) * 6.; return k < 1. ? mix(ICE, BLUE, k) : k < 2. ? mix(BLUE, LILAC, k - 1.) : k < 3. ? mix(LILAC, PINK, k - 2.) : k < 4. ? mix(PINK, PEACH, k - 3.) : k < 5. ? mix(PEACH, GOLD, k - 4.) : mix(GOLD, ORANGE, k - 5.);
}
// The light that comes by in the pale state, at one place. d: how far that is ahead of the light's heart (below 0: behind it). Its colour there: warm only at its very front, pink at its heart, then a long
// way of lilac and blue; and how strong it is: toward both ends it only grows paler, down to nothing
vec3 shine(float d) { float k = clamp((d + cool_) / (cool_ + warm_), .10, 1.); return pow(hue(k), vec3(mix(coolness_, warmth_, smoothstep(.25, .75, k)))); }
float power(float d) { float u = d / (d > 0. ? head_ : tail_); return exp(-u * u); }
// A piece does not follow it smoothly. It looks up now and then, each at its own moment, takes what it finds there and keeps it until the next time: so they change one by one.
// Gives where it stood in the light before, where it stands now, and how far it has come from the one to the other
vec3 look(float heart, float place, float own, float often, float quick) { float s = (heart / beat_ + own) * often, n = floor(s); return vec3(place + (own - vec2(n - 1., n) / often) * beat_, smoothstep(0., quick, s - n)); }
// How strong its shade is it asks more often than which colour it has: two side by side may differ a little in colour, but never stand full beside empty
vec4 taken(vec3 c, vec3 f) { return vec4(mix(shine(c.x), shine(c.y), c.z), mix(power(f.x), power(f.y), f.z)); }
// White words stand on the photo in its own colours: a neutral shade. With the sentence alone it is soft and in the middle; as the sentence goes to its place (lean) it becomes the one of the plain photo, dark on the left
vec3 shade(vec3 c, vec2 s) {
  float wide = s.x < .5 ? mix(.62, .36, clamp(s.x * 2., 0., 1.)) : mix(.36, .10, clamp(s.x * 2. - 1., 0., 1.)), high = s.y < .6 ? mix(.60, .42, clamp(s.y / .6, 0., 1.)) : mix(.42, .20, clamp((s.y - .6) / .4, 0., 1.));
  vec2 m = (s - vec2(.5, .47)) / vec2(.50, .30); float mid = .26 + .24 * exp(-dot(m, m)); wide = mix(mid, mix(wide, high, tall), lean);
  return mix(c, vec3(9., 14., 14.) / 255., .92 * (1. - (1. - wide) * (1. - .60 * clamp(1. - s.y / .24, 0., 1.) * (1. - .5 * tall))));
}
`;
const CELL = [`
layout(location = 0) in vec4 a0; layout(location = 1) in vec4 a1; layout(location = 2) in vec4 a2; layout(location = 3) in vec4 a3; layout(location = 4) in vec4 a4; layout(location = 5) in vec2 a5; layout(location = 6) in vec2 a6; layout(location = 7) in vec4 a7;
out float inner; flat out float high, thin, line; flat out vec2 heart; flat out vec3 body, seam; flat out vec4 lie;
void main() {
  float reach = a4.x * 63.75, r = a4.w, path = a0.w / 4000., way = a6.x; vec2 c = a0.xy / 8., win = c / SIZE * fit.xy + fit.zw;
  vec2 k[6] = vec2[6](a1.xy, a1.zw, a2.xy, a2.zw, a3.xy, a3.zw); float area = 0., hmin = 1e4; for (int q = 0; q < 6; q++) k[q] *= reach; for (int q = 0; q < 6; q++) { vec2 x = k[q], y = k[(q + 1) % 6]; float z = abs(x.x * y.y - x.y * y.x); area += z * .5; hmin = min(hmin, z / max(length(y - x), 1e-3)); }
  float wide = sqrt(area);
  // two numbers of its own: when it looks up, how light its shade is
  uint n = uint(int(a0.x) + 32768) * 73856093u ^ uint(int(a0.y) + 32768) * 19349663u; n = (n ^ n >> 13) * 1540483477u; n ^= n >> 15; vec2 lot = vec2(n & 1023u, n >> 10 & 1023u) / 1023.; float own = lot.x + time * .3;
  // around the words the ground is quieter
  vec2 soft = vec2(.075, .11), q0 = smoothstep(words.xy - soft, words.xy + soft * .1, win) * (1. - smoothstep(words.zw - soft * .1, words.zw + soft, win)); float hush = quiet_ * q0.x * q0.y;
  // The front turns it: a flash of white, the light's colours, then the pale piece they leave. In the pale state the light comes by again and again
  float e = front - path + (r - .5) * scatter_, turned = smoothstep(0., .24, e), lead = smoothstep(-.05, .06, e) * exp(-max(e - .06, 0.) / .15), band = smoothstep(.02, .20, e) * (1. - smoothstep(.62, 1.75, e));
  vec4 ray = taken(look(beam.x, way, own, 1., .4), look(beam.x, way, own, asks_, .7)); ray.a *= beam.y * settled * ray_;
  float w1 = .5 + .5 * sin(TAU * (way * 2.3 + .18 * sin(path * 1.7 + time * .10) - time / 7.4)), w2 = .5 + .5 * sin(TAU * (path * .31 + .15 * sin(way * 9. - time * .08) - time / 8.9) + 1.1), w3 = .5 + .5 * sin(TAU * (time / mix(5., 9., r) + r * 13.)), swell = smoothstep(.10, .92, w1 * .46 + w2 * .30 + w3 * .24);
  // On the photo a faint white ribbon of light is always under way over the hills, waving as it goes, and a fainter one after it
  float wave = way + .050 * sin(path * 2.1 + time * .52) + .022 * sin(path * 5.3 - time * .81), t9 = time / 10.5; vec3 r1 = look(mix(-.30, 1.30, fract(t9)), wave, own, 3., .8), r2 = look(mix(-.30, 1.30, fract(t9 + .5)), wave, own, 3., .8);
  vec4 off = vec4(r1.xy, r2.xy) / .080; off = exp(-off * off); float ribbon = ribbon_ * (mix(off.x, off.y, r1.z) + .55 * mix(off.z, off.w, r2.z));
  // its own colour
  vec3 real = a7.rgb; float l = dot(real, LUMA); real = shade(real * (1. + breath_ * (swell - .45) + .10 * (a7.a - .5) * smoothstep(.02, .3, l)) + vec3(.036, .039, .039) * (1. - smoothstep(0., .22, l)) * (.25 + 1.1 * swell), win); real = mix(real * (1. + .22 * ribbon), vec3(.88, .91, .94), .19 * ribbon);
  // the pale one: lighter still around the words
  float g = mix(.800, .975, smoothstep(.66, .965, a6.y)); g = mix(g, .957, hush) + .012 * (swell - .5) * (1. - hush); vec3 pale = vec3(mix(g, 1., .42)), edge = vec3(g * mix(.930, .985, hush));
  vec3 h = mix(ray.rgb, pow(hue(1. - (e - .02) / 1.30), vec3(1.55)), band / max(band + ray.a, 1e-3)), tint = h / dot(h, LUMA); float lit = clamp(max(band * band_, ray.a), 0., 1.) * (1. - .40 * hush);
  pale = mix(pale, mix(vec3(1.), h, .86) * mix(1., .97, 1. - a6.y) * (1. - tone_ * lot.y * ray.a), lit); edge = mix(edge, min(edge * tint * .985, 1.), lit);
  body = mix(mix(real, pale, turned), vec3(1.), lead * lead_); seam = mix(mix(real * (1. - seamReal_), edge, turned), vec3(1.), lead);
  int i = gl_VertexID / 3, j = gl_VertexID % 3; vec2 a = k[i], b = k[(i + 1) % 6]; high = abs(a.x * b.y - a.y * b.x) / max(length(b - a), 1e-3); thin = seam_ * wide * mix(1., 1.35, turned * (1. - hush)) + .10 * wide * lead; line = mix(.75, 1., turned) * mix(.55, 1., smoothstep(5., 14., wide)); heart = c; lie = vec4(a5 * .03, a4.y * .31875, a0.z / 8000.);
  float grow = 1. + 1.1 / max(pixel * hmin, 1.); vec2 p = c; inner = 1.; if (j > 0) { p = c + (j == 1 ? a : b) * grow; inner = 1. - grow; }
  p = p / SIZE * fit.xy + fit.zw; gl_Position = vec4(p.x * 2. - 1., 1. - p.y * 2., 0, 1);
}`, `
in float inner; flat in float high, thin, line; flat in vec2 heart; flat in vec3 body, seam; flat in vec4 lie; uniform sampler2D land; uniform vec2 view; out vec4 color;
void main() {
  // The comb goes on behind every crest: only what lies on the ground seen at this very point is drawn. The four points around it are asked, so along an edge two hills share each pixel between them.
  vec2 at = (vec2(gl_FragCoord.x, view.y - gl_FragCoord.y) / view - fit.zw) / fit.xy, size = vec2(textureSize(land, 0)), g = at * size - .5, f = fract(g); ivec2 k = ivec2(floor(g)); float mine = lie.w + dot(lie.xy, at * SIZE - heart), seen = 0.;
  for (int i = 0; i < 4; i++) { ivec2 o = ivec2(i & 1, i >> 1); vec2 w = mix(1. - f, f, vec2(o)); seen += w.x * w.y * (1. - smoothstep(lie.z * .75, lie.z * 1.25 + .01, abs(texelFetch(land, clamp(k + o, ivec2(0), ivec2(size) - 1), 0).r * 4.2485 - 2.3026 - mine))); }
  float d = inner * high * pixel, w = max(thin * pixel, .5), a = smoothstep(-.6, .6, d) * seen; color = vec4(mix(body, seam, (1. - smoothstep(w - .5, w + .7, d)) * line) * a, a);      // added up, not laid over: neighbours share their edge and nothing shows between them
}`];
const FULL = `out vec2 at; void main() { vec2 p = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.; at = vec2(p.x, 1. - p.y); gl_Position = vec4(p * 2. - 1., 0, 1); }`;
const WHOLE = `in vec2 at; uniform sampler2D tiles, land, under, paths; uniform vec2 view; out vec4 color;
float hash(vec2 p) { p = fract(p * vec2(.1031, .1030)); p += dot(p, p.yx + 33.33); return fract((p.x + p.y) * p.x); }
void main() {
  vec2 q = (at - fit.zw) / fit.xy, here = vec2(at.x, 1. - at.y); vec4 t = texture(tiles, here); float ground = texture(land, q).g, s = front - texture(paths, q).r, k = smoothstep(-.45, 1.25, s);
  vec3 sky = shade(texture(under, vec2(q.x, clamp(q.y * .5, .001, .498))).rgb, at), calm = shade(texture(under, vec2(q.x, clamp(.5 + q.y * .5, .502, .999))).rgb, at), pale = vec3(mix(.956, .986, smoothstep(.02, .34, q.y)));
  sky = mix(sky, pale, k); calm = mix(calm, vec3(.93), k);          // the sky has no pieces, so the light leaves no colour there: it only clears
  // Where the combs of two hills do not quite meet, a pixel or two stays open: it takes the colour of the pieces around it
  vec4 near = vec4(0); if (ground > .02 && t.a < .6) for (int i = 0; i < 24; i++) { float r = float((i / 8 + 1) * (i / 8 + 1)), a = TAU * float(i) / 8.; near += texture(tiles, here + vec2(cos(a), sin(a)) * r * 1.3 / view) / r; }
  if (near.a > .05) calm = near.rgb / near.a;
  color = vec4(mix(sky, mix(calm, t.rgb / max(t.a, .001), smoothstep(.02, .5, t.a)), ground) + (hash(gl_FragCoord.xy) - .5) / 255., 1);
}`;

export async function tiles(photo, progress, { lean = () => 1 } = {}) {
  const canvas = Object.assign(document.createElement("canvas"), { ariaHidden: "true" }), gl = canvas.getContext("webgl2", { alpha: false, antialias: false, depth: false, powerPreference: "high-performance" });
  if (!gl) return null;
  const file = (name) => fetch(new URL(name + new URL(import.meta.url).search, import.meta.url)), picture = async (name) => createImageBitmap(await (await file(name)).blob(), { colorSpaceConversion: "none", premultiplyAlpha: "none" });
  const [bytes, ground, under] = await Promise.all([file("tiles.bin").then((r) => r.arrayBuffer()), picture("land.png"), picture("under.jpg")]);
  const fine = !!gl.getExtension("EXT_color_buffer_float") || !!gl.getExtension("EXT_color_buffer_half_float");
  const program = (vs, fs) => { const p = gl.createProgram(), at = {};
    for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) { const s = gl.createShader(type); gl.shaderSource(s, HEAD + src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); gl.attachShader(p, s); }
    gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p)); return { p, u: (n) => n in at ? at[n] : (at[n] = gl.getUniformLocation(p, n)) }; };
  const cell = program(...CELL), whole = program(FULL, WHOLE);

  // 32 bytes a cell, from left to right, so that a narrow window draws only the part it shows
  const STEP = 32, short = new Int16Array(bytes), count = bytes.byteLength / STEP, X = (i) => short[i * 16] / 8, PATH = (i) => short[i * 16 + 3] / 4000, vao = gl.createVertexArray(), none = gl.createVertexArray(), store = gl.createBuffer();
  const FIELDS = [[4, gl.SHORT, false, 0], [4, gl.BYTE, true, 8], [4, gl.BYTE, true, 12], [4, gl.BYTE, true, 16], [4, gl.UNSIGNED_BYTE, true, 20], [2, gl.BYTE, true, 24], [2, gl.UNSIGNED_BYTE, true, 26], [4, gl.UNSIGNED_BYTE, true, 28]];
  gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, store); gl.bufferData(gl.ARRAY_BUFFER, bytes, gl.STATIC_DRAW); FIELDS.forEach((f, i) => { gl.enableVertexAttribArray(i); gl.vertexAttribDivisor(i, 1); });
  const texture = (near) => { const x = gl.createTexture(); gl.activeTexture(gl.TEXTURE7); gl.bindTexture(gl.TEXTURE_2D, x); for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, near ? gl.NEAREST : gl.LINEAR], [gl.TEXTURE_MAG_FILTER, near ? gl.NEAREST : gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v); return x; };
  const land = texture(); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, ground); const below = texture(); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, under);

  // When the front comes by, at any place of the photo: from the cells, carried on over the sky
  const GX = 96, GY = 54, sum = new Float32Array(GX * GY), num = new Float32Array(GX * GY); let grid = new Float32Array(GX * GY);
  for (let i = 0; i < count; i++) { const x = Math.min(GX - 1, Math.max(0, Math.floor(X(i) / 30))), y = Math.min(GY - 1, Math.max(0, Math.floor(short[i * 16 + 1] / 240))); sum[y * GX + x] += PATH(i); num[y * GX + x]++; }
  for (let x = 0; x < GX; x++) { let last = null; for (let y = GY - 1; y >= 0; y--) { const j = y * GX + x; if (num[j]) last = sum[j] / num[j]; grid[j] = last ?? 0; } }
  // Over the sky it goes on as one long, soft slope from left to right and upward, so that no edge ever stands in the air
  const top = Array.from({ length: GX }, (_, x) => { let y = 0; while (y < GY - 1 && !num[y * GX + x]) y++; return y; }), mean = (from, to) => { let s = 0; for (let x = from; x < to; x++) s += grid[top[x] * GX + x]; return s / (to - from); }, low = mean(4, 22), high = mean(GX - 30, GX - 2);
  for (let x = 0; x < GX; x++) for (let y = 0; y < top[x]; y++) grid[y * GX + x] = low + (high - low) * (x / (GX - 1)) + (0.9 * (top[x] - y)) / GY;
  for (let pass = 0; pass < 6; pass++) { const next = grid.slice(); for (let y = 0; y < GY; y++) for (let x = 0; x < GX; x++) { let s = 0, n = 0; for (const [a, b] of [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]]) { const u = x + a, v = y + b; if (u >= 0 && v >= 0 && u < GX && v < GY) { s += grid[v * GX + u]; n++; } } next[y * GX + x] = s / n; } grid = next; }
  const small = Object.assign(document.createElement("canvas"), { width: GX, height: GY * 2 }).getContext("2d", { willReadFrequently: true }); small.drawImage(under, 0, 0, GX, GY * 2); const seen = small.getImageData(0, 0, GX, GY).data;          // how bright the sky is where words may stand on it
  // and finer, hill by hill, for the words: what of the picture is land, and when each part of it turns
  const FX = 192, FY = 108, turns = new Float32Array(FX * FY).fill(NaN), many = new Uint16Array(FX * FY), plan = Object.assign(document.createElement("canvas"), { width: FX, height: FY }).getContext("2d", { willReadFrequently: true }); plan.drawImage(ground, 0, 0, FX, FY); const solid = plan.getImageData(0, 0, FX, FY).data;
  for (let i = 0; i < count; i++) { const x = Math.floor(X(i) / 15), y = Math.floor(short[i * 16 + 1] / 120), j = y * FX + x; if (x < 0 || y < 0 || x >= FX || y >= FY) continue; turns[j] = many[j] ? turns[j] + PATH(i) : PATH(i); many[j]++; }
  for (let j = 0; j < FX * FY; j++) if (many[j]) turns[j] /= many[j];
  const turning = (x, y) => { for (let r = 0; r < 5; r++) for (let v = y + r; v >= y - r; v--) for (let u = x - r; u <= x + r; u++) if (Math.max(Math.abs(u - x), Math.abs(v - y)) === r && many[v * FX + u] && u >= 0 && v >= 0 && u < FX && v < FY) return turns[v * FX + u]; return null; };
  const paths = texture(); gl.texImage2D(gl.TEXTURE_2D, 0, gl.R16F, GX, GY, 0, gl.RED, gl.FLOAT, grid);

  // The front's place at every part of the scroll: about the same amount of the land in the window is passed with every turn of the wheel
  const N = 64, PART = 0.80; let pace = [], first = 0, last = 1, end = 2;
  const stride = () => {
    const y0 = (-fit[3] / fit[1]) * SIZE[1], y1 = ((1 - fit[3]) / fit[1]) * SIZE[1], all = []; for (let i = from; i < from + some; i += 5) { const y = short[i * 16 + 1] / 8; if (y >= y0 && y <= y1) all.push(PATH(i)); }
    all.sort((a, b) => a - b); first = all[0] - 0.24; last = all[Math.floor(all.length * 0.995)] + 0.25; end = last + 1.65; pace = Array.from({ length: N + 1 }, (_, i) => 0.55 * all[Math.min(all.length - 1, Math.floor((i / N) * 0.995 * all.length))] + 0.45 * (first + ((last - first) * i) / N)); pace[0] = first; pace[N] = last;
    for (let pass = 0; pass < 60; pass++) for (let i = 1; i < N; i++) pace[i] += 0.5 * ((pace[i - 1] + pace[i + 1]) / 2 - pace[i]);
  };
  const reach = (p) => { if (p >= PART) { const y = (p - PART) / (1 - PART), slope = ((pace[N] - pace[N - 1]) * N * (1 - PART)) / PART, bend = end - last - slope; return last + slope * y + bend * y * y; } const y = (Math.max(p, 0) / PART) * N, i = Math.min(N - 1, Math.floor(y)); return pace[i] + (pace[i + 1] - pace[i]) * (y - i); };
  const at = (front) => { let a = 0, b = 1; for (let i = 0; i < 22; i++) { const m = (a + b) / 2; if (reach(m) < front) a = m; else b = m; } return (a + b) / 2; };

  let W = 0, H = 0, layer = null, fit = [1, 1, 0, 0], tall = 0, words = [2, 2, 3, 3], from = 0, some = count, size = "";
  const hero = photo.closest(".hero") || photo.parentElement;
  const lay = () => {
    const w = photo.offsetWidth, h = photo.offsetHeight, k = Math.min(devicePixelRatio || 1, 2, MOST / w); W = Math.max(1, Math.round(w * k)); H = Math.max(1, Math.round(h * k)); if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    if (!layer || layer.w !== W || layer.h !== H) { if (layer) { gl.deleteTexture(layer.x); gl.deleteFramebuffer(layer.f); } const x = texture(true), f = gl.createFramebuffer(); gl.texStorage2D(gl.TEXTURE_2D, 1, fine ? gl.RGBA16F : gl.RGBA8, W, H); gl.bindFramebuffer(gl.FRAMEBUFFER, f); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, x, 0); layer = { x, f, w: W, h: H }; }
    const s = Math.max(W / SIZE[0], H / SIZE[1]); fit = [(SIZE[0] * s) / W, (SIZE[1] * s) / H, ((W - SIZE[0] * s) * 0.5) / W, ((H - SIZE[1] * s) * 0.6) / H]; tall = w < 700 ? 1 : 0;
    const box = photo.getBoundingClientRect(), text = hero.querySelector(".words")?.getBoundingClientRect(), range = document.createRange(); let right = 0; for (const el of hero.querySelectorAll(".words > :not(h1)")) { range.selectNodeContents(el); right = Math.max(right, range.getBoundingClientRect().right); } for (const el of hero.querySelectorAll(".line > span")) right = Math.max(right, (text?.left ?? 0) + el.offsetWidth);
    if (text) words = [-0.3, (text.top - box.top) / box.height, (right - box.left) / box.width, (text.bottom - box.top) / box.height];
    const find = (x) => { let a = 0, b = count; while (a < b) { const m = (a + b) >> 1; if (X(m) < x) a = m + 1; else b = m; } return a; }; from = find((-fit[2] / fit[0]) * SIZE[0] - 40); some = find(((1 - fit[2]) / fit[0]) * SIZE[0] + 40) - from; stride(); size = `${w}x${h}`;
    gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, store); FIELDS.forEach(([n, type, unit, off], i) => gl.vertexAttribPointer(i, n, type, unit, STEP, from * STEP + off));
  };
  const use = (g, to) => { gl.useProgram(g.p); gl.bindFramebuffer(gl.FRAMEBUFFER, to); gl.viewport(0, 0, W, H); for (const k in LOOK) gl.uniform1f(g.u(k + "_"), LOOK[k]); return g.u; }, read = (u, name, unit, x) => { gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, x); gl.uniform1i(u(name), unit); };
  const light = (t) => { const s = ((t % EVERY) + EVERY) % EVERY / LASTS; return s > 1 ? [9, 0] : [-0.17 + (1.17 + 2.3 * LOOK.tail) * s, 1]; };
  const draw = (p, time, since) => {
    const front = reach(p), settled = Math.min(1, Math.max(0, (p - 0.90) / 0.06)), beam = light(since), set = (u) => { gl.uniform1f(u("front"), front); gl.uniform1f(u("time"), time); gl.uniform1f(u("pixel"), (fit[0] * W) / SIZE[0]); gl.uniform1f(u("tall"), tall); gl.uniform1f(u("lean"), lean()); gl.uniform1f(u("settled"), settled); gl.uniform2f(u("beam"), ...beam); gl.uniform4f(u("fit"), ...fit); gl.uniform4f(u("words"), ...words); gl.uniform2f(u("view"), W, H); };
    let u = use(cell, layer.f); set(u); read(u, "land", 0, land); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); gl.bindVertexArray(vao); gl.drawArraysInstanced(gl.TRIANGLES, 0, 18, some); gl.disable(gl.BLEND); gl.bindVertexArray(none);
    u = use(whole, null); set(u); read(u, "tiles", 1, layer.x); read(u, "land", 0, land); read(u, "under", 2, below); read(u, "paths", 3, paths); gl.drawArrays(gl.TRIANGLES, 0, 3);
  };

  lay(); canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;display:block;pointer-events:none"; photo.append(canvas);
  if (progress() < 0.02) canvas.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 900, easing: "ease" });          // the pieces come up out of the plain photo
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches; let clock = 0, since = -1.4, before = 0, near = true, asked = 0;
  const step = (now) => { asked = 0; if (!near || document.hidden) { before = 0; return; } const dt = before ? Math.min(0.05, (now - before) / 1000) : 0, p = progress(); before = now; if (!calm) clock += dt; since = p < 0.90 || (p < 0.96 && since < 0) ? -1.4 : since + (calm ? 0 : dt); draw(p, clock, since); if (!calm) go(); }, go = () => { if (!asked) asked = requestAnimationFrame(step); };
  new ResizeObserver(() => { lay(); go(); }).observe(photo); setTimeout(() => { lay(); go(); }, 1800);
  new IntersectionObserver(([e]) => { near = e.isIntersecting; if (near) go(); }).observe(hero); document.addEventListener("visibilitychange", () => { if (!document.hidden) go(); }); if (calm) addEventListener("scroll", go, { passive: true });
  canvas.addEventListener("webglcontextlost", () => canvas.remove()); draw(progress(), 0, -1.4); go();
  // x, y, w, h: a place in the hero (its middle and its size), in parts of its photo. Gives the part of the way (0-1) from which
  // ink reads better there than white: each point of it has its own moment, on the land when the pieces turn, in the sky when it
  // has grown light enough, and the middle one of them all leaves the least of it unread.
  const moment = (x, y) => {
    const qx = (x - fit[2]) / fit[0], qy = (y - fit[3]) / fit[1], u = Math.min(FX - 1, Math.max(0, Math.floor(qx * FX))), v = Math.min(FY - 1, Math.max(0, Math.floor(qy * FY))), own = solid[(v * FX + u) * 4 + 1] > 127 ? turning(u, v) : null; if (own !== null) return own + 0.02;
    const px = Math.min(GX - 1, Math.max(0, qx * GX - 0.5)), py = Math.min(GY - 1, Math.max(0, qy * GY - 0.5)), i = Math.floor(px), j = Math.floor(py), a = px - i, b = py - j, g = (u, v) => grid[Math.min(GY - 1, v) * GX + Math.min(GX - 1, u)], here = (g(i, j) * (1 - a) + g(i + 1, j) * a) * (1 - b) + (g(i, j + 1) * (1 - a) + g(i + 1, j + 1) * a) * b;
    const n = (j * GX + i) * 4, wide = tall ? 0.6 - 0.18 * Math.min(1, y / 0.6) : 0.62 - 0.52 * x, dark = 0.92 * (1 - (1 - wide) * (1 - 0.6 * Math.max(0, 1 - y / 0.24) * (1 - 0.5 * tall))), light = ((0.26 * seen[n] + 0.68 * seen[n + 1] + 0.06 * seen[n + 2]) / 255) * (1 - dark) + 0.05 * dark, k = Math.min(1, Math.max(0, (0.47 - light) / (0.97 - light)));
    let t = 0.5; for (let q = 0; q < 12; q++) t -= (t * t * (3 - 2 * t) - k) / Math.max(6 * t * (1 - t), 0.2); return here - 0.51 + 1.7 * Math.min(1, Math.max(0, t));
  };
  const when = (x, y, w = 0, h = 0) => {
    if (size !== `${photo.offsetWidth}x${photo.offsetHeight}`) lay();
    const all = []; for (let i = -4; i <= 4; i++) for (let j = -1; j <= 1; j++) all.push(moment(x + (w * i) / 9, y + (h * j) / 3)); return at(all.sort((a, b) => a - b)[13]);
  };
  return { when };
}
