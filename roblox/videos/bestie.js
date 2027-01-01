// "My best friend confessed to my crush."
const MAX = { shirt: '#ff8a1f', hoodie: true, pants: '#2b4a8f', shoes: '#ffffff', skin: '#c98d5f', hair: ['curly', '#1f1715'] };
const MIA = { shirt: '#b04dff', pants: '#59507a', hair: ['pony', '#f2b632'], face: { blush: true } };
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER), max = actor(MAX), mia = actor(MIA);
const maxRed = actor({ ...MAX, skin: '#ff5a4e' }), miaRed = actor({ ...MIA, skin: '#ff6b5e' });
const crowd = EXTRAS.slice(0, 4).map((s) => actor(s));

// ---- sets
const room = makeSet();
makeRoom(room, { w: 30, d: 40, back: -12, h: 16, wall: '#d9ecd2' });
chalkboard(room, 0, 9, -11.8, 12, 4.6, (g, w, h) => chalk(g, 'CLASS 7B', w / 2, h * .34, h * .22, '#ffffff', 4));
for (const x of [-8, 8]) { PROPS.desk(room, x, -7); PROPS.chair(room, x, -8.9); PROPS.window(room, x * 1.35, 7, -11.9); }
const bath = makeSet();
makeRoom(bath, { w: 26, d: 40, back: -10, h: 16, wall: '#c4ecf2' });
PROPS.window(bath, -6, 8, -9.9);

const desk = prop(PROPS.desk(scene, 0, 0, 0, { paper: false, pencil: null }));
const tub = prop(group(scene)); add(tub, block(6, 2.2, 3.4, { r: .9 }), '#ffffff', 0, 1.1, 0); add(tub, block(5.2, .3, 2.7, { r: .14 }), '#59d0ff', 0, 2.2, 0);
for (let i = 0; i < 12; i++) add(tub, ball(.28 + (i % 3) * .1), '#ffffff', -2.3 + (i % 6) * .9, 2.45 + (i % 2) * .15, -.8 + Math.floor(i / 6) * 1.6);
const kitty = prop(cat(scene));
const heartProp = () => prop(add(scene, badge('heart'), '#ff2f5e', 0, 0, 0));
const hearts = [...Array(8)].map(() => heartProp()), link = heartProp(), chest = heartProp();
const rain = (c, speed = 1.5) => hearts.forEach((h, i) => show(h, ((i * 37) % 9) - 4, ((i * 53) % 7) + 3 + c.el * (speed + i % 3 * .5), -2, .7 + (i % 3) * .3));
const beat = (c, x, y, z, s) => show(chest, x, y, z, s * (1 + .28 * Math.max(0, Math.sin(c.t * 13))));

const coverSet = burst('#ffe27a', '#d95a12');
const COVER = { at: 1.0, lines: [['TWO BOYS', 176, '#ffffff', 430, -3], ['ONE CRUSH', 156, '#ffe03d', 660, -3]], scene: (c) => {
  put(noah, { ...POSES.yell(.1), x: -2.25, y: -3.2, z: 2.4, yaw: 18, face: 'yell' }, .92);
  put(maxRed, { ...POSES.yell(.4), x: 2.25, y: -3.2, z: 2.4, yaw: -18, face: 'yell' }, .92);
  show(link, 0, 3.4, 2, 3);
  return { set: coverSet, cam: cam(0, 3.4, 0, 17, 0, .2) };
} };

const opening = (c, el) => {
  put(zara, { ...POSES.stand(c.t), x: -3, z: .4, yaw: 38, face: 'shock' });
  put(maxRed, { ...POSES.yell(el), x: -.4, z: 1.4, yaw: -44, face: 'yell' }, 1.05);
  put(noah, { ...POSES.panic(el * 1.4), x: 3.9, z: .6, yaw: -26, face: 'shock' });
  beat(c, -1.8, 6.6, 1, 1.5);
  townRule(c, 'BEST FRIENDS', 'CONFESS FOR YOU');
  return { set: room, cam: glide(cam(0, 3.6, 1, 22.5, 0, 1.2), cam(0, 3.6, 1, 20.5, 0, 1), clamp(el / 2.5)), shake: el > 1.5 ? .18 * Math.exp(-(el - 1.5) * 4) : 0 };
};
shot('hook', (c) => opening(c, c.el));
shot('rule', (c) => {
  const pose_ = c.said('feel.') ? POSES.cheer(c.t) : c.said('They') ? POSES.flail(c.t) : POSES.stand(c.t);
  put(crowd[0], { ...pose_, x: -2.4, z: 0, yaw: 12, face: 'happy' }); put(crowd[1], { ...pose_, x: 2.4, z: 0, yaw: -12, face: 'happy' });
  show(link, 0, 6.2, 0, 1.7 + .25 * Math.sin(c.t * 9));
  return { set: room, cam: glide(cam(0, 3.6, 0, 20, 0, 1), cam(0, 3.8, 0, 17, 0, 1), c.u) };
});
shot('smile', (c) => {
  put(zara, { ...POSES.stand(c.t), x: -3, z: -1, yaw: 30, head: [0, 0, 10], face: c.said('smiles') ? 'happy' : 'smile' });
  put(noah, { ...POSES.stand(c.t), x: 1, z: 1, yaw: -26, face: c.said('smiles') ? 'shock' : 'smile' });
  const k = smooth(0, .4, c.since('falls'));
  put(max, { ...POSES.flail(c.t), x: 3.6 + k * 1.2, y: k * .7, z: .5, yaw: -10, face: c.said('falls') ? 'dizzy' : 'smile' }); max.root.rotation.z = -k * 1.45;
  return { set: room, cam: glide(cam(.5, 3.4, 0, 21, 0, 1.6), cam(.8, 3.2, 0, 18, 0, 1.4), c.u), shake: c.said('over.') ? .12 * Math.exp(-c.since('over.') * 5) : 0 };
});
shot('red', (c) => {
  const red = c.said('bright');
  put(red ? maxRed : max, { ...POSES.stand(c.t), x: 1.6, z: 1, yaw: -30, face: red ? 'awkward' : 'worry' }, 1.1);
  put(zara, { ...POSES.stand(c.t), x: -2.6, z: 0, yaw: 34, face: 'smile' });
  return { set: room, cam: glide(cam(0, 4, .5, 18), cam(.8, 4.2, .8, 13.5), c.u) };
});
shot('thinks', (c) => {
  const glare = c.said('glares.');
  put(zara, { ...POSES.stand(c.t), x: -3, z: 0, yaw: 34, armR: [130, 30, 70], face: 'happy' });
  put(maxRed, { ...POSES.stand(c.t), x: .4, z: .5, yaw: glare ? 50 : -40, face: glare ? 'sideeye' : 'awkward' });
  put(noah, { ...POSES.stand(c.t), x: 3.8, z: 1.5, yaw: -40, face: glare ? 'awkward' : 'worry' });
  if (!glare) show(link, -1.3, 7.2, 0, 1.2);
  return { set: room, cam: glide(cam(.2, 3.8, 0, 22, 0, 1.2), cam(.5, 3.8, 0, 19.5, 0, 1), c.u) };
});
shot('go', (c) => {
  const push = c.said('before') ? .25 * Math.abs(Math.sin(c.t * 12)) : 0;
  put(maxRed, { ...POSES.point(c.t), x: 2.1, z: 1, yaw: -46, face: 'yell' });
  put(noah, { ...POSES.stand(c.t), x: -1.9 - push, z: 1, yaw: 30, face: 'scared' });
  return { set: room, cam: glide(cam(0, 4, 1, 16), cam(0, 4.2, 1, 13.5), c.u), shake: c.said('explode,') ? .15 : 0 };
});
shot('both', (c) => {
  const echo = c.since('friend') > -.9;
  put(noah, { ...POSES.stand(c.t), x: 1, z: 1.4, yaw: -40, armL: [60, 20, 20], armR: [60, 20, 20], face: c.said('screams') ? 'shock' : 'worry' });
  put(maxRed, { ...POSES.yell(c.t), x: 4, z: .2, yaw: -30, face: echo ? 'yell' : 'worry' });
  put(zara, { ...POSES.stand(c.t), x: -3, z: .6, yaw: 36, face: c.said('screams') ? 'shock' : 'happy' });
  return { set: room, cam: glide(cam(.4, 3.8, .8, 22, 0, 1), cam(.6, 3.8, .8, 19.5, 0, 1), c.u), shake: echo ? .15 : 0 };
});
shot('which', (c) => {
  put(zara, { ...POSES.shrug(), x: 0, z: 1, head: [0, c.said('means') ? 22 * Math.sin(c.t * 5) : 0, 6], face: 'sideeye' }, 1.1);
  c.tag('?', { size: 180, y: 360, tilt: 6 });
  return { set: room, cam: glide(cam(0, 4.2, 0, 15), cam(0, 4.4, 0, 12.5), c.u) };
});
shot('mia', (c) => {
  const x = lerp(9, 1.8, easeOut(c.el / 1.2)), red = c.said('blushing.');
  put(zara, { ...POSES.stand(c.t), x: -2.4, z: 0, yaw: 26, face: red ? 'worry' : 'shock' });
  put(red ? miaRed : mia, { ...POSES.run(c.t * 9), x, z: 1.2, yaw: lerp(-80, -20, smooth(.6, 1, c.u)), face: 'yell' });
  return { set: room, cam: glide(cam(0, 3.8, .5, 23, 0, 1), cam(0, 3.8, .5, 18, 0, 1), c.u), shake: c.el < 1.2 ? .1 * Math.abs(Math.sin(c.el * 9)) : 0 };
});
shot('week', (c) => {
  put(miaRed, { ...POSES.yell(c.t), x: 1.4, z: 1.4, yaw: -20, face: 'yell' }, 1.05);
  put(zara, { ...POSES.stand(c.t), x: -2.4, z: 0, yaw: 24, head: [14, 0, 0], face: c.said('month!') ? 'worry' : 'shock' });
  if (c.said('month!')) beat(c, -2.4, 7, .2, 1.6);
  return { set: room, cam: glide(cam(-.2, 4, .8, 18), cam(-.2, 4.2, .8, 15.5), c.u), shake: c.said('sleep!') ? .1 : 0 };
});
shot('loop', (c) => {
  if (c.said('when')) return opening(c, 0);
  [[noah, -1.4, 2], [zara, -4, .5], [maxRed, 1.4, 2], [miaRed, 4, .5]].forEach(([K, x, z], i) => put(K, { ...POSES.cheer(c.t + i * .3), x, z, yaw: -x * 5, face: 'happy' }));
  rain(c);
  return { set: room, cam: glide(cam(0, 4, 1, 25, 0, 1.4), cam(0, 4, 1, 22, 0, 1.2), c.u) };
});
shot('secret', (c) => {
  put(noah, { ...POSES.stand(c.t), x: -.6, z: 1.2, yaw: 8, face: c.said('her,') ? 'awkward' : 'worry' });
  put(max, { ...POSES.stand(c.t), x: 2.8, z: .6, yaw: -20, face: 'smile' });
  if (c.said('her,')) { put(zara, { ...POSES.stand(c.t, 2), x: -3.8, z: -1.4, yaw: 30, face: 'happy' }); beat(c, -.6, 3.0, 2.5, 1.1); }
  return { set: room, cam: glide(cam(-.2, 3.6, .8, 20, 0, 1), cam(-.4, 3.6, .8, 17, 0, 1), c.u) };
});
