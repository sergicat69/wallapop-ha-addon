# Wallapop Manager (Add-on de Home Assistant + App PWA)

Aplicación móvil (PWA) y panel integrado en Home Assistant (Ingress) para gestionar tus **chats**, **anuncios** y **publicaciones con fotos** en Wallapop 24/7 desde tu Raspberry Pi 4 con el ordenador apagado.

## Instalación en Home Assistant desde GitHub

1. Sube esta carpeta a un repositorio nuevo en tu cuenta de **GitHub** (puede ser público para añadirlo directo en Home Assistant).
2. En **Home Assistant** (incluso desde el móvil):
   - Ve a **Ajustes → Aplicaciones / Complementos → Tienda de complementos**.
   - Pulsa el menú de los tres puntos (**⋮**) arriba a la derecha → **Repositorios**.
   - Pega la URL de tu repositorio de GitHub y pulsa **Añadir**.
3. Recarga la tienda, busca **Wallapop Manager** y pulsa **Instalar**.
4. En la pestaña **Configuración** del add-on (opcional):
   - `app_password`: contraseña privada si quieres abrirla como **app independiente (PWA)** fuera de Home Assistant (por Cloudflare Tunnel, Tailscale o red local).
   - `gemini_api_key`: tu clave de Gemini (opcional) para activar el botón **✨ Sugerir con IA** en los chats.
5. Activa **Mostrar en la barra lateral** e **Iniciar al arrancar**, y pulsa **Iniciar**.

## Primer inicio de sesión en Wallapop

1. Abre **Wallapop** en el menú lateral de Home Assistant → pestaña **Sesión**.
2. Pega la cadena completa de `Cookie:` de `es.wallapop.com` (desde Chrome/Edge → F12 → Network → Doc → `wall` → Request Headers → `Cookie`) y pulsa **Guardar y verificar cookies**.
3. La sesión se guarda de forma persistente en `/data/.config/wallapop-mcp/` y se renueva automáticamente.

## Usarla como App independiente en el móvil (sin entrar en Home Assistant)

- Expón el puerto `8099` de tu Raspberry Pi mediante el add-on de **Cloudflared** (Cloudflare Tunnel) o **Tailscale**.
- Abre esa URL en Chrome (Android) o Safari (iPhone) → **Añadir a pantalla de inicio**.
- Tendrás tu propio icono **Wallapop** a pantalla completa, protegido con tu `app_password`.
