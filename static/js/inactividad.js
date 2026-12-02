// Control visual de inactividad; la autorizacion efectiva se comprueba siempre en el servidor.
(() => {
  "use strict";
  const control = document.getElementById("control-inactividad");
  if (!control) return;
  const token = control.querySelector("[name=csrfmiddlewaretoken]").value;
  const restanteInicial = Number(control.dataset.restante);
  let limite = Number.isFinite(restanteInicial) && restanteInicial > 0
    ? Date.now() + restanteInicial * 1000 : 0;
  let timer;
  let envio;
  let ultimoEnvio = -30000;
  let terminado = false;
  let secuencia = 0;

  // Retira la informacion visible mientras se invalida o verifica una pagina potencialmente vencida.
  function ocultar() { document.documentElement.style.visibility = "hidden"; }
  // Oculta el contenido y reemplaza la URL por el login para no conservar esta pagina como destino inmediato.
  function salir() {
    terminado = true;
    ocultar();
    window.location.replace(control.dataset.login);
  }
  // Consulta o renueva la sesion con tiempo limite; ignora respuestas antiguas que lleguen fuera de orden.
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
  // Acepta interacciones reales y limita la frecuencia de renovacion para no saturar el servidor.
  function actividad(evento) {
    if (!evento.isTrusted || terminado || document.hidden) return;
    if (Date.now() >= limite) { ocultar(); consultar(); return; }
    if (envio) return;
    envio = setTimeout(() => {
      envio = null;
      ultimoEnvio = Date.now();
      consultar(true);
    }, limite - Date.now() <= 30000 ? 0 : Math.max(0, 30000 - (Date.now() - ultimoEnvio)));
  }
  ["pointerdown", "pointermove", "keydown", "scroll", "touchstart"].forEach(
    nombre => document.addEventListener(nombre, actividad, {passive: true})
  );
  // El sondeo sincroniza pestanas sin mantener viva una sesion inactiva.
  setInterval(() => { if (!document.hidden) consultar(); }, 60000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      if (Date.now() >= limite) ocultar();
      consultar();
    }
  });
  window.addEventListener("pageshow", evento => {
    if (evento.persisted) { ocultar(); consultar(); }
  });
  // El HTML normal ya paso la validacion del servidor: no ocultarlo ni duplicar consultas.
  if (limite > Date.now()) {
    timer = setTimeout(() => { ocultar(); consultar(); }, limite - Date.now());
  } else {
    ocultar();
    consultar();
  }
})();
