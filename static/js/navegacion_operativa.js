// Preferencias de apariencia, perfil y comportamiento del menu en escritorio y movil.
const rootElement = document.documentElement;
const themeButton = document.querySelector("[data-theme-toggle]");
const themeLabel = themeButton && themeButton.querySelector("[data-theme-label]");
const moonIcon = themeButton && themeButton.querySelector("[data-theme-moon]");
const sunIcon = themeButton && themeButton.querySelector("[data-theme-sun]");
const themeSelect = document.querySelector("[data-theme-select]");
const motionToggle = document.querySelector("[data-motion-toggle]");
const blurToggle = document.querySelector("[data-blur-toggle]");
const applyPreferencesButton = document.querySelector("[data-aplicar-preferencias]");
const settingsStatus = document.querySelector("[data-configuracion-estado]");
const profileDialog = document.getElementById("panel-perfil");

// Guarda preferencias locales y comunica cuando el navegador no permite persistirlas.
function savePreference(key, value) {
  try {
    localStorage.setItem(key, value);
    if (settingsStatus) settingsStatus.textContent = "Preferencia guardada.";
    return true;
  } catch (error) {
    console.error("No se pudo guardar la preferencia de apariencia.", error);
    if (settingsStatus) settingsStatus.textContent = "No se pudo guardar la preferencia en este navegador.";
    return false;
  }
}

// Sincroniza tema, iconos y controles; solo persiste la eleccion cuando se solicita.
function applyTheme(theme, persist = false) {
  const isDark = theme === "dark";
  rootElement.dataset.theme = isDark ? "dark" : "light";
  if (themeButton) {
    themeButton.setAttribute("aria-label", isDark ? "Cambiar a modo claro" : "Cambiar a modo oscuro");
    themeButton.setAttribute("aria-pressed", String(isDark));
  }
  if (themeLabel) themeLabel.textContent = isDark ? "Modo claro" : "Modo oscuro";
  if (moonIcon) moonIcon.hidden = isDark;
  if (sunIcon) sunIcon.hidden = !isDark;
  if (themeSelect) themeSelect.value = isDark ? "dark" : "light";
  if (persist) savePreference("fyag-theme", isDark ? "dark" : "light");
}

// Aplica la preferencia de movimiento sin desactivar los controles funcionales de la pagina.
function applyMotionPaused(paused, persist = false) {
  if (paused) rootElement.dataset.motion = "paused";
  else delete rootElement.dataset.motion;
  if (motionToggle) motionToggle.checked = paused;
  if (persist) savePreference("fyag-motion", paused ? "paused" : "running");
}

// Activa el modo grafico de menor costo para dispositivos con menos recursos.
function applyBlurSaving(enabled, persist = false) {
  if (enabled) rootElement.dataset.blur = "off";
  else delete rootElement.dataset.blur;
  if (blurToggle) blurToggle.checked = enabled;
  if (persist) savePreference("fyag-blur", enabled ? "off" : "on");
}

applyTheme(rootElement.dataset.theme);
applyMotionPaused(rootElement.dataset.motion === "paused");
applyBlurSaving(rootElement.dataset.blur === "off");

if (themeButton) {
  themeButton.addEventListener("click", () => {
    applyTheme(rootElement.dataset.theme === "dark" ? "light" : "dark", true);
  });
}
if (themeSelect) {
  themeSelect.addEventListener("change", () => applyTheme(themeSelect.value, true));
}
if (motionToggle) {
  motionToggle.addEventListener("change", () => applyMotionPaused(motionToggle.checked, true));
}
if (blurToggle) {
  blurToggle.addEventListener("change", () => applyBlurSaving(blurToggle.checked, true));
}
if (applyPreferencesButton) {
  applyPreferencesButton.addEventListener("click", () => {
    const theme = themeSelect ? themeSelect.value : rootElement.dataset.theme;
    const motionPaused = motionToggle
      ? motionToggle.checked
      : rootElement.dataset.motion === "paused";
    const blurDisabled = blurToggle
      ? blurToggle.checked
      : rootElement.dataset.blur === "off";

    applyTheme(theme);
    applyMotionPaused(motionPaused);
    applyBlurSaving(blurDisabled);

    try {
      localStorage.setItem("fyag-theme", theme === "dark" ? "dark" : "light");
      localStorage.setItem("fyag-motion", motionPaused ? "paused" : "running");
      localStorage.setItem("fyag-blur", blurDisabled ? "off" : "on");
      if (settingsStatus) settingsStatus.textContent = "Cambios aplicados";
    } catch (error) {
      console.error("No se pudieron aplicar las preferencias de apariencia.", error);
      if (settingsStatus) {
        settingsStatus.textContent = "No se pudieron guardar los cambios en este navegador.";
      }
    }
  });
}

const openProfileButton = document.querySelector("[data-abrir-perfil]");
const closeProfileButton = profileDialog && profileDialog.querySelector("[data-cerrar-perfil]");
// Cierra el dialogo del perfil y restablece el estado de sus controles.
function closeProfilePanel() {
  if (!profileDialog) return;
  if (typeof profileDialog.close === "function") {
    profileDialog.close();
  } else {
    profileDialog.removeAttribute("open");
    profileDialog.classList.remove("dialogo-perfil--activo");
    if (openProfileButton && openProfileButton.isConnected) openProfileButton.focus();
  }
}

if (profileDialog) {
  if (openProfileButton) {
    openProfileButton.addEventListener("click", () => {
      if (profileDialog.open) return;
      profileDialog.hidden = false;
      profileDialog.classList.add("dialogo-perfil--activo");
      if (typeof profileDialog.showModal === "function") {
        profileDialog.showModal();
      } else {
        profileDialog.setAttribute("open", "");
        if (closeProfileButton) closeProfileButton.focus();
      }
    });
  }
  if (closeProfileButton) {
    closeProfileButton.addEventListener("click", closeProfilePanel);
  }
  profileDialog.addEventListener("click", (event) => {
    if (event.target === profileDialog) closeProfilePanel();
  });
  profileDialog.addEventListener("close", () => {
    profileDialog.classList.remove("dialogo-perfil--activo");
    if (openProfileButton && openProfileButton.isConnected) openProfileButton.focus();
  });
}

const photoInput = document.querySelector("[data-foto-perfil]");
const photoPreview = document.querySelector("[data-foto-vista-previa]");
const photoFallback = document.querySelector("[data-foto-fallback]");
let photoPreviewUrl = null;
if (photoInput && photoPreview && photoFallback) {
  const originalPhoto = photoPreview.dataset.fotoOriginal;
  photoInput.addEventListener("change", () => {
    if (photoPreviewUrl) {
      URL.revokeObjectURL(photoPreviewUrl);
      photoPreviewUrl = null;
    }

    const [file] = photoInput.files;
    if (file) {
      photoPreviewUrl = URL.createObjectURL(file);
      photoPreview.src = photoPreviewUrl;
      photoPreview.hidden = false;
      photoFallback.hidden = true;
    } else if (originalPhoto) {
      photoPreview.src = originalPhoto;
      photoPreview.hidden = false;
      photoFallback.hidden = true;
    } else {
      photoPreview.removeAttribute("src");
      photoPreview.hidden = true;
      photoFallback.hidden = false;
    }
  });
}

const controlMenu = document.querySelector("[data-abrir-menu]");
const menuOperativo = document.getElementById("menu-operativo");
const cerrarMenu = menuOperativo && menuOperativo.querySelector(".cerrar-menu");
if (menuOperativo) {
  menuOperativo.addEventListener("mousemove", (evento) => {
    const rect = menuOperativo.getBoundingClientRect();
    menuOperativo.style.setProperty("--sidebar-flash-y", `${evento.clientY - rect.top}px`);
  }, { passive: true });

  let idlePerimeterTimer;
  // Reinicia la espera que habilita el efecto visual del borde cuando cesa la interaccion.
  const resetIdlePerimeter = () => {
    menuOperativo.classList.remove("is-idle-perimeter");
    window.clearTimeout(idlePerimeterTimer);
    idlePerimeterTimer = window.setTimeout(() => {
      menuOperativo.classList.add("is-idle-perimeter");
    }, 10000);
  };
  let interactionReleaseTimer;
  // Pausa efectos del menu durante la interaccion para mantener legibles sus controles.
  const pauseSidebarEffects = () => {
    menuOperativo.classList.add("is-interacting");
    resetIdlePerimeter();
    window.clearTimeout(interactionReleaseTimer);
    interactionReleaseTimer = window.setTimeout(() => {
      menuOperativo.classList.remove("is-interacting");
    }, 400);
  };
  // Reanuda los efectos del menu despues de liberar la interaccion.
  const releaseSidebarEffects = () => {
    resetIdlePerimeter();
    window.clearTimeout(interactionReleaseTimer);
    interactionReleaseTimer = window.setTimeout(() => {
      menuOperativo.classList.remove("is-interacting");
    }, 250);
  };
  ["pointerdown", "keydown", "focusin"].forEach((eventName) => {
    menuOperativo.addEventListener(eventName, pauseSidebarEffects, { passive: true });
  });
  ["pointerup", "pointercancel"].forEach((eventName) => {
    menuOperativo.addEventListener(eventName, releaseSidebarEffects, { passive: true });
  });
  const activityListenerOptions = { passive: true };
  ["mousemove", "click", "keydown"].forEach((eventName) => {
    document.addEventListener(eventName, resetIdlePerimeter, activityListenerOptions);
  });
  document.addEventListener("scroll", resetIdlePerimeter, {
    passive: true,
    capture: true,
  });
  resetIdlePerimeter();
}
const fondoMenu = document.querySelector(".fondo-menu");
const paginaOperativa = document.querySelector(".pagina-operativa");
const panelInicio = document.querySelector(".panel-inicio");
const pantallaAmplia = window.matchMedia("(min-width: 64rem)");
const confirmacionSalida = document.getElementById("confirmacion-salida");

// Abrir o cancelar el diálogo conserva la sesión. Solo el botón de confirmación envía el formulario.
if (confirmacionSalida) {
  const abrirConfirmacion = document.querySelector("[data-confirmar-salida]");
  const cancelarSalida = confirmacionSalida.querySelector("[data-cancelar-salida]");
  if (abrirConfirmacion) {
    abrirConfirmacion.addEventListener("click", () => {
      if (typeof confirmacionSalida.showModal === "function") confirmacionSalida.showModal();
    });
  }
  if (cancelarSalida) {
    cancelarSalida.addEventListener("click", () => confirmacionSalida.close());
  }
}

if (controlMenu && menuOperativo && fondoMenu && paginaOperativa) {
  function mostrarMenu(abierto) {
    // El menú puede quedar fijo en Inicio de escritorio. En módulos y pantallas estrechas se superpone.
    const menuFijo = panelInicio && pantallaAmplia.matches;
    if (menuFijo) {
      panelInicio.classList.toggle("menu-plegado", !abierto);
    }

    const desplegadoComoCajon = abierto && !menuFijo;
    menuOperativo.classList.toggle("menu-abierto", desplegadoComoCajon);
    controlMenu.setAttribute("aria-expanded", String(abierto));
    fondoMenu.hidden = !desplegadoComoCajon;
    // Mientras el menú se superpone, el teclado no puede enfocar los controles del fondo.
    paginaOperativa.inert = desplegadoComoCajon;

    if (abierto) {
      if (cerrarMenu) cerrarMenu.focus();
    } else {
      controlMenu.focus();
    }
  }

  controlMenu.addEventListener("click", () => {
    mostrarMenu(controlMenu.getAttribute("aria-expanded") !== "true");
  });
  document.querySelectorAll("[data-cerrar-menu]").forEach((elemento) => {
    elemento.addEventListener("click", () => mostrarMenu(false));
  });
  document.addEventListener("keydown", (evento) => {
    const dialogoConfirmacionAbierto = Boolean(confirmacionSalida && confirmacionSalida.open);
    const dialogoPerfilAbierto = Boolean(profileDialog && profileDialog.open);
    if (
      evento.key === "Escape" &&
      dialogoPerfilAbierto &&
      typeof profileDialog.close !== "function"
    ) {
      closeProfilePanel();
      return;
    }
    if (
      evento.key === "Escape" &&
      !dialogoConfirmacionAbierto &&
      !dialogoPerfilAbierto &&
      !fondoMenu.hidden
    ) {
      mostrarMenu(false);
    }
  });

  function ajustarMenuAlAncho() {
    // Al cambiar de ancho se restaura el modo que corresponde y se conserva un foco utilizable.
    const abierto = Boolean(
      pantallaAmplia.matches &&
      panelInicio &&
      !panelInicio.classList.contains("menu-plegado")
    );
    const elementoActivo = document.activeElement;
    menuOperativo.classList.remove("menu-abierto");
    fondoMenu.hidden = true;
    paginaOperativa.inert = false;
    controlMenu.setAttribute("aria-expanded", String(abierto));
    if (!abierto && menuOperativo.contains(elementoActivo)) {
      controlMenu.focus();
    } else if (abierto && elementoActivo === controlMenu && cerrarMenu) {
      cerrarMenu.focus();
    }
  }

  pantallaAmplia.addEventListener("change", ajustarMenuAlAncho);
  ajustarMenuAlAncho();
}
