// "The bully has a bear. I have a hamster."
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER);
const crowd = EXTRAS.slice(0, 4).map((s) => actor(s));

// ---- sets
const room = makeSet();
makeRoom(room, { w: 30, d: 40, back: -12, h: 16, wall: '#d9ecd2' });
chalkboard(room, 0, 9, -11.8, 12, 4.6, (g, w, h) => chalk(g, 'CLASS 7B', w / 2, h * .34, h * .22, '#ffffff', 4));
for (const x of [-8, 8]) { PROPS.desk(room, x, -7); PROPS.chair(room, x, -8.9); PROPS.window(room, x * 1.35, 7, -11.9); }

const open = makeSet();                                                       // the classroom that loses its roof
const planks = paint(1024, 1024, (g, w, h) => { g.fillStyle = '#dca873'; g.fillRect(0, 0, w, h); const r = rng(8); for (let i = 0; i < 28; i++) { g.fillStyle = `rgba(${r() > .5 ? '255,235,200' : '110,60,20'},${.04 + r() * .09})`; g.fillRect(i * 37, 0, 37, h); g.fillStyle = 'rgba(90,48,18,.28)'; g.fillRect(i * 37, 0, 3, h); g.fillRect(i * 37, Math.floor(r() * h), 37, 4); } });
const ground = new THREE.Mesh(new THREE.PlaneGeometry(60, 60), new THREE.MeshStandardMaterial({ map: planks, roughness: .9 })); ground.rotation.x = -Math.PI / 2; ground.receiveShadow = true; open.add(ground);
for (const x of [-12.5, 12.5]) PROPS.window(open, x, 4.6, -12.5);
for (const [x, z, yaw] of [[-11, -6, 40], [12, -4, -30], [-13, 6, 70], [11.5, 8, 15]]) { PROPS.desk(open, x, z, yaw); PROPS.chair(open, x + 1.5, z + 2, yaw + 50); }
for (let i = 0, r = rng(4); i < 40; i++) add(open, block(.3 + r() * .9, .25, .3 + r() * .5, { r: .05 }), ['#c9502a', '#efe6d4', '#d9ecd2'][i % 3], (r() - .5) * 28, .15, r() * 20 - 11, 0, r() * 180, 0);
add(open, block(34, 9, .8, { r: .1 }), '#d9ecd2', 0, 4.5, -13); for (const s of [-1, 1]) add(open, block(.8, 9, 24, { r: .1 }), '#c9e2c0', s * 17, 4.5, -1);
chalkboard(open, 0, 5.4, -12.4, 11, 4, (g, w, h) => chalk(g, 'CLASS 7B', w / 2, h * .34, h * .22, '#ffffff', 4));
PROPS.cloud(open, -18, 24, -45, 1.8); PROPS.cloud(open, 16, 30, -55, 2);
const roof = prop(group(open)); add(roof, block(34, 1, 22, { r: .2 }), '#c9502a', 0, 0, 0); add(roof, block(30, .4, 18, { r: .1 }), '#efe6d4', 0, -.7, 0);

const desk = prop(PROPS.desk(scene, 0, 0, 0, { paper: false, pencil: null }));
const desks = [0, 1, 2].map(() => prop(PROPS.desk(scene, 0, 0, 0, { paper: false, pencil: null })));
const beast = prop(bear(scene)), teddy = prop(bear(scene)), biscuit = prop(hamster(scene)), stripes_ = prop(tiger(scene)), kitty = prop(cat(scene));
const bow = group(teddy, 0, 4.15, 1.25); for (const s of [-1, 1]) add(bow, block(1.0, .7, .3, { r: .2 }), '#ff4f7b', s * .6, 0, 0, 0, 0, s * 20); add(bow, ball(.3), '#d9245a', 0, 0, .1);
const sock = prop(group(scene)); add(sock, block(1.4, 1.8, 1.2, { r: .4 }), '#e8463f', 0, 1.1, 0); add(sock, block(1.55, .4, 1.35, { r: .15 }), '#ffffff', 0, 2.0, 0); add(sock, block(2.0, .9, 1.2, { r: .4 }), '#e8463f', .5, .45, 0);
const hearts = [...Array(8)].map(() => { const m = add(scene, badge('heart'), '#ff4f7b'); return prop(m); });

for (const x of [-.4, 0, .4]) add(stripes_, block(.18, .55, .1, { r: .03 }), '#2b2024', x, 3.68, 2.11);
for (const s of [-1, 1]) for (const y of [2.85, 3.2]) add(stripes_, block(.45, .16, .1, { r: .03 }), '#2b2024', s * .82, y, 2.11);
const big = 3.1;                                                              // Biscuit at full courage
const bully = (c, x, z, face = 'grin', s = 1.15) => { show(beast, x - 1.8, 0, z - 2.4, s, 14); put(tyler, { ...POSES.stand(c.t), x: x + .6, z: z + .8, yaw: 24, armL: [-20, 40, 90], armR: [-20, 40, 90], head: [-6, 0, 0], face }); };
const breathe = (o, c, s) => (o.scale.y = s * (1 + .03 * Math.sin(c.t * 6)));

const coverSet = burst('#ffe27a', '#e8481c');
const COVER = { at: 1.6, lines: [['BEAR vs', 215, '#ffffff', 330, -3], ['HAMSTER', 184, '#ffe03d', 560, -3]], scene: (c) => {
  show(beast, -2.4, -.6, -2, 1.25, 18); show(biscuit, 2.3, -.6, -1, 2.25, -14);
  put(tyler, { ...POSES.yell(.1), x: -3.0, y: -.9, z: 2.8, yaw: 26, face: 'grin' }, .66);
  put(noah, { ...POSES.stand(0), x: 3.0, y: -.9, z: 2.8, yaw: -22, armL: [60, 30, 100], armR: [60, 30, 100], head: [0, -10, 6], face: 'scared' }, .66);
  return { set: coverSet, cam: cam(0, 4.2, 0, 15.5, 0, .2) };
} };
const opening = (c, el, hit, u) => {
  show(beast, -3.2, 0, -3, hit ? 1.4 : 1.3, 16); put(tyler, { ...POSES.cheer(c.t), x: -3.3, z: 1, yaw: 20, face: 'grin' });
  put(noah, { ...POSES.stand(c.t), x: 3.3, z: .5, yaw: -22, head: [8, -28, 0], face: 'scared' });
  show(desk, 1.1, 0, 5); show(biscuit, 1.1, 2.36, 5, .82 + .03 * Math.sin(c.t * 20), -8);
  return { set: room, cam: glide(cam(0, 2.8, 0, 24, 0, 3.5), cam(0, 2.8, 0, 21, 0, 3.5), u), shake: el < 1 ? .15 * Math.exp(-el * 3) : 0 };
};
shot('hook', (c) => opening(c, c.el, c.said('bear.'), c.u));
shot('rule', (c) => {
  const pets_ = [[kitty, .4], [biscuit, .75], [stripes_, 1.05]];
  [-4.6, 0, 4.6].forEach((x, i) => { put(crowd[i], { ...(i === 2 ? POSES.cheer(c.t) : POSES.stand(c.t, i)), x, z: -3, face: ['worry', 'smile', 'happy'][i] }); show(desks[i], x, 0, 1); const at = c.said('your') ? easeOut((c.since('your') - i * .45) / .3) : 0; if (at > 0) show(pets_[i][0], x, 2.36, 1, pets_[i][1] * back(at)); });
  return { set: room, cam: glide(cam(0, 2.4, 0, 27, 0, 5), cam(0, 2.4, 0, 24, 0, 5), c.u) };
});
shot('biscuit', (c) => {
  show(desk, 0, 0, 0); show(sock, -.2, 2.36, 0, 1); show(biscuit, -.2, 3.6 + .25 * smooth(0, .5, c.since('fits')), .05, .5);
  return { set: room, cam: glide(cam(0, 3.2, 0, 12, 0, 2.6), cam(-.1, 3.4, 0, 9, 0, 2), c.u) };
});
const seat = (c) => { show(desk, 3.4, 0, .6); put(zara, { ...POSES.sit(c.t), x: 3.4, z: -1.2, yaw: -10, head: [-20, -20, 0], face: 'worry' }); };
shot('seat', (c) => {
  seat(c); const k = easeOut(c.el / 1.2);
  bully(c, lerp(-11, -2.6, k), 0, 'grin');
  show(kitty, 3.4, 2.36, .6, .35);
  return { set: room, cam: glide(cam(0, 4.6, 0, 26), cam(0, 4.4, 0, 22), c.u), shake: c.el < 1.2 ? .12 * Math.abs(Math.sin(c.el * 9)) : 0 };
});
shot('away', (c) => {
  if (!c.said('Biscuit')) { crowd.forEach((K, i) => put(K, { ...POSES.stand(c.t, i), x: -5.2 + i * 3.4, z: -2 - (i % 2) * 2, head: c.said('looked') ? [6, i % 2 ? 80 : -80, 0] : [0, 0, 0], face: 'awkward' })); put(noah, { ...POSES.stand(c.t), x: 0, z: 2, head: c.said('looked') ? [6, 75, 0] : [0, 0, 0], face: 'awkward' }); return { set: room, cam: glide(cam(0, 4, 0, 21), cam(0, 4.2, 0, 17), c.u) }; }
  const k = smooth(0, .8, c.since('shrank'));
  show(desk, 0, 0, 0); show(biscuit, .1 * Math.sin(c.t * 40) * k, 2.36, 0, lerp(.55, .1, k));
  if (c.said('raisin.')) c.tag('RAISIN', { size: 130, y: 420, tilt: -5 });
  return { set: room, cam: glide(cam(0, 3, 0, 11, 0, 2), cam(0, 2.8, 0, 6.5, 0, 1.4), k) };
});
shot('move', (c) => {
  bully(c, -3.4, 0, 'grin'); const up = smooth(.2, .9, c.el);
  show(desk, 3.4, 0, .6); put(zara, { ...mix(POSES.sit(c.t), POSES.stand(c.t), up), x: 3.4, z: -1.2, yaw: -30, head: [16, -10, 0], face: 'worry' });
  return { set: room, cam: glide(cam(1.6, 4.2, 0, 18), cam(2.4, 4.2, 0, 14), c.u) };
});
shot('stood', (c) => {
  const wob = c.said('legs') ? Math.sin(c.t * 34) : 0;
  put(noah, { ...mix(POSES.sit(c.t), { ...POSES.stand(c.t), armL: [0, 20, 10], armR: [0, 20, 10] }, smooth(0, .4, c.el)), x: 0, z: 0, side: 3 * wob, legL: c.said('legs') ? [6, 8 + 7 * wob, 24 + 14 * wob] : [0, 0, 0], legR: c.said('legs') ? [6, 8 - 7 * wob, 24 - 14 * wob] : [0, 0, 0], face: c.said('legs') ? 'worry' : 'focus' });
  return { set: room, cam: glide(cam(0, 3.4, 0, 13), cam(0, 3.2, 0, 11), c.u) };
});
shot('mine', (c) => {
  bully(c, -3.6, -.5, c.said('I') ? 'sideeye' : 'shock');
  put(noah, { ...POSES.point(c.t * .5), x: 3, z: 1, yaw: -52, face: c.said('squeaked.') ? 'worry' : 'yell' });
  show(biscuit, 4.6, 0, 3, .45, -30);
  return { set: room, cam: glide(cam(0, 4.4, 0, 23), cam(.5, 4.4, 0, 20), c.u), shake: c.said('squeaked.') ? .07 : 0 };
});
shot('grow', (c) => {
  const s = track(c.el, [[0, .45], [c.el - c.since('grew'), .5], [c.el - c.since('Dog'), 1.1], [c.el - c.since('Car') + .1, 2], [c.el - c.since('roof') + .15, big]]);
  show(biscuit, 4.6, 0, -3, s, -18); breathe(biscuit, c, s);
  put(noah, { ...POSES.stand(c.t), x: 0, z: 3.5, yaw: 40, head: [-24, 20, 0], face: c.said('grew') ? 'shock' : 'focus' });
  bully(c, -6, -1, c.said('Dog') ? 'scared' : 'grin');
  const fly = Math.max(0, c.since('came'));
  show(roof, fly * 26, 12.4 + fly * 30, -2); roof.rotation.z = fly * 1.4;
  return { set: open, sky: '#7cc6ff', cam: glide(cam(0, 4.5, 0, 24), cam(0, 6.4, -1, 34, 0, 2), smooth(.1, .8, c.u)), shake: c.said('roof') ? .35 * Math.exp(-c.since('roof') * 3) : .02 };
});
shot('teddy', (c) => {
  const k = smooth(0, .5, c.since('turned')), walk = smooth(.3, 2.2, c.since('teddy'));
  show(biscuit, 6, 0, -5, big, -28);
  if (k < 1) show(beast, -4, 0, -1, lerp(1.15, .25, k), 30 + k * 360);
  put(tyler, { ...(walk > 0 ? POSES.run(c.t * 9) : POSES.stand(c.t)), x: lerp(-1, -10, walk), z: 2.5, yaw: walk > 0 ? -80 : -30, armL: [80, -10, 40], armR: [80, -10, 40], face: c.said('teddy') ? 'worry' : 'shock' });
  if (k >= 1) show(teddy, lerp(-1, -10, walk) + (walk > 0 ? -1.2 : -.3), 1.5, 3.6, .3, walk > 0 ? -50 : -10);
  return { set: open, sky: '#7cc6ff', cam: glide(cam(-1.5, 4.5, 0, 24), cam(-2.5, 4, 0, 20), c.u) };
});
const giant = (c, x = 4.2) => { show(biscuit, x, 0, -5, big, -14); breathe(biscuit, c, big); };
shot('chair', (c) => {
  giant(c); put(noah, { ...POSES.shrug(), x: -3, z: 2, yaw: 26, face: 'awkward' });
  put(zara, { ...POSES.stand(c.t), x: 1.4, z: 3, yaw: -38, head: c.said('All') ? [0, -16, 0] : [-30, 20, 0], face: c.said('All') ? 'sideeye' : 'shock' });
  return { set: open, sky: '#8ecbff', cam: glide(cam(0, 5.4, 0, 27, 0, 1.5), cam(0, 4.8, 1, 23, 0, 1), c.u) };
});
shot('not', (c) => { giant(c); put(noah, { ...POSES.stand(c.t), x: -1, z: 3, yaw: 14, head: [10, 16, 0], face: 'awkward' }); return { set: open, sky: '#8ecbff', cam: glide(cam(-1, 4.6, 3, 11), cam(-1, 4.7, 3, 9), c.u) }; });
shot('cat', (c) => {
  show(biscuit, 6, 0, -5, big, -24);
  const s = track(c.el, [[0, .15], [c.el - c.since('crawled'), .35], [c.el - c.since('grew'), .5], [c.el - c.since('him.') + .2, 2.6]]);
  show(kitty, lerp(-3, -6, smooth(.3, 2.6, s)), 0, lerp(4, -5, smooth(.3, 2.6, s)), s, 22);
  put(zara, { ...POSES.stand(c.t), x: -1.6, z: 4, yaw: 14, face: c.said('him.') ? 'happy' : 'smile' }); put(noah, { ...POSES.stand(c.t), x: 2.2, z: 4, yaw: -14, head: [-20, 0, 0], face: c.said('grew') ? 'shock' : 'smile' });
  return { set: open, sky: '#8ecbff', cam: glide(cam(0, 3.6, 4, 17), cam(0, 6, -1, 34, 0, 1.5), smooth(.3, .85, c.u)), shake: c.said('grew') ? .1 * Math.exp(-c.since('grew') * 2) : 0 };
});
const pets = (c) => { show(biscuit, 6, 0, -5.5, big, -24); show(kitty, -6, 0, -5, 2.6, 24); breathe(biscuit, c, big); breathe(kitty, c, 2.6); };
const pairUp = (c, nf, zf) => { put(zara, { ...POSES.stand(c.t), x: -1.85, z: 4, yaw: 24, armR: [8, 40, 0], head: [0, 14, 0], face: zf }); put(noah, { ...POSES.stand(c.t), x: 1.85, z: 4, yaw: -24, armL: [8, 40, 0], head: [0, -14, 0], face: nf }); };
shot('ask', (c) => { pets(c); pairUp(c, 'shock', c.said('ask') ? 'worry' : 'happy'); return { set: open, sky: '#ffc6a8', cam: glide(cam(-.4, 4.4, 4, 14), cam(-.7, 4.5, 4, 12.5), c.u) }; });
shot('yes', (c) => {
  pets(c); pairUp(c, 'happy', c.said('finished.') ? 'happy' : 'shock');
  hearts.forEach((h, i) => show(h, ((i * 37) % 9) - 4, ((i * 53) % 7) + 3 + c.el * (1.5 + i % 3), 3, .7 + (i % 3) * .3));
  return { set: open, sky: '#ff9fc0', cam: glide(cam(0, 4.4, 4, 14), cam(0, 6, 0, 28, 0, 1), c.u) };
});
shot('sock', (c) => {
  show(biscuit, 1.6, 0, -3, big, -10); breathe(biscuit, c, big);
  put(noah, { ...POSES.stand(c.t), x: -4.2, z: 3, yaw: 40, armR: [130, 10, 20], head: [-20, 16, 0], face: c.said('anymore.') ? 'sideeye' : 'awkward' });
  const k = easeOut(c.el / .8); show(sock, lerp(-2.6, 1.3, k), lerp(5.4, 10.4, k) + (c.said('anymore.') ? -.3 * c.since('anymore.') : 0), lerp(3, -2, k), 1); sock.rotation.z = -.3 * k;
  return { set: open, sky: '#8ecbff', cam: glide(cam(0, 6.4, -1, 30, 0, 1.5), cam(-.5, 6, -1, 27, 0, 1.5), c.u) };
});
shot('lose', (c) => {
  seat(c); show(desks[0], .2, 0, .6);
  put(noah, { ...POSES.sit(c.t), x: .2, z: -1.2, yaw: 20, head: [0, 30, 0], face: c.said('lose') ? 'worry' : 'focus' });
  return { set: room, cam: glide(cam(1.8, 3.8, 0, 17, 0, 2), cam(1.8, 3.8, 0, 13.5, 0, 1.6), c.u) };
});
shot('loop', (c) => {
  if (c.said('when')) return opening(c, 0, false, 0);
  pets(c); pairUp(c, 'happy', 'happy');
  return { set: open, sky: '#ff9fc0', cam: glide(cam(0, 4.4, 4, 15), cam(0, 4.6, 4, 17), c.u) };
});
