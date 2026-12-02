# Proteccion de datos bancarios

Los campos banco, tipo_cuenta, numero_cuenta, correo_pagos y datos_bancarios
(legado) se almacenan con cifrado autenticado Fernet. La aplicacion los descifra
para Finanzas/Gerente; el acceso por Django Admin tambien exige ese rol ademas
de los permisos administrativos. Las respuestas de las fichas evitan cache.

## Preparar Render antes de aplicar la migracion

1. Instalar requirements.txt.
2. Generar una clave en un equipo autorizado:
   `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
3. Guardarla como secreto FYAG_BANK_DATA_KEYS en Render, separada de la base,
   del repositorio y de DJANGO_SECRET_KEY. Usar una clave distinta por ambiente.
   Conservar copia de recuperacion en un gestor de secretos de acceso restringido.
4. Hacer un respaldo previo y detener escrituras durante el cambio de version.
5. Ejecutar `python manage.py migrate --settings=logistica_fyag.settings_staging`.
   La migracion 0008 amplia las columnas a texto y cifra los valores anteriores
   dentro de la transaccion. Si falta la clave y hay datos, falla sin completar
   la migracion. Es irreversible deliberadamente: no vuelve a dejar texto plano.
6. Reiniciar la aplicacion con el mismo secreto y comprobar la ficha con Finanzas.
   Una consulta SQL directa debe mostrar fyag-bank:v1: seguido de un token.

No generar claves nuevas en cada arranque. Perder todas las claves hace
irrecuperables los datos. La clave efimera de settings_pruebas solo se utiliza
con la base de pruebas en memoria y nunca debe usarse en Render.

## Rotacion

FYAG_BANK_DATA_KEYS acepta claves separadas por coma. La primera cifra nuevas
escrituras; todas permiten leer. Conservar la anterior al agregar una nueva.
Antes de retirarla, recifrar todas las fichas mediante lectura y guardado ORM en
un proceso controlado, verificar lectura usando solo la nueva y considerar las
claves necesarias para restaurar respaldos historicos. No retirar claves sin
este proceso. Los campos cifrados no admiten busqueda ni ordenamiento bancario;
la busqueda existente usa RUT y razon social.

## Alcance

El cifrado protege una copia SQL o acceso a la base sin la clave. No protege
frente a quien controla el servidor de aplicacion y sus secretos. Limitar el
acceso de desarrolladores a Render y al gestor de secretos es una medida
operativa necesaria. La aplicacion entrega los datos completos a los roles
autorizados. Los datos descifrados en memoria y las exportaciones ORM (como
dumpdata) son sensibles; usar el comando respaldar_datos para respaldos SQL
cifrados y no compartir volcados ORM. Los respaldos anteriores al cambio pueden
contener texto plano y deben mantenerse protegidos.

Esta entrega no aplica migraciones ni configura secretos sobre bases reales.
