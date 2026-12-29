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

  function drawShell(scene, room) {
    const points = room.polygon;
    const twiceArea = points.reduce((sum, p, i) => { const q = points[(i + 1) % points.length]; return sum + p.x * q.y - q.x * p.y; }, 0);
    const ring = twiceArea > 0 ? points : [...points].reverse();
    const floor = new T.Mesh(new T.ShapeGeometry(new T.Shape(ring.map((p) => new T.Vector2(p.x, p.y)))), paint("--floor", { side: T.DoubleSide }));
    floor.rotation.x = Math.PI / 2;
    scene.add(floor);
    // Panels face the room only, so the walls between the viewer and the room vanish.
    const wall = paint("--bg", { side: T.FrontSide });
    ring.forEach((a, i) => scene.add(wallPanel(a, ring[(i + 1) % ring.length], 0, WALL_HEIGHT, wall)));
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
      scene.add(kind === "door" ? wallPanel(from, to, 0, 205, paint("--open"), 2, normal) : wallPanel(from, to, 90, 210, paint("--glass"), 2, normal));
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

  function sizedBox(item) {
    const shape = new T.BoxGeometry(item.width_cm, item.height_cm, item.depth_cm);
    const box = new T.Mesh(shape, paint(item.product ? "--real" : "--open"));
    box.add(new T.LineSegments(new T.EdgesGeometry(shape), new T.LineBasicMaterial({ color: css("--wall") })));
    box.position.y = item.height_cm / 2;
    return box;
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
  function show(host, { room = null, items, loadModel, label }) {
    const renderer = new T.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.domElement.setAttribute("role", "img");
    renderer.domElement.setAttribute("aria-label", label);
    host.replaceChildren(renderer.domElement);
    const scene = new T.Scene(), camera = new T.PerspectiveCamera(42, 1, 5, 20000);
    const sun = new T.DirectionalLight("#fff", 1.6);
    scene.add(new T.HemisphereLight("#fff", "#b9b4a8", 2.2), sun);
    if (room) drawShell(scene, room);

    let closed = false;
    const render = () => { if (!closed) renderer.render(scene, camera); };
    for (const item of items) {
      const place = new T.Group();
      place.position.set(item.center.x, 0, item.center.y);
      place.rotation.y = -item.rotation_degrees * Math.PI / 180;
      const box = sizedBox(item);
      place.add(box);
      if (item.number) { const tag = numberTag(String(item.number)); tag.position.y = item.height_cm + 22; place.add(tag); }
      scene.add(place);
      if (item.product?.model_source) {
        loadModel(item.product).then((bytes) => sizedModel(item, bytes)).then((model) => {
          if (closed) return;
          place.remove(box); place.add(model); render();
        }).catch(() => { /* the sized box stays */ });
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
    const direction = room ? new T.Vector3(0.55, 0.85, 0.9) : new T.Vector3(0.6, 0.45, 1);
    sun.position.copy(middle).addScaledVector(new T.Vector3(0.4, 1, 0.7), reach);

    let framed = false;
    const fit = () => {
      const width = host.clientWidth, height = Math.round(width * 0.75);
      if (!width || closed) return;
      renderer.setSize(width, height);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      if (!framed) { camera.position.copy(middle).addScaledVector(direction.normalize(), reach * (room ? 1.25 : 1.6)); framed = true; controls.update(); }
      render();
    };
    const watcher = new ResizeObserver(fit);
    watcher.observe(host);
    return () => { closed = true; watcher.disconnect(); controls.dispose(); renderer.dispose(); renderer.forceContextLoss(); };
  }
  return { show };
})();
