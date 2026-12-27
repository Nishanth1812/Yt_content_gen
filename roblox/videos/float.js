// "My crush made me float"
const noah = actor({ ...NOAH, face: { plaster: true, blush: true } }), zara = actor(ZARA), tyler = actor(TYLER), mum = actor(CRUZ);
const crowd = EXTRAS.slice(0, 4).map((s) => actor(s));

// ---- sets
const room = makeSet();
makeRoom(room, { w: 24, d: 34, back: -10, wall: '#f6e7cb' });
chalkboard(room, -3, 7.6, -9.8, 9, 4.2, (g, w, h) => chalk(g, 'MATHS', w / 2, h * .32, h * .25, '#ffffff', 4));
PROPS.window(room, 6, 6.6, -9.9); PROPS.clock(room, 6, 10.6, -9.8, 11, 58);
for (const x of [-7, 7]) { PROPS.desk(room, x, -5); PROPS.chair(room, x, -6.9); }
const desk = PROPS.desk(room, 0, 1.4, 0, { paper: false, pencil: null }); PROPS.chair(room, 3.6, -.4, 0, '#ff7a5a');
const chair = prop(PROPS.chair(room, 0, 0, 0, '#2f7be0'));
const pencil = prop(group(room)); add(pencil, tube(.13, 2.2, { seg: 6 }), '#ffc928', 0, 0, 0, 0, 0, 90); add(pencil, ball(.16), '#ff8fb0', -1.15, 0, 0);
const gear = prop(group(room)); for (const s of [-1, 1]) add(gear, block(1.5, .7, 1.6, { r: .2 }), '#4a4d57', s * .6, .6, 1.9); add(gear, block(2.0, 2.2, 1.0, { r: .35 }), '#7a5a3a', 0, 3.2, -1.2);
const bowling = prop(group(room)); add(bowling, ball(1.05), plastic('#23243a', { rough: .25 })); for (const [a, b] of [[-.25, .3], [.2, .35], [0, -.02]]) add(bowling, ball(.13), '#8a8fb0', a, b, .98);

const street = makeSet();
makeStreet(street);
PROPS.house(street, 0, -16, 0); PROPS.tree(street, -11, -10, 1.2); PROPS.tree(street, 11, -12, 1.4); PROPS.bush(street, 7, -9, 1.2);
PROPS.cloud(street, -16, 26, -50, 1.6); PROPS.cloud(street, 15, 32, -60, 2);

const yard = makeSet();
add(yard, block(120, 1, 120, { r: .02, shade: 0 }), '#5fbf4f', 0, -.5, 0).castShadow = false;
for (let i = 0, r = rng(9); i < 90; i++) add(yard, once('tuft', () => shaded(new THREE.ConeGeometry(.14, .7, 4), .2)), ['#4aa83e', '#6fd05c'][i % 2], (r() - .5) * 26, .3, r() * 20 - 14);
PROPS.house(yard, -13, -20, 15); PROPS.tree(yard, 10, -14, 1.5);
PROPS.tree(yard, -8, -8, 1.3); PROPS.bush(yard, 6, -5, 1.4); PROPS.cloud(yard, 8, 14, -40, 1.5);
const shoes = group(yard, 0, 0, 0);
for (const s of [-1, 1]) { add(shoes, block(1.7, .9, 2.6, { r: .3 }), '#ffffff', s * 1.3, .45, 0); add(shoes, block(1.75, .28, 2.65, { r: .12 }), '#16b3a9', s * 1.3, .14, 0); for (let i = 0; i < 5; i++) add(shoes, ball(.42), ['#8a8f9a', '#6f7480'][i % 2], s * 1.3 + (i % 3 - 1) * .4, 1.0 + (i > 2 ? .4 : 0), (i % 2) * .5 - .3); }

const air = makeSet();
const puffs_ = [[-9, 2, -18, 1.1], [8, 9, -22, 1.4], [-7, 17, -26, 1.2], [10, -3, -16, 1], [2, 22, -34, 1.6], [-13, -6, -24, 1.3], [12, 26, -30, 1.2], [-3, -10, -20, 1]].map(([x, y, z, s]) => [PROPS.cloud(air, x, y, z, s), y]);
const flyer = prop(bird(air));
const hearts = [...Array(9)].map((_, i) => { const m = add(air, badge('heart'), '#ff4f7b'); prop(m); return m; });
const bubble = prop(group(air)); for (const [a, b, r] of [[0, 0, 2.6], [-2.2, -.4, 1.5], [2.2, -.3, 1.6], [0, 1.6, 1.7]]) add(bubble, ball(r), '#cfdcf5', a, b, -1.6).castShadow = false;

const floaty = (t, s = 0) => ({ air: true, armL: [12 + 8 * Math.sin(t * 2.4 + s), 66, 20], armR: [12 - 8 * Math.sin(t * 2.4 + s), 66, 20], legL: [14 + 10 * Math.sin(t * 2 + s), 8, 24], legR: [-6 - 10 * Math.sin(t * 2 + s), 8, 30], side: 5 * Math.sin(t * 1.6 + s) });
const drift = (c, rate = 1.5) => puffs_.forEach(([g, y]) => { g.position.y = y - c.t % 40 * 0 - c.el * rate; });
const hover = (c, s = 0) => .35 * Math.sin(c.t * 2.2 + s);
const couple = (c, y, noahFace, zaraFace) => {
  put(noah, { ...floaty(c.t), x: -2.1, y: y + hover(c), z: 0, yaw: 24, armR: [10, 80, 4], head: [0, 14, 0], face: noahFace });
  put(zara, { ...floaty(c.t, 2), x: 2.1, y: y + hover(c, 1.5), z: 0, yaw: -24, armL: [10, 80, 4], head: [0, -14, 0], face: zaraFace });
};

const coverSet = burst('#bdf0ff', '#1668d8'), coverHearts = [0, 1, 2, 3, 4].map(heart);
const COVER = { at: 1.1, lines: [["DON'T", 210, '#ffffff', 345, -3], ['BLUSH!', 210, '#ffe03d', 555, -3]], scene: (c) => {
  put(noah, { ...POSES.flail(.4), air: true, x: .9, y: -1.2, z: 0, side: -10, armL: [20, 95, 30], armR: [30, 105, 30], face: 'yell2' }, 1.12);
  put(zara, { ...POSES.stand(0), air: true, x: -2.3, y: -5.3, z: 1.4, yaw: 20, armR: [150, 40, 10], armL: [30, 60, 30], head: [-12, 6, -6], face: 'happy' });
  [[-3.8, 6.4, -1, 2], [3.7, 6.9, -1, 2.6], [3.3, 1.6, 0, 1.8], [-4.0, 3.0, -2, 1.6], [2.4, -1.6, 1, 1.4]].forEach(([x, y, z, s], i) => show(coverHearts[i], x, y, z, s));
  return { set: coverSet, cam: cam(0, 2.7, 0, 16.5, 0, .5) };
} };
const opening = (c, el, hit, u) => {
  put(zara, { ...POSES.sit(c.t), x: 2.8, y: 0, z: -.6, head: [-30, -20, 0], face: 'shock' });
  show(desk, 0, 0, 1.4); desk.visible = true;
  put(noah, { ...POSES.flail(c.t * .5), x: -.4, y: 6.8 + .12 * Math.abs(Math.sin(el * 6)), z: 0, face: 'scared' });
  return { set: room, cam: glide(cam(.6, 8.9, 0, 18, 0, -5), cam(.2, 9.3, 0, 15.5, 0, -5.5), u), shake: hit ? .18 * Math.exp(-c.since('ceiling.') * 5) : 0 };
};
shot('hook', (c) => opening(c, c.el, c.said('ceiling.'), c.u));
shot('rule', (c) => {
  crowd.slice(0, 3).forEach((K, i) => { const up = c.said('blush') ? easeOut((c.since('blush') - i * .2) / 1) * (2 + i * 1.3) : 0; put(K, { ...(up > .1 ? floaty(c.t, i) : POSES.stand(c.t, i)), x: (i - 1) * 3.8, y: up, z: -1.5, face: c.said('blush') ? 'happy' : 'smile' }); });
  return { set: room, cam: glide(cam(0, 4.8, -1.5, 19), cam(0, 5.6, -1.5, 18), c.u) };
});
shot('roof', (c) => {
  put(mum, { ...POSES.stand(c.t), x: -3.4, z: -4, yaw: 30, armR: c.said('him.') ? [150, 30, 30] : [90, 10, 90], head: c.said("He's") ? [-30, 10, 0] : [0, 0, 0], face: 'happy' });
  const up = smooth(0, 1.3, c.since('kissed'));
  put(tyler, { ...(up < 1 ? floaty(c.t) : POSES.sit(c.t)), x: lerp(.6, 0, up), y: lerp(0, 12.6, up), z: lerp(-4, -12, up), face: up < 1 ? 'shock' : 'awkward' });
  return { set: street, sky: '#7cc6ff', cam: glide(cam(0, 5, -5, 27, 0, 2), cam(0, 10.5, -11, 24, 0, 1), smooth(.25, .7, c.u)) };
});
const seated = (c, face) => { put(noah, { ...POSES.sit(c.t), x: 0, y: 0, z: 0, armL: [60, 10, 40], armR: [60, 10, 40], face }); show(chair, 0, 0, 0); };
shot('ready', (c) => {
  seated(c, 'focus');
  show(gear, 0, 0, 0); gear.children[0].visible = gear.children[1].visible = c.said('So'); gear.children[2].visible = c.said('rocks');
  if (c.said('bowling')) show(bowling, 0, 2.3 + 6 * (1 - easeOut(c.since('bowling') / .3)), 1.7, .85);
  return { set: room, cam: glide(cam(0, 3.2, 0, 15, 2.5), cam(0, 3.2, 0, 12.5, 1.5), c.u), shake: c.said('ball.') ? .15 * Math.exp(-c.since('ball.') * 6) : 0 };
});
shot('pencil', (c) => {
  seated(c, c.said('asked') ? 'shock' : 'focus');
  show(gear, 0, 0, 0); gear.children.forEach((m) => (m.visible = true)); show(bowling, 0, 2.3, 1.7, .85);
  show(pencil, .9, 3.6, 2.2, .8); pencil.rotation.z = .5;
  put(zara, { ...POSES.stand(c.t), x: 3.6, z: .6, yaw: -40, lean: 10, armL: [80, 10, 20], head: [4, -8, 8], face: 'happy' });
  return { set: room, cam: glide(cam(1.3, 4, 0, 15), cam(1, 4.2, 0, 13), c.u) };
});
shot('off', (c) => {
  const y = 9 * easeIn(c.el / (c.since('off.') + c.el + .9 || 1.5));
  put(noah, { ...POSES.flail(c.t), x: 0, y: .3 + y, z: 0 }); show(chair, 0, y, -.3); show(bowling, .9, 3 + y * .8, 1.2);
  show(gear, 0, y, 0); gear.children.forEach((m) => (m.visible = true));
  put(zara, { ...POSES.stand(c.t), x: 3.8, z: 0, yaw: -30, head: [-35, 0, 0], face: 'shock' });
  return { set: room, cam: glide(cam(.6, 4.5, 0, 19), cam(.6, 6.4, 0, 18), c.u), shake: .08 };
});
shot('window', (c) => {
  drift(c, 4);
  put(noah, { ...floaty(c.t * 2), x: -1, y: 1 + .6 * c.el, z: 0, face: c.said('bird.') ? 'awkward' : 'scared' });
  show(flyer, lerp(9, 3.2, smooth(0, 1.4, c.el)), 4.6 + .6 * c.el + .3 * Math.sin(c.t * 9), 0, 1.3, -55);
  flyer.userData.wings.forEach((w, i) => (w.rotation.z = (i ? -1 : 1) * .7 * Math.sin(c.t * 18)));
  if (c.said('bird.')) c.over('!?', 3.2, 6.4 + .6 * c.el, 0, { size: 96 });
  return { set: air, sky: '#7cc6ff', cam: glide(cam(.6, 4 + .6 * c.el, 0, 17), cam(.6, 4 + .6 * c.el, 0, 15), c.u) };
});
shot('grab', (c) => {
  drift(c);
  put(noah, { ...floaty(c.t), x: 0, y: 6, z: 0, face: c.said('grabbed') ? 'shock' : 'worry' });
  const reach = easeOut(c.since('grabbed') / .35 + .15);
  put(zara, { ...floaty(c.t, 2), x: 1.2, y: lerp(-4, 1.3, reach), z: .4, armL: [168, 12, 4], face: 'smile' });
  return { set: air, sky: '#8ecbff', cam: glide(cam(0, 5.6, 0, 16), cam(0, 5.6, 0, 13.5), c.u), shake: c.said('grabbed') ? .2 * Math.exp(-c.since('grabbed') * 5) : 0 };
});
shot('zara', (c) => { drift(c); couple(c, 2.2, 'shock', c.said('Floating.') ? 'happy' : 'smile'); return { set: air, sky: '#9ed0ff', cam: glide(cam(1.4, 4.8, 0, 13), cam(0, 4.4, 0, 18.5), smooth(0, .8, c.u)) }; });
shot('cant', (c) => { drift(c); couple(c, 2.2, 'shock', 'smile'); return { set: air, sky: '#9ed0ff', cam: glide(cam(-.3, 5.4, 0, 17), cam(-.6, 5.5, 0, 15.5), c.u) }; });
shot('shoes', (c) => {
  if (!c.said('Her')) { drift(c); couple(c, 2.2, 'shock', 'awkward'); put(zara, { ...floaty(c.t, 2), x: 2.1, y: 2.2, z: 0, yaw: -24, armL: [30, 10, 0], head: [30, 0, 0], face: 'awkward' }); return { set: air, sky: '#9ed0ff', cam: cam(0, 4.4, 0, 18.5) }; }
  if (c.said('rocks.')) c.tag('ROCKS!', { size: 140, y: 420, tilt: -5 });
  return { set: yard, sky: '#8ecbff', cam: glide(cam(0, .9, 0, 11, 0, 4), cam(0, .9, 0, 8.5, 0, 3), c.u) };
});
shot('since', (c) => { drift(c); couple(c, 3, c.said('moved') ? 'shock' : 'smile', 'awkward'); return { set: air, sky: '#ffc6a8', cam: glide(cam(.3, 6, 0, 17), cam(.7, 6.2, 0, 14.5), c.u) }; });
shot('red', (c) => {
  const rise = c.said('faster.') ? c.since('faster.') * 9 : 0;
  drift(c, 2 + rise); couple(c, 3 + .8 * c.el + rise * .4, c.said('I') ? 'happy' : 'awkward', 'happy');
  hearts.forEach((h, i) => show(h, ((i * 37) % 11) - 5, ((i * 53) % 9) + 2 + c.el * (1.5 + i % 3) - 2 + rise * .3, -1 - (i % 3), 1 + (i % 3) * .4));
  return { set: air, sky: '#ff9fc0', cam: glide(cam(0, 6.5 + .8 * c.el, 0, 19), cam(0, 7 + .8 * c.el, 0, 17), c.u), shake: rise ? .06 : 0 };
});
shot('cute', (c) => { drift(c, 1); couple(c, 4, 'focus', 'focus'); return { set: air, sky: '#4a6fd0', cam: glide(cam(0, 6.6, 0, 17), cam(0, 6.6, 0, 16), c.u) }; });
shot('both', (c) => {
  drift(c, 1); couple(c, 2, 'blink', 'blink');
  if (c.said('Tyler.')) { show(bubble, 0, 11.6, -3.2, back(c.since('Tyler.') / .3)); put(tyler, { ...POSES.cheer(c.t), air: true, x: 0, y: 9.3, z: .4, armL: [0, 110, 90], armR: [0, 110, 90], face: 'grin' }, .75); }
  return { set: air, sky: '#4a6fd0', cam: glide(cam(0, 7.4, 0, 20), cam(0, 7.4, 0, 19), c.u) };
});
shot('drop', (c) => {
  puffs_.forEach(([g, y], i) => (g.position.y = y - 12 + ((c.el * 34 + i * 7) % 40)));
  put(noah, { ...POSES.flail(c.t), x: -2.2, y: 2 - c.el * 2, z: 0 }); put(zara, { ...POSES.flail(c.t, 2), x: 2.2, y: 2.6 - c.el * 2, z: 0 });
  return { set: air, sky: '#7cc6ff', cam: cam(0, 4.5, 0, 17), shake: .2 };
});
shot('top', (c) => {
  const hit = easeIn(c.el / .25);
  put(tyler, { air: true, x: .9, y: -1.1, z: 1.2, side: 90, armL: [0, 150, 10], armR: [0, 150, 10], legL: [0, 14, 0], legR: [0, 14, 0], face: 'dizzy' }, 1.15);
  put(noah, { ...POSES.sit(c.t), x: -1.6, y: lerp(9, 1.5, hit), z: .3, face: c.said('him.') ? 'awkward' : 'wince' });
  put(zara, { ...POSES.sit(c.t, 1), x: 1.8, y: lerp(10, 1.5, hit), z: .3, face: c.said('him.') ? 'happy' : 'wince' });
  return { set: yard, sky: '#8ecbff', cam: glide(cam(0, 2.6, 0, 17, 0, 3), cam(0, 2.8, 0, 14.5, 0, 2.5), c.u), shake: c.el > .2 ? .3 * Math.exp(-(c.el - .2) * 6) : 0 };
});
shot('gone', (c) => {
  put(crowd[0], { ...floaty(c.t), x: 1.6 + .4 * Math.sin(c.t * 2), y: 3 + c.el * 3.2, z: -3, face: 'scared' });
  put(noah, { ...POSES.stand(c.t), x: -2.4, z: 1, yaw: 30, head: [-30, 20, 0], face: c.said('gone.') ? 'shock' : 'worry' });
  return { set: street, sky: '#7cc6ff', cam: glide(cam(0, 4.6, -1, 19, 0, 1), cam(0, 7.6, -2, 23, 0, 0), c.u) };
});
shot('loop', (c) => {
  if (c.said('day')) return opening(c, 0, false, 0);
  drift(c); couple(c, 2.2, 'happy', 'happy');
  return { set: air, sky: '#ff9fc0', cam: glide(cam(0, 4.6, 0, 17), cam(0, 4.6, 0, 19), c.u) };
});
