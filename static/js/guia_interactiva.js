// Recorridos de ayuda adaptados a los controles visibles y al modulo del usuario.
(() => {
  const app = document.querySelector(".panel-operativo[data-guia-module]");
  if (!app) return;

  const storageKey = "fyag-tour-v1-done";
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  // Crea elementos de la guia y asigna texto sin interpretarlo como HTML.
  function makeElement(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text) element.textContent = text;
    return element;
  }

  // Descarta controles ocultos, deshabilitados o fuera del flujo visible antes de guiarlos.
  function isVisible(element) {
    if (!(element instanceof HTMLElement) || !element.isConnected) return false;
    if (
      element.matches(":disabled, [aria-disabled='true']") ||
      element.closest("[inert], [aria-disabled='true'], fieldset:disabled")
    ) return false;
    for (let current = element; current; current = current.parentElement) {
      if (
        current.hidden ||
        current.hasAttribute("inert") ||
        current.getAttribute("aria-hidden") === "true"
      ) return false;
      const style = window.getComputedStyle(current);
      if (
        style.display === "none" ||
        style.visibility === "hidden" ||
        style.visibility === "collapse" ||
        Number(style.opacity) === 0
      ) {
        return false;
      }
    }
    const bounds = element.getBoundingClientRect();
    return bounds.width > 0 && bounds.height > 0;
  }

  const dialog = makeElement("dialog", "guia-dialog");
  dialog.id = "guia-interactiva";
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.setAttribute("aria-labelledby", "guia-titulo-paso");
  dialog.tabIndex = -1;

  const overlay = makeElement("div", "guia-overlay");
  overlay.setAttribute("aria-hidden", "true");
  const backdrop = makeElement("div", "guia-velo");
  backdrop.hidden = true;
  const spotlight = makeElement("div", "guia-spotlight");
  const neonFrame = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  neonFrame.classList.add("guia-neon-frame");
  neonFrame.setAttribute("aria-hidden", "true");
  neonFrame.setAttribute("preserveAspectRatio", "none");
  const neonOutline = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  neonOutline.classList.add("guia-neon-outline");
  neonFrame.append(neonOutline);
  spotlight.append(neonFrame);
  overlay.append(backdrop, spotlight);
  dialog.append(overlay);

  const card = makeElement("section", "guia-tarjeta");
  const header = makeElement("header", "guia-tarjeta__cabecera");
  const headerText = makeElement("div", "guia-tarjeta__cabecera-texto");
  const label = makeElement("p", "guia-etiqueta");
  const counter = makeElement("p", "guia-contador");
  headerText.append(label, counter);
  const skipButton = makeElement("button", "guia-omitir", "Omitir guía");
  skipButton.type = "button";
  header.append(headerText, skipButton);

  const progress = makeElement("div", "guia-progreso");
  progress.setAttribute("role", "progressbar");
  progress.setAttribute("aria-label", "Progreso del recorrido");
  const progressBar = makeElement("span", "guia-progreso__avance");
  progress.append(progressBar);

  const heading = makeElement("h2", "guia-titulo-paso");
  heading.id = "guia-titulo-paso";
  heading.tabIndex = -1;
  const description = makeElement("p", "guia-descripcion");
  const recommendation = makeElement("p", "guia-recomendacion");
  const recommendationLabel = makeElement("strong", "", "Recomendación práctica: ");
  recommendation.append(recommendationLabel);
  const recommendationText = makeElement("span");
  recommendation.append(recommendationText);

  const footer = makeElement("footer", "guia-tarjeta__acciones");
  const previousButton = makeElement("button", "guia-anterior", "Anterior");
  previousButton.type = "button";
  const nextButton = makeElement("button", "guia-siguiente", "Siguiente");
  nextButton.type = "button";
  footer.append(previousButton, nextButton);
  card.append(header, progress, heading, description, recommendation, footer);
  dialog.append(card);
  document.body.append(dialog);

  const generalSteps = [
    {
      target: ".cabecera-operativa h1",
      title: "Tu espacio de trabajo",
      description: "Identifica esta vista. Usa «? Guía» para repetir el recorrido.",
    },
    {
      target: '[aria-label="Resumen de inventario"], .tarjetas-detalle-inicio',
      title: "Resumen y métricas",
      description: "Revisa existencias, niveles de stock y alertas de tu rol.",
      recommendation: "Prioriza el stock crítico y las alertas.",
      showRecommendation: true,
    },
  ];

  const contextualSteps = {
    inicio: [
      {
        target: '[aria-label="Resumen de inventario"]',
        title: "Indicadores principales",
        description: "Consulta totales de inventario y niveles de stock.",
        recommendation: "Prioriza los niveles críticos al reponer.",
      },
      {
        target: ".tarjetas-detalle-inicio",
        title: "Resumen de actividad",
        description: "Consulta distribución, alertas y actividad habilitada para tu rol.",
        recommendation: "Abre una tarjeta para ver su detalle.",
      },
      {
        target: "[data-guia-alertas-stock]",
        title: "Alertas de stock",
        description: "Revisa los insumos bajo sus niveles mínimos.",
        recommendation: "Confirma disponibilidad antes de mover stock.",
      },
    ],
    bodega: [
      {
        target: ".operaciones-bodega",
        title: "Operaciones de bodega",
        description: "Accede a las operaciones permitidas para tu rol.",
        recommendation: "Confirma insumo y cantidad antes de registrar.",
      },
      {
        target: "#conteos-fisicos",
        title: "Conteos físicos",
        description: "Consulta el último conteo y abre su historial.",
        recommendation: "Anota las diferencias con claridad.",
      },
      {
        target: "#existencias",
        title: "Catálogo y existencias",
        description: "Busca insumos por categoría, SKU, código o ubicación.",
        recommendation: "Usa el Catálogo completo para altas y gestión.",
      },
    ],
    despacho: [
      {
        target: ".despacho-formulario-cabecera",
        title: "Preparar un despacho",
        description: "Selecciona la obra, el insumo y la cantidad.",
        recommendation: "Confirma destino y stock antes de enviar.",
      },
      {
        target: "[data-abrir-lector]",
        title: "Escáner de artículos",
        description: "Escanea el código para identificar un insumo.",
        recommendation: "Verifica el insumo antes de continuar.",
      },
      {
        target: ".despacho-registros",
        title: "Despachos recientes",
        description: "Revisa los despachos y sus recepciones.",
        recommendation: "Comprueba el estado antes de dar seguimiento.",
      },
    ],
    catalogo: [
      {
        target: ".inventario-filtros",
        title: "Filtros del catálogo",
        description: "Combina búsqueda y categoría para filtrar insumos.",
        recommendation: "Busca por SKU, descripción o código.",
      },
      {
        target: "#q",
        title: "Autocompletado en vivo",
        description: "Elige una coincidencia para abrir su ficha.",
        recommendation: "Navega las sugerencias con teclado o mouse.",
      },
      {
        target: "[data-abrir-lector]",
        title: "Escáner de códigos",
        description: "Escanea códigos al crear un insumo.",
        recommendation: "Verifica el código antes de guardar.",
      },
      {
        target: ".inventario-tabla",
        title: "Resultados de inventario",
        description: "Consulta existencias y acciones permitidas para tu rol.",
        recommendation: "Revisa ubicación y stock antes de operar.",
      },
    ],
    compras: [
      {
        target: "#form-compra",
        title: "Registro de compras",
        description: "Registra documentos y sus insumos.",
        recommendation: "Elige primero el tipo de documento.",
      },
      {
        target: '#form-compra [name="tipo_documento"]',
        title: "Factura, boleta y guía",
        description: "El documento define el flujo de registro.",
        recommendation: "Confirma el tipo antes de guardar.",
      },
      {
        target: '#form-compra [name="descuentos_generales"]',
        title: "Descuentos de cabecera",
        description: "El descuento general se distribuye entre las líneas.",
        recommendation: "Ingresa el total una sola vez.",
      },
      {
        target: "[data-variacion-margen]",
        title: "Variación de margen",
        description: "Compara el margen con el nuevo costo.",
        recommendation: "Revisa la variación antes de guardar.",
      },
      {
        target: "[data-importe='total']",
        title: "Resumen de importes",
        description: "Revisa neto, IVA y total calculados.",
        recommendation: "Compáralos con el respaldo de compra.",
      },
    ],
    reportes: [
      {
        target: ".tarjetas-reportes",
        title: "Centro de reportes",
        description: "Elige un reporte habilitado para tu rol.",
        recommendation: "Abre el tipo de análisis que necesitas.",
      },
      {
        target: ".inventario-filtros",
        title: "Filtros del reporte",
        description: "Ajusta los filtros antes de consultar.",
        recommendation: "Acota las fechas para enfocar resultados.",
      },
      {
        target: ".inventario-herramientas",
        title: "Exportar resultados",
        description: "Descarga los resultados filtrados en Excel o PDF.",
        recommendation: "Verifica los filtros antes de exportar.",
      },
      {
        target: ".tabla-desplazable",
        title: "Vista HTML",
        description: "Consulta los resultados en la tabla.",
        recommendation: "Desplázate horizontalmente si hace falta.",
      },
    ],
  };

  // Identifica el modulo actual para seleccionar las instrucciones contextuales pertinentes.
  function getModule() {
    const module = app.dataset.guiaModule;
    if (module) return module;
    const path = window.location.pathname;
    if (path.startsWith("/catalogo")) return "catalogo";
    if (path.startsWith("/despachos")) return "despacho";
    if (path.startsWith("/compras")) return "compras";
    if (path.startsWith("/reportes")) return "reportes";
    if (path.startsWith("/bodega")) return "bodega";
    if (path === "/inicio/") return "inicio";
    return "";
  }

  // Resuelve selectores de los pasos y conserva los destinos disponibles en esta pantalla.
  function resolveSteps(steps) {
    return steps
      .map((step) => ({
        ...step,
        element: typeof step.target === "string"
          ? document.querySelector(step.target)
          : step.target,
      }))
      .filter((step) => isVisible(step.element));
  }

  // Ordena la guia segun la posicion real de los controles en el documento.
  function orderStepsByDocumentPosition(steps) {
    return steps
      .map((step) => ({
        ...step,
        element: typeof step.target === "string"
          ? document.querySelector(step.target)
          : step.target,
      }))
      .filter((step) => isVisible(step.element))
      .sort((left, right) => {
        if (left.element === right.element) return 0;
        const position = left.element.compareDocumentPosition(right.element);
        if (position & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
        if (position & Node.DOCUMENT_POSITION_PRECEDING) return 1;
        return 0;
      });
  }

  // Prepara el recorrido general con los accesos que existen para el usuario actual.
  function getGeneralSteps() {
    const steps = generalSteps.slice();
    steps.push(
      {
        target: ".menu-operativo .modulos-operativos",
        title: "Módulos habilitados",
        description: "El menú muestra solo módulos autorizados.",
        recommendation: "Abre aquí las tareas de tu rol.",
        showRecommendation: true,
      },
      {
        target: "[data-theme-toggle]",
        title: "Tema de la interfaz",
        description: "Alterna Claro y Oscuro; tu preferencia se guarda.",
      },
      {
        target: "[data-abrir-perfil]",
        title: "Perfil y rendimiento",
        description: "En Perfil cambias foto, tema y rendimiento; usa Aplicar cambios o Demostrar guía.",
        recommendation: "Desactiva el desenfoque o pausa animaciones.",
        showRecommendation: true,
      },
    );
    return steps;
  }

  // Selecciona los pasos propios del modulo que se esta mostrando.
  function getContextualSteps() {
    const module = getModule();
    const title = app.dataset.guiaTitle || module || "esta pantalla";
    const moduleSteps = orderStepsByDocumentPosition(contextualSteps[module] || []);
    return [
      {
        target: ".cabecera-operativa h1",
        title: `Guía de ${title}`,
        description: `Controles principales de ${title}.`,
        recommendation: "Sigue los pasos de arriba hacia abajo.",
      },
      ...moduleSteps,
    ];
  }

  let activeTour = null;
  let placementFrame = null;

  // Agrupa cambios de posicion en un solo cuadro para evitar recalculos repetidos del dialogo.
  function schedulePlaceGuide() {
    if (!activeTour || placementFrame !== null) return;
    placementFrame = window.requestAnimationFrame(() => {
      placementFrame = null;
      placeGuide();
    });
  }

  // Activa el seguimiento necesario para mantener la guia alineada con su control objetivo.
  function startGuideTracking() {
    window.addEventListener("resize", schedulePlaceGuide, { passive: true });
    window.addEventListener("scroll", schedulePlaceGuide, { capture: true, passive: true });
  }

  // Libera observadores o eventos de posicion cuando la guia deja de estar activa.
  function stopGuideTracking() {
    window.removeEventListener("resize", schedulePlaceGuide);
    window.removeEventListener("scroll", schedulePlaceGuide, true);
    if (placementFrame !== null) {
      window.cancelAnimationFrame(placementFrame);
      placementFrame = null;
    }
  }

  // Retira resaltados y efectos de la guia para devolver la pantalla a su estado normal.
  function clearGuideEffects() {
    spotlight.classList.remove("is-sweeping");
    spotlight.removeAttribute("style");
    backdrop.hidden = true;
    backdrop.removeAttribute("style");
  }

  const targetResizeObserver = new ResizeObserver(schedulePlaceGuide);

  // Ajusta el marco decorativo al tamano del control resaltado.
  function updateNeonFrameSize() {
    const bounds = neonFrame.getBoundingClientRect();
    const frameWidth = bounds.width;
    const frameHeight = bounds.height;
    if (!frameWidth || !frameHeight) return;

    const cornerRadius = Number.parseFloat(
      window.getComputedStyle(spotlight).borderTopLeftRadius,
    ) || 0;
    const pathWidth = Math.max(0, frameWidth - 2);
    const pathHeight = Math.max(0, frameHeight - 2);
    const pathRadius = Math.max(0, cornerRadius - 1);
    neonFrame.setAttribute("viewBox", `0 0 ${frameWidth} ${frameHeight}`);
    neonOutline.setAttribute("x", "1");
    neonOutline.setAttribute("y", "1");
    neonOutline.setAttribute("width", String(pathWidth));
    neonOutline.setAttribute("height", String(pathHeight));
    neonOutline.setAttribute("rx", String(pathRadius));
    neonOutline.setAttribute("ry", String(pathRadius));
  }

  const neonFrameResizeObserver = new ResizeObserver(updateNeonFrameSize);
  neonFrameResizeObserver.observe(spotlight);

  // Recuerda localmente que el recorrido ya termino para evitar repetirlo automaticamente.
  function storeTourDone() {
    try {
      window.localStorage.setItem(storageKey, "true");
    } catch (error) {
      console.warn("No se pudo guardar que el recorrido inicial fue completado.", error);
    }
  }

  // Cierra el recorrido y limpia sus efectos, registrando la finalizacion cuando corresponde.
  function finishTour(completed) {
    if (!activeTour) return;
    const tour = activeTour;
    activeTour = null;
    stopGuideTracking();
    targetResizeObserver.disconnect();
    clearGuideEffects();
    if (completed && tour.markDone) storeTourDone();
    if (dialog.open && typeof dialog.close === "function") {
      dialog.close();
    } else {
      dialog.removeAttribute("open");
      dialog.hidden = true;
    }
    if (tour.onFinish) tour.onFinish();
  }

  // Ubica la ayuda junto al control sin desbordar los limites de la pantalla.
  function placeGuide() {
    if (!activeTour || !dialog.open) return;
    const step = activeTour.steps[activeTour.index];
    if (!step || !isVisible(step.element)) {
      spotlight.style.visibility = "hidden";
      backdrop.hidden = true;
      return;
    }
    const bounds = step.element.getBoundingClientRect();
    const padding = 8;
    const left = bounds.left - padding;
    const top = bounds.top - padding;
    const width = Math.max(1, bounds.width + padding * 2);
    const height = Math.max(1, bounds.height + padding * 2);

    spotlight.style.left = `${left}px`;
    spotlight.style.top = `${top}px`;
    spotlight.style.width = `${width}px`;
    spotlight.style.height = `${height}px`;
    spotlight.style.borderRadius = window.getComputedStyle(step.element).borderRadius;
    spotlight.style.visibility = "visible";

    updateNeonFrameSize();

    const viewWidth = window.innerWidth;
    const viewHeight = window.innerHeight;
    const holeLeft = Math.max(0, Math.min(viewWidth, left - 2));
    const holeTop = Math.max(0, Math.min(viewHeight, top - 2));
    const holeRight = Math.max(holeLeft, Math.min(viewWidth, left + width + 2));
    const holeBottom = Math.max(holeTop, Math.min(viewHeight, top + height + 2));
    backdrop.style.setProperty("--guia-hole-left", `${holeLeft}px`);
    backdrop.style.setProperty("--guia-hole-top", `${holeTop}px`);
    backdrop.style.setProperty("--guia-hole-right", `${holeRight}px`);
    backdrop.style.setProperty("--guia-hole-bottom", `${holeBottom}px`);
    backdrop.style.setProperty("--guia-hole-height", `${holeBottom - holeTop}px`);
    backdrop.hidden = false;

    const cardBounds = card.getBoundingClientRect();
    const gap = 14;
    const margin = 12;
    const viewportWidth = document.documentElement.clientWidth;
    const viewportHeight = document.documentElement.clientHeight;
    const centeredTop = bounds.top + (bounds.height - cardBounds.height) / 2;
    const centeredLeft = bounds.left + (bounds.width - cardBounds.width) / 2;
    const candidates = [
      {
        left: bounds.right + gap,
        top: centeredTop,
        fits: bounds.right + gap + cardBounds.width <= viewportWidth - margin,
      },
      {
        left: centeredLeft,
        top: bounds.bottom + gap,
        fits: bounds.bottom + gap + cardBounds.height <= viewportHeight - margin,
      },
      {
        left: bounds.left - cardBounds.width - gap,
        top: centeredTop,
        fits: bounds.left - cardBounds.width - gap >= margin,
      },
      {
        left: centeredLeft,
        top: bounds.top - cardBounds.height - gap,
        fits: bounds.top - cardBounds.height - gap >= margin,
      },
    ];
    const position = candidates.find((candidate) => candidate.fits) || candidates[1];
    const cardLeft = Math.max(
      margin,
      Math.min(position.left, viewportWidth - cardBounds.width - margin),
    );
    const cardTop = Math.max(
      margin,
      Math.min(position.top, viewportHeight - cardBounds.height - margin),
    );
    card.style.left = `${cardLeft}px`;
    card.style.top = `${cardTop}px`;
  }

  // Selecciona un paso valido, actualiza el texto y enfoca el control al que se refiere.
  function showStep(requestedIndex, direction = 1) {
    if (!activeTour) return;
    let index = requestedIndex;
    while (
      index >= 0 &&
      index < activeTour.steps.length &&
      !isVisible(activeTour.steps[index].element)
    ) {
      index += direction;
    }
    if (index < 0) {
      finishTour(false);
      return;
    }
    if (index >= activeTour.steps.length) {
      finishTour(true);
      return;
    }

    activeTour.index = index;
    spotlight.classList.remove("is-sweeping");
    void neonFrame.getBoundingClientRect().width;
    const step = activeTour.steps[index];
    targetResizeObserver.disconnect();
    targetResizeObserver.observe(step.element);
    label.textContent = activeTour.label;
    counter.textContent = `Paso ${index + 1} de ${activeTour.steps.length}`;
    heading.textContent = step.title;
    description.textContent = step.description;
    recommendationText.textContent = step.recommendation;
    recommendation.hidden = step.showRecommendation !== true;
    previousButton.disabled = index === 0;
    nextButton.textContent = index === activeTour.steps.length - 1 ? "Finalizar" : "Siguiente";
    progress.setAttribute("aria-valuemin", "1");
    progress.setAttribute("aria-valuemax", String(activeTour.steps.length));
    progress.setAttribute("aria-valuenow", String(index + 1));
    progressBar.style.width = `${((index + 1) / activeTour.steps.length) * 100}%`;

    step.element.scrollIntoView({
      behavior: reducedMotion.matches || document.documentElement.dataset.motion === "paused"
        ? "auto"
        : "smooth",
      block: "center",
      inline: "nearest",
    });
    if (!dialog.open) {
      dialog.hidden = false;
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
    }
    placeGuide();
    spotlight.classList.add("is-sweeping");
    window.requestAnimationFrame(() => {
      placeGuide();
      heading.focus({ preventScroll: true });
    });
  }

  // Inicializa un recorrido con sus pasos, etiqueta y comportamiento al terminar.
  function startTour(steps, labelText, markDone, onFinish = null) {
    if (dialog.open) finishTour(false);
    const availableSteps = resolveSteps(steps);
    if (!availableSteps.length) return;
    activeTour = {
      label: labelText,
      steps: availableSteps,
      index: 0,
      markDone,
      onFinish,
    };
    startGuideTracking();
    showStep(0);
  }

  skipButton.addEventListener("click", () => finishTour(true));
  previousButton.addEventListener("click", () => {
    if (activeTour && activeTour.index > 0) showStep(activeTour.index - 1, -1);
  });
  nextButton.addEventListener("click", () => {
    if (activeTour) showStep(activeTour.index + 1);
  });
  dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    finishTour(false);
  });
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    activeTour = null;
    stopGuideTracking();
    targetResizeObserver.disconnect();
    dialog.hidden = true;
    clearGuideEffects();
    card.removeAttribute("style");
  });
  dialog.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      finishTour(false);
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      if (activeTour) showStep(activeTour.index + 1);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      if (activeTour && activeTour.index > 0) showStep(activeTour.index - 1, -1);
    }
  });
  document.querySelectorAll("[data-guia-contextual]").forEach((button) => {
    button.addEventListener("click", () => {
      const title = app.dataset.guiaTitle || getModule() || "esta pantalla";
      startTour(getContextualSteps(), `Guía contextual | ${title}`, false);
    });
  });

  document.querySelectorAll("[data-guia-demostracion]").forEach((button) => {
    button.addEventListener("click", () => {
      const profileDialog = document.getElementById("panel-perfil");
      if (profileDialog && profileDialog.open && typeof profileDialog.close === "function") {
        profileDialog.close();
      }
      window.requestAnimationFrame(() => {
        startGeneralTour();
      });
    });
  });

  // Inicia la introduccion general cuando se solicita o aun no se ha completado.
  function startGeneralTour() {
    const menuButton = document.querySelector("[data-abrir-menu]");
    const menu = document.getElementById("menu-operativo");
    const closeMenuButton = menu && menu.querySelector(".cerrar-menu");
    const openedForTour = Boolean(
      menuButton &&
      menu &&
      menuButton.getAttribute("aria-expanded") !== "true",
    );
    if (!openedForTour) {
      startTour(getGeneralSteps(), "Recorrido General del Sistema", true);
      return;
    }

    menuButton.click();
    window.setTimeout(() => {
      startTour(
        getGeneralSteps(),
        "Recorrido General del Sistema",
        true,
        () => {
          if (menuButton.isConnected && menuButton.getAttribute("aria-expanded") === "true") {
            if (closeMenuButton) {
              closeMenuButton.click();
            } else {
              menuButton.click();
            }
          }
        },
      );
    }, 220);
  }

  if (app.dataset.guiaAutostart === "true") {
    let alreadyDone = false;
    try {
      alreadyDone = window.localStorage.getItem(storageKey) === "true";
    } catch (error) {
      console.warn("No se pudo consultar el estado del recorrido inicial.", error);
    }
    if (!alreadyDone) {
      window.requestAnimationFrame(() => {
        startGeneralTour();
      });
    }
  }
})();
