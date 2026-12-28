// "My crush's name is floating over my head."
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER), cruz = actor(CRUZ), lunch = actor(LUNCH);
const crowd = EXTRAS.slice(0, 3).map((s) => actor(s));

// ---- sets
const room = makeSet();
makeRoom(room, { w: 30, d: 40, back: -12, h: 20, wall: '#d9ecd2' });
chalkboard(room, 0, 9, -11.8, 12, 4.6, (g, w, h) => chalk(g, 'CLASS 7B', w / 2, h * .34, h * .22, '#ffffff', 4));
for (const x of [-8, 8]) { PROPS.desk(room, x, -7); PROPS.chair(room, x, -8.9); PROPS.window(room, x * 1.35, 7, -11.9); }

// ---- the floating names
const label = (lines, bg, w = 3.6, h = 1.5) => prop(sign(scene, 0, 0, 0, w, h, lines, bg, '#ffffff', '#ffffff'));
const zName = label(['ZARA'], '#ff2f7e'), nName = label(['NOAH'], '#2f6bff'), tName = label(['TYLER'], '#26262f'), lName = label(['LUNCH', 'LADY'], '#e0663a', 3.6, 2.4);
const others = [['MAX', '#8d4dff'], ['MIA', '#22a06b'], ['BEN', '#d9822b']].map(([n, c]) => label([n], c, 2.8, 1.3));
const float = (o, c, x, y, z, s = 1) => show(o, x, y + .18 * Math.sin(c.t * 3 + x), z, s);

const hat = prop(group(scene)); add(hat, block(2.2, .3, 2.2, { r: .12 }), '#3a2a5c', 0, 0, 0); add(hat, block(1.6, 2.0, 1.6, { r: .3 }), '#4d379c', 0, 1.1, 0); add(hat, block(1.66, .4, 1.66, { r: .12 }), '#ffc928', 0, .4, 0);
const umbrella = prop(group(scene)); add(umbrella, once('umb', () => shaded(new THREE.ConeGeometry(2.7, 1.3, 10), .1)), '#ffd93d', 0, 0, 0); add(umbrella, ball(.2), '#e8463f', 0, .75, 0); add(umbrella, tube(.1, 3.4), '#3a3f55', 0, -1.7, 0);
const hearts = [...Array(8)].map(() => prop(add(scene, badge('heart'), '#ff4f7b', 0, 0, 0)));
const rain = (c, speed = 1.5) => hearts.forEach((h, i) => show(h, ((i * 37) % 9) - 4, ((i * 53) % 7) + 3 + c.el * (speed + i % 3 * .5), -1, .7 + (i % 3) * .3));

const coverSet = burst('#ffd0e4', '#c2185b');
const COVER = { at: 1.0, lines: [['EVERYONE', 158, '#ffffff', 430, -3], ['KNOWS', 250, '#ffe03d', 680, -3]], scene: (c) => {
  put(noah, { ...POSES.panic(.3), x: 0, y: -5.2, z: 2.4, face: 'shock' }, 1.08);
  show(zName, 0, 2.9, 2.6, 1.35);
  return { set: coverSet, cam: cam(0, 3.4, 0, 17, 0, .2) };
} };

const opening = (c, el) => {
  put(noah, { ...POSES.panic(el * .7), x: 0, z: 0, face: 'shock' }, 1.1);
  show(zName, 0, 7.6 + .18 * Math.sin(el * 3), .4, 1.25);
  return { set: room, cam: glide(cam(0, 4.8, 0, 19, 0, .8), cam(0, 5.0, 0, 16.5, 0, .6), clamp(el / 2.5)) };
};
shot('hook', (c) => opening(c, c.el));
shot('rule', (c) => {
  [-4.2, 0, 4.2].forEach((x, i) => { put(crowd[i], { ...POSES.stand(c.t, i), x, z: -1, face: c.said('everybody') ? ['shock', 'awkward', 'worry'][i] : 'smile' }); const k = clamp((c.since('like') - i * .25) / .3); if (k > 0) float(others[i], c, x, 7, -1, back(k)); });
  return { set: room, cam: glide(cam(0, 4, 0, 27, 0, 2), cam(0, 4.2, 0, 24, 0, 1.5), c.u) };
});
shot('tyler', (c) => {
  put(tyler, { ...POSES.cheer(c.t), x: 0, z: 0, face: c.said('talk') ? 'awkward' : 'grin' }, 1.05);
  float(tName, c, 0, 7.7, .2, 1.1);
  return { set: room, cam: glide(cam(0, 4.8, 0, 19, 0, .5), cam(0, 5, 0, 16, 0, .5), c.u) };
});
shot('cruz', (c) => {
  put(cruz, { ...POSES.stand(c.t), x: -1.8, z: 0, yaw: 14, head: [12, 0, 0], face: 'awkward' });
  put(lunch, { ...POSES.cheer(c.t), x: 2.8, z: -3, yaw: -20, face: 'happy' });
  const k = clamp(c.since("Cruz's") / .3); if (k > 0) float(lName, c, -1.8, 8, .2, back(k));
  return { set: room, cam: glide(cam(0, 4.8, 0, 21, 0, .8), cam(-.3, 4.8, 0, 18, 0, .8), c.u) };
});
shot('mine', (c) => {
  put(noah, { ...POSES.stand(c.t), x: 0, z: 0, head: c.said('popped') ? [-24, 0, 0] : [0, 0, 0], face: c.said('popped') ? 'shock' : 'smile' }, 1.05);
  if (c.said('popped')) float(zName, c, 0, 7.6, .4, lerp(.35, 1.3, easeOut(c.since('popped') / 1.4)) * back(clamp(c.since('popped') / .3)));
  return { set: room, cam: glide(cam(0, 4.6, 0, 17, 0, .6), cam(0, 5, 0, 15, 0, .6), c.u), shake: c.said('Zara.') ? .2 * Math.exp(-c.since('Zara.') * 4) : 0 };
});
shot('hat', (c) => {
  const up = c.said('name') ? easeOut(c.since('name') / 1.1) : 0;
  put(noah, { ...POSES.stand(c.t), x: 0, z: 0, head: up ? [-22, 0, 0] : [0, 0, 0], face: up ? 'worry' : 'focus' });
  show(hat, 0, 5.15 + (1 - clamp(c.el / .35)) * 3, .1, 1);
  float(zName, c, 0, lerp(7.9, 10.4, up), .4, 1.2);
  return { set: room, cam: glide(cam(0, 5.4, 0, 20, 0, .5), cam(0, 6.2, 0, 22, 0, .5), c.u) };
});
const noahHat = (c, x, face, yaw = 0, y = 8.9) => { put(noah, { ...POSES.stand(c.t), x, z: 0, yaw, face }); show(hat, x, 5.15, .1, 1); float(zName, c, x, y, .4, .95); };
const under = (c, x, face, yaw = 0) => { put(zara, { ...POSES.stand(c.t), x, z: .6, yaw, armR: [150, 0, 20], face }); show(umbrella, x + .5, 7.2, .8, 1); umbrella.rotation.z = -.1; };
shot('walks', (c) => {
  noahHat(c, 2.6, c.said('Zara') ? 'shock' : 'worry', -26);
  under(c, lerp(-9, -2, easeOut(c.el / 1.4)), 'awkward', 20);
  return { set: room, cam: glide(cam(0, 4.8, 0, 26, 0, 1), cam(0, 4.8, 0, 22, 0, 1), c.u) };
});
shot('rain', (c) => {
  under(c, -2, 'smile', 16);
  put(noah, { ...POSES.point(c.t * .3), x: 2.6, z: 1.4, yaw: -48, face: 'focus' }); show(hat, 2.6, 5.15, 1.5, 1);
  return { set: room, cam: glide(cam(0, 4.6, .8, 20, 0, 1), cam(.2, 4.6, .8, 18, 0, 1), c.u) };
});
shot('mind', (c) => { under(c, 0, 'sideeye'); return { set: room, cam: glide(cam(0, 4.8, .6, 16, 0, .5), cam(0, 4.8, .6, 13.5, 0, .5), c.u) }; });
shot('grab', (c) => {
  const took = smooth(.2, .9, c.since('grabbed')), tx = c.said('grabbed') ? lerp(.6, 9, smooth(.5, 1.8, c.since('grabbed'))) : lerp(9, .6, easeOut(c.el / .7));
  put(zara, { ...POSES.stand(c.t), x: -2, z: .6, yaw: 16, armR: [150 - took * 130, 0, 20], face: c.said('grabbed') ? 'shock' : 'awkward' });
  put(tyler, { ...POSES.run(c.t * 10), x: tx, z: 1.8, yaw: c.said('grabbed') ? 80 : -80, armR: [150, 0, 20], face: 'grin' });
  show(umbrella, lerp(-1.5, tx + .5, took), 7.2, lerp(.8, 1.8, took), 1);
  return { set: room, cam: glide(cam(0, 4.6, .6, 24, 0, 1), cam(0, 4.6, .6, 22, 0, 1), c.u) };
});
shot('noah', (c) => {
  put(zara, { ...POSES.stand(c.t), x: 0, z: 0, head: c.said('head,') ? [-20, 0, 0] : [0, 0, 0], face: c.said('Noah.') ? 'worry' : 'shock' }, 1.1);
  if (c.said('giant')) float(nName, c, 0, 7.7, .4, lerp(.5, 1.45, easeOut(c.since('giant') / .8)));
  return { set: room, cam: glide(cam(0, 5, 0, 20, 0, .6), cam(0, 5.2, 0, 16, 0, .6), c.u), shake: c.said('Noah.') ? .25 * Math.exp(-c.since('Noah.') * 4) : 0 };
});
const two = (c, nf, zf, bump = 0) => {
  const b = bump * Math.abs(Math.sin(c.t * 7)) * .35;
  put(noah, { ...POSES.stand(c.t), x: 2, z: 1, yaw: -22, head: [0, -12, 0], face: nf }); put(zara, { ...POSES.stand(c.t), x: -2, z: 1, yaw: 22, head: [0, 12, 0], face: zf });
  float(zName, c, 2.05 - b, 7.3, 1.2, .95); float(nName, c, -2.05 + b, 7.3, 1.25, .95);
};
shot('stare', (c) => { two(c, 'awkward', 'awkward', c.said('names') ? 1 : 0); return { set: room, cam: glide(cam(0, 4.6, 1, 19, 0, .8), cam(0, 4.8, 1, 17, 0, .8), c.u) }; });
shot('say', (c) => { two(c, 'worry', c.said('say') ? 'happy' : 'smile'); return { set: room, cam: glide(cam(-.8, 4.8, 1, 17), cam(-1.1, 4.8, 1, 14.5), c.u) }; });
shot('broke', (c) => {
  two(c, 'awkward', 'shock');
  show(umbrella, .2, .7, 3.6, .8); umbrella.rotation.z = 2.5;
  return { set: room, cam: glide(cam(0, 3.8, 1.5, 22, 0, 3), cam(0, 3.8, 1.5, 19, 0, 2.6), c.u) };
});
shot('laugh', (c) => {
  const fall = smooth(0, .6, c.since('fell'));
  put(noah, { ...POSES.stand(c.t), x: 2, z: 1, yaw: -22, face: c.said('fell') ? 'shock' : 'smile' }); put(zara, { ...POSES.cheer(c.t * 1.3), x: -2, z: 1, yaw: 22, face: 'happy' });
  show(hat, 2 + fall * 2.2, lerp(5.15, .2, fall), 1.1 + fall, 1); hat.rotation.z = -fall * 1.9;
  float(zName, c, 2.05, 7.3, 1.2, .95); float(nName, c, -2.05, 7.3, 1.25, .95);
  return { set: room, cam: glide(cam(0, 4.4, 1, 20, 0, 1), cam(0, 4.6, 1, 18, 0, 1), c.u) };
});
shot('loop', (c) => {
  if (c.said('that')) return opening(c, 0);
  two(c, 'happy', 'happy', 1); rain(c);
  return { set: room, cam: glide(cam(0, 4.6, 1, 19, 0, .8), cam(0, 4.8, 1, 17, 0, .8), c.u) };
});
shot('clock', (c) => {
  put(noah, { ...POSES.panic(c.t * .6), x: 0, z: 0, face: 'scared' }, 1.05);
  float(zName, c, 0, 7.6, .4, 1.3);
  c.tag(c.said('one') ? '0:59' : '1:00', { size: 150, y: 290 });
  return { set: room, cam: glide(cam(0, 5, 0, 19, 0, .6), cam(0, 5, 0, 17, 0, .6), c.u) };
});
