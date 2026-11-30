# Music Ingest 0.12.3

Qobuz ahora tiene búsqueda de catálogo, importación acumulativa de Discover y un conector experimental de audio que conserva la fuente de cada pista. Las búsquedas se agrupan por fuente de forma predeterminada. Las tarjetas muestran el formato máximo anunciado; la selección de descarga se verifica contra el audio que autoriza Qobuz.

En **Fuentes → Qobuz** se muestra la URL exacta **https://play.qobuz.com/discover** y un exportador de sesión sin contraseña. El archivo generado incluye solo el token de audio en formato compatible con la importación de cookies. Las cookies rechazadas no reemplazan una conexión válida; las sesiones revocadas se desconectan y se invalidan sus cachés.

El HTML suma referencias de música; no concede acceso al audio. El archivo de sesión es privado y permite usar la cuenta mientras su credencial sea válida. No debe compartirse ni publicarse.

## Validación

Se incluyen pruebas automatizadas de permisos, aislamiento, sesión, formato, exportación sin datos de perfil y ausencia de sustitución silenciosa por YouTube Music. **La reproducción y descarga completa con una sesión real vigente de Qobuz sigue pendiente de verificación.**

## Actualizar

Cambiá la imagen de tu Compose a `ghcr.io/lincktendo/music-ingest:0.12.3`, conservando los volúmenes, y ejecutá:

```sh
docker compose pull
docker compose up -d
```
