/* EchoTrans landing — all motion is transform/opacity, rAF-driven, no libs. */
"use strict";

const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const isMobile = matchMedia("(max-width: 768px)").matches;

/* ============ nav ============ */
const nav = document.getElementById("nav");
addEventListener("scroll", () => nav.classList.toggle("scrolled", scrollY > 40), { passive: true });

/* ============ reveals ============ */
{
  const io = new IntersectionObserver(entries => {
    for (const e of entries) if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
  }, { threshold: 0.18 });
  document.querySelectorAll(".reveal").forEach(el => {
    // group-stagger works because --i is set inline per element
    io.observe(el);
  });
}

/* ============ videos: lazy-load + play only in view ============ */
{
  const vids = document.querySelectorAll(".frame-video");
  const io = new IntersectionObserver(entries => {
    for (const e of entries) {
      const v = e.target;
      const vis = e.isIntersecting;
      v.dataset.vis = vis ? "1" : "";
      if (vis) {
        if (!v.src && v.dataset.src) {
          v.src = v.dataset.src;
          v.addEventListener("loadeddata", () => v.classList.add("ready"), { once: true });
          v.addEventListener("error", () => { v.remove(); }, { once: true }); // fallback gradient stays
        }
        const p = v.play && v.play();
        // if we scrolled away before play() resolved, pause once it settles
        p && p.then(() => { if (!v.dataset.vis) v.pause(); }).catch(() => {});
      } else if (v.pause) v.pause();
    }
  }, { rootMargin: "200px" });
  if (!reduceMotion) vids.forEach(v => io.observe(v));
}

/* ============ mock pill bars: randomize once ============ */
document.querySelectorAll(".mp-bars i").forEach((b, i) => {
  b.style.setProperty("--d", String((i * 67) % 900));
  b.style.setProperty("--s", (0.3 + Math.abs(Math.sin(i * 1.7)) * 0.65).toFixed(2));
});

/* ============ scroll-scrub particle assembly ============ */
(() => {
  const section = document.getElementById("assembly");
  const canvas = document.getElementById("assembly-canvas");
  const finalUi = document.getElementById("assembly-final");
  const caption = document.querySelector(".assembly-caption");
  if (!section || !canvas || reduceMotion) { finalUi && finalUi.classList.add("show"); return; }

  const ctx = canvas.getContext("2d", { alpha: true });
  const DPR = Math.min(devicePixelRatio || 1, 2);
  let W = 0, H = 0, particles = [], built = false;

  function buildTargets() {
    // Draw the UI shapes on an offscreen canvas, then sample opaque pixels.
    const off = document.createElement("canvas");
    off.width = W; off.height = H;
    const o = off.getContext("2d");
    o.fillStyle = "#fff";
    o.strokeStyle = "#fff";

    const cx = W / 2, cy = H / 2;
    const tw = Math.min(560, W * 0.86), th = tw * 0.34;   // transcript card
    const tx = cx - tw / 2, ty = cy - th / 2 - th * 0.42;

    o.lineWidth = 2.5;
    roundRect(o, tx, ty, tw, th, 18); o.stroke();
    // text lines
    for (let i = 0; i < 3; i++) {
      const ly = ty + th * 0.32 + i * th * 0.2;
      const lw = tw * (i === 2 ? 0.42 : 0.78);
      o.fillRect(tx + tw * 0.07, ly, lw, 3.5);
    }
    // status dot
    o.beginPath(); o.arc(tx + tw * 0.085, ty + th * 0.17, 4.5, 0, 7); o.fill();

    // pill below
    const pw = Math.min(300, W * 0.6), ph = 54;
    const px = cx - pw / 2, py = ty + th + ph * 0.72;
    roundRect(o, px, py, pw, ph, ph / 2); o.stroke();
    // waveform bars inside pill
    const bars = 22;
    for (let i = 0; i < bars; i++) {
      const bx = px + pw * 0.16 + (pw * 0.68) * (i / (bars - 1));
      const bh = ph * (0.18 + 0.5 * Math.abs(Math.sin(i * 0.9)));
      o.fillRect(bx, py + ph / 2 - bh / 2, 3, bh);
    }
    // record dot
    o.beginPath(); o.arc(px + pw * 0.085, py + ph / 2, 5, 0, 7); o.fill();

    const step = W < 900 ? 3 : 2;
    const data = o.getImageData(0, 0, W, H).data;
    const targets = [];
    for (let y = 0; y < H; y += step)
      for (let x = 0; x < W; x += step)
        if (data[(y * W + x) * 4 + 3] > 120) targets.push([x, y]);

    // cap particle count for mid-range machines
    const MAX = isMobile ? 900 : 2400;
    while (targets.length > MAX) targets.splice(Math.floor(Math.random() * targets.length), 1);

    particles = targets.map(([x, y], i) => {
      const seed = i * 2654435761 % 1000 / 1000;
      return {
        tx: x, ty: y,
        // start scattered along a noisy horizontal waveform band
        sx: seed * W,
        sy: H / 2 + Math.sin(seed * 40 + x * 0.02) * H * 0.28 * (0.3 + seed) + (seed - 0.5) * H * 0.22,
        j: (seed - 0.5),                     // per-particle jitter
        a: 0.5 + seed * 0.5,
      };
    });
    built = true;
  }

  function roundRect(c, x, y, w, h, r) {
    c.beginPath();
    c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r);
    c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath();
  }

  function resize() {
    const rect = canvas.getBoundingClientRect();
    W = Math.round(rect.width); H = Math.round(rect.height);
    canvas.width = W * DPR; canvas.height = H * DPR;
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    buildTargets();
  }

  const ease = t => t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;

  let progress = 0, drawn = -1, raf = 0, visible = false;

  function draw() {
    raf = 0;
    if (!built || Math.abs(progress - drawn) < 0.0015) return;
    drawn = progress;
    const p = ease(Math.min(1, progress / 0.92));
    const jig = (1 - p) * 14;
    ctx.clearRect(0, 0, W, H);
    const t = performance.now() * 0.001;
    for (const pt of particles) {
      const x = pt.sx + (pt.tx - pt.sx) * p + Math.sin(t * 2.2 + pt.j * 40) * jig * pt.j;
      const y = pt.sy + (pt.ty - pt.sy) * p + Math.cos(t * 2.0 + pt.j * 36) * jig * pt.j;
      const violet = pt.j > 0.15;
      // ink + violet particles on the paper background
      ctx.fillStyle = violet
        ? `rgba(77,62,224,${0.45 + 0.55 * p * pt.a})`
        : `rgba(19,18,23,${0.3 + 0.55 * p * pt.a})`;
      ctx.fillRect(x, y, 2.2, 2.2);
    }
    // still mid-assembly? keep animating jitter
    if (progress < 0.92 && visible && !raf) raf = requestAnimationFrame(draw);
  }

  function onScroll() {
    const r = section.getBoundingClientRect();
    const total = r.height - innerHeight;
    progress = Math.min(1, Math.max(0, -r.top / total));
    const done = progress > 0.93;
    finalUi.classList.toggle("show", done);
    canvas.style.opacity = done ? "0" : "1";
    caption.style.opacity = done ? "0" : progress > 0.12 ? "0.25" : "1";
    if (!raf) raf = requestAnimationFrame(draw);
  }

  new IntersectionObserver(e => { visible = e[0].isIntersecting; if (visible) onScroll(); })
    .observe(section);
  addEventListener("scroll", () => visible && onScroll(), { passive: true });
  addEventListener("resize", () => { resize(); drawn = -1; onScroll(); }, { passive: true });
  resize();
  onScroll();
})();

/* ============ features: pinned steps over clip 2 ============ */
(() => {
  const section = document.getElementById("how");
  if (!section || reduceMotion) return;
  const words = section.querySelectorAll(".feature-word");
  const dots = section.querySelectorAll(".feature-progress i");
  let active = -1;
  function onScroll() {
    const r = section.getBoundingClientRect();
    const total = r.height - innerHeight;
    const p = Math.min(0.999, Math.max(0, -r.top / total));
    const step = Math.floor(p * 3);
    if (step !== active) {
      active = step;
      words.forEach((w, i) => w.classList.toggle("active", i === step));
      dots.forEach((d, i) => d.classList.toggle("on", i <= step));
    }
  }
  addEventListener("scroll", onScroll, { passive: true });
  onScroll();
})();

/* ============ metric counters ============ */
(() => {
  const counts = document.querySelectorAll(".count");
  const io = new IntersectionObserver(entries => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      io.unobserve(e.target);
      const el = e.target, to = +el.dataset.to, suffix = el.dataset.suffix || "";
      if (reduceMotion) { el.textContent = to + suffix; continue; }
      const t0 = performance.now(), dur = 1300;
      (function tick(now) {
        // clamp low too: the first rAF timestamp can precede performance.now()
        const p = Math.min(1, Math.max(0, (now - t0) / dur));
        el.textContent = Math.round(to * (1 - Math.pow(1 - p, 3))) + suffix;
        if (p < 1) requestAnimationFrame(tick);
      })(t0);
      // rAF is throttled in background/headless tabs — guarantee the landing value
      setTimeout(() => { el.textContent = to + suffix; }, dur + 150);
    }
  }, { threshold: 0.6 });
  counts.forEach(c => io.observe(c));
})();

/* ============ live mic demo + raw→clean morph ============ */
(() => {
  const canvas = document.getElementById("demo-wave");
  const ctx = canvas.getContext("2d");
  const btnMic = document.getElementById("btn-mic");
  const btnSim = document.getElementById("btn-sim");
  const status = document.getElementById("demo-status");
  const textBox = document.getElementById("demo-text");
  const rawEl = document.getElementById("demo-raw");
  const cleanEl = document.getElementById("demo-clean");

  const RAW = "so um i think we should uh probably ship the beta on friday you know if the tests pass";
  const FILLERS = new Set(["so", "um", "uh", "you", "know"]);
  const CLEAN = "I think we should probably ship the beta on Friday, if the tests pass.";

  let mode = "idle";           // idle | live | sim | done
  let analyser = null, mediaStream = null, raf = 0, simT = 0, level = 0;

  function sizeCanvas() {
    const r = canvas.getBoundingClientRect();
    const dpr = Math.min(devicePixelRatio || 1, 2);
    canvas.width = r.width * dpr; canvas.height = 140 * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  sizeCanvas();
  addEventListener("resize", sizeCanvas, { passive: true });

  const buf = new Float32Array(1024);
  function drawWave() {
    const w = canvas.getBoundingClientRect().width, h = 140, mid = h / 2;
    ctx.clearRect(0, 0, w, h);
    ctx.beginPath();
    let amp = 0;
    if (mode === "live" && analyser) {
      analyser.getFloatTimeDomainData(buf);
      for (let i = 0; i < buf.length; i++) amp = Math.max(amp, Math.abs(buf[i]));
      for (let x = 0; x < w; x += 2) {
        const v = buf[Math.floor(i2f(x, w, buf.length))] || 0;
        ctx.lineTo(x, mid + v * mid * 1.7);
      }
    } else if (mode === "sim") {
      simT += 0.05;
      amp = 0.24 + Math.sin(simT * 1.3) * 0.12;
      for (let x = 0; x < w; x += 2) {
        const v = Math.sin(x * 0.045 + simT * 3.1) * Math.sin(x * 0.011 + simT * 1.2)
                * (0.5 + 0.5 * Math.sin(simT + x * 0.002)) * amp;
        ctx.lineTo(x, mid + v * mid * 1.9);
      }
    } else {
      // idle: flat dim line with a slow pulse
      simT += 0.02;
      for (let x = 0; x < w; x += 3)
        ctx.lineTo(x, mid + Math.sin(x * 0.02 + simT) * 2.2);
    }
    level = level * 0.82 + amp * 0.18;
    // cheap glow: wide low-alpha stroke first, crisp stroke on top (no ctx.filter —
    // canvas blur filters run in software on many machines and tank capture/fps)
    ctx.strokeStyle = `rgba(109,94,245,0.16)`;
    ctx.lineWidth = 7;
    ctx.stroke();
    ctx.strokeStyle = `rgba(109,94,245,${0.55 + Math.min(0.45, level * 1.4)})`;
    ctx.lineWidth = 2;
    ctx.stroke();
    if (demoVisible) raf = requestAnimationFrame(drawWave);
    else raf = 0;
  }
  const i2f = (x, w, n) => (x / w) * n;

  // only animate the demo canvas while its section is on screen
  let demoVisible = false;
  new IntersectionObserver(e => {
    demoVisible = e[0].isIntersecting && !reduceMotion;
    if (demoVisible && !raf) raf = requestAnimationFrame(drawWave);
  }, { rootMargin: "100px" }).observe(canvas);
  if (reduceMotion) drawIdleStatic();

  function drawIdleStatic() {
    const w = canvas.getBoundingClientRect().width, mid = 70;
    ctx.strokeStyle = "rgba(109,94,245,.6)"; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(0, mid); ctx.lineTo(w, mid); ctx.stroke();
  }

  async function startMic() {
    if (mode === "live") { stopAll("Stopped."); return; }
    try {
      status.textContent = "requesting microphone…";
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const ac = new (window.AudioContext || window.webkitAudioContext)();
      const src = ac.createMediaStreamSource(mediaStream);
      analyser = ac.createAnalyser();
      analyser.fftSize = 2048;
      src.connect(analyser);
      mode = "live";
      btnMic.textContent = "■ Stop & polish";
      status.textContent = "listening — say something, then hit stop. Audio stays in this tab.";
      textBox.hidden = true;
    } catch (err) {
      status.textContent = "mic unavailable (" + (err.name || "denied") + ") — running the simulation instead.";
      startSim();
    }
  }

  function startSim() {
    if (mode === "sim") return;
    mode = "sim";
    textBox.hidden = true;
    btnMic.textContent = "🎙 Enable microphone";
    status.textContent = "simulating a dictation…";
    clearTimeout(startSim.t);
    startSim.t = setTimeout(() => stopAll(), 3400);
  }

  function stopAll(msg) {
    if (mediaStream) { mediaStream.getTracks().forEach(t => t.stop()); mediaStream = null; }
    analyser = null;
    const wasLive = mode === "live";
    mode = "idle";
    btnMic.textContent = "🎙 Enable microphone";
    if (msg) { status.textContent = msg; return; }
    status.textContent = wasLive ? "transcribing (simulated)…" : "transcribing…";
    setTimeout(morph, 700);
  }

  function morph() {
    textBox.hidden = false;
    status.textContent = "";
    rawEl.classList.remove("dimmed");
    rawEl.innerHTML = "";
    cleanEl.innerHTML = "";
    const rawSpans = RAW.split(" ").map(wd => {
      const s = document.createElement("span");
      s.textContent = wd + " ";
      if (FILLERS.has(wd)) s.className = "filler";
      rawEl.appendChild(s);
      return s;
    });
    // 1) strike the fillers
    let t = 300;
    rawSpans.forEach(s => {
      if (s.className === "filler") { setTimeout(() => s.classList.add("fade"), t); t += 110; }
    });
    // 2) then bring in the clean line word by word
    setTimeout(() => {
      rawEl.classList.add("dimmed");
      const words = CLEAN.split(" ");
      words.forEach((wd, i) => {
        const s = document.createElement("span");
        s.textContent = wd;
        cleanEl.appendChild(s);
        setTimeout(() => s.classList.add("on"), 60 * i);
      });
      const ok = document.createElement("span");
      ok.className = "ok on";
      ok.textContent = "✓ inserted at cursor";
      setTimeout(() => { cleanEl.appendChild(ok); }, 60 * words.length + 250);
    }, t + 350);
  }

  btnMic.addEventListener("click", startMic);
  btnSim.addEventListener("click", () => (mode === "sim" ? null : startSim()));
})();

/* ============ product shot tabs ============ */
(() => {
  const img = document.getElementById("shot-main");
  document.querySelectorAll(".shot-tab").forEach(tab => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".shot-tab").forEach(t => t.classList.remove("active"));
      tab.classList.add("active");
      img.src = tab.dataset.shot;
    });
  });
})();

/* ============ FAQ accordion ============ */
document.querySelectorAll(".qa").forEach(qa => {
  qa.querySelector(".qa-q").addEventListener("click", () => {
    const open = qa.dataset.open === "true";
    document.querySelectorAll('.qa[data-open="true"]').forEach(o => o.dataset.open = "false");
    qa.dataset.open = open ? "false" : "true";
  });
});
