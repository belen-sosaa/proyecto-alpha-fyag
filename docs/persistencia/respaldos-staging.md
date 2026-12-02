# Respaldos y cierre de staging

## Respaldo diario

El comando `python manage.py respaldar_datos` crea un archivo `fyag-*.tar.gpg` con un dump de PostgreSQL y un archivo de MongoDB comprimido. Usa las conexiones Django del entorno de ejecución. En Neon, configura el endpoint directo en el proceso de respaldo. Los dumps de las dos bases se toman por separado. Conviene ejecutar el respaldo en una ventana de baja actividad cuando el equipo necesite minimizar diferencias entre ambas bases.

En el equipo o servicio programado instala `pg_dump` compatible con el servidor PostgreSQL, MongoDB Database Tools y GnuPG. Importa la clave pública de respaldo, comprueba su huella y define estas variables en el entorno del proceso.

| Variable | Valor |
|---|---|
| `FYAG_BACKUP_DIR` | Carpeta privada en un volumen persistente. |
| `FYAG_BACKUP_GPG_FINGERPRINT` | Huella completa de la clave pública importada. La clave privada se conserva en el entorno autorizado para restaurar. |

Configura en el programador del proveedor un trabajo diario a las 03:00 UTC con el mismo entorno Python que la aplicación, las variables anteriores y las conexiones del ambiente que debe respaldar. Comando del trabajo

```shell
python manage.py respaldar_datos
```

El horario es un ejemplo. Para confirmar el trabajo programado, comprueba que terminó con código 0 y que el archivo cifrado existe en el volumen después de la ejecución programada. Para verificar recuperación, descifra y extrae el paquete en un espacio privado, restaura `postgresql.dump` con `pg_restore` y `mongodb.archive.gz` con `mongorestore --gzip --archive` en bases aisladas. Compara recuentos básicos y comprueba el acceso a registros restaurados.

## Cierre de staging

Ejecuta los tres primeros pasos en el entorno aislado de staging y las pruebas con la configuración de test.

```shell
python manage.py collectstatic --noinput --settings=logistica_fyag.settings_staging
python manage.py migrate --noinput --settings=logistica_fyag.settings_staging
python manage.py cargar_datos_staging --settings=logistica_fyag.settings_staging
python manage.py test --settings=logistica_fyag.settings_pruebas
```

Programa `python manage.py procesar_cardex_mongo --settings=logistica_fyag.settings_staging` como tarea recurrente del entorno, por ejemplo cada minuto. Ejecuta la tarea con las mismas conexiones de staging que usa la aplicación. Si falla una escritura, la tarea registra el error y conserva el envío. En la próxima ejecución toma los pendientes cuya espera haya vencido.

Para comprobar concurrencia, usa dos usuarios de bodega y dos obras activas sobre un artículo de demostración con una sola unidad. Envía ambos despachos al mismo tiempo. Verifica stock final cero y un solo despacho, un solo movimiento y un solo envío pendiente o documento confirmado. La prueba automatizada `apps.despachos.tests.DespachoConcurrenteTests` realiza este caso con dos conexiones independientes de PostgreSQL en una base de pruebas de Django.

En la URL HTTPS de staging comprueba Inicio, Cardex filtrado y ambas exportaciones, discrepancias con sus exportaciones, escaneo desde celular y recepción con firma. Registra las evidencias con fecha, versión y rol. Para el objetivo de menos de 2 s, mide las consultas operativas con datos de prueba y sesión autenticada desde el navegador, registrando URL, volumen de datos, ambiente y tiempo observado.

### Validación local del 27 de noviembre de 2026

Se ejecutaron `collectstatic`, las migraciones con SQLite en memoria y dos cargas de datos. La segunda carga omitió los 61 registros existentes. Con el cliente de pruebas de Django y una sesión de Gerente, las siete solicitudes a Inicio, Cardex, Discrepancias y sus exportaciones respondieron correctamente. Se hicieron tres solicitudes por ruta. El máximo local fue 0,949 s en Inicio. La medición de red desde la URL de staging queda pendiente.

[Manual de PostgreSQL sobre pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html) · [Manual de MongoDB sobre mongodump](https://www.mongodb.com/docs/database-tools/mongodump/)

### Validación local con PostgreSQL y MongoDB

En PostgreSQL 18, la prueba con dos conexiones simultáneas dejó el stock en cero y registró un solo despacho, un movimiento de Cardex y un envío pendiente. Las migraciones se aplicaron en una base vacía. La carga de demostración creó 61 registros y la segunda ejecución omitió los 61 existentes.

Con PostgreSQL local y el cliente de pruebas de Django se hicieron tres solicitudes por ruta con una sesión de Gerente. El máximo observado fue de 0,082 s en Inicio, 0,044 s en Auditoría, 0,051 s en la exportación de Auditoría y 0,033 s en el reporte de Cardex. Queda medir las peticiones por red en la URL HTTPS de staging.

En MongoDB 8 local, dos entregas del mismo movimiento dejaron un documento en `cardex`. La prueba automatizada de caída verificó que el despacho se conserva, el envío queda pendiente y se puede reintentar.

## Inactividad de 15 minutos

Aplicar `python manage.py migrate --settings=logistica_fyag.settings_staging`.
La migracion rrhh/0004 crea ActividadSesion: guarda una huella HMAC de la sesion,
el usuario, la ultima actividad y el estado de cierre; nunca el token original.
SESSION_IDLE_TIMEOUT=900 es el limite efectivo en servidor. La cookie dura mas
para permitir identificar una sesion inactiva, pero no habilita acceso pasado
el limite: el middleware bloquea las operaciones antes de ejecutar la vista.

Programar cada minuto en Render, con la misma base y DJANGO_SECRET_KEY:
`python manage.py expirar_sesiones --settings=logistica_fyag.settings_staging`.
El comando permite auditar sesiones vencidas aunque el navegador este cerrado.
Sin el comando, el evento se registra al recibir la siguiente solicitud. Tanto
el comando como el navegador usan bloqueo de fila y una transaccion para evitar
registrar mas de una expiracion. Un cierre manual no genera expiracion posterior.
No borrar sesiones con clearsessions antes de procesar los vencimientos si se
necesita conservar el seguimiento operativo.

La interfaz consulta el estado sin renovarlo; solo la interaccion real manda
POST con CSRF. Las solicitudes normales aceptadas tambien renuevan actividad.
Al vencer oculta el contenido y lleva al login con mensaje de expiracion. Al
volver a una pestana o pagina del historial vuelve a validar la sesion. Las
paginas autenticadas se entregan con no-store. Durante una desconexion no se
puede garantizar la ejecucion de JavaScript en un dispositivo suspendido; el
servidor sigue rechazando operaciones vencidas al reconectar.

Pruebas: `python manage.py test apps.empleados.test_sesiones --settings=logistica_fyag.settings_pruebas`
y `node --test tests/inactividad.test.cjs`.
