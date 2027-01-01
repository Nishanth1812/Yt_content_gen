// "I lied about having a girlfriend"
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER), lunch = actor(LUNCH);
const crowd = EXTRAS.map((s) => actor(s));

// ---- sets
const hall = makeSet();
makeRoom(hall, { w: 24, d: 34, back: -10, wall: '#cfe6f7' });
for (let i = 0; i < 14; i++) { const x = -10.4 + i * 1.6; add(hall, block(1.5, 6.4, .7, { r: .08 }), i % 2 ? '#2f7be0' : '#4a92ee', x, 3.2, -9.5); add(hall, block(.16, .7, .1, { r: .03 }), '#ffffff', x + .45, 3.6, -9.1); }
PROPS.bunting(hall, -11, 11, 11.8, -9.2, 18);
const speaker = group(hall, 6.5, 8.6, -9); add(speaker, block(2, 2, .8, { r: .2 }), '#4a4d57'); add(speaker, ball(.6), '#22242a', 0, 0, .4);

const canteen = makeSet();
makeRoom(canteen, { w: 24, d: 34, back: -10, wall: '#ffd9b8' });
add(canteen, block(12, 3, 2.4, { r: .2 }), '#d9dde4', 0, 1.5, -5);
['#f0382f', '#59b84a', '#ffc928', '#f6b73c', '#2aa7a0'].forEach((c, i) => add(canteen, ball(.55), c, -4 + i * 2, 3.4, -4.6));
sign(canteen, 0, 7.4, -9.8, 6, 1.8, ['CANTEEN']);

const room = makeSet();
makeRoom(room, { w: 26, d: 40, back: -16, wall: '#f6e7cb' });
chalkboard(room, 0, 8, -15.8, 12, 5, (g, w, h) => chalk(g, 'ASSEMBLY', w / 2, h * .34, h * .22, '#ffffff', 5));
PROPS.bunting(room, -12, 12, 11.8, -15.6, 20);
for (const z of [-9, -2]) for (const s of [-1, 1]) PROPS.window(room, s * 12.85, 6.6, z, -s * 90);

const COUNT = { size: 84, y: 300 };
const audience = (c, rows, look, face, cheer) => crowd.forEach((K, i) => {
  const col = i % 4, row = Math.floor(i / 4); if (row >= rows) return;
  const x = -6 + col * 4 + (row ? 2 : 0), z = -6.5 - row * 4;
  put(K, { ...(cheer ? POSES.cheer(c.t, i) : POSES.stand(c.t, i)), x, z, yaw: -x * 3, head: look ? [0, -x * 4, 0] : [0, 8 * Math.sin(c.t * 2 + i), 0], face });
});

// ---- shots
const coverSet = burst('#ff9ac1', '#c8146a'), coverHearts = [0, 1, 2, 3, 4].map(heart);
const COVER = { at: 1.2, lines: [['MY LIE', 215, '#ffffff', 340, -3], ['CAME TRUE', 148, '#ffe03d', 550, -3]], scene: (c) => {
  put(noah, { ...POSES.stand(0), x: -1.55, y: 0, z: .4, yaw: 16, armR: [8, 66, 0], armL: [60, 6, 110], head: [-4, -4, -7], face: 'shock' });
  put(zara, { ...POSES.stand(0), x: 1.55, y: 0, z: .4, yaw: -16, armL: [8, 66, 0], head: [2, -6, 9], face: 'happy' });
  [[-2.9, 6.6, 0, 1.6], [2.9, 6.9, -.5, 2.1], [0, 6.2, -1, 3], [-3.1, 2.0, 1, 1.3], [3.1, 1.6, 1, 1.5]].forEach(([x, y, z, s], i) => show(coverHearts[i], x, y, z, s));
  return { set: coverSet, cam: cam(0, 3.8, 0, 10.4, 0, .4) };
} };
const opening = (c, el, hit, u) => {
  const k = smooth(0, 2.2, el), yank = .5 + .5 * Math.sin(el * 11);
  put(noah, { ...POSES.stand(c.t), x: lerp(-2.7, -1.9, k) + .2 * yank, z: 0, yaw: 18, side: -9 - 6 * yank, armR: [6, 82, 0], armL: [60, 20, 80], head: [0, -6, 8], face: hit ? 'yell' : 'scared' });
  put(zara, { ...POSES.stand(c.t, 2), x: 2, z: 0, yaw: -18, armL: [6, 70, 0], head: [4, -14, 0], face: hit ? 'happy' : 'shock' });
  c.tag('BELIEVED 2/3', { size: 86, y: 310 });
  return { set: hall, cam: glide(cam(0, 3.9, 0, 16.5), cam(0, 3.9, 0, 14.5), u) };
};
shot('hook', (c) => opening(c, c.el, c.said('real.'), c.u));
shot('rule', (c) => {
  const n = c.said('real.') ? 3 : c.said('three') ? 2 : 1;
  crowd.slice(0, n).forEach((K, i) => put(K, { ...(n === 3 ? POSES.cheer(c.t, i) : POSES.stand(c.t, i)), x: [0, -2.9, 2.9][i], z: i ? -1 : 0, face: n === 3 ? 'happy' : 'smile' }));
  c.tag('3 BELIEVE = REAL', { size: 68, y: 300 });
  return { set: hall, cam: glide(cam(0, 4.2, 0, 16), cam(0, 4.2, 0, 13.5), c.u) };
});
shot('lie', (c) => {
  put(noah, { ...POSES.stand(c.t), x: 0, z: 0, armL: c.said('Zara') ? [10, 30, 100] : [20, 20, 30], armR: [30, 30, 60], lean: -4, face: c.said('Zara') ? 'grin' : 'worry' });
  put(tyler, { ...POSES.stand(c.t), x: -4.2, z: -2, yaw: 35, face: 'smile' });
  put(lunch, { ...POSES.stand(c.t, 3), x: 4.2, z: -2, yaw: -35, face: 'smile' });
  return { set: canteen, cam: glide(cam(0, 4, 0, 14), cam(0, 4.3, 0, 10), c.u) };
});
shot('one', (c) => {
  put(tyler, { ...POSES.stand(c.t), x: 0, z: 0, head: [8 * Math.sin(c.t * 14), 0, 0], armR: [120, 20, 40], face: 'grin' });
  if (c.said('believed')) c.tag('BELIEVED 1/3', COUNT);
  return { set: canteen, cam: glide(cam(0, 4.2, 0, 11), cam(0, 4.4, 0, 9.5), c.u) };
});
shot('two', (c) => {
  put(lunch, { ...POSES.stand(c.t), x: 0, z: 0, armL: [130, 0, 130], armR: [130, 0, 130], head: [0, 0, 8 * Math.sin(c.t * 8)], face: 'happy' });
  c.tag(c.said('lady.') ? 'BELIEVED 2/3' : 'BELIEVED 1/3', COUNT);
  return { set: canteen, cam: glide(cam(0, 4.2, 0, 11), cam(0, 4.4, 0, 9.5), c.u) };
});
shot('hand', (c) => {
  const k = smooth(0, 1.2, c.el);
  put(noah, { ...POSES.run(c.t * 10), x: lerp(-3.4, -.6, k), z: 0, yaw: 62, armR: [92, 4, 0], armL: [-30, 30, 20], lean: -18, face: 'scared' });
  put(zara, { ...POSES.stand(c.t), x: 4.2, z: 0, yaw: -20, face: 'smile' });
  c.tag('BELIEVED 2/3', COUNT);
  return { set: hall, cam: glide(cam(.4, 3.9, 0, 17), cam(.8, 3.9, 0, 14), c.u) };
});
shot('choose', (c) => {
  put(noah, { ...POSES.stand(c.t), x: 0, z: 0, armL: [40, 20, 90], armR: c.said('stuck') ? [10, 10, 20] : [95, 10, 10], head: c.said('stuck') ? [18, 0, 0] : [0, 0, 0], face: 'worry' });
  put(zara, { ...POSES.stand(c.t, 2), x: 4.4, z: -5, yaw: -10, face: 'smile' });
  c.tag('BELIEVED 2/3', COUNT);
  return { set: hall, cam: glide(cam(0, 4.2, 0, 12), cam(0, 4.5, 0, 9), c.u) };
});
shot('truth', (c) => {
  put(noah, { ...(c.said('fake!') ? POSES.yell(c.t) : POSES.stand(c.t)), x: 0, z: 1, y: 0, face: c.said('fake!') ? 'yell' : 'worry' });
  audience(c, 2, true, 'shock');
  c.tag('BELIEVED 2/3', COUNT);
  return { set: room, cam: glide(cam(0, 4, 0, 16), cam(0, 4.3, 0, 12), c.u), shake: c.said('fake!') ? .1 * Math.exp(-c.since('fake!') * 3) : 0 };
});
shot('nothing', (c) => {
  const laugh = c.said('believed');
  c.tag('BELIEVED 2/3', COUNT);
  audience(c, 2, false, laugh ? 'happy' : 'blink', false);
  put(noah, { ...POSES.stand(c.t), x: 0, z: 1, head: [0, 14 * Math.sin(c.el * 4), 0], face: c.said('Rude.') ? 'sideeye' : laugh ? 'awkward' : 'worry' });
  if (laugh) crowd.slice(0, 4).forEach((K, i) => c.over('HA', -5.2 + i * 3.4, 6.2 + jump(c.t + i, 9, .5), -6.5, { size: 84, tilt: i % 2 ? 10 : -10 }));
  return { set: room, cam: glide(cam(0, 4.2, -2, 17), cam(0, 4.2, -2, 19), c.u) };
});
shot('stood', (c) => {
  const up = smooth(0, .4, c.el);
  put(zara, { ...mix(POSES.sit(c.t), { ...POSES.stand(c.t), armR: c.said('believe') ? [150, 20, 20] : [0, 6, 8] }, up), x: 0, z: 0, face: c.said('believe') ? 'focus' : 'smile' });
  audience(c, 2, true, 'shock');
  return { set: room, cam: glide(cam(0, 4, 0, 13), cam(0, 4.5, 0, 9.5), c.u) };
});
shot('three', (c) => {
  const k = smooth(c.el < 0 ? 0 : .5, 1.3, c.el);
  put(noah, { ...POSES.stand(c.t), x: lerp(-4.2, -1.85, k), z: 0, armR: [6, 74, 0], head: [0, -14, 0], face: 'shock' });
  put(zara, { ...POSES.stand(c.t), x: 1.85, z: 0, armL: [6, 74, 0], head: [0, 14, 0], face: 'happy' });
  c.tag('BELIEVED 3/3', COUNT);
  return { set: room, cam: glide(cam(0, 3.9, 0, 15.5), cam(0, 3.9, 0, 13.5), c.u), shake: c.said('mine.') ? .12 * Math.exp(-c.since('mine.') * 5) : 0 };
});
const pair = (c, noahFace, zaraFace) => {
  put(noah, { ...POSES.stand(c.t), x: -1.85, z: 0, yaw: 22, armR: [6, 58, 0], head: [0, 16, 0], face: noahFace });
  put(zara, { ...POSES.stand(c.t, 2), x: 1.85, z: 0, yaw: -22, armL: [6, 58, 0], head: [0, -16, 0], face: zaraFace });
};
shot('monday', (c) => { pair(c, c.said('lied') ? 'shock' : 'worry', c.said('too.') ? 'grin' : 'awkward'); return { set: room, cam: glide(cam(.5, 4.3, 0, 13), cam(.9, 4.4, 0, 11), c.u) }; });
shot('got2', (c) => { pair(c, 'smile', 'worry'); c.tag('HER LIE 2/3', { size: 86, y: 310 }); return { set: room, cam: glide(cam(0, 4.2, 0, 14), cam(0, 4.2, 0, 13), c.u) }; });
shot('believe', (c) => { pair(c, 'shock', 'worry'); return { set: room, cam: glide(cam(1.6, 4.5, 0, 8.5), cam(1.8, 4.6, 0, 7), c.u) }; });
shot('did', (c) => {
  pair(c, c.said('did.') ? 'happy' : 'smile', c.said('did.') ? 'happy' : 'worry');
  if (c.said('did.')) c.tag('HER LIE 3/3', { size: 86, y: 310 });
  return { set: room, cam: glide(cam(0, 4.2, 0, 12.5), cam(0, 4.2, 0, 14.5), c.u) };
});
shot('real', (c) => {
  put(noah, { ...POSES.stand(c.t), x: -1.8, z: 1, yaw: 24, head: [0, 14, 0], face: c.said('like') ? 'worry' : 'awkward' });
  put(zara, { ...POSES.stand(c.t, 2), x: 2.4, z: -3, yaw: -6, face: 'happy' });
  c.tag('BELIEVED 2/3', COUNT);
  return { set: hall, cam: glide(cam(-.4, 4.2, 0, 14), cam(-.9, 4.4, .5, 11), c.u) };
});
shot('loop', (c) => {
  if (c.said('since')) return opening(c, 0, false, 0);
  pair(c, 'happy', 'happy');
  return { set: room, cam: glide(cam(0, 4.2, 0, 13), cam(0, 4.2, 0, 15), c.u) };
});
// tighter framing for the story shots; the cover keeps its own
for (const id in SHOTS) { const f = SHOTS[id]; SHOTS[id] = (c) => { camera.zoom = 1.18; camera.updateProjectionMatrix(); return f(c); }; }
