// Gestion de las filas de articulos del despacho antes de enviarlas a Django.
const lineasDespacho = document.querySelector("[data-lineas-despacho]");
const plantillaLineaDespacho = document.getElementById("plantilla-linea-despacho");
const botonAgregarLinea = document.querySelector("[data-agregar-linea-despacho]");

if (lineasDespacho && plantillaLineaDespacho && botonAgregarLinea) {
  // Actualiza numeracion y botones para que el formulario mantenga sus filas coherentes.
  function actualizarLineas() {
    const lineas = lineasDespacho.querySelectorAll("[data-linea-despacho]");
    lineas.forEach((linea) => {
      const botonQuitar = linea.querySelector("[data-quitar-linea-despacho]");
      botonQuitar.disabled = lineas.length === 1;
    });
  }

  // Inserta una fila desde la plantilla y actualiza los controles de las lineas del formulario.
  function agregarLinea() {
    lineasDespacho.append(plantillaLineaDespacho.content.cloneNode(true));
    actualizarLineas();
  }

  botonAgregarLinea.addEventListener("click", agregarLinea);
  lineasDespacho.addEventListener("click", (evento) => {
    if (!evento.target.closest("[data-quitar-linea-despacho]")) return;
    evento.target.closest("[data-linea-despacho]").remove();
    actualizarLineas();
  });

  agregarLinea();
}
