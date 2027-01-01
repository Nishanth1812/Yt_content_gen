// Still cards for carousels, single images and Instagram stories (cards.json). One shot per card, no narration.
CHALK.U = [[0, 0, 0, 2, 0, 4.4, .6, 5.6, 2, 6, 3.4, 5.6, 4, 4.4, 4, 2, 4, 0]];  // the kit's 5-point U draws as a V
const noah = actor(NOAH), zara = actor(ZARA), tyler = actor(TYLER), cruz = actor(CRUZ), lunch = actor(LUNCH);
const kids = EXTRAS.slice(0, 6).map((s) => actor(s));
const ghost = actor({ shirt: '#e8ecf5', hoodie: true, pants: '#aab2c5', shoes: '#ffffff', skin: '#dfe6f2', hair: ['short', '#f4f6fb'] });
const shade = actor({ shirt: '#0b0d18', pants: '#0b0d18', shoes: '#0b0d18', skin: '#0b0d18', hair: ['short', '#0b0d18'] });

const hall = (wall) => { const s = makeSet(); makeRoom(s, { w: 34, d: 48, back: -12, h: 17, wall }); for (const x of [-9, 9]) PROPS.window(s, x, 7, -11.9); return s; };
const room = hall('#f6e7cb'), blue = hall('#bfe0f5'), green = hall('#d9ecd2'), old = hall('#d8b98a'), dark = hall('#3d4775');
const put_ = (K, x, z, pose_ = {}, face = 'smile', yaw = 0) => put(K, { ...POSES.stand(0), ...pose_, x, z, yaw, face });
const board = (text, x = 0, y = 7.4, w = 10, h = 2.6) => prop(sign(scene, x, y, -11.5, w, h, [].concat(text).map((l) => ` ${l} `), '#2f6b52', '#ffffff'));
const card = (text, x, y, z, w = 6, h = 1.8) => prop(sign(scene, x, y, z, w, h, [text]));
const up = (o) => { o.visible = true; return o; };
const shootAt = (set, dist, x = 0, y = 1.2, z = 0, sky) => ({ set, cam: cam(x, y, z, dist * .76, 0, 2.3), sky });

const classPhoto = board('PHOTO DAY', 0, 9.4), lastYear = board('LAST YEAR', 0, 9.4, 12), y1995 = board('1995', 0, 9.4), canteen = board('KITCHEN'), rules = board('3 RULES'), biscuits = board(['1 BISCUIT', 'LEFT'], 0, 8, 10, 3.6), newYear = board('2027'), exam = board('EXAM DAY'), tomorrow = board('TOMORROW'), lie = prop(sign(scene, 0, 7, 0, 6.4, 2.6, ['I DID MY', 'HOMEWORK']));
const photoNear = board('PHOTO DAY', 1.2, 9.4, 6, 2), biscuitsNear = board(['1 BISCUIT', 'LEFT'], 0, 8.4, 5.2, 2.5);
const desk = prop(PROPS.desk(scene, 0, 0, 0, { paper: false, pencil: null })), desk2 = prop(PROPS.desk(scene, 0, 0, 0, { paper: false, pencil: null }));
const chair = prop(PROPS.chair(scene, 0, 0, 0, '#2f7be0')), chair2 = prop(PROPS.chair(scene, 0, 0, 0, '#ff7a5a'));
const tig = prop(tiger(scene)), hor = prop(horse(scene)), brd = prop(bird(scene)), kit = prop(cat(scene));
const cash = prop(group(scene)); add(cash, block(1.9, .12, 1.0, { r: .03 }), '#37b86b'); add(cash, block(.7, .14, .7, { r: .05 }), '#d8f5dc');

const beast = prop(bear(scene));
const detention = board('DETENTION'), maths = board('MATH'), caught = board('CAUGHT!'), meds = board(['FOR MOMS', 'MEDICINE'], 0, 8, 10, 3.6);
const paper = card(' NOTE ', 0, 0, 0, 2.6, 1.8);
const made = (...parts) => { const g = prop(group(scene)); for (const [geo, color, ...at] of parts) add(g, geo, color, ...at); return g; };
const door = made([block(.6, 7.4, .7, { r: .15 }), '#9a5f34', -2.1, 3.7, 0], [block(.6, 7.4, .7, { r: .15 }), '#9a5f34', 2.1, 3.7, 0], [block(4.8, .6, .7, { r: .15 }), '#9a5f34', 0, 7.5, 0]);
const stove = made([block(3.4, 2.6, 2, { r: .2 }), '#5a6075', 0, 1.3, 0], [block(2.4, 1.3, .2, { r: .1 }), glowing('#ff7a1a', 1), 0, 1.2, 1.05], [tube(.8, 1.1), '#c9ced8', 0, 3.15, 0], [ball(.3), glowing('#ffb020', 1), -1.1, 2.75, .6], [ball(.3), glowing('#ffb020', 1), 1.1, 2.75, .6]);
const lockers = made(...[0, 1, 2].flatMap((i) => [[block(1.7, 6, 1, { r: .12 }), '#2f7be0', i * 1.8, 3, 0], [block(1, .14, .1, { r: .03 }), '#17120f', i * 1.8, 5.3, .55], [block(1, .14, .1, { r: .03 }), '#17120f', i * 1.8, 4.9, .55]]));
const bag = made([block(2.2, 2.3, 1.4, { r: .5 }), '#e8463f', 0, 1.15, 0], [block(1.5, .9, .4, { r: .2 }), '#ffc928', 0, .8, .75]);
const sheets = [0, 1, 2, 3].map(() => made([block(.9, 1.2, .06, { r: .02 }), '#ffffff', 0, 0, 0]));
const biscuit = made([tube(.6, .22), '#d89a4e', 0, 0, 0, 90], [ball(.1), '#5a3520', -.2, .15, .13], [ball(.1), '#5a3520', .22, -.12, .13]);
const crumbs = [0, 1, 2, 3, 4].map(() => made([ball(.11), '#d89a4e', 0, 0, 0]));
const money = (x, y, z, s) => { show(cash, x, y, z, s); cash.rotation.x = 1.3; };

const photo = (set, sign_, dist, x = 0, y = 1.2, z = 0) => {
  up(sign_);
  [-4, -1.35, 1.35, 4].forEach((px, i) => put_(kids[i], px, 0, {}, ['grin', 'smile', 'happy', 'smile'][i]));
  put_(noah, -2.8, -3, { y: 1.6 }, 'smile'); put_(zara, 0, -3, { y: 1.6 }, 'happy'); put_(ghost, 2.8, -3, { y: 1.6 }, 'focus');
  return shootAt(set, dist, x, y, z);
};
shot('p1', () => photo(room, classPhoto, 29, 0, 1.4));
shot('p2', () => photo(room, photoNear, 14, 2.6, 4, -3));
shot('p3', () => photo(blue, lastYear, 29, 0, 1.4));
shot('p4', () => photo(old, y1995, 29, 0, 1.4));
const beside = (set) => {
  show(desk, -1.9, 0, .8); show(desk2, 1.9, 0, .8);
  put(noah, { ...POSES.sit(0), x: -1.9, z: -.8, head: [0, 30, 0], face: 'scared' }); put(ghost, { ...POSES.sit(0), x: 1.9, z: -.8, head: [0, -30, 0], face: 'smile' });
  return shootAt(set, 19, 0, 1);
};
shot('p5', () => beside(room));
shot('p6', () => { put_(noah, -1.5, 0, { head: [0, 14, 0] }, 'shock', 14); put_(ghost, 1.4, .5, { side: -18, head: [0, -30, 10] }, 'smile', -34); return shootAt(dark, 14, 0, 2.6); });
shot('p7', () => { put_(ghost, 0, 0, { armR: [0, 150, 20] }, 'happy'); show(desk, -4, 0, -2); show(desk2, 4, 0, -2); return shootAt(blue, 19, 0, 1.8); });

shot('a1', () => { show(tig, -3, 0, 0, 1, 20); show(hor, 3, 0, -2, .85, -25); show(kit, -1.2, 0, 3, .6, 10); show(brd, 2.2, 1.4, 3, 1.1, -15); return shootAt(green, 27, 0, 1.2); });
const pet = (o, K, set, s = 1, y = 0) => { show(o, -1.7, y, 0, s, 18); put_(K, 2.3, 0, {}, 'happy', -18); return shootAt(set, 21, 0, 1); };
shot('a2', () => pet(tig, tyler, room));
shot('a3', () => { show(door, -1.7, 0, .6); show(hor, -1.7, 0, -.4, .9, 8); put_(zara, 2.7, 1, {}, 'awkward', -22); return shootAt(blue, 22, 0, 1.6); });
shot('a4', () => { show(brd, 0, 5.6, 1, 1.1, 35); put_(zara, 2.3, 0, { head: [0, -14, 8] }, 'happy', -18); put_(noah, -2.3, 0, {}, 'shock', 18); return shootAt(green, 21, 0, 1.4); });
shot('a5', () => { up(maths); show(desk, -1.4, 0, 0); show(kit, -1.4, 2.36, 0, .6, 15); put_(noah, 2.6, 0, {}, 'awkward', -18); return shootAt(room, 20, 0, 1.2); });
shot('a6', () => { show(beast, -1.8, 0, -1.5, 1.15, 14); put_(tyler, 2.3, 1.5, { armL: [-20, 40, 90], armR: [-20, 40, 90] }, 'grin', -14); put_(noah, 4.6, -1, {}, 'scared', -30); return shootAt(dark, 27, 0, 2, 0, '#141a3a'); });
shot('a7', () => { [noah, zara, tyler].forEach((K, i) => put_(K, (i - 1) * 3.2, 1, {}, ['worry', 'happy', 'grin'][i])); show(brd, 0, 6.4, -1, 1.3); return shootAt(green, 28, 0, .2); });

shot('n1', () => { up(detention); show(desk, 0, 0, .8); put(noah, { ...POSES.sit(0), x: 0, z: -.8, head: [28, 0, 14], face: 'blink' }); show(paper, 2.9, 4, 1.5, .8, -18); paper.rotation.z = .2; return shootAt(dark, 21, 0, 1.6, 0, '#141a3a'); });
shot('n2', () => { up(rules); put_(noah, -1.6, 0, {}, 'worry', 20); show(desk, 2, 0, .5); return shootAt(dark, 22, 0, 1.6); });
shot('n3', () => { put_(noah, 0, 0, { armR: [0, 160, 0] }, 'focus'); return shootAt(room, 17, 0, 1.6); });
shot('n4', () => { show(desk, 2.4, 0, -1, 1, 24); desk.rotation.z = .25; put_(noah, -2, 1, { head: [0, -40, 0] }, 'shock', 20); return shootAt(dark, 22, 0, 1.2); });
shot('n5', () => { up(canteen); put_(lunch, 0, -2, {}, 'grin'); return shootAt(blue, 20, 0, 1.6, -2); });
shot('n6', () => { up(canteen); show(stove, 1.6, 0, -2); put_(shade, -1.2, -4, {}, 'focus', 10); put_(noah, -3, 1.5, {}, 'scared', 40); return shootAt(dark, 22, 0, 1.6, 0, '#141a3a'); });
shot('n7', () => { show(door, -3, 0, -3); show(lockers, 1.4, 0, -3); put_(noah, -.4, 1, { head: [0, 30, 0] }, 'scared'); return shootAt(dark, 22, 0, 1.8, 0, '#141a3a'); });

shot('m1', () => { money(2.4, 3, 1.4, 1.7); put_(noah, -1.2, 0, { head: [8, 30, 0] }, 'shock', 15); return shootAt(room, 20, 0, 1.4); });
shot('m2', () => { show(cash, -2.6, 3.4, 1.2, 1, 0); cash.rotation.x = 1.3; put_(noah, -2.6, 0, {}, 'focus', 20); put_(tyler, 2.6, -3, { head: [30, 0, 0] }, 'worry', -20); return shootAt(room, 23, 0, 1.4); });
shot('m3', () => { show(bag, 2, 0, 1.5, 1, -20); sheets.forEach((p, i) => { show(p, [-3, -1.8, 2.6, 3.4][i], [4.2, 6.2, 5.6, 3.4][i], .5); p.rotation.z = i * 1.3; }); put(tyler, { ...POSES.panic(.4), x: -.6, z: 0, yaw: 12, face: 'scared' }); return shootAt(green, 20, 0, 1.8); });
shot('m4', () => { show(desk, 0, 0, 0); money(-1.5, 3.1, .8, 1.3); show(paper, 1.4, 3.3, .8, .8, -12); put_(noah, 0, -2.2, { head: [18, 0, 0] }, 'worry'); return shootAt(room, 15, 0, 1.4); });
shot('m5', () => { up(meds); money(0, 2.9, 1.9, 1.2); put_(noah, 0, 0, { armL: [60, 10, 40], armR: [60, 10, 40] }, 'worry'); return shootAt(blue, 20, 0, 2); });
shot('m6', () => { money(0, 2.9, 1.3, 1.1); put_(noah, -2.1, 0, { armL: [75, 0, 40] }, 'smile', 34); put_(tyler, 2.1, 0, { armR: [75, 0, 40] }, 'happy', -34); return shootAt(green, 20, 0, 1.6); });
shot('m7', () => { money(1.7, 3.1, 1.4, 1.2); put_(noah, -.6, 0, { armL: [70, 10, 30], head: [8, 18, 0] }, 'worry'); show(lockers, -7, 0, -4); return shootAt(room, 19, 0, 1.6); });

const trio = (faces, set = green) => { up(biscuits); [noah, zara, tyler].forEach((K, i) => put_(K, (i - 1) * 3.5, 0, {}, faces[i])); return shootAt(set, 27, 0, 1.3); };
shot('l1', () => trio(['awkward', 'sideeye', 'focus']));
const speaker = (K, face, set) => { up(biscuitsNear); put_(K, 0, 0, {}, face); return shootAt(set, 17, 0, 1.6); };
shot('l2', () => speaker(noah, 'awkward', room));
shot('l3', () => speaker(zara, 'sideeye', blue));
shot('l4', () => speaker(tyler, 'grin', room));
shot('l5', () => trio(['worry', 'sideeye', 'focus'], dark));
shot('l6', () => { up(caught); show(biscuit, 1.5, 3, 1.5, 1.2); crumbs.forEach((o, i) => show(o, -.9 + i * .42, 3.3 - (i % 3) * .5, 1.5)); put_(noah, 0, 0, { armL: [60, 20, 30] }, 'awkward'); put_(zara, -3.6, -1, {}, 'sideeye', 24); put_(tyler, 3.6, -1, {}, 'shock', -24); return shootAt(green, 23, 0, 1.6); });
shot('l7', () => { [noah, zara, tyler].forEach((K, i) => put_(K, (i - 1) * 3.5, 0, { armL: [0, 30, 20], armR: [0, 30, 20] }, ['awkward', 'happy', 'grin'][i])); return shootAt(blue, 27, 0, .2); });

shot('r1', () => { up(lie); put_(noah, 0, 0, {}, 'awkward'); return shootAt(room, 20, 0, 1.6); });

shot('s1230', () => { put_(noah, -2.3, 0, {}, 'focus', 15); put_(ghost, 2.3, 0, {}, 'smile', -15); return shootAt(blue, 22, 0, 1.6); });
shot('s0101', () => { up(newYear); [noah, zara, tyler].forEach((K, i) => put_(K, (i - 1) * 3.5, 0, { armL: [0, 150, 30], armR: [0, 150, 30] }, 'happy')); return shootAt(dark, 27, 0, 1.6); });
shot('s0103', () => { up(exam); show(desk, 0, 0, 1); put(noah, { ...POSES.sit(0), x: 0, z: -.6, face: 'worry' }); return shootAt(room, 20, 0, 1.4); });
shot('s0104', () => { up(tomorrow); put_(zara, 0, 0, { head: [15, 0, 0] }, 'sideeye'); return shootAt(green, 19, 0, 1.8); });
shot('s0106', () => { show(desk, -2, 0, 0); put_(noah, 2, 0, {}, 'focus', -20); return shootAt(blue, 22, 0, 1.3); });
shot('s0108', () => { show(desk, -2.6, 0, 0); show(chair, -2.6, 0, -1.9); show(desk2, 2.6, 0, 0); show(chair2, 2.6, 0, -1.9); put_(zara, 0, -1, {}, 'happy'); return shootAt(room, 24, 0, 1.3); });
shot('s0110', () => { put_(tyler, 0, 0, { armR: [0, 100, 40] }, 'grin'); return shootAt(green, 18, 0, 1.6); });

const COVER = { at: 0, lines: [], scene: () => shootAt(room, 20) };
