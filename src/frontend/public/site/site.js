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
  let tied = [], laid = "", turn = Infinity;

  // el goes through the keyframes while the page moves from one place to the other (px from the top). Every animation runs
  // over the same length, longer than any page: in Safari one that has come to its end does not start back when the page
  // jumps to the top, so none ever ends.
  const LONG = 60000;
  const tie = (el, from, to, frames, pseudoElement) => {
    if (!el) return;
    const [[name, steps]] = Object.entries(frames), last = steps.length - 1;
    const keys = [
      { offset: 0, [name]: steps[0] },
      ...steps.map((step, i) => ({ offset: (from + ((to - from) * i) / last) / LONG, [name]: step })),
      { offset: 1, [name]: steps[last] },
    ];
    const options = { fill: "both", ...(pseudoElement && { pseudoElement }) };
    if (timeline) tied.push(el.animate(keys, { ...options, timeline, rangeStart: "0px", rangeEnd: `${LONG}px` }));
    else {
      tied.push(el.animate(keys, { ...options, duration: LONG }));
      tied.at(-1).pause();
    }
  };
  const follow = () => tied.forEach((motion) => { motion.currentTime = Math.max(0, scrollY); });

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
    if (!ink || ink.inert === scrollY < turn) return;
    const [on, off] = scrollY < turn ? [white, ink] : [ink, white];
    const at = [...off.querySelectorAll("a")].indexOf(document.activeElement);
    on.inert = false;
    if (at >= 0) on.querySelectorAll("a")[at].focus({ preventScroll: true });
    off.inert = true;
  };

  const lay = () => {
    const high = root.clientHeight, tall = hero?.offsetHeight ?? 0, bar = header?.offsetHeight ?? 0;
    const demos = calm ? [] : [...document.querySelectorAll("[data-grow]")].map((el) => [el, Math.round(el.parentElement.getBoundingClientRect().top + scrollY)]);
    const now = [high, tall, bar, ...demos.map(([, top]) => top)].join();
    if (now === laid) return;
    laid = now;
    tied.forEach((motion) => motion.cancel());
    tied = [];
    demos.forEach(([el, top]) => tie(el, Math.max(0, top - high), Math.max(1, top - high * 0.2), { transform: ["scale(0.8)", "none"] }));
    if (hero) {
      // The mist at a scroll of y: where its fade starts, and how long it is (parts of the hero's height)
      const climb = high * 0.85, slow = calm ? 0 : 0.16;
      const mist = (y) => { const m = calm ? 0 : 1 - (1 - clamp(y / climb)) ** 2; return [0.895 - 0.58 * m, 0.1 + 0.34 * m]; };
      if (!calm) {
        const steps = Array.from({ length: 13 }, (_, i) => mist((climb * i) / 12));
        tie(hero.querySelector(".photo"), 0, climb, { transform: steps.map(([from, run]) => `translateY(${(from / 0.7) * 100}%) scaleY(${run / 0.44})`) }, "::after");
        tie(hero.querySelector(".photo"), 0, tall, { translate: ["0 0", `0 ${tall * slow}px`] });
        tie(hero.querySelector(".laptop"), 0, tall, { translate: ["0 0", `0 ${tall * -0.05}px`] });
        tie(hero.querySelector(".handset"), 0, tall, { translate: ["0 0", `0 ${tall * -0.13}px`] });
      }
      tie(hero.querySelector(".down"), 0, high * 0.115, { opacity: [1, 0] });
      if (ink) {
        // The page's place when the middle of the fade is this far down the window
        const when = (line) => {
          let [a, b] = [0, tall];
          for (let i = 0; i < 24; i++) {
            const y = (a + b) / 2, [from, run] = mist(y);
            if (tall * (from + run * 0.55) + slow * y - y > line) a = y; else b = y;
          }
          return a;
        };
        tie(veil, 0, 72, { opacity: [0, 1] });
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
    if (!timeline) follow();
    hand();
  };
  const sizes = new ResizeObserver(lay);
  [root, document.body, hero, header].forEach((el) => el && sizes.observe(el));
  lay();
  addEventListener("scroll", () => { if (!timeline) follow(); hand(); }, { passive: true });
}

// Clips play only while they are on screen. With reduced motion they wait for the viewer to press play.
const playing = new IntersectionObserver((entries) => entries.forEach(({ target, isIntersecting }) => {
  if (isIntersecting) target.play().catch(() => { if (!target.closest("[data-quiet]")) target.controls = true; });
  else target.pause();
}), { threshold: 0.15 });
document.querySelectorAll("video").forEach((video) => {
  if (!calm) playing.observe(video);
  else if (!video.closest("[data-quiet]")) video.controls = true;
});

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
