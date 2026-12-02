# Migraciones y datos de prueba

La tarea 4 usa una rama compartida de pruebas en Neon y una base independiente de MongoDB Atlas. Para la rama `prueba-migraciones-belen`, la base documental es `fyag_logistica_qa`.

## Aislamiento local

`python manage.py test` usa SQLite en memoria y una base Mongo local de pruebas, sin credenciales de producción. Para desarrollo local, define `DJANGO_ENVIRONMENT=development`; para staging, define `DJANGO_ENVIRONMENT=staging`. Ambos usan servicios locales si faltan las conexiones, mientras que las conexiones explícitas se respetan en staging. La aplicación en producción requiere clave secreta y credenciales de PostgreSQL y MongoDB; no usa los fallbacks locales.

## Cargar el entorno de pruebas

Con el entorno virtual activado y la configuración habitual del proyecto en `.env`, define estas tres variables de sesión en PowerShell. Obtén el ID de la rama de pruebas y su cadena de conexión directa en Neon. La cadena incluye la contraseña, así que ingrésala de forma local y mantenla fuera de Git.

```powershell
$env:QA_DATABASE_URL = [System.Net.NetworkCredential]::new('', (Read-Host 'Conexión directa de Neon QA' -AsSecureString)).Password
$env:QA_NEON_BRANCH_ID = Read-Host 'ID de la rama de Neon QA'
$env:QA_MONGO_DB_NAME = 'fyag_logistica_qa'
$env:DJANGO_ENVIRONMENT = 'qa'
python manage.py preparar_datos_qa
python manage.py runserver 127.0.0.1:8000
```

El comando verifica el ID real de Neon antes de ejecutar las migraciones. La carga conserva las existencias que el equipo haya modificado en pruebas. Si MongoDB falla durante la carga, ejecuta el mismo comando otra vez tras recuperar la conexión.

| Datos | Ejemplo para revisar |
|---|---|
| Dos obras | Busca `QA FYAG` al registrar un despacho. |
| Dos categorías y tres artículos | Busca `QA-FYAG` en el catálogo. El conjunto incluye un artículo con saldo normal, uno crítico y uno sin existencias. |
| Dos proveedores y cinco facturas históricas | Consulta **Últimos precios** del artículo `QA-FYAG-FILTRO`. Los tres folios esperados son `QA-FYAG-05`, `QA-FYAG-04` y `QA-FYAG-03`. Las facturas son históricas y sus unidades no se suman al stock de prueba al cargar el conjunto. |
| Tres fichas técnicas en MongoDB | Revisa la colección `especificaciones_insumos` en `fyag_logistica_qa`. Cada documento usa como `_id` el ID del artículo correspondiente en PostgreSQL. |
| Respaldo de movimientos | Tras confirmar una merma, devolución, ingreso o despacho de prueba, ejecuta `procesar_cardex_mongo` con la configuración de QA y busca el ID del movimiento como texto en `fyag_logistica_qa.cardex`. |

## Comprobaciones de autenticación y persistencia

- Inicia sesión con un RUT chileno válido y su contraseña. Comprueba que se rechacen un RUT con dígito verificador incorrecto y un correo electrónico como identificador.
- Con una cuenta de pruebas, provoca cinco intentos fallidos y comprueba que el acceso con ese RUT quede bloqueado durante 15 minutos, incluso con la contraseña correcta. Tras vencer el bloqueo, inicia sesión y comprueba que la sesión expire después de 15 minutos sin actividad.
- Con una sesión autorizada y un token CSRF válido, registra una factura con `POST /api/facturas/` y confirma su ingreso con `POST /api/ingresos/`. Comprueba que el saldo, el movimiento y la bitácora queden guardados en PostgreSQL (Neon). Repite la confirmación y comprueba que devuelva `409`.
- Envía `POST /api/conteos/` con un artículo que tenga una diferencia. Comprueba que se guarden la cantidad encontrada y el saldo de sistema capturado bajo bloqueo, y que la diferencia se calcule a partir de ambos valores.
- Comprueba el autocompletado en `GET /catalogo/api/autocompletar/`, la búsqueda de obras en `GET /despacho/api/obras/` y la consulta por código en `GET /despacho/api/articulo-codigo/`.
- Comprueba que MongoDB Atlas almacene las fichas técnicas en `especificaciones_insumos` y el respaldo de movimientos en `cardex`. Con MongoDB indisponible en QA, confirma un movimiento y ejecuta el procesador. Verifica que la operación y el envío pendiente se conserven en PostgreSQL. Restablece la conexión, espera el próximo intento y comprueba que MongoDB reciba un solo documento y el pendiente se retire.

## Historial de migraciones

- Las dos migraciones `0006` de Bodega conservan el registro de bloqueo por RUT y la protección de Cardex y bitácora. `0009_reconciliar_historial_y_obra` reúne sus caminos y registra los campos de Obra que ya existen en Neon.
- Compras reutiliza las tablas anteriores de proveedores y facturas. Despachos conserva `bodega_despacho`. Los documentos de compra anteriores a la migración quedan como históricos para evitar duplicar inventario.
- Para revisar el código desde cero, ejecuta `python manage.py test` y `python manage.py makemigrations --check --dry-run`.
- Para revisar lo aplicado en la rama de pruebas, ejecuta `python manage.py showmigrations` con `DJANGO_ENVIRONMENT=qa` y las variables de conexión QA cargadas.
