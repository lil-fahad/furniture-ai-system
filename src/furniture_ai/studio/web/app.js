"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const API = "/api/v2/studio";
  const WALLS = { bottom: "السفلي", top: "العلوي", right: "الأيمن", left: "الأيسر" };
  const state = {
    mode: "manual", manual: [], plan: null, planUrl: null, products: [], options: null,
    result: null, view: {}, choices: {}, layouts: {}, style: "modern_warm", searched: new Set(), inquiries: null, photos: {}, key: sessionStorage.getItem("service-key") || "",
  };
  let counter = 0;

  // Everything is built with textContent, so listing titles can never become markup.
  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(props)) {
      if (value === null || value === undefined || value === false) continue;
      if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
      else if (name === "class") node.className = value;
      else if (name === "value") node.value = value;
      else node.setAttribute(name, value === true ? "" : value);
    }
    node.append(...children.filter((child) => child !== null && child !== undefined));
    return node;
  }
  function svg(tag, attrs = {}, text) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  let timer;
  function say(text, ok = false) {
    clearTimeout(timer);
    $("message").textContent = text;
    $("message").className = ok ? "ok" : "";
    $("message").hidden = !text;
    if (ok) timer = setTimeout(() => say(""), 5000);
  }

  const ERRORS = [
    [/authorization has ended|Alibaba is not connected/, "انتهى تفويض حساب Alibaba. افتح «ربط حساب Alibaba» واربطه من جديد."],
    [/buyer API permission/, "لم تمنح Alibaba تطبيقك صلاحية واجهة المشتري بعد. اطلبها من لوحة التطبيقات لديهم."],
    [/app key or secret/, "رفضت Alibaba مفتاح التطبيق أو رمزه السري. راجع ALIBABA_APP_KEY وALIBABA_APP_SECRET على الخادم."],
    [/authorization code|access token/, "الرابط لا يحتوي رمز تفويض صالحاً. ابدأ الربط من جديد والصق الرابط خلال دقائق."],
    [/local model/, "نموذج الذكاء المحلي لا يستجيب. تأكد أنه يعمل على الخادم ثم حاول مرة أخرى."],
    [/larger than 40 MB/, "ملف المجسم أكبر من 40 ميجابايت."],
    [/refer to other files/, "ملف المجسم ناقص لأنه يعتمد على ملفات أخرى. اطلب من المورد ملف GLB واحداً مكتملاً."],
    [/3D file/, "ملف المجسم غير صالح. المطلوب ملف بصيغة GLB."],
    [/3D is not installed/, "تحويل الصور إلى مجسمات غير مثبت على هذا الخادم."],
    [/listing photo/, "تعذر استخدام صورة المنتج. احفظ الصورة عندك ثم ارفعها."],
    [/not plausible/, "المقاس لا يناسب هذا النوع. تأكد أنه بالسنتيمتر وأن العرض والعمق غير معكوسين."],
    [/must open one Alibaba|alibaba\.com link/, "الرابط يجب أن يكون لصفحة منتج واحد في alibaba.com."],
    [/past the end of its wall/, "أحد الأبواب أو النوافذ يتجاوز طول جداره. راجع بُعده وعرضه."],
    [/missing corner/, "الركن الناقص يجب أن يكون أصغر من الغرفة."],
    [/impossible room size/, "القياس المدخل يعطي غرفاً بحجم غير معقول. راجع الطول الحقيقي."],
    [/key was rejected/, "رفضت خدمة SearchApi المفتاح. راجع SEARCHAPI_API_KEY على الخادم."],
    [/limit was reached/, "انتهى رصيد خدمة البحث أو بلغ حده. حاول لاحقاً أو أضف المنتج برابطه."],
    [/no longer has this product/, "لم يعد هذا المنتج متوفراً لدى المتجر."],
    [/No mailbox/, "لم يُضبط بريد المراسلة على الخادم بعد."],
    [/message cannot be sent/, "لا يمكن إرسال هذه الرسالة الآن. ربما أُرسلت من قبل أو اكتمل حد اليوم."],
    [/room picture/i, "تعذر رسم صورة الغرفة على هذا الخادم."],
    [/marketplace/i, "تعذر الوصول إلى خدمة البحث. حاول مرة أخرى أو أضف المنتج برابطه."],
    [/byte limit|pixel|dimension/i, "الصورة أكبر من الحد المسموح. صغّرها ثم أعد الرفع."],
    [/image/i, "تعذرت قراءة الصورة. استخدم PNG أو JPG."],
  ];
  function explain(status, detail) {
    const text = Array.isArray(detail) ? detail.map((item) => item.msg).join(" ") : String(detail || "");
    const known = ERRORS.find(([pattern]) => pattern.test(text));
    if (known) return known[1];
    return status === 422 ? "بعض القيم ناقصة أو غير صحيحة. راجع الأرقام المدخلة." : `تعذر إكمال الطلب (${status}).`;
  }

  async function api(path, { method = "GET", json, body } = {}) {
    const headers = {};
    if (state.key) headers["X-API-Key"] = state.key;
    if (json) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
    let response;
    try { response = await fetch(path, { method, headers, body }); }
    catch { throw new Error("تعذر الاتصال بالخادم. تحقق من الشبكة وحاول مرة أخرى."); }
    if (response.status === 401) { $("access").hidden = false; $("access-key").focus(); throw new Error("أدخل مفتاح الدخول الصحيح."); }
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(explain(response.status, data.detail));
    return data;
  }
  async function busy(button, work) {
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    try { say(""); await work(); } catch (error) { say(error.message); }
    finally { button.disabled = false; button.removeAttribute("aria-busy"); }
  }

  // --- saved input -------------------------------------------------------
  function save() {
    try { localStorage.setItem("studio-rooms", JSON.stringify(state.manual)); } catch { /* private mode */ }
  }
  function restore() {
    try {
      const rooms = JSON.parse(localStorage.getItem("studio-rooms"));
      if (Array.isArray(rooms) && rooms.every((room) => room.id && Array.isArray(room.openings))) state.manual = rooms;
    } catch { /* start fresh */ }
    state.manual.forEach((room) => { counter = Math.max(counter, Number(room.id.replace(/\D/g, "")) || 0); });
  }

  // --- shared inputs -----------------------------------------------------
  const cm = (metres) => Math.round(Number(metres) * 1000) / 10;
  function field(label, value, onchange, props = {}) {
    return el("label", {}, label, el("input", {
      type: "number", inputmode: "decimal", step: "0.01", min: "0", value,
      oninput: (event) => { onchange(event.target.value); save(); }, ...props,
    }));
  }
  function choice(label, value, entries, onchange) {
    return el("label", {}, label, el("select", {
      onchange: (event) => { onchange(event.target.value); save(); },
    }, ...entries.map(([id, text]) => el("option", { value: id, ...(id === value ? { selected: true } : {}) }, text))));
  }
  const roomTypes = () => state.options.room_types.map((type) => [type.id, type.label]);
  function openingsEditor(room, redraw) {
    const rows = room.openings.map((opening, index) => el("div", { class: "opening" },
      choice("النوع", opening.kind, [["door", "باب"], ["window", "نافذة"]], (value) => { opening.kind = value; }),
      choice("الجدار", opening.wall, Object.entries(WALLS), (value) => { opening.wall = value; redraw(); }),
      field(opening.wall === "top" || opening.wall === "bottom" ? "بُعده عن اليسار (م)" : "بُعده عن الأعلى (م)", opening.offset, (value) => { opening.offset = value; }),
      field("عرضه (م)", opening.width, (value) => { opening.width = value; }, { min: "0.4" }),
      el("button", { type: "button", onclick: () => { room.openings.splice(index, 1); save(); redraw(); } }, "حذف")));
    const add = (kind, wall, width) => () => { room.openings.push({ kind, wall, offset: "0.3", width }); save(); redraw(); };
    return el("div", {}, ...rows,
      el("button", { type: "button", class: "quiet", onclick: add("door", "bottom", "0.9") }, "إضافة باب"),
      el("button", { type: "button", class: "quiet", onclick: add("window", "top", "1.2") }, "إضافة نافذة"));
  }
  const openingsOut = (room) => room.openings.map((opening) => ({
    kind: opening.kind, wall: opening.wall, offset_cm: cm(opening.offset), width_cm: cm(opening.width),
  }));

  // --- measured rooms ----------------------------------------------------
  function addManual(type = "living_room", width = "5", length = "4") {
    state.manual.push({
      id: `m${++counter}`, name: "", type, width, length, cut: null,
      openings: [{ kind: "door", wall: "bottom", offset: "0.3", width: "0.9" }],
    });
    save();
  }
  function drawManual() {
    $("manual-rooms").replaceChildren(...state.manual.map((room, index) => {
      const cut = room.cut;
      return el("div", { class: "room" },
        el("div", { class: "head" }, el("h3", {}, `غرفة ${index + 1}`),
          state.manual.length > 1 && el("button", { type: "button", class: "quiet", onclick: () => { state.manual.splice(index, 1); save(); drawManual(); } }, "حذف الغرفة") || null),
        el("div", { class: "row" },
          choice("النوع", room.type, roomTypes(), (value) => { room.type = value; }),
          field("العرض (متر)", room.width, (value) => { room.width = value; }, { min: "0.8" }),
          field("الطول (متر)", room.length, (value) => { room.length = value; }, { min: "0.8" }),
          choice("الشكل", cut ? cut.corner : "", [["", "مستطيل"], ["top_right", "ناقصة أعلى اليمين"], ["top_left", "ناقصة أعلى اليسار"], ["bottom_right", "ناقصة أسفل اليمين"], ["bottom_left", "ناقصة أسفل اليسار"]],
            (value) => { room.cut = value ? { corner: value, width: cut ? cut.width : "1.5", length: cut ? cut.length : "1.5" } : null; drawManual(); })),
        cut && el("div", { class: "row" },
          field("عرض الجزء الناقص (م)", cut.width, (value) => { cut.width = value; }),
          field("طول الجزء الناقص (م)", cut.length, (value) => { cut.length = value; })) || null,
        openingsEditor(room, drawManual));
    }));
  }

  // --- floor plan --------------------------------------------------------
  const bounds = (points) => {
    const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
    return { x: Math.min(...xs), y: Math.min(...ys), X: Math.max(...xs), Y: Math.max(...ys) };
  };
  async function readPlan(file) {
    const body = new FormData();
    body.append("image", file);
    const plan = await api(`${API}/plan`, { method: "POST", body });
    if (state.planUrl) URL.revokeObjectURL(state.planUrl);
    state.planUrl = URL.createObjectURL(file);
    const largest = Math.max(0, ...plan.rooms.map((room) => room.area));
    state.plan = {
      width: plan.source_width, height: plan.source_height,
      rooms: plan.rooms.map((room) => ({ id: room.id, polygon: room.polygon, type: room.area === largest ? "living_room" : "bedroom", openings: [],
        lines: plan.openings.filter((line) => line.id.startsWith(`${room.id}-`)).map(({ kind, start, end }) => ({ kind, start, end })) })),
    };
    $("scale-cm").value = "";
    delete $("scale-cm").dataset.typed;
    $("plan-work").hidden = false;
    drawPlan();
    if (!plan.rooms.length) say("لم أجد غرفاً مغلقة في الصورة. اضغط «رسم غرفة» وحددها بنفسك.");
  }
  // Doors are nearly always about 90 cm wide, which gives a first guess of the scale.
  function guessScale() {
    const field = $("scale-cm"), room = state.plan.rooms.find((item) => item.id === $("scale-room").value);
    const doors = state.plan.rooms.flatMap((item) => item.lines || []).filter((line) => line.kind === "door").map((line) => Math.hypot(line.end.x - line.start.x, line.end.y - line.start.y)).sort((a, b) => a - b);
    $("scale-hint").hidden = Boolean(field.dataset.typed) || !doors.length;
    if (field.dataset.typed || !doors.length || !room) return;
    const box = bounds(room.polygon), pixels = $("scale-side").value === "width" ? box.X - box.x : box.Y - box.y;
    field.value = (pixels * 0.9 / doors[doors.length >> 1]).toFixed(2);
  }
  function detectedEditor(room) {
    if (!room.lines?.length) return null;
    return el("div", { class: "detected" }, el("p", { class: "hint" }, "أبواب ونوافذ قرأها التطبيق من الصورة. راجعها:"), ...room.lines.map((line, index) => el("div", {},
      el("b", { class: "n" }, String.fromCharCode(65 + index)),
      el("select", { "aria-label": `نوع الفتحة ${index + 1}`, onchange: (event) => { line.kind = event.target.value; drawPlan(); } },
        ...[["door", "باب"], ["window", "نافذة"]].map(([id, text]) => el("option", { value: id, selected: id === line.kind }, text))),
      el("button", { type: "button", class: "quiet", onclick: () => { room.lines.splice(index, 1); drawPlan(); } }, "حذف"))));
  }
  function drawPlan() {
    const plan = state.plan, unit = Math.max(plan.width, plan.height) / 100;
    const canvas = svg("svg", { viewBox: `0 0 ${plan.width} ${plan.height}`, role: "img", "aria-label": "المخطط والغرف المكتشفة" });
    canvas.append(svg("image", { href: state.planUrl, width: plan.width, height: plan.height }));
    plan.rooms.forEach((room, index) => {
      const box = bounds(room.polygon);
      canvas.append(svg("polygon", { points: room.polygon.map((p) => `${p.x},${p.y}`).join(" "), "stroke-width": unit * 0.5 }),
        svg("text", { x: (box.x + box.X) / 2, y: (box.y + box.Y) / 2, "font-size": unit * 5, "stroke-width": unit }, index + 1));
      (room.lines || []).forEach((line, number) => {
        const x = (line.start.x + line.end.x) / 2, y = (line.start.y + line.end.y) / 2, far = Math.hypot((box.x + box.X) / 2 - x, (box.y + box.Y) / 2 - y) || 1;
        canvas.append(svg("line", { class: line.kind, x1: line.start.x, y1: line.start.y, x2: line.end.x, y2: line.end.y, "stroke-width": unit * 1.3 }),
          svg("text", { x: x + ((box.x + box.X) / 2 - x) / far * unit * 4, y: y + ((box.y + box.Y) / 2 - y) / far * unit * 4 + unit, "font-size": unit * 3, "stroke-width": unit * 0.6 }, String.fromCharCode(65 + number)));
      });
    });
    $("plan-canvas").replaceChildren(canvas);
    enableDrawing(canvas);
    const previous = $("scale-room").value;
    $("scale-room").replaceChildren(...plan.rooms.map((room, index) => el("option", { value: room.id }, `غرفة ${index + 1}`)));
    if (plan.rooms.some((room) => room.id === previous)) $("scale-room").value = previous;
    $("plan-scale").hidden = !plan.rooms.length;
    guessScale();
    $("plan-rooms").replaceChildren(...plan.rooms.map((room, index) => el("div", { class: "room" },
      el("div", { class: "head" }, el("h3", {}, `غرفة ${index + 1}`),
        el("button", { type: "button", class: "quiet", onclick: () => { plan.rooms.splice(index, 1); drawPlan(); } }, "حذف الغرفة")),
      choice("النوع", room.type, roomTypes(), (value) => { room.type = value; }),
      detectedEditor(room), openingsEditor(room, drawPlan))));
  }
  function enableDrawing(canvas) {
    let start = null, draft = null;
    const at = (event) => {
      const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(canvas.getScreenCTM().inverse());
      return { x: Math.min(Math.max(point.x, 0), state.plan.width), y: Math.min(Math.max(point.y, 0), state.plan.height) };
    };
    canvas.addEventListener("pointerdown", (event) => {
      if ($("draw-room").getAttribute("aria-pressed") !== "true") return;
      event.preventDefault();
      canvas.setPointerCapture(event.pointerId);
      start = at(event);
      draft = svg("rect", { class: "draft", x: start.x, y: start.y, width: 0, height: 0 });
      canvas.append(draft);
    });
    canvas.addEventListener("pointermove", (event) => {
      if (!start) return;
      const end = at(event);
      draft.setAttribute("x", Math.min(start.x, end.x)); draft.setAttribute("y", Math.min(start.y, end.y));
      draft.setAttribute("width", Math.abs(end.x - start.x)); draft.setAttribute("height", Math.abs(end.y - start.y));
    });
    canvas.addEventListener("pointercancel", () => { start = null; draft?.remove(); });
    canvas.addEventListener("pointerup", (event) => {
      if (!start) return;
      const box = bounds([start, at(event)]);
      start = null;
      draft.remove();
      if (box.X - box.x < state.plan.width * 0.03 || box.Y - box.y < state.plan.height * 0.03) return;
      state.plan.rooms.push({
        id: `drawn-${++counter}`, type: "bedroom", openings: [],
        polygon: [{ x: box.x, y: box.y }, { x: box.X, y: box.y }, { x: box.X, y: box.Y }, { x: box.x, y: box.Y }],
      });
      setDrawing(false);
      drawPlan();
    });
  }
  function setDrawing(on) {
    $("draw-room").setAttribute("aria-pressed", on);
    $("plan-canvas").classList.toggle("drawing", on);
  }

  // --- 3D ----------------------------------------------------------------
  let engine = null;
  const viewers = new Map();
  function loadScript(src) {
    return new Promise((done, failed) => document.head.append(el("script", { src, onload: done, onerror: () => failed(new Error("تعذر تحميل عارض المجسمات.")) })));
  }
  function loadEngine() {
    engine ??= loadScript("three.bundle.js").then(() => loadScript("furniture.js")).then(() => loadScript("photoreal.js")).then(() => loadScript("viewer.js")).catch((error) => { engine = null; throw error; });
    return engine;
  }
  const shopModels = new Map();
  function shopModel(url) {
    if (!shopModels.has(url)) shopModels.set(url, fetch(url, { credentials: "omit", referrerPolicy: "no-referrer" }).then((response) => {
      if (!response.ok) throw new Error("no model");
      return response.arrayBuffer();
    }).catch((error) => { shopModels.delete(url); throw error; }));
    // Decoding may take the buffer over, so every piece gets its own copy.
    return shopModels.get(url).then((bytes) => bytes.slice(0));
  }
  async function loadModel(product) {
    if (product.model_source === "shop") return shopModel(product.model_url);
    const response = await fetch(`${API}/products/${product.id}/model`, { headers: state.key ? { "X-API-Key": state.key } : {} });
    if (!response.ok) throw new Error("no model");
    return response.arrayBuffer();
  }
  function closeScene(key) { viewers.get(key)?.(); viewers.delete(key); }
  // Browsers without WebGL get the fallback drawing instead.
  function scene(key, options, fallback) {
    const host = el("div", { class: "scene" }, el("p", { class: "hint" }, "جار تحميل المجسم"));
    loadEngine().then(() => {
      if (!host.isConnected) return;
      closeScene(key);
      viewers.set(key, window.StudioViewer.show(host, { ...options, loadModel, palette: roomPalette() }));
    }).catch(() => host.replaceChildren(fallback()));
    return host;
  }
  // Pieces without a product take the tones the real ones were matched to.
  function roomPalette() {
    const result = state.result, style = styleOf(result?.style);
    return { ...style, wood: result?.wood_tone || style.wood, textile: result?.textile_tone || style.textile };
  }
  const MODEL_ORIGIN = {
    photo_ai: "مجسم ولّده الذكاء المحلي من صورة واحدة. الجهات غير الظاهرة في الصورة تخمين.",
    shop: "مجسم المنتج نفسه، نشره المتجر في صفحة المنتج.",
    supplier_file: "ملف مجسم رفعته أنت من المورد.",
  };
  const JOB_FAILED = {
    no_product: "لم يظهر منتج واحد واضح في الصورة. جرّب صورة للمنتج وحده بخلفية بسيطة.",
    timeout: "استغرق التحويل وقتاً أطول من المسموح على هذا الخادم.",
    failed: "فشل تحويل الصورة إلى مجسم.",
  };
  const jobs = new Map();
  function watchJob(id) {
    if (jobs.has(id)) return;
    jobs.set(id, setInterval(async () => {
      let status;
      try { status = await api(`${API}/products/${id}/photo3d`); } catch { return; }
      if (status.state === "running") return;
      clearInterval(jobs.get(id));
      jobs.delete(id);
      await loadProducts().catch(() => {});
      if (status.state === "done") { say("المجسم جاهز.", true); if (state.result) busy($("design"), runDesign); }
      else say(JOB_FAILED[status.message] || JOB_FAILED.failed);
    }, 4000));
  }
  async function convertPhoto(product, file) {
    const body = new FormData();
    if (file) body.append("image", file);
    await api(`${API}/products/${product.id}/photo3d`, { method: "POST", body: file ? body : undefined });
    watchJob(product.id);
    drawProducts();
  }
  function modelPanel(product) {
    const parts = [], running = jobs.has(product.id);
    if (product.model_source) {
      const host = el("div", {});
      parts.push(el("small", {}, MODEL_ORIGIN[product.model_source]),
        el("button", { type: "button", onclick: () => {
          const w = product.width_cm || 100, d = product.depth_cm || 100;
          const item = { center: { x: 0, y: 0 }, rotation_degrees: 0, width_cm: w, depth_cm: d, height_cm: product.height_cm || defaultHeight(product), product };
          host.replaceChildren(scene(`product-${product.id}`, { items: [item], label: `مجسم ${product.title}` }, () => el("p", { class: "hint" }, "متصفحك لا يدعم عرض المجسمات.")));
        } }, "عرض المجسم"),
        el("button", { type: "button", onclick: (event) => busy(event.target, async () => {
          await api(`${API}/products/${product.id}/model/turn`, { method: "POST" });
          await loadProducts();
          if (state.result) await runDesign();
          say("دار المجسم ربع دورة.", true);
        }) }, "تدوير الواجهة"), host);
    } else parts.push(el("small", {}, "لا مجسم لهذا المنتج بعد، ويظهر في الغرفة صندوقاً بمقاسه."));
    if (running) parts.push(el("p", { class: "note" }, "يجري تحويل الصورة إلى مجسم. قد يستغرق ذلك دقائق على خادم بلا بطاقة رسوميات."));
    else if (state.options.photo3d_configured) {
      if (product.image_url) parts.push(el("button", { type: "button", onclick: (event) => busy(event.target, () => convertPhoto(product)) }, "ولّد مجسماً من صورة المنتج"));
      parts.push(el("label", {}, "أو من صورة ترفعها", el("input", { type: "file", accept: "image/png,image/jpeg,image/webp", onchange: (event) => { const file = event.target.files[0]; if (file) busy(event.target, () => convertPhoto(product, file)); } })));
    }
    parts.push(el("label", {}, "ملف GLB من المورد", el("input", { type: "file", accept: ".glb,model/gltf-binary", onchange: (event) => {
      const file = event.target.files[0];
      if (file) busy(event.target, async () => {
        const body = new FormData();
        body.append("file", file);
        await api(`${API}/products/${product.id}/model`, { method: "POST", body });
        await loadProducts();
        if (state.result) await runDesign();
      });
    } })));
    return el("details", { class: "model3d", open: running || state.open3d === product.id, ontoggle: (event) => { if (event.target.open) state.open3d = product.id; else if (state.open3d === product.id) state.open3d = null; } }, el("summary", {}, "المجسم ثلاثي الأبعاد"), ...parts);
  }
  const serves = (product, category) => product.category === category || (product.category === "sofa" && category === "majlis_sofa");
  const defaultHeight = (product) => state.options.categories.find((item) => item.id === product.category)?.height_cm || 80;

  // --- room picture --------------------------------------------------------
  async function drawPhoto(room) {
    const view = await viewers.get(`room-${room.id}`)?.photograph();
    if (!view) throw new Error("افتح العرض ثلاثي الأبعاد أولاً.");
    const body = new FormData();
    body.append("view", view, "view.png");
    body.append("room_type", room.room_type);
    body.append("style", state.result.style);
    // Largest pieces first: at most six product photos go with the 3D view.
    const pieces = [...room.items].filter((item) => item.product?.image_url).sort((a, b) => b.width_cm * b.height_cm - a.width_cm * a.height_cm);
    body.append("product_ids", pieces.map((item) => item.product.id).join(","));
    const photos = state.photos, { id } = await api(`${API}/room-photo`, { method: "POST", body });
    photos[room.id] = { running: true };
    drawResult();
    const finish = (value) => { photos[room.id] = value; if (state.photos === photos) drawResult(); };
    const watch = setInterval(async () => {
      let status;
      try { status = await api(`${API}/room-photo/${id}`); } catch { return; }
      if (status.state === "running") return;
      clearInterval(watch);
      if (status.state !== "done") { finish(null); say("تعذر رسم صورة الغرفة على هذا الخادم."); return; }
      const response = await fetch(`${API}/room-photo/${id}/image`, { headers: state.key ? { "X-API-Key": state.key } : {} });
      finish(response.ok ? { url: URL.createObjectURL(await response.blob()) } : null);
    }, 5000);
  }
  async function takePhoto(room, progress) {
    const viewer = viewers.get(`room-${room.id}`);
    if (!viewer?.photoreal) throw new Error("افتح العرض ثلاثي الأبعاد أولاً.");
    const photos = state.photos;
    // Phones have little graphics memory, so they take a slightly smaller picture.
    const small = Math.min(screen.width, screen.height) < 700;
    let shot;
    try {
      shot = await viewer.photoreal({ width: small ? 960 : 1280, height: small ? 720 : 960, samples: small ? 140 : 220, onProgress: (share) => { progress.textContent = `جارٍ التصوير… ${Math.round(share * 100)}٪. أبقِ الصفحة مفتوحة.`; } });
    } catch (error) {
      throw new Error("تعذر تصوير الغرفة على هذا الجهاز. جرّب متصفحاً أحدث أو حاسوباً.");
    }
    photos[`real-${room.id}`] = { url: URL.createObjectURL(shot.blob), pieces: shot.pieces };
    if (state.photos === photos) drawResult();
  }
  function colourReport(pieces) {
    if (!pieces.length) return null;
    const off = pieces.filter((piece) => !piece.matched);
    return el("p", { class: "hint" }, `قيس لون ${pieces.length} منتجات مقابل صور المتجر: ${pieces.length - off.length} متطابقة`
      + (off.length ? `، وبقي فرق إضاءة (ظل أو ضوء قوي) في: ${off.map((piece) => `${categoryLabel(piece.category)} (${ltr(piece.numbers.join("، "))})`).join("، ")}.` : "."));
  }
  function photoPanel(room) {
    const real = state.photos[`real-${room.id}`], progress = el("p", { class: "hint" });
    const exact = el("div", {},
      real ? el("img", { class: "photo", src: real.url, alt: `صورة واقعية: ${room.name}` }) : null,
      real ? colourReport(real.pieces) : null,
      el("button", { type: "button", onclick: (event) => busy(event.target, () => takePhoto(room, progress)) }, real ? "أعد التصوير" : "صوّر الغرفة (منتجاتها نفسها)"),
      progress,
      el("p", { class: "hint" }, "يتتبع جهازك الضوء داخل الغرفة على مجسمات المنتجات، دون أن يعيد أحد رسمها. قد يستغرق دقيقة أو أكثر."));
    return el("div", {}, exact, drawingPanel(room));
  }
  function drawingPanel(room) {
    if (!state.options.room_photo_configured) return null;
    const photo = state.photos[room.id];
    if (photo?.url) return el("div", {}, el("img", { class: "photo", src: photo.url, alt: `صورة تخيلية: ${room.name}` }),
      el("p", { class: "hint" }, "صورة تخيلية رسمها نموذج FLUX.2 من العرض ثلاثي الأبعاد وصور المنتجات. قد تختلف التفاصيل عن المنتج الحقيقي."));
    if (photo?.running) return el("p", { class: "hint" }, "يرسم النموذج صورة الغرفة. يستغرق ذلك دقائق على خادم بلا بطاقة رسوميات.");
    return el("button", { type: "button", onclick: (event) => busy(event.target, () => drawPhoto(room)) }, "رسم بالذكاء الاصطناعي (قد يغيّر تفاصيل القطع)");
  }

  // --- products ----------------------------------------------------------
  const categoryLabel = (id) => state.options.categories.find((item) => item.id === id)?.label || id;
  // Isolated left-to-right, or Arabic text flips 240×95 into 95×240.
  const ltr = (text) => `\u2066${text}\u2069`;
  const money = (value) => ltr(`$${value.toLocaleString("en-US", { maximumFractionDigits: 2 })}`);
  function shopPrice(text) {
    const [amount, currency] = text.split(" ");
    const short = amount.replace(/\.0+$/, "");
    return currency === "SAR" ? `${ltr(short)} ر.س` : ltr(`${short} ${currency}`);
  }
  function facts(product) {
    const parts = [];
    if (product.price_text) parts.push(`${shopPrice(product.price_text)}${product.price_converted ? ` (نحو ${money(product.price_max_usd)})` : ""}`);
    else if (product.price_max_usd !== null) parts.push(product.price_min_usd !== null && product.price_min_usd < product.price_max_usd ? `${money(product.price_min_usd)} إلى ${money(product.price_max_usd)}` : money(product.price_max_usd));
    if (product.size_source === "usual_for_type") parts.push(product.category === "plant" ? `ارتفاع ${ltr(product.height_cm)} سم تقريباً` : "المتجر لا يذكر المقاس، فاستُخدم المقاس المعتاد. أكّده قبل الشراء");
    else if (product.category === "wall_art") parts.push(`${ltr(`${product.width_cm}×${product.height_cm}`)} سم`);
    else if (product.width_cm) parts.push(`${ltr(`${product.width_cm}×${product.depth_cm}`)} سم`);
    if (product.source === "shopify_catalog" && product.price_max_usd === null && !product.price_text) parts.push("السعر الحالي غير متاح");
    if (product.category === "bed" && product.model_source === "shop") parts.push("إطار السرير وحده، والمرتبة والوسائد للعرض");
    if (product.minimum_order) parts.push(`أقل طلب ${product.minimum_order}`);
    return parts.join("، ");
  }
  function origin(product) {
    const day = ltr(product.retrieved_at.slice(0, 10));
    if (product.source === "user_link") return `أضفته برابطه وراجعت بياناته في ${day}`;
    const size = product.size_source === "user_entered" ? "، والمقاس أدخلته أنت" : "";
    if (product.source === "shopify_catalog") return `من متجر ${product.supplier_name || "على Shopify"} عبر فهرس Shopify${size}`;
    if (product.source === "alibaba_api") return `من واجهة Alibaba الرسمية في ${day}${size}`;
    return `من Alibaba عبر SearchApi في ${day}${size}`;
  }
  const link = (product) => el("a", { href: product.url, target: "_blank", rel: "noopener noreferrer", dir: "auto" }, product.title);
  function drawProducts() {
    state.products.forEach((product) => closeScene(`product-${product.id}`));
    const rows = state.products.map((product) => {
      let sizeForm = null;
      if (!product.width_cm) {
        const width = el("input", { type: "number", min: "1", step: "0.1", required: true, inputmode: "decimal" });
        const depth = el("input", { type: "number", min: "1", step: "0.1", required: true, inputmode: "decimal" });
        const button = el("button", {}, "حفظ المقاس");
        sizeForm = el("div", {}, el("p", { class: "note" }, "الصفحة لا تذكر مقاساً واضحاً. افتحها واكتب المقاس ليدخل المنتج في التصميم."),
          el("form", { class: "size-form", onsubmit: (event) => {
            event.preventDefault();
            busy(button, async () => {
              await api(`${API}/products/${product.id}/size`, { method: "POST", json: { width_cm: Number(width.value), depth_cm: Number(depth.value) } });
              await loadProducts();
            });
          } }, el("label", {}, "العرض (سم)", width), el("label", {}, "العمق (سم)", depth), button));
      }
      const image = product.image_url ? el("img", { src: product.image_url, alt: "", loading: "lazy", referrerpolicy: "no-referrer", crossorigin: product.source === "shopify_catalog" ? "anonymous" : null }) : el("div", { class: "noimg" });
      return el("div", { class: "product" }, image,
        el("div", {}, link(product), el("small", {}, `${categoryLabel(product.category)}${facts(product) ? `، ${facts(product)}` : ""}`),
          product.supplier_name && el("small", { dir: "auto" }, product.supplier_name) || null, el("small", {}, origin(product)), sizeForm, modelPanel(product)),
        el("button", { type: "button", class: "quiet", onclick: (event) => busy(event.target, async () => { await api(`${API}/products/${product.id}`, { method: "DELETE" }); await loadProducts(); }) }, "حذف"));
    });
    $("products").replaceChildren(...(rows.length ? rows : [el("p", {}, "لا توجد منتجات محفوظة بعد. اضغط «صمّم الأثاث» ليبحث التطبيق عنها، أو أضفها بنفسك.")]));
  }
  async function loadProducts() { state.products = await api(`${API}/products`); drawProducts(); }
  function sizeHint() {
    const category = state.options.categories.find((item) => item.id === $("product-category").value);
    $("size-hint").textContent = category?.short_side_is_width ? "للسرير: العرض هو جهة الرأس، والعمق هو طول السرير." : "العرض هو الضلع الموازي للجدار، والعمق هو بروز القطعة عنه.";
  }

  // --- design ------------------------------------------------------------
  function currentRooms() { return state.mode === "manual" ? state.manual : state.plan?.rooms || []; }
  function designRequest() {
    const request = { choices: state.choices };
    if ($("budget").value) request.budget_usd = Number($("budget").value);
    if (state.mode === "manual") {
      request.manual_rooms = state.manual.map((room) => ({
        id: room.id, name: room.name, room_type: room.type, width_cm: cm(room.width), length_cm: cm(room.length), openings: openingsOut(room),
        cut: room.cut ? { corner: room.cut.corner, width_cm: cm(room.cut.width), length_cm: cm(room.cut.length) } : null,
      }));
      return request;
    }
    if (!state.plan?.rooms.length) throw new Error("ارفع صورة المخطط وحدد غرفة واحدة على الأقل.");
    if (!$("scale-cm").value) { $("scale-cm").focus(); throw new Error("اكتب الطول الحقيقي لضلع واحد حتى تُحسب بقية القياسات."); }
    request.plan = {
      rooms: state.plan.rooms.map((room) => ({ id: room.id, room_type: room.type, polygon: room.polygon, openings: openingsOut(room), lines: room.lines || [] })),
      scale: { room_id: $("scale-room").value, side: $("scale-side").value, real_cm: cm($("scale-cm").value) },
    };
    return request;
  }
  const styleOf = (id) => state.options.styles.find((style) => style.id === id) || state.options.styles[0];
  function drawStyles() {
    $("styles").replaceChildren(...state.options.styles.map((style) => {
      const swatch = svg("svg", { class: "swatch", viewBox: "0 0 5 1", preserveAspectRatio: "none", "aria-hidden": "true" });
      ["wall", "floor", "textile", "wood", "metal"].forEach((part, index) => swatch.append(svg("rect", { x: index, width: 1, height: 1, fill: style[part] })));
      return el("button", { type: "button", "aria-pressed": String(style.id === state.style), onclick: () => { state.style = style.id; drawStyles(); } }, swatch, style.label);
    }));
  }
  // Each kind of piece is searched for once per style, so redesigning stays quick.
  async function findMissing() {
    if (!$("auto").checked || $("auto-line").hidden) return;
    const missing = neededCategories().filter((category) => !state.searched.has(`${state.style}:${category}`)
      && !state.products.some((product) => serves(product, category) && product.width_cm && product.style === state.style));
    if (!missing.length) return;
    say("أبحث عن منتجات حقيقية لغرفك.", true);
    try {
      await api(`${API}/products/fetch`, { method: "POST", json: { categories: missing, style: state.style, automatic: true } });
      missing.forEach((category) => state.searched.add(`${state.style}:${category}`));
      await loadProducts();
    } catch (error) { say(`${error.message} صُممت الغرف بما هو محفوظ.`); }
  }
  async function runDesign() {
    const request = { ...designRequest(), style: state.style, layouts: state.layouts, decor: $("decor").checked };
    state.result = { ...await api(`${API}/design`, { method: "POST", json: request }), style: state.style };
    state.photos = {};
    drawResult();
    $("suppliers").hidden = !state.inquiries?.items.length && !state.result.purchase.length;
    $("ask").hidden = !state.result.purchase.length;
    if (state.inquiries?.automatic && state.inquiries.mailbox_configured && state.result.purchase.length) await askSuppliers();
  }

  // --- suppliers -----------------------------------------------------------
  const INQUIRY_STATE = {
    ready: "الرسالة جاهزة ولم تُرسل", sending: "تُرسل الآن", sent: "أُرسلت", failed: "فشل الإرسال", no_address: "لم أجد بريداً منشوراً لهذا المتجر. انسخ الرسالة وأرسلها من صفحته.",
  };
  async function askSuppliers() {
    const items = state.result.purchase.map((line) => ({ product_id: line.product.id, quantity: line.quantity }));
    state.inquiries = await api(`${API}/inquiries`, { method: "POST", json: { items } });
    drawInquiries();
    if (state.inquiries.automatic && state.inquiries.mailbox_configured) setTimeout(() => loadInquiries().catch(() => {}), 6000);
  }
  async function loadInquiries() { state.inquiries = await api(`${API}/inquiries`); drawInquiries(); }
  function drawInquiries() {
    const list = state.inquiries;
    $("suppliers").hidden = !list.items.length && !state.result?.purchase.length;
    $("send-auto").checked = list.automatic;
    $("send-auto-line").hidden = !list.mailbox_configured;
    $("mailbox-hint").textContent = list.mailbox_configured
      ? `تخرج الرسائل من بريدك مباشرة: رسالة واحدة لكل متجر، وحتى ${list.daily_limit} متاجر في اليوم. الردود تصل إلى بريدك.`
      : "يجهز التطبيق رسالة لكل متجر، وترسلها أنت من بريد جوالك بضغطة. للإرسال التلقائي اضبط بريد المراسلة على الخادم.";
    $("inquiries").replaceChildren(...list.items.map((item) => {
      const open = item.state === "ready" || item.state === "failed";
      return el("div", { class: "inquiry" }, el("strong", { dir: "auto" }, item.name),
        el("small", { class: "hint" }, ` ${INQUIRY_STATE[item.state]}${item.email ? ` ${ltr(item.email)}` : ""}`),
        el("details", {}, el("summary", {}, "نص الرسالة"), el("div", { class: "message-text", dir: "auto" }, item.body)),
        open && list.mailbox_configured && el("button", { type: "button", onclick: (event) => busy(event.target, async () => { state.inquiries = await api(`${API}/inquiries/send`, { method: "POST", json: { supplier: item.supplier } }); drawInquiries(); }) }, "أرسل الآن") || null,
        open && !list.mailbox_configured && el("a", { class: "button", href: `mailto:${encodeURIComponent(item.email)}?subject=${encodeURIComponent(item.subject)}&body=${encodeURIComponent(item.body)}` }, "افتحها في البريد") || null,
        item.state === "no_address" && el("button", { type: "button", onclick: (event) => busy(event.target, async () => { await navigator.clipboard.writeText(item.body); say("نُسخت الرسالة.", true); }) }, "نسخ الرسالة") || null,
        item.state === "no_address" && el("a", { class: "button", href: item.page, target: "_blank", rel: "noopener noreferrer" }, "فتح صفحة المورد") || null);
    }));
  }

  function corners(item) {
    const angle = item.rotation_degrees * Math.PI / 180, c = Math.cos(angle), s = Math.sin(angle);
    return [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => {
      const x = a * item.width_cm / 2, y = b * item.depth_cm / 2;
      return { x: item.center.x + x * c - y * s, y: item.center.y + x * s + y * c };
    });
  }
  const pointList = (points) => points.map((p) => `${p.x},${p.y}`).join(" ");
  const kindClass = (item) => `piece ${item.product ? "real" : "open"}`;

  // The number of a small piece stands beside it, towards the middle of the room.
  function numberSpot({ center, width_cm, depth_cm }, box) {
    if (Math.min(width_cm, depth_cm) >= 30) return center;
    const x = (box.x + box.X) / 2 - center.x, y = (box.y + box.Y) / 2 - center.y, far = Math.hypot(x, y) || 1;
    return { x: center.x + x / far * 28, y: center.y + y / far * 28 };
  }
  function topView(room) {
    const box = bounds(room.polygon), pad = 45, unit = Math.max(box.X - box.x, box.Y - box.y) / 100;
    const root = svg("svg", { viewBox: `${box.x - pad} ${box.y - pad} ${box.X - box.x + 2 * pad} ${box.Y - box.y + 2 * pad}`, role: "img", "aria-label": `مسقط ${room.name}` });
    root.append(svg("polygon", { class: "floor", points: pointList(room.polygon), "stroke-width": 9 }));
    for (const opening of room.openings) {
      const { start: a, end: b } = opening, line = { x1: a.x, y1: a.y, x2: b.x, y2: b.y };
      if (opening.kind === "window") { root.append(svg("line", { class: "window", ...line, "stroke-width": 9 })); continue; }
      const width = Math.hypot(b.x - a.x, b.y - a.y), centre = { x: (box.x + box.X) / 2, y: (box.y + box.Y) / 2 };
      let nx = -(b.y - a.y) / width, ny = (b.x - a.x) / width;
      if ((centre.x - a.x) * nx + (centre.y - a.y) * ny < 0) { nx = -nx; ny = -ny; }
      const tip = { x: a.x + nx * width, y: a.y + ny * width };
      const sweep = (tip.x - a.x) * (b.y - a.y) - (tip.y - a.y) * (b.x - a.x) > 0 ? 1 : 0;
      root.append(svg("line", { class: "door", ...line, "stroke-width": 11 }),
        svg("path", { class: "swing", d: `M${a.x} ${a.y}L${tip.x} ${tip.y}A${width} ${width} 0 0 ${sweep} ${b.x} ${b.y}`, "stroke-width": 1.5 }));
    }
    const order = { floor: 0, solid: 1, wall: 2 };
    for (const item of [...room.items].sort((a, b) => order[a.layer] - order[b.layer])) {
      const points = corners(item);
      if (item.layer === "floor") {
        root.append(svg("polygon", { class: `${kindClass(item)} rug`, points: pointList(points), "stroke-width": 1.5 }),
          svg("text", { class: "num", x: points[2].x + (item.center.x - points[2].x) * 0.12, y: points[2].y + (item.center.y - points[2].y) * 0.16, "font-size": Math.max(unit * 3.4, 13) }, item.number));
        continue;
      }
      if (item.layer === "wall") { root.append(svg("polygon", { class: "art", points: pointList(points) })); continue; }
      root.append(svg("polygon", { class: kindClass(item), points: pointList(points), "stroke-width": 1.8 }),
        svg("line", { class: "back", x1: points[0].x, y1: points[0].y, x2: points[1].x, y2: points[1].y, "stroke-width": 5 }),
        svg("text", { class: "num", ...numberSpot(item, box), "font-size": Math.max(unit * 4, 15) }, item.number));
    }
    root.append(svg("text", { class: "dim", x: (box.x + box.X) / 2, y: box.y - 20, "font-size": Math.max(unit * 3.6, 14) }, `${(room.width_cm / 100).toFixed(2)} م`),
      svg("text", { class: "dim", x: box.x - 20, y: (box.y + box.Y) / 2, "font-size": Math.max(unit * 3.6, 14), transform: `rotate(-90 ${box.x - 20} ${(box.y + box.Y) / 2})` }, `${(room.length_cm / 100).toFixed(2)} م`));
    return root;
  }

  function volumeView(room) {
    const project = (p, z = 0) => ({ x: (p.x - p.y) * 0.866, y: (p.x + p.y) * 0.5 - z });
    const flat = room.polygon.map((p) => project(p));
    const root = svg("svg", { role: "img", "aria-label": `منظور ${room.name}` });
    root.append(svg("polygon", { class: "floor", points: pointList(flat), "stroke-width": 5 }));
    const seen = [...flat];
    // Painter's order: the piece nearest the viewer is drawn last.
    for (const item of room.items.filter((piece) => piece.layer === "solid").sort((a, b) => a.center.x + a.center.y - b.center.x - b.center.y)) {
      const base = corners(item), low = base.map((p) => project(p)), high = base.map((p) => project(p, item.height_cm));
      seen.push(...high);
      const centre = project(item.center);
      for (let i = 0; i < 4; i++) {
        const j = (i + 1) % 4, middle = { x: (low[i].x + low[j].x) / 2, y: (low[i].y + low[j].y) / 2 };
        if (middle.y <= centre.y + 0.01) continue;
        const face = pointList([low[i], low[j], high[j], high[i]]);
        root.append(svg("polygon", { class: kindClass(item), points: face, "stroke-width": 1.5 }), svg("polygon", { class: middle.x < centre.x ? "shade" : "shade2", points: face }));
      }
      const top = project(item.center, item.height_cm);
      root.append(svg("polygon", { class: kindClass(item), points: pointList(high), "stroke-width": 1.5 }), svg("text", { class: "num", x: top.x, y: top.y, "font-size": 18 }, item.number));
    }
    const box = bounds(seen);
    root.setAttribute("viewBox", `${box.x - 15} ${box.y - 15} ${box.X - box.x + 30} ${box.Y - box.y + 30}`);
    return root;
  }

  const EXACT = new Set(["shop", "supplier_file"]);
  function itemRow(room, item) {
    const alternatives = state.products.filter((product) => serves(product, item.category) && product.width_cm);
    const detail = item.product
      ? [item.product.image_url && el("img", { src: item.product.image_url, alt: "", loading: "lazy", referrerpolicy: "no-referrer", crossorigin: item.product.source === "shopify_catalog" ? "anonymous" : null }) || el("div", { class: "noimg" }),
        el("div", {}, link(item.product), el("small", {}, facts(item.product)), el("small", {}, origin(item.product)))]
      : [el("small", {}, `مقاس مقترح ${ltr(`${item.width_cm}×${item.depth_cm}`)} سم، بلا منتج مرتبط.`),
        el("a", { href: item.search_url, target: "_blank", rel: "noopener noreferrer" }, "ابحث عنه في Alibaba")];
    const swap = alternatives.length > 1 ? el("label", {}, "المنتج", el("select", {
      onchange: (event) => { state.choices[`${room.id}:${item.slot}`] = event.target.value; busy($("design"), runDesign); },
    }, ...alternatives.map((product) => el("option", { value: product.id, ...(item.product?.id === product.id ? { selected: true } : {}) }, product.title)))) : null;
    return el("li", {}, el("b", { class: "n" }, String(item.number)), el("div", {}, el("strong", {}, item.label_ar), item.product && el("span", { class: `match${EXACT.has(item.product.model_source) ? " exact" : ""}` }, EXACT.has(item.product.model_source) ? "مجسم المنتج نفسه" : item.product.model_source ? "مجسم من صورته" : "شكل تقريبي") || null, el("div", { class: item.product ? "thumb" : "" }, ...detail), swap));
  }
  function drawResult() {
    const result = state.result;
    [...viewers.keys()].filter((key) => key.startsWith("room-")).forEach(closeScene);
    const rooms = result.rooms.map((room) => {
      const view = state.view[room.id] || "volume";
      const pick = (name, label) => el("button", { type: "button", "aria-pressed": String(view === name), onclick: () => { state.view[room.id] = name; drawResult(); } }, label);
      return el("div", { class: "result-room" },
        el("div", { class: "head" }, el("h3", {}, `${room.name} (${room.area_m2} م²)`), el("div", { class: "view" },
          room.layout_count > 1 && el("button", { type: "button", onclick: (event) => { state.layouts[room.id] = (room.layout + 1) % room.layout_count; busy(event.target, runDesign); } }, `توزيع آخر (${room.layout + 1} من ${room.layout_count})`) || "", pick("top", "مسقط"), pick("volume", "ثلاثي الأبعاد"))),
        view === "top" ? el("div", { class: "drawing-box" }, topView(room))
          : scene(`room-${room.id}`, { room, items: room.items, label: `${room.name} بثلاثة أبعاد` }, () => volumeView(room)),
        view === "volume" && el("p", { class: "hint" }, "حرّك الغرفة بإصبعك وقرّبها بإصبعين. القطعة المكتوب عليها «مجسم المنتج نفسه» تظهر كما نشرها المتجر، و«شكل تقريبي» يأخذ من المنتج مقاسه ولونه فقط. الستائر والتلفاز للعرض.") || null,
        view === "volume" && photoPanel(room) || (state.photos[room.id]?.url || state.photos[`real-${room.id}`]) && photoPanel(room) || null,
        ...room.notes.map((note) => el("p", { class: "note" }, note)),
        el("ul", { class: "items" }, ...room.items.map((item) => itemRow(room, item))));
    });
    const parts = [el("p", { class: "tones" }, "ألوان هذا التصميم", ...[["الخشب", result.wood_tone], ["الأقمشة", result.textile_tone]].filter(([, color]) => color).map(([label, color]) => {
      const dot = svg("svg", { viewBox: "0 0 10 10", "aria-hidden": "true" });
      dot.append(svg("circle", { cx: 5, cy: 5, r: 4.5, fill: color }));
      return el("span", {}, dot, label);
    })), el("div", { class: "key" }, el("span", {}, el("i", { class: "real" }), "منتج حقيقي"), el("span", {}, el("i", { class: "open" }), "مقاس مقترح بلا منتج")),
      ...result.notes.map((note) => el("p", { class: "note" }, note)), ...rooms];
    if (result.purchase.length) {
      parts.push(el("h3", {}, "قائمة الشراء"), el("div", { class: "scroll" }, el("table", {},
        el("thead", {}, el("tr", {}, ...["المنتج", "العدد", "المجموع"].map((text) => el("th", {}, text)))),
        el("tbody", {}, ...result.purchase.map((line) => el("tr", {},
          el("td", {}, link(line.product), line.below_minimum_order && el("small", { class: "hint" }, ` أقل طلب لدى المورد ${line.product.minimum_order}`) || null),
          el("td", {}, String(line.quantity)), el("td", {}, line.subtotal_usd === null ? "بلا سعر" : money(line.subtotal_usd))))))),
        el("p", { class: "total" }, `${money(result.total_usd)} (نحو ${result.total_sar.toLocaleString("en-US")} ر.س)`),
        el("p", { class: "hint" }, "تقدير بأعلى سعر معروض، ولا يشمل الشحن والجمارك والضريبة. أكّد السعر والمقاس مع المورد قبل الشراء."));
      if (result.over_budget) parts.push(el("p", { class: "note" }, "المجموع أعلى من ميزانيتك حتى مع اختيار الأرخص من منتجاتك المحفوظة."));
    }
    parts.push(el("button", { type: "button", onclick: () => window.print() }, "طباعة أو حفظ PDF"));
    $("result").replaceChildren(...parts);
  }

  // --- wiring ------------------------------------------------------------
  function setMode(mode) {
    state.mode = mode;
    $("mode-manual").setAttribute("aria-pressed", mode === "manual");
    $("mode-plan").setAttribute("aria-pressed", mode === "plan");
    $("manual-pane").hidden = mode !== "manual";
    $("plan-pane").hidden = mode !== "plan";
  }
  async function start() {
    state.options = await api(`${API}/options`);
    $("access").hidden = true;
    const automatic = state.options.marketplace_configured, live = state.options.shopify_catalog, assistant = state.options.local_ai_configured;
    $("fetch-pane").hidden = !automatic || assistant;
    $("fetch-off").hidden = automatic || assistant;
    $("assistant-form").hidden = !assistant;
    $("assistant-off").hidden = assistant;
    $("reader").hidden = !assistant;
    const connected = state.options.alibaba_connected;
    const cost = [
      connected ? "يبدأ البحث من واجهة Alibaba الرسمية." : state.options.searchapi_configured ? "يبدأ البحث في Alibaba برصيد خدمة SearchApi: حتى 4 طلبات لكل نوع قطعة." : "",
      live ? "ويبحث مجاناً في متاجر Shopify التي تشحن إلى بلدك." : "",
    ].filter(Boolean).join(" ");
    $("fetch-hint").textContent = cost;
    $("search-form").hidden = !live;
    $("auto-line").hidden = !live && !connected;
    $("search-category").replaceChildren(el("option", { value: "" }, "اختر النوع"), ...state.options.categories.map((item) => el("option", { value: item.id }, item.label)));
    drawStyles();
    $("alibaba").hidden = !state.options.alibaba_app_configured;
    $("alibaba").open = !connected;
    $("alibaba-title").textContent = connected ? "حساب Alibaba مربوط" : "ربط حساب Alibaba";
    $("alibaba-hint").textContent = connected ? "يبحث التطبيق الآن في Alibaba بحسابك." : "تدخل كلمة المرور في موقع Alibaba نفسه، ولا يراها هذا التطبيق.";
    $("alibaba-connect").hidden = connected;
    $("alibaba-finish").hidden = connected;
    $("alibaba-disconnect").hidden = !connected;
    $("assistant-hint").textContent = automatic
      ? `يكتب الذكاء عبارات البحث ويختار الأنسب من النتائج. ${cost}`
      : "يكتب الذكاء عبارات البحث لكل قطعة في غرفك. افتح ما يعجبك في Alibaba، ثم أضفه من «إضافة منتج برابطه».";
    $("product-category").replaceChildren(el("option", { value: "" }, "اختر النوع"), ...state.options.categories.map((item) => el("option", { value: item.id }, item.label)));
    sizeHint();
    if (!state.manual.length) restore();
    if (!state.manual.length) addManual();
    drawManual();
    await loadProducts();
    await loadInquiries();
  }

  $("mode-manual").onclick = () => setMode("manual");
  $("mode-plan").onclick = () => setMode("plan");
  $("add-room").onclick = () => { addManual("bedroom", "4", "4"); drawManual(); };
  $("draw-room").onclick = () => setDrawing($("draw-room").getAttribute("aria-pressed") !== "true");
  $("plan-file").onchange = (event) => { const file = event.target.files[0]; if (file) busy(event.target, () => readPlan(file)); };
  $("scale-room").onchange = $("scale-side").onchange = guessScale;
  $("scale-cm").oninput = (event) => { event.target.dataset.typed = "1"; $("scale-hint").hidden = true; };
  $("product-category").onchange = sizeHint;
  $("access-form").onsubmit = (event) => {
    event.preventDefault();
    state.key = $("access-key").value.trim();
    sessionStorage.setItem("service-key", state.key);
    busy(event.submitter, start);
  };
  $("product-form").onsubmit = (event) => {
    event.preventDefault();
    const form = event.target, data = Object.fromEntries(new FormData(form)), payload = { url: data.url, title: data.title, category: data.category };
    for (const name of ["width_cm", "depth_cm", "height_cm", "price_usd", "minimum_order"]) if (data[name]) payload[name] = Number(data[name]);
    busy(event.submitter, async () => { await api(`${API}/products`, { method: "POST", json: payload }); form.reset(); $("read-note").hidden = true; sizeHint(); await loadProducts(); say("حُفظ المنتج وسيدخل في التصميم إن ناسب الغرفة.", true); });
  };
  function neededCategories() {
    const types = new Set(currentRooms().map((room) => room.type));
    const categories = [...new Set(state.options.room_types.filter((type) => types.has(type.id)).flatMap((type) => ($("decor").checked ? type.categories : type.core_categories)))];
    if (!categories.length) throw new Error("أضف غرفة أولاً.");
    return categories;
  }
  $("alibaba-connect").onclick = (event) => {
    // Opened now, because phones block windows opened after a network wait.
    const tab = window.open("", "_blank");
    busy(event.target, async () => {
      try {
        const { url } = await api(`${API}/alibaba/connect`, { method: "POST" });
        if (tab) { tab.opener = null; tab.location = url; } else location.assign(url);
      } catch (error) { tab?.close(); throw error; }
    });
  };
  $("alibaba-finish").onsubmit = (event) => {
    event.preventDefault();
    busy(event.submitter, async () => {
      await api(`${API}/alibaba/connect/finish`, { method: "POST", json: { address: $("alibaba-address").value } });
      $("alibaba-address").value = "";
      await start();
      say("رُبط حساب Alibaba.", true);
    });
  };
  $("alibaba-disconnect").onclick = (event) => busy(event.target, async () => { await api(`${API}/alibaba/connect`, { method: "DELETE" }); await start(); });
  $("assistant-form").onsubmit = (event) => {
    event.preventDefault();
    busy(event.submitter, async () => {
      const json = { wish: $("wish").value, categories: neededCategories() };
      if ($("wish-price").value) json.price_max_usd = Number($("wish-price").value);
      const result = await api(`${API}/assistant/search`, { method: "POST", json });
      $("searches").replaceChildren(...result.searches.map((item) => el("li", {}, el("span"), el("div", {}, el("strong", {}, categoryLabel(item.category)), el("br"),
        el("a", { href: item.url, target: "_blank", rel: "noopener noreferrer", dir: "ltr" }, item.query)))));
      if (!result.fetched) return;
      await loadProducts();
      const missing = result.without_result.map(categoryLabel).join("، ");
      say(`أُضيف ${result.products.length} منتج.${missing ? ` لم أجد: ${missing}.` : ""}`, !missing);
    });
  };
  $("read-page").onclick = (event) => busy(event.target, async () => {
    const form = $("product-form"), inputs = form.elements;
    if (!inputs.url.reportValidity()) return;
    if ($("page-text").value.trim().length < 20) { $("page-text").focus(); throw new Error("الصق نص صفحة المنتج أولاً."); }
    const draft = await api(`${API}/assistant/read`, { method: "POST", json: { url: inputs.url.value, text: $("page-text").value } });
    const names = { title: "الاسم", category: "النوع", width_cm: "العرض", depth_cm: "العمق", height_cm: "الارتفاع", price_usd: "السعر", minimum_order: "أقل كمية" };
    // Clear old values: leftovers from another product must not look like this page's facts.
    for (const name of Object.keys(names)) inputs[name].value = draft[name] ?? "";
    sizeHint();
    const missing = Object.keys(names).filter((name) => draft[name] === null).map((name) => names[name]).join("، ");
    const found = [draft.price_text && `السعر في الصفحة: ${ltr(draft.price_text)}.`, draft.size_text && `المقاس في الصفحة: ${ltr(draft.size_text)}.`].filter(Boolean).join(" ");
    $("read-note").textContent = `${found} ${missing ? `لم أجد بوضوح: ${missing}. أكملها من الصفحة.` : ""} راجع الخانات قبل الحفظ.`.trim();
    $("read-note").hidden = false;
  });
  $("fetch").onclick = (event) => busy(event.target, async () => {
    const categories = neededCategories();
    const json = { categories, style: $("fetch-style").value };
    if ($("fetch-price").value) json.price_max_usd = Number($("fetch-price").value);
    const result = await api(`${API}/products/fetch`, { method: "POST", json });
    await loadProducts();
    const missing = result.without_result.map(categoryLabel).join("، ");
    say(`أُضيف ${result.products.length} منتج.${missing ? ` لم أجد: ${missing}.` : ""}`, !missing);
  });
  $("design").onclick = (event) => busy(event.target, async () => { await findMissing(); await runDesign(); $("result").scrollIntoView({ behavior: "smooth" }); });
  $("ask").onclick = (event) => busy(event.target, askSuppliers);
  $("send-auto").onchange = (event) => busy(event.target, async () => {
    state.inquiries = await api(`${API}/inquiries/automatic`, { method: "POST", json: { automatic: event.target.checked } });
    drawInquiries();
  });
  $("search-form").onsubmit = (event) => {
    event.preventDefault();
    busy(event.submitter, async () => {
      const category = $("search-category").value;
      const found = await api(`${API}/search?${new URLSearchParams({ q: $("search-text").value, category })}`);
      $("search-results").replaceChildren(...(found.products.length ? found.products.map((product) => el("div", { class: "product" },
        product.image_url ? el("img", { src: product.image_url, alt: "", loading: "lazy", referrerpolicy: "no-referrer", crossorigin: "anonymous" }) : el("div", { class: "noimg" }),
        el("div", {}, link(product), el("small", {}, facts(product) || "بلا سعر أو مقاس واضح"), el("small", {}, origin(product))),
        el("button", { type: "button", onclick: (click) => busy(click.target, async () => {
          await api(`${API}/products/catalog`, { method: "POST", json: { product_id: product.id, category, style: state.style } });
          await loadProducts(); say("أُضيف المنتج.", true);
        }) }, "إضافة"))) : [el("p", {}, "لا توجد نتائج مناسبة لهذا النوع. جرّب كلمات أخرى.")]));
    });
  };
  $("booking-form").onsubmit = (event) => {
    event.preventDefault();
    const form = event.target;
    busy(event.submitter, async () => { await api("/api/v1/bookings", { method: "POST", json: Object.fromEntries(new FormData(form)) }); form.reset(); say("سُجّل طلب الموعد.", true); });
  };
  start().catch((error) => say(error.message));
})();
