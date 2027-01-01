// "My shadow just asked my crush out."
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER);
const DARK = '#17142a';
const shade = (spec) => {
  const K = actor({ ...spec, shirt: DARK, pants: DARK, shoes: DARK, skin: DARK, skirt: undefined, badge: undefined, face: {}, hair: [spec.hair[0], DARK] });
  for (const s of [-1, 1]) add(K.head, ball(.11), glowing('#ffffff', 1), s * .27, .08, .84);
  return K;
};
const mine = shade(NOAH), hers = shade(ZARA);

// ---- sets
const classroom = (wall) => {
  const set = makeSet();
  makeRoom(set, { w: 30, d: 40, back: -12, h: 16, wall });
  chalkboard(set, 0, 9, -11.8, 12, 4.6, (g, w, h) => chalk(g, 'CLASS 7B', w / 2, h * .34, h * .22, '#ffffff', 4));
  for (const x of [-8, 8]) { PROPS.desk(set, x, -7); PROPS.chair(set, x, -8.9); PROPS.window(set, x * 1.35, 7, -11.9); }
  return set;
};
const room = classroom('#d9ecd2');
const night = classroom('#1f2650');                                            // lights off
const floor = new THREE.Mesh(new THREE.PlaneGeometry(60, 60), new THREE.MeshStandardMaterial({ color: '#232844', roughness: 1 }));
floor.rotation.x = -Math.PI / 2; floor.position.y = .02; night.add(floor);

const bouquet = () => {
  const g = prop(group(scene));
  add(g, block(.5, .7, .5, { r: .12 }), '#ffffff', 0, .1, 0);
  [['#ff4f7b', -.4, .75], ['#ffc928', .4, .75], ['#ff8fb0', 0, 1.0], ['#f0382f', -.15, .6], ['#8d55ff', .2, .9]].forEach(([c, x, y]) => { add(g, tube(.04, .6, { seg: 6 }), '#59b84a', x * .5, y - .3, 0); add(g, ball(.27), c, x, y, .1); });
  return g;
};
const flowers = bouquet();
const phone = prop(group(scene));
add(phone, block(.55, .95, .12, { r: .08 }), '#2a2a33', 0, 0, 0); add(phone, ball(.22), glowing('#fff6b0', 1), 0, .5, .1);

const give = { armL: [70, 8, 20], armR: [70, 8, 20] };                          // both hands out front
const low = (c) => ({ ...POSES.stand(c.t), ...give, legL: [88, 4, 100], legR: [-10, 4, 96], air: true, y: -.55 });   // one knee
const stand = (c, o) => ({ ...POSES.stand(c.t), ...o });

const coverSet = burst('#ffd9ee', '#6a2fd0');
const COVER = { at: 1.2, lines: [['YOUR SHADOW', 132, '#ffffff', 340, -3], ['ASKED HER', 136, '#ffe03d', 520, -3]], scene: (c) => {
  put(mine, stand(c, { ...give, x: -.6, y: -.9, z: 1.4, yaw: 16 }), .86); show(flowers, .9, 1.5, 2.6, 1.15);
  put(zara, stand(c, { x: 2.9, y: -.9, z: 1, yaw: -34, face: 'shock' }), .72);
  put(noah, { ...POSES.yell(.1), x: -3.2, y: -.9, z: 1.6, yaw: 20, face: 'scared' }, .66);
  return { set: coverSet, cam: cam(0, 3.6, 0, 15.5, 0, .2) };
} };

const opening = (c, el, u) => {
  put(mine, { ...low(c), x: -.7, z: 2, yaw: 44 }, 1.12);
  show(flowers, .9, 2.3 + .08 * Math.sin(c.t * 8), 3, 1.25);
  put(zara, stand(c, { x: 3.1, z: 1.4, yaw: -50, face: 'shock' }));
  put(noah, stand(c, { x: -3.9, z: -.5, yaw: 36, armL: [120, 20, 60], armR: [120, 20, 60], face: 'scared' }));
  townRule(c, 'SHADOWS ASK', 'YOUR CRUSH OUT');
  return { set: room, cam: glide(cam(0, 2.8, 0, 23, 0, 3), cam(0, 2.8, 0, 19, 0, 3), u), shake: el < 1 ? .15 * Math.exp(-el * 3) : 0 };
};
shot('hook', (c) => opening(c, c.el, c.u));
shot('rule', (c) => {
  const go = easeOut(c.since('does') / .7);
  put(noah, stand(c, { x: -2.6, z: -1, face: 'awkward' })); put(mine, stand(c, { x: lerp(-2.4, 2.6, go), z: 1.5, yaw: 20, armR: [172, 18, 10] }));
  c.tag('SHADOW = BRAVE YOU', { size: 68, y: 300 });
  return { set: room, cam: glide(cam(0, 3, 0, 21, 0, 3), cam(0, 3, 0, 18, 0, 3), c.u) };
});
shot('lose', (c) => {
  put(noah, stand(c, { x: -1.9, z: 2.2, yaw: 20, face: c.said('forever.') ? 'scared' : 'worry' }));
  put(mine, { ...POSES.run(c.t * 7), x: lerp(-.2, 2.2, c.u), z: -1, yaw: 76 });
  put(zara, stand(c, { x: 4.6, z: -1, yaw: -60 }));
  c.tag('ONE TRY', { size: 110, y: 300 });
  return { set: room, cam: glide(cam(.6, 3.2, 0, 20, 0, 2.4), cam(.6, 3.2, 0, 17, 0, 2), c.u) };
});
shot('grab', (c) => {
  const k = smooth(0, .55, c.el);
  put(mine, stand(c, { x: 1.6, z: -.5, yaw: 40, head: [0, -20, 0] }));
  put(noah, { ...POSES.land(), x: lerp(-6, .2, k), y: k < 1 ? Math.sin(Math.PI * k) * 2.4 : -.6, z: 2, yaw: 74, lean: lerp(10, 78, k), face: c.said('floor.') ? 'worry' : 'yell' });
  return { set: room, cam: glide(cam(0, 2.6, 0, 18, 0, 3), cam(0, 2.2, 0, 15, 0, 3), c.u), shake: c.said('floor.') ? .25 * Math.exp(-c.since('floor.') * 4) : 0 };
});
shot('dark', (c) => {
  const off = c.said('lights.');
  put(noah, stand(c, { x: -1.6, z: 2, yaw: 14, face: c.said('shadow.') ? 'grin' : 'focus', armR: off ? [0, 6, 8] : [120, 30, 10] }));
  if (!off) put(mine, stand(c, { x: 2.4, z: .5, yaw: -16 }));
  if (c.said('shadow.')) c.tag('NO SHADOW', { size: 104, y: 320, tilt: -4 });
  return { set: off ? night : room, sky: off ? '#141a38' : undefined, cam: glide(cam(0, 3.2, 0, 17, 0, 2), cam(-.4, 3.2, 0, 14, 0, 2), c.u) };
});
shot('phone', (c) => {
  const on = c.said('light.');
  put(noah, stand(c, { x: -2.6, z: 1.5, yaw: 30, face: on ? 'shock' : 'grin' }));
  put(zara, stand(c, { x: 2.4, z: 2, yaw: -40, armR: [90, 4, 6], face: 'smile' }));
  if (on) { show(phone, 1.35, 3.25, 3, 1.1, -30); put(mine, stand(c, { x: -3.8, z: -4.5, yaw: 20 }), 1.2); }
  return { set: night, sky: '#141a38', cam: glide(cam(0, 3.2, 0, 18, 0, 2.2), cam(0, 3.2, 0, 16, 0, 2), c.u) };
});
const huge = (c, s = 2.1, x = -2.2) => put(mine, stand(c, { ...give, x, z: -4, yaw: 24 }), s);
shot('big', (c) => {
  const s = track(c.el, [[0, 1], [c.el - c.since('huge,'), 1.15], [c.el - c.since('huge,') + .45, 2.1]]);
  huge(c, s); if (c.said('flowers.')) show(flowers, -.4, 5.6, -1.6, 2.3 * back(easeOut(c.since('flowers.') / .3)));
  put(noah, stand(c, { x: -2.4, z: 2.6, yaw: 34, head: [-24, 0, 0], face: 'shock' })); put(zara, stand(c, { x: 2.8, z: 2, yaw: -30, head: [-20, 0, 0], face: c.said('flowers.') ? 'happy' : 'shock' }));
  return { set: night, sky: '#141a38', cam: glide(cam(0, 4, 0, 21, 0, 1.5), cam(0, 5, 0, 27, 0, 1), c.u), shake: c.said('huge,') ? .2 * Math.exp(-c.since('huge,') * 3) : 0 };
});
shot('yell', (c) => {
  put(noah, { ...POSES.yell(c.t), x: -1.8, z: 2, yaw: 40 }); put(zara, stand(c, { x: 2.2, z: 1.6, yaw: -40, face: c.said('like') ? 'worry' : 'smile' }));
  return { set: room, cam: glide(cam(0, 3.4, 0, 15, 0, 1.6), cam(0, 3.4, 0, 12.5, 0, 1.4), c.u), shake: c.said('yell,') ? .06 : 0 };
});
shot('sad', (c) => {
  if (!c.said('Your')) { put(zara, stand(c, { x: 0, z: 2, head: [22, 0, 0], face: 'worry' })); show(flowers, 1.7, .1, 3, .9); return { set: room, cam: glide(cam(0, 3.4, 2, 10, 0, 1), cam(0, 3.2, 2, 8.5, 0, .8), c.u) }; }
  const hit = c.said('smacks');
  put(mine, stand(c, { x: 1.7, z: 1.4, yaw: -64, armR: hit ? [96, -30, 6] : [150, 40, 20] }), 1.15);
  put(noah, { ...(hit ? POSES.flail(c.t * .4) : POSES.stand(c.t)), air: false, x: hit ? -2.2 : -1.3, z: 1.8, yaw: 50, roll: hit ? -22 : 0, face: hit ? 'wince' : 'shock' });
  return { set: room, cam: cam(0, 3.2, 1, 15, 0, 1.6), shake: hit ? .22 * Math.exp(-c.since('smacks') * 4) : 0 };
});
shot('hers', (c) => {
  const k = easeOut(c.since('snatches') / .45);
  put(mine, stand(c, { x: -2.6, z: .8, yaw: 60, face: 'shock' }));
  put(hers, c.said('snatches') ? stand(c, { ...give, x: lerp(3.6, -.2, k), z: 1.4, yaw: -66 }) : stand(c, { x: 3.6, z: -1, yaw: -30 }));
  show(flowers, c.said('snatches') ? lerp(-1.5, -1.2, k) : -1.5, 2.2, 2, .95);
  put(zara, stand(c, { x: 4.6, z: 0, yaw: -34, face: c.said('snatches') ? 'shock' : 'worry' }));
  put(noah, stand(c, { x: -4.6, z: 0, yaw: 34, face: 'shock' }));
  return { set: room, cam: glide(cam(0, 3, 0, 23, 0, 3), cam(0, 3, 0, 20, 0, 2.6), c.u), shake: c.said('snatches') ? .12 * Math.exp(-c.since('snatches') * 3) : 0 };
});
const pair = (c, nf) => { put(zara, stand(c, { x: -1.4, z: 3, yaw: 30, head: [0, 14, 0], armR: [8, 36, 0], face: 'happy' })); put(noah, stand(c, { x: 1.4, z: 3, yaw: -30, head: [0, -14, 0], armL: [8, 36, 0], face: nf })); };
const shadows = (c) => { put(hers, stand(c, { ...give, x: -3.9, z: -1.5, yaw: 50 })); put(mine, stand(c, { ...give, x: 3.9, z: -1.5, yaw: -50 })); show(flowers, 0, 2.9, -2.4, 1.3); };
shot('zara', (c) => { shadows(c); pair(c, c.said('September,') ? 'happy' : 'shock'); return { set: room, cam: glide(cam(0, 3.6, 1, 18, 0, 2), cam(0, 3.6, 1, 15, 0, 1.6), c.u) }; });
shot('loop', (c) => {
  if (c.said('because')) return opening(c, 0, 0);
  shadows(c); pair(c, 'happy');
  return { set: room, cam: glide(cam(0, 3.6, 1, 16, 0, 2), cam(0, 3.6, 1, 18, 0, 2.4), c.u) };
});
