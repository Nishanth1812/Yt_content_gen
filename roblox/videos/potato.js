// "I texted my crush, and she became a potato."
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER);
const crowd = EXTRAS.slice(0, 3).map((s) => actor(s));

// ---- sets
const room = makeSet();
makeRoom(room, { w: 30, d: 40, back: -12, h: 16, wall: '#d9ecd2' });
chalkboard(room, 0, 9, -11.8, 12, 4.6, (g, w, h) => chalk(g, 'CLASS 7B', w / 2, h * .34, h * .22, '#ffffff', 4));
for (const x of [-8, 8]) { PROPS.desk(room, x, -7); PROPS.chair(room, x, -8.9); PROPS.window(room, x * 1.35, 7, -11.9); }
const home = makeSet();
makeRoom(home, { w: 26, d: 40, back: -10, h: 16, wall: '#bcd7ff' });
PROPS.window(home, -6, 8, -9.9); PROPS.clock(home, 6.5, 9, -9.8);
add(home, block(8, 1.6, 5, { r: .5 }), '#ff6f91', 7, .8, -6.5); add(home, block(2.6, .8, 3.6, { r: .35 }), '#ffffff', 9.4, 1.9, -6.5);

// ---- potato, with enough of its owner left on it to know who it is
function potato(parent, who) {
  const g = group(parent), skin = '#cf9f5c', spot = '#9c6f3a';
  add(g, ball(1.05), skin, 0, 1.25, 0).scale.set(1.05, 1.18, .9);
  for (const [x, y, z] of [[-.75, .7, .6], [.8, 1.0, .5], [-.55, 2.05, .6], [.35, .45, .85]]) add(g, ball(.1), spot, x, y, z);
  eyes(g, .34, 1.5, .88, .17);
  add(g, block(.6, .12, .12, { r: .05 }), INK, 0, .98, .98);
  if (who === 'zara') {
    add(g, block(2.2, 2.2, .7, { r: .35 }), '#4a2a1c', 0, 1.7, -.75); add(g, ball(.95), '#4a2a1c', 0, 2.3, -.15).scale.set(1.15, .5, 1);
    for (const s of [-1, 1]) add(g, ball(.2), '#ff8fa8', s * .62, 1.15, .78);
    add(g, badge('heart'), '#ff2f5e', .85, 2.55, .5);
  } else for (let i = -2; i <= 2; i++) add(g, once('spud', () => shaded(new THREE.ConeGeometry(.26, .9, 5), .1)), '#17120f', i * .33, 2.65 - Math.abs(i) * .08, 0, 0, 0, -i * 16);
  return g;
}
const spud = prop(potato(scene, 'zara')), tspud = prop(potato(scene, 'tyler')), rspud = prop(potato(scene, 'tyler'));
const desk = prop(PROPS.desk(scene, 0, 0, 0, { paper: false, pencil: null }));
const phone = (w, h, lines, bg = '#ffffff', ink = '#221b1d') => prop(sign(scene, 0, 0, 0, w, h, lines, bg, ink, '#17120f'));
const sent = phone(3.6, 4.6, ['I LIKE', 'YOU'], '#d9ecff'), reply = phone(4.2, 4.6, ['I LIKE', 'YOU TOO'], '#d9ffd9'), blank = phone(3.2, 4.4, ['I LIKE', 'YOU']);
const mom = phone(2.6, 3.2, ['MOM', 'CALL ME'], '#fff4c2');
const drafts = [['HEY'], ['HI!!'], ['DEAR', 'NOAH'], ['SO...'], ['OK SO']].map((l) => phone(2.2, 1.6, l, '#d9ecff'));
const puffs = [...Array(10)].map(() => prop(add(scene, ball(.55), '#ffffff', 0, 0, 0)));
const poof = (s, x, y, z) => { if (s < 0 || s > .5) return; puffs.forEach((p, i) => { const a = i / puffs.length * TAU, r = .6 + s * 6; show(p, x + Math.cos(a) * r, y + Math.sin(a) * r, z + .6, 1.3 * (1 - s / .5)); }); };
const hearts = [...Array(8)].map(() => prop(add(scene, badge('heart'), '#ff4f7b', 0, 0, 0)));
const rain = (c, speed = 1.5) => hearts.forEach((h, i) => show(h, ((i * 37) % 9) - 4, ((i * 53) % 7) + 3 + c.el * (speed + i % 3 * .5), -1, .7 + (i % 3) * .3));

const coverSet = burst('#bfe6ff', '#2a62d9');
const COVER = { at: 1.0, lines: [['LEFT ON', 208, '#ffffff', 430, -3], ['READ', 320, '#ffe03d', 710, -3]], scene: (c) => {
  show(spud, 1.5, -2.6, 2.2, 1.85, -12);
  put(noah, { ...POSES.panic(.3), x: -2.6, y: -3.2, z: 2.4, yaw: 22, face: 'shock' }, .9);
  return { set: coverSet, cam: cam(0, 3.6, 0, 16.5, 0, .2) };
} };

// the first frame of the video, and the frame the last line returns to
const opening = (c, el) => {
  show(desk, 1.5, 0, 2.6); show(spud, 1.5, 2.36, 2.6, 1.15 + (el > 1.9 ? .12 * Math.exp(-(el - 1.9) * 5) * Math.sin(el * 30) : 0));
  put(noah, { ...POSES.panic(el * .8), x: -1.6, z: 1, yaw: 16, face: 'shock' }, 1.12);
  return { set: home, cam: glide(cam(0, 4.3, 1.5, 16, 0, 1.6), cam(0, 4.0, 1.5, 14.5, 0, 1.4), clamp(el / 3)) };
};
shot('hook', (c) => opening(c, c.el));
shot('rule', (c) => {
  const turned = c.said('turn');
  [-4.4, 4.4].forEach((x, i) => put(crowd[i], { ...POSES.stand(c.t, i), x, z: -2, yaw: -x * 3, face: turned ? 'shock' : 'smile' }));
  if (!turned) put(crowd[2], { ...POSES.stand(c.t), x: 0, z: 1, armL: [70, 0, 90], armR: [70, 0, 90], head: [18, 0, 0], face: 'focus' });
  else { show(rspud, 0, 0, 1, 1.5 * back(clamp(c.since('turn') / .35))); poof(c.since('turn'), 0, 2.2, 1); }
  return { set: room, cam: glide(cam(0, 2.8, 0, 22, 0, 3), cam(0, 2.6, 0, 18, 0, 2.4), c.u) };
});
shot('tyler', (c) => {
  if (!c.said('He')) {
    put(tyler, { ...POSES.shrug(), x: -1.2, z: 0, yaw: 10, face: 'sideeye' });
    show(mom, 2.4, 4.4 + .2 * Math.sin(c.t * 24), 1, .9);
  } else {
    show(desk, 0, 0, 0); show(tspud, 0, 2.36, 0, 1.3); poof(c.since('He'), 0, 3.6, 0);
    if (c.said('week.')) c.tag('DAY 7', { size: 140, y: 280, tilt: -5 });
  }
  return { set: room, cam: glide(cam(0, 3.8, 0, 17), cam(0, 3.6, 0, 14), c.u) };
});
shot('sent', (c) => {
  put(noah, { ...POSES.stand(c.t), x: -2.5, z: -.5, yaw: 26, armL: [75, 0, 80], armR: [75, 0, 80], head: [8, 14, 0], face: c.said('like') ? 'worry' : 'focus' });
  const at = c.said('I') ? back(clamp(c.since('I') / .3)) : 0;
  if (c.since('sent') >= 0 && at > 0) show(sent, 1.9, 4.1, 1, at, -10);
  return { set: home, cam: glide(cam(0, 3.8, 0, 19), cam(.3, 3.9, 0, 15.5), c.u) };
});
shot('read', (c) => {
  if (!c.said('Poof.')) {
    put(zara, { ...POSES.stand(c.t), x: 0, z: 0, armL: [70, 0, 90], armR: [70, 0, 90], head: [16, 0, 0], face: c.said('No') ? 'worry' : 'shock' }, 1.1);
    c.tag(c.said('No') ? 'NO REPLY' : 'READ', { size: 130, y: 270, tilt: -4 });
  } else { show(spud, 0, 0, 0, 1.6); poof(c.since('Poof.'), 0, 2.4, 0); }
  return { set: room, cam: glide(cam(0, 3.4, 0, 14), cam(0, 3.0, 0, 11.5), c.u), shake: c.said('Poof.') ? .2 * Math.exp(-c.since('Poof.') * 6) : 0 };
});
shot('pocket', (c) => {
  const x = lerp(-2, .6, c.u);
  put(noah, { ...POSES.run(c.t * 6), x, z: 1.5, yaw: 18, armL: [20, 14, 20], armR: [20, 14, 20], face: 'focus' });
  show(spud, x + .35, 2.0 + .12 * jump(c.t, 12, 1), 2.55, .55, 18);
  put(tyler, { ...POSES.stand(c.t, 2), x: -4.2, z: -2.5, yaw: 35, face: 'sideeye' });
  return { set: room, cam: glide(cam(0, 3.2, 1.5, 15), cam(.4, 3.0, 1.5, 12), c.u) };
});
shot('roll', (c) => {
  show(desk, 0, 0, 2); show(blank, 0, 2.5, 2.2, 1); blank.rotation.x = -Math.PI / 2; blank.scale.setScalar(.62);
  const k = smooth(.1, .8, c.u), x = lerp(-2.2, 1.6, k);
  show(spud, x, 2.7, 2.4, .7); spud.rotation.z = -k * TAU * 2;
  put(noah, { ...POSES.stand(c.t), x: 0, z: -1.6, head: [22, lerp(-24, 18, k), 0], face: c.said('typed,') ? 'shock' : 'focus' });
  return { set: home, cam: glide(cam(0, 3.2, 2, 12.5, 0, 5), cam(0, 3.1, 2, 10.5, 0, 4.6), c.u) };
});
shot('like', (c) => {
  show(reply, 0, 5.2, -.5, .9 * back(clamp(c.el / .3)) + .02); show(desk, 0, 0, 2.6); show(spud, 1.3, 2.36, 2.6, .7, -20);
  if (c.said('too.')) rain(c, 2.5);
  return { set: home, cam: glide(cam(0, 4.2, 0, 19), cam(0, 4.4, 0, 16), c.u) };
});
shot('back', (c) => {
  poof(c.since('Poof.'), 1.4, 3.6, 1);
  put(zara, { ...POSES.sit(c.t), x: 1.4, y: .35, z: 1, yaw: -18, face: c.said('red.') ? 'worry' : 'happy' }, 1.05);
  show(desk, 1.4, 0, .9);
  put(noah, { ...POSES.stand(c.t), x: -2.6, z: 1.6, yaw: 34, armL: [30, 40, 30], armR: [30, 40, 30], face: 'shock' });
  if (c.said('red.')) rain(c);
  return { set: home, cam: glide(cam(0, 3.6, 1, 18), cam(.4, 3.8, 1, 15), c.u), shake: .15 * Math.exp(-c.el * 6) };
});
shot('drafts', (c) => {
  put(zara, { ...POSES.shrug(), x: 0, z: 1, head: [10, 0, 8], face: 'awkward' }, 1.1);
  [[-3, 7.4], [2.8, 6.8], [-3.1, 4.2], [3, 3.6], [0, 8.9]].forEach(([x, y], i) => { const s = clamp((c.el - .15 - i * .35) / .25); if (s > 0) show(drafts[i], x, y, -.5, back(s)); });
  return { set: home, cam: glide(cam(0, 4.6, 0, 20), cam(0, 4.6, 0, 18), c.u) };
});
shot('loop', (c) => {
  if (c.said('started')) return opening(c, 0);
  put(noah, { ...POSES.cheer(c.t), x: 1.9, z: 2, yaw: -18, face: 'happy' }); put(zara, { ...POSES.cheer(c.t + .4), x: -1.9, z: 2, yaw: 18, face: 'happy' });
  rain(c);
  return { set: home, cam: glide(cam(0, 3.8, 2, 17), cam(0, 4.0, 2, 15), c.u) };
});
const fries = phone(3.4, 3.2, ['FRIES', 'TONIGHT'], '#fff4c2'), talk = phone(4.6, 4.6, ['WE NEED', 'TO TALK'], '#ffd9d9');
shot('fries', (c) => {
  show(desk, 1.5, 0, 2.6); show(spud, 1.5, 2.36, 2.6, .9, -15);
  put(noah, { ...POSES.panic(c.t), x: -2, z: 1, yaw: 16, face: c.said('fries.') ? 'yell' : 'worry' });
  if (c.said('mom')) show(fries, 1.6, 6.6, .5, back(clamp(c.since('mom') / .3)));
  return { set: home, cam: glide(cam(0, 4.4, 1.5, 17, 0, 1.6), cam(0, 4.4, 1.5, 15.5, 0, 1.4), c.u) };
});
shot('talk', (c) => {
  show(talk, 0, 5.4, -.5, .9 * back(clamp(c.el / .25)) + .02); show(desk, 0, 0, 2.6); show(spud, 1.3, 2.36, 2.6, .7, -20);
  put(noah, { ...POSES.stand(c.t), x: -2.6, z: 1.6, yaw: 30, face: 'scared' });
  return { set: home, cam: glide(cam(0, 4.2, 0, 19), cam(0, 4.4, 0, 17), c.u), shake: .1 * Math.exp(-c.el * 6) };
});
