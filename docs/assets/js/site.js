/* Purrdesk site: reveals, hero depth, and the small live demos. No dependencies. */
(() => {
  "use strict";
  const root = document.documentElement;
  const tr = root.lang === "tr";
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  const T = tr ? {
    headWait: "Bir ajan seni bekliyor,<br>ikisi işinde",
    headClear: "Üç ajan çalışıyor,<br>bekleyen yok",
    ok: "İzin verildi · çalışıyor",
    waiting: "bekliyor",
    reqs: [
      { agent: "Antigravity", meta: "Doküman sitesi · main · 4 dk", cmd: "npm install sharp@0.34", tile: 2 },
      { agent: "Codex", meta: "Hafta sonu projesi · feat/billing · 1 dk", cmd: "npx prisma migrate deploy", tile: 1 },
    ],
    focus: [
      { agent: "Antigravity", meta: "Doküman sitesi · main · 4 dk", q: "bir paket kurmak istiyor", cmd: "npm install sharp@0.34" },
      { agent: "Codex", meta: "Hafta sonu projesi · feat/billing · 1 dk", q: "veritabanı göçlerini uygulamak istiyor", cmd: "npx prisma migrate deploy" },
      { agent: "Claude Code", meta: "Acme API · settings-tabs · şimdi", q: "sıra sende: eski sınıflar silinsin mi?", cmd: "settings.css içindeki .s-grid sınıflarını sil" },
    ],
    of: (a, b) => `${a} / ${b}`,
    allowed: (a) => `${a} için izin verildi.`,
    denied: (a) => `${a} reddedildi.`,
    clear: "Hepsi tamam. Bekleyen ajan yok.",
  } : {
    headWait: "One agent is waiting,<br>two are working",
    headClear: "Three agents working,<br>nobody waiting",
    ok: "Allowed · running",
    waiting: "waiting",
    reqs: [
      { agent: "Antigravity", meta: "Docs site · main · 4 min", cmd: "npm install sharp@0.34", tile: 2 },
      { agent: "Codex", meta: "Weekend project · feat/billing · 1 min", cmd: "npx prisma migrate deploy", tile: 1 },
    ],
    focus: [
      { agent: "Antigravity", meta: "Docs site · main · 4 min", q: "wants to install a package", cmd: "npm install sharp@0.34" },
      { agent: "Codex", meta: "Weekend project · feat/billing · 1 min", q: "wants to apply database migrations", cmd: "npx prisma migrate deploy" },
      { agent: "Claude Code", meta: "Acme API · settings-tabs · now", q: "your turn: delete the old classes?", cmd: "remove .s-grid classes from settings.css" },
    ],
    of: (a, b) => `${a} of ${b}`,
    allowed: (a) => `Allowed ${a}.`,
    denied: (a) => `Denied ${a}.`,
    clear: "All clear. No agent is waiting.",
  };

  /* Nav state + scroll-linked depth (one rAF per frame). */
  const nav = $(".nav");
  const stage = $("[data-hero-stage]");
  let ticking = false;
  const onScroll = () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => {
      const y = scrollY;
      nav && nav.classList.toggle("scrolled", y > 8);
      if (!reduce) {
        root.style.setProperty("--sy", Math.min(y, 6000).toFixed(0));
        if (stage) {
          const r = stage.getBoundingClientRect();
          const p = Math.min(1, Math.max(0, 1 - (r.top - innerHeight * 0.12) / (innerHeight * 0.6)));
          stage.style.setProperty("--p", p.toFixed(3));
        }
      }
      ticking = false;
    });
  };
  addEventListener("scroll", onScroll, { passive: true });
  addEventListener("resize", onScroll, { passive: true });
  onScroll();

  /* Reveal on scroll. */
  const once = new Map();
  const io = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      e.target.classList.add("in");
      const fn = once.get(e.target);
      if (fn) { once.delete(e.target); fn(); }
      if (!once.has(e.target)) io.unobserve(e.target);
    }
  }, { rootMargin: "0px 0px -8% 0px", threshold: 0.12 }) : null;
  const watch = (el, fn) => {
    if (!el) return;
    if (fn) once.set(el, fn);
    if (io) io.observe(el); else { el.classList.add("in"); fn && fn(); }
  };
  $$("[data-reveal]").forEach((el) => watch(el));

  /* Typed mini terminals in the hero tiles. */
  const typeTerm = async (el, speed) => {
    const lines = (el.dataset.type || "").split("|");
    el.textContent = "";
    for (const [n, line] of lines.entries()) {
      const s = document.createElement("span");
      if (n === 0) s.className = "t1";
      el.appendChild(s);
      if (reduce) { s.textContent = line; continue; }
      for (let i = 1; i <= line.length; i++) { s.textContent = line.slice(0, i); await wait(speed); }
      await wait(220);
    }
  };

  /* Hero loop: a request waits, gets allowed, the next agent asks. */
  const mock = $("[data-hero-mock]");
  const heroLoop = async () => {
    const terms = $$(".m-term", mock);
    terms.forEach((t, i) => setTimeout(() => typeTerm(t, 24), reduce ? 0 : 500 + i * 450));
    const req = $("[data-req]", mock), head = $("[data-m-head]", mock), yes = $("[data-req-yes]", mock);
    const badge = $("[data-m-badge]", mock), okText = $("[data-req-oktext]", mock);
    okText.textContent = T.ok;
    req.classList.add("waiting");
    if (reduce) return;
    const tiles = $$(".m-agent", mock);
    const setTile = (idx, waiting) => {
      const tile = tiles[idx]; if (!tile) return;
      const st = $(".m-st", tile);
      tile.classList.toggle("waiting", waiting);
      st.classList.toggle("m-st-wait", waiting);
      st.innerHTML = waiting ? `<i class="dia"></i>${T.waiting}` : `<i class="dot"></i>${idx === 1 ? 28 : 1} ${tr ? "dk" : "min"}`;
    };
    setTile(2, true);
    let k = 0;
    for (;;) {
      const cur = T.reqs[k % T.reqs.length];
      await wait(3400);
      if (document.hidden) { await wait(1000); continue; }
      yes.classList.add("press"); await wait(260); yes.classList.remove("press");
      req.classList.remove("waiting"); req.classList.add("ok");
      setTile(cur.tile, false);
      badge.classList.add("off");
      head.innerHTML = T.headClear;
      await wait(2800);
      k++;
      const next = T.reqs[k % T.reqs.length];
      req.classList.remove("ok");
      $("[data-req-agent]", mock).textContent = next.agent;
      $("[data-req-meta]", mock).textContent = next.meta;
      $("[data-req-cmd]", mock).textContent = next.cmd;
      req.animate && req.animate([{ transform: "translateY(10px) scale(.97)", opacity: 0 }, { transform: "none", opacity: 1 }], { duration: 520, easing: "cubic-bezier(.34,1.3,.64,1)" });
      req.classList.add("waiting");
      setTile(next.tile, true);
      badge.classList.remove("off");
      head.innerHTML = T.headWait;
    }
  };
  if (mock) watch(mock, heroLoop);

  /* Desk terminal: lines arrive one by one. */
  const tw = $("[data-term-loop]");
  if (tw && !reduce) {
    tw.classList.add("js");
    watch(tw, async () => {
      for (const p of $$("p", tw)) { p.classList.add("on"); await wait(380); }
    });
  }

  /* Browser: share switch, then the vault fills the password. */
  const share = $("[data-share]");
  if (share) {
    const vis = share.closest(".vis");
    const dots = $("[data-dots]", vis), pass = $("[data-pass]", vis), chip = $("[data-vault-chip]", vis);
    watch(vis, async () => {
      await wait(reduce ? 0 : 700); share.classList.add("on");
      await wait(reduce ? 0 : 900);
      for (let i = 1; i <= 12; i++) { dots.textContent = "•".repeat(i); if (!reduce) await wait(45); }
      pass.classList.add("filled"); chip.classList.add("on");
    });
  }

  /* Focus card demo (keyboard and screen reader friendly). */
  const fd = $("[data-fd]");
  if (fd) {
    const card = $("[data-fd-card]", fd), done = $("[data-fd-done]", fd), live = $("[data-fd-live]");
    const allow = $("[data-fd-allow]", fd), deny = $("[data-fd-deny]", fd);
    let i = 0, busy = false;
    const render = () => {
      const r = T.focus[i];
      $("[data-fd-agent]", fd).textContent = r.agent;
      $("[data-fd-meta]", fd).textContent = r.meta;
      $("[data-fd-q]", fd).textContent = r.q;
      $("[data-fd-cmd]", fd).textContent = r.cmd;
      $("[data-fd-count]", fd).textContent = T.of(i + 1, T.focus.length);
      fd.classList.toggle("last", i >= T.focus.length - 1);
    };
    const answer = async (yes) => {
      if (busy) return; busy = true;
      const r = T.focus[i];
      live.textContent = yes ? T.allowed(r.agent) : T.denied(r.agent);
      card.classList.add(yes ? "out-yes" : "out-no");
      await wait(reduce ? 120 : 380);
      card.classList.remove("out-yes", "out-no");
      i++;
      if (i >= T.focus.length) {
        card.hidden = true; fd.classList.add("empty"); done.hidden = false;
        live.textContent += " " + T.clear;
        $("[data-fd-reset]", fd).focus();
      } else {
        render(); card.classList.remove("enter"); void card.offsetWidth; card.classList.add("enter");
        allow.focus();
      }
      busy = false;
    };
    allow.addEventListener("click", () => answer(true));
    deny.addEventListener("click", () => answer(false));
    $("[data-fd-reset]", fd).addEventListener("click", () => {
      i = 0; render(); done.hidden = true; card.hidden = false; fd.classList.remove("empty");
      card.classList.remove("enter"); void card.offsetWidth; card.classList.add("enter"); allow.focus();
    });
    render();
  }
})();
