"use strict";
// A photograph of the room, made by following light through the products' own 3D models.
// Nothing is redrawn by an AI model, so every piece keeps its real shape and texture.
window.StudioPhoto = (() => {
  const T = window.THREE;
  const CEILING = 270;
  // Pictures and plants are many colours at once; one number cannot describe them.
  const MANY_COLOURS = new Set(["wall_art", "plant"]);
  const MATCHED = 6, ROUNDS = 3;
  // The shop's own textures are the reference. A correction may only nudge them, or a piece
  // standing in shade or warm light gets repainted into a colour the product does not have.
  const NUDGE = 0.12, BALANCE = 0.12;

  function lab(rgb) {
    const [r, g, b] = rgb.map((v) => (v > 0.04045 ? ((v + 0.055) / 1.055) ** 2.4 : v / 12.92));
    const f = (t) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
    const x = f((0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.9505), y = f(0.2126 * r + 0.7152 * g + 0.0722 * b), z = f((0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.089);
    return [116 * y - 16, 500 * (x - y), 200 * (y - z)];
  }
  // Lightness counts half: a piece in shade is darker in any honest photograph.
  const distance = (a, b) => { const p = lab(a), q = lab(b); return Math.hypot((p[0] - q[0]) / 2, p[1] - q[1], p[2] - q[2]); };
  const fromHex = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const linear = (v) => (v > 0.04045 ? ((v + 0.055) / 1.055) ** 2.4 : v / 12.92);

  // The room as the light sees it: what is visible now, plus a ceiling and soft daylight.
  function stage(source, room) {
    const scene = new T.Scene(), owners = new Map();
    scene.background = new T.Color("#f3efe8");
    source.updateMatrixWorld(true);
    const walk = (node, item) => {
      if (!node.visible || node.isSprite) return;
      const owner = "item" in node.userData ? node.userData.item : item;
      if (node.isMesh) {
        const material = node.material.clone();
        material.transparent = false; material.opacity = 1; material.depthWrite = true;
        const copy = new T.Mesh(node.geometry, material);
        copy.matrixAutoUpdate = false; copy.matrix.copy(node.matrixWorld); copy.matrixWorld.copy(node.matrixWorld);
        scene.add(copy);
        if (owner) owners.set(copy, owner);
      }
      node.children.forEach((child) => walk(child, owner));
    };
    walk(source, null);
    const ring = room.polygon;
    const ceiling = new T.Mesh(new T.ShapeGeometry(new T.Shape(ring.map((p) => new T.Vector2(p.x, p.y)))), new T.MeshStandardMaterial({ color: "#f7f5f1", roughness: 1, side: T.DoubleSide }));
    ceiling.rotation.x = Math.PI / 2; ceiling.position.y = CEILING;
    scene.add(ceiling);
    const middle = ring.reduce((sum, p) => ({ x: sum.x + p.x / ring.length, y: sum.y + p.y / ring.length }), { x: 0, y: 0 });
    const lamp = (width, height, power, color, at, towards) => {
      const light = new T.RectAreaLight(color, power, width, height);
      light.position.set(...at); light.lookAt(...towards); scene.add(light);
    };
    for (const { kind, start, end } of room.openings) {
      if (kind !== "window") continue;
      const width = Math.hypot(end.x - start.x, end.y - start.y), x = (start.x + end.x) / 2, z = (start.y + end.y) / 2;
      let nx = -(end.y - start.y) / width, nz = (end.x - start.x) / width;
      if (nx * (middle.x - x) + nz * (middle.y - z) < 0) { nx = -nx; nz = -nz; }
      lamp(width - 16, 110, 7, "#ffffff", [x + nx * 16, 152, z + nz * 16], [x + nx * 200, 90, z + nz * 200]);
    }
    const xs = ring.map((p) => p.x), zs = ring.map((p) => p.y);
    lamp((Math.max(...xs) - Math.min(...xs)) * 0.55, (Math.max(...zs) - Math.min(...zs)) * 0.55, 2.2, "#ffffff", [middle.x, CEILING - 4, middle.y], [middle.x, 0, middle.y]);
    return { scene, owners };
  }

  // Which piece each pixel shows: the same view with one flat colour per piece.
  function pieceMap(renderer, scene, owners, camera, width, height) {
    const target = new T.WebGLRenderTarget(width, height), kept = new Map(), ids = [];
    const colours = new Map([[null, new T.MeshBasicMaterial({ color: 0x000000, side: T.DoubleSide })]]);
    scene.traverse((node) => {
      if (!node.isMesh) return;
      const item = owners.get(node) || null;
      if (item && !ids.includes(item)) ids.push(item);
      if (!colours.has(item)) colours.set(item, new T.MeshBasicMaterial({ color: new T.Color().setRGB((ids.indexOf(item) + 1) / 255, 0, 0, T.LinearSRGBColorSpace), side: node.material.side, toneMapped: false }));
      kept.set(node, node.material); node.material = colours.get(item);
    });
    const background = scene.background;
    scene.background = new T.Color(0x000000);
    renderer.setRenderTarget(target); renderer.render(scene, camera);
    const pixels = new Uint8Array(width * height * 4);
    renderer.readRenderTargetPixels(target, 0, 0, width, height, pixels);
    renderer.setRenderTarget(null); target.dispose();
    scene.background = background;
    kept.forEach((material, node) => { node.material = material; });
    return { pixels, ids };
  }

  // The middle colour of each piece's pixels in the finished photograph.
  function measure(canvas, map) {
    const copy = document.createElement("canvas");
    copy.width = canvas.width; copy.height = canvas.height;
    const pen = copy.getContext("2d", { willReadFrequently: true });
    pen.drawImage(canvas, 0, 0);
    const data = pen.getImageData(0, 0, copy.width, copy.height).data, seen = new Map();
    for (let y = 0; y < copy.height; y++) for (let x = 0; x < copy.width; x++) {
      const id = map.pixels[((copy.height - 1 - y) * copy.width + x) * 4];
      if (!id) continue;
      const item = map.ids[id - 1], at = (y * copy.width + x) * 4;
      if (!seen.has(item)) seen.set(item, [[], [], []]);
      seen.get(item).forEach((list, channel) => list.push(data[at + channel] / 255));
    }
    return new Map([...seen].filter(([, lists]) => lists[0].length > 250).map(([item, lists]) => [item, lists.map((list) => list.sort((a, b) => a - b)[list.length >> 1])]));
  }

  // One white balance for the whole picture, fitted to all products at once, as a camera
  // does. It removes the room's colour cast without treating any piece differently.
  function balance(canvas, map, wanted) {
    const got = measure(canvas, map), ratios = [[], [], []];
    for (const { target, items } of wanted.values()) for (const item of items) {
      const colour = got.get(item);
      if (colour) ratios.forEach((list, i) => list.push((linear(target[i]) + 0.01) / (linear(colour[i]) + 0.01)));
    }
    if (!ratios[0].length) return;
    const gain = ratios.map((list) => Math.min(1 + BALANCE, Math.max(1 - BALANCE, list.sort((a, b) => a - b)[list.length >> 1])));
    const tables = gain.map((factor) => Uint8ClampedArray.from({ length: 256 }, (_, value) => {
      const light = linear(value / 255) * factor;
      return 255 * (light > 0.0031308 ? 1.055 * light ** (1 / 2.4) - 0.055 : 12.92 * light);
    }));
    const copy = document.createElement("canvas");
    copy.width = canvas.width; copy.height = canvas.height;
    const pen = copy.getContext("2d");
    pen.drawImage(canvas, 0, 0);
    const image = pen.getImageData(0, 0, copy.width, copy.height);
    for (let i = 0; i < image.data.length; i += 4) for (let c = 0; c < 3; c++) image.data[i + c] = tables[c][image.data[i + c]];
    pen.putImageData(image, 0, 0);
    return copy;
  }

  function smooth(renderer, texture) {
    const quad = new T.FullScreenQuad(new T.DenoiseMaterial({ map: texture, sigma: 3.5, threshold: 0.07, kSigma: 1 }));
    renderer.setRenderTarget(null); quad.render(renderer);
    quad.material.dispose(); quad.dispose();
  }

  async function render({ source, room, camera, width = 1280, height = 960, samples = 160, onProgress = () => {} }) {
    const renderer = new T.WebGLRenderer({ preserveDrawingBuffer: true });
    renderer.setPixelRatio(1); renderer.setSize(width, height, false);
    // Neutral tone mapping is made to keep product colours.
    renderer.toneMapping = T.NeutralToneMapping;
    const tracer = new T.WebGLPathTracer(renderer);
    try {
      const { scene, owners } = stage(source, room);
      tracer.tiles.set(3, 3);
      tracer.textureSize.set(1024, 1024);
      tracer.bounces = 5;
      tracer.filterGlossyFactor = 0.5;
      Object.assign(tracer, { renderDelay: 0, minSamples: 1, fadeDuration: 0, rasterizeScene: false, dynamicLowRes: false, renderToCanvas: false });
      const map = pieceMap(renderer, scene, owners, camera, width, height);
      tracer.setScene(scene, camera);
      const trace = async (count, from, share) => {
        tracer.reset();
        const stop = Date.now() + 1800000;
        while (tracer.samples < count) {
          tracer.renderSample();
          onProgress(Math.min(0.99, from + share * (tracer.samples / count)));
          await new Promise((next) => setTimeout(next, 0));
          if (renderer.getContext().isContextLost() || Date.now() > stop) throw new Error("context lost");
        }
        smooth(renderer, tracer.target.texture);
      };

      // Compare each product with its store photo and correct it until they agree. Copies of
      // one product are judged together, so they never end up in two different colours.
      const wanted = new Map();
      for (const item of map.ids) {
        if (!item.product?.color || item.product.model_source !== "shop" || MANY_COLOURS.has(item.category)) continue;
        if (!wanted.has(item.product.id)) wanted.set(item.product.id, { target: fromHex(item.product.color), items: [] });
        wanted.get(item.product.id).items.push(item);
      }
      // The average colour of one product's pieces, or null when they are barely seen.
      const colourOf = (got, items) => {
        const seen = items.map((item) => got.get(item)).filter(Boolean);
        return seen.length ? [0, 1, 2].map((i) => seen.reduce((sum, colour) => sum + colour[i], 0) / seen.length) : null;
      };
      const tint = (items, step) => {
        const done = new Set(), factor = new T.Color().setRGB(...step, T.LinearSRGBColorSpace);
        scene.traverse((node) => {
          if (!node.isMesh || !items.includes(owners.get(node)) || done.has(node.material)) return;
          done.add(node.material);
          node.material.color.multiply(factor);
        });
      };
      const before = new Map();
      for (let round = 0; round < ROUNDS; round++) {
        await trace(Math.max(8, Math.round(samples / 6)), round * 0.1, 0.1);
        const got = measure(renderer.domElement, map);
        let changed = false;
        for (const [id, product] of wanted) {
          const colour = colourOf(got, product.items);
          if (!colour) continue;
          const far = distance(colour, product.target);
          if (!before.has(id)) before.set(id, far);
          // Light bouncing between pieces can make a correction overshoot, so the best is kept.
          if (!product.best || far < product.best.far) product.best = { far, gain: product.gain || [1, 1, 1] };
          if (far <= MATCHED) continue;
          const gain = product.gain || [1, 1, 1];
          product.gain = gain.map((value, i) => Math.min(1 + NUDGE, Math.max(1 - NUDGE, value * (linear(product.target[i]) + 0.01) / (linear(colour[i]) + 0.01))));
          tint(product.items, product.gain.map((value, i) => value / gain[i]));
          changed = true;
        }
        if (!changed) break;
        tracer.updateMaterials();
      }
      let reverted = false;
      for (const product of wanted.values()) {
        if (!product.best || !product.gain) continue;
        tint(product.items, product.best.gain.map((value, i) => value / product.gain[i]));
        product.gain = product.best.gain; reverted = true;
      }
      if (reverted) tracer.updateMaterials();
      await trace(samples, 0.3, 0.7);
      const picture = balance(renderer.domElement, map, wanted) || renderer.domElement;
      const got = measure(picture, map), report = [];
      for (const [id, product] of wanted) {
        const colour = colourOf(got, product.items);
        if (!colour) continue;
        const after = distance(colour, product.target);
        report.push({ numbers: product.items.map((item) => item.number), category: product.items[0].category, before: before.get(id) ?? after, after, matched: after <= MATCHED });
      }
      const blob = await new Promise((done) => picture.toBlob(done, "image/jpeg", 0.92));
      return { blob, pieces: report };
    } finally {
      try { tracer.dispose(); } catch { /* the context below is dropped anyway */ }
      renderer.dispose(); renderer.forceContextLoss();
    }
  }

  return { render, distance };
})();
