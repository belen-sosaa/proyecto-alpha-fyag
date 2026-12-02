import logging
from datetime import timedelta

from bson import json_util
from django.db import connection, transaction
from django.utils import timezone
from pymongo import UpdateOne, timeout
from pymongo.errors import PyMongoError

from apps.catalogo.mongo import obtener_base
from .models import EnvioCardex


logger = logging.getLogger(__name__)


# Construye el respaldo documental a partir del movimiento SQL que actua como fuente de verdad.
def documento_cardex(movimiento, **referencias):
    return {
        "_id": str(movimiento.pk),
        "movimiento_id": movimiento.pk,
        "tipo": movimiento.tipo,
        "articulo_id": movimiento.articulo_id,
        "usuario_id": movimiento.usuario_id,
        "obra_id": movimiento.obra_id,
        "proveedor_id": movimiento.proveedor_id,
        "cantidad": movimiento.cantidad,
        "stock_resultante": movimiento.stock_resultante,
        "justificacion": movimiento.justificacion,
        "fecha_hora": movimiento.fecha_hora,
        **referencias,
    }


# Envia documentos a MongoDB de forma idempotente y deja propagar los fallos al procesador.
def guardar_respaldo_cardex(documentos):
    operaciones = [
        UpdateOne({"_id": documento["_id"]}, {"$setOnInsert": documento}, upsert=True)
        for documento in documentos
    ]
    with timeout(3):
        obtener_base()["cardex"].bulk_write(operaciones, ordered=False)


# Guarda los envios pendientes dentro de la misma transaccion que el movimiento SQL.
def encolar_respaldo_cardex(documentos):
    ahora = timezone.now()
    EnvioCardex.objects.bulk_create([
        EnvioCardex(
            movimiento_id=documento["movimiento_id"],
            documento=json_util.dumps(documento),
            proximo_intento=ahora,
        )
        for documento in documentos
    ])


# Reclama envios pendientes y reintenta fallos sin deshacer operaciones ya confirmadas.
def procesar_envios_cardex(limite):
    enviados = fallidos = 0
    for _ in range(limite):
        with transaction.atomic():
            ahora = timezone.now()
            envio = (
                EnvioCardex.objects.select_for_update(
                    skip_locked=connection.features.has_select_for_update_skip_locked,
                )
                .filter(proximo_intento__lte=ahora)
                .order_by("proximo_intento", "pk")
                .first()
            )
            if envio is None:
                break
            envio.intentos += 1
            # La reserva vence si el proceso termina antes de confirmar el envío.
            envio.proximo_intento = ahora + timedelta(minutes=1)
            envio.save(update_fields=["intentos", "proximo_intento"])

        reservado = EnvioCardex.objects.filter(pk=envio.pk, intentos=envio.intentos)
        try:
            guardar_respaldo_cardex([json_util.loads(envio.documento)])
        except PyMongoError:
            fallidos += 1
            espera = min(30 * 2 ** min(envio.intentos - 1, 7), 3600)
            reservado.update(proximo_intento=timezone.now() + timedelta(seconds=espera))
            logger.exception("Falló el respaldo de Cardex en MongoDB para el movimiento %s.", envio.pk)
        else:
            reservado.delete()
            enviados += 1
    return enviados, fallidos
