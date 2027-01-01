// Story engine on top of the /roblox STYLE KIT: one shot per narrated line, captions from word timings.
const LINES = SPEC.lines;
const stage = makeStage({ shadow: [-16, 16, 22, -26] }), { scene, camera } = stage;

const movable = [], sets = [];
const makeSet = () => { const g = group(scene); sets.push(g); return g; };
const prop = (o) => { movable.push(o); return o; };                       // hidden unless a shot shows it
function actor(spec, parent = scene) { const K = makeKid(spec); parent.add(K.root); prop(K.root); return K; }
let NOW = 0;
function put(K, p, s = 1) {
  K.root.visible = true; K.root.scale.setScalar(s); pose(K, p);
  if ((p.face || 'smile') === 'smile' && (NOW + movable.indexOf(K.root) * .73) % 3.1 < .12) setFace(K, 'blink');
  return K;
}
function show(o, x, y, z, s = 1, yaw = 0) { o.visible = true; o.position.set(x, y, z); o.scale.setScalar(s); o.rotation.set(0, yaw * D, 0); return o; }
// frame a target from the front: distance, then sideways and upward camera offset
const cam = (x, y, z, dist, side = 0, up = 1) => [x + side, y + up, z + dist, x, y, z];
const glide = (a, b, u) => a.map((v, i) => lerp(v, b[i], smooth(0, 1, u)));
const jump = (t, rate = 8, h = .5) => Math.abs(Math.sin(t * rate)) * h;

// ---- cast, the same in every story
const NOAH = { shirt: '#2f6bff', hoodie: true, pants: '#3a3f55', shoes: '#ff4b3e', hair: ['short', '#5a3520'], face: { plaster: true } };
const ZARA = { shirt: '#16b3a9', pants: '#3a5a8f', hair: ['long', '#4a2a1c'], badge: ['heart', '#ffffff'], face: { blush: true } };
const TYLER = { shirt: '#26262f', pants: '#4a4d5a', hair: ['spiky', '#17120f'], badge: ['bolt', '#ffc928'], shoes: '#ffffff' };
const CRUZ = { shirt: '#6a2f6b', skirt: '#33283f', pants: '#ffffff', hair: ['bob', '#8a3b22'], glasses: '#2a2a33' };
const LUNCH = { shirt: '#ffffff', skirt: '#ff8fb0', pants: '#ffffff', skin: '#a56b46', hair: ['buns', '#777078'] };
const EXTRAS = ['#8d4dff', '#22c08b', '#f6b73c', '#ff6f91', '#ff5040', '#7ad04b', '#59d0ff', '#c9502a'].map((shirt, i) => ({
  shirt, pants: ['#2b4a8f', '#59507a', '#394a63', '#6a4fd0'][i % 4], skin: ['#f5c79f', '#a56b46', '#c98d5f', '#7a4c34'][i % 4],
  hair: [['curly', 'swoop', 'bob', 'pony', 'short', 'buns'][i % 6], ['#4a2a1c', '#2a1a14', '#f2b632', '#1f1715'][i % 4]],
}));

// ---- animals: blocky, stand on y = 0, face +z
function eyes(g, x, y, z, r = .16, angry = false) {
  for (const s of [-1, 1]) {
    add(g, ball(r), INK, s * x, y, z); add(g, ball(r * .35), glowing('#ffffff', 1), s * x + r * .3, y + r * .35, z + r * .85);
    if (angry) add(g, block(r * 3, r * .8, r, { r: .03 }), INK, s * x, y + r * 1.6, z, 0, 0, s * 24);
  }
}
function bear(parent) {
  const g = group(parent), fur = '#8a5433', light = '#d9a877';
  for (const s of [-1, 1]) { add(g, block(1.3, 1.6, 1.5, { r: .35 }), fur, s * .95, .8, 0); add(g, block(1.0, 2.7, 1.2, { r: .4 }), fur, s * 2.05, 3.0, .1, 0, 0, s * 18); }
  add(g, block(3.3, 3.2, 2.3, { r: .7 }), fur, 0, 2.9, 0); add(g, block(2.0, 2.2, .4, { r: .2 }), light, 0, 2.7, 1.1);
  add(g, block(2.5, 2.1, 2.0, { r: .5 }), fur, 0, 5.4, .1); add(g, block(1.3, .85, .6, { r: .25 }), light, 0, 5.0, 1.2); add(g, ball(.24), INK, 0, 5.25, 1.55);
  for (const s of [-1, 1]) { add(g, ball(.55), fur, s * 1.1, 6.55, 0); add(g, ball(.3), light, s * 1.1, 6.55, .36); }
  eyes(g, .58, 5.75, 1.1, .19, true); return g;
}
function hamster(parent) {
  const g = group(parent), fur = '#f2a94e', white = '#fff4e0';
  add(g, ball(1.15), fur, 0, 1.15, 0).scale.set(1.05, 1, .95); add(g, ball(.85), white, 0, .9, .42);
  add(g, ball(.9), fur, 0, 2.3, .15); add(g, ball(.5), white, 0, 2.0, .72);
  for (const s of [-1, 1]) { add(g, ball(.34), fur, s * .68, 3.05, 0); add(g, ball(.19), '#ff8fa8', s * .68, 3.05, .22); add(g, ball(.28), white, s * .55, 2.0, .72); add(g, ball(.3), '#ff9fb0', s * .55, .18, .75); add(g, ball(.24), '#ff9fb0', s * .75, 1.3, .95); }
  add(g, ball(.14), '#ff6f91', 0, 2.22, 1.2); eyes(g, .36, 2.55, .94, .17); return g;
}
function quad(parent, body, belly, ears = 'cone') {                                   // tiger and cat
  const g = group(parent);
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) add(g, block(.6, 1.3, .65, { r: .2 }), body, sx * .75, .65, sz * .9);
  add(g, block(2.2, 1.6, 2.8, { r: .55 }), body, 0, 1.9, -.1); add(g, block(2.0, 1.7, 1.5, { r: .5 }), body, 0, 3.0, 1.35);
  add(g, block(1.0, .6, .4, { r: .2 }), belly, 0, 2.65, 2.1); add(g, ball(.14), '#ff6f91', 0, 2.85, 2.32);
  for (const s of [-1, 1]) add(g, once('ear' + ears, () => shaded(new THREE.ConeGeometry(.42, .7, 4), .1)), body, s * .65, 4.05, 1.3, 0, 45);
  add(g, tube(.18, 2.2), body, 0, 2.9, -1.8, -35);
  eyes(g, .45, 3.3, 2.08, .17); return g;
}
const tiger = (parent) => { const g = quad(parent, '#ff9a2e', '#fff4e0'); for (let i = 0; i < 4; i++) add(g, block(2.24, 1.64, .2, { r: .1 }), '#2b2024', 0, 1.9, -1.1 + i * .6); return g; };
const cat = (parent) => quad(parent, '#9aa0b5', '#f4f4f8');
function horse(parent) {
  const g = group(parent), fur = '#a9672f', mane = '#3a2015';
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) add(g, block(.55, 2.6, .6, { r: .18 }), fur, sx * .7, 1.3, sz * 1.2);
  add(g, block(2.0, 1.8, 3.6, { r: .6 }), fur, 0, 3.3, 0); add(g, block(1.1, 2.4, 1.0, { r: .35 }), fur, 0, 4.7, 1.6, 28);
  add(g, block(1.25, 1.2, 2.0, { r: .4 }), fur, 0, 5.9, 2.6, 12); add(g, block(.4, 2.6, .6, { r: .2 }), mane, 0, 5.1, 1.0, 28); add(g, block(.5, 1.8, .5, { r: .2 }), mane, 0, 2.9, -2.0, -25);
  for (const s of [-1, 1]) add(g, once('hear', () => shaded(new THREE.ConeGeometry(.22, .7, 6), .1)), fur, s * .4, 6.85, 2.1);
  eyes(g, .66, 6.15, 2.9, .16); return g;
}
function bird(parent) {
  const g = group(parent), c = '#3fa9ff';
  add(g, ball(.7), c, 0, 0, 0); add(g, ball(.45), '#ffffff', 0, -.15, .4); add(g, once('beak', () => shaded(new THREE.ConeGeometry(.2, .5, 8), .1)), '#ffb020', 0, .1, .85, 90);
  g.userData.wings = [-1, 1].map((s) => { const w = group(g, s * .6, .1, 0); add(w, block(1.0, .14, .55, { r: .06 }), c, s * .45, 0, 0); return w; });
  eyes(g, .25, .3, .62, .13); return g;
}

// ---- a phone battery that floats over a head, level 0..1, with its percent above it
function battery() {
  const g = prop(group(scene));
  add(g, block(2.5, 1.2, .3, { r: .14 }), '#ffffff', 0, 0, 0); add(g, block(.22, .5, .3, { r: .07 }), '#ffffff', 1.36, 0, 0);
  add(g, block(2.2, .9, .1, { r: .04 }), '#2a2a33', 0, 0, .16);
  const red = add(g, block(2.0, .7, .1, { r: .02 }), '#f0382f', 0, 0, .22), green = add(g, block(2.0, .7, .1, { r: .02 }), '#3ccf5a', 0, 0, .22);
  return { g, red, green };
}
function charge(c, b, x, y, z, level, label, s = 1) {
  const bob = y + .12 * Math.sin(c.t * 3 + x), fill = level > .3 ? b.green : b.red, k = Math.max(level, .08);
  show(b.g, x, bob, z, s); b.red.visible = b.green.visible = false; fill.visible = level > 0; fill.scale.x = k; fill.position.x = k - 1;
  if (label) c.over(label, x, bob + 1.25 * s, z, { size: 84 });
}

// ---- a sign with chalk lettering (letters, digits and ! ? + - = only)
function sign(parent, x, y, z, w, h, lines, bg = '#ffffff', ink = '#221b1d', frame = '#9a5f34') {
  const g = group(parent, x, y, z); add(g, block(w + .3, h + .3, .2, { r: .08 }), frame);
  const map = paint(Math.round(120 * w), Math.round(120 * h), (c, W2, H2) => { c.fillStyle = bg; c.fillRect(0, 0, W2, H2); const size = Math.min(H2 / (lines.length * 1.5), W2 / Math.max(...lines.map((l) => l.length)) * 1.15); lines.forEach((l, i) => chalk(c, l, W2 / 2, (H2 - lines.length * size * 1.4) / 2 + i * size * 1.4 + size * .2, size, ink, 3 + i)); });
  const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshStandardMaterial({ map, roughness: .85 })); m.position.z = .11; g.add(m); return g;
}

// ---- words on screen
const clean = (w) => w.toLowerCase().replace(/[^a-z0-9']/g, '');
const captions = [];
const KEY = /\b(lie|lied|believed?|girlfriend|float|floating|blush|hamster|bear|courage|percent|charger|cable|forgot|forgets|reset|boyfriend|biscuit|rocks|zara('s)?|tyler('s)?|horse|tiger|ceiling|potato|name|poof|screamed|max('s)?|mia|shadows?|flowers)\b/i;
for (const [i, L] of LINES.entries()) {
  const W2 = L.words;
  for (let k = 0; k < W2.length;) {
    let n = 1; const a = W2[k][1], b = W2[k + 1] && W2[k + 1][1];
    if (b && !/[.,!?]$/.test(a) && (a + b).length <= 11) n = 2;
    const t0 = i + k ? L.start + W2[k][0] : 0, t1 = k + n < W2.length ? L.start + W2[k + n][0] : (i + 1 < LINES.length ? L.start + L.dur : 1e9);
    const text = W2.slice(k, k + n).map((w) => w[1]).join(' ').replace(/[.,]+$/, '');
    captions.push(caption(text, { t0, t1, size: 108, y: 1190 }));
    if (KEY.test(text)) svg.lastElementChild.style.fill = '#ffd93d';
    k += n;
  }
}
const tags = {};
const tag = (text, opts) => (tags[text + JSON.stringify(opts)] ||= caption(text, { t0: 0, ...opts }));

// the town rule, on screen from frame 0 (the loop shot replays it, so the last frame matches the first)
const townRule = (c, ...rows) => { c.tag('IN THIS TOWN', { size: 62, y: 240 }); rows.forEach((r, i) => c.tag(r, { size: Math.min(82, Math.round(1350 / r.length)), y: 340 + i * 96 })); };

// ---- shots
const SHOTS = {};
const shot = (id, fn) => { SHOTS[id] = fn; };

// ---- thumbnails: their own scene over a sunburst, never a frame of the video
function burst(inner, outer) {
  const set = makeSet();
  const map = paint(1024, 1024, (g, w, h) => {
    const r = g.createRadialGradient(w / 2, h / 2, 40, w / 2, h / 2, w * .55); r.addColorStop(0, inner); r.addColorStop(1, outer);
    g.fillStyle = r; g.fillRect(0, 0, w, h); g.fillStyle = 'rgba(255,255,255,.16)';
    for (let i = 0; i < 18; i++) { g.beginPath(); g.moveTo(w / 2, h / 2); g.arc(w / 2, h / 2, w, i * TAU / 18, i * TAU / 18 + TAU / 36); g.fill(); }
  });
  const wall = new THREE.Mesh(new THREE.PlaneGeometry(90, 90), new THREE.MeshBasicMaterial({ map, toneMapped: false }));
  wall.position.set(0, 4.5, -14); set.add(wall); return set;
}
const heart = () => prop(add(scene, badge('heart'), '#ff2f5e'));

function start(cover) {
  for (const L of LINES) if (!SHOTS[L.id]) throw new Error('no shot for line ' + L.id);
  const title = cover.lines.map(([text, size, color, y, tilt = 0]) => {
    const f = tag(text, { size, y, tilt }), el = svg.lastElementChild;
    el.style.fill = color; for (const n of [el, el.previousElementSibling]) n.style.strokeWidth = size * .27 + 'px';
    return f;
  });
  const renderAt = (time) => {
    const isCover = time < 0, t = isCover ? cover.at : time; NOW = t;
    let L = LINES[0]; for (const l of LINES) if (t >= l.start) L = l;
    const el = t - L.start, wanted = [];
    for (const o of movable) { o.visible = false; o.rotation.set(0, 0, 0); }
    for (const s of sets) s.visible = false;
    const since = (word) => { const w = L.words.find((x) => clean(x[1]) === clean(word)); if (!w) throw new Error(L.id + ' never says ' + word); return el - w[0]; };
    const c = { t, el, u: clamp(el / L.dur), since, said: (w) => since(w) >= 0,
      tag: (text, opts) => wanted.push([tag(text, opts), {}]),
      over: (text, x, y, z, opts) => wanted.push([tag(text, { x: 0, y: 0, ...opts }), { at: [x, y, z] }]) };
    const r = isCover ? cover.scene(c) : SHOTS[L.id](c);
    r.set.visible = true; scene.background.set(r.sky || '#bfe3ff');
    const k = r.cam, sh = r.shake || 0, punch = isCover ? 1 : 1 - .05 * Math.exp(-el * 9);              // small punch-in on every cut
    camera.position.set(k[3] + (k[0] - k[3]) * punch + sh * Math.sin(t * 53), k[4] + (k[1] - k[4]) * punch + sh * Math.sin(t * 41), k[5] + (k[2] - k[5]) * punch);
    camera.position.x += .09 * Math.sin(t * 1.3); camera.position.y += .06 * Math.sin(t * 1.9);
    camera.lookAt(k[3], k[4], k[5]); camera.updateMatrixWorld();
    stage.render();
    if (!isCover && L.id === 'loop' && !location.search.includes('bare')) wanted.push([tag("Follow for more",{ size: 96, y: 1420 }), {}]);
    captions.forEach((f) => f(isCover || location.search.includes('bare') ? -1 : t));
    Object.values(tags).forEach((f) => f(-1));
    if (isCover) title.forEach((f) => f(100));
    else for (const [f, o] of wanted) { const [x, y] = o.at ? onScreen(camera, ...o.at) : [0, 0]; f(t + 100, x, y); }
  };
  window.addEventListener('hf-seek', (e) => renderAt(e.detail.time));
  renderAt(window.__hfThreeTime || 0);
}
