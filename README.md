# Social Media Downloader

Aplicación de escritorio con interfaz moderna (`customtkinter`) para descargar **imágenes y videos en la máxima calidad disponible** desde Instagram, TikTok, X/Twitter, YouTube y otras redes, usando [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) y [`gallery-dl`](https://github.com/mikf/gallery-dl).

## Características

- **Instagram:** publicaciones, reels, carruseles e historias (estas últimas requieren sesión).
- **Otras plataformas:** TikTok, X/Twitter, YouTube, Facebook, Reddit, Vimeo y cualquier sitio compatible con yt-dlp o gallery-dl.
- **Máxima calidad:** mejor video + mejor audio fusionados con ffmpeg e imágenes en resolución original.
- **Dos modos de acceso:**
  - *Sin sesión (anónimo):* contenido público.
  - *Con sesión:* cookies importadas desde Chrome, Edge, Firefox o Brave, o desde un archivo `cookies.txt` (formato Netscape).
- **Descarga por lotes:** una o varias URLs, una por línea.
- **Progreso en tiempo real:** barra general y por archivo, más un área de logs con marcas de tiempo (`HH:MM:SS`) y niveles (info, éxito, aviso, error).
- **Interfaz fluida:** la descarga corre en hilos (`threading` + `queue`), así que la ventana nunca se congela.
- **Cancelación segura** entre tareas.
- **Motores con respaldo:** si uno falla, prueba el otro automáticamente.

## Organización de los archivos

```
descargas/<plataforma>/<usuario_o_autor>/<YYYY-MM-DD>/<archivo>
```

Si falta algún metadato se usa `desconocido` y la fecha actual.

## Requisitos

- Python 3.9 o superior
- [ffmpeg](https://ffmpeg.org/) (para fusionar video y audio de máxima calidad)

| Sistema | Instalación de ffmpeg |
|---------|-----------------------|
| Windows | `winget install ffmpeg` |
| macOS   | `brew install ffmpeg` |
| Linux   | `sudo apt install ffmpeg` |

## Instalación

```bash
git clone https://github.com/TU_USUARIO/social-media-downloader.git
cd social-media-downloader
pip install -r requirements.txt
python app.py
```

O instalando las dependencias directamente:

```bash
pip install -U customtkinter "yt-dlp[default]" gallery-dl
```

## Uso

1. Pega una o varias URLs (una por línea).
2. Elige el modo: **Sin sesión** o **Con sesión**.
3. Elige la carpeta de destino.
4. Pulsa **Iniciar descarga**.

### Modo con sesión

- **Desde el navegador:** cierra el navegador antes de importar las cookies. Firefox es el más fiable.
- **Con `cookies.txt`:** expórtalo con una extensión como *Get cookies.txt LOCALLY* y cárgalo con **Examinar…**.
- En Chrome, Edge y Brave recientes sobre Windows, el cifrado "app-bound" suele impedir leer las cookies; en ese caso usa `cookies.txt`.

> ⚠️ Tus cookies equivalen a tu sesión iniciada. No las compartas ni las subas a ningún repositorio.

## Estructura del proyecto

| Archivo | Descripción |
|---------|-------------|
| `core.py` | Lógica de descarga y gestión de cookies (sin dependencia de la GUI) |
| `app.py` | Interfaz gráfica, hilos y cola de eventos |

## Limitaciones

- Instagram sin sesión suele estar limitado o bloqueado.
- Las historias de Instagram requieren sesión.
- Evita lotes muy grandes seguidos para no activar límites de la plataforma.
- Las plataformas cambian con frecuencia: si algo deja de funcionar, actualiza con `pip install -U yt-dlp gallery-dl`.

## Aviso legal

Descarga únicamente contenido propio o con permiso del autor y respeta los términos de servicio de cada plataforma. El autor no se hace responsable del uso que se dé a esta herramienta.

## Licencia

[MIT](LICENSE)
