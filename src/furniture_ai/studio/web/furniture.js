"use strict";
// Simple furniture shapes at the product's real size. The front of every piece faces +z.
// They show size, type and colour; they are not models of the product.
window.StudioFurniture = (() => {
  const T = window.THREE;

  function kit(colors) {
    const material = (color, roughness, metalness = 0) => new T.MeshStandardMaterial({ color, roughness, metalness });
    const paint = {
      main: material(colors.main, 0.9), soft: material(new T.Color(colors.main).lerp(new T.Color("#fff"), 0.18), 0.95),
      wood: material(colors.wood, 0.6), dark: material(new T.Color(colors.wood).multiplyScalar(0.62), 0.65),
      metal: material(colors.metal, 0.35, 0.7), white: material("#f4f1ea", 0.95), textile: material(colors.textile, 0.95),
    };
    const group = new T.Group();
    const add = (mesh, x, y, z) => { mesh.position.set(x, y, z); mesh.castShadow = mesh.receiveShadow = true; group.add(mesh); return mesh; };
    return {
      group, paint,
      // y is the underside, so pieces stack without halving heights.
      block: (w, h, d, x, y, z, skin, round = 1.5) => add(new T.Mesh(new T.RoundedBoxGeometry(w, h, d, 3, Math.min(round, w / 2.1, h / 2.1, d / 2.1)), skin), x, y + h / 2, z),
      rod: (radius, h, x, y, z, skin, top = radius) => add(new T.Mesh(new T.CylinderGeometry(top, radius, h, 20), skin), x, y + h / 2, z),
    };
  }
  const spread = (count, span) => Array.from({ length: count }, (_, i) => -span / 2 + (span / count) * (i + 0.5));
  function legs(k, w, d, h, inset, skin, radius = 2) {
    for (const x of [-1, 1]) for (const z of [-1, 1]) k.rod(radius * 0.7, h, x * (w / 2 - inset), 0, z * (d / 2 - inset), skin, radius);
  }

  function seating(k, w, d, h) {
    const arm = Math.min(w * 0.12, 22), foot = Math.min(h * 0.14, 12), seat = h * 0.5, back = Math.min(d * 0.26, 24);
    const inner = w - 2 * arm, count = Math.max(1, Math.round(inner / 78));
    legs(k, w, d, foot, 8, k.paint.dark, 2.4);
    k.block(w, seat * 0.62 - foot, d, 0, foot, 0, k.paint.main, 3);
    k.block(w, h - foot, back * 0.7, 0, foot, -d / 2 + back * 0.35, k.paint.main, 5);
    for (const side of [-1, 1]) k.block(arm, h * 0.68 - foot, d, side * (w - arm) / 2, foot, 0, k.paint.main, 6);
    for (const x of spread(count, inner)) {
      k.block(inner / count - 1.5, seat * 0.4, d - back - 1, x, seat * 0.62, back / 2, k.paint.soft, 5);
      const cushion = k.block(inner / count - 3, h * 0.44, 15, x, seat * 0.98, -d / 2 + back * 0.95, k.paint.soft, 7);
      cushion.rotation.x = -0.14;
    }
  }
  function floorSeating(k, w, d, h) {
    const base = Math.min(h * 0.45, 34), count = Math.max(1, Math.round(w / 80));
    k.block(w, base * 0.45, d, 0, 0, 0, k.paint.wood, 2);
    k.block(w - 2, base * 0.6, d - 2, 0, base * 0.42, 0, k.paint.main, 5);
    for (const x of spread(count, w)) k.block(w / count - 3, h - base, 17, x, base * 0.98, -d / 2 + 11, k.paint.soft, 7);
    for (const side of [-1, 1]) k.block(13, (h - base) * 0.6, d * 0.7, side * (w / 2 - 8), base, 6, k.paint.textile, 6);
  }
  function bed(k, w, d, h) {
    const frame = 28, mattress = 22;
    k.block(w, h, 8, 0, 0, -d / 2 + 4, k.paint.main, 4);
    k.block(w, frame, d - 6, 0, 4, 3, k.paint.main, 3);
    k.block(w - 6, mattress, d - 14, 0, frame, 3, k.paint.white, 6);
    k.block(w - 1, 9, d * 0.62, 0, frame + mattress - 5, d * 0.17, k.paint.textile, 4);
    const pillows = w > 125 ? 2 : 1;
    for (const x of spread(pillows, w - 16)) k.block((w - 16) / pillows - 8, 13, 40, x, frame + mattress - 1, -d / 2 + 34, k.paint.white, 6).rotation.x = 0.22;
  }
  function table(k, w, d, h, metalLegs) {
    k.block(w, 4, d, 0, h - 4, 0, k.paint.main, 1.2);
    legs(k, w, d, h - 4, Math.min(8, w * 0.1), metalLegs ? k.paint.metal : k.paint.dark, 2.6);
  }
  function cabinet(k, w, d, h, { drawers = 0, foot = 10, columns = Math.max(1, Math.round(w / 55)), top = k.paint.main } = {}) {
    if (foot > 5) legs(k, w, d, foot, 6, k.paint.metal, 1.8); else k.block(w - 4, foot, d - 6, 0, 0, -1, k.paint.dark, 0.5);
    k.block(w, h - foot, d - 2, 0, foot, -1, k.paint.main, 1);
    k.block(w + 0.6, 2.4, d + 0.4, 0, h - 2.4, 0, top, 0.8);
    const rows = drawers || 1, high = (h - foot - 5) / rows, wide = (w - 3) / columns;
    for (const x of spread(columns, w - 3)) for (let row = 0; row < rows; row++) {
      const y = foot + 1.5 + row * high;
      k.block(wide - 1.2, high - 1.2, 1.8, x, y, d / 2 - 1, k.paint.soft, 0.6);
      if (drawers) k.block(Math.min(16, wide * 0.4), 1.2, 1.6, x, y + high * 0.55, d / 2 + 0.6, k.paint.metal, 0.5);
      else k.block(1.2, Math.min(24, high * 0.3), 1.6, x + (x <= 0 ? 1 : -1) * (wide / 2 - 5), y + high * 0.42, d / 2 + 0.6, k.paint.metal, 0.5);
    }
  }
  function bookcase(k, w, d, h) {
    const shelves = Math.max(2, Math.round(h / 38)), step = (h - 3) / shelves;
    for (const side of [-1, 1]) k.block(3, h, d, side * (w / 2 - 1.5), 0, 0, k.paint.main, 0.6);
    k.block(w, h, 1.4, 0, 0, -d / 2 + 0.7, k.paint.dark, 0.4);
    for (let i = 0; i <= shelves; i++) k.block(w - 4, 2.6, d, 0, i * step, 0, k.paint.main, 0.5);
    const skins = [k.paint.textile, k.paint.dark, k.paint.white, k.paint.metal];
    for (let i = 0; i < shelves; i++) for (let j = 0, x = -w / 2 + 7; j < 7 && x < w * (i % 2 ? 0.1 : 0.32); j++, x += 5) k.block(3.8, step * (0.55 + ((i * 3 + j * 5) % 4) * 0.07), d * 0.6, x, i * step + 2.6, 0, skins[(i + j) % 4], 0.4);
  }
  function chair(k, w, d, h) {
    const seat = Math.min(46, h * 0.52);
    legs(k, w * 0.9, d * 0.9, seat - 6, 3, k.paint.dark, 1.9);
    k.block(w * 0.94, 7, d * 0.92, 0, seat - 7, 0, k.paint.main, 3);
    k.block(w * 0.9, h - seat - 4, 5, 0, seat + 2, -d / 2 + 5, k.paint.main, 3).rotation.x = -0.1;
  }
  function officeChair(k, w, d, h) {
    for (let i = 0; i < 5; i++) { const spoke = k.block(3, 3, w * 0.42, 0, 5, 0, k.paint.metal, 1); spoke.geometry.translate(0, 0, w * 0.21); spoke.rotation.y = i * Math.PI * 0.4; }
    k.rod(2.4, 34, 0, 7, 0, k.paint.metal);
    k.block(w * 0.78, 8, d * 0.76, 0, 40, 2, k.paint.main, 4);
    k.block(w * 0.72, h - 56, 6, 0, 54, -d / 2 + 9, k.paint.main, 4).rotation.x = -0.1;
    for (const side of [-1, 1]) k.block(5, 3, d * 0.42, side * w * 0.42, 62, 0, k.paint.metal, 1.2);
  }

  function rug(k, w, d) {
    const line = (inset, height, skin) => k.block(w - inset * 2, height, d - inset * 2, 0, 0, 0, skin, 0.4);
    line(0, 1, k.paint.main); line(7, 1.3, k.paint.soft); line(11, 1.5, k.paint.main);
    for (const x of spread(Math.max(3, Math.round(w / 45)), w - 50)) for (const z of spread(Math.max(2, Math.round(d / 45)), d - 50)) {
      k.block(15, 0.4, 15, x, 1.4, z, k.paint.soft, 0.1).rotation.y = Math.PI / 4;
    }
  }
  function sideTable(k, w, d, h) {
    const r = Math.min(w, d) / 2;
    k.rod(r, 3, 0, h - 3, 0, k.paint.main); k.rod(2.2, h - 5, 0, 2, 0, k.paint.metal); k.rod(r * 0.62, 2, 0, 0, 0, k.paint.metal);
  }
  function floorLamp(k, w, d, h) {
    const r = Math.min(w, d) / 2, shade = Math.min(36, h * 0.24);
    k.rod(r * 0.7, 2.5, 0, 0, 0, k.paint.metal); k.rod(1.2, h - shade, 0, 2, 0, k.paint.metal);
    const glow = new T.MeshStandardMaterial({ color: "#fff1d6", emissive: "#ffd89a", emissiveIntensity: 0.75, roughness: 0.9 });
    k.rod(r, shade, 0, h - shade, 0, glow, r * 0.75).castShadow = false;
    const light = new T.PointLight("#ffd9a0", 2600, 320, 1.8);
    light.position.set(0, h - shade / 2, 0); k.group.add(light);
  }
  function wallArt(k, w, d, h) {
    k.block(w, h, 2.4, 0, 0, 0, k.paint.dark, 0.5);
    k.block(w - 4, h - 4, 1, 0, 2, 1, k.paint.white, 0.2);
    k.block(w - 16, h - 16, 0.6, 0, 8, 1.4, k.paint.main, 0.2);
    k.block(w * 0.34, h * 0.34, 0.5, -w * 0.12, h * 0.36, 1.8, k.paint.textile, 0.2);
    k.block(w * 0.3, h * 0.2, 0.5, w * 0.14, h * 0.26, 2, k.paint.wood, 0.2);
  }
  function plant(k, w, d, h) {
    const pot = Math.min(32, h * 0.22), r = Math.max(9, Math.min(w, d) * 0.28);
    k.rod(r * 0.75, pot, 0, 0, 0, k.paint.white, r); k.rod(1.6, h * 0.5, 0, pot - 2, 0, k.paint.dark);
    const leaf = [new T.MeshStandardMaterial({ color: "#5d7a4e", roughness: 0.9 }), new T.MeshStandardMaterial({ color: "#76935f", roughness: 0.9 })];
    const crown = h - pot, span = Math.max(Math.min(w, d), h * 0.42);
    for (let i = 0; i < 46; i++) {
      const up = (i + 0.5) / 46, turn = i * 2.4, wide = Math.sin(Math.PI * (0.15 + up * 0.8)) * span * 0.47;
      const mesh = new T.Mesh(new T.CylinderGeometry(0.4, 4.6, 17, 5), leaf[i % 2]);
      mesh.scale.z = 0.35; mesh.position.set(Math.cos(turn) * wide * 0.8, pot + crown * (0.25 + up * 0.7), Math.sin(turn) * wide * 0.8);
      mesh.rotation.set(Math.sin(turn) * 0.9, 0, -Math.cos(turn) * 0.9); mesh.castShadow = true; k.group.add(mesh);
    }
  }

  const BUILDERS = {
    rug, side_table: sideTable, floor_lamp: floorLamp, wall_art: wallArt, plant,
    sofa: seating, armchair: seating, majlis_sofa: floorSeating, bed, dining_chair: chair, office_chair: officeChair, bookcase,
    coffee_table: (k, w, d, h) => { table(k, w, d, h); if (h > 30) k.block(w * 0.8, 2, d * 0.72, 0, h * 0.3, 0, k.paint.dark, 0.6); },
    dining_table: (k, w, d, h) => table(k, w, d, h), desk: (k, w, d, h) => table(k, w, d, h, true), console_table: (k, w, d, h) => table(k, w, d, h, true),
    tv_stand: (k, w, d, h) => cabinet(k, w, d, h, { columns: Math.max(2, Math.round(w / 60)) }),
    nightstand: (k, w, d, h) => cabinet(k, w, d, h, { drawers: 2, columns: 1 }),
    dresser: (k, w, d, h) => cabinet(k, w, d, h, { drawers: 3, columns: Math.max(1, Math.round(w / 70)) }), wardrobe: (k, w, d, h) => cabinet(k, w, d, h, { foot: 5 }),
    storage_cabinet: (k, w, d, h) => cabinet(k, w, d, h, { foot: 5 }), bathroom_vanity: (k, w, d, h) => cabinet(k, w, d, h, { foot: 5, top: k.paint.white }),
  };
  const WOODEN = new Set(["coffee_table", "tv_stand", "nightstand", "wardrobe", "dresser", "dining_table", "desk", "bookcase", "console_table", "storage_cabinet", "bathroom_vanity", "side_table"]);

  function build(item, palette) {
    const main = item.product?.color || (WOODEN.has(item.category) ? palette.wood : palette.textile);
    const k = kit({ ...palette, main });
    (BUILDERS[item.category] || ((kitted, w, d, h) => cabinet(kitted, w, d, h)))(k, item.width_cm, item.depth_cm, item.height_cm);
    return k.group;
  }
  // Shown for scale on any TV stand; it is not on the shopping list.
  function television(item, palette) {
    const k = kit({ ...palette, main: palette.wood }), h = item.height_cm, wide = Math.min(item.width_cm * 0.86, 145);
    const screen = new T.MeshStandardMaterial({ color: "#15171a", roughness: 0.35, metalness: 0.1 });
    k.block(wide * 0.3, 2, 18, 0, h, -2, k.paint.metal, 0.6); k.block(6, 8, 3, 0, h, -4, k.paint.metal, 0.6); k.block(wide, wide * 0.565, 3, 0, h + 7, -2, screen, 0.8);
    return k.group;
  }
  // A bed frame is sold without its mattress; one is shown so the bed reads as a bed.
  function mattress(item, base, palette) {
    const k = kit({ ...palette, main: palette.textile }), stated = /(\d{2,3})\s*x\s*(\d{3})\b/i.exec(item.product?.title || "");
    const w = Math.min(stated ? Number(stated[1]) : 999, item.width_cm - 8), d = Math.min(stated ? Number(stated[2]) : 999, item.depth_cm - 8);
    const z = item.depth_cm / 2 - 3 - d / 2, high = 20, count = w > 125 ? 2 : 1;
    k.block(w, high, d, 0, base, z, k.paint.white, 6);
    k.block(w + 2, 8, d * 0.64, 0, base + high - 4, z + d * 0.17, k.paint.textile, 4);
    for (const x of spread(count, w - 10)) k.block((w - 10) / count - 8, 13, 42, x, base + high - 1, z - d / 2 + 28, k.paint.white, 6).rotation.x = 0.2;
    return k.group;
  }
  return { build, television, mattress };
})();
