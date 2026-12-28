// Brand pictures: the cast from the stories, posed around the SIDEPLOT letters. ?shot= picks the picture.
const shotName = new URLSearchParams(location.search).get('shot') || 'banner';
const LOOP = 2.9;                                                     // the animated banner repeats after this many seconds
const cyc = (n, t) => TAU * n * t / LOOP;
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER), cruz = actor(CRUZ);
const beast = prop(bear(scene)), biscuit = prop(hamster(scene)), kitty = prop(cat(scene));
const zName = prop(sign(scene, 0, 0, 0, 5, 1.7, ['ZARA'], '#ff2f7e', '#ffffff', '#ffffff'));
const hearts = [...Array(10)].map(() => prop(add(scene, badge('heart'), '#ff2f5e')));
camera.fov = 30; camera.updateProjectionMatrix();

function rays(inner, outer) {                                         // the sunburst every cover uses, big enough for wide pictures
  const map = paint(2048, 2048, (g, w, h) => {
    const r = g.createRadialGradient(w / 2, h / 2, 40, w / 2, h / 2, w * .42); r.addColorStop(0, inner); r.addColorStop(1, outer);
    g.fillStyle = r; g.fillRect(0, 0, w, h); g.fillStyle = 'rgba(255,255,255,.2)';
    for (let i = 0; i < 20; i++) { g.beginPath(); g.moveTo(w / 2, h / 2); g.arc(w / 2, h / 2, w, i * TAU / 20, i * TAU / 20 + TAU / 40); g.fill(); }
  });
  const m = new THREE.Mesh(new THREE.PlaneGeometry(190, 190), new THREE.MeshBasicMaterial({ map, toneMapped: false })); scene.add(m); return m;
}

// ---- 3D letters: white or yellow plastic with the thick dark caption outline behind
const TOPS = {};
function letters(y0, cap) {
  const g = group(scene), k = cap / GLYPHS.cap; let i = 0;
  for (const L of GLYPHS.letters) {
    const shapes = L.shapes.map(([outer, ...holes]) => { const v = (c) => c.map(([x, y]) => new THREE.Vector2(x * k, y * k)); const s = new THREE.Shape(v(outer)); s.holes = holes.map((h) => new THREE.Path(v(h))); return s; });
    const cell = group(g, (L.x - GLYPHS.width / 2) * k, y0, 0), color = i++ < 4 ? '#ffffff' : '#ffd91f';
    const back = new THREE.Mesh(new THREE.ExtrudeGeometry(shapes, { depth: 1.0, bevelEnabled: true, bevelSize: .34, bevelThickness: .12, bevelSegments: 3, curveSegments: 4 }), new THREE.MeshStandardMaterial({ color: '#1b1a22', roughness: .6 }));
    const face = new THREE.Mesh(new THREE.ExtrudeGeometry(shapes, { depth: .7, bevelEnabled: true, bevelSize: .05, bevelThickness: .1, bevelSegments: 4, curveSegments: 4 }), new THREE.MeshStandardMaterial({ color, roughness: .42 }));
    back.position.z = -.9; face.position.z = .1; for (const m of [back, face]) { m.castShadow = m.receiveShadow = true; cell.add(m); }
    cell.userData = { mid: (L.x + L.w / 2 - GLYPHS.width / 2) * k }; TOPS[L.ch] = cell;
  }
  return g;
}

const P = {
  banner(t) {
    const top = 4.95, X = (c) => TOPS[c].userData.mid, c = cyc(3, t);
    put(tyler, { armL: [20, 40, 70], armR: [20, 40, 70], roll: 3 * Math.sin(c), head: [0, 14, 4 * Math.sin(c)], x: X('S') - .2, y: top, z: .1, face: 'grin' }, .92);
    show(beast, X('I') + 1.6, 3.5 + .16 * Math.sin(c), -3.4, 1.02, 8);
    put(noah, { ...POSES.panic(TAU * 10 * t / (21 * LOOP)), x: X('E') + .3, y: top, z: .1, face: 'shock' }, 1);
    show(zName, X('E') + .3, 11.55 + .2 * Math.sin(cyc(1, t)), .4, 1.02); zName.rotation.z = .05 * Math.sin(cyc(1, t));
    put(zara, { ...POSES.cheer(TAU * 3 * t / (6.5 * LOOP)), x: X('L') + .2, y: top, z: .1, head: [0, -18, 5 * Math.sin(c)] }, .95);
    show(biscuit, X('O'), top + .1 + .25 * Math.abs(Math.sin(c)), .1, .95, -10); show(kitty, X('T') - .1, top, .1, 1, -24);
    [[-1.1, 9.4, .7, 14], [5.4, 11.2, .95, -12], [9.4, 12.0, .6, 10], [14.6, 11.3, .75, -8], [2.2, 13.0, .45, 0]].forEach(([dx, y, s, r], i) => { show(hearts[i], X('E') + dx * .9 + 1.6, y + .25 * Math.sin(cyc(1, t) + i), -1, s); hearts[i].rotation.z = r * D; });
  },
  avatar(t) {
    put(noah, { ...POSES.stand(0), x: 0, y: 0, z: 0, head: [-2, 0, -6], face: 'shock' }, 1);
  },
  write() { put(noah, { ...POSES.stand(0), armR: [140, -8, 120], x: 0, y: 0, z: 0, head: [-8, -14, 8], face: 'awkward' }, 1); },
  voice() { put(zara, { ...POSES.yell(.1), x: 0, y: 0, z: 0, face: 'yell2' }, 1); },
  build() { put(tyler, { ...POSES.point(.3), x: -1.7, y: 0, z: .8, yaw: 24, face: 'grin' }, .9); show(beast, 1.5, 0, -1.6, .82, -12); },
  check() { put(cruz, { ...POSES.stand(0), armL: [60, 10, 110], armR: [150, 20, 60], x: 0, y: 0, z: 0, head: [6, 0, -4], face: 'focus' }, 1); },
  post() { show(biscuit, 0, 0, 0, 1.55, -10); hearts.slice(0, 3).forEach((h, i) => { show(h, [-2.2, 2.1, 2.3][i], [4.9, 5.4, 2.6][i], 0, [.7, .85, .45][i]); h.rotation.z = [14, -12, 8][i] * D; }); },
  noah() { put(noah, { ...POSES.shrug(), x: 0, y: 0, z: 0, face: 'awkward' }, 1); },
  zara() { put(zara, { ...POSES.stand(0), armR: [165, 26, 20], x: 0, y: 0, z: 0, head: [0, 0, 6], face: 'happy' }, 1); },
  tyler() { put(tyler, { ...POSES.stand(0), armL: [20, 42, 80], armR: [20, 42, 80], x: 0, y: 0, z: 0, head: [-6, 10, 0], face: 'grin' }, 1); },
  bear() { show(beast, 0, 0, 0, .8, -8); },
  hamster() { show(biscuit, 0, 0, 0, 1.4, 10); },
};
const SKY = ['#c9efff', '#3fa4f5'], SUN = ['#fff0a0', '#ffab1f'], PINK = ['#ffd3e6', '#ff5fa2'], MINT = ['#d6ffe6', '#2fc98a'], LILAC = ['#ecdcff', '#9a6bff'];
//        colours, camera distance, look-at x y, sunburst centre y
const SET = { banner: [SKY, 0, 0, 0], avatar: [SUN, 5.6, 0, 4.22], write: [SKY, 9.2, -1.7, 3.9], voice: [PINK, 10.4, 0, 5], build: [SUN, 14.5, 0, 3.3], check: [MINT, 11.4, 0, 3.75], post: [LILAC, 14, 0, 2.6],
  noah: [SKY, 15.5, 0, 3.0], zara: [PINK, 15.5, 0, 3.2], tyler: [SUN, 15.5, 0, 3.0], bear: [MINT, 15.5, 0, 2.9], hamster: [LILAC, 15.5, 0, 2.6] };
const [tone, dist, lx, ly] = SET[shotName], wall = rays(...tone);
const Q = new URLSearchParams(location.search), wide = shotName === 'banner';
if (wide) letters(0, 4.6);
const cy = wide ? Number(Q.get('cy') || 6.1) : ly, d = wide ? Number(Q.get('width') || 43) / (2 * Math.tan(15 * D) * W / H) : dist;
wall.position.set(lx, cy + (wide ? 0 : .6), -16);
wall.scale.setScalar(2 * Math.tan(15 * D) * (d + 16) * Math.max(1, W / H) * 1.25 / 190);
stage.sun.shadow.camera.left = -26; stage.sun.shadow.camera.right = 26; stage.sun.shadow.camera.updateProjectionMatrix();
camera.far = 600; camera.updateProjectionMatrix();
function renderAt(t) {
  for (const o of movable) { o.visible = false; o.rotation.set(0, 0, 0); }
  NOW = 1.3; P[shotName](t);
  camera.position.set(lx, cy + (wide ? 1.2 : .3), d); camera.lookAt(lx, cy, 0); camera.updateMatrixWorld(); stage.render();
}
window.addEventListener('hf-seek', (e) => renderAt(e.detail.time)); renderAt(0);
