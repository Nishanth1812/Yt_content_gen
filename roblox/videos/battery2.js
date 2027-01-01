// "My crush forgot I exist." (part 2 of 2)
const MIA = { shirt: '#b04dff', pants: '#59507a', hair: ['pony', '#f2b632'], face: { blush: true } };
const mia = actor(MIA);
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER);
const crowd = EXTRAS.slice(0, 3).map((s) => actor(s));

// ---- sets
const classroom = (wall) => {
  const set = makeSet();
  makeRoom(set, { w: 30, d: 40, back: -12, h: 18, wall });
  chalkboard(set, 0, 9, -11.8, 12, 4.6, (g, w, h) => chalk(g, 'CLASS 7B', w / 2, h * .34, h * .22, '#ffffff', 4));
  for (const x of [-8, 8]) { PROPS.desk(set, x, -7); PROPS.chair(set, x, -8.9); PROPS.window(set, x * 1.35, 7, -11.9); }
  return set;
};
const room = classroom('#d9ecd2');
const night = classroom('#1f2650');                                            // screen off
const floor = new THREE.Mesh(new THREE.PlaneGeometry(60, 60), new THREE.MeshStandardMaterial({ color: '#232844', roughness: 1 }));
floor.rotation.x = -Math.PI / 2; floor.position.y = .02; night.add(floor);

const zBat = battery(), nBat = battery();
const hearts = [...Array(8)].map(() => prop(add(scene, badge('heart'), '#ff4f7b', 0, 0, 0)));
const rain = (c, speed = 1.5) => hearts.forEach((h, i) => show(h, ((i * 37) % 9) - 4, ((i * 53) % 7) + 3 + c.el * (speed + i % 3 * .5), -1, .7 + (i % 3) * .3));
const stand = (c, o) => ({ ...POSES.stand(c.t), ...o });

const photo = prop(sign(scene, 0, 0, 0, 3.4, 2.8, ['OUR', 'PHOTOS'], '#ffd9e8', '#221b1d', '#17120f'));
const cell = prop(group(scene)); add(cell, block(.8, .8, .8, { r: .2 }), glowing('#5dff7a', 1), 0, 0, 0);

const coverSet = burst('#e3d4ff', '#5b21b6');
const COVER = { at: 1.0, lines: [['SHE FORGOT', 140, '#ffffff', 390, -3], ['YOU?!', 290, '#ffe03d', 640, -3]], scene: (c) => {
  put(noah, { ...POSES.panic(.3), x: -2.1, y: -3.4, z: 2.4, yaw: 20, face: 'shock' }, .98);
  put(zara, stand(c, { x: 2.1, y: -3.4, z: 2.4, yaw: 34, face: 'sideeye' }), .98);
  return { set: coverSet, cam: cam(0, 3.4, 0, 17, 0, .2) };
} };

const opening = (c, el) => {
  townRule(c, 'A DEAD PHONE', 'ERASES YOU');
  put(zara, { ...POSES.shrug(), x: 1.7, z: 1.2, yaw: -10, face: 'sideeye' }, 1.08);
  put(noah, { ...POSES.panic(el * .9), x: -2.3, z: .8, yaw: 30, face: 'shock' });
  c.over('?', 2.9, 6.6, 1.2, { size: 190 });
  return { set: room, cam: glide(cam(0, 4.0, 1, 20, 0, 1), cam(.2, 4.2, 1, 16.5, 0, .8), clamp(el / 2.5)) };
};
shot('hook', (c) => opening(c, c.el));
shot('rule', (c) => {
  const zero = c.said('zero'), reset = c.said('reset.');
  c.tag(reset ? 'RESET!' : 'TOWN RULE #8', { size: reset ? 130 : 92, y: 300 });
  [-3.6, 3.6].forEach((x, i) => put(crowd[i], stand(c, { x, z: -2, yaw: -x * 4, face: reset ? 'shock' : 'smile' })));
  put(crowd[2], stand(c, { x: 0, z: 1.5, yaw: reset ? 360 * smooth(0, .6, c.since('reset.')) : 0, face: reset ? 'happy' : zero ? 'dizzy' : 'smile' }));
  charge(c, zBat, 0, 7.4, 1.5, reset ? 1 : zero ? 0 : .3, reset ? '100%' : zero ? '0%' : '6%');
  return { set: room, cam: glide(cam(0, 3.8, 0, 22, 0, 2), cam(0, 3.8, 0, 19, 0, 1.6), c.u) };
});
shot('first', (c) => {
  const seen = c.said('bully.');
  put(zara, stand(c, { x: -2.2, z: 1, yaw: 56, face: seen ? 'happy' : 'dizzy' }));
  put(tyler, stand(c, { x: lerp(5, 1.3, easeOut(c.el / .9)), z: 1.4, yaw: -52, lean: 12, face: 'grin' }), 1.12);
  if (seen) show(hearts[0], -.4, 6.6, 1.2, 1.3 * back(clamp(c.since('bully.') / .3)));
  return { set: room, cam: glide(cam(0, 4.2, 1, 17, 0, .8), cam(.2, 4.3, 1, 13.5, 0, .6), c.u) };
});
shot('claim', (c) => {
  const liar = c.said('Liar.');
  put(zara, stand(c, { x: .6, z: .8, yaw: -16, face: liar ? 'shock' : 'happy' }));
  put(tyler, stand(c, { x: 3.0, z: .8, yaw: -28, armR: [120, 30, 60], face: liar ? 'shock' : 'grin' }));
  put(noah, liar ? { ...POSES.point(c.t), x: -2.7, z: 1.8, yaw: 58 } : stand(c, { x: -3.2, z: 1.8, yaw: 40, face: 'shock' }));
  if (liar) c.tag('LIAR!', { size: 150, y: 310, tilt: -5 });
  return { set: room, cam: glide(cam(0, 3.8, 1, 20, 0, 1.2), cam(0, 3.8, 1, 18, 0, 1), c.u), shake: liar ? .22 * Math.exp(-c.since('Liar.') * 4) : 0 };
});
shot('fix', (c) => {
  put(noah, stand(c, { x: 0, z: 1, armR: c.said('fix') ? [150, 20, 70] : [8, 6, 8], face: 'focus' }), 1.1);
  charge(c, nBat, 0, 7.5, 1, .01, '1%', 1.15);
  return { set: room, cam: glide(cam(0, 4.6, 1, 17, 0, .6), cam(0, 4.8, 1, 13.5, 0, .6), c.u) };
});
shot('photos', (c) => {
  const yawn = c.said('yawns.');
  put(noah, stand(c, { x: -2.4, z: 1.2, yaw: 36, armL: [80, 8, 20], armR: [80, 8, 20], face: yawn ? 'wince' : 'grin' }));
  put(zara, stand(c, { x: 2.3, z: 1, yaw: -34, head: [yawn ? -14 : 0, 0, yawn ? 8 : 0], armR: yawn ? [130, -10, 110] : [8, 6, 8], face: yawn ? 'yell' : 'smile' }));
  show(photo, 0, 4.3, 1.8, back(clamp(c.el / .3)) * .85);
  charge(c, nBat, -2.4, 7.2, 1.2, .01, '1%');
  return { set: room, cam: glide(cam(0, 4.2, 1, 20, 0, 1), cam(.2, 4.2, 1, 17.5, 0, .8), c.u) };
});
shot('give', (c) => {
  const k = smooth(0, .7, c.since('send'));
  put(noah, stand(c, { x: -2.3, z: 1.2, yaw: 40, armL: [80, 8, 20], armR: [80, 8, 20], face: k > .5 ? 'dizzy' : 'focus' }));
  put(zara, stand(c, { x: 2.3, z: 1, yaw: -40, face: k >= 1 ? 'shock' : 'smile' }));
  charge(c, nBat, -2.3, 7.2, 1.2, k > 0 ? 0 : .01, k > 0 ? '0%' : '1%');
  charge(c, zBat, 2.3, 7.2, 1, .2 + .8 * smooth(.7, 1, k), k >= 1 ? '100%' : '');
  if (k > 0 && k < 1) show(cell, lerp(-2.3, 2.3, k), 7.2 + Math.sin(Math.PI * k) * 1.8, 1.2, 1);
  return { set: room, cam: glide(cam(0, 4.6, 1, 21, 0, 1), cam(0, 4.6, 1, 19, 0, .8), c.u) };
});
shot('worked', (c) => {
  const back_ = c.said('remembers');
  put(zara, back_ ? { ...POSES.cheer(c.t), x: 1.6, z: 1.2, yaw: -20 } : stand(c, { x: 1.6, z: 1.2, yaw: -30, face: 'shock' }), 1.08);
  put(noah, stand(c, { x: -2.2, z: 1.2, yaw: 30, face: back_ ? 'happy' : 'worry' }));
  if (back_) rain(c, 2);
  return { set: room, cam: glide(cam(0, 4.0, 1, 19, 0, 1), cam(0, 4.2, 1, 16.5, 0, .8), c.u) };
});
shot('past', (c) => {
  const x = lerp(5, -2.6, smooth(0, 1.5, c.el)), there = c.el > 1.5;
  put(tyler, stand(c, { x: -4.1, z: .4, yaw: 50, face: c.said('bully.') ? 'grin' : 'smile' }));
  put(noah, stand(c, { x: .4, z: .2, yaw: there ? -60 : 20, armL: [70, 40, 20], armR: [70, 40, 20], face: c.said('past') ? 'shock' : 'happy' }));
  put(zara, there ? { ...POSES.cheer(c.t), x, z: 2, yaw: -50 } : { ...POSES.run(c.t * 11), x, z: 2, yaw: -80, face: 'happy' });
  return { set: room, cam: glide(cam(0, 3.6, 1, 21, 0, 1.2), cam(-.4, 3.6, 1, 19, 0, 1), c.u) };
});
shot('year', (c) => {
  put(zara, stand(c, { x: .8, z: 1.6, yaw: -40, head: [0, 0, 6], face: 'worry' }), 1.05);
  put(tyler, stand(c, { x: -2.4, z: 1, yaw: 40, face: c.said('year,') ? 'shock' : 'awkward' }));
  if (c.said('year,')) c.tag('LAST YEAR?', { size: 110, y: 320, tilt: -4 });
  return { set: room, cam: glide(cam(-.5, 4.0, 1, 17, 0, 1), cam(-.6, 4.0, 1, 14.5, 0, .8), c.u) };
});
shot('black', (c) => {
  const off = c.said('black.'), fall = smooth(0, .5, c.since('black.'));
  put(noah, stand(c, { x: 0, z: 1.5, head: [off ? 26 : 8, 0, 10], face: off ? 'wince' : 'dizzy' }), 1.1);
  noah.root.rotation.z = -fall * .5;
  charge(c, nBat, 0, 7.4, 1.5, 0, '0%', 1.15);
  return { set: off ? night : room, sky: off ? '#141a38' : undefined, cam: glide(cam(0, 4.4, 1.5, 17, 0, .8), cam(0, 4.6, 1.5, 14.5, 0, .6), c.u) };
});
shot('mia', (c) => {
  const seen = c.said("Mia's.");
  put(mia, stand(c, { x: 0, z: lerp(-3, 2, easeOut(c.el / 1.1)), face: seen ? 'happy' : 'smile', head: [6, 0, 8 * Math.sin(c.t * 2)] }), 1.12);
  if (seen) { rain(c, 2.5); c.tag('MIA', { size: 150, y: 300, tilt: -4 }); }
  return { set: room, cam: glide(cam(0, 4.6, 2, 14, 0, .4), cam(0, 4.6, 2, 11.5, 0, .3), c.u), shake: seen ? .14 * Math.exp(-c.since("Mia's.") * 4) : 0 };
});
shot('loop', (c) => {
  if (c.said('remember')) return opening(c, 0);
  put(noah, stand(c, { x: -1.5, z: 1.4, yaw: 26, armR: [8, 36, 0], head: [0, -14, 0], face: 'happy' }));
  put(mia, stand(c, { x: 1.5, z: 1.4, yaw: -26, armL: [8, 36, 0], head: [0, 14, 0], face: 'happy' }));
  rain(c);
  return { set: room, cam: glide(cam(0, 3.8, 1, 16, 0, 1.6), cam(0, 3.8, 1, 18, 0, 1.8), c.u) };
});
