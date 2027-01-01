// "My crush is at one percent." (part 1 of 2)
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

const dock = prop(group(scene));                                               // the one charger
add(dock, block(2.6, 1.5, 2.0, { r: .3 }), '#ffc928', 0, .75, 0); add(dock, badge('bolt'), '#2f6bff', 0, .8, 1.06);
const wire = [...Array(18)].map(() => prop(add(scene, ball(.14), '#2a2a33', 0, 0, 0)));
const redWire = [...Array(18)].map(() => prop(add(scene, ball(.14), '#f0382f', 0, 0, 0)));
const cable = (dots, a, b) => dots.forEach((d, i) => { const u = i / (dots.length - 1); show(d, lerp(a[0], b[0], u), lerp(a[1], b[1], u) - Math.sin(Math.PI * u) * 1.3, lerp(a[2], b[2], u)); });
const tray = prop(group(scene)); add(tray, block(1.8, .2, 1.1, { r: .08 }), '#2aa7a0', 0, 0, 0); PROPS.apple(tray, -.4, .1, 0); add(tray, block(.7, .45, .6, { r: .18 }), '#f6b73c', .4, .33, 0);
const shoes = prop(group(scene)); for (const s of [-1, 1]) add(shoes, block(.6, .42, 1.0, { r: .18 }), '#ff4b3e', s * .42, .21, 0);

const coverSet = burst('#ffd9d9', '#d32a2a');
const COVER = { at: 1.0, lines: [['HER PHONE', 148, '#ffffff', 380, -3], ['AT 1%', 250, '#ffe03d', 620, -3]], scene: (c) => {
  put(zara, stand(c, { x: 1.9, y: -3.4, z: 2.4, yaw: -16, head: [14, 0, 8], face: 'dizzy' }), 1.02);
  put(noah, { ...POSES.panic(.3), x: -2.2, y: -3.4, z: 2.4, yaw: 20, face: 'shock' }, .95);
  show(zBat.g, 1.9, 4.6, 2.6, 1.1); zBat.green.visible = false; zBat.red.visible = true; zBat.red.scale.x = .1; zBat.red.position.x = -.9;
  return { set: coverSet, cam: cam(0, 3.4, 0, 17, 0, .2) };
} };

const opening = (c, el) => {
  townRule(c, 'CRUSHES SHUT OFF', 'AT ZERO');
  put(zara, stand(c, { x: 1.3, z: 1, yaw: -14, head: [18, 0, 10], armL: [8, 4, 4], armR: [8, 4, 4], face: 'dizzy' }), 1.1);
  put(noah, { ...POSES.panic(el * .9), x: -2.5, z: .6, yaw: 24, face: 'shock' });
  charge(c, zBat, 1.3, 7.3, 1, .01, '1%', 1.15);
  return { set: room, cam: glide(cam(0, 4.4, 1, 20, 0, 1), cam(.2, 4.6, 1, 17, 0, .8), clamp(el / 2.5)) };
};
shot('hook', (c) => opening(c, c.el));
shot('rule', (c) => {
  const off = smooth(0, .5, c.since('shut'));
  c.tag('TOWN RULE #8', { size: 92, y: 300 });
  [-3.6, 3.6].forEach((x, i) => put(crowd[i], stand(c, { x, z: -2, yaw: -x * 4, face: c.said('shut') ? 'shock' : 'smile' })));
  put(crowd[2], stand(c, { x: 0, z: 1.5, head: [off * 24, 0, off * 12], face: c.said('dies,') ? 'dizzy' : 'happy' }));
  crowd[2].root.rotation.z = -off * 1.4; crowd[2].root.position.y = off * .7;
  charge(c, zBat, 0, 7.4, 1.5, c.said('dies,') ? 0 : .35, c.said('dies,') ? '0%' : '8%');
  return { set: room, cam: glide(cam(0, 3.8, 0, 22, 0, 2), cam(0, 3.8, 0, 19, 0, 1.6), c.u) };
});
shot('two', (c) => {
  put(noah, stand(c, { x: -2, z: 1, yaw: 20, face: c.said("There's") ? 'shock' : 'worry' }));
  charge(c, nBat, -2, 7.2, 1, .02, '2%');
  if (c.said("There's")) show(dock, 2.4, 0, 1.2, back(clamp(c.since("There's") / .3)), -18);
  return { set: room, cam: glide(cam(0, 4.2, 1, 20, 0, 1), cam(.3, 4.2, 1, 17, 0, .8), c.u) };
});
shot('tyler', (c) => {
  show(dock, 0, 0, 1);
  put(tyler, { ...POSES.sit(c.t), x: 0, y: .25, z: 1.2, armR: [c.said('sitting') ? 60 : 30, 40, 60], face: 'grin' }, 1.1);
  return { set: room, cam: glide(cam(0, 3.4, 1, 17, 0, 1.6), cam(0, 3.0, 1, 12.5, 0, 1), c.u), shake: c.said('bully') ? .1 * Math.exp(-c.since('bully') * 5) : 0 };
});
shot('lose', (c) => {
  const gone = c.said('zero,'), forgot = c.said('forgets');
  put(zara, stand(c, { x: 1.6, z: 1, yaw: forgot ? 40 : -20, head: [gone ? 16 : 0, 0, 6], face: forgot ? 'sideeye' : 'dizzy' }), 1.05);
  put(noah, stand(c, { x: -2.2, z: 1.4, yaw: 40, face: forgot ? 'wince' : 'worry' }));
  charge(c, zBat, 1.6, 7.3, 1, gone ? 0 : .01, gone ? '0%' : '1%');
  if (forgot) c.over('?', 3.3, 5.4, 1, { size: 170 });
  return { set: room, cam: glide(cam(0, 4.4, 1, 19, 0, 1), cam(.2, 4.4, 1, 16.5, 0, .8), c.u) };
});
const sitter = (c, face, o = {}) => { show(dock, 2.3, 0, .6, 1, -20); put(tyler, { ...POSES.sit(c.t), x: 2.3, y: .25, z: .8, yaw: -20, face, ...o }); };
shot('offer', (c) => {
  const shod = c.said('shoes.');
  sitter(c, 'sideeye');
  put(noah, stand(c, { x: -2, z: 1.6, yaw: 44, armL: [70, 8, 20], armR: [70, 8, 20], face: shod ? 'worry' : 'awkward' }));
  if (!shod) show(tray, -.6, 2.7, 2.6, 1);
  else { show(shoes, -.2, 2.7, 2.8, 1.25, 30); }
  return { set: room, cam: glide(cam(0, 3.4, 1, 19, 0, 2), cam(0, 3.4, 1, 17, 0, 1.6), c.u) };
});
shot('number', (c) => {
  sitter(c, 'grin', c.said('wants') ? { armL: [88, 30, 2] } : {});
  put(noah, stand(c, { x: -.5, z: 2, yaw: 38, face: c.said('number.') ? 'shock' : 'worry' }));
  put(zara, stand(c, { x: -2.8, z: -1.5, yaw: 28, head: [16, 0, 12], face: 'dizzy' }));
  if (c.said('number.')) c.tag('HER NUMBER?!', { size: 100, y: 320, tilt: -4 });
  return { set: room, cam: glide(cam(0, 3.6, 0, 21, 0, 2), cam(.2, 3.6, 0, 18.5, 0, 1.8), c.u), shake: c.said('number.') ? .2 * Math.exp(-c.since('number.') * 4) : 0 };
});
shot('slow', (c) => {
  put(zara, { ...POSES.stand(c.t * .2), x: 0, z: 1, armR: [60 + 25 * Math.sin(c.t * 1.2), 30, 40], head: [8, 0, 10 * Math.sin(c.t)], face: 'yell' }, 1.15);
  charge(c, zBat, 0, 7.5, 1, .005, '1%', 1.15);
  if (c.said('slow')) c.tag('S L O O O W', { size: 110, y: 300 });
  return { set: room, cam: glide(cam(0, 4.6, 1, 17, 0, .6), cam(0, 4.8, 1, 14, 0, .6), c.u) };
});
shot('dove', (c) => {
  const k = smooth(0, .7, c.since('dive,')), ran = c.since('run.');
  if (!c.said('grab')) {
    sitter(c, 'shock');
    put(noah, { ...POSES.land(), x: lerp(-5, .6, k), y: k < 1 ? Math.sin(Math.PI * k) * 2.6 : 0, z: 1.6, yaw: 74, lean: lerp(10, 76, k), face: 'yell' });
  } else {
    const x = lerp(1, -4.5, smooth(0, 1.2, ran + .5));
    put(tyler, { ...POSES.flail(c.t * .5), x: 3.2, y: 0, z: .6, yaw: -20, roll: -20, face: 'yell' });
    put(noah, { ...POSES.run(c.t * 11), x, z: 2, yaw: -80, armL: [70, 8, 20], armR: [70, 8, 20], face: 'focus' });
    show(dock, x - 1.0, 2.5, 2.4, .55, -20);
  }
  return { set: room, cam: glide(cam(0, 3.2, 1, 20, 0, 2), cam(0, 3.2, 1, 17.5, 0, 1.8), c.u), shake: c.said('grab') ? .18 * Math.exp(-c.since('grab') * 4) : 0 };
});
shot('cable', (c) => {
  const wrong = c.said('Wrong');
  show(dock, -2.6, 0, 2.2, 1, 16);
  put(zara, stand(c, { x: 2, z: 1, yaw: -24, head: [16, 0, 10], face: 'dizzy' }), 1.05);
  put(noah, stand(c, { x: -2.6, z: 0, yaw: 26, face: wrong ? 'shock' : 'grin' }));
  cable(wrong ? redWire : wire, [-1.3, 1.1, 2.4], [1.4, 2.6, 2]);
  charge(c, zBat, 2, 7.3, 1, .01, '1%');
  if (wrong) c.tag('WRONG CABLE', { size: 100, y: 310, tilt: -4 });
  return { set: room, cam: glide(cam(0, 3.8, 1, 19, 0, 1.4), cam(0, 3.8, 1, 16.5, 0, 1.2), c.u), shake: wrong ? .2 * Math.exp(-c.since('Wrong') * 5) : 0 };
});
shot('black', (c) => {
  const off = c.said('black.');
  put(zara, stand(c, { x: 0, z: 1.5, head: [off ? 30 : 8, 0, off ? 14 : 4], armL: [4, 3, 3], armR: [4, 3, 3], face: off ? 'wince' : 'dizzy' }), 1.1);
  charge(c, zBat, 0, 7.4, 1.5, off ? 0 : .01, off ? '0%' : '1%', 1.15);
  return { set: off ? night : room, sky: off ? '#141a38' : undefined, cam: glide(cam(0, 4.4, 1.5, 17, 0, .8), cam(0, 4.6, 1.5, 14.5, 0, .6), c.u) };
});
shot('who', (c) => {
  const ask = c.said('Who');
  put(zara, stand(c, { x: 1.5, z: 1.5, yaw: -34, face: ask ? 'sideeye' : 'happy' }), 1.1);
  put(noah, stand(c, { x: -2.2, z: 1.2, yaw: 36, face: ask ? 'shock' : 'grin' }));
  charge(c, zBat, 1.5, 7.4, 1.5, .6, '');
  if (ask) c.tag('WHO ARE YOU?', { size: 100, y: 310, tilt: -4 });
  return { set: room, cam: glide(cam(0, 4.2, 1, 18, 0, 1), cam(.3, 4.4, 1, 14.5, 0, .8), c.u), shake: ask ? .22 * Math.exp(-c.since('Who') * 4) : 0 };
});
shot('loop', (c) => {
  c.tag('PART 2 NEXT', { size: 118, y: 300, tilt: -3 });
  if (c.said('just')) return opening(c, 0);
  put(noah, stand(c, { x: -2, z: 1.4, yaw: 20, head: [18, 0, 0], face: 'wince' }));
  put(zara, stand(c, { x: 2, z: .6, yaw: 40, face: 'smile' })); put(tyler, stand(c, { x: 3.9, z: -.5, yaw: -30, armR: [150, 30, 30], face: 'grin' }));
  return { set: room, cam: glide(cam(0, 3.8, 0, 20, 0, 1.4), cam(0, 3.8, 0, 22, 0, 1.6), c.u) };
});
