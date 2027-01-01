// "Your crush just sat down next to you." A tight remake of the first two videos.
const noah = actor(NOAH), zara = actor(ZARA);
const crowd = EXTRAS.slice(0, 4).map((s) => actor(s));

// ---- sets
const gym = makeSet();
makeRoom(gym, { w: 30, d: 40, back: -12, h: 20, wall: '#d9ecd2' });
for (const x of [-8, 8]) { PROPS.window(gym, x * 1.35, 7, -11.9); PROPS.desk(gym, x, -7); }
for (const x of [-1.7, 1.7]) PROPS.chair(gym, x, -.4);

// ---- the screen that counts, and the small ones that light up later
const screen = (w, h) => { const g = prop(group(scene)); add(g, block(w + .5, h + .5, .4, { r: .15 }), '#ffc928', 0, 0, 0); add(g, block(w, h, .2, { r: .08 }), '#1b1e2e', 0, 0, .2); return g; };
const big = screen(6, 2.8);
const small = [...Array(4)].map(() => screen(2.6, 1.6));
const hearts = [...Array(8)].map(() => prop(add(scene, badge('heart'), '#ff4f7b', 0, 0, 0)));
const rain = (c) => hearts.forEach((h, i) => show(h, ((i * 37) % 9) - 4, ((i * 53) % 7) + 3 + c.el * (1.5 + i % 3 * .5), -1, .7 + (i % 3) * .3));
const stand = (c, o) => ({ ...POSES.stand(c.t), ...o });

const count = (c, n, y = 9.2, size = 190) => { show(big, 0, y, -2); c.over(String(n), 0, y, -1.6, { size }); };
const pair = (c, nf, zf, o = {}) => {
  put(noah, { ...POSES.sit(c.t), x: -1.7, y: .25, z: 0, face: nf, ...o.noah });
  put(zara, { ...POSES.sit(c.t + 1), x: 1.7, y: .25, z: 0, face: zf, ...o.zara });
};

const coverSet = burst('#ffd9d9', '#d32a2a');
const COVER = { at: 1.0, lines: [["DON'T", 180, '#ffffff', 380, -3], ['LOOK', 270, '#ffe03d', 640, -3]], scene: (c) => {
  put(noah, { ...POSES.panic(.3), x: -2.1, y: -3.6, z: 2.4, yaw: 18, face: 'scared' }, 1.02);
  put(zara, stand(c, { x: 2.1, y: -3.6, z: 2.4, yaw: -18, face: 'smile' }), 1.02);
  show(big, 0, 4.4, 1.5, .7); c.over('99', 0, 4.4, 1.9, { size: 150 });
  return { set: coverSet, cam: cam(0, 3.4, 0, 17, 0, .2) };
} };

const opening = (c, el) => {
  const sat = easeOut(el / .45);
  townRule(c, 'SCREENS NAME', 'YOUR CRUSH');
  put(noah, { ...POSES.sit(el), x: -1.7, y: .25, z: 0, head: [0, 10, 0], face: 'shock' }, 1.05);
  put(zara, { ...POSES.sit(el), x: lerp(4.5, 1.7, sat), y: .25 + (1 - sat) * 1.4, z: 0, face: 'smile' }, 1.05);
  count(c, 90);
  return { set: gym, cam: glide(cam(0, 5, 0, 20, 0, 1), cam(0, 5.2, 0, 17.5, 0, .8), clamp(el / 2.5)) };
};
shot('hook', (c) => opening(c, c.el));
shot('rule', (c) => {
  pair(c, 'worry', 'smile');
  count(c, c.said('hundred,') ? 100 : 90);
  if (c.said('name.')) c.tag("? ? ?", { size: 130, y: 640 });
  return { set: gym, cam: glide(cam(0, 6, 0, 20, 0, .8), cam(0, 6.4, 0, 17, 0, .6), c.u) };
});
shot('look', (c) => {
  pair(c, 'focus', 'smile', { noah: { head: [0, -34, 0] } });
  count(c, 94);
  return { set: gym, cam: glide(cam(-1, 4.4, 0, 14, 0, 1), cam(-1.2, 4.4, 0, 12, 0, .8), c.u) };
});
shot('shoe', (c) => {
  const up = c.said('Ninety-seven.');
  pair(c, up ? 'shock' : 'worry', 'focus', { zara: { lean: 34, head: [18, 0, 0], armL: [60, 6, 10], armR: [60, 6, 10] }, noah: { head: [0, up ? 22 : -20, 0] } });
  count(c, up ? 97 : 94);
  return { set: gym, cam: glide(cam(0, 4.4, 0, 17, 0, 1), cam(.2, 4.6, 0, 15, 0, .8), c.u), shake: up ? .18 * Math.exp(-c.since('Ninety-seven.') * 5) : 0 };
});
const stare = (c) => [-5.6, -3.8, 3.8, 5.6].forEach((x, i) => put(crowd[i], stand(c, { x, z: -3, yaw: -x * 6, face: ['shock', 'awkward', 'worry', 'shock'][i] })));
shot('nine', (c) => {
  const up = c.said('Ninety-nine.');
  stare(c); pair(c, 'wince', 'awkward');
  count(c, up ? 99 : 98, 9.2, up ? 230 : 200);
  return { set: gym, cam: glide(cam(0, 6, 0, 22, 0, .8), cam(0, 6.6, 0, 17, 0, .6), c.u), shake: up ? .2 * Math.exp(-c.since('Ninety-nine.') * 4) : 0 };
});
shot('why', (c) => {
  pair(c, 'wince', 'worry', { zara: { yaw: -30, head: [0, -20, 0] }, noah: { head: [8, -30, 0] } });
  count(c, 99);
  return { set: gym, cam: glide(cam(.8, 4.4, 0, 14, 0, 1), cam(1, 4.4, 0, 12, 0, .8), c.u) };
});
shot('did', (c) => {
  const turn = smooth(0, .5, c.since('do.'));
  pair(c, 'smile', 'worry', {noah: { yaw: 30 * turn, head: [0, 24 * turn, 0] }, zara: { yaw: -30, head: [0, -20, 0] } });
  count(c, 99);
  return { set: gym, cam: glide(cam(0, 4.4, 0, 15, 0, 1), cam(0, 4.6, 0, 13, 0, .8), c.u) };
});
shot('broke', (c) => {
  const off = c.said('breaks.');
  pair(c, 'shock', 'shock'); stare(c);
  show(big, 0, 9.2, -2); big.rotation.z = off ? -.22 : 0;
  c.over(off ? 'X X' : '99', 0, 9.2, -1.6, { size: 180 });
  return { set: gym, cam: glide(cam(0, 6, 0, 21, 0, .8), cam(0, 6.4, 0, 18, 0, .6), c.u), shake: off ? .3 * Math.exp(-c.since('breaks.') * 4) : 0 };
});
const wallOf = (c, label, size) => [[-4, 9.4], [4, 9.4], [-4, 6.6], [4, 6.6]].forEach(([x, y], i) => { show(small[i], x, y, -3); c.over(label, x, y, -2.6, { size, key: i }); });   // equal text+opts share one label, so key each screen
shot('every', (c) => {
  pair(c, 'shock', 'shock');
  if (c.said('lights')) wallOf(c, '100', 110);
  return { set: gym, cam: glide(cam(0, 6, 0, 24, 0, 1), cam(0, 6, 0, 21, 0, .8), c.u), shake: c.said('lights') ? .25 * Math.exp(-c.since('lights') * 4) : 0 };
});
shot('name', (c) => {
  const you = c.said('Yours.');
  pair(c, you ? 'scared' : 'shock', you ? 'happy' : 'shock');
  wallOf(c, you ? 'YOU' : '100', you ? 130 : 110);
  if (you) rain(c);
  return { set: gym, cam: glide(cam(0, 6, 0, 22, 0, 1), cam(0, 5.6, 0, 18, 0, .8), c.u), shake: you ? .2 * Math.exp(-c.since('Yours.') * 4) : 0 };
});
shot('loop', (c) => {
  if (c.said('when')) return opening(c, 0);
  pair(c, 'awkward', 'happy'); rain(c);
  return { set: gym, cam: glide(cam(0, 4.6, 0, 18, 0, 1), cam(0, 4.8, 0, 20, 0, 1.2), c.u) };
});
