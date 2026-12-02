const {test} = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const codigo = fs.readFileSync("static/js/inactividad.js", "utf8");

async function entorno(restanteInicial) {
  let ahora = 0, siguiente = 0;
  const timers = new Map(), eventos = {}, peticiones = [];
  const estado = {status: 200, restante: 900, destino: null};
  const documento = {
    hidden: false, documentElement: {style: {}},
    getElementById: () => ({dataset: {restante: restanteInicial, url: "/sesion/actividad/", login: "/?sesion=expirada"}, querySelector: () => ({value: "csrf"})}),
    addEventListener: (tipo, fn) => {eventos[tipo] = fn;},
  };
  vm.runInNewContext(codigo, {
    document: documento,
    window: {location: {replace: url => {estado.destino = url;}}, addEventListener: (tipo, fn) => {eventos[tipo] = fn;}},
    Date: {now: () => ahora}, AbortController,
    setTimeout: (fn, ms) => {timers.set(++siguiente, {fn, fin: ahora + ms}); return siguiente;},
    clearTimeout: id => timers.delete(id), setInterval: () => {},
    fetch: async (_, opciones) => {
      peticiones.push(opciones);
      return {status: estado.status, ok: estado.status === 200, json: async () => ({expirada: estado.status === 401, restante: estado.restante})};
    },
  });
  const resolver = async () => {for (let i=0; i<8; i++) await Promise.resolve();};
  await resolver();
  async function avanzar(ms) {
    ahora += ms;
    for (const [id, timer] of [...timers]) {
      if (timer.fin <= ahora) {timers.delete(id); timer.fn();}
    }
    await resolver();
  }
  return {estado, documento, eventos, peticiones, avanzar, resolver};
}

test("oculta y redirige al vencer sin interaccion", async () => {
  const e = await entorno();
  assert.equal(e.documento.documentElement.style.visibility, "");
  e.estado.status = 401;
  await e.avanzar(900000);
  assert.equal(e.documento.documentElement.style.visibility, "hidden");
  assert.equal(e.estado.destino, "/?sesion=expirada");
  assert.ok(e.peticiones.every(p => p.method === "GET"));
});

test("solo actividad real renueva mediante POST con CSRF", async () => {
  const e = await entorno();
  e.eventos.keydown({isTrusted: false});
  await e.avanzar(6000);
  assert.equal(e.peticiones.length, 1);
  e.eventos.keydown({isTrusted: true});
  await e.avanzar(1);
  assert.equal(e.peticiones.at(-1).method, "POST");
  assert.equal(e.peticiones.at(-1).headers["X-CSRFToken"], "csrf");
});

test("otra pestana activa conserva la sesion al consultar sin renovarla", async () => {
  const e = await entorno();
  e.estado.restante = 600;
  await e.avanzar(900000);
  assert.equal(e.estado.destino, null);
  assert.equal(e.documento.documentElement.style.visibility, "");
  assert.equal(e.peticiones.at(-1).method, "GET");
});


test("HTML validado aparece sin esperar otra solicitud de red", async () => {
  const e = await entorno("899");
  assert.notEqual(e.documento.documentElement.style.visibility, "hidden");
  assert.equal(e.peticiones.length, 0);
  e.eventos.pageshow({persisted: false});
  await e.resolver();
  assert.equal(e.peticiones.length, 0);
  e.estado.status = 401;
  await e.avanzar(899000);
  assert.equal(e.documento.documentElement.style.visibility, "hidden");
  assert.equal(e.estado.destino, "/?sesion=expirada");
});

test("pagina restaurada desde historial se valida antes de mostrarse", async () => {
  const e = await entorno("899");
  e.eventos.pageshow({persisted: true});
  assert.equal(e.documento.documentElement.style.visibility, "hidden");
  await e.resolver();
  assert.equal(e.peticiones.length, 1);
  assert.equal(e.documento.documentElement.style.visibility, "");
});
