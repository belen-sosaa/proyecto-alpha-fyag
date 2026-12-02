// Vista previa de importes y gestion de lineas; los calculos definitivos se validan en el servidor.
(() => {
  const form = document.getElementById("form-compra");
  if (!form) return;

  const lineas = form.querySelector("[data-lineas-compra]");
  const plantilla = document.getElementById("plantilla-linea-compra");
  const botonAgregar = form.querySelector("[data-agregar-linea]");
  const resumen = form.querySelector("[data-tasa-iva]");
  const descuentoCabecera = form.querySelector('[name="descuentos_generales"]');
  const camposImporte = {
    neto: form.querySelector('[data-importe="neto"]'),
    iva: form.querySelector('[data-importe="iva"]'),
    total: form.querySelector('[data-importe="total"]'),
  };
  const cantidadFormularios = form.querySelector('[name$="-TOTAL_FORMS"]');
  const maxLineas = Number(form.querySelector('[name$="-MAX_NUM_FORMS"]')?.value || 50);
  const factorPorcentual = 10000n;
  const formatoMoneda = new Intl.NumberFormat("es-CL", {
    style: "currency",
    currency: "CLP",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const formatoPorcentaje = new Intl.NumberFormat("es-CL", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 2,
  });

  if (!lineas || !plantilla || !cantidadFormularios || !resumen) return;

  const redondearDivision = (numerador, denominador) =>
    (numerador + denominador / 2n) / denominador;

  // Convierte el texto del campo a la escala usada por los calculos monetarios del resumen.
  const leerDecimal = (campo, escala) => {
    if (!campo || campo.value === "") return 0n;
    const valor = Number(campo.value);
    if (!Number.isFinite(valor) || valor < 0 || !campo.validity.valid) return null;
    return BigInt(Math.round(valor * escala));
  };

  const elementoLinea = (linea, sufijo) =>
    linea.querySelector(`[name$="-${sufijo}"]`);

  // Aplica descuentos de la linea y prepara importes para el resumen previo al guardado.
  const calcularLinea = (linea) => {
    const articulo = elementoLinea(linea, "articulo_id");
    const cantidad = elementoLinea(linea, "cantidad");
    const precio = elementoLinea(linea, "precio_unitario_neto");
    const precioLista = elementoLinea(linea, "precio_lista");
    const camposDescuento = ["descuento_1", "descuento_2", "descuento_3"]
      .map((nombre) => elementoLinea(linea, nombre));
    const campos = [articulo, cantidad, precio, precioLista, ...camposDescuento];
    const tieneDatos = campos.some((campo) => campo && campo.value !== "");

    if (!tieneDatos || !articulo || !articulo.value) {
      return { linea, vacia: true, base: 0n, cantidad: 0n };
    }

    const tipo = form.querySelector('[name="tipo_documento"]')?.value;
    const esGuia = tipo === "GUIA_DESPACHO";
    if (!cantidad || !precio || !cantidad.value || (!precio.value && !esGuia)) return null;
    const unidades = leerDecimal(cantidad, 1);
    const precioCentavos = leerDecimal(precio, 100);
    if (unidades === null || precioCentavos === null || unidades <= 0n) return null;

    let numerador = precioCentavos;
    let denominador = 1n;
    for (const campo of camposDescuento) {
      const porcentaje = leerDecimal(campo, 100);
      if (porcentaje === null || porcentaje > factorPorcentual) return null;
      numerador *= factorPorcentual - porcentaje;
      denominador *= factorPorcentual;
    }

    const costoUnitarioCentavos = redondearDivision(numerador, denominador);
    return {
      linea,
      vacia: false,
      base: costoUnitarioCentavos * unidades,
      cantidad: unidades,
      articulo,
      precioLista,
    };
  };

  // Prorratea el descuento general y asigna los residuos para conservar el total monetario.
  const distribuirDescuento = (montos, descuento) => {
    const baseTotal = montos.reduce((total, monto) => total + monto, 0n);
    if (baseTotal === 0n || descuento === 0n) return montos;

    const asignaciones = montos.map((monto, indice) => {
      const numerador = descuento * monto;
      return {
        indice,
        monto: numerador / baseTotal,
        resto: numerador % baseTotal,
      };
    });
    let restante = descuento - asignaciones.reduce((total, item) => total + item.monto, 0n);
    const prioridad = [...asignaciones].sort((a, b) => {
      if (a.resto === b.resto) return a.indice - b.indice;
      return a.resto > b.resto ? -1 : 1;
    });
    for (const item of prioridad) {
      if (restante <= 0n) break;
      asignaciones[item.indice].monto += 1n;
      restante -= 1n;
    }

    return asignaciones.map((item) => montos[item.indice] - item.monto);
  };

  // Compara precio propuesto y costo calculado para mostrar el margen orientativo.
  const actualizarMargen = (datos, netoLinea) => {
    const salida = datos.linea.querySelector("[data-variacion-margen]");
    if (!salida) return;
    const tipo = form.querySelector('[name="tipo_documento"]')?.value;
    if (datos.vacia || netoLinea === null || tipo === "GUIA_DESPACHO" || tipo === "NOTA_CREDITO") {
      salida.textContent = "";
      return;
    }

    const opcion = datos.articulo.selectedOptions[0];
    const costoAnterior = Number(opcion?.dataset.costoPromedio || 0);
    const precioPropuesto = datos.precioLista?.value
      ? Number(datos.precioLista.value)
      : Number(opcion?.dataset.precioLista || 0);
    const nuevoCosto = Number(netoLinea) / Number(datos.cantidad) / 100;
    if (!Number.isFinite(precioPropuesto) || precioPropuesto <= 0) {
      salida.textContent = "Variación de margen no disponible: indique un precio de lista.";
      return;
    }

    const margenNuevo = ((precioPropuesto - nuevoCosto) / precioPropuesto) * 100;
    if (costoAnterior <= 0) {
      salida.textContent = `Margen estimado: ${formatoPorcentaje.format(margenNuevo)} % · sin PMP previo para comparar.`;
      return;
    }

    const margenAnterior = ((precioPropuesto - costoAnterior) / precioPropuesto) * 100;
    const variacion = margenNuevo - margenAnterior;
    const signo = variacion > 0 ? "+" : "";
    salida.textContent =
      `Margen estimado: ${formatoPorcentaje.format(margenNuevo)} % · ` +
      `variación respecto al PMP anterior: ${signo}${formatoPorcentaje.format(variacion)} pp.`;
  };

  // Recalcula los importes mostrados; el servidor vuelve a validar los valores al guardar.
  const actualizarResumen = () => {
    descuentoCabecera?.setCustomValidity("");
    const lineasCalculadas = [...lineas.querySelectorAll("[data-linea-compra]")];
    const datosLineas = lineasCalculadas.map(calcularLinea);
    const hayDatos = datosLineas.some((datos) => datos && !datos.vacia);
    if (!hayDatos || datosLineas.some((datos) => datos === null)) {
      resumen.hidden = true;
      datosLineas.forEach((datos) => {
        if (datos) actualizarMargen(datos, null);
      });
      return;
    }

    const subtotal = datosLineas.reduce((total, datos) => total + datos.base, 0n);
    const descuento = leerDecimal(descuentoCabecera, 100);
    if (descuento === null || descuento > subtotal) {
      if (descuento !== null && descuentoCabecera) {
        descuentoCabecera.setCustomValidity("El descuento de cabecera no puede superar el subtotal neto.");
      }
      resumen.hidden = true;
      datosLineas.forEach((datos) => actualizarMargen(datos, null));
      return;
    }

    const netos = distribuirDescuento(datosLineas.map((datos) => datos.base), descuento);
    const tipo = form.querySelector('[name="tipo_documento"]')?.value;
    const tasaIvaValor = tipo === "GUIA_DESPACHO" ? 0 : Number(resumen.dataset.tasaIva);
    if (!Number.isFinite(tasaIvaValor) || tasaIvaValor < 0) {
      resumen.hidden = true;
      return;
    }
    const tasaIva = BigInt(Math.round(tasaIvaValor * Number(factorPorcentual)));
    const netoTotal = netos.reduce((total, monto) => total + monto, 0n);
    const iva = redondearDivision(netoTotal * tasaIva, factorPorcentual);
    const total = netoTotal + iva;
    const esNotaCredito = tipo === "NOTA_CREDITO";

    const mostrarImporte = (centavos) =>
      `${esNotaCredito && centavos !== 0n ? "−" : ""}${formatoMoneda.format(Number(centavos) / 100)}`;
    camposImporte.neto.textContent = mostrarImporte(netoTotal);
    camposImporte.iva.textContent = mostrarImporte(iva);
    camposImporte.total.textContent = mostrarImporte(total);
    resumen.hidden = false;
    datosLineas.forEach((datos, indice) => actualizarMargen(datos, netos[indice]));
  };

  // Habilita los campos pertinentes al tipo de documento sin reutilizar datos incompatibles.
  const ajustarCamposDocumento = () => {
    const tipo = form.querySelector('[name="tipo_documento"]')?.value;
    const origen = form.querySelector("[data-origen-compra]");
    const campoOrigen = origen?.querySelector("select");
    const camposPrecioLista = form.querySelectorAll("[data-precio-lista]");
    const origenVisible = tipo !== "GUIA_DESPACHO" && tipo !== "BOLETA";
    if (origen) origen.hidden = !origenVisible;
    if (campoOrigen) {
      campoOrigen.disabled = !origenVisible;
      campoOrigen.required = tipo === "NOTA_CREDITO";
    }
    camposPrecioLista.forEach((contenedor) => {
      contenedor.hidden = tipo !== "FACTURA";
      const campo = contenedor.querySelector("input");
      if (campo) campo.disabled = contenedor.hidden;
    });
    actualizarResumen();
  };

  // Actualiza indices, identificadores y contador de formularios para que Django reciba las filas correctas.
  const renumerarLineas = () => {
    const filas = [...lineas.querySelectorAll("[data-linea-compra]")];
    cantidadFormularios.value = String(filas.length);
    if (botonAgregar) botonAgregar.disabled = filas.length >= maxLineas;
    filas.forEach((fila, indice) => {
      const leyenda = fila.querySelector("legend");
      if (leyenda) leyenda.textContent = `Artículo ${indice + 1}`;
      const botonQuitar = fila.querySelector("[data-quitar-linea]");
      if (botonQuitar) botonQuitar.hidden = filas.length <= 1;
      fila.querySelectorAll("[id], [name], [for], [aria-describedby]").forEach((campo) => {
        ["id", "name", "for", "aria-describedby"].forEach((atributo) => {
          const valor = campo.getAttribute(atributo);
          if (valor) {
            campo.setAttribute(
              atributo,
              valor.replace(/detalles-(\d+|__prefix__)-/g, `detalles-${indice}-`),
            );
          }
        });
      });
    });
  };

  // Inserta una fila desde la plantilla y actualiza los controles de las lineas del formulario.
  const agregarLinea = () => {
    if (lineas.querySelectorAll("[data-linea-compra]").length >= maxLineas) return;
    const indice = Number(cantidadFormularios.value);
    const fragmento = plantilla.content.cloneNode(true);
    fragmento.querySelectorAll("[id], [name], [for], [aria-describedby]").forEach((campo) => {
      ["id", "name", "for", "aria-describedby"].forEach((atributo) => {
        const valor = campo.getAttribute(atributo);
        if (valor) campo.setAttribute(atributo, valor.replace(/__prefix__/g, String(indice)));
      });
    });
    lineas.append(fragmento);
    renumerarLineas();
    ajustarCamposDocumento();
    lineas.lastElementChild.querySelector("select")?.focus();
  };

  lineas.addEventListener("click", (evento) => {
    const boton = evento.target.closest("[data-quitar-linea]");
    if (!boton) return;
    const fila = boton.closest("[data-linea-compra]");
    if (!fila) return;
    fila.remove();
    renumerarLineas();
    ajustarCamposDocumento();
    botonAgregar?.focus();
  });

  botonAgregar?.addEventListener("click", agregarLinea);
  form.addEventListener("input", actualizarResumen);
  form.addEventListener("change", (evento) => {
    if (evento.target.matches('[name="tipo_documento"]')) ajustarCamposDocumento();
    else actualizarResumen();
  });

  renumerarLineas();
  if (botonAgregar) botonAgregar.hidden = false;
  ajustarCamposDocumento();
})();
