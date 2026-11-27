/* Builds a film from the spec render.py passes in, then shows any moment of it with seek(t).
   Every animation is a paused Web Animation whose delay is its absolute time in the film, so one
   currentTime per frame gives an exact, repeatable picture. */
(() => {
  const UI = {
    en: { work: 'The work', gate: 'Gate to move on', ai: 'AI proposes', code: 'Code decides', name: 'Sahachar', online: 'listening' },
    te: { work: 'చేయాల్సిన పని', gate: 'ముందుకు వెళ్ళే గేట్', ai: 'AI సూచిస్తుంది', code: 'కోడ్ నిర్ణయిస్తుంది', name: 'సహచర', online: 'వింటోంది' },
    hi: { work: 'करने का काम', gate: 'आगे बढ़ने की शर्त', ai: 'AI सुझाता है', code: 'कोड तय करता है', name: 'सहचर', online: 'सुन रहा है' },
  };
  const EASE = 'cubic-bezier(.2,.8,.2,1)';
  const KF = {
    fadeUp: [{ opacity: 0, transform: 'translateY(34px)' }, { opacity: 1, transform: 'none' }],
    fadeIn: [{ opacity: 0 }, { opacity: 1 }],
    fadeOut: [{ opacity: 1 }, { opacity: 0 }],
    pop: [{ opacity: 0, transform: 'scale(.82)' }, { opacity: 1, transform: 'scale(1.04)', offset: .65 }, { opacity: 1, transform: 'none' }],
    slideL: [{ opacity: 0, transform: 'translateX(-46px)' }, { opacity: 1, transform: 'none' }],
    slideR: [{ opacity: 0, transform: 'translateX(46px)' }, { opacity: 1, transform: 'none' }],
    growX: [{ transform: 'scaleX(0)' }, { transform: 'scaleX(1)' }],
    rise: [{ opacity: 0, transform: 'translateY(60px) scale(.96)' }, { opacity: 1, transform: 'none' }],
  };
  let S, L, ANIMS = [], SCENES = [], foot, prog, stage;

  const h = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
  const esc = s => String(s ?? '').replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  function anim(el, kind, at, dur = 0.7, o = {}) {
    const frames = Array.isArray(kind) ? kind : KF[kind];
    const a = el.animate(frames, { duration: dur * 1000, delay: Math.max(0, at) * 1000, fill: o.fill || 'both', easing: o.easing || EASE });
    a.pause(); ANIMS.push(a); return a;
  }
  function loop(el, frames, period, start = 0) {
    const a = el.animate(frames, { duration: period * 1000, delay: start * 1000, iterations: Infinity, easing: 'ease-in-out' });
    a.pause(); ANIMS.push(a); return a;
  }
  // when segment k of a scene is spoken; falls back to just after the scene starts
  const cue = (sc, k, early = 0.12) => (k != null && sc.cues[k] ? sc.cues[k].t - early : sc.start + 0.35);
  const ICON = {
    check: '<svg viewBox="0 0 40 40"><circle cx="20" cy="20" r="19" fill="#16794A"/><path d="M11 20.5l6 6 12-13" stroke="#fff" stroke-width="4.5" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    cross: '<svg viewBox="0 0 40 40"><circle cx="20" cy="20" r="19" fill="#FCE7E3"/><path d="M13 13l14 14M27 13L13 27" stroke="#C3261B" stroke-width="4.5" stroke-linecap="round"/></svg>',
    tick: '<svg viewBox="0 0 40 40"><circle cx="20" cy="20" r="19" fill="#FFC21A"/><path d="M11 20.5l6 6 12-13" stroke="#1A1611" stroke-width="4.5" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    form: '<svg viewBox="0 0 120 120"><rect x="22" y="12" width="76" height="96" rx="10" fill="#fff" stroke="#72695D" stroke-width="5"/><g stroke="#DDD5C6" stroke-width="7" stroke-linecap="round"><path d="M36 38h48M36 56h48M36 74h30"/></g><path d="M14 104L106 16" stroke="#C3261B" stroke-width="9" stroke-linecap="round"/></svg>',
    voice: '<svg viewBox="0 0 120 120"><circle cx="60" cy="60" r="56" fill="#1D3A8A"/><g stroke="#FFC21A" stroke-width="7" stroke-linecap="round"><path d="M30 52v16M42 40v40M54 30v60M66 44v32M78 36v48M90 52v16"/></g></svg>',
  };

  const JUNK = {
    book: '<svg viewBox="0 0 64 64"><rect x="10" y="6" width="44" height="52" rx="5" fill="#C3261B"/><rect x="16" y="6" width="4" height="52" fill="#8E1A12"/><rect x="26" y="18" width="20" height="5" rx="2" fill="#FFF6D9"/></svg>',
    chat: '<svg viewBox="0 0 64 64"><path d="M32 8c-13 0-24 9-24 21 0 5 2 9 5 13l-3 12 12-5c3 1 6 2 10 2 13 0 24-9 24-21S45 8 32 8z" fill="#16794A"/><g fill="#fff"><circle cx="22" cy="30" r="3.5"/><circle cx="32" cy="30" r="3.5"/><circle cx="42" cy="30" r="3.5"/></g></svg>',
    bill: '<svg viewBox="0 0 64 64"><path d="M14 6h36v52l-6-4-6 4-6-4-6 4-6-4-6 4z" fill="#1D3A8A"/><g stroke="#fff" stroke-width="4" stroke-linecap="round"><path d="M22 20h20M22 30h20M22 40h12"/></g></svg>',
    note: '<svg viewBox="0 0 64 64"><rect x="8" y="8" width="48" height="48" rx="4" fill="#FFC21A" transform="rotate(-4 32 32)"/><g stroke="#6B4A00" stroke-width="3.5" stroke-linecap="round"><path d="M18 26h26M18 36h20"/></g></svg>',
    calc: '<svg viewBox="0 0 64 64"><rect x="12" y="4" width="40" height="56" rx="7" fill="#1A1611"/><rect x="18" y="10" width="28" height="12" rx="2" fill="#E2F3E9"/><g fill="#FFC21A"><rect x="18" y="28" width="8" height="7" rx="2"/><rect x="28" y="28" width="8" height="7" rx="2"/><rect x="38" y="28" width="8" height="7" rx="2"/><rect x="18" y="39" width="8" height="7" rx="2"/><rect x="28" y="39" width="8" height="7" rx="2"/><rect x="38" y="39" width="8" height="16" rx="2"/><rect x="18" y="50" width="18" height="5" rx="2"/></g></svg>',
  };
  function companion(size, phase = 0) {
    const w = h('div', 'companion');
    w.style.width = w.style.height = size + 'px';
    w.innerHTML = S.symbol;
    const svg = w.querySelector('svg');
    svg.removeAttribute('width'); svg.removeAttribute('height');
    svg.querySelector('title')?.remove();
    const g = svg.querySelector('g');
    g.style.transformBox = 'fill-box'; g.style.transformOrigin = '50% 100%';
    loop(g, [{ transform: 'translateY(0) rotate(0deg)' }, { transform: 'translateY(-5px) rotate(-2.5deg)' }, { transform: 'translateY(0) rotate(0deg)' }], 3.2, phase);
    svg.querySelectorAll('circle').forEach(c => {
      c.style.transformBox = 'fill-box'; c.style.transformOrigin = 'center';
      loop(c, [{ transform: 'scaleY(1)' }, { transform: 'scaleY(1)', offset: .9 }, { transform: 'scaleY(.08)', offset: .935 }, { transform: 'scaleY(1)', offset: .97 }, { transform: 'scaleY(1)' }], 4.2, phase + 1.3);
    });
    return w;
  }
  const lockup = () => { const i = h('img', 'lockup'); i.src = S.brand + ({ te: 'sahachar-horizontal-te.svg', hi: 'sahachar-horizontal-hi.svg' }[S.lang] || 'sahachar-horizontal-en.svg'); i.alt = ''; return i; };
  function head(c, sc, withTitle = true) {
    if (sc.kicker) { const k = h('div', 'kicker', (sc.num ? `<b>${String(sc.num).padStart(2, '0')}</b>` : '') + esc(sc.kicker)); c.append(k); anim(k, 'fadeUp', sc.start + 0.1, 0.6); }
    if (withTitle && sc.title) { const t = h('h1', 'title', esc(sc.title)); c.append(t); anim(t, 'fadeUp', sc.start + 0.22, 0.8); }
    if (sc.sub) { const s = h('p', 'sub', esc(sc.sub)); c.append(s); anim(s, 'fadeUp', sc.sub_at != null ? cue(sc, sc.sub_at) : sc.start + 0.5, 0.7); }
  }
  const stagger = (els, t0, step = 0.13, kind = 'fadeUp', dur = 0.6) => els.forEach((e, i) => anim(e, kind, t0 + i * step, dur));

  /* ---------- scene builders ---------- */
  const B = {
    title(sc, c) {
      c.classList.add('center'); c.parentElement.classList.add('title-scene');
      const lk = lockup(); c.append(lk); anim(lk, 'pop', sc.start + 0.15, 0.9);
      const k = h('div', 'kicker', esc(sc.kicker)); c.append(k); anim(k, 'fadeUp', sc.start + 0.6, 0.6);
      const t = h('h1', 'title', esc(sc.title)); c.append(t); anim(t, 'fadeUp', sc.start + 0.75, 0.8);
      const s = h('p', 'sub', esc(sc.sub)); c.append(s); anim(s, 'fadeUp', sc.start + 1.0, 0.7);
    },
    close(sc, c) {
      c.classList.add('center'); c.parentElement.classList.add('close-scene');
      const lk = lockup(); c.append(lk); anim(lk, 'pop', sc.start + 0.2, 0.9);
      const t = h('div', 'tagline', esc(sc.line)); c.append(t); anim(t, 'fadeUp', cue(sc, 0) + 0.6, 0.8);
      if (sc.sub) { const s = h('div', 'close-sub', esc(sc.sub)); c.append(s); anim(s, 'fadeIn', cue(sc, 0) + 1.0, 0.8); }
      if (sc.cta) { const s = h('div', 'cta', esc(sc.cta)); c.append(s); anim(s, 'pop', cue(sc, 0) + 1.2, 0.7); }
    },
    statement(sc, c) {
      head(c, sc);
      if (sc.chips) {
        const box = h('div', 'chips'); c.append(box);
        sc.chips.forEach((ch, i) => { const e = h('span', 'chip', esc(ch.text)); box.append(e); anim(e, 'fadeUp', cue(sc, ch.at) + (i % 2) * 0.35, 0.6); });
      }
    },
    pair(sc, c) {
      head(c, sc);
      const box = h('div', 'cards2'); c.append(box);
      sc.cards.forEach(cd => {
        const e = h('div', `card2 ${cd.tone}`, `${ICON[cd.icon]}<div><h3>${esc(cd.h)}</h3><p>${esc(cd.p)}</p></div>`);
        box.append(e); anim(e, 'rise', cue(sc, cd.at) + 0.3, 0.8);
      });
    },
    product(sc, c) {
      const row = h('div', 'row'), col = h('div', 'col'); c.append(row); row.append(col);
      head(col, sc);
      const box = h('div', 'chips good'); col.append(box);
      sc.chips.forEach((ch, i) => { const e = h('span', 'chip', esc(ch.text)); box.append(e); anim(e, 'fadeUp', cue(sc, ch.at) + i * 0.32, 0.55); });
      const cmp = companion(400, 0.4); row.append(cmp); anim(cmp, 'pop', sc.start + 0.3, 0.9);
    },
    chat(sc, c) {
      c.parentElement.classList.add('chat-scene');
      if (!sc.nohead) head(c, sc);
      const phone = h('div', 'phone'), screen = h('div', 'screen'); phone.append(screen);
      const bar = h('div', 'bar'); bar.append(companion(60, 0.8));
      bar.append(h('div', '', `<strong>${UI[S.lang].name}</strong><span>${UI[S.lang].online}</span>`));
      screen.append(bar);
      const thread = h('div', 'thread'); screen.append(thread);
      if (S.format === 'portrait') c.append(phone); else c.parentElement.append(phone);
      anim(phone, 'slideR', sc.start + 0.2, 0.9);
      let ownerEnd = null;
      sc.bubbles.forEach(b => {
        const m = h('div', `msg ${b.who}`);
        if (b.who === 'owner' && !b.voice) {          // typed, or said while the narrator speaks
          const bub = h('div', 'bubble', `<div class="typed">${esc(b.text)}</div>`);
          m.append(bub);
          if (b.gloss) m.append(h('div', 'gloss', esc(b.gloss)));
          thread.append(m);
          const at = cue(sc, b.at) + (b.delay || 0);
          anim(m, 'fadeUp', at, 0.5);
          ownerEnd = at + 0.7;
        } else if (b.who === 'owner') {
          const seg = sc.cues[b.at];
          let bars = '';
          for (let i = 0; i < 30; i++) bars += `<i style="height:${18 + Math.round(Math.abs(Math.sin(i * 1.7) * 62 + Math.sin(i * .6) * 20))}%"></i>`;
          const bub = h('div', 'bubble', `<div class="vn"><div class="play"></div><div class="wave"><div class="bars">${bars}</div><div class="bars fill">${bars}</div></div><span class="dur">${esc(b.voice)}</span></div><div class="said">${esc(b.text)}</div>`);
          m.append(bub);
          if (b.gloss) m.append(h('div', 'gloss', esc(b.gloss)));
          thread.append(m);
          anim(m, 'fadeUp', seg.t - 0.45, 0.5);
          anim(bub.querySelector('.bars.fill'), [{ clipPath: 'inset(0 100% 0 0)' }, { clipPath: 'inset(0 0% 0 0)' }], seg.t, seg.d, { easing: 'linear' });
          ownerEnd = seg.t + seg.d;
        } else {
          const at = cue(sc, b.at, 0.2);
          if (ownerEnd != null && at - ownerEnd > 0.4) {
            const wrap = h('div'), typing = h('div', 'typing', '<i></i><i></i><i></i>');
            wrap.style.cssText = 'position:absolute;left:24px;'; wrap.append(typing);
            thread.style.position = 'relative'; thread.append(wrap);
            anim(typing, 'fadeIn', ownerEnd + 0.1, 0.25);
            anim(wrap, 'fadeOut', at - 0.05, 0.15, { fill: 'forwards' });
            typing.querySelectorAll('i').forEach((d, i) => loop(d, [{ transform: 'translateY(0)' }, { transform: 'translateY(-7px)' }, { transform: 'translateY(0)' }], 0.9, i * 0.15));
          }
          const lines = String(b.text).split('\n');
          const bub = h('div', 'bubble', `<span class="first">${esc(lines[0])}</span>${lines.length > 1 ? '\n' + esc(lines.slice(1).join('\n')) : ''}`);
          m.append(bub); thread.append(m);
          anim(m, 'fadeUp', at, 0.5);
          if (b.action) { const ac = h('div', 'act', esc(b.action)); m.append(ac); anim(ac, 'pop', at + 0.9, 0.5); }
          ownerEnd = null;
        }
      });
      if (sc.notes) {
        const box = h('div', 'notes'); c.append(box);
        sc.notes.forEach((n, i) => { const e = h('div', 'note', `<b>${i + 1}</b><span>${esc(n.text)}</span>`); box.append(e); anim(e, 'slideL', cue(sc, n.at) + 0.4 + (i === 2 ? 1.4 : 0), 0.6); });
      }
      if (sc.sample) { const s = h('div', 'sample', esc(sc.sample)); c.append(s); anim(s, 'fadeIn', sc.start + 1, 0.6); }
    },
    flow(sc, c) {
      head(c, sc);
      const br = h('div', 'brackets'); c.append(br);
      const steps = h('div', 'steps'); c.append(steps);
      sc.steps.forEach((st, i) => {
        if (i) { const a = h('div', 'arrow'); steps.append(a); anim(a, 'fadeIn', cue(sc, st.at) + (i % 2) * 0.4, 0.4); }
        const side = i < 2 ? 'ai' : 'code';
        const e = h('div', `step ${side}`, `<div class="n">${i + 1}</div><h3>${esc(st.h)}</h3><p>${esc(st.p)}</p>`);
        steps.append(e); anim(e, 'fadeUp', cue(sc, st.at) + (st.delay != null ? st.delay : (i === 1 || i === 4 ? 0.9 : 0)), 0.6);
      });
      SCENES.at(-1).after = () => {          // brackets need the laid-out step positions
        const cards = [...steps.querySelectorAll('.step')], x0 = steps.getBoundingClientRect().left;
        const mk = (cls, a, b, text, at) => {
          const r1 = cards[a].getBoundingClientRect(), r2 = cards[b].getBoundingClientRect();
          const e = h('div', `bracket ${cls}`, `<span>${esc(text)}</span>`);
          e.style.left = (r1.left - x0) + 'px'; e.style.width = (r2.right - r1.left) + 'px';
          br.append(e); anim(e, 'fadeIn', at, 0.6);
        };
        mk('ai', 0, 1, UI[S.lang].ai, cue(sc, sc.ai_at ?? 1) + (sc.ai_at != null ? 0.8 : 1.4));
        mk('code', 2, 4, UI[S.lang].code, cue(sc, sc.code_at ?? 2) + 0.8);
      };
      if (sc.banner) { const b = h('div', 'banner', esc(sc.banner.text)); c.append(b); anim(b, 'rise', cue(sc, sc.banner.at), 0.7); }
    },
    grid(sc, c) {
      head(c, sc);
      const g = h('div', 'grid' + (sc.cols ? ' c' + sc.cols : '')); c.append(g);
      const groups = {};
      sc.items.forEach(it => { const e = h('div', 'cell', `<h3>${esc(it.h)}</h3><p>${esc(it.p)}</p>${it.tag ? `<span class="tag">${esc(it.tag)}</span>` : ''}`); g.append(e); (groups[it.at] ||= []).push(e); });
      Object.entries(groups).forEach(([at, els]) => stagger(els, cue(sc, +at), Math.min(0.9, (sc.cues[+at]?.d || 3) / (els.length + 0.5))));
      if (sc.note) { const n = h('div', 'fine', esc(sc.note.text)); c.append(n); anim(n, 'fadeIn', cue(sc, sc.note.at) + 2.5, 0.6); }
    },
    pills(sc, c) {
      head(c, sc);
      const p = h('div', 'pills'); c.append(p);
      const els = sc.pills.map(x => { const e = h('span', 'pill', esc(x.text)); p.append(e); return e; });
      const seg = sc.cues[sc.pills[0].at];
      stagger(els, seg.t - 0.1, (seg.d - 0.4) / els.length, 'pop', 0.55);
      if (sc.line) { const l = h('div', 'line', esc(sc.line.text)); c.append(l); anim(l, 'fadeUp', cue(sc, sc.line.at), 0.7); }
    },
    compare(sc, c) {
      head(c, sc);
      const g = h('div', 'compare'); c.append(g);
      const side = (d, cls, icon) => {
        const e = h('div', `side ${cls}`, `<h3>${esc(d.label)}</h3><ul>${d.items.map(x => `<li>${ICON[icon]}<span>${esc(x)}</span></li>`).join('')}</ul>`);
        g.append(e); anim(e, 'fadeUp', cue(sc, d.at), 0.6);
        const seg = sc.cues[d.at];
        stagger([...e.querySelectorAll('li')], seg.t + 0.3, (seg.d - 0.6) / d.items.length, 'slideL', 0.5);
      };
      side(sc.before, 'before', 'cross');
      const ar = h('div', 'bigarrow'); g.append(ar); anim(ar, 'slideL', cue(sc, sc.after.at) - 0.2, 0.5);
      side(sc.after, 'after', 'check');
    },
    timeline(sc, c) {
      head(c, sc);
      const tl = h('div', 'tl'); c.append(tl);
      const spans = h('div', 'spans'); tl.append(spans);
      const track = h('div', 'track', '<div class="fill"></div>'); tl.append(track);
      const nodes = h('div', 'nodes'); tl.append(nodes);
      const t0 = cue(sc, sc.phase_at[0]);
      const grow = Math.min(3.2, Math.max(1.6, (sc.cues[sc.phase_at[0]]?.d || 3) * 0.8));
      sc.phases.forEach((p, i) => {
        const n = h('div', 'node', `<div class="o">${i + 1}</div><h4>${esc(p.name)}</h4><p>${esc(p.when)}</p>`);
        nodes.append(n);
        const at = sc.phase_at[i] === sc.phase_at[0] ? t0 + (i / 5) * grow : cue(sc, sc.phase_at[i]);
        anim(n, 'pop', at, 0.55);
      });
      const lastAt = sc.phase_at[5] === sc.phase_at[0] ? t0 + grow : cue(sc, sc.phase_at[5]);
      anim(track.firstChild, [{ transform: 'scaleX(0)' }, { transform: `scaleX(${5 / 6 - 1 / 12})`, offset: 0.999 }, { transform: `scaleX(${5 / 6 - 1 / 12})` }], t0, Math.max(0.3, (sc.phase_at[5] === sc.phase_at[0] ? grow * 0.8 : grow)), { easing: 'ease-out' });
      anim(track.firstChild, [{ transform: `scaleX(${5 / 6 - 1 / 12})` }, { transform: 'scaleX(1)' }], lastAt, 0.6, { fill: 'forwards' });
      sc.spans.forEach((s, i) => {
        const e = h('div', `span s${i}`, `<span>${esc(s.text)}</span>`);
        e.style.left = `calc(${s.from} * 100% / 6 + 12px)`; e.style.width = `calc(${s.to - s.from + 1} * 100% / 6 - 24px)`;
        spans.append(e);
        anim(e, 'fadeUp', (s.at === sc.phase_at[0] ? t0 + grow * 0.6 : cue(sc, s.at)) + 0.3, 0.6);
      });
      if (sc.line) { const l = h('div', 'line', esc(sc.line.text)); c.append(l); anim(l, 'fadeUp', cue(sc, sc.line.at), 0.6); }
    },
    phase(sc, c) {
      const strip = h('div', 'strip'); c.append(strip);
      sc.phases.forEach((p, i) => strip.append(h('span', i < sc.phase ? 'done' : i === sc.phase ? 'now' : '', esc(p.name))));
      anim(strip, 'fadeIn', sc.start + 0.05, 0.5);
      const k = h('div', 'kicker', esc(sc.kicker)); c.append(k); anim(k, 'fadeUp', sc.start + 0.1, 0.5);
      const row = h('div', 'phase-row'), left = h('div'), right = h('div'); row.append(left, right); c.append(row);
      row.style.marginTop = '34px';
      const p = sc.phases[sc.phase];
      const num = h('div', 'pnum', String(sc.phase + 1).padStart(2, '0')); left.append(num); anim(num, 'pop', sc.start + 0.15, 0.8);
      const nm = h('div', 'pname', esc(p.name)); left.append(nm); anim(nm, 'fadeUp', sc.start + 0.3, 0.7);
      const wh = h('div', 'when', esc(p.when)); left.append(wh); anim(wh, 'fadeUp', sc.start + 0.45, 0.6);
      const gl = h('div', 'goal', esc(sc.goal)); left.append(gl); anim(gl, 'fadeUp', sc.start + 0.6, 0.6);
      const lab = h('div', 'label', esc(UI[S.lang].work)); right.append(lab); anim(lab, 'fadeIn', cue(sc, 1) - 0.2, 0.4);
      const ul = h('ul', 'work'); right.append(ul);
      const lis = sc.work.map(w => { const li = h('li', '', `${ICON.tick}<span>${esc(w)}</span>`); ul.append(li); return li; });
      const seg = sc.cues[1];
      stagger(lis, seg.t, Math.max(0.5, (seg.d - 0.8) / lis.length), 'slideL', 0.55);
      const gate = h('div', 'gate', `<span class="label">${esc(UI[S.lang].gate)}</span><div>${esc(sc.gate)}</div>`); right.append(gate);
      anim(gate, 'rise', cue(sc, 2), 0.7);
      if (sc.note) { const n = h('div', 'pnote', esc(sc.note)); right.append(n); anim(n, 'fadeIn', cue(sc, 1) + 2.2, 0.6); }
    },
    points(sc, c) {
      head(c, sc);
      const g = h('div', 'points'); c.append(g);
      sc.points.forEach((p, i) => { const e = h('div', 'point', `<div class="n">${i + 1}</div><h3>${esc(p.h)}</h3><p>${esc(p.p)}</p>`); g.append(e); anim(e, 'rise', cue(sc, p.at), 0.7); });
    },
    /* ---------- added for the explainers and ads ---------- */
    hour(sc, c) {
      const strip = h('div', 'strip'); c.append(strip);
      sc.hours.forEach((x, i) => strip.append(h('span', i < sc.hour ? 'done' : i === sc.hour ? 'now' : '', esc(x))));
      anim(strip, 'fadeIn', sc.start + 0.05, 0.4);
      const t = h('div', 'pnum clock', esc(sc.time)); c.append(t); anim(t, 'pop', sc.start + 0.12, 0.7);
      const nm = h('div', 'pname', esc(sc.chapter)); c.append(nm); anim(nm, 'fadeUp', sc.start + 0.3, 0.6);
      if (sc.sub) { const s = h('p', 'sub', esc(sc.sub)); c.append(s); anim(s, 'fadeUp', sc.start + 0.5, 0.6); }
      sc.nohead = true; B.chat(sc, c);
    },
    clutter(sc, c) {
      head(c, sc);
      const area = h('div', 'mess'); c.append(area);
      const W = S.w - 280, spots = [[20, 30, -7], [430, 0, 4], [840, 40, -3], [1250, 10, 6], [130, 300, 3], [600, 330, -5], [1080, 290, 5]];
      const seg = sc.cues[0], fold = cue(sc, sc.fold_at);
      sc.items.forEach((it, i) => {
        const [x, y, r] = spots[i % spots.length];
        const e = h('div', 'junk ' + (it.icon || ''), `${JUNK[it.icon] || ''}<span>${esc(it.text)}</span>`);
        e.style.left = x + 'px'; e.style.top = y + 'px'; e.style.transform = `rotate(${r}deg)`;
        area.append(e);
        anim(e, [{ opacity: 0, transform: `translateY(40px) rotate(${r * 2}deg) scale(.9)` }, { opacity: 1, transform: `rotate(${r}deg)` }], seg.t + i * (seg.d / sc.items.length), 0.5);
        const dx = W / 2 - (x + 150), dy = 200 - (y + 60);
        anim(e, [{ opacity: 1, transform: `rotate(${r}deg)` }, { opacity: 0, transform: `translate(${dx}px, ${dy}px) rotate(0deg) scale(.2)` }], fold + i * 0.06, 0.8, { fill: 'forwards', easing: 'cubic-bezier(.6,0,.3,1)' });
      });
      if (sc.reply) {
        const ph = h('div', 'phone mini'), scr = h('div', 'screen');
        const bar = h('div', 'bar'); bar.append(companion(56, 1.1));
        bar.append(h('div', '', `<strong>${UI[S.lang].name}</strong><span>${UI[S.lang].online}</span>`));
        const th = h('div', 'thread'); th.append(h('div', 'msg bot', `<div class="bubble"><span class="first">${esc(sc.reply)}</span></div>`));
        scr.append(bar, th); ph.append(scr); area.append(ph);
        anim(ph, 'pop', fold + 0.75, 0.8);
      }
    },
    parse(sc, c) {
      head(c, sc);
      const said = h('div', 'saidbig', `<div class="play"></div><span>${esc(sc.said)}</span>`); c.append(said);
      anim(said, 'fadeUp', cue(sc, 0) + 0.2, 0.6);
      const row = h('div', 'tags'); c.append(row);
      const seg = sc.cues[0];
      sc.tags.forEach((tg, i) => {
        const e = h('div', 'ptag', `<span class="label">${esc(tg.k)}</span><b>${esc(tg.v)}</b>`); row.append(e);
        anim(e, 'rise', seg.t + 1 + i * Math.max(0.4, (seg.d - 1.2) / sc.tags.length), 0.55);
      });
      if (sc.note) { const n = h('div', 'line', esc(sc.note.text)); c.append(n); anim(n, 'fadeUp', cue(sc, sc.note.at), 0.6); }
    },
    card(sc, c) {
      head(c, sc);
      const lines = String(sc.text).split('\n');
      const e = h('div', 'bigcard', `<div class="who"></div><div class="txt"><span class="first">${esc(lines[0])}</span>${lines.length > 1 ? '\n' + esc(lines.slice(1).join('\n')) : ''}</div>`);
      const who = e.querySelector('.who'); who.append(companion(54, 0.5)); who.append(h('b', '', esc(UI[S.lang].name)));
      c.append(e); anim(e, 'rise', cue(sc, sc.at || 0) + 0.3, 0.7);
    },
    shutter(sc, c) {
      c.classList.add('center'); c.parentElement.classList.add('shutter-scene');
      const panel = h('div', 'shop', `<div class="clocktime">${esc(sc.time)}</div><div class="shopname">${esc(sc.shop)}</div><div class="roll"></div>`);
      c.append(panel); anim(panel, 'fadeIn', sc.start + 0.05, 0.5);
      anim(panel.querySelector('.roll'), [{ transform: 'translateY(-101%)' }, { transform: 'translateY(0)' }], cue(sc, 0) + 0.3, 1.8, { easing: 'cubic-bezier(.45,0,.2,1)' });
      if (sc.title) { const t = h('h1', 'title', esc(sc.title)); c.append(t); anim(t, 'fadeUp', cue(sc, 0) + 1.9, 0.6); }
    },
    khata(sc, c) {
      const t = h('h1', 'title', esc(sc.title)); c.append(t); anim(t, 'fadeUp', sc.start + 0.15, 0.6);
      const book = h('div', 'ledger'); c.append(book); anim(book, 'rise', sc.start + 0.35, 0.8);
      const seg = sc.cues[0];
      sc.entries.forEach((en, i) => { const e = h('div', 'entry', `<span>${esc(en[0])}</span><b>${esc(en[1])}</b>`); book.append(e); anim(e, 'fadeIn', seg.t + 0.6 + i * 0.55, 0.5); });
    },
    art(sc, c) {                       // a drawn scene (art.js); the content box becomes its canvas
      c.className = 'content artroot'; c.parentElement.classList.add('art-scene');
      window.ART[sc.art](sc, c);
    },
    /* portrait (ad) */
    lines(sc, c) {
      const box = h('div', 'adlines'); c.append(box);
      sc.lines.forEach(l => { const e = h('div', '', esc(l.text)); box.append(e); anim(e, 'fadeUp', cue(sc, l.at, 0.05), 0.55); });
    },
    stack(sc, c) {
      const t = h('h1', 'title', esc(sc.title)); c.append(t); anim(t, 'fadeUp', sc.start + 0.1, 0.6);
      const box = h('div', 'stackchips'); c.append(box);
      const seg = sc.cues[0];
      sc.chips.forEach((ch, i) => { const e = h('span', 'pill', esc(ch.text)); box.append(e); anim(e, 'slideL', seg.t + i * (seg.d / sc.chips.length), 0.45); });
      if (sc.line) { const l = h('div', 'line', esc(sc.line.text)); c.append(l); anim(l, 'fadeUp', cue(sc, sc.line.at), 0.6); }
    },
  };

  window.FILMKIT = { anim, loop, cue, companion, chat: (sc, el) => B.chat(sc, el) };

  /* ---------- build and seek ---------- */
  window.build = async spec => {
    S = spec; L = UI[spec.lang];
    stage = document.getElementById('stage');
    stage.className = `${spec.lang} ${spec.format}`;
    stage.style.width = spec.w + 'px'; stage.style.height = spec.h + 'px';
    document.documentElement.lang = spec.lang;
    const sun = h('div', 'sun'), dot = h('div', 'dot'); stage.append(sun, dot);
    loop(sun, [{ transform: 'translate(0,0) scale(1)' }, { transform: 'translate(-30px,24px) scale(1.04)' }, { transform: 'translate(0,0) scale(1)' }], 16);
    loop(dot, [{ transform: 'translate(0,0)' }, { transform: 'translate(-18px,14px)' }, { transform: 'translate(0,0)' }], 9);
    spec.scenes.forEach((sc, i) => {
      const el = h('section', 'scene' + (sc.dark ? ' dark' : '')), c = h('div', 'content');
      el.append(c); stage.append(el);
      SCENES.push({ el, sc, i });
      (B[sc.kind] || B.statement)(sc, c);
      anim(c, [{ transform: 'scale(1)' }, { transform: 'scale(1.018)' }], sc.start, Math.max(0.5, sc.end - sc.start + 0.4), { easing: 'linear' });
    });
    if (spec.format === 'landscape') {
      foot = h('div', '', ''); foot.id = 'foot';
      foot.append(companion(46, 2.1));
      foot.append(h('span', 'name', esc(spec.foot)));
      foot.append(h('span', 'stamp', ''));
      foot.append(h('span', 'count', ''));
      stage.append(foot);
    }
    prog = h('div'); prog.id = 'prog'; stage.append(prog);
    const sample = 'Sahachar సహచర ₹900 0123456789';
    await Promise.all(['800 40px "Baloo 2"', '700 40px "Baloo 2"', '800 40px "Baloo Tammudu 2"', '700 40px "Baloo Tammudu 2"',
      '400 30px Hind', '500 30px Hind', '600 30px Hind', '400 30px "Hind Guntur"', '500 30px "Hind Guntur"', '600 30px "Hind Guntur"']
      .map(f => document.fonts.load(f, sample).catch(() => null)));
    await document.fonts.ready;
    await Promise.all([...stage.querySelectorAll('img')].map(i => i.decode().catch(() => null)));
    // show everything once so layout-dependent pieces can measure, then run them
    SCENES.forEach(s => { s.el.style.visibility = 'visible'; });
    SCENES.forEach(s => s.after && s.after());
    window.seek(0);
    window.ready = true;
  };

  const FADE = 0.3;
  window.seek = t => {
    let best = null, bestA = -1, footA = 0;
    for (const s of SCENES) {
      const { start, end } = s.sc;
      let a = 1;
      if (s.i > 0) a = Math.min(a, (t - start + FADE) / (2 * FADE));
      if (s.i < SCENES.length - 1) a = Math.min(a, (end + FADE - t) / (2 * FADE));
      a = Math.max(0, Math.min(1, a));
      s.el.style.visibility = a > 0 ? 'visible' : 'hidden';
      s.el.style.opacity = a;
      if (a > bestA) { bestA = a; best = s; }
      if (s.sc.num) footA += a;
    }
    for (const a of ANIMS) a.currentTime = t * 1000;
    if (foot) {
      foot.style.opacity = Math.min(1, footA);
      foot.classList.toggle('dark', !!best.sc.dark);
      const st = foot.querySelector('.stamp');
      st.textContent = best.sc.stamp || ''; st.style.display = best.sc.stamp ? '' : 'none';
      foot.querySelector('.count').textContent = best.sc.num ? `${String(best.sc.num).padStart(2, '0')} / ${String(S.count).padStart(2, '0')}` : '';
    }
    prog.style.transform = `scaleX(${Math.min(1, t / S.total)})`;
  };
})();
