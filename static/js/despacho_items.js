const lineasDespacho = document.querySelector("[data-lineas-despacho]");
const plantillaLineaDespacho = document.getElementById("plantilla-linea-despacho");
const botonAgregarLinea = document.querySelector("[data-agregar-linea-despacho]");

if (lineasDespacho && plantillaLineaDespacho && botonAgregarLinea) {
  function actualizarLineas() {
    const lineas = lineasDespacho.querySelectorAll("[data-linea-despacho]");
    lineas.forEach((linea) => {
      const botonQuitar = linea.querySelector("[data-quitar-linea-despacho]");
      botonQuitar.disabled = lineas.length === 1;
    });
  }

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
