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

  // Tall pieces between the viewer and the room turn see-through, so nothing is hidden.
  function fade(part, on) {
    part.traverse((node) => { if (node.material && !node.isSprite) { node.castShadow = !on; node.material.transparent = on; node.material.opacity = on ? 0.22 : 1; node.material.depthWrite = !on; } });
  }

  function planks(color) {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 512;
    const pen = canvas.getContext("2d"), base = new T.Color(color).lerp(new T.Color("#b9ab9a"), 0.3);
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

  // Returns what hangs on the walls, to hide it together with a wall seen from behind.
  function drawShell(scene, room, palette) {
    const hung = [];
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
      if (kind === "window") {
        const group = new T.Group();
        curtains(group, from, to, normal, palette.textile);
        scene.add(group);
        hung.push({ part: group, at: from, normal });
      }
    }
    return hung;
  }

  // Curtains finish the window; they are drawn only and are never on the shopping list.
  function curtains(group, from, to, normal, color) {
    const width = Math.hypot(to.x - from.x, to.y - from.y), ux = (to.x - from.x) / width, uy = (to.y - from.y) / width;
    const cloth = new T.MeshStandardMaterial({ color: new T.Color(color).lerp(new T.Color("#ffffff"), 0.35), roughness: 1, side: T.DoubleSide });
    const panel = Math.max(26, Math.min(55, width * 0.24)), low = 6, high = 238;
    for (const [start, way] of [[-12, 1], [width + 12, -1]]) {
      const shape = new T.PlaneGeometry(panel, high - low, 40, 1), spots = shape.attributes.position;
      for (let i = 0; i < spots.count; i++) spots.setZ(i, Math.sin((spots.getX(i) / panel) * Math.PI * 11) * 2.4);
      shape.computeVertexNormals();
      const mesh = new T.Mesh(shape, cloth), along = start + way * panel / 2;
      mesh.position.set(from.x + ux * along + normal.x * 8, (high + low) / 2, from.y + uy * along + normal.y * 8);
      mesh.rotation.y = Math.atan2(normal.x, normal.y); mesh.castShadow = mesh.receiveShadow = true; group.add(mesh);
    }
    const rod = new T.Mesh(new T.CylinderGeometry(1.3, 1.3, width + 40, 12), new T.MeshStandardMaterial({ color: "#4a443d", metalness: 0.6, roughness: 0.4 }));
    rod.position.set((from.x + to.x) / 2 + normal.x * 8, high + 1, (from.y + to.y) / 2 + normal.y * 8);
    rod.rotation.set(0, Math.atan2(-uy, ux), Math.PI / 2, "YXZ"); group.add(rod);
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

  let reader = null;
  function modelReader() {
    if (!reader) {
      // Many shops compress their models; the decoder is served by this app.
      const draco = new T.DRACOLoader().setDecoderPath("./").setDecoderConfig({ type: "js" });
      reader = new T.GLTFLoader().setDRACOLoader(draco);
    }
    return reader;
  }

  async function sizedModel(item, bytes) {
    const { scene } = await modelReader().parseAsync(bytes, "");
    const turned = new T.Group(), fitted = new T.Group();
    turned.add(scene);
    // Pictures are often modelled lying on their back.
    const flat = new T.Box3().setFromObject(scene).getSize(new T.Vector3());
    if (item.category === "wall_art" && flat.y < flat.z / 5) scene.rotation.x += Math.PI / 2;
    turned.rotation.y = (item.product.model_turn || 0) * Math.PI / 2;
    turned.updateMatrixWorld(true);
    const box = new T.Box3().setFromObject(turned), size = box.getSize(new T.Vector3()), centre = box.getCenter(new T.Vector3());
    if (![size.x, size.y, size.z].every((value) => value > 0 && Number.isFinite(value))) throw new Error("empty model");
    turned.position.set(-centre.x, -box.min.y, -centre.z);
    fitted.add(turned);
    fitted.scale.set(item.width_cm / size.x, item.height_cm / size.y, item.depth_cm / size.z);
    return fitted;
  }

  // Height of the slats in the middle of a bed frame, or null if a mattress already lies there.
  function slats(model, item) {
    model.updateMatrixWorld(true);
    const ray = new T.Raycaster(), down = new T.Vector3(0, -1, 0), found = [];
    for (let step = -6; step <= 6; step++) {
      ray.set(new T.Vector3(item.width_cm * 0.2, 500, item.depth_cm * 0.04 * step), down);
      const [hit] = ray.intersectObject(model, true);
      if (hit) found.push(hit.point.y);
    }
    const top = found.length ? Math.max(...found) : 0;
    return top > 42 ? null : Math.max(top, 18);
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
    const sun = new T.DirectionalLight("#fff3e0", 1.05);
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = T.PCFSoftShadowMap;
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    sun.shadow.bias = -0.0004;
    sun.shadow.normalBias = 1.5;
    sun.shadow.radius = 5;
    const studio = new T.PMREMGenerator(renderer);
    scene.environment = studio.fromScene(new T.RoomEnvironment(), 0.04).texture;
    scene.environmentIntensity = 0.3;
    studio.dispose();
    scene.add(new T.HemisphereLight("#fffdf8", "#efe6d8", 0.9), sun, sun.target);
    const hung = room ? drawShell(scene, room, palette) : [];
    const facing = (item) => { const turn = -item.rotation_degrees * Math.PI / 180; return { x: Math.sin(turn), y: Math.cos(turn) }; };

    let closed = false;
    const tags = [], loading = [], tall = [], places = [];
    const seeThrough = (eye) => tall.forEach(({ place, item }) => {
      const ex = eye ? eye.x - middle.x : 0, ez = eye ? eye.z - middle.z : 0, far = Math.hypot(ex, ez) || 1;
      fade(place, ((item.center.x - middle.x) * ex + (item.center.y - middle.z) * ez) / far > reach * 0.12);
    });
    const hideHung = (eye) => hung.forEach(({ part, at, normal }) => { part.visible = (eye.x - at.x) * normal.x + (eye.z - at.y) * normal.y > 0; });
    const render = () => { if (!closed) { if (room) { seeThrough(camera.position); hideHung(camera.position); } renderer.render(scene, camera); } };
    for (const item of items) {
      const place = new T.Group();
      place.position.set(item.center.x, item.elevation_cm || 0, item.center.y);
      place.rotation.y = -item.rotation_degrees * Math.PI / 180;
      let shape = window.StudioFurniture.build(item, palette);
      const replace = (next) => { place.remove(shape); shape = next; place.add(shape); render(); };
      place.add(shape);
      place.userData.item = item;
      if (item.number) { const tag = numberTag(String(item.number)); tag.position.y = item.height_cm + (item.layer === "wall" ? 8 : 22); if (item.layer === "floor") tag.position.set(item.width_cm / 2 - 14, 12, item.depth_cm / 2 - 14); tags.push(tag); place.add(tag); }
      if (item.category === "tv_stand" && room) {
        const extra = window.StudioFurniture.television(item, palette);
        extra.userData.item = null;
        place.add(extra);
      }
      scene.add(place);
      places.push({ place, item });
      if (item.layer === "solid" && item.height_cm > 135 && item.width_cm > 55) tall.push({ place, item });
      if (item.layer === "wall") hung.push({ part: place, at: item.center, normal: facing(item) });
      if (item.product?.model_source) {
        loading.push(loadModel(item.product).then((bytes) => sizedModel(item, bytes)).then((model) => {
          if (closed) return;
          model.traverse((part) => { part.castShadow = part.receiveShadow = true; });
          if (item.category === "bed" && room) {
            const base = slats(model, item);
            if (base !== null) {
              const extra = window.StudioFurniture.mattress(item, base, palette);
              extra.userData.item = null;
              place.add(extra);
            }
          }
          replace(model);
        }).catch(() => { /* the simple shape stays */ }));
      }
    }

    const extent = new T.Box3();
    const points = room ? room.polygon : items.flatMap((i) => [{ x: i.center.x - i.width_cm / 2, y: i.center.y - i.depth_cm / 2 }, { x: i.center.x + i.width_cm / 2, y: i.center.y + i.depth_cm / 2 }]);
    points.forEach((p) => extent.expandByPoint(new T.Vector3(p.x, 0, p.y)));
    extent.max.y = Math.max(...items.filter((i) => i.layer !== "wall").map((i) => i.height_cm), room ? 120 : 10);
    const middle = extent.getCenter(new T.Vector3()), reach = extent.getSize(new T.Vector3()).length();
    const controls = new T.OrbitControls(camera, renderer.domElement);
    controls.target.copy(middle);
    controls.maxPolarAngle = Math.PI / 2 - 0.03;
    controls.minDistance = reach * 0.25;
    controls.maxDistance = reach * 3;
    controls.addEventListener("change", render);
    let direction = new T.Vector3(0.6, 0.45, 1);
    if (room) {
      // Look from the corner that sees most fronts; the backs of sofas and beds say little.
      const corners = [[0.6, 0.9], [-0.6, 0.9], [0.6, -0.9], [-0.6, -0.9]];
      const fronts = ([x, z]) => items.reduce((sum, i) => { const f = facing(i); return i.layer === "floor" ? sum : sum + (f.x * x + f.y * z) * Math.min(i.width_cm, 220) * Math.min(i.height_cm, 120); }, 0);
      const [x, z] = corners.reduce((best, corner) => (fronts(corner) > fronts(best) * 1.02 + 1 ? corner : best));
      direction = new T.Vector3(x, 0.72, z);
    }
    sun.position.copy(middle).addScaledVector(new T.Vector3(0.45, 1.1, 0.6), reach);
    sun.target.position.copy(middle);
    Object.assign(sun.shadow.camera, { left: -reach, right: reach, top: reach, bottom: -reach, near: 1, far: reach * 3 });

    // Move back and slide until the whole floor and everything on it is in the picture.
    function frame() {
      const ways = direction.normalize(), corners = points.flatMap((p) => [new T.Vector3(p.x, 0, p.y), new T.Vector3(p.x, room ? 150 : extent.max.y, p.y)]);
      let far = reach * 0.8;
      const target = middle.clone();
      for (let step = 0; step < 14; step++) {
        camera.position.copy(target).addScaledVector(ways, far); camera.lookAt(target); camera.updateMatrixWorld(true);
        const seen = corners.map((corner) => corner.clone().project(camera)), xs = seen.map((p) => p.x), ys = seen.map((p) => p.y);
        const left = Math.min(...xs), right = Math.max(...xs), low = Math.min(...ys), high = Math.max(...ys);
        const half = far * Math.tan(camera.fov * Math.PI / 360);
        target.addScaledVector(new T.Vector3().setFromMatrixColumn(camera.matrixWorld, 0), (left + right) / 2 * half * camera.aspect);
        target.addScaledVector(new T.Vector3().setFromMatrixColumn(camera.matrixWorld, 1), (low + high) / 2 * half);
        far *= 0.5 + 0.5 * Math.max(right - left, high - low) / 1.86;
      }
      camera.position.copy(target).addScaledVector(ways, far);
      controls.target.copy(target);
    }

    let framed = false;
    const fit = () => {
      const width = host.clientWidth, height = Math.round(width * 0.75);
      if (!width || closed) return;
      renderer.setSize(width, height);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      if (!framed) { frame(); framed = true; controls.update(); }
      render();
    };
    const watcher = new ResizeObserver(fit);
    watcher.observe(host);
    // An eye-level camera in the corner that shows the most furniture.
    function viewpoint(width, height, inside = -15) {
      const lens = new T.PerspectiveCamera(62, width / height, 5, 20000);
      const centre = new T.Vector3(middle.x, 70, middle.z);
      const spots = room.polygon.map((p) => {
        const away = new T.Vector3(p.x - middle.x, 0, p.y - middle.z), far = away.length();
        const at = centre.clone().addScaledVector(away.normalize(), far - inside).setY(165);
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
      return lens;
    }
    // A plant or lamp right in front of the lens would hide the room behind it.
    const inTheWay = (lens) => places.filter(({ item }) => item.layer === "solid" && item.width_cm < 100 && Math.hypot(item.center.x - lens.position.x, item.center.y - lens.position.z) < 170);
    // The photograph: light followed through the same models the view shows.
    async function photoreal(options = {}) {
      await Promise.all(loading);
      const width = options.width || 1280, height = options.height || 960;
      const lens = viewpoint(width, height, 30), near = inTheWay(lens);
      tags.forEach((tag) => { tag.visible = false; });
      seeThrough(null);
      // Everything on the walls belongs in the picture, seen from inside the room.
      hung.forEach(({ part }) => { part.visible = true; });
      near.forEach(({ place }) => { place.visible = false; });
      try {
        return await window.StudioPhoto.render({ ...options, source: scene, room, camera: lens, width, height });
      } finally {
        tags.forEach((tag) => { tag.visible = true; });
        near.forEach(({ place }) => { place.visible = true; });
        render();
      }
    }
    // The plain 3D view from the same corner, as input for the optional AI drawing.
    async function photograph(width = 832, height = 624) {
      await Promise.all(loading);
      const lens = viewpoint(width, height), near = inTheWay(lens);
      near.forEach(({ place }) => { place.visible = false; });
      const before = renderer.getSize(new T.Vector2()), ratio = renderer.getPixelRatio();
      tags.forEach((tag) => { tag.visible = false; });
      seeThrough(null); hideHung(lens.position);
      renderer.setPixelRatio(1); renderer.setSize(width, height, false); renderer.setClearColor("#f3efe8", 1);
      renderer.render(scene, lens);
      const blob = await new Promise((done) => renderer.domElement.toBlob(done, "image/png"));
      tags.forEach((tag) => { tag.visible = true; });
      near.forEach(({ place }) => { place.visible = true; });
      renderer.setClearColor("#000", 0); renderer.setPixelRatio(ratio); renderer.setSize(before.x, before.y);
      render();
      return blob;
    }
    const close = () => { closed = true; watcher.disconnect(); controls.dispose(); renderer.dispose(); renderer.forceContextLoss(); };
    close.photograph = photograph;
    close.photoreal = photoreal;
    return close;
  }
  return { show };
})();
