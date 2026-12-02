// Efectos decorativos que siguen el puntero y respetan las preferencias de movimiento.
(() => {
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const root = document.documentElement;
  // Respeta las preferencias de movimiento y ahorro antes de ejecutar efectos decorativos.
  const motionDisabled = () =>
    document.hidden || reduceMotion.matches || root.dataset.motion === "paused";
  const synchronizeAnimationTimeline = (
    elements,
    includeAlternateCycles = false,
  ) => {
    if (!elements.length) return;
    const nowSec = Date.now() / 1000;
    elements.forEach((element) => {
      const style = window.getComputedStyle(element);
      const durationText = style.animationDuration.trim();
      const durationValue = Number.parseFloat(durationText);
      const duration = durationText.endsWith("ms")
        ? durationValue / 1000
        : durationValue;
      if (!Number.isFinite(duration) || duration <= 0) return;

      const direction = style.animationDirection.split(",")[0].trim();
      const timelineDuration =
        includeAlternateCycles && direction.includes("alternate")
          ? duration * 2
          : duration;
      const delayText = style.animationDelay.trim();
      const delayValue = Number.parseFloat(delayText);
      const baseDelay = delayText.endsWith("ms")
        ? delayValue / 1000
        : delayValue;
      element.style.animationDelay = `${(Number.isFinite(baseDelay) ? baseDelay : 0) - (nowSec % timelineDuration)}s`;
    });
  };

  if (!motionDisabled()) {
    synchronizeAnimationTimeline(
      Array.from(
        document.querySelectorAll(
          ".menu-operativo .cloud-motion--deep, " +
            ".menu-operativo .cloud-motion--cobalt, " +
            ".menu-operativo .cloud-motion--cyan, " +
            ".menu-operativo .cloud-motion--indigo, " +
            ".menu-operativo .sheet-lightning",
        ),
      ),
    );
    synchronizeAnimationTimeline(
      Array.from(document.querySelectorAll(".nebulosa-operativa__nube")),
      true,
    );
  }

  const surfaces = Array.from(
    document.querySelectorAll(".menu-operativo[data-ambient-surface]"),
  )
    .map((surface) => ({
      surface,
      spotlight: surface.querySelector("[data-ambient-spotlight]"),
      currentX: surface.clientWidth / 2,
      currentY: surface.clientHeight / 2,
      targetX: surface.clientWidth / 2,
      targetY: surface.clientHeight / 2,
      layers: Array.from(surface.querySelectorAll("[data-ambient-layer]")).map(
        (element) => ({
          element,
          depth: Number(element.dataset.ambientLayer),
          currentX: 0,
          currentY: 0,
          targetX: 0,
          targetY: 0,
        }),
      ),
    }))
    .filter((state) => state.spotlight);

  if (!surfaces.length) return;

  let rafId = null;
  const ease = 0.14;
  // Acerca el valor actual al objetivo gradualmente para evitar saltos bruscos en la animacion.
  const lerp = (current, target) => current + (target - current) * ease;

  // Actualiza las capas decorativas en un cuadro de animacion segun la posicion del puntero.
  const animate = () => {
    rafId = null;
    if (motionDisabled()) return;

    let moving = false;

    surfaces.forEach((state) => {
      state.currentX = lerp(state.currentX, state.targetX);
      state.currentY = lerp(state.currentY, state.targetY);
      state.spotlight.style.transform = `translate3d(${state.currentX}px, ${state.currentY}px, 0) translate(-50%, -50%)`;
      moving =
        moving ||
        Math.abs(state.currentX - state.targetX) >= 0.15 ||
        Math.abs(state.currentY - state.targetY) >= 0.15;

      state.layers.forEach((layer) => {
        layer.currentX = lerp(layer.currentX, layer.targetX);
        layer.currentY = lerp(layer.currentY, layer.targetY);
        layer.element.style.setProperty("--mx", `${layer.currentX}px`);
        layer.element.style.setProperty("--my", `${layer.currentY}px`);
        moving =
          moving ||
          Math.abs(layer.currentX - layer.targetX) >= 0.15 ||
          Math.abs(layer.currentY - layer.targetY) >= 0.15;
      });
    });

    if (moving) rafId = window.requestAnimationFrame(animate);
  };

  // Solicita un cuadro de animacion sin duplicar trabajo si ya existe uno pendiente.
  const schedule = () => {
    if (!motionDisabled() && rafId === null) {
      rafId = window.requestAnimationFrame(animate);
    }
  };

  // Detiene el seguimiento del puntero y devuelve las capas a su estado de reposo.
  const stopFollowing = () => {
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }

    surfaces.forEach((state) => {
      delete state.spotlight.dataset.active;
      state.currentX = state.surface.clientWidth / 2;
      state.currentY = state.surface.clientHeight / 2;
      state.targetX = state.currentX;
      state.targetY = state.currentY;
      state.spotlight.style.transform = `translate3d(${state.currentX}px, ${state.currentY}px, 0) translate(-50%, -50%)`;
      state.layers.forEach((layer) => {
        layer.currentX = 0;
        layer.currentY = 0;
        layer.targetX = 0;
        layer.targetY = 0;
        layer.element.style.setProperty("--mx", "0px");
        layer.element.style.setProperty("--my", "0px");
      });
    });
  };

  document.addEventListener(
    "pointermove",
    (event) => {
      if (motionDisabled() || event.pointerType === "touch") return;

      surfaces.forEach((state) => {
        const bounds = state.surface.getBoundingClientRect();
        const inside =
          event.clientX >= bounds.left &&
          event.clientX <= bounds.right &&
          event.clientY >= bounds.top &&
          event.clientY <= bounds.bottom;

        if (!inside) {
          delete state.spotlight.dataset.active;
          state.targetX = bounds.width / 2;
          state.targetY = bounds.height / 2;
          state.layers.forEach((layer) => {
            layer.targetX = 0;
            layer.targetY = 0;
          });
          return;
        }

        const x = event.clientX - bounds.left;
        const y = event.clientY - bounds.top;
        state.targetX = x;
        state.targetY = y;
        state.spotlight.dataset.active = "true";

        state.layers.forEach((layer) => {
          layer.targetX = (bounds.width / 2 - x) * layer.depth;
          layer.targetY = (bounds.height / 2 - y) * layer.depth;
        });
      });

      schedule();
    },
    { passive: true },
  );

  document.addEventListener(
    "visibilitychange",
    () => {
      if (document.hidden) stopFollowing();
    },
    { passive: true },
  );

  reduceMotion.addEventListener(
    "change",
    (event) => {
      if (event.matches) stopFollowing();
    },
    { passive: true },
  );

  new MutationObserver(() => {
    if (root.dataset.motion === "paused") {
      stopFollowing();
    } else {
      schedule();
    }
  }).observe(root, { attributes: true, attributeFilter: ["data-motion"] });
})();
