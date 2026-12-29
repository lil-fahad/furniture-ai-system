"use strict";
// Draws one room, or one product, in 3D. Units are centimetres; plan y becomes 3D z.
window.StudioViewer = (() => {
  const T = window.THREE;
  const WALL_HEIGHT = 270;
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const paint = (name, extra = {}) => new T.MeshStandardMaterial({ color: css(name), roughness: 0.85, ...extra });

  function wallPanel(a, b, low, high, material, inward = 0, normal = { x: 0, y: 0 }) {
    const at = (p, height) => [p.x + normal.x * inward, height, p.y + normal.y * inward];
    const geometry = new T.BufferGeometry();
    geometry.setAttribute("position", new T.Float32BufferAttribute([...at(a, low), ...at(b, low), ...at(b, high), ...at(a, high)], 3));
    geometry.setIndex([0, 1, 2, 0, 2, 3]);
    geometry.computeVertexNormals();
    return new T.Mesh(geometry, material);
  }

  function planks(color) {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 512;
    const pen = canvas.getContext("2d"), base = new T.Color(color);
    for (let row = 0; row < 8; row++) for (let part = -1; part < 2; part++) {
      const shade = base.clone().multiplyScalar(0.9 + ((row * 7 + part * 5 + 11) % 6) * 0.035);
      pen.fillStyle = `#${shade.getHexString()}`;
      pen.fillRect(part * 256 + (row * 97) % 256, row * 64, 254, 62.5);
    }
    pen.globalAlpha = 0.05; pen.strokeStyle = "#000";
    for (let i = 0; i < 90; i++) { const y = (i * 37) % 512; pen.beginPath(); pen.moveTo((i * 83) % 512, y); pen.lineTo((i * 83) % 512 + 170, y + (i % 3) - 1); pen.stroke(); }
    const texture = new T.CanvasTexture(canvas);
    texture.wrapS = texture.wrapT = T.RepeatWrapping;
    texture.colorSpace = T.SRGBColorSpace;
    texture.repeat.set(1 / 200, 1 / 200);
    return texture;
  }

  function drawShell(scene, room, palette) {
    const points = room.polygon;
    const twiceArea = points.reduce((sum, p, i) => { const q = points[(i + 1) % points.length]; return sum + p.x * q.y - q.x * p.y; }, 0);
    const ring = twiceArea > 0 ? points : [...points].reverse();
    const floor = new T.Mesh(new T.ShapeGeometry(new T.Shape(ring.map((p) => new T.Vector2(p.x, p.y)))), new T.MeshStandardMaterial({ map: planks(palette.floor), roughness: 0.7, side: T.DoubleSide }));
    floor.rotation.x = Math.PI / 2;
    floor.receiveShadow = true;
    scene.add(floor);
    // Panels face the room only, so the walls between the viewer and the room vanish.
    const wall = new T.MeshStandardMaterial({ color: palette.wall, roughness: 0.95, side: T.FrontSide });
    const board = new T.MeshStandardMaterial({ color: "#fbfaf7", roughness: 0.7, side: T.FrontSide });
    ring.forEach((a, i) => {
      const b = ring[(i + 1) % ring.length], size = Math.hypot(b.x - a.x, b.y - a.y);
      const panel = wallPanel(a, b, 0, WALL_HEIGHT, wall);
      panel.receiveShadow = true;
      scene.add(panel, wallPanel(a, b, 0, 9, board, 1.2, { x: -(b.y - a.y) / size, y: (b.x - a.x) / size }));
    });
    for (const { kind, start, end } of room.openings) {
      const length = Math.hypot(end.x - start.x, end.y - start.y);
      // The opening must run the same way round as its wall to face inwards.
      const side = ring.findIndex((a, i) => {
        const b = ring[(i + 1) % ring.length], size = Math.hypot(b.x - a.x, b.y - a.y);
        const off = (p) => Math.abs((b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)) / size;
        return off(start) < 2 && off(end) < 2;
      });
      const a = ring[Math.max(side, 0)], b = ring[(Math.max(side, 0) + 1) % ring.length];
      const forward = (b.x - a.x) * (end.x - start.x) + (b.y - a.y) * (end.y - start.y) > 0;
      const [from, to] = forward ? [start, end] : [end, start];
      const normal = { x: -(to.y - from.y) / length, y: (to.x - from.x) / length };
      const inset = (cm) => ({ from: { x: from.x + (to.x - from.x) * cm / length, y: from.y + (to.y - from.y) * cm / length }, to: { x: to.x - (to.x - from.x) * cm / length, y: to.y - (to.y - from.y) * cm / length } });
      const frame = new T.MeshStandardMaterial({ color: "#fbfaf7", roughness: 0.6 }), inner = inset(6);
      if (kind === "door") scene.add(wallPanel(from, to, 0, 210, frame, 2, normal), wallPanel(inner.from, inner.to, 0, 204, new T.MeshStandardMaterial({ color: palette.wood, roughness: 0.6 }), 3, normal));
      else scene.add(wallPanel(from, to, 88, 215, frame, 2, normal), wallPanel(inner.from, inner.to, 94, 209, new T.MeshStandardMaterial({ color: "#cfe3ee", emissive: "#dcecf5", emissiveIntensity: 0.75, roughness: 0.2 }), 3, normal));
    }
  }

  function numberTag(text) {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 96;
    const pen = canvas.getContext("2d");
    pen.fillStyle = css("--accent"); pen.beginPath(); pen.arc(48, 48, 44, 0, 7); pen.fill();
    pen.fillStyle = css("--accent-ink"); pen.font = "bold 52px system-ui"; pen.textAlign = "center"; pen.textBaseline = "middle";
    pen.fillText(text, 48, 51);
    const tag = new T.Sprite(new T.SpriteMaterial({ map: new T.CanvasTexture(canvas), depthTest: false }));
    tag.scale.set(26, 26, 1);
    return tag;
  }

  // The photo's middle is nearly always the product, so its median colour stands for it.
  const photoColors = new Map();
  function photoColor(url, category) {
    // A television usually fills the middle of a TV stand's photo.
    const top = category === "tv_stand" ? 0.6 : 0.38;
    if (!url) return Promise.resolve(null);
    if (!photoColors.has(url)) photoColors.set(url, new Promise((done) => {
      const image = new Image();
      image.crossOrigin = "anonymous";
      image.referrerPolicy = "no-referrer";
      image.onerror = () => done(null);
      image.onload = () => {
        try {
          const canvas = document.createElement("canvas"), side = 48;
          canvas.width = canvas.height = side;
          const pen = canvas.getContext("2d", { willReadFrequently: true });
          pen.drawImage(image, image.width * 0.3, image.height * top, image.width * 0.4, image.height * 0.25, 0, 0, side, side);
          const data = pen.getImageData(0, 0, side, side).data, channels = [[], [], []];
          for (let i = 0; i < data.length; i += 4) {
            // Pure white is the studio backdrop, not the product.
            if (Math.min(data[i], data[i + 1], data[i + 2]) < 244) for (let c = 0; c < 3; c++) channels[c].push(data[i + c]);
          }
          if (channels[0].length < side * side * 0.12) { done(null); return; }
          const [r, g, b] = channels.map((values) => values.sort((x, y) => x - y)[values.length >> 1]);
          done(`rgb(${r},${g},${b})`);
        } catch { done(null); }
      };
      image.src = url;
    }));
    return photoColors.get(url);
  }

  async function sizedModel(item, bytes) {
    const { scene } = await new T.GLTFLoader().parseAsync(bytes, "");
    const turned = new T.Group(), fitted = new T.Group();
    turned.add(scene);
    turned.rotation.y = (item.product.model_turn || 0) * Math.PI / 2;
    turned.updateMatrixWorld(true);
    const box = new T.Box3().setFromObject(turned), size = box.getSize(new T.Vector3()), centre = box.getCenter(new T.Vector3());
    if (![size.x, size.y, size.z].every((value) => value > 0 && Number.isFinite(value))) throw new Error("empty model");
    turned.position.set(-centre.x, -box.min.y, -centre.z);
    fitted.add(turned);
    fitted.scale.set(item.width_cm / size.x, item.height_cm / size.y, item.depth_cm / size.z);
    return fitted;
  }

  // items: {number, center, rotation_degrees, width_cm, depth_cm, height_cm, product}
  const DEFAULT_PALETTE = { wall: "#efe7da", floor: "#c9a57b", textile: "#d9c8ae", wood: "#a9774a", metal: "#3a3632" };

  function show(host, { room = null, items, loadModel, label, palette = DEFAULT_PALETTE }) {
    const renderer = new T.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.domElement.setAttribute("role", "img");
    renderer.domElement.setAttribute("aria-label", label);
    host.replaceChildren(renderer.domElement);
    const scene = new T.Scene(), camera = new T.PerspectiveCamera(42, 1, 5, 20000);
    const sun = new T.DirectionalLight("#fff3e0", 1.7);
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = T.PCFSoftShadowMap;
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    sun.shadow.bias = -0.0004;
    sun.shadow.normalBias = 1.5;
    sun.shadow.radius = 5;
    scene.add(new T.HemisphereLight("#fffdf8", "#e6dccd", 2.9), sun, sun.target);
    if (room) drawShell(scene, room, palette);

    let closed = false;
    const tags = [], loading = [];
    const render = () => { if (!closed) renderer.render(scene, camera); };
    for (const item of items) {
      const place = new T.Group();
      place.position.set(item.center.x, 0, item.center.y);
      place.rotation.y = -item.rotation_degrees * Math.PI / 180;
      let shape = window.StudioFurniture.build(item, palette, null);
      const replace = (next) => { place.remove(shape); shape = next; place.add(shape); render(); };
      place.add(shape);
      if (item.number) { const tag = numberTag(String(item.number)); tag.position.y = item.height_cm + 22; tags.push(tag); place.add(tag); }
      scene.add(place);
      if (!item.product?.model_source) loading.push(photoColor(item.product?.image_url, item.category).then((color) => { if (color && !closed) replace(window.StudioFurniture.build(item, palette, color)); }));
      else {
        loading.push(loadModel(item.product).then((bytes) => sizedModel(item, bytes)).then((model) => {
          if (closed) return;
          model.traverse((part) => { part.castShadow = part.receiveShadow = true; });
          replace(model);
        }).catch(() => { /* the simple shape stays */ }));
      }
    }

    const extent = new T.Box3();
    const points = room ? room.polygon : items.flatMap((i) => [{ x: i.center.x - i.width_cm / 2, y: i.center.y - i.depth_cm / 2 }, { x: i.center.x + i.width_cm / 2, y: i.center.y + i.depth_cm / 2 }]);
    points.forEach((p) => extent.expandByPoint(new T.Vector3(p.x, 0, p.y)));
    extent.max.y = Math.max(...items.map((i) => i.height_cm), room ? 120 : 10);
    const middle = extent.getCenter(new T.Vector3()), reach = extent.getSize(new T.Vector3()).length();
    const controls = new T.OrbitControls(camera, renderer.domElement);
    controls.target.copy(middle);
    controls.maxPolarAngle = Math.PI / 2 - 0.03;
    controls.minDistance = reach * 0.25;
    controls.maxDistance = reach * 3;
    controls.addEventListener("change", render);
    let direction = new T.Vector3(0.6, 0.45, 1);
    if (room) {
      // Look from the corner whose nearby pieces are lowest, so a wardrobe does not hide the room.
      const corners = [[0.6, 0.9], [-0.6, 0.9], [0.6, -0.9], [-0.6, -0.9]];
      const hidden = ([x, z]) => items.reduce((sum, i) => sum + Math.max(0, (i.center.x - middle.x) * x + (i.center.y - middle.z) * z) * i.height_cm * i.height_cm, 0);
      const [x, z] = corners.reduce((best, corner) => (hidden(corner) < hidden(best) * 0.98 ? corner : best));
      direction = new T.Vector3(x, 0.72, z);
    }
    sun.position.copy(middle).addScaledVector(new T.Vector3(0.45, 1.1, 0.6), reach);
    sun.target.position.copy(middle);
    Object.assign(sun.shadow.camera, { left: -reach, right: reach, top: reach, bottom: -reach, near: 1, far: reach * 3 });

    let framed = false;
    const fit = () => {
      const width = host.clientWidth, height = Math.round(width * 0.75);
      if (!width || closed) return;
      renderer.setSize(width, height);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      if (!framed) { camera.position.copy(middle).addScaledVector(direction.normalize(), reach * (room ? 1.12 : 1.6)); framed = true; controls.update(); }
      render();
    };
    const watcher = new ResizeObserver(fit);
    watcher.observe(host);
    // An eye-level picture from the corner that shows the most furniture.
    async function photograph(width = 832, height = 624) {
      await Promise.all(loading);
      const lens = new T.PerspectiveCamera(62, width / height, 5, 20000);
      const centre = new T.Vector3(middle.x, 70, middle.z);
      const spots = room.polygon.map((p) => {
        const away = new T.Vector3(p.x - middle.x, 0, p.y - middle.z), far = away.length();
        const at = centre.clone().addScaledVector(away.normalize(), far + 15).setY(165);
        lens.position.copy(at); lens.lookAt(centre); lens.updateMatrixWorld(true);
        let score = 0;
        for (const item of items) {
          const seen = new T.Vector3(item.center.x, item.height_cm / 2, item.center.y).project(lens);
          const turn = -item.rotation_degrees * Math.PI / 180, front = new T.Vector3(Math.sin(turn), 0, Math.cos(turn));
          const toward = at.clone().setY(0).sub(new T.Vector3(item.center.x, 0, item.center.y)).normalize();
          if (Math.abs(seen.x) < 0.9 && Math.abs(seen.y) < 1) score += Math.sqrt(item.width_cm * item.height_cm) * (1.2 + front.dot(toward));
        }
        for (const { kind, start, end } of room.openings) {
          const seen = new T.Vector3((start.x + end.x) / 2, 150, (start.y + end.y) / 2).project(lens);
          if (kind === "window" && Math.abs(seen.x) < 0.85 && seen.z < 1) score += 70;
        }
        return { at, score };
      });
      lens.position.copy(spots.reduce((best, spot) => (spot.score > best.score ? spot : best)).at);
      lens.lookAt(centre);
      const before = renderer.getSize(new T.Vector2()), ratio = renderer.getPixelRatio();
      tags.forEach((tag) => { tag.visible = false; });
      renderer.setPixelRatio(1); renderer.setSize(width, height, false); renderer.setClearColor("#f3efe8", 1);
      renderer.render(scene, lens);
      const blob = await new Promise((done) => renderer.domElement.toBlob(done, "image/png"));
      tags.forEach((tag) => { tag.visible = true; });
      renderer.setClearColor("#000", 0); renderer.setPixelRatio(ratio); renderer.setSize(before.x, before.y);
      render();
      return blob;
    }
    const close = () => { closed = true; watcher.disconnect(); controls.dispose(); renderer.dispose(); renderer.forceContextLoss(); };
    close.photograph = photograph;
    return close;
  }
  return { show };
})();
