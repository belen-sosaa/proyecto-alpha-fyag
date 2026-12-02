// Sugerencias del catalogo con cancelacion de consultas y navegacion por teclado.
(() => {
  const form = document.querySelector("[data-autocompletar-url]");
  const input = form?.querySelector("#q");
  const resultados = form?.querySelector("#catalogo-sugerencias");
  if (!form || !input || !resultados) return;

  let temporizador;
  let controlador;
  let opciones = [];
  let indiceActivo = -1;

  // Cancela la consulta anterior y limpia el estado visible y accesible de las sugerencias.
  const cerrar = () => {
    if (controlador) controlador.abort();
    controlador = null;
    resultados.hidden = true;
    resultados.replaceChildren();
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    opciones = [];
    indiceActivo = -1;
  };

  // Mueve la seleccion de teclado y comunica la opcion activa a las tecnologias de asistencia.
  const establecerActivo = (indice) => {
    if (!opciones.length) return;
    indiceActivo = (indice + opciones.length) % opciones.length;
    opciones.forEach((opcion, posicion) => {
      const activo = posicion === indiceActivo;
      opcion.setAttribute("aria-selected", String(activo));
      if (activo) {
        input.setAttribute("aria-activedescendant", opcion.id);
        opcion.scrollIntoView({ block: "nearest" });
      }
    });
  };

  // Muestra el estado de la busqueda sin convertirlo en una opcion seleccionable.
  const mostrarMensaje = (mensaje) => {
    const elemento = document.createElement("div");
    elemento.className = "catalogo-sugerencia";
    elemento.setAttribute("role", "option");
    elemento.setAttribute("aria-disabled", "true");
    elemento.textContent = mensaje;
    resultados.replaceChildren(elemento);
    resultados.hidden = false;
    input.setAttribute("aria-expanded", "true");
    opciones = [];
    indiceActivo = -1;
  };

  // Construye enlaces de sugerencias usando texto seguro y los datos devueltos por la API.
  const mostrarResultados = (articulos) => {
    if (!articulos.length) {
      mostrarMensaje("No se encontraron coincidencias.");
      return;
    }

    const fragmento = document.createDocumentFragment();
    opciones = articulos.map((articulo, indice) => {
      const enlace = document.createElement("a");
      enlace.id = `catalogo-opcion-${articulo.id}`;
      enlace.className = "catalogo-sugerencia";
      enlace.href = articulo.url;
      enlace.setAttribute("role", "option");
      enlace.setAttribute("aria-selected", "false");

      const titulo = document.createElement("span");
      titulo.textContent = `${articulo.sku} — ${articulo.descripcion}`;
      enlace.append(titulo);
      const detalle = document.createElement("small");
      detalle.textContent =
        `Código: ${articulo.codigo_barras || "—"} · ` +
        `Disponible: ${articulo.stock_disponible} ${articulo.unidad_medida}`;
      enlace.append(detalle);
      fragmento.append(enlace);
      return enlace;
    });
    resultados.replaceChildren(fragmento);
    resultados.hidden = false;
    input.setAttribute("aria-expanded", "true");
  };

  // Cancela solicitudes anteriores y descarta respuestas que ya no coinciden con el texto actual.
  const buscar = async (consulta) => {
    if (controlador) controlador.abort();
    controlador = new AbortController();
    const url = new URL(form.dataset.autocompletarUrl, window.location.origin);
    url.searchParams.set("q", consulta);
    try {
      const respuesta = await fetch(url, {
        headers: { Accept: "application/json" },
        signal: controlador.signal,
      });
      if (!respuesta.ok) throw new Error(`La búsqueda respondió ${respuesta.status}.`);
      const datos = await respuesta.json();
      if (input.value.trim() !== consulta) return;
      mostrarResultados(Array.isArray(datos.results) ? datos.results : []);
    } catch (error) {
      if (error.name === "AbortError") return;
      if (input.value.trim() !== consulta) return;
      mostrarMensaje("No fue posible cargar las sugerencias. Intenta nuevamente.");
    }
  };

  input.addEventListener("input", () => {
    window.clearTimeout(temporizador);
    if (controlador) controlador.abort();
    const consulta = input.value.trim();
    if (!consulta) {
      cerrar();
      return;
    }
    temporizador = window.setTimeout(() => buscar(consulta), 220);
  });

  input.addEventListener("keydown", (evento) => {
    if (evento.key === "ArrowDown" && !resultados.hidden) {
      evento.preventDefault();
      establecerActivo(indiceActivo + 1);
    } else if (evento.key === "ArrowUp" && !resultados.hidden) {
      evento.preventDefault();
      establecerActivo(indiceActivo < 0 ? opciones.length - 1 : indiceActivo - 1);
    } else if (evento.key === "Enter" && indiceActivo >= 0) {
      evento.preventDefault();
      opciones[indiceActivo].click();
    } else if (evento.key === "Escape") {
      cerrar();
    }
  });

  resultados.addEventListener("pointerdown", (evento) => {
    if (evento.target.closest("a")) evento.preventDefault();
  });
  input.addEventListener("blur", () => {
    window.setTimeout(() => {
      cerrar();
    }, 120);
  });
})();
