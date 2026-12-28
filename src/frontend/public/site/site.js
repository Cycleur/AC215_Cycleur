// Motion for every page. Without this file, or with reduced motion, everything is simply there.
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const root = document.documentElement;
const clamp = (v) => Math.min(1, Math.max(0, v));

// Panels and headings rise into place each time the page comes down to them. Neighbours follow one another. They are set back
// only once they are fully below the window again, where it cannot be seen; on the way up everything is already there.
if (!calm && "IntersectionObserver" in window) {
  const parts = "[data-in], .title > *, .tile, .between, .timeline > div, .who > div, .goal, .topics section, .help";
  // Both watch the window and everything above it, so a part that was jumped over counts as reached
  const above = "1000000px 0px";
  const reached = new IntersectionObserver((entries) => entries.forEach(({ target, isIntersecting }) => {
    if (isIntersecting) target.classList.remove("wait");
  }), { rootMargin: `${above} -8% 0px` });
  const gone = new IntersectionObserver((entries) => entries.forEach(({ target, isIntersecting, boundingClientRect }) => {
    if (!isIntersecting && boundingClientRect.top >= innerHeight) target.classList.add("rise", "wait");
  }), { rootMargin: `${above} 0px 0px` });
  document.querySelectorAll(parts).forEach((el) => {
    const row = [...el.parentElement.children].filter((other) => Math.abs(other.offsetTop - el.offsetTop) < 4);
    const swiped = el.parentElement.scrollWidth > el.parentElement.clientWidth + 4; // a row swiped by hand: no waiting
    el.style.setProperty("--turn", swiped ? 0 : Math.max(0, row.indexOf(el)));
    if (el.getBoundingClientRect().top >= innerHeight * 0.92) el.classList.add("rise", "wait");
    reached.observe(el);
    gone.observe(el);
  });
}

// Tied to the scroll: the mist comes up over the hero's photo, its layers drift apart, the header turns from white on dark to
// ink on light, and the demo grows to its full size. All of it depends only on where the page is, never on time, so it is
// right in every frame however hard the page is thrown. Browsers that have scroll timelines run it by themselves; in the
// others the same animations are set from the scroll event.
{
  const hero = document.querySelector(".hero"), header = document.querySelector("header:not(.plain)");
  const timeline = "ScrollTimeline" in window ? new ScrollTimeline({ source: root }) : null;
  let tied = [], played = [], laid = "", laidLong = 0, turn = Infinity;          // what follows the page, and what follows the opening

  // The opening of the home page: the hand that scrolls plays it. One sentence stands alone in the middle of the valley.
  // A front of light goes over the hills (hero/tiles.js) and turns them from their own colours to the pale ones. Then the view
  // moves over to the right, in one movement: the sentence goes from the middle to the left, the phone comes in after it and
  // turns to face us, and after the phone the laptop, opening; on a narrow window, where they stand under the words, the same
  // upward. What stands under the sentence goes with it and shows itself on the way. The score says when, in parts of the way
  // (0-1). With reduced motion only the light moves, tied to the page, which then stands still for a while.
  const stage = hero?.querySelector(".scene"), photo = hero?.querySelector(".photo"); let opens = root.classList.contains("play") && !calm;
  const score = opens ? { light: [0, 0.54], move: [0.46, 0.85], phone: [0.47, 0.86], laptop: [0.54, 0.98] } : { light: [0, 1] };
  const soft = (t) => t * t * (3 - 2 * t), on = ([from, to], part) => clamp((part - from) / (to - from));
  const glide = (t) => 1 - (1 - t) ** 3 * (1 + 3 * t);          // how things come in: as on a spring that does not swing, off quickly and softly into their place
  let mosaic = null, models = null, words = [];
  const hold = () => (hero && stage ? hero.offsetHeight - stage.offsetHeight : 0);          // with reduced motion: how long the first screen stands still
  let route = null;          // how far outside the devices start, and which way they come

  // While the opening is not over the page does not scroll at all (html.hold in site.css). What the wheel, the trackpad or the
  // finger would have moved it by moves the opening instead, on or back, and it stands when the hand stands. So nothing is
  // shifted about behind a scroll, which Safari shows as a jump. However hard the first throw, it ends on the finished first
  // screen; once it has died down, or a new pull begins, the page goes on by itself. Coming back up, a throw ends at the top of
  // the page, which is that same screen, and only the next pull plays the opening backwards.
  const far = () => Math.round(root.clientHeight * 1.44);          // how far the hand goes for all of it
  let aim = 0, gone = 0, speed = 0, beat = 0, before = 0;          // where the hand has it, and what is shown: that follows on a spring so short that it only evens out the jerks of the events
  let holds = false, quiet = 0, over = 0, finger = null, driven = 0, thrown = 0;
  const clock = (event) => { const now = performance.now(); return Math.abs(event.timeStamp - now) < 1000 ? event.timeStamp : now; };          // when it happened, not when it got here; but not every browser says
  const whole = () => (opens ? far() : hold()) || 1, at = () => (opens ? gone : scrollY);
  const holdPage = (on) => { if (on === holds) return; holds = on; clearTimeout(quiet); if (on) root.classList.toggle("bar", innerWidth > root.clientWidth); root.classList.toggle("hold", on); };
  const step = (now) => {
    const w = (2 * Math.PI) / 0.11; let left = before ? Math.min(0.05, Math.max(0, (now - before) / 1000)) : 1 / 60; before = now;
    for (; left > 1e-6; left -= 1 / 480) { const h = Math.min(left, 1 / 480); speed += (w * w * (aim - gone) - 2 * w * speed) * h; gone += speed * h; }
    if (Math.abs(aim - gone) < 0.25 && Math.abs(speed) < 12) { gone = aim; speed = 0; beat = 0; } else beat = requestAnimationFrame(step);
    show();
  };
  const run = () => { if (!beat) { before = 0; beat = requestAnimationFrame(step); } };
  const rest = () => { clearTimeout(quiet); quiet = setTimeout(() => { if (aim >= far() && !finger) holdPage(false); }, 170); };
  const move = (d) => { const was = aim; aim = Math.min(far(), Math.max(0, aim + d)); if (aim >= far()) { if (was < aim) over = performance.now(); rest(); } run(); };
  const finish = () => { halt(); aim = gone = far(); speed = 0; holdPage(false); show(); };
  const halt = () => { cancelAnimationFrame(driven); cancelAnimationFrame(thrown); driven = thrown = 0; };
  // The arrow, the keys and the mark let it run by itself, until a hand takes over
  const drive = (to, long) => {
    halt(); const from = aim; let start = null;
    const each = (now) => { start ??= now; const t = Math.min(1, (now - start) / Math.max(1, long)); driven = t < 1 ? requestAnimationFrame(each) : 0; move(from + ((to - from) * (1 - Math.cos(Math.PI * t))) / 2 - aim); };
    driven = requestAnimationFrame(each);
  };
  // Is this a new pull, or only the rest of a throw? A throw only grows weaker. So it is a new one after a pause, or the other
  // way, or when it has died down a good deal and is clearly stronger again. Measured over 90 ms, for the events come unevenly.
  const pull = { at: -1e9, way: 0, parts: [], power: 0, most: 0, least: 0 };          // most: the strongest it has been, least: the weakest since then
  const anew = (d, t) => {
    const begins = t - pull.at > 160 || Math.sign(d) !== pull.way; pull.at = t; if (begins) Object.assign(pull, { way: Math.sign(d), parts: [], most: 0 });
    pull.parts.push([t, Math.abs(d)]); while (t - pull.parts[0][0] > 90) pull.parts.shift();
    const power = (pull.power = pull.parts.reduce((sum, [, v]) => sum + v, 0)), again = pull.least < pull.most * 0.45 && power > pull.least * 1.7 + 12;
    if (begins || again || power >= pull.most) pull.most = pull.least = power; else pull.least = Math.min(pull.least, power);
    return begins || again;
  };
  addEventListener("wheel", (event) => {
    if (!opens || event.ctrlKey || !event.deltaY || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
    const d = event.deltaY * (event.deltaMode === 1 ? 32 : event.deltaMode === 2 ? root.clientHeight : 1), t = clock(event), fresh = anew(d, t); halt();
    if (!holds) { if (d < 0 && fresh && scrollY <= 0) { holdPage(true); move(d); } return; }
    if (d < 0 || aim < far()) return move(d);
    if ((fresh && t - over > 120) || (t - over > 1000 && pull.power > pull.most * 0.7)) holdPage(false); else rest();          // the latter: a wheel that is turned on and on
  }, { passive: true });
  // A finger: the same, and after it is lifted the throw dies down as a page would
  const lift = () => { if (!finger) return; const { v, t } = finger; finger = null; if (!holds) return; if (aim >= far()) return rest(); if (performance.now() - t > 70 || Math.abs(v) < 0.08) return; let left = v, last = 0; const each = (now) => { const time = last ? Math.min(40, now - last) : 16; last = now; move(left * time); left *= Math.exp(-time / 400); thrown = Math.abs(left) > 0.03 && aim > 0 && aim < far() ? requestAnimationFrame(each) : 0; }; thrown = requestAnimationFrame(each); };
  [hero, header].forEach((el) => {
    el?.addEventListener("touchstart", (event) => { if (!opens) return; halt(); finger = event.touches.length > 1 ? null : { y: event.touches[0].clientY, t: clock(event), v: 0, top: scrollY <= 0 }; if (holds && aim >= far()) holdPage(false); }, { passive: true });
    el?.addEventListener("touchmove", (event) => {
      if (!opens || !finger) return; if (event.touches.length > 1) { finger = null; return; }
      const y = event.touches[0].clientY, d = finger.y - y, t = clock(event), time = Math.max(1, t - finger.t); if (!holds && !(d < 0 && finger.top && scrollY <= 0 && aim >= far())) { finger.y = y; finger.t = t; if (d) finger.top = false; return; }
      if (event.cancelable) event.preventDefault(); if (!d) return; holdPage(true); finger.v += (d / time - finger.v) * Math.min(1, time / 40); finger.y = y; finger.t = t; move(d);
    }, { passive: false });
    ["touchend", "touchcancel"].forEach((name) => el?.addEventListener(name, lift, { passive: true }));
  });
  addEventListener("pointerdown", halt, { passive: true });
  addEventListener("keydown", (event) => {
    const { key, target } = event; if (!opens || event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || target.closest?.("input, textarea, select, [contenteditable]") || (key === " " && target.closest?.("a, button, summary"))) return;
    const on = ["PageDown", "End"].includes(key) || (key === " " && !event.shiftKey) ? far() : key === "ArrowDown" ? aim + far() * 0.14 : null, back = ["PageUp", "Home"].includes(key) || (key === " " && event.shiftKey) ? 0 : key === "ArrowUp" ? aim - far() * 0.14 : null;
    if (on !== null && holds) { event.preventDefault(); if (aim >= far()) return holdPage(false); drive(Math.min(far(), on), key === "ArrowDown" ? 280 : 1600 * (1 - aim / far()) + 200); }
    if (back !== null && scrollY <= 0 && aim > 0 && (holds || !event.repeat)) { event.preventDefault(); holdPage(true); drive(Math.max(0, back), key === "ArrowUp" ? 280 : (1600 * aim) / far() + 200); }
  });
  addEventListener("focusin", ({ target }) => { if (opens && holds && !hero.contains(target) && !header?.contains(target)) { finish(); target.scrollIntoView({ block: "center", behavior: "instant" }); } });
  // Without the graphics card, or if the light fails, there is no opening: everything simply stands there
  const plain = () => { holdPage(false); opens = false; hero?.classList.remove("turns"); root.classList.remove("play"); laid = ""; if (ready_) lay(); };
  let ready_ = false;
  if (stage && photo && document.createElement("canvas").getContext("webgl2")) {
    hero.classList.add("turns");
    const split = (node) => [...node.childNodes].forEach((part) => {
      if (part.nodeType === 3 && part.data.trim()) part.replaceWith(...part.data.split(/(\s+)/).map((word) => (word.trim() ? Object.assign(document.createElement("span"), { textContent: word }) : word)));
      else if (part.nodeType === 1 && !part.matches(".duet, .duo, .button")) split(part);
    });
    hero.querySelectorAll(".words > *").forEach(split);
    const duo = hero.querySelector(".duo"), duet = document.createElement("span"), deep = duo.cloneNode(true);
    duet.className = "duet";
    deep.classList.add("deep");
    deep.ariaHidden = "true";
    duo.replaceWith(duet);
    duet.append(duo, deep);
    words = [...hero.querySelectorAll(".words span:not(.line):not(.line > span):not(.duo), .words .button, .words p a")];
    if (opens) {
      import("./hero/devices.js?v=30").then(({ devices }) => devices(hero.querySelector(".laptop"), hero.querySelector(".handset"))).then((made) => { models = made; show(); }).catch((error) => { console.error(error); hero.querySelectorAll(".model").forEach((one) => one.complete && !one.naturalWidth && one.remove()); });          // without its pictures the devices come in as they stand at the end
      // The light in the one coloured word: a glow behind it that breathes
      const halo = duo.cloneNode(true);
      halo.className = "halo";
      halo.textContent = "";
      halo.ariaHidden = "true";
      duet.prepend(halo);
    }
    import("./hero/tiles.js?v=30").then(({ tiles }) => tiles(photo, () => on(score.light, at() / whole()), { lean: () => (opens ? soft(on(score.move, at() / whole())) : 1) })).then((made) => {
      mosaic = made;
      if (!made) hero.classList.remove("turns");
      laid = "";
      lay();
    }).catch((error) => { console.error(error); plain(); });
  } else plain();

  // el goes through the keyframes while the page moves from one place to the other (px from the top). Every animation runs
  // over the same length, longer than any page: in Safari one that has come to its end does not start back when the page
  // jumps to the top, so none ever ends.
  const LONG = 60000;
  const track = (el, name, points, pseudoElement, own = false) => {
    if (!el) return;
    const keys = [{ offset: 0, [name]: points[0][1] }, ...points.map(([y, value]) => ({ offset: y / LONG, [name]: value })), { offset: 1, [name]: points.at(-1)[1] }];
    const options = { fill: "both", ...(pseudoElement && { pseudoElement }) };
    const inside = opens && own;          // own: it belongs to the opening, and goes with it; the rest goes with the page
    if (timeline && !inside) { tied.push(el.animate(keys, { ...options, timeline, rangeStart: "0px", rangeEnd: `${LONG}px` })); return; }
    const motion = el.animate(keys, { ...options, duration: LONG });
    motion.pause();
    (inside ? played : tied).push(motion);
  };
  const tie = (el, from, to, frames, pseudoElement, own) => {
    const [[name, steps]] = Object.entries(frames);
    track(el, name, steps.map((value, i) => [from + ((to - from) * i) / (steps.length - 1), value]), pseudoElement, own);
  };
  const act = (el, from, to, frames, pseudoElement) => tie(el, from, to, frames, pseudoElement, true);
  const follow = () => { if (!timeline) tied.forEach((motion) => { motion.currentTime = Math.max(0, scrollY); }); if (!opens) hand(); };
  let posed = [1, 1];          // how far the laptop is open and the phone turned to us
  const show = () => {
    played.forEach((motion) => { motion.currentTime = gone; });
    if (route) {
      const part = gone / far(), phone = on(score.phone, part), laptop = on(score.laptop, part);
      for (const [el, away, t] of [[route.phone, route.outside[0], phone], [route.laptop, route.outside[1], laptop]]) { const far = (away * (1 - glide(t))).toFixed(2); el.style.transform = route.wide ? `translate3d(${far}px, 0, 0)` : `translate3d(0, ${far}px, 0)`; }
      posed = [soft(on([0.03, 0.90], laptop)), glide(on([0.06, 1], phone))]; models?.pose(...posed);
    }
    hand();
  };

  // The header over the hero: a veil in its glass, and what is written on it twice, in white and in ink. Each copy sits in a
  // window of its own; the windows slide up while the copies stay where they are, so one is cut away as the other appears.
  // Only the copy that can be seen takes clicks, the keyboard and screen readers.
  let white, ink, veil;
  if (hero && header) {
    white = document.createElement("div");
    white.className = "cut";
    white.append(...header.children);
    ink = white.cloneNode(true);
    ink.inert = true;
    veil = document.createElement("div");
    veil.className = "veil";
    veil.append(document.createElement("i"));
    header.append(white, ink, veil);
  }
  const hand = () => {
    if (!ink || ink.inert === at() < turn) return;
    const [on, off] = at() < turn ? [white, ink] : [ink, white];
    const one = [...off.querySelectorAll("a")].indexOf(document.activeElement);
    on.inert = false;
    if (one >= 0) on.querySelectorAll("a")[one].focus({ preventScroll: true });
    off.inert = true;
  };

  const lay = () => {
    const high = root.clientHeight, held = opens ? 0 : hold(), long = whole(), tall = stage?.offsetHeight ?? 0, bar = header?.offsetHeight ?? 0;
    const demos = calm ? [] : [...document.querySelectorAll("[data-grow]")].map((el) => [el, Math.round(el.parentElement.getBoundingClientRect().top + scrollY)]);
    const now = [high, held, long, tall, bar, !!mosaic, root.clientWidth, ...demos.map(([, top]) => top)].join();
    if (now === laid) return;
    laid = now;
    if (laidLong && laidLong !== long) { aim *= long / laidLong; gone *= long / laidLong; }
    laidLong = long;
    [...tied, ...played].forEach((motion) => motion.cancel());
    [tied, played, route] = [[], [], null];
    demos.forEach(([el, top]) => tie(el, Math.max(0, top - high), Math.max(1, top - high * 0.2), { transform: ["scale(0.8)", "none"] }));
    if (hero) {
      // The mist at a scroll of y: where its fade starts, and how long it is (parts of the hero's height)
      const climb = high * 0.85, slow = calm ? 0 : 0.16;
      const mist = (y) => { const m = calm ? 0 : 1 - (1 - clamp(y / climb)) ** 2; return [0.895 - 0.58 * m, 0.1 + 0.34 * m]; };
      if (!calm) {
        const steps = Array.from({ length: 13 }, (_, i) => mist((climb * i) / 12));
        tie(hero.querySelector(".photo"), held, held + climb, { transform: steps.map(([from, run]) => `translateY(${(from / 0.7) * 100}%) scaleY(${run / 0.44})`) }, "::after");
        tie(hero.querySelector(".photo"), held, held + tall, { translate: ["0 0", `0 ${tall * slow}px`] });
        tie(hero.querySelector(".laptop"), held, held + tall, { translate: ["0 0", `0 ${tall * -0.05}px`] });
        tie(hero.querySelector(".handset"), held, held + tall, { translate: ["0 0", `0 ${tall * -0.13}px`] });
      }
      act(hero.querySelector(".down"), 0, long * 0.08, { opacity: [1, 0] });
      // Where things stand once all has come in, as they are laid out: what is still on its way does not count
      const place = (el) => { let x = 0, y = 0; for (let at = el; at && at !== stage; at = at.offsetParent) { x += at.offsetLeft; y += at.offsetTop; } return { x, y, w: el.offsetWidth, h: el.offsetHeight }; };
      const lines = [...hero.querySelectorAll(".line")], wide = stage.offsetWidth > 860;
      let travel = null;
      if (opens && hero.classList.contains("turns")) {
        const play = (el, name, [from, to], frame, steps = 26) => act(el, from * long, to * long, { [name]: Array.from({ length: steps + 1 }, (_, i) => frame(i / steps)) });
        // The sentence: large in the middle, every line centred; the same lines, smaller, at the left at the end. It goes straight from the one to the other, as one block
        const size = parseFloat(getComputedStyle(lines[0]).fontSize), ends = lines.map(place), across = lines.map((line) => line.firstElementChild.offsetWidth), rows = [];
        ends.forEach(({ y }, i) => { const row = rows.find((r) => Math.abs(ends[r[0]].y - y) < size * 0.3); if (row) row.push(i); else rows.push([i]); });
        const left = (row) => ends[row[0]].x, length = (row) => ends[row.at(-1)].x + across[row.at(-1)] - left(row), pitch = rows.length > 1 ? ends[rows[1][0]].y - ends[rows[0][0]].y : 0;
        const big = Math.min((stage.offsetWidth * (wide ? 0.52 : 0.78)) / Math.max(...rows.map(length)), (high * 0.105) / size, wide ? 1.5 : 1.14), starts = [];
        rows.forEach((row, r) => row.forEach((i) => { starts[i] = { x: stage.offsetWidth / 2 + (ends[i].x - left(row) - length(row) / 2) * big - ends[i].x, y: high * (wide ? 0.465 : 0.45) + ((r - (rows.length - 1) / 2) * pitch * 0.98 - 0.61 * size) * big - ends[i].y }; }));
        travel = (i, part) => { const still = 1 - glide(on(score.move, part)); return { x: starts[i].x * still, y: starts[i].y * still, k: 1 + (big - 1) * still }; };
        lines.forEach((line, i) => play(line, "transform", score.move, (t) => { const { x, y, k } = travel(i, score.move[0] + (score.move[1] - score.move[0]) * t); return `translate(${x.toFixed(2)}px, ${y.toFixed(2)}px) scale(${k.toFixed(4)})`; }, 40));
        // The devices, from outside the window to their place, in the same movement; the phone, being nearer, has a little further to go
        const outside = (el) => (wide ? stage.offsetWidth - place(el).x + el.offsetWidth * 0.12 + 24 : high - place(el).y + 40), laptop = hero.querySelector(".laptop"), handset = hero.querySelector(".handset");
        route = { wide, phone: handset, laptop, outside: [outside(handset), outside(laptop)] };
        // What stands under the sentence belongs to the same block: it goes with it, and grows visible as it goes
        const rest = [...hero.querySelectorAll(".words > p:not(.award), .words .button, .words > .award")], base = rows.at(-1)[0], [from, to] = score.move, aside = Math.min(...rows.map(([i]) => ends[i].x + starts[i].x)) - ends[base].x, lower = starts[base].y + (big - 1) * (place(rest[0]).y - ends[base].y);
        rest.forEach((el, i) => {
          const when = [from + (to - from) * (0.20 + 0.05 * i), from + (to - from) * (0.68 + 0.05 * i)];
          play(el, "translate", score.move, (t) => `${(aside * (1 - glide(t))).toFixed(2)}px ${(lower * (1 - glide(t))).toFixed(2)}px`, 40);
          play(el, "opacity", when, (t) => soft(t).toFixed(3));
          act(el, when[0] * long, when[0] * long + 2, { visibility: ["hidden", "visible"] });
        });
        hero.classList.add("ready");
      }
      if (mosaic) {
        const W = photo.offsetWidth, H = photo.offsetHeight, [lit, done] = score.light, span = long * 0.004, scroll = (part) => long * (lit + part * (done - lit));
        // When the ground under a word becomes light, and with the words that travel also dark again: [scroll, ink or white] each time it changes
        const changes = (el) => {
          const line = travel ? lines.findIndex((l) => l.contains(el)) : -1, { x, y, w, h } = place(el);
          if (line < 0) return [[scroll(mosaic.when((x + w / 2) / W, (y + h / 2) / H, w / W, (h * 0.7) / H)), true]];
          const own = place(lines[line]), dx = x - own.x + w / 2, dy = y - own.y + h / 2, found = []; let now = false;
          for (let n = 0; n <= 180; n++) { const part = n / 180, { x: tx, y: ty, k } = travel(line, part), light = on(score.light, part), black = light > 0 && light >= mosaic.when((own.x + tx + dx * k) / W, (own.y + ty + dy * k) / H, (w * k) / W, (h * k * 0.7) / H); if (black !== now) { found.push([part * long, black]); now = black; } }
          return found;
        };
        const paint = (el, name, [white, black], times, wide = span) => { let now = white, end = 1; const points = []; times.forEach(([y, dark]) => { const next = dark ? black : white, a = Math.max(end, y - wide), b = Math.max(a, y + wide); points.push([a, now], [b, next]); now = next; end = b; }); if (points.length) track(el, name, points, undefined, true); };
        words.forEach((el) => {
          const times = changes(el);
          if (el.matches(".duet")) { [el.querySelector(".duo:not(.deep)"), el.querySelector(".deep"), el.querySelector(".halo")].forEach((part, i) => part && paint(part, "opacity", i === 1 ? [0, 1] : [1, 0], times, long * 0.012)); return; }
          if (el.matches(".button.white")) { paint(el, "--face", ["#ffffff", "#1a1a1a"], times); paint(el, "color", ["#1a1a1a", "#ffffff"], times); return; }
          if (el.matches(".button.clear")) { paint(el, "backgroundColor", ["rgba(255, 255, 255, 0.1)", "rgba(255, 255, 255, 0.62)"], times); paint(el, "borderColor", ["rgba(255, 255, 255, 0.45)", "rgba(26, 26, 26, 0.24)"], times); paint(el, "color", ["#ffffff", "#1a1a1a"], times); return; }
          paint(el, "color", el.closest(".award") ? ["rgba(255, 255, 255, 0.86)", "rgba(26, 26, 26, 0.74)"] : ["#ffffff", "#1a1a1a"], times);
        });
        if (ink) {
          // The header turns with the sky behind it: the edge between its two copies runs from left to right with the front
          const y = bar / 2 / photo.offsetHeight, line = Array.from({ length: 33 }, (_, i) => scroll(mosaic.when(i / 32, y))), start = Math.min(...line), end = Math.max(...line, start + 1), steps = Array.from({ length: 13 }, (_, k) => { const now = start + ((end - start) * k) / 12; return (100 * line.filter((at) => at <= now).length) / 33; });
          const cut = (el, shift) => { act(el, start, end, { transform: steps.map((x) => `translateX(${shift(x)}%)`) }); act(el.firstElementChild, start, end, { transform: steps.map((x) => `translateX(${-shift(x)}%)`) }); };
          cut(white, (x) => x);
          cut(ink, (x) => x - 100);
          tie(veil, held, held + 72, { opacity: [0, 1] });
          tie(veil.firstChild, held, held + 1, { transform: ["translateY(-68.75%)", "translateY(-68.75%)"] });
          tie(header, held + high * 0.5, held + high * 0.62, { opacity: [0, 1] }, "::after");
          turn = (start + end) / 2;
        }
      } else if (ink) {
        // The page's place when the middle of the fade is this far down the window
        const when = (line) => {
          let [a, b] = [0, tall];
          for (let i = 0; i < 24; i++) {
            const y = (a + b) / 2, [from, run] = mist(y);
            if (tall * (from + run * 0.55) + slow * y - y > line) a = y; else b = y;
          }
          return a + held;
        };
        tie(veil, held, held + 72, { opacity: [0, 1] });
        tie(veil.firstChild, when(bar * 1.75), when(bar * -0.75), { transform: ["translateY(-6.25%)", "translateY(-68.75%)"] });
        tie(header, when(0), when(0) + high * 0.12, { opacity: [0, 1] }, "::after");
        const start = when(bar * 1.3), end = when(bar * 0.3), slide = (el, a, b) => {
          tie(el, start, end, { transform: [`translateY(${a}%)`, `translateY(${b}%)`] });
          tie(el.firstElementChild, start, end, { transform: [`translateY(${-a}%)`, `translateY(${-b}%)`] });
        };
        slide(white, 0, -100);
        slide(ink, 100, 0);
        turn = (start + end) / 2;
      }
    }
    follow();
    show();
  };
  // Coming to one part of the page, from another page or from its own menu, one lands there; the opening is not run through on the way
  const land = (goal) => { if (opens) finish(); goal.scrollIntoView({ behavior: "instant" }); follow(); };
  if (root.classList.contains("there")) {
    const goal = document.getElementById(decodeURIComponent(location.hash.slice(1)));
    let at = 0;
    if (goal) requestAnimationFrame(() => { land(goal); at = scrollY; });
    const done = () => { if (goal && Math.abs(scrollY - at) < 4) land(goal); requestAnimationFrame(() => root.classList.remove("there")); };
    document.readyState === "complete" ? setTimeout(done, 60) : addEventListener("load", done, { once: true });
  }
  document.addEventListener("click", (event) => {
    const link = event.target.closest?.('a[href^="#"]');
    if (!link || !opens || event.metaKey || event.ctrlKey || event.shiftKey) return;
    if (link.matches(".down") && aim < far()) { event.preventDefault(); drive(far(), 800 + 3000 * (1 - aim / far())); return; }
    const goal = document.getElementById(link.hash.slice(1)); if (!goal) return;
    if (goal.contains(hero)) { if (scrollY <= 0 && aim > 0) { event.preventDefault(); holdPage(true); drive(0, 200 + (1800 * aim) / far()); } return; }          // the mark, at the top of the page: back to the beginning
    if (aim >= far()) return finish();          // it is over: the browser rolls there by itself
    event.preventDefault();
    history.pushState(null, "", link.hash);
    if (document.startViewTransition) document.startViewTransition(() => land(goal)); else land(goal);
  });

  const sizes = new ResizeObserver(lay);
  [root, document.body, hero, stage, header].forEach((el) => el && sizes.observe(el));
  if (opens) { if (scrollY > 0 || root.classList.contains("there")) aim = gone = far(); else holdPage(true); }
  ready_ = true;
  lay();
  addEventListener("scroll", () => { if (holds && scrollY > 1) finish(); follow(); }, { passive: true });          // held, and yet moved: the browser has put the page where it was left, or found a word in it
  document.fonts?.ready.then(() => { laid = ""; lay(); });
}

// Clips play by themselves while they are on screen, and never show any controls. One that was stopped before it had begun, for
// the page went by quickly, begins again; one a browser holds back (a phone that saves power) starts with the next touch, click
// or key. With reduced motion they wait for the viewer to press play.
const onScreen = new Set();
const play = (video) => { if (onScreen.has(video) && video.paused && !document.hidden) video.play().catch(() => {}); };
const playing = new IntersectionObserver((entries) => entries.forEach(({ target, isIntersecting }) => {
  if (isIntersecting) { onScreen.add(target); play(target); } else { onScreen.delete(target); target.pause(); }
}), { threshold: 0.15 });
document.querySelectorAll("video").forEach((video) => {
  if (calm) { if (!video.closest("[data-quiet]")) video.controls = true; return; }
  video.muted = true;
  playing.observe(video);
  ["canplay", "pause"].forEach((name) => video.addEventListener(name, () => setTimeout(play, 120, video)));
});
if (!calm) {
  ["pointerdown", "touchend", "click", "keydown"].forEach((name) => addEventListener(name, () => onScreen.forEach(play), { passive: true, capture: true }));
  document.addEventListener("visibilitychange", () => onScreen.forEach(play));
}

// The big demo says what it is doing: each line comes up when the clip reaches its moment (data-at, in seconds)
document.querySelectorAll(".steps").forEach((list) => {
  const video = list.closest("section").querySelector("video"), lines = [...list.children];
  const show = () => {
    const now = lines.findLastIndex((line) => video.currentTime >= +line.dataset.at);
    lines.forEach((line, i) => line.classList.toggle("on", i === Math.max(0, now)));
  };
  if (!video.requestVideoFrameCallback) return video.addEventListener("timeupdate", show);
  const each = () => { show(); video.requestVideoFrameCallback(each); };
  video.requestVideoFrameCallback(each);
});

// Questions open and close smoothly, and can be turned round halfway
document.querySelectorAll("details").forEach((box) => {
  const head = box.querySelector("summary"), answer = box.querySelector(".answer");
  if (calm || !head || !answer || !box.animate) return;
  let moving = null;
  head.addEventListener("click", (event) => {
    event.preventDefault();
    const opening = !box.open || box.classList.contains("closing");
    const from = box.offsetHeight, seen = box.open ? +getComputedStyle(answer).opacity : 0;
    box.open = true;
    box.classList.toggle("closing", !opening);
    moving?.forEach((m) => m.cancel());
    const edge = box.offsetHeight - box.clientHeight;
    const to = head.offsetHeight + edge + (opening ? answer.offsetHeight : 0);
    const pace = { duration: 460, easing: "cubic-bezier(0.32, 0.72, 0, 1)" };
    box.style.overflow = "clip";
    moving = [
      box.animate({ height: [`${from}px`, `${to}px`] }, pace),
      answer.animate({ opacity: [seen, opening ? 1 : 0], transform: opening ? [`translateY(${-10 * (1 - seen)}px)`, "none"] : ["none", "translateY(-8px)"] }, { ...pace, duration: opening ? 520 : 260, fill: "forwards" }),
    ];
    moving[0].onfinish = () => {
      box.open = opening;
      box.classList.remove("closing");
      box.style.overflow = "";
      moving?.forEach((m) => m.cancel());
      moving = null;
    };
  });
});
