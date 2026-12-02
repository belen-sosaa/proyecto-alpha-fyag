from datetime import date
from decimal import Decimal
from io import BytesIO
import re
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from pypdf import PdfReader

from apps.bodega.models import Articulo, Categoria, MovimientoCardex, Obra
from apps.compras.models import DetalleFactura, EntidadComercial, FacturaCompra
from apps.empleados.roles import (
    ADMIN_BODEGA,
    AUDITOR,
    BODEGUERO,
    FINANZAS,
    GERENTE,
)


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class ReportesTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        cls.usuarios = {}
        for rol in (GERENTE, AUDITOR, FINANZAS, ADMIN_BODEGA, BODEGUERO):
            grupo = Group.objects.create(name=rol)
            usuario = get_user_model().objects.create_user(
                username=f"report_{rol.lower().replace(' ', '_')}",
                password="ClaveSegura2026!",
            )
            usuario.groups.add(grupo)
            cls.usuarios[rol] = usuario

        cls.categoria = Categoria.objects.create(nombre="Refrigeración")
        cls.otra_categoria = Categoria.objects.create(nombre="Electricidad")
        cls.articulo = Articulo.objects.create(
            sku="REP-100",
            descripcion="Filtro principal",
            categoria=cls.categoria,
            unidad_medida="unidad",
            ubicacion_fisica="A-01",
            stock_fisico=12,
            stock_minimo=5,
            stock_critico=3,
            precio_lista=Decimal("20.00"),
        )
        cls.articulo_bajo = Articulo.objects.create(
            sku="ELE-200",
            descripcion="Cable eléctrico",
            categoria=cls.otra_categoria,
            unidad_medida="metro",
            ubicacion_fisica="B-02",
            stock_fisico=4,
            stock_minimo=8,
            stock_critico=2,
            precio_lista=Decimal("5.00"),
        )
        cls.proveedor = EntidadComercial.objects.create(
            rut="99999997-2",
            razon_social="Proveedor Norte",
            tipo_entidad="PROVEEDOR",
        )
        cls.factura = FacturaCompra.objects.create(
            proveedor=cls.proveedor,
            folio="FAC-2026-001",
            tipo_documento=FacturaCompra.TipoDocumento.FACTURA,
            fecha_emision=date(2026, 11, 20),
            subtotal_neto=Decimal("100.00"),
            iva=Decimal("19.00"),
            total=Decimal("119.00"),
            usuario_registro=cls.usuarios[FINANZAS],
            estado_ingreso=FacturaCompra.EstadoIngreso.CONFIRMADO,
        )
        DetalleFactura.objects.create(
            factura=cls.factura,
            articulo=cls.articulo,
            cantidad=5,
            precio_unitario_neto=Decimal("20.00"),
            costo_unitario_neto_final=Decimal("20.00"),
        )
        cls.obra = Obra.objects.create(nombre="Obra Norte")
        cls.despacho = MovimientoCardex.objects.create(
            tipo=MovimientoCardex.Tipo.DESPACHO,
            cantidad=2,
            articulo=cls.articulo,
            usuario=cls.usuarios[BODEGUERO],
            obra=cls.obra,
            stock_resultante=10,
            justificacion="Salida a obra",
            documento_referencia="DESP-1",
        )

    # Autentica el rol del escenario para comprobar visibilidad y permisos de los reportes.
    def login_as(self, rol):
        self.client.force_login(self.usuarios[rol])

    # Verifica el escenario: ingresos filtra por fecha tipo estado proveedor y articulo.
    def test_ingresos_filtra_por_fecha_tipo_estado_proveedor_y_articulo(self):
        self.login_as(GERENTE)
        response = self.client.get(reverse("reportes:ingresos"), {
            "fecha_desde": "2026-11-01",
            "fecha_hasta": "2026-11-30",
            "proveedor": self.proveedor.pk,
            "tipo_documento": "FACTURA",
            "estado": "CONFIRMADO",
            "articulo": "REP",
        })
        self.assertEqual(response.status_code, 200)
        result = response.context["reporte"]
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(result["rows"][0]["folio"], "FAC-2026-001")
        self.assertEqual(result["totals"]["cantidad"], 5)
        self.assertContains(response, "FAC-2026-001")

    # Verifica el escenario: boleta con descuento mantiene neto iva y total en html excel pdf.
    def test_boleta_con_descuento_mantiene_neto_iva_y_total_en_html_excel_pdf(self):
        boleta = FacturaCompra.objects.create(
            proveedor=self.proveedor,
            folio="BOL-REPORT-1",
            tipo_documento=FacturaCompra.TipoDocumento.BOLETA,
            fecha_emision=date(2026, 11, 25),
            descuentos_generales=Decimal("1.00"),
            subtotal_neto=Decimal("29.00"),
            iva=Decimal("5.51"),
            total=Decimal("34.51"),
            usuario_registro=self.usuarios[FINANZAS],
            estado_ingreso=FacturaCompra.EstadoIngreso.CONFIRMADO,
        )
        for neto in (Decimal("9.67"), Decimal("9.67"), Decimal("9.66")):
            DetalleFactura.objects.create(
                factura=boleta,
                articulo=self.articulo,
                cantidad=1,
                precio_unitario_neto=Decimal("10.00"),
                costo_unitario_neto_final=neto,
                neto_linea_final=neto,
            )

        self.login_as(GERENTE)
        filtros = {"tipo_documento": "BOLETA", "estado": "CONFIRMADO"}
        pagina = self.client.get(reverse("reportes:ingresos"), filtros)
        resumen = pagina.context["reporte"]["totals"]
        self.assertEqual(resumen["neto"], Decimal("29.00"))
        self.assertEqual(resumen["iva"], Decimal("5.51"))
        self.assertEqual(resumen["total"], Decimal("34.51"))

        excel = self.client.get(reverse("reportes:ingresos_excel"), filtros)
        hoja = load_workbook(BytesIO(excel.content)).active
        self.assertEqual(hoja.max_row, 11)
        self.assertEqual(hoja["H11"].value, 29)
        self.assertEqual(hoja["I11"].value, 5.51)
        self.assertEqual(hoja["J11"].value, 34.51)

        pdf = self.client.get(reverse("reportes:ingresos_pdf"), filtros)
        texto = "\n".join(pagina.extract_text() or "" for pagina in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn("29.00", texto)
        self.assertIn("5.51", texto)
        self.assertIn("34.51", texto)

    # Verifica el escenario: egresos filtra por tipo obra y articulo.
    def test_egresos_filtra_por_tipo_obra_y_articulo(self):
        self.login_as(AUDITOR)
        response = self.client.get(reverse("reportes:egresos"), {
            "tipo": "DESPACHO",
            "obra": "Norte",
            "articulo": "REP",
        })
        self.assertEqual(response.status_code, 200)
        result = response.context["reporte"]
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(result["rows"][0]["tipo"], "DESPACHO")
        self.assertEqual(result["totals"]["general"], 2)

    # Verifica el escenario: egresos excluye movimientos de ingreso.
    def test_egresos_excluye_movimientos_de_ingreso(self):
        MovimientoCardex.objects.create(
            tipo=MovimientoCardex.Tipo.INGRESO,
            cantidad=25,
            articulo=self.articulo,
            usuario=self.usuarios[FINANZAS],
            stock_resultante=37,
            documento_referencia="ING-EXCLUIR",
        )
        self.login_as(AUDITOR)

        response = self.client.get(reverse("reportes:egresos"))

        self.assertEqual(response.status_code, 200)
        result = response.context["reporte"]
        self.assertEqual(result["totals"]["general"], 2)
        self.assertNotIn("ING-EXCLUIR", [row["referencia"] for row in result["rows"]])

    # Verifica el escenario: egresos excel exporta fechas aware sin zona horaria.
    def test_egresos_excel_exporta_fechas_aware_sin_zona_horaria(self):
        self.login_as(AUDITOR)
        movimiento = MovimientoCardex.objects.get(pk=self.despacho.pk)
        self.assertTrue(timezone.is_aware(movimiento.fecha_hora))

        response = self.client.get(reverse("reportes:egresos_excel"))

        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content))
        value = workbook.active["A7"].value
        self.assertIsNone(value.tzinfo)

    # Verifica el escenario: egresos pdf no expone offset ni microsegundos.
    def test_egresos_pdf_no_expone_offset_ni_microsegundos(self):
        self.login_as(AUDITOR)

        response = self.client.get(reverse("reportes:egresos_pdf"))

        self.assertEqual(response.status_code, 200)
        reader = PdfReader(BytesIO(response.content))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        self.assertNotIn("+00:00", text)
        self.assertNotRegex(text, r"\.\d{6}")

    # Verifica el escenario: inventario filtra por categoria estado y busqueda.
    def test_inventario_filtra_por_categoria_estado_y_busqueda(self):
        self.login_as(AUDITOR)
        response = self.client.get(reverse("reportes:inventario"), {
            "categoria": self.categoria.pk,
            "estado_stock": "normal",
            "q": "REP",
        })
        self.assertEqual(response.status_code, 200)
        result = response.context["reporte"]
        self.assertEqual(result["totals"]["articulos"], 1)
        self.assertEqual(result["totals"]["unidades"], 12)
        self.assertEqual(result["totals"]["valorizacion"], Decimal("240.00"))

    # Verifica el escenario: inventario valoriza con pmp y usa costos de respaldo.
    def test_inventario_valoriza_con_pmp_y_usa_costos_de_respaldo(self):
        Articulo.objects.filter(pk=self.articulo.pk).update(
            costo_promedio=Decimal("15.00"),
            ultimo_costo_compra=Decimal("18.00"),
        )
        self.login_as(GERENTE)
        url = reverse("reportes:inventario")
        resultado = self.client.get(url).context["reporte"]
        fila = next(item for item in resultado["rows"] if item["sku"] == self.articulo.sku)
        self.assertEqual(fila["precio"], Decimal("15.00"))
        self.assertEqual(fila["valorizacion"], Decimal("180.00"))

        Articulo.objects.filter(pk=self.articulo.pk).update(costo_promedio=Decimal("0.00"))
        resultado = self.client.get(url).context["reporte"]
        fila = next(item for item in resultado["rows"] if item["sku"] == self.articulo.sku)
        self.assertEqual(fila["precio"], Decimal("18.00"))
        self.assertEqual(fila["valorizacion"], Decimal("216.00"))

    # Verifica el escenario: roles autorizados y bloqueo 403.
    def test_roles_autorizados_y_bloqueo_403(self):
        for rol in (GERENTE, AUDITOR, FINANZAS, ADMIN_BODEGA):
            self.login_as(rol)
            self.assertEqual(self.client.get(reverse("reportes:ingresos")).status_code, 200)
        self.login_as(BODEGUERO)
        self.assertEqual(self.client.get(reverse("reportes:ingresos")).status_code, 403)

        for rol in (GERENTE, AUDITOR, ADMIN_BODEGA, BODEGUERO):
            self.login_as(rol)
            self.assertEqual(self.client.get(reverse("reportes:egresos")).status_code, 200)
            self.assertEqual(self.client.get(reverse("reportes:inventario")).status_code, 200)

    # Verifica el escenario: menu agrupa los reportes segun los permisos del rol.
    def test_menu_agrupa_los_reportes_segun_los_permisos_del_rol(self):
        reportes_por_rol = {
            GERENTE: ("ingresos", "egresos", "inventario", "cardex"),
            AUDITOR: ("ingresos", "egresos", "inventario", "cardex"),
            FINANZAS: ("ingresos", "cardex"),
            ADMIN_BODEGA: ("ingresos", "egresos", "inventario", "cardex"),
            BODEGUERO: ("egresos", "inventario"),
        }
        for rol, reportes_visibles in reportes_por_rol.items():
            with self.subTest(rol=rol):
                self.login_as(rol)
                pagina = self.client.get(reverse("inicio"))
                modulo = reverse("reportes:inicio")
                self.assertContains(pagina, f'href="{modulo}"', count=1)
                panel = self.client.get(modulo)
                menu = re.search(rb'<nav class="modulos-operativos".*?</nav>', pagina.content, re.S)[0]
                self.assertEqual(menu.count(f'href="{modulo}"'.encode()), 1)
                for reporte in ("ingresos", "egresos", "inventario", "cardex"):
                    enlace = f'href="{reverse("reportes:" + reporte)}"'
                    self.assertNotIn(enlace.encode(), menu)
                    if reporte in reportes_visibles:
                        self.assertContains(panel, enlace)
                        detalle = self.client.get(reverse("reportes:" + reporte))
                        self.assertContains(detalle, f'{enlace} aria-current="page"')
                    else:
                        self.assertNotContains(panel, enlace)

        self.client.force_login(get_user_model().objects.create_user(username="sin_reportes"))
        self.assertNotContains(self.client.get(reverse("inicio")), f'href="{modulo}"')
        self.assertEqual(self.client.get(modulo).status_code, 403)

    # Verifica el escenario: cardex filtra y exporta el mismo movimiento.
    def test_cardex_filtra_y_exporta_el_mismo_movimiento(self):
        MovimientoCardex.objects.create(
            tipo=MovimientoCardex.Tipo.USO_INTERNO, cantidad=1, articulo=self.articulo,
            usuario=self.usuarios[AUDITOR], stock_resultante=9, documento_referencia="=1+1",
        )
        self.login_as(GERENTE)
        url = reverse("reportes:cardex")
        fecha = timezone.localtime(self.despacho.fecha_hora, ZoneInfo("America/Santiago")).date()
        filtros = {"tipo": "DESPACHO", "articulo": self.articulo.sku, "obra": self.obra.nombre,
                   "usuario": self.usuarios[BODEGUERO].username, "fecha_desde": fecha.isoformat(),
                   "fecha_hasta": fecha.isoformat()}
        Articulo.objects.filter(pk=self.articulo.pk).update(stock_fisico=0)
        pagina = self.client.get(url, filtros)
        self.assertContains(pagina, "DESP-1")
        self.assertEqual(pagina.context["filas"][0][8], 0)
        self.assertNotContains(pagina, "=1+1")
        pdf = self.client.get(reverse("reportes:cardex_pdf"), filtros)
        texto_pdf = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
        self.assertIn("DESP-1", texto_pdf)
        self.assertIn("Saldo\nStock actual\nReferencia", texto_pdf)
        self.assertIn("2\n10\n0\nDESP-1", texto_pdf)
        excel = self.client.get(reverse("reportes:cardex_excel"), {"tipo": "USO_INTERNO"})
        libro = load_workbook(BytesIO(excel.content))
        self.assertEqual(libro.active["B7"].value, "Uso interno")
        self.assertEqual(libro.active["I7"].value, 0)
        self.assertEqual(libro.active["J7"].value, "=1+1")
        self.assertEqual(libro.active["J7"].data_type, "s")
        self.login_as(BODEGUERO)
        for ruta in ("cardex", "cardex_excel", "cardex_pdf"):
            self.assertEqual(self.client.get(reverse(f"reportes:{ruta}")).status_code, 403)

    # Verifica el escenario: cardex bodega filtra muestra y exporta todos los tipos.
    def test_cardex_bodega_filtra_muestra_y_exporta_todos_los_tipos(self):
        referencias = {}
        for tipo, _ in MovimientoCardex.Tipo.choices:
            datos = {
                "tipo": tipo,
                "cantidad": 1,
                "articulo": self.articulo,
                "usuario": self.usuarios[AUDITOR],
                "stock_resultante": 11,
                "documento_referencia": f"TIPO-{tipo}",
            }
            if tipo in (MovimientoCardex.Tipo.MERMA, MovimientoCardex.Tipo.DEVOLUCION):
                datos["justificacion"] = "Prueba de tipo de movimiento"
            if tipo == MovimientoCardex.Tipo.DEVOLUCION:
                datos["proveedor"] = self.proveedor
            MovimientoCardex.objects.create(**datos)
            referencias[tipo] = f"TIPO-{tipo}"

        self.login_as(GERENTE)
        url_bodega = reverse("cardex")
        respuesta = self.client.get(url_bodega)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.wsgi_request.path, "/bodega/cardex/")
        for tipo, etiqueta in MovimientoCardex.Tipo.choices:
            with self.subTest(tipo=tipo):
                self.assertContains(respuesta, referencias[tipo])
                self.assertContains(respuesta, etiqueta)

                filtrado = self.client.get(url_bodega, {"tipo": tipo})
                self.assertEqual(filtrado.status_code, 200)
                self.assertContains(filtrado, referencias[tipo])
                for otro_tipo, otra_referencia in referencias.items():
                    if otro_tipo != tipo:
                        self.assertNotContains(filtrado, otra_referencia)

        excel = self.client.get(reverse("reportes:cardex_excel"))
        hoja = load_workbook(BytesIO(excel.content)).active
        filas_excel = {
            (hoja.cell(fila, 2).value, hoja.cell(fila, 10).value)
            for fila in range(7, hoja.max_row + 1)
        }
        for tipo, etiqueta in MovimientoCardex.Tipo.choices:
            self.assertIn((etiqueta, referencias[tipo]), filas_excel)

        pdf = self.client.get(reverse("reportes:cardex_pdf"))
        texto_pdf = "\n".join(
            pagina.extract_text() or ""
            for pagina in PdfReader(BytesIO(pdf.content)).pages
        )
        for tipo, _ in MovimientoCardex.Tipo.choices:
            self.assertIn(referencias[tipo], texto_pdf)

    # Verifica el escenario: rutas documentadas de busqueda de despacho responden.
    def test_rutas_documentadas_de_busqueda_de_despacho_responden(self):
        self.login_as(BODEGUERO)
        self.assertEqual(
            self.client.get(reverse("api_obras_buscar"), {"q": "Obra"}).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("api_articulo_por_codigo"), {"codigo": "invalido"}).status_code,
            404,
        )

    # Verifica el escenario: bodeguero no ve costos en html excel pdf.
    def test_bodeguero_no_ve_costos_en_html_excel_pdf(self):
        self.login_as(BODEGUERO)
        page = self.client.get(reverse("reportes:inventario"))
        self.assertNotContains(page, "Valorización")
        self.assertNotContains(page, "Precio Lista")

        excel = self.client.get(reverse("reportes:inventario_excel"))
        wb = load_workbook(BytesIO(excel.content))
        ws = wb.active
        headers = [cell.value for cell in ws[6]]
        self.assertNotIn("Precio Lista", headers)
        self.assertNotIn("Valorización", headers)

        pdf = self.client.get(reverse("reportes:inventario_pdf"))
        reader = PdfReader(BytesIO(pdf.content))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        self.assertNotIn("Precio Lista", text)
        self.assertNotIn("Valorización", text)

    # Verifica el escenario: exportaciones excel y pdf contienen mismos registros.
    def test_exportaciones_excel_y_pdf_contienen_mismos_registros(self):
        self.login_as(GERENTE)
        filtros = "fecha_desde=2026-11-01&fecha_hasta=2026-11-30&tipo_documento=FACTURA"

        page = self.client.get(reverse("reportes:ingresos") + "?" + filtros)
        rows = page.context["reporte"]["rows"]
        self.assertEqual(len(rows), 1)

        excel = self.client.get(reverse("reportes:ingresos_excel") + "?" + filtros)
        self.assertEqual(excel["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        wb = load_workbook(BytesIO(excel.content))
        ws = wb.active
        excel_values = [ws.cell(row=7, column=3).value]
        self.assertEqual(excel_values[0], "FAC-2026-001")
        self.assertIn("Filtros:", "\n".join(str(cell.value) for row in ws.iter_rows() for cell in row if cell.value))

        pdf = self.client.get(reverse("reportes:ingresos_pdf") + "?" + filtros)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        reader = PdfReader(BytesIO(pdf.content))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        self.assertIn("FAC-2026-001", text)
        self.assertIn("Reporte de ingresos", text)
