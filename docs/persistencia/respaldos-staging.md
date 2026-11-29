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

En la URL HTTPS de staging comprueba Inicio, Cardex filtrado y ambas exportaciones, discrepancias con sus exportaciones, escaneo desde celular y recepción con firma. Registra las evidencias con fecha, versión y rol. Para el objetivo de menos de 2 s, mide las consultas operativas con datos de prueba y sesión autenticada desde el navegador, registrando URL, volumen de datos, ambiente y tiempo observado.

### Validación local del 27 de noviembre de 2026

Se ejecutaron `collectstatic`, las migraciones con SQLite en memoria y dos cargas de datos. La segunda carga omitió los 61 registros existentes. Con el cliente de pruebas de Django y una sesión de Gerente, las siete solicitudes a Inicio, Cardex, Discrepancias y sus exportaciones respondieron correctamente. Se hicieron tres solicitudes por ruta. El máximo local fue 0,949 s en Inicio. La medición de red desde la URL de staging queda pendiente.

[Manual de PostgreSQL sobre pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html) · [Manual de MongoDB sobre mongodump](https://www.mongodb.com/docs/database-tools/mongodump/)
