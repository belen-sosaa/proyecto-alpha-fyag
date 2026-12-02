(() => {
  "use strict";
  const control = document.getElementById("control-inactividad");
  if (!control) return;
  const token = control.querySelector("[name=csrfmiddlewaretoken]").value;
  let limite = 0;
  let timer;
  let envio;
  let ultimoEnvio = 0;
  let terminado = false;
  let secuencia = 0;

  function ocultar() { document.documentElement.style.visibility = "hidden"; }
  function salir() {
    terminado = true;
    ocultar();
    window.location.replace(control.dataset.login);
  }
  async function consultar(renovar = false) {
    if (terminado) return;
    const orden = ++secuencia;
    const inicio = Date.now();
    const abortar = new AbortController();
    const espera = setTimeout(() => abortar.abort(), 5000);
    try {
      const respuesta = await fetch(control.dataset.url, {
        method: renovar ? "POST" : "GET",
        credentials: "same-origin", cache: "no-store", signal: abortar.signal,
        headers: renovar ? {"X-CSRFToken": token} : {},
      });
      if (respuesta.status === 401) { salir(); return; }
      if (!respuesta.ok) throw new Error("No se pudo validar la sesion");
      const datos = await respuesta.json();
      if (datos.expirada) { salir(); return; }
      if (orden !== secuencia || terminado) return;
      // Descuenta el viaje de red para no mostrar datos mas alla del plazo.
      limite = inicio + datos.restante * 1000;
      clearTimeout(timer);
      if (limite <= Date.now()) { salir(); return; }
      document.documentElement.style.visibility = "";
      timer = setTimeout(() => { ocultar(); consultar(); }, limite - Date.now());
    } catch (_) {
      if (Date.now() >= limite) salir();
    } finally { clearTimeout(espera); }
  }
  function actividad(evento) {
    if (!evento.isTrusted || terminado || document.hidden) return;
    if (Date.now() >= limite) { ocultar(); consultar(); return; }
    if (envio) return;
    envio = setTimeout(() => {
      envio = null;
      ultimoEnvio = Date.now();
      consultar(true);
    }, Math.max(0, 5000 - (Date.now() - ultimoEnvio)));
  }
  ["pointerdown", "pointermove", "keydown", "scroll", "touchstart"].forEach(
    nombre => document.addEventListener(nombre, actividad, {passive: true})
  );
  // El sondeo sincroniza pestanas sin mantener viva una sesion inactiva.
  setInterval(() => consultar(), 15000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) { ocultar(); consultar(); }
  });
  window.addEventListener("pageshow", () => { ocultar(); consultar(); });
  ocultar();
  consultar();
})();
