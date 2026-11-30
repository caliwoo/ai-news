/* Contadora live dashboard. Data come from the `contadora-data` branch (updated by
   the GitHub Action every ~15 min); falls back to the seed copy in ./data/. */
(function () {
  const REPO = "caliwoo/ai-news", BRANCH = "contadora-data", REFRESH_MS = 15 * 60 * 1000;
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const fmt = new Intl.DateTimeFormat("es-PA", { timeZone: "America/Panama", weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false });
  const pty = (iso) => (iso ? fmt.format(new Date(iso)) + " PTY" : "—");
  const ptyDate = (iso) => new Date(new Date(iso).getTime() - 5 * 3600e3).toISOString();
  const n = (x, d = 1) => (x === null || x === undefined || Number.isNaN(x) ? "—" : Number(x).toFixed(d).replace(".", ","));
  const rangeOf = (c) => (c == null ? "" : c < 500 ? "bajo" : c <= 1500 ? "moderado" : c <= 2500 ? "alto" : "extremo");
  let lastSig = null, lastChangeSeen = null, src = null;

  async function resolveBase() {
    try {
      const r = await fetch(`https://api.github.com/repos/${REPO}/commits/${BRANCH}`, { headers: { Accept: "application/vnd.github.sha" }, cache: "no-store" });
      if (r.ok) { const sha = (await r.text()).trim(); if (/^[0-9a-f]{40}$/.test(sha)) return { base: `https://raw.githubusercontent.com/${REPO}/${sha}/`, kind: "en vivo", sha }; }
    } catch (e) {}
    try {
      const b = `https://raw.githubusercontent.com/${REPO}/${BRANCH}/`;
      const r = await fetch(b + "live.json?t=" + Date.now(), { cache: "no-store" });
      if (r.ok) return { base: b, kind: "en vivo (caché raw ≤5 min)", bust: true };
    } catch (e) {}
    return { base: "data/", kind: "copia semilla del sitio (no en vivo)", bust: true };
  }
  async function getJSON(s, f) {
    const r = await fetch(s.base + f + (s.bust ? "?t=" + Date.now() : ""), { cache: "no-store" });
    if (!r.ok) throw new Error(f + " HTTP " + r.status);
    return r.json();
  }
  const img = (s, f) => s.base + f + (s.bust ? "?t=" + Date.now() : (s.sha ? "" : ""));

  async function load() {
    let s, live, model, notas;
    try {
      s = await resolveBase();
      [live, model, notas] = await Promise.all([getJSON(s, "live.json"), getJSON(s, "model.json").catch(() => ({})), getJSON(s, "notas.json").catch(() => null)]);
    } catch (e) {
      try { s = { base: "data/", kind: "copia semilla del sitio (no en vivo)", bust: true }; [live, model, notas] = await Promise.all([getJSON(s, "live.json"), getJSON(s, "model.json"), getJSON(s, "notas.json").catch(() => null)]); }
      catch (e2) { $("#status").innerHTML = `<span class="pill no">No se pudieron cargar los datos: ${esc(e2.message)}</span>`; return; }
    }
    src = s;
    const sig = live.actualizado_utc + "|" + (live.ultimo_cambio_utc || "");
    const changed = lastSig && lastSig !== sig && live.ultimo_cambio_utc && live.ultimo_cambio_utc !== lastChangeSeen;
    lastSig = sig; lastChangeSeen = live.ultimo_cambio_utc;
    render(live, model, notas, s, changed);
  }

  function render(L, M, N, s, changedNow) {
    const ageMin = Math.round((Date.now() - new Date(L.actualizado_utc)) / 60000);
    const stale = ageMin > 45;
    const cambios = (L.ultimo_cambio || []).map(esc).join(" · ");
    $("#status").innerHTML =
      `<span>Actualizado: <b>${pty(L.actualizado_utc)}</b> (hace ${ageMin} min)</span>` +
      `<span class="pill ${s.kind.startsWith("en vivo") ? "ok" : "warn"}">${esc(s.kind)}</span>` +
      (stale ? `<span class="pill warn">datos con más de 45 min</span>` : "") +
      `<span>GFS <b>${esc(fmtCycle(M.gfs_ciclo))}</b> · HYCOM <b>${esc(fmtCycle(M.hycom_init))}</b></span>` +
      (L.ultimo_cambio_utc ? `<span>Último cambio de datos: ${pty(L.ultimo_cambio_utc)}${changedNow ? ' <span class="pill new">NUEVO</span>' : ""}</span>` : "") +
      `<span class="note">La página vuelve a leer los datos cada 15 min · próxima: <span id="cd"></span></span>` +
      (cambios ? `<div class="note" style="flex-basis:100%">Cambios: ${cambios}</div>` : "");
    const errs = L.errores || [];
    $("#errors").innerHTML = errs.length ? `<div class="err"><b>Fallos en la última corrida (${pty(L.actualizado_utc)}):</b><ul>${errs.map((e) => `<li>${esc(e)}</li>`).join("")}</ul>Donde falló una fuente se muestra el último valor bueno con su propia hora, o nada.</div>` : "";
    renderWindow(M, N); renderSat(L.satelite, s); renderCape(M); renderWind(M); renderNHC(L, s); renderFcst(M, N); renderSrc(L, M, N);
  }
  function fmtCycle(c) {
    if (!c) return "sin datos";
    const m = String(c).match(/^(\d{4})(\d{2})(\d{2})(\d{2})$/);
    return m ? `${m[3]}/${m[2]} ${m[4]}z` : c;
  }

  function renderWindow(M, N) {
    const W = M.ventana || [];
    let h = "";
    if (N && N.criterios) h += `<p class="note">${esc(N.criterios)}</p>`;
    if (W.length) {
      const best = {};
      W.filter((w) => w.abre).forEach((w) => { if (!best[w.dia]) best[w.dia] = w.salida_pty; });
      h += `<h3>Calculada por el tablero · ${esc(M.ventana_base || "")} · ${pty(M.ventana_calculada_utc)}</h3>
      <p class="note">Solo se evalúan las horas donde hay GFS (horario) y HYCOM (cada 3 h): 07, 10, 13 y 16 PTY. Corriente: componente a lo largo de la ruta (rumbo ${121}°), media y peor de 3 puntos a la hora de salida. ETA a 7,5 kt + corriente (media / peor). La primera salida que abre en cada día va resaltada (más margen de luz). Celdas GFS como en la rutina de 2 h: inicio = celda más cercana a Amador (9.00N 79.50W, marcada tierra en el GFS), medio 8.75N 79.25W, Contadora 8.75N 79.00W. La columna "Bahía" es la celda abierta 8.75N 79.50W, solo como aviso (no decide la ventana): "aviso" = viento ≥15 kt o racha ≥20 kt ahí durante el cruce.</p>
      <div class="scroll"><table><tr><th>Salida</th><th>Estado</th><th>Viento máx</th><th>Racha máx</th><th>Hs máx</th><th>Corriente media / peor</th><th>ETA</th><th>CAPE máx (rango)</th><th>Cizalladura máx</th><th>Bahía 8.75N 79.50W (aviso)</th><th>Modo</th><th>Motivos</th></tr>` +
        W.map((w) => `<tr class="${w.abre ? "open" : "closed"} ${best[w.dia] === w.salida_pty ? "best" : ""}"><td>${esc(w.salida_pty)}</td><td>${w.abre ? '<span class="pill ok">abre</span>' : '<span class="pill no">no</span>'}</td><td>${n(w.viento_max_kt)} kt</td><td>${n(w.racha_max_kt)} kt</td><td>${n(w.hs_max_m, 2)} m</td><td>${n(w.corriente_media_kt, 2)} / ${n(w.corriente_peor_kt, 2)} kt</td><td>${esc(w.eta)}–${esc(w.eta_peor)}</td><td class="${rangeOf(w.cape_max)}">${n(w.cape_max, 0)} (${esc(w.cape_rango || "—")})</td><td>${n(w.shear_max_kt)} kt</td><td>${w.bahia_viento_max_kt != null ? `${n(w.bahia_viento_max_kt)} / ${n(w.bahia_racha_max_kt)} kt${w.aviso_bahia ? ' <span class="pill warn">aviso</span>' : ""}` : "—"}</td><td>${esc(w.modo)}</td><td>${esc((w.motivos || []).join(", "))}</td></tr>`).join("") + `</table></div>`;
    } else h += `<p class="err">Sin ventana calculada (faltan GFS u HYCOM).</p>`;
    if (N && N.ventana_entregada) {
      const v = N.ventana_entregada;
      h += `<h3>Última ventana entregada en el chat (rutina de 2 h)</h3><p class="note">Base: ${esc(v.base)} · notas del ${esc(N.actualizado_pty)}</p><p>${esc(v.resumen)}</p>`;
    }
    $("#s-window .body").innerHTML = h;
  }

  function renderSat(S, s) {
    if (!S) { $("#s-sat .body").innerHTML = `<p class="err">Sin datos de SERVIR.</p>`; return; }
    const kv = [["Cuadro IR", `${S.ir_pty || "—"}${S.nuevo_cuadro ? ' <span class="pill new">nuevo</span>' : ""}`], ["GLM", S.glm_pty || "sin cuadro GLM"],
      ["Píxel de la isla", S.isla_pixel], ["Máximo a ≤10 km", S.max_10km], ["Máximo a ≤50 km", S.max_50km], ["Ciudad (Amador)", S.ciudad_pixel],
      ["Rayo GLM más cercano", S.glm_mas_cercano_km != null ? `~${S.glm_mas_cercano_km} km (${S.glm_mas_cercano}) · píxeles <50 km: ${S.glm_px_50km} · <150 km: ${S.glm_px_150km}` : (S.glm_nota || "—")],
      ["Revisado", pty(S.revisado_utc)]];
    $("#s-sat .body").innerHTML = (S.error ? `<p class="err">Falló esta corrida: ${esc(S.error)}. Se muestra el último cuadro bueno.</p>` : "") +
      `<div class="grid"><figure><img src="${img(s, "ir_close.png")}" alt="IR cerca de Contadora"><figcaption>±1° alrededor de Contadora (círculo blanco); Amador en magenta.</figcaption></figure>
       <figure><img src="${img(s, "ir_gulf.png")}" alt="IR Golfo de Panamá"><figcaption>Golfo de Panamá ±3°. Escala SERVIR: negro despejado · gris bajo · cian/azul medio · verde–amarillo–rojo–magenta más nube / más señal de lluvia. Puntos GLM = rayos.</figcaption></figure>
       <div><div class="kv">${kv.map(([k, v]) => `<div>${esc(k)}</div><div>${v}</div>`).join("")}</div>
       <p class="note">Lectura automática del color del píxel (≈${esc(S.km_por_pixel)} km/píxel) sobre la imagen de SERVIR; no es lluvia medida en mm. Los mapas NHC son de superficie y no sustituyen al satélite.</p>
       <p class="note"><a href="${esc(S.ir_archivo)}">PNG original IR</a> · <a href="https://www.servir.net/">SERVIR</a></p></div></div>`;
  }

  function renderCape(M) {
    const C = M.cape || [];
    if (!C.length) { $("#s-cape .body").innerHTML = `<p class="err">Sin CAPE (falta ciclo GFS).</p>`; return; }
    const pts = [...new Set(C.map((c) => c.punto))];
    const days = {};
    C.forEach((c) => { const t = ptyDate(c.utc); const d = t.slice(0, 10), hr = +t.slice(11, 13); if (hr < 6 || hr > 18) return; (days[d] = days[d] || {}); const k = c.punto; const cur = days[d][k]; if (!cur || c.cape_max > cur.cape_max) days[d][k] = c; days[d]["_sh_" + k] = Math.max(days[d]["_sh_" + k] || 0, c.shear_kt); if (c.no_recomendable) days[d]._norec = true; });
    let h = `<p class="note">GFS ${esc(fmtCycle(M.gfs_ciclo))}, campos del modelo: SB (superficie), ML (90–0 hPa), 180–0 hPa y MU (255–0 hPa); se usa el máximo de los cuatro. Cizalladura 0–6 km = |viento 500 hPa − viento 10 m|. Rangos: bajo &lt;500 · moderado 500–1500 · alto 1500–2500 · extremo &gt;2500 J/kg. Regla: CAPE &gt;1500 y cizalladura ≥20 kt → hora no recomendable; CAPE &gt;1500 con cizalladura &lt;20 kt → riesgo de tormenta de pulso/tarde, sin descartar. Ciudad 9.00N 79.50W es tierra en el GFS (orog ~61 m). Tabla: máximo 06:00–18:00 PTY por día (después de 120 h el GFS es cada 3 h).</p>
      <div class="scroll"><table><tr><th>Día</th>${pts.map((p) => `<th>${esc(p)}</th>`).join("")}<th>No recomendable</th></tr>`;
    Object.keys(days).sort().forEach((d) => {
      h += `<tr><td>${d.slice(5)}</td>` + pts.map((p) => { const c = days[d][p]; return c ? `<td class="${c.rango}">${n(c.cape_max, 0)} <span class="note">${esc(c.rango)} · ${ptyDate(c.utc).slice(11, 16)} · máx ciz. ${n(days[d]["_sh_" + p])} kt</span></td>` : "<td>—</td>"; }).join("") + `<td>${days[d]._norec ? '<span class="pill no">sí</span>' : '<span class="pill ok">ninguna</span>'}</td></tr>`;
    });
    $("#s-cape .body").innerHTML = h + `</table></div>`;
  }

  function renderWind(M) {
    const D = M.diario_contadora || [], Cu = M.corrientes || [];
    let h = `<p class="note">${esc(M.fuente_gfs || "")}. Celdas GFS: inicio 9.00N 79.50W (la más cercana a Amador; tierra en el GFS), bahía 8.75N 79.50W, medio 8.75N 79.25W, Contadora 8.75N 79.00W. Hs = ola significativa combinada (viento + mar de fondo) de GFS-Wave, no la ola de viento sola del NDFD.</p>`;
    if (D.length) h += `<h3>Contadora por día (GFS ${esc(fmtCycle(M.gfs_ciclo))})</h3><div class="scroll"><table><tr><th>Día</th><th>Viento medio</th><th>Máx</th><th>Racha máx</th><th>Dirección media (de)</th><th>Hs máx</th><th>CAPE agua 06–18 máx</th><th>Paso</th></tr>` +
      D.map((d) => `<tr><td>${esc(d.dia.slice(5))}</td><td>${n(d.viento_medio_kt)} kt</td><td>${n(d.viento_max_kt)} kt</td><td>${n(d.racha_max_kt)} kt</td><td>${n(d.dir_media, 0)}°</td><td>${n(d.hs_max_m, 2)} m</td><td class="${rangeOf(d.cape_agua_max_06_18)}">${n(d.cape_agua_max_06_18, 0)}</td><td>${esc(d.paso)}</td></tr>`).join("") + `</table></div>`;
    else h += `<p class="err">Sin serie GFS.</p>`;
    const R = (M.ruta || []).filter((r) => new Date(r.utc) >= Date.now() - 3600e3).slice(0, 4 * 24);
    if (R.length) {
      const by = {}; R.forEach((r) => { (by[r.utc] = by[r.utc] || {})[r.pt] = r; });
      h += `<h3>Próximas 24 h en la ruta (GFS)</h3><div class="scroll"><table><tr><th>Hora</th><th>Inicio</th><th>Bahía</th><th>Medio</th><th>Contadora</th></tr>` +
        Object.keys(by).sort().map((t) => `<tr><td>${pty(t)}</td>${["start", "bahia", "mid", "contadora"].map((p) => { const r = by[t][p]; return r ? `<td>${n(r.ws)} kt de ${n(r.wd, 0)}° · racha ${n(r.g)} · Hs ${n(r.hs, 2)} m</td>` : "<td>—</td>"; }).join("")}</tr>`).join("") + `</table></div>`;
    }
    if (Cu.length) {
      const by = {}; Cu.forEach((r) => { (by[r.utc] = by[r.utc] || {})[r.pt] = r; });
      h += `<h3>Corriente HYCOM (init ${esc(fmtCycle(M.hycom_init))})</h3><p class="note">${esc(M.fuente_hycom || "")}. Incluye marea. "A lo largo" = componente hacia Contadora: favorable &gt;+0,15 kt · neutra ±0,15 · contraria &lt;−0,15. Una contraria &lt;~1 kt se vence a 7,5 kt.</p><div class="scroll"><table><tr><th>Hora</th><th>Inicio</th><th>Medio</th><th>Contadora</th></tr>` +
        Object.keys(by).sort().map((t) => `<tr><td>${pty(t)}</td>${["start", "mid", "contadora"].map((p) => { const r = by[t][p]; return r ? `<td>${n(r.kt, 2)} kt hacia ${n(r.hacia, 0)}° · a lo largo <b>${n(r.along, 2)}</b></td>` : "<td>—</td>"; }).join("")}</tr>`).join("") + `</table></div>`;
    } else h += `<p class="err">Sin corrientes HYCOM.</p>`;
    $("#s-wind .body").innerHTML = h;
  }

  function renderNHC(L, s) {
    const N = L.nhc || {}, P = L.pmz117 || {};
    const order = ["pyee79", "atlsfc24", "pyee10", "atlsfc72"];
    let h = `<p class="note">Mapas de superficie (presión, vaguadas, bajas, vaguada monzónica, ZCIT). <b>No miden topes de nubes ni celdas</b>: para eso está el satélite SERVIR. Emisión/validez exactas están impresas en cada mapa; aquí se muestra el Last-Modified del servidor.</p><div class="grid">` +
      order.filter((k) => N[k]).map((k) => { const c = N[k]; return `<figure><a href="${esc(c.url)}"><img src="${img(s, c.archivo)}" alt="${esc(c.titulo)}" loading="lazy"></a><figcaption><b>${esc(c.titulo)}</b><br>Last-Modified: ${esc(c.last_modified_pty || c.last_modified || "—")}${c.nueva_emision ? ' <span class="pill new">nueva emisión</span>' : ""}${c.error ? ` <span class="pill no">falló: ${esc(c.error)}</span>` : ""}</figcaption></figure>`; }).join("") + `</div>`;
    h += `<h3>PMZ117 — Este de Panamá y Colombia, incluye el Golfo de Panamá</h3><p class="note">${esc(P.encabezado || "")} · ${esc(P.emitido || "")} · Last-Modified ${esc(P.last_modified || "—")}${P.nueva_emision ? ' <span class="pill new">nueva emisión</span>' : ""} · <a href="${esc(P.pagina || "#")}">NHC OFFPZ8</a></p><p class="note">${esc(P.nota || "")} 5 ft = 1,52 m.</p><pre>${esc(P.texto || "Sin texto PMZ117 en esta corrida.")}</pre>`;
    $("#s-nhc .body").innerHTML = h;
  }

  function renderFcst(M, N) {
    if (!N) { $("#s-fcst .body").innerHTML = `<p class="err">Sin notas de la rutina.</p>`; return; }
    const D = {}; (M.diario_contadora || []).forEach((d) => (D[d.dia] = d));
    let h = `<p class="note">Estado según la rutina de 2 h (${esc(N.actualizado_pty)}). Columna GFS: del ciclo ${esc(fmtCycle(M.gfs_ciclo))}, recalculada por el tablero. No hay lluvia medida en mm.</p>
      <div class="scroll"><table><tr><th>Día</th><th>Pronóstico de Cali</th><th>Estado</th><th>Evidencia</th><th>GFS Contadora</th></tr>` +
      N.pronostico.map((p) => { const d = D[p.dia]; return `<tr><td>${esc(p.etiqueta)}</td><td>${esc(p.cali)}</td><td><b>${esc(p.estado)}</b></td><td>${esc(p.evidencia)}</td><td>${d ? `${n(d.viento_medio_kt)} kt medio de ${n(d.dir_media, 0)}°, máx ${n(d.viento_max_kt)} · CAPE agua ${n(d.cape_agua_max_06_18, 0)}` : '<span class="note">fuera del ciclo</span>'}</td></tr>`; }).join("") + `</table></div>`;
    h += `<h3>Otras afirmaciones</h3><ul>${(N.otras_afirmaciones || []).map((o) => `<li><b>${esc(o.cali)}</b>: ${esc(o.estado)}${o.evidencia ? " — " + esc(o.evidencia) : ""}</li>`).join("")}</ul>`;
    h += `<h3>Observado hoy</h3><p>${esc(N.observado_hoy)}</p>`;
    const V = N.veredicto_22; h += `<h3>Veredicto diario de las 22:00</h3><p>${V ? (typeof V === "string" ? esc(V) : `<b>${esc(V.dia)}: ${esc(V.resultado)}</b>. ${esc(V.texto)}`) : '<span class="note">Aún no hay veredicto registrado.</span>'}</p>`;
    if (N.conflictos) h += `<p class="note">Conflicto: ${esc(N.conflictos)}</p>`;
    $("#s-fcst .body").innerHTML = h;
  }

  function renderSrc(L, M, N) {
    const m = L.modelos || {};
    $("#s-src .body").innerHTML = `<div class="kv">
      <div>Corrida de datos</div><div>${pty(L.actualizado_utc)}</div>
      <div>GFS en uso</div><div>${esc(fmtCycle(M.gfs_ciclo))} (init ${esc(M.gfs_init_pty || "—")}), calculado ${pty(M.gfs_calculado_utc)}${M.gfs_faltantes ? ` · faltaron ${M.gfs_faltantes} archivos` : ""}</div>
      <div>GFS más nuevo en NOMADS</div><div>${esc(m.gfs_mas_nuevo || "—")} (revisado ${pty(m.revisado_utc)})</div>
      <div>HYCOM en uso</div><div>${esc(fmtCycle(M.hycom_init))}, calculado ${pty(M.hycom_calculado_utc)} · más nuevo en servidor: ${esc(fmtCycle(m.hycom_mas_nuevo))}</div>
      <div>Ventana</div><div>${esc(M.ventana_base || "—")} · ${pty(M.ventana_calculada_utc)}</div></div>
      <p class="note">Cada ~15 min: SERVIR IR + GLM, mapas NHC, PMZ117 y comprobación de ciclos. Solo cuando aparece un ciclo GFS/GFS-Wave o una init HYCOM más nueva se vuelven a descargar y calcular viento, ola, corriente, CAPE/cizalladura y la ventana; si no, se mantiene el ciclo anterior y así se indica arriba. GitHub puede retrasar las corridas programadas varios minutos o más. NDFD no se usa aquí. Open-Meteo y Copernicus no se usan. Windy es solo un visor.</p>
      ${N && N.ndfd ? `<p class="note">${esc(N.ndfd)}</p>` : ""}`;
  }

  function tick() {
    const el = document.getElementById("cd"); if (!el) return;
    const left = Math.max(0, nextAt - Date.now()); el.textContent = Math.floor(left / 60000) + ":" + String(Math.floor((left % 60000) / 1000)).padStart(2, "0");
  }
  let nextAt = Date.now() + REFRESH_MS;
  load();
  setInterval(() => { nextAt = Date.now() + REFRESH_MS; load(); }, REFRESH_MS);
  setInterval(tick, 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && Date.now() > nextAt - 60000) { nextAt = Date.now() + REFRESH_MS; load(); } });
})();
