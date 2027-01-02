# Historial de cambios

## 2.19.0
- **🔕 Cero avalancha de notificaciones ya leídas al abrir el PC:** cada notificación push ahora incluye el ID y hora del mensaje, y el Service Worker comprueba en tiempo real (`/api/push/should-show`) si el chat ya fue leído o contestado desde el móvil antes de mostrarla. Además, cuando respondes desde la app oficial de Wallapop en el móvil, el chat también se marca como leído automáticamente.
- **🤖 Pausa de IA por chat + protección automática de WhatsApp:**
  - Si en un chat ya diste tu WhatsApp (`641112426`), tanto el **seguimiento automático de 24 h** como el **piloto automático IA** se pausan solos en esa conversación (sigues recibiendo la notificación normal para que no se te pase nada).
  - Nuevos botones en la cabecera de cada chat: **`🤖` / `🔕`** para pausar o reactivar la IA en ese chat concreto, y **`🚫`** para marcar un encargo como **Descartado** (pausa IA + seguimiento 24 h y lo quita de chats fríos), con etiqueta visual en la bandeja de entrada.

## 2.18.2
- **🎁 Mensaje automático al entregarse un pedido + botón rápido en chat:** cuando Wallapop confirma que el paquete ha sido entregado, envía automáticamente un mensaje agradeciendo el apoyo, pidiendo valoración y ofreciendo un **10% de descuento** en próxima compra o recomendación (configurable en Ajustes). Además, añade el botón rápido **`🎁 Entregado + 10%`** junto a `⭐ Pedir reseña` en el chat.

## 2.18.1
- **⏳ Auto-crear Pedidos 3D para todas las ventas pendientes de entrega:** las ventas en curso que ya existían en Wallapop antes de la actualización también se añaden automáticamente en `⏳ En cola` al abrir o refrescar la app (sin duplicar ni re-crear si los borras).

## 2.18.0
- **🤖 Estados automáticos de Pedidos 3D:** nuevos estados (`⏳ En cola`, `🖨️ Imprimiendo`, `📦 Pdte. entrega / envío`, `🚚 Entregado para enviar`, `✅ Entregado`, `❌ Cancelado`) que cambian solos automáticamente cuando entra una venta en Wallapop, cuando ligas/terminas una impresión en Bambulina A1, cuando depositas el paquete en InPost/Correos y cuando Wallapop confirma la entrega (marcando también `Cobrado`).

## 2.17.4
- **🖨️ Asignar impresión directamente a ventas en curso de Wallapop:** el desplegable de *¿De quién es esta impresión?* ahora muestra también tus ventas en curso de Wallapop para ligarlas con 1 toque (creando el Pedido 3D automáticamente).

## 2.17.3
- **📊 Ventas en curso en el Resumen semanal:** el resumen semanal ahora incluye también las ventas en curso de Wallapop (cantidad e importe pendiente) además de los pedidos 3D.

## 2.17.2
- **🔧 Fix al aplicar descuento por pack a todos los anuncios:** corregido el listado de anuncios del perfil usando `client.seller_items(user_hash, ...)` para que añada el descuento a todos los anuncios activos sin errores.

## 2.17.1
- **📦 Aplicar descuento por pack a TODOS los anuncios de golpe:** nuevo botón en Ajustes (`📦 Poner este descuento en TODOS mis anuncios`) para añadir automáticamente el texto de descuento por cantidad (`2 uds -10% / 3+ uds -15%`) a todos tus anuncios activos que aún no lo tengan.

## 2.17.0
- **🗣️ Varios altavoces Alexa a la vez:** en Ajustes puedes marcar con casillas exactamente en qué altavoces Echo de tu casa quieres que suenen los avisos.
- **✨ Borrador IA en chats escalados:** cuando la IA escala un mensaje para que respondas tú, prepara igualmente un borrador sugerido dentro del chat listo para usar o enviar en 1 toque.
- **🎨 Colores y código Bambu Lab en gastos de filamento:** añade color/material, código o enlace de Bambu Lab y si lo tienes en stock para que la IA sepa todos tus colores disponibles al responder a compradores.
- **❄️ Seguimiento automático 24h en chats fríos (1 sola vez):** rescata automáticamente chats que llevan 24h sin cerrar compra enviando un recordatorio amable una única vez.
- **📦 Descuentos por pack (10% 2 uds / 15% 3+ uds):** configurables para que la IA los ofrezca en el chat y botón rápido para añadir el texto de descuento en tus anuncios.

## 2.16.2
- **🤖 Detección automática del QR de etiqueta (Correos / InPost):** la app consulta ahora directamente la página de etiqueta de Wallapop (`es.wallapop.com/.../shipping-label`) usando la sesión de tu perfil para extraer automáticamente la imagen `.png` de `wallapop-delivery-labels.wallapop.com` sin tener que copiar ni subir nada.

## 2.16.1
- **📸 Subir captura / imagen del QR en Etiqueta:** añadido botón `📸 Subir captura / imagen del QR` dentro del modal de Etiqueta para guardar cualquier captura o foto del código QR en la app, más validación para avisar si se pega una URL web (`/shipping-label`) en vez de la imagen `.png`.

## 2.16.0
- **🖥️ Diseño adaptado a PC (2 columnas) + scrollbar oscuro:** en ordenador la pantalla principal se amplía a `1180px` con 2 columnas limpias (finanzas y pedidos a la izquierda; Bambulina A1, ventas pendientes, cola de impresión, webs y energía a la derecha) manteniendo el diseño móvil intacto.
- **🌙 Aviso automático al comprador al terminar Bambulina (con respeto nocturno hasta las 10:00):** si una impresión ligada a un pedido termina de día (`10:00–21:30`), avisa automáticamente al comprador en su chat de Wallapop; si termina de noche, lo deja en cola y lo envía automáticamente a las **10:00 de la mañana**.

## 2.15.3
- **🔧 Fix urgente de carga en `app.js`:** corregida una variable duplicada (`rid`) que impedía arrancar la interfaz tras actualizar a v2.15.2.

## 2.15.2
- **🏷️ Enlace directo a `/shipping-label` (Correos / InPost / etc.):** al abrir la etiqueta en Wallapop ahora va directo a `.../delivery/tracking/<id>/shipping-label`, y el botón de mapa pasa a llamarse **📍 Punto entrega ↗** para servir tanto para InPost como para Correos, Seur o GLS.

## 2.15.1
- **🏷️ Rebranding completo a SBFORMA:** actualizado el nombre de la aplicación y marca a **SBFORMA** en la PWA (`manifest.json`), pestaña del navegador, cabecera, pantalla de bloqueo, sello de fotos Nano Banana, tarjetas QR, Instagram y avisos.

## 2.15.0
- **🤖 Auto-crear Pedido 3D al entrar una venta nueva:** cada venta nueva en Wallapop crea automáticamente su Pedido 3D en `En curso` (con comprador y precio) listo para ligar a Bambulina.
- **🖨️ Cola de piezas por imprimir:** nueva tarjeta en `Pedidos 3D` con los pedidos en curso que aún no tienen impresión ligada en Bambulina, con botón `🖨️ Ligar` en 1 toque.
- **📲 Avisar al cliente en 1 toque:** botón `📲 Avisar` junto al pedido ligado en Bambulina para mandarle al instante por el chat que su pieza ya está impresa.
- **🧵 Selector de filamento en Pedidos 3D:** elige entre PLA Basic, PLA Matte, PLA Silk+, PETG HF, Madera/Mármol o TPU 95A para calcular el coste exacto por kg.

## 2.14.0
- **🖨️ Varias impresiones ligadas a un mismo pedido (piezas en 2+ partes):** al ligar una impresión a un pedido existente, o desde el editor del pedido, puedes sumar varias partes de Bambulina o del catálogo y se acumulan automáticamente todos los gramos, horas, coste real y beneficio neto.
- **✅ Botón directo de venta en el chat:** en las conversaciones con venta nueva (*"Felicidades, ¡has hecho una venta!"*) sale ahora el botón **`✅ Aceptar venta / Elegir envío`** o **`🏷️ Ver Etiqueta / Envío`** directamente en el chat.
- **📋 Botón rápido `Pegar` QR:** en el modal de Etiqueta para guardar el enlace `.png` del QR en 1 toque.

## 2.13.0
- **📦 Ventas pendientes de envío debajo de Bambulina A1 (en Pedidos 3D):** muestra automáticamente todas las ventas en curso con su estado, comprador, días restantes y código de envío, y desaparecen solas al entregarse.
- **🏷️ Modal de Etiqueta y Envío dentro de la propia app:** al pulsar `🏷️ Etiqueta` se abre dentro de la app con el estado, código de envío, enlace de Wallapop y visor de QR integrado (con autodetección y opción de guardar la URL del PNG de la etiqueta).
- **📍 Fix enlace InPost:** corregido el enlace 404 usando el mapa oficial de entrega de Wallapop (`es.wallapop.com/app/chat/map/delivery?method=dropoff&mode=info&requestId=...`).
- **⭐ Botón directo `⭐ Opiniones` en el Dashboard:** acceso en 1 toque a todas las valoraciones y reseñas que te han dejado los compradores.

## 2.12.0
- **📦 Seguimiento automático de ventas y entregas:** la app vigila tus ventas en curso cada 3 minutos en todos tus perfiles, te avisa por push cuando cambia el estado del envío y **marca automáticamente el Pedido 3D como `Entregado` y `Cobrado`** cuando el paquete se entrega.
- **🏷️ Acceso directo a Etiqueta / Envío e InPost en `💼 Negocio → 📦 Ventas`:** muestra el código de envío, comprador, días restantes y botones para abrir directamente la etiqueta/seguimiento de Wallapop o buscar tu **InPost** más cercano.

## 2.11.0
- **🔗 Ver anuncio publicado en 1 toque:** botón directo `🔗 Ver publicado` en cada tarjeta de *Anuncios* y dentro del editor para abrir el anuncio real en Wallapop.
- **👥 Múltiples perfiles de Wallapop + publicación automática en todos:** añade varios perfiles en *Ajustes*, publica/programa automáticamente en todos los activos a la vez y gestiona **todos los chats de todos los perfiles juntos** en la misma bandeja.
- **🔁 Duplicador programado por horas entre perfiles:** clona todos los anuncios activos de un perfil a otro subiéndolos automáticamente cada 1h, 2h, 3h, 4h, 6h, 12h o 24h (omitiendo los que ya existan).
- **🔕 Sin notificaciones de anuncios publicados:** eliminados los avisos push al publicar o resubir anuncios programados (mantiene avisos de chats, ventas, errores y Bambulina).
- **👤 Ligar impresión de Bambulina a cliente/pedido:** asigna desde la tarjeta de Bambulina de quién es la pieza que estás imprimiendo para crear/vincular el pedido con su coste real y beneficio neto en vivo.

## 2.10.4
- **🎨 Nuevo logo SB:** actualizado y centrado en todos los iconos de la web, PWA móvil, notificaciones push, sello de fotos Nano Banana, tarjeta QR y complemento de Home Assistant.

## 2.10.3
- **🎨 Nuevo logo de FabricadoEn3D:** actualizado y centrado matemáticamente (con margen de seguridad para icono circular en Android/iOS) en la cabecera, pantalla de bloqueo, icono de la app móvil (PWA), notificaciones push, sello de fotos Nano Banana y complemento de Home Assistant.

## 2.10.2
- **🎨 Fix visual botones superiores en móvil:** los botones `📦 .3mf / MW`, `🧮 Presupuesto` y `Tarifas` en la cabecera del Dashboard ahora van en una fila limpia y equilibrada sin aplastarse ni partir el texto en vertical.

## 2.10.1
- **⚡ Contador de consumo real de Enchufe Bambulina (Día / Semana / Mes + coste a 0,12 €/kWh):** conectado directamente al enchufe de tu Bambulina A1 y sus contadores de Home Assistant; alterna entre **Día**, **Semana** y **Mes** para ver los **kWh** consumidos, la potencia en vivo (**W**) y el gasto exacto en euros a **0,12 €/kWh**.

## 2.10.0
- **📦 Nuevo módulo MakerWorld / Bambu Lab (`📦 .3mf / MW` en Dashboard y en Publicar):**
  - **📂 Lector de archivos `.3mf`:** sube un `.3mf` de Bambu Studio / MakerWorld y extrae automáticamente cada plato, gramos exactos por color, horas de impresión y su foto de portada.
  - **📱 Escáner IA de capturas de Bambu Handy / MakerWorld:** sube una captura donde salgan los perfiles (gramos y horas) y elige cuál quieres presupuestar o vender.
  - **🖨️ Catálogo automático de Bambulina A1:** cada modelo que imprimes en Bambulina se guarda automáticamente con sus gramos reales, horas, colores del AMS y portada.
  - **🧵 Selector de material Bambu (PLA Basic, PLA Matte, PLA Silk+, PETG HF, Madera/Mármol, TPU) + cálculo de coste real y precio sugerido**, con botones en 1 toque para **`🧮 Presupuesto`** o **`➕ Subir a Wallapop`** (precargando título, gramos, precio, material y foto).

## 2.9.0
- **🖨️ Integración en vivo con Bambulina A1 + AMS Lite:** nueva tarjeta en el Dashboard con progreso `%`, capas, tiempo restante, gramos, temperaturas, las **4 bandejas del AMS** con sus colores reales, botón **`📷 Cámara`** en directo y **`+ Pedido 3D`** en 1 toque que rellena pieza, gramos y horas automáticamente.
- **🎨 Colores del AMS en la IA + avisos de fin/error:** el Auto-piloto IA y las respuestas sugeridas conocen los filamentos cargados en el AMS, y la Raspberry te avisa al instante si Bambulina termina una impresión o salta un error HMS.
- **📲 Respaldo nativo en Pixel 9 Pro XL (móvil bloqueado):** activado el canal nativo de Home Assistant con prioridad alta + botón de prueba en *Ajustes*.
- **📅 Agendar entregas en Google Calendar:** nuevo botón `📅` en chats y pedidos 3D para crear recordatorios de quedada/entrega directamente en tu Google Calendar.
- **☁️ Estado de Google Drive Backup + ⚡ Energía del Estudio:** tarjeta compacta en el Dashboard con el estado de tus copias automáticas y consumo en vivo de los enchufes del estudio.

## 2.8.4
- **💼 Fix visual en Panel Empresarial:** corregido el recorte/aplastamiento de la barra de pestañas (`📦 Ventas`, `📅 Cola`, `📊 Trimestres`, etc.) cuando el contenido hacía scroll vertical.
- **📱 WhatsApp / teléfono en chats (`641112426`):** tanto el Auto-piloto IA como las respuestas sugeridas ahora pueden facilitar automáticamente tu número `641112426` cuando un comprador lo pide, y se añade el botón rápido **`📱 WhatsApp`** en el chat.
- **🔔 Notificaciones con el móvil bloqueado:** Web Push ahora se envía con prioridad alta (`Urgency: high` + `ttl: 86400`) y `renotify` en el Service Worker para despertar el móvil bloqueado, además de soporte de prioridad alta en avisos de Home Assistant (`notify_service`) si lo configuras como respaldo.

## 2.8.3
- **🧵 Gramos de filamento opcionales al publicar con IA:** nuevo campo opcional en *Publicar* para indicar los gramos que gasta la pieza 3D; muestra en vivo el coste estimado de filamento, fabricación y beneficio según tus tarifas 3D, y la IA usa esos datos para calcular un precio mucho más ajustado y rentable (si lo dejas vacío, estima el precio como hasta ahora).

## 2.8.2
- **🟢 Monitor de Webs en el Dashboard (Uptime Kuma):** nueva tarjeta automática en la pantalla inicial que muestra en **verde** cada una de tus webs monitorizadas (con ping en ms y días de certificado SSL) o en **rojo** si alguna se cae, más acceso rápido a `status.crgstudio.es`.
- **🔔 Avisos Push al móvil + Alexa si una web se cae:** vigilancia 24/7 cada minuto en la Raspberry Pi que te envía una notificación al móvil (y aviso en Alexa) al instante si alguna web falla, y otro aviso verde cuando vuelve a estar online.

## 2.8.1
- **🧾 QRs bien separados en la Tarjeta de agradecimiento:** mayor separación y margen blanco entre el QR de Wallapop y el de Instagram (tanto en vista previa como en la hoja A4 imprimible) para escanear sin que se solapen.
- **📅 Nueva pestaña `📅 Cola` en `💼 Negocio`:** consulta, publica o cancela en un solo sitio todas tus publicaciones programadas (Instagram + Wallapop).

## 2.8.0
- **🖼️ Ordenar fotos y elegir portada (`◀ ⭐ ▶`):** tanto en *Editar anuncio* como en *Publicar*, cada foto muestra su número (`⭐ #1 Portada`, `#2`, `#3`...) y botones claros para moverla a izquierda/derecha o ponerla de portada al instante.
- **📅 Programar Posts y Stories en Instagram con ✨ Mejor hora IA:** elige fecha/hora o deja que la IA elija la mejor hora de alcance en Instagram España; tu Raspberry Pi lo publica automáticamente 24/7 y te avisa con notificación push.

## 2.7.0
- **🚀 Publicación 100 % automática en Instagram (Meta Graph API):** configura tu Token de Meta en *Ajustes → 📱 Instagram automático*, pulsa **🔍 Detectar mi cuenta** y ya podrás publicar **Posts de Feed y Stories** directamente desde tu Raspberry Pi en 1 toque sin abrir Instagram.

## 2.6.0
- **📊 Control de saldo y consumo IA en Ajustes:** muestra las últimas 4 letras de tu clave Gemini activa (`...u9dw`), cuántas fotos Nano Banana y textos llevas este mes y el gasto estimado frente a tu saldo prepago (ej. `5,00 €`), con botón para reiniciar el mes.
- **💧 Sello discreto `FabricadoEn3D` opcional:** estampa automáticamente tu logo y marca en la esquina inferior derecha de las fotos creadas con Nano Banana (tanto en *Publicar* como en *Editar anuncio*).
- **🧾 Tarjeta de agradecimiento con QR + 10% DTO (`💼 Negocio → 🧾 Tarjeta QR`):** diseña e imprime una hoja A4 con 4 tarjetas recortables con QR a tu perfil de Wallapop (y opcionalmente a tu Instagram) y tu cupón del 10% (`3D10`) para meter en cada envío.
- **📱 Crear Post / Story para Instagram:** desde cualquier anuncio, genera foto Nano Banana con sello + texto comercial + hashtags y compártelo directamente en Instagram desde tu móvil.

## 2.5.2
- **🍌 Autodescubrimiento de modelos Nano Banana y aviso claro de cuota:** detecta automáticamente los modelos de imagen activos en tu cuenta de Google AI Studio y muestra un aviso claro si tu clave gratuita tiene cuota 0 para generación de imágenes.

## 2.5.1
- **📸 Fotos y 🍌 Nano Banana también en anuncios ya creados:** al abrir cualquier anuncio en *Editar anuncio* ahora ves todas sus fotos actuales, puedes **añadir fotos nuevas**, **cambiar la portada** con un toque, **quitar fotos** y generar fotos pro con **Nano Banana** (**Estudio**, **Ambiente**, **Mejorar luz**) que se suben directamente a tu anuncio en Wallapop como portada.

## 2.5.0
- **🍌 Estudio de Fotos Nano Banana en Publicar:** crea fotos profesionales a partir de tu foto real en 1 toque (**🍌 Estudio limpio**, **🏠 Ambiente lifestyle** o **✨ Mejorar luz**), elige portada tocando cualquier miniatura y borra las que no quieras con **`✕`** antes de publicar.
- **#️⃣ Hashtags SEO automáticos en Wallapop:** los prompts de IA al *Publicar*, *Mejorar* y *Resubir + IA* añaden ahora de **5 a 8 `#hashtags` relevantes en español** al final de la descripción (siempre dentro del límite de 580/640 caracteres) para atraer más visitas en el buscador.

## 2.4.3
- **⚡ Carga instantánea de Anuncios (< 0,5 s):** las visitas, favoritos y fechas se precargan en segundo plano en la Raspberry y se guardan en caché en disco (`/data/item_metrics_cache.json`) para que abrir *Anuncios* no espere nunca a 56 peticiones seguidas.

## 2.4.2
- **✅ Fix definitivo `Error de Wallapop (HTTP 400)` al editar anuncios o bajar precio:** ahora al guardar un anuncio solo se envían los atributos opcionales (`brand`, `model`, `color`) cuando el anuncio realmente los tiene, evitando el rechazo `INVALID_ATTRIBUTE` de Wallapop en categorías como *Moda y accesorios* o *Hogar*.

## 2.4.1
- **👁️❤️ Visitas, favoritos y fechas reales en Anuncios:** ahora se consultan en paralelo las métricas reales de cada anuncio (`counters` y `modified_date` de Wallapop) con caché de 10 minutos, activando de verdad el diagnóstico (`🩺 Diagnóstico`), el filtro `🚀 Resubir (>20d)` y la auto-resubida diaria.
- **✅ Fix `Error de Wallapop (HTTP 400)` al guardar anuncios:** se respeta el límite de **640 caracteres** de descripción (y 50 en título) en la UI, backend y prompts de IA, y ahora se muestra el mensaje exacto de Wallapop si algún campo falla.

## 2.4.0
- **💼 Panel Empresarial (`💼 Negocio` en el Dashboard):** 4 pestañas nuevas: **📦 Ventas** (ventas reales de Wallapop en curso/completadas con botón para pasarlas al Dashboard), **📊 Trimestres** (T1–T4 con ingresos 3D, Web, gastos y neto), **👥 Clientes (CRM)** (clientes recurrentes y total gastado) y **⭐ Reputación** (media de estrellas, ventas y últimas reseñas).
- **📉 Barra de Punto de Equilibrio (Break-even):** muestra en el Dashboard cuánto te falta (o si ya has cubierto el 100%) para amortizar los gastos en bobinas y material.
- **🩺 Diagnóstico de Anuncios + `-1 €` para avisar a favoritos:** detecta anuncios con muchos favoritos sin cierre, falta de SEO o baja conversión, con acciones rápidas de **`-1 € (avisar ❤️)`** y **`✨ SEO + Resubir`**.
- **📈 Espía de Precio de Mercado (`search()`):** al publicar o editar un anuncio, consulta precio mínimo, mediana, máximo y competidores reales en Wallapop España.
- **🔥 Compradores calientes + ⭐ Rating en Chats + Chip `Pedir reseña`:** destaca conversaciones con intención de compra inmediata, muestra las estrellas de cada comprador y añade un toque rápido para pedir 5 estrellas post-venta.
- **🧠 Prompts Pro de IA + Margen máx. de regateo automático:** títulos optimizados con SEO Wallapop, venta cruzada 3D natural (colores/packs) y ajuste en *Ajustes* para autorizar un descuento automático (0%, 5%, 10% o 15%).

## 2.3.0
- **📅 Fecha de publicación, días, visitas y favoritos en cada anuncio:** ahora cada tarjeta de *Anuncios* muestra cuándo se publicó (ej. `2 dic · 20d`) junto a sus visitas (`👁️`) y favoritos (`❤️`).
- **🚀 Nueva pestaña/filtro `🚀 Resubir (>20d)` en Anuncios:** agrupa tus anuncios activos con más de 20 días y te permite resubirlos arriba en 1 toque (**`🚀 Resubir`** o **`✨ + IA`** para refrescar título y descripción antes de publicar).
- **🤖 Auto-resubida automática diaria en la Raspberry (Ajustes):** elige **1 al día (19:30)** o **2 al día (13:00 y 19:30)**, la antigüedad mínima (15/20/30/45 días) y si quieres que la IA mejore el texto, con aviso push cada vez que resube uno.

## 2.2.0
- **📸 Escáner IA de facturas y capturas de pedido (Bambu Lab, Amazon, tickets):** en *🧵 + Gasto*, sube una captura y la IA extrae todas las bobinas/gastos con su código, gramos y precio rebajado exacto para guardarlos todos de golpe.
- **🔁 Botón "Duplicar" visible en pedidos y gastos:** duplica cualquier bobina o pedido en 1 toque tanto desde la tarjeta del Dashboard como desde el editor.
- **📅 Filtro por mes + 📊 Gráfica de evolución mensual + 📤 Exportar CSV/Excel:** analiza tus ingresos, gastos y beneficio mes a mes y descarga tu contabilidad lista para Excel.
- **🚀 Resubir anuncio arriba en 1 toque:** en *Anuncios*, publica una copia nueva arriba del todo en Wallapop con tus mismas fotos y texto y borra automáticamente el anuncio antiguo (solo si el nuevo se publicó con éxito).

## 2.1.1
- **✏️ Editar gastos:** toca cualquier gasto/bobina en el Dashboard para modificar su concepto, importe, gramos o notas.
- **💶 Importes exactos con céntimos (`0,01 €`):** ya puedes introducir cualquier importe exacto (como `10,77 €`) en gastos, pedidos, anuncios y tarifas.
- **🤖 Botón `Auto ON / OFF` interactivo en la cabecera:** activa o desactiva las respuestas automáticas del Auto-piloto con un solo toque.
- **✓ / ✓✓ Estado de lectura en chats:** muestra si tus mensajes han sido enviados (`✓`), entregados (`✓✓`) o leídos (`✓✓` azul) tanto dentro del chat como en la lista de conversaciones.

## 2.1.0
- **🌐 Beneficios de Página Web y 🧵 Gastos de filamento en el Dashboard:** apunta ingresos de tu web aparte de los pedidos 3D y registra compras de bobinas/material para ver tu beneficio neto real (**Ingresos 3D + Web − Gastos**).
- **✅ Chats leídos sincronizados de verdad:** al abrir o responder un chat desaparece el contador de no leídos de forma persistente (sin volver a salir sin leer).
- **🔴 Globo numérico en el icono de la app móvil:** el icono de FabricadoEn3D en tu móvil muestra la cantidad de mensajes sin leer (Badging API).
- **📲 Tocar una notificación abre directamente ese chat:** tanto en mensajes nuevos como en avisos del Auto-piloto IA.
- **↻ Animación de carga al actualizar + auto-recarga al volver a la app:** refresca chats/pedidos al instante y recarga sola si hay una nueva versión desplegada.
- **⬅️ Gesto "Atrás" de Android mejorado:** cierra modales abiertos y vuelve al menú inicial en lugar de cerrar la app.
- **❄️ Descartar clientes fríos:** oculta de *Fríos (>3d)* los chats a los que ya hiciste seguimiento y no respondieron.
- **✨ Botón `✨ IA ON / OFF` en la cabecera:** activa o desactiva la Inteligencia Artificial con un toque y diferencia visual clara.
- **🗣️ Alexa solo para ventas por defecto** (con opción en Ajustes si prefieres también mensajes) y limpieza de la sección de avisos push de Home Assistant.

## 2.0.0
- **🔗 Crear Pedido 3D desde un chat (`🖨️+`):** extrae automáticamente con IA el nombre del cliente, pieza, precio acordado y notas del chat.
- **💰 Ofertas y contraofertas en el chat:** botones directos para **Aceptar**, **Rechazar** o **Contraofertar** sin abrir la app oficial de Wallapop.
- **🧮 Presupuestador 3D rápido:** calcula precio recomendado según tus tarifas, redacta el mensaje listo para copiar (con opción IA) y permite pasarlo a *Nuevo pedido 3D* en 1 toque.
- **❄️ Filtro y seguimiento de clientes fríos (>3 días):** detecta chats sin respuesta y permite seleccionarlos de golpe en *Seguimiento masivo*.
- **📊 Resumen semanal automático (domingos 21:00):** notificación push con pedidos entregados, beneficio neto, importe sin cobrar y chats gestionados por la IA.
- **🗣️ Avisos por voz en Alexa Echo:** elige tu altavoz Alexa y horario diurno (ej. 09:00–21:00) desde *Ajustes*.
- **✨ Historial de novedades** al tocar en la versión (`v2.0`) en la cabecera.

## 1.6.1
- **Nuevo icono limpio `app-icon.png`** (solo el extrusor 3D + diamante sin letras, centrado para la máscara circular de Android).
- **Nuevo icono transparente `badge.png`** para la barra de notificaciones de Android (elimina el cuadrado blanco).

## 1.6.0
- **🖨️ Dashboard inicial de Pedidos 3D (`FabricadoEn3D`):** pestaña principal en la barra inferior con **Beneficio de entregados**, **Ingresos**, **Costes**, **Sin cobrar**, filtros por estado y botón **`+ Nuevo pedido`**.
- **Tarifas de coste configurables** (filamento €/kg, luz €/h, desgaste €/h, tu tiempo €/h y embalaje) y cálculo automático de coste y beneficio en tiempo real.

## 1.5.1
- Cabeceras `Cache-Control: no-store` en `/sw.js`, `/` y `/manifest.json` para que Cloudflare nunca sirva un Service Worker antiguo en caché.

## 1.5.0
- **🎨 Identidad FabricadoEn3D:** logo propio en cabecera, pantalla de bloqueo, icono de la app móvil, notificaciones push e icono del add-on.
- **🔔 Fix de Web Push (VAPID):** formato de clave privada corregido para `pywebpush` manteniendo tu suscripción actual.
- **📅 Publicaciones programadas + ✨ Mejor hora IA:** programa anuncios con fecha y hora (o deja que la IA elija la mejor hora) para que la Raspberry los publique sola 24/7 con aviso push.

## 1.4.0
- **🔔 Notificaciones push nativas directamente en tu app de Wallapop (Web Push / VAPID):** activa los avisos en tu móvil desde *Ajustes → Notificaciones en esta app* y al pulsarlos se abre directamente tu app.

## 1.3.1
- Corregido el autocompletado de Chrome que rellenaba el buscador de chats con el usuario de Home Assistant.

## 1.3.0
- **🤖 Auto-piloto IA inteligente para chats:** responde automáticamente cuando está 100 % seguro según el anuncio y tus reglas, dice *"Déjame que lo mire y te confirmo"* (o queda en silencio según prefieras) ante dudas físicas y escala regateos/temas delicados con aviso push en Home Assistant.
- **📋 Registro de actividad IA** y memoria anti-repetición para no contestar chats antiguos ni duplicar respuestas.
- **Fix anti-duplicado** al enviar mensajes desde el chat.

## 1.2.2
- **Descripciones IA mucho más completas y visuales:** estructura con puntos e iconos (✨, ✅, 📦, 💬) y cierre cercano tanto al publicar desde foto como al mejorar anuncios.
- **Botón Cancelar** en la pantalla de publicar para descartar el borrador y limpiar fotos/campos.
- Cache-busting en assets para ver siempre los cambios al instante.

## 1.2.1
- Añadido el tramo **Pequeño (0–1 kg · envío más barato)** como opción por defecto al publicar.
- La IA ahora estima también el tamaño de paquete más barato para el artículo y se oculta el selector si se desactiva el envío.

## 1.2.0
- **Árbol oficial completo de las 859 subcategorías hoja de Wallapop** con buscador instantáneo en *Publicar*.
- **IA con precisión de subcategoría real:** al analizar una foto, Gemini selecciona el ID de categoría hoja exacto de Wallapop y ofrece 3 sugerencias alternativas con un toque.

## 1.1.2
- Reintento y salto automático a otro modelo de Gemini cuando hay picos de demanda (`HTTP 503` / `429`).

## 1.1.1
- Actualizado el modelo de Gemini a `gemini-3.5-flash-lite` con fallback automático.

## 1.1.0
- **✨ Publicar desde foto con IA (Gemini Vision):** sube una foto y genera título, descripción, estado, categoría y precio sugerido.
- **🤖 Respuestas IA con tono en chats:** *Amable*, *Seguimiento*, *Negociar firme* o *Quedada/Envío* (con plantillas locales si aún no has puesto clave de Gemini).
- **✨ Mejorar anuncios con IA:** optimiza título y descripción de anuncios existentes + enlace directo a Wallapop.
- **📣 Seguimiento masivo:** agrupa chats por artículo y envía recordatorios a los seleccionados con confirmación previa.
- **📊 Panel de inventario y filtros:** valor total en venta, contadores (activos, reservados, vendidos) y ordenación por precio.
- **🔔 Alertas push opcionales por Home Assistant:** aviso automático al móvil cuando recibes un mensaje nuevo.
- **📱 Service Worker (`sw.js`)** y ajuste de clave de Gemini / notificaciones directo desde la app.

## 1.0.1
- Cambio de puerto por defecto a `8199` para evitar conflictos con `8099`.

## 1.0.0
- Versión inicial con Ingress, PWA móvil, chats, anuncios y publicación con fotos.
