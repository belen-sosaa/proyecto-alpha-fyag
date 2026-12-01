# Contrato de persistencia de Proyecto Alpha

## Autenticación

El acceso al sistema se realiza exclusivamente con RUT chileno y contraseña. El sistema normaliza el RUT, valida su dígito verificador y bloquea el acceso para ese RUT durante 15 minutos tras cinco intentos fallidos. La sesión expira a los 15 minutos de inactividad. El correo electrónico queda excluido como identificador de acceso.

Las rutas de escritura requieren una sesión de Django y un token CSRF válido. Si el usuario carece del permiso requerido, la solicitud devuelve `403`.

## Persistencia relacional

PostgreSQL (Neon) opera en línea y es la fuente de verdad del stock, los movimientos y la bitácora. Las operaciones que modifican existencias guardan el saldo, el movimiento y la bitácora en una transacción ACID. Django usa `select_for_update()` para bloquear las filas que intervienen en la operación hasta que termina la transacción. Los conteos capturan el saldo de sistema bajo bloqueo y guardan el encabezado, los detalles y la bitácora en una transacción.

| Modelo | Datos principales |
|---|---|
| `PerfilUsuario` | `usuario_id` y `rut` único. `normalizar_rut()` valida el RUT y `permisos_de()` obtiene las facultades desde los grupos. |
| `Categoria` y `Articulo` | Categoría con nombre único. Artículo con `sku` único, `codigo_barras` opcional y único, `descripcion`, `categoria_id`, `unidad_medida`, `ubicacion_fisica`, `stock_fisico`, `stock_minimo` y `stock_critico`. El estado es crítico cuando el stock físico alcanza o baja del umbral crítico. |
| `Obra` y `Despacho` | Obra con `nombre`, `estado`, `presupuesto_asignado`, cliente y coordenadas opcionales. `Despacho` pertenece a `apps/despachos` y usa la tabla existente `bodega_despacho`. Guarda `articulo_id`, `obra_id`, `cantidad`, `usuario_id`, `fecha_despacho`, `tipo_movimiento` y `mongodb_id` opcional. |
| `RecepcionDespacho` | Una recepción por despacho. Guarda el usuario receptor, su nombre al firmar, la fecha y los trazos de la firma. El comprobante recupera la recepción mediante el ID del despacho. |
| `BitacoraAuditoria` | `usuario_id`, `accion`, `entidad`, `id_registro`, `valor_anterior`, `valor_nuevo`, `detalle` y `fecha_hora`. |
| `MovimientoCardex` | `tipo`, `cantidad`, `articulo_id`, `usuario_id`, `fecha_hora`, `stock_resultante` y `obra_id` opcional. Las mermas y devoluciones exigen `justificacion`. Una devolución registra `proveedor_id` y admite `documento_referencia`. |
| `ConteoInventario` y `DetalleConteoInventario` | El conteo guarda usuario y fecha. Cada detalle guarda un artículo único dentro del conteo, su saldo de sistema al registrar y la cantidad encontrada. La diferencia se calcula al consultar. |
| `EntidadComercial`, `FacturaCompra` y `DetalleFactura` | Compras reutiliza las tablas existentes de proveedores, facturas y líneas. La factura guarda su estado de ingreso. Cada línea registra artículo, cantidad, precio unitario neto, tres descuentos y costo unitario final. |

Cardex y bitácora conservan el historial con nuevos registros. La migración de protección bloquea las actualizaciones y eliminaciones de las filas existentes.

## Persistencia documental

MongoDB Atlas almacena dos colecciones.

| Colección | Contenido y comportamiento |
|---|---|
| `especificaciones_insumos` | Ficha técnica variable de cada insumo. Usa el ID del artículo de PostgreSQL para `_id` e `id_articulo`. Guarda `caracteristicas` con valores escalares y registra `creado_en` y `actualizado_en`. |
| `cardex` | Respaldo documental identificado por el ID del movimiento como texto en `_id`. El movimiento y su envío pendiente se guardan en la misma transacción de PostgreSQL. Un proceso separado envía el documento con una inserción idempotente y elimina el pendiente tras la confirmación de MongoDB. Una falla conserva el pendiente y programa el reintento. |

La ficha de `especificaciones_insumos` se consulta al abrir el detalle o la edición del insumo. Al guardar la edición se usa un upsert identificado por el ID de PostgreSQL; si MongoDB no está disponible, los datos relacionales se conservan y la interfaz indica que la ficha técnica quedó pendiente de reintento.

## Endpoints

| Método y ruta | Entrada o resultado |
|---|---|
| `POST /api/facturas/` | Registra una factura pendiente de ingreso. Recibe `proveedor_id`, `folio`, `fecha_emision` y `detalles[]`. Cada línea incluye `articulo_id`, `cantidad`, `precio_unitario_neto` y los campos `descuento_1` a `descuento_3`. Devuelve la factura registrada y el costo unitario neto final por línea. |
| `POST /api/ingresos/` | Recibe `factura_id`, confirma el ingreso de sus líneas y devuelve `factura_id` y `movimientos[]`. Una segunda confirmación devuelve `409`. |
| `POST /api/conteos/` | Recibe `detalles[]` con `articulo_id` y `stock_fisico` entero no negativo. Devuelve `201` con el conteo y sus detalles. Cada línea conserva `stock_sistema` y devuelve la diferencia entre el stock físico y el de sistema. |
| `GET /catalogo/api/autocompletar/` | Devuelve sugerencias de artículos para el autocompletado del catálogo. |
| `GET /despacho/api/obras/` | Busca obras para el formulario de despacho. |
| `GET /despacho/api/articulo-codigo/` | Consulta un artículo por código para el formulario de despacho. |
| `GET /bodega/cardex/` | Consulta y filtra los movimientos transaccionales `MovimientoCardex`; exporta por las rutas `/reportes/cardex/exportar/xlsx/` y `/reportes/cardex/exportar/pdf/`. |

Las rutas de consulta de despacho conservan también sus alias anteriores (`/obras/buscar/` y `/articulos/por-codigo/`) para no interrumpir enlaces existentes.

## Configuración de ejecución

El archivo `.env` puede definir `DEBUG`, `ALLOWED_HOSTS`, `DJANGO_SECRET_KEY`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `MONGO_URI` y `MONGO_DB_NAME`. `DEBUG` es falso por omisión y solo se activa con el valor `true`; no se deben incluir credenciales en el repositorio.

Finanzas y Administración de Bodega pueden registrar facturas. Bodeguero y Administración de Bodega pueden confirmar ingresos y registrar conteos. Gerencia y Auditoría pueden consultar los conteos.

## Reglas de guardado

- El folio identifica la factura dentro del proveedor y el tipo de documento. Los tres descuentos van de 0 a 100 y se aplican en cascada. En las facturas afectas, el costo unitario neto y el IVA del 19 % se redondean a dos decimales. [Tasa general de IVA según el SII](https://www.sii.cl/preguntas_frecuentes/impuestos_mensuales/001_130_0572.htm).
- La confirmación de un ingreso suma existencias. Los despachos, las mermas y las devoluciones las descuentan. Si el saldo es insuficiente para un egreso, se conserva el inventario.
- Las mermas y las devoluciones requieren justificación. La devolución registra el proveedor y admite un documento de referencia.
- La recepción de un despacho guarda la firma y el usuario receptor en una transacción junto con su bitácora. El movimiento de stock corresponde al despacho.
- Los conteos conservan el saldo de sistema al momento del registro y la cantidad encontrada para calcular la diferencia.
