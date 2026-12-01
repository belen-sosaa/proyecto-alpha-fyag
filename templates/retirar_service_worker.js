// Los navegadores con el worker anterior descargan este reemplazo desde la misma URL.
self.addEventListener("install", (evento) => {
  evento.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (evento) => {
  evento.waitUntil((async () => {
    try {
      const nombres = await caches.keys();
      await Promise.all(
        nombres.filter((nombre) => nombre.startsWith("fyag-offline-"))
          .map((nombre) => caches.delete(nombre)),
      );
    } finally {
      await self.registration.unregister();
    }
  })());
});
