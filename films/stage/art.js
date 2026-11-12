/* Drawn scenes for the films: a Telugu shop owner's night, in a cinematic illustrated style.
   Each scene is one SVG (1080×1920) plus optional HTML layers, animated with the stage's own timeline helpers
   (window.FILMKIT), so every frame stays exact and repeatable. Names and figures are samples. */
(() => {
  let N = 0;
  const C = { skin: '#9A5F3F', skinD: '#77452E', hair: '#15100D', shirt: '#4F77A8', shirtD: '#3B5E8A', pant: '#383B45', shoe: '#221811' };
  const mir = d => d.replace(/(-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)/g, (m, x, y) => `${+(400 - x).toFixed(1)} ${y}`);
  const svg = (inner, defs = '') => `<svg viewBox="0 0 1080 1920" xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="xMidYMid slice"><defs>${defs}</defs>${inner}</svg>`;

  /* ---------- people (front view: 400 wide, 1000 tall, head centre 200,182) ---------- */
  function arm(p, side, o) {
    const sl = 'M100 332 Q76 346 74 432 L122 438 Q124 372 134 346 Z';
    const fa = 'M78 430 L76 560 Q80 586 98 588 Q116 586 118 560 L120 434 Z';
    const f = side === 'L' ? d => d : mir, hx = side === 'L' ? 97 : 303;
    return `<g id="${p}arm${side}"><path d="${f(sl)}" fill="${o.shirt}"/><path d="${f(fa)}" fill="${o.skin}"/><ellipse cx="${hx}" cy="592" rx="20" ry="24" fill="${o.skin}"/></g>`;
  }
  function hair(o) {
    if (o.style === 'bun') return `<path d="M124 210 Q114 84 200 82 Q286 84 276 210 Q270 140 240 120 Q200 108 160 120 Q130 140 124 210 Z" fill="${o.hairC}"/>`;
    if (o.style === 'plaits') return `<path d="M128 214 Q118 300 132 380" stroke="${o.hairC}" stroke-width="26" fill="none" stroke-linecap="round"/><path d="M272 214 Q282 300 268 380" stroke="${o.hairC}" stroke-width="26" fill="none" stroke-linecap="round"/><circle cx="132" cy="384" r="14" fill="#C3261B"/><circle cx="268" cy="384" r="14" fill="#C3261B"/><path d="M124 200 Q116 86 200 84 Q284 86 276 200 Q268 136 236 120 Q200 132 164 120 Q132 136 124 200 Z" fill="${o.hairC}"/>`;
    return `<path d="M128 174 Q122 88 200 84 Q278 88 272 174 Q262 126 232 116 Q200 130 168 116 Q138 126 128 174 Z" fill="${o.hairC}"/><path d="M262 140 Q270 160 270 176 L264 170 Z" fill="#6B625B" opacity=".7"/>`;
  }
  function person(p, opt = {}) {
    const o = { skin: C.skin, skinD: C.skinD, shirt: C.shirt, shirtD: C.shirtD, hairC: C.hair, style: 'short', ...opt };
    const legs = o.seated ? '' : `<path d="M128 585 L122 935 L192 935 L198 600 Z" fill="${o.pant || C.pant}"/><path d="${mir('M128 585 L122 935 L192 935 L198 600 Z')}" fill="${o.pant || C.pant}"/>
      <path d="M108 930 L196 930 L198 962 L100 962 Q100 940 108 930 Z" fill="${C.shoe}"/><path d="${mir('M108 930 L196 930 L198 962 L100 962 Q100 940 108 930 Z')}" fill="${C.shoe}"/>`;
    let torso = `<path d="M98 332 Q108 290 160 280 L240 280 Q292 290 302 332 L292 600 Q200 616 108 600 Z" fill="${o.shirt}"/>`;
    if (o.frock) torso += `<path d="M112 470 L60 760 Q200 800 340 760 L288 470 Z" fill="${o.shirt}"/><path d="M60 760 Q200 800 340 760" stroke="${o.shirtD}" stroke-width="14" fill="none"/>`;
    else if (o.sari) torso += `<path d="M228 282 L300 332 L176 612 L108 600 Z" fill="${o.sari}"/><path d="M228 282 L300 332 L176 612" stroke="#E2B13C" stroke-width="12" fill="none"/>`;
    else torso += `<path d="M170 280 L200 340 L230 280 Z" fill="${o.shirtD}"/><path d="M200 340 L200 596" stroke="${o.shirtD}" stroke-width="4"/><rect x="224" y="380" width="44" height="46" rx="4" fill="none" stroke="${o.shirtD}" stroke-width="4"/>`;
    const face = `<g id="${p}eyes"><ellipse cx="175" cy="182" rx="11" ry="7.5" fill="#F4EFE6"/><circle cx="176" cy="182" r="5.5" fill="#1A1611"/><ellipse cx="225" cy="182" rx="11" ry="7.5" fill="#F4EFE6"/><circle cx="224" cy="182" r="5.5" fill="#1A1611"/></g>
      <path d="M158 160 Q174 151 190 158" stroke="${o.hairC}" stroke-width="7" fill="none" stroke-linecap="round"/><path d="M210 158 Q226 151 242 160" stroke="${o.hairC}" stroke-width="7" fill="none" stroke-linecap="round"/>
      <path d="M200 186 Q194 208 190 214 Q200 220 210 214" stroke="${o.skinD}" stroke-width="4.5" fill="none" stroke-linecap="round"/>
      ${o.moustache ? `<path d="M172 228 Q187 217 200 223 Q213 217 228 228 Q214 238 200 232 Q186 238 172 228 Z" fill="${o.hairC}"/>` : ''}
      ${o.bindi ? `<circle cx="200" cy="146" r="6" fill="#C3261B"/>` : ''}
      ${o.talk ? `<ellipse id="${p}mouth" cx="200" cy="246" rx="13" ry="3.6" fill="#5A2A20"/>` : `<path d="M182 242 Q200 258 218 242" stroke="#5A2A20" stroke-width="5" fill="none" stroke-linecap="round"/>`}`;
    return `<g id="${p}">${legs}${torso}<path d="M176 242 L224 242 L228 292 L172 292 Z" fill="${o.skinD}"/>
      ${o.noArmL ? '' : arm(p, 'L', o)}${o.noArmR ? '' : arm(p, 'R', o)}
      ${o.style === 'bun' ? `<circle cx="200" cy="84" r="40" fill="${o.hairC}"/>` : ''}
      <ellipse cx="131" cy="196" rx="14" ry="22" fill="${o.skinD}"/><ellipse cx="269" cy="196" rx="14" ry="22" fill="${o.skinD}"/>
      <ellipse cx="200" cy="182" rx="70" ry="86" fill="${o.skin}"/>${hair(o)}${face}${o.extra || ''}</g>`;
  }
  function back(p, o = {}) {      // the same man seen from behind, arms hanging so each can be raised
    const shirt = o.shirt || C.shirt;
    return `<g id="${p}"><path d="M128 585 L122 935 L192 935 L198 600 Z" fill="${C.pant}"/><path d="${mir('M128 585 L122 935 L192 935 L198 600 Z')}" fill="${C.pant}"/>
      <path d="M108 930 L196 930 L198 962 L100 962 Q100 940 108 930 Z" fill="${C.shoe}"/><path d="${mir('M108 930 L196 930 L198 962 L100 962 Q100 940 108 930 Z')}" fill="${C.shoe}"/>
      <path d="M98 332 Q108 290 160 280 L240 280 Q292 290 302 332 L292 600 Q200 616 108 600 Z" fill="${shirt}"/><path d="M200 300 L200 590" stroke="${C.shirtD}" stroke-width="3" opacity=".5"/>
      <path d="M176 242 L224 242 L228 292 L172 292 Z" fill="${C.skinD}"/>${arm(p, 'L', { shirt, skin: C.skin })}${arm(p, 'R', { shirt, skin: C.skin })}
      <ellipse cx="131" cy="196" rx="14" ry="22" fill="${C.skinD}"/><ellipse cx="269" cy="196" rx="14" ry="22" fill="${C.skinD}"/>
      <ellipse cx="200" cy="182" rx="70" ry="86" fill="${C.skinD}"/><path d="M130 196 Q118 88 200 84 Q282 88 270 196 Q262 246 200 252 Q138 246 130 196 Z" fill="${C.hair}"/></g>`;
  }

  /* ---------- helpers ---------- */
  function kit() { return window.FILMKIT; }
  const pivot = (el, x = '50%', y = '4%') => { el.style.transformBox = 'fill-box'; el.style.transformOrigin = `${x} ${y}`; return el; };
  function rot(el, a, b, at, dur, easing = 'cubic-bezier(.45,0,.25,1)') { return kit().anim(el, [{ transform: `rotate(${a}deg)` }, { transform: `rotate(${b}deg)` }], at, dur, { easing }); }
  function blink(el, phase = 0) { pivot(el, '50%', '50%'); kit().loop(el, [{ transform: 'scaleY(1)' }, { transform: 'scaleY(1)', offset: .9 }, { transform: 'scaleY(.1)', offset: .94 }, { transform: 'scaleY(1)', offset: .98 }, { transform: 'scaleY(1)' }], 3.7, phase); }
  function talk(el, t, d) {
    pivot(el, '50%', '50%');
    const n = Math.max(2, Math.round(d / 0.14)), fr = [];
    for (let i = 0; i <= n; i++) fr.push({ transform: `scaleY(${i === n ? 1 : (i % 2 ? 2.2 + (i % 3) * 0.5 : 1)})` });
    kit().anim(el, fr, t, d, { easing: 'linear' });
  }
  function layer(root, html) { const d = document.createElement('div'); d.className = 'layer'; d.innerHTML = html; root.append(d); return d; }
  function film(root) {          // grain and vignette over every drawn scene
    const v = document.createElement('div'); v.className = 'vignette'; root.append(v);
    const g = document.createElement('div'); g.className = 'grain'; root.append(g);
    kit().loop(g, [{ transform: 'translate(0,0)' }, { transform: 'translate(-37px,23px)' }, { transform: 'translate(19px,-41px)' }, { transform: 'translate(-11px,9px)' }], 0.36, 0);
  }
  function chip(root, text, at) { const c = document.createElement('div'); c.className = 'timechip'; c.innerHTML = `<i></i>${text}`; root.append(c); kit().anim(c, 'fadeUp', at, 0.6); }
  const q = (root, id) => root.querySelector('#' + id);

  const NIGHT = `<linearGradient id="NIGHTSKY" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#070D24"/><stop offset=".55" stop-color="#18264D"/><stop offset="1" stop-color="#2A2440"/></linearGradient>
    <radialGradient id="LAMP"><stop offset="0" stop-color="#FFD98A" stop-opacity=".85"/><stop offset=".35" stop-color="#FFC56A" stop-opacity=".35"/><stop offset="1" stop-color="#FFC56A" stop-opacity="0"/></radialGradient>
    <radialGradient id="MOON"><stop offset=".55" stop-color="#F6EFD9"/><stop offset=".62" stop-color="#F6EFD9" stop-opacity=".25"/><stop offset="1" stop-color="#F6EFD9" stop-opacity="0"/></radialGradient>`;
  const stars = () => [[120, 140], [300, 90], [520, 180], [700, 70], [980, 150], [420, 300], [80, 380], [620, 330], [1010, 400], [240, 460]]
    .map(([x, y], i) => `<circle cx="${x}" cy="${y}" r="${i % 3 ? 2.4 : 3.4}" fill="#FFF6D9" opacity="${0.5 + (i % 4) * 0.12}"/>`).join('');
  const jars = (y, k) => { let s = ''; const cols = ['#B33A2A', '#D9822B', '#5D7A2C', '#E3B23C', '#8E2F4E', '#C2552B'];
    for (let i = 0; i < 9; i++) { const x = 190 + i * 80; const c = cols[(i + k) % cols.length];
      s += `<rect x="${x}" y="${y - 96}" width="58" height="92" rx="14" fill="${c}"/><rect x="${x + 6}" y="${y - 112}" width="46" height="20" rx="5" fill="#3A3A3A"/><rect x="${x + 10}" y="${y - 70}" width="38" height="30" rx="4" fill="#FFF1C4" opacity=".85"/>`; }
    return s; };

  window.ART = {
    /* 1. ten at night: the owner pulls the shutter down */
    shopNight(sc, root) {
      const p = 'sn' + (N++), K = kit();
      const t0 = K.cue(sc, 0), pull = t0 + 0.7, dur = 2.3;
      layer(root, svg(`
        <rect width="1080" height="1920" fill="url(#NIGHTSKY)"/>${stars()}<circle cx="860" cy="250" r="120" fill="url(#MOON)"/>
        <path d="M0 520 L0 300 L150 300 L150 360 L260 360 L260 250 L400 250 L400 330 L520 330 L520 220 L700 220 L700 320 L820 320 L820 280 L1080 280 L1080 520 Z" fill="#0E1530"/>
        ${[[60, 330], [190, 390], [300, 280], [560, 260], [600, 330], [740, 350], [900, 310], [990, 360]].map(([x, y]) => `<rect x="${x}" y="${y}" width="26" height="34" rx="3" fill="#F6C35B" opacity=".55"/>`).join('')}
        <rect x="40" y="500" width="1000" height="940" fill="#4A3427"/><rect x="40" y="500" width="1000" height="40" fill="#3A281E"/>
        <rect x="150" y="580" width="780" height="110" rx="10" fill="#A42319"/><text x="540" y="658" text-anchor="middle" font-family="Baloo 2, Baloo Tammudu 2" font-weight="800" font-size="70" fill="#FFF6D9">${sc.shop}</text>
        <g id="${p}open"><rect x="150" y="720" width="780" height="700" fill="#F6B95A"/><rect x="150" y="720" width="780" height="700" fill="url(#${p}warm)"/>
          ${[880, 1040, 1200].map((y, i) => `<rect x="160" y="${y}" width="760" height="16" fill="#7A4E2C"/>${jars(y, i)}`).join('')}
          <rect x="150" y="1300" width="780" height="120" fill="#8A5A34"/><rect x="150" y="1300" width="780" height="14" fill="#A87244"/></g>
        <g clip-path="url(#${p}clip)"><g id="${p}shutter"><rect x="150" y="720" width="780" height="700" fill="url(#${p}stripes)"/><rect x="150" y="1392" width="780" height="28" fill="#4E545B"/><rect x="510" y="1380" width="60" height="22" rx="6" fill="#2B2F34"/></g></g>
        <path id="${p}spill" d="M150 1420 L930 1420 L1080 1920 L0 1920 Z" fill="url(#${p}spillg)"/>
        <rect x="0" y="1420" width="1080" height="500" fill="#1E1F27" opacity=".92"/><rect x="0" y="1420" width="1080" height="10" fill="#34353F"/>
        <path id="${p}spill2" d="M150 1430 L930 1430 L1080 1920 L0 1920 Z" fill="url(#${p}spillg)" opacity=".7"/>
        <rect x="62" y="380" width="18" height="1500" fill="#23262F"/><path d="M71 392 Q110 360 170 380" stroke="#23262F" stroke-width="14" fill="none"/><rect x="150" y="378" width="56" height="22" rx="6" fill="#2C2F38"/>
        <circle id="${p}glow" cx="178" cy="420" r="360" fill="url(#LAMP)"/>
        <g transform="translate(330 860) scale(.95)">${back(p + 'm')}</g>
        <rect id="${p}lock" x="520" y="1352" width="40" height="44" rx="8" fill="#C9A227" stroke="#7A6215" stroke-width="5"/>`,
        NIGHT + `<clipPath id="${p}clip"><rect x="150" y="720" width="780" height="700"/></clipPath>
          <pattern id="${p}stripes" width="20" height="34" patternUnits="userSpaceOnUse"><rect width="20" height="34" fill="#8D949C"/><rect y="26" width="20" height="5" fill="#6B7178"/><rect y="31" width="20" height="3" fill="#A9AFB6"/></pattern>
          <radialGradient id="${p}warm" cx=".5" cy=".3"><stop offset="0" stop-color="#FFE7B0" stop-opacity=".9"/><stop offset="1" stop-color="#E28F3A" stop-opacity=".2"/></radialGradient>
          <linearGradient id="${p}spillg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFC56A" stop-opacity=".55"/><stop offset="1" stop-color="#FFC56A" stop-opacity="0"/></linearGradient>`));
      const shutter = q(root, p + 'shutter'), armR = pivot(q(root, p + 'marmR')), armL = pivot(q(root, p + 'marmL'));
      // the shutter starts half down; he reaches up, takes the handle and brings it to the ground
      K.anim(shutter, [{ transform: 'translateY(-470px)' }, { transform: 'translateY(-470px)', offset: .01 }, { transform: 'translateY(0)' }], pull, dur, { easing: 'cubic-bezier(.5,0,.25,1)' });
      rot(armR, 0, -172, sc.start + 0.2, 0.7);
      rot(armR, -172, -8, pull, dur, 'cubic-bezier(.5,0,.25,1)');
      rot(armL, 0, 10, pull + 0.4, 1.2);
      for (const id of ['spill', 'spill2']) K.anim(q(root, p + id), [{ opacity: 1 }, { opacity: 0.08 }], pull, dur, { easing: 'ease-in' });
      K.anim(q(root, p + 'open'), [{ filter: 'brightness(1)' }, { filter: 'brightness(.55)' }], pull, dur);
      K.anim(q(root, p + 'lock'), 'pop', pull + dur + 0.3, 0.5);
      K.loop(q(root, p + 'glow'), [{ opacity: 1 }, { opacity: .86, offset: .5 }, { opacity: 1 }], 2.6, 0);
      K.anim(root.querySelector('svg'), [{ transform: 'scale(1.0)' }, { transform: 'scale(1.06)' }], sc.start, sc.end - sc.start + 0.5, { easing: 'linear' });
      chip(root, sc.time, sc.start + 0.4); film(root);
    },

    /* 2. under the street lamp he asks his question; then the answer arrives on the phone in his hand */
    phoneTalk(sc, root) {
      const p = 'pt' + (N++), K = kit();
      const ask = sc.cues[1], swap = K.cue(sc, 2) - 0.35;
      const handPhone = `<g id="${p}hand"><path d="M100 332 Q72 350 66 440 L112 452 Q118 380 132 346 Z" fill="${C.shirt}"/>
          <path d="M90 446 L84 512 L142 372" stroke="${C.skin}" stroke-width="40" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
          <g transform="rotate(-10 144 306)"><rect x="112" y="240" width="64" height="132" rx="12" fill="#111"/><rect x="118" y="248" width="52" height="112" rx="8" fill="#9FD3FF" opacity=".9"/></g>
          <ellipse cx="144" cy="362" rx="26" ry="24" fill="${C.skin}"/></g>`;
      const a = layer(root, svg(`
        <rect width="1080" height="1920" fill="url(#${p}shut)"/><rect width="1080" height="1920" fill="#0B1022" opacity=".55"/>
        <circle cx="900" cy="230" r="520" fill="url(#LAMP)"/>
        <g transform="translate(150 360) scale(1.95)">${person(p + 'm', { moustache: true, talk: true, noArmL: true, extra: handPhone })}</g>
        <circle id="${p}screen" cx="430" cy="840" r="300" fill="url(#${p}blue)"/>`,
        NIGHT + `<pattern id="${p}shut" width="40" height="54" patternUnits="userSpaceOnUse"><rect width="40" height="54" fill="#4B5058"/><rect y="44" width="40" height="7" fill="#3A3E45"/></pattern>
          <radialGradient id="${p}blue"><stop offset="0" stop-color="#9FD3FF" stop-opacity=".38"/><stop offset="1" stop-color="#9FD3FF" stop-opacity="0"/></radialGradient>`));
      blink(q(root, p + 'meyes'), 0.8);
      talk(q(root, p + 'mmouth'), ask.t, ask.d);
      K.anim(q(root, p + 'hand'), [{ transform: 'translateY(160px) rotate(10deg)' }, { transform: 'none' }], sc.start + 0.15, 0.9);
      K.loop(q(root, p + 'screen'), [{ opacity: .7 }, { opacity: 1 }, { opacity: .7 }], 1.4, 0);
      K.anim(a.querySelector('svg'), [{ transform: 'scale(1)' }, { transform: 'scale(1.07) translateY(30px)' }], sc.start, swap - sc.start + 0.5, { easing: 'linear' });
      K.anim(a, [{ opacity: 1 }, { opacity: 0 }], swap, 0.4, { fill: 'forwards' });
      // close-up: the phone in his hand, the chat on its screen
      const b = layer(root, svg(`<rect width="1080" height="1920" fill="#0D1226"/>
          ${[[140, 300, 90, '#FFC56A'], [920, 520, 120, '#FFB347'], [200, 1500, 140, '#F6C35B'], [880, 1650, 100, '#9FD3FF'], [520, 160, 70, '#FFD98A']].map(([x, y, r, c]) => `<circle cx="${x}" cy="${y}" r="${r}" fill="${c}" opacity=".22" filter="url(#${p}blur)"/>`).join('')}
          <rect x="176" y="250" width="728" height="1440" rx="84" fill="#0A0A0C"/><rect x="190" y="264" width="700" height="1412" rx="74" fill="#1A1A1E"/>
          <path d="M120 1900 Q110 1640 210 1560 L330 1600 Q300 1760 330 1920 Z" fill="${C.skin}"/><path d="M780 1920 Q820 1700 930 1660 L990 1740 Q900 1800 900 1920 Z" fill="${C.skin}"/>`,
        `<filter id="${p}blur"><feGaussianBlur stdDeviation="30"/></filter>`));
      const holder = document.createElement('div'); holder.className = 'artphone'; b.append(holder);
      K.chat({ ...sc, nohead: true, title: null, sample: null }, holder);
      b.insertAdjacentHTML('beforeend', svg(`<path d="M150 1150 Q120 1100 150 1050 Q200 1030 228 1080 L232 1230 Q200 1260 170 1230 Z" fill="${C.skin}"/>
          ${[1180, 1290, 1400].map(y => `<path d="M930 ${y} Q976 ${y - 6} 980 ${y + 40} Q978 ${y + 86} 930 ${y + 92} L880 ${y + 86} L880 ${y + 6} Z" fill="${C.skin}"/><path d="M900 ${y + 10} Q930 ${y + 46} 900 ${y + 82}" stroke="${C.skinD}" stroke-width="5" fill="none"/>`).join('')}`));
      K.anim(b, [{ opacity: 0, transform: 'scale(1.06)' }, { opacity: 1, transform: 'scale(1)' }], swap, 0.5);
      film(root);
    },

    /* 3. the ride home, then dinner with the family */
    rideHome(sc, root) {
      const p = 'rh' + (N++), K = kit();
      const swap = K.cue(sc, 1) - 0.35;
      let city = '', lamps = '', dashes = '';
      for (let i = 0; i < 2; i++) {
        const o = i * 1080;
        city += `<path d="M${o} 1080 L${o} 760 L${o + 120} 760 L${o + 120} 700 L${o + 260} 700 L${o + 260} 820 L${o + 380} 820 L${o + 380} 640 L${o + 560} 640 L${o + 560} 760 L${o + 700} 760 L${o + 700} 690 L${o + 860} 690 L${o + 860} 800 L${o + 1080} 800 L${o + 1080} 1080 Z" fill="#141C3A"/>`;
        city += [[40, 780], [160, 730], [300, 850], [420, 680], [470, 760], [600, 790], [740, 720], [900, 830], [980, 840]].map(([x, y]) => `<rect x="${o + x}" y="${y}" width="24" height="30" rx="3" fill="#F6C35B" opacity=".6"/>`).join('');
        for (let k = 0; k < 3; k++) { const x = o + 120 + k * 360; lamps += `<rect x="${x}" y="760" width="14" height="560" fill="#1B1E29"/><rect x="${x - 26}" y="752" width="66" height="16" rx="6" fill="#2C2F38"/><circle cx="${x + 7}" cy="790" r="160" fill="url(#LAMP)" opacity=".7"/>`; }
        for (let k = 0; k < 6; k++) dashes += `<rect x="${o + k * 180}" y="1620" width="100" height="14" rx="7" fill="#E9E2CF" opacity=".7"/>`;
      }
      const rider = `<g id="${p}ride">
          <path d="M610 1160 L760 1150" stroke="#2B2B30" stroke-width="16" stroke-linecap="round"/>
          <path d="M330 1440 Q300 1300 420 1290 L600 1290 Q640 1230 680 1180 L760 1180 Q780 1300 760 1440 Z" fill="#C3261B"/>
          <path d="M680 1180 L740 1180 L790 1450 L730 1460 Z" fill="#A41F16"/><path d="M420 1288 L600 1288 L590 1262 L430 1262 Z" fill="#2A1D17"/>
          <ellipse cx="800" cy="1250" rx="18" ry="24" fill="#FFF3C4"/>
          <path d="M455 1262 Q440 1130 470 1010 L560 1020 Q590 1130 560 1262 Z" fill="${C.shirt}"/>
          <path d="M520 1050 Q600 1110 690 1150" stroke="${C.shirt}" stroke-width="44" stroke-linecap="round" fill="none"/><circle cx="696" cy="1152" r="22" fill="${C.skin}"/>
          <path d="M480 1262 L640 1270 L650 1400" stroke="${C.pant}" stroke-width="52" stroke-linecap="round" stroke-linejoin="round" fill="none"/><path d="M625 1395 L700 1395 L700 1425 L620 1425 Z" fill="${C.shoe}"/>
          <rect x="488" y="960" width="44" height="60" fill="${C.skinD}"/><ellipse cx="512" cy="930" rx="64" ry="70" fill="${C.skin}"/>
          <path d="M440 940 Q436 846 516 842 Q592 846 588 930 L588 950 L440 950 Z" fill="#1A1611"/><path d="M560 880 Q600 890 596 940 L560 936 Z" fill="#3A4A6A" opacity=".9"/>
          <path d="M552 966 Q570 962 578 972" stroke="${C.hair}" stroke-width="7" stroke-linecap="round" fill="none"/></g>`;
      const wheel = (x) => `<g transform="translate(${x} 1470)"><circle r="78" fill="#121214"/><circle r="46" fill="#7D838A"/><g id="${p}w${x}">${[0, 60, 120].map(a => `<rect x="-4" y="-44" width="8" height="88" fill="#4A4F55" transform="rotate(${a})"/>`).join('')}</g><circle r="12" fill="#2B2F34"/></g>`;
      const a = layer(root, svg(`<rect width="1080" height="1920" fill="url(#NIGHTSKY)"/>${stars()}<circle cx="840" cy="300" r="110" fill="url(#MOON)"/>
          <g id="${p}city">${city}</g><rect y="1080" width="1080" height="840" fill="#1C1D25"/><g id="${p}lamps">${lamps}</g>
          <rect y="1320" width="1080" height="600" fill="#26272F"/><g id="${p}dash">${dashes}</g>
          <path d="M810 1250 L1080 1130 L1080 1420 Z" fill="url(#${p}beam)"/>
          <g id="${p}bob">${rider}${wheel(380)}${wheel(740)}</g>`,
        NIGHT + `<linearGradient id="${p}beam" x1="0" x2="1"><stop offset="0" stop-color="#FFF3C4" stop-opacity=".55"/><stop offset="1" stop-color="#FFF3C4" stop-opacity="0"/></linearGradient>`));
      K.loop(q(root, p + 'city'), [{ transform: 'translateX(0)' }, { transform: 'translateX(-1080px)' }], 14, 0);
      K.loop(q(root, p + 'lamps'), [{ transform: 'translateX(0)' }, { transform: 'translateX(-1080px)' }], 3.2, 0);
      K.loop(q(root, p + 'dash'), [{ transform: 'translateX(0)' }, { transform: 'translateX(-1080px)' }], 1.1, 0);
      K.loop(q(root, p + 'bob'), [{ transform: 'translateY(0)' }, { transform: 'translateY(-6px)' }, { transform: 'translateY(0)' }], 0.5, 0);
      for (const x of [380, 740]) { const w = pivot(q(root, p + 'w' + x), '50%', '50%'); K.loop(w, [{ transform: 'rotate(0deg)' }, { transform: 'rotate(360deg)' }], 0.35, 0); }
      K.anim(a, [{ opacity: 1 }, { opacity: 0 }], swap, 0.45, { fill: 'forwards' });
      chip(a, sc.time, sc.start + 0.3);
      // dinner: warm light, the family at the table
      const plate = (x, y) => `<ellipse cx="${x}" cy="${y}" rx="96" ry="34" fill="#C9CED6"/><ellipse cx="${x}" cy="${y - 4}" rx="80" ry="26" fill="#E6E9EE"/><ellipse cx="${x - 20}" cy="${y - 14}" rx="34" ry="14" fill="#FBF7EE"/><ellipse cx="${x + 30}" cy="${y - 10}" rx="22" ry="10" fill="#E3A72F"/>`;
      const steam = x => `<path class="${p}steam" d="M${x} 1330 Q${x - 18} 1290 ${x} 1250 Q${x + 18} 1210 ${x} 1170" stroke="#FFFFFF" stroke-width="8" fill="none" stroke-linecap="round" opacity=".5"/>`;
      const b = layer(root, svg(`<rect width="1080" height="1920" fill="url(#${p}wall)"/>
          <rect x="680" y="200" width="300" height="340" rx="16" fill="#1D2A52"/><rect x="680" y="200" width="300" height="340" rx="16" fill="none" stroke="#8A5A34" stroke-width="18"/><path d="M830 200 L830 540 M680 370 L980 370" stroke="#8A5A34" stroke-width="10"/><circle cx="900" cy="270" r="26" fill="#F6EFD9" opacity=".9"/>
          <rect x="110" y="230" width="190" height="236" rx="10" fill="#8A5A34"/><rect x="126" y="246" width="158" height="204" rx="6" fill="#E9D6B0"/><circle cx="205" cy="318" r="40" fill="#B98D62"/><path d="M146 450 Q205 356 264 450 Z" fill="#B98D62"/>
          <circle cx="540" cy="160" r="300" fill="url(#LAMP)"/>
          <g transform="translate(20 560) scale(1.32)">${person(p + 'f', { moustache: true, seated: true })}</g>
          <g transform="translate(560 590) scale(1.26)">${person(p + 'w', { seated: true, style: 'bun', bindi: true, shirt: '#B8372B', shirtD: '#8E2A20', sari: '#1F7A5A', skin: '#A56A47', hairC: '#120D0B' })}</g>
          <g id="${p}k1" transform="translate(330 900) scale(.8)">${person(p + 'a', { seated: true, style: 'plaits', frock: true, shirt: '#E7739A', shirtD: '#C24D74', skin: '#A86C48' })}</g>
          <g id="${p}k2" transform="translate(500 930) scale(.76)">${person(p + 'b', { seated: true, shirt: '#E3B23C', shirtD: '#B98A1C', skin: '#9E6342' })}</g>
          <rect y="1330" width="1080" height="590" fill="#FFF1C4"/><rect y="1330" width="1080" height="26" fill="#C3261B"/><rect y="1376" width="1080" height="10" fill="#E3B23C"/>
          ${plate(230, 1420)}${plate(480, 1450)}${plate(640, 1450)}${plate(880, 1420)}
          <rect x="350" y="1360" width="54" height="80" rx="8" fill="#B7BDC6"/><rect x="760" y="1360" width="54" height="80" rx="8" fill="#B7BDC6"/>
          <ellipse cx="560" cy="1560" rx="120" ry="44" fill="#9AA0A6"/><ellipse cx="560" cy="1552" rx="104" ry="34" fill="#E6C27A"/>
          ${steam(520)}${steam(560)}${steam(600)}`,
        NIGHT + `<linearGradient id="${p}wall" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#F7DDAA"/><stop offset="1" stop-color="#E8B977"/></linearGradient>`));
      K.anim(b, [{ opacity: 0 }, { opacity: 1 }], swap, 0.5);
      K.anim(b.querySelector('svg'), [{ transform: 'scale(1.08)' }, { transform: 'scale(1)' }], swap, sc.end - swap + 0.5, { easing: 'linear' });
      const k1a = pivot(q(root, p + 'aarmL')), k1b = pivot(q(root, p + 'aarmR'));
      K.loop(k1a, [{ transform: 'rotate(0deg)' }, { transform: 'rotate(150deg)' }, { transform: 'rotate(120deg)' }, { transform: 'rotate(150deg)' }, { transform: 'rotate(0deg)' }], 1.6, swap);
      K.loop(k1b, [{ transform: 'rotate(0deg)' }, { transform: 'rotate(-150deg)' }, { transform: 'rotate(-120deg)' }, { transform: 'rotate(-150deg)' }, { transform: 'rotate(0deg)' }], 1.6, swap);
      K.loop(q(root, p + 'k2'), [{ transform: 'translate(500px,930px) scale(.76)' }, { transform: 'translate(500px,912px) scale(.76)' }, { transform: 'translate(500px,930px) scale(.76)' }], 0.7, swap);
      const wArm = pivot(q(root, p + 'warmL')); K.loop(wArm, [{ transform: 'rotate(0deg)' }, { transform: 'rotate(38deg)' }, { transform: 'rotate(0deg)' }], 2.2, swap);
      for (const id of ['feyes', 'weyes', 'aeyes', 'beyes']) blink(q(root, p + id), id.length * 0.4);
      root.querySelectorAll('.' + p + 'steam').forEach((s, i) => K.loop(s, [{ transform: 'translateY(0)', opacity: 0 }, { opacity: .55, offset: .3 }, { transform: 'translateY(-90px)', opacity: 0 }], 2.2, i * 0.6));
      chip(b, sc.time2, swap + 0.4);
      film(root);
    },
  };
})();
