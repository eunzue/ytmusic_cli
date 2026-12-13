# Changelog

Todos los cambios relevantes de este proyecto se documentan en este archivo siguiendo el formato [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/).

[← Volver al README principal](../README.md)

## [1.1.0] - 2026-12-13

### Añadido
- **Estadísticas de listas (`playlist-stats`):** nuevo subcomando y módulo (`src/playlist_stats.py`) para analizar una playlist por `--name` o `--id` reutilizando la caché local y los canales `- Topic` sin llamadas extra a `ytmusicapi`. Muestra total de canciones y únicas, proporción de audio oficial frente a videoclips, porcentaje de clasificación verificada, ranking **Top N** de artistas (`--top`) y detección de duplicados (tanto repeticiones del mismo `video_id` como versiones alternativas).
- **Verificación de audio oficial (`sync-cache --verify-audio`):**
  - Nuevo verificador `YTMusicAudioVerifier` en `src/track_search.py` para comprobar `MUSIC_VIDEO_TYPE_ATV` con `ytmusicapi` sin consumir cuota de YouTube Data API v3 y con degradación segura ante errores de red.
  - Nuevo campo `audio_verified` en la caché local (`track_cache.json`) que protege las clasificaciones verificadas frente a sincronizaciones no verificadas, con guardado seguro ante interrupciones (`Ctrl+C`).
- **Tests unitarios:** nuevas suites `tests/test_playlist_stats.py` y `tests/test_audio_classification.py` (26 tests en total sin conexión a APIs externas).
- **Documentación:** actualizados `README.md`, `docs/USAGE.md` y `docs/CHANGELOG.md` con los nuevos subcomandos, flags y arquitectura.

### Corregido
- **Soporte Unicode en normalización (`src/track_normalizer.py`):** se actualizó `_NON_ALNUM_RE` y `strip_accents` para conservar caracteres alfanuméricos de alfabetos no latinos (japonés, coreano, cirílico, etc.) y marcas japonesas *dakuten/handakuten* (`\u3099`, `\u309a`), manteniendo la eliminación de tildes en alfabeto latino y evitando falsos duplicados en canciones con títulos no latinos.

## [1.0.0] - 2026-12-07

### Añadido
- **Autenticación OAuth 2.0:** flujo nativo con `urllib` para renovar `access_token` desde `refresh_token`, gestión del ciclo de vida de sesión (`SessionLifecycle`), trazas en consola y plantilla `credentials.example.json`.
- **Gestión de playlists:**
  - `list-playlists`: visualización en tabla ASCII con columnas `ID`, `Nombre`, `Canciones`, `Privacidad` y `Creada`, con ordenación (`--sort-by`, `--desc`).
  - `create-playlist`: creación con nombre (soportando espacios), descripción y privacidad (`private`, `unlisted`, `public`).
  - `delete-playlist`: borrado por `--id` o por `--name` con protección ante títulos duplicados.
- **Importación masiva desde CSV (`import-csv`):**
  - Compatibilidad con CSVs UTF-8 con BOM generados por Exportify.
  - Creación automática de la lista si no existe o añadido sobre lista existente con precarga en memoria.
  - Detección de duplicados en dos fases (clave canónica local + `video_id`).
  - Generación automática de informes `<Lista>.insertadas.csv`, `<Lista>.omitidas.csv` y `<Lista>.falladas.csv` (con columna `Motivo`), sanitizando caracteres no válidos en nombres de archivo.
  - Detección específica de `quotaExceeded` / `dailyLimitExceeded`, guardado seguro en `finally` ante cortes o `Ctrl+C`, y soporte para reintentar pasando `.falladas.csv` como entrada.
  - Reintento automático ante errores `HTTP 409 Conflict` y pausa configurable entre inserciones.
- **Caché local persistente (`track_cache.json`) y `sync-cache`:**
  - Indexación por clave canónica (`artista|titulo`) e `ISRC`.
  - Registro de pertenencia de cada canción a sus playlists (`playlists`).
  - Comando `sync-cache` para sembrar la caché con todas las listas de la cuenta.
- **Motores de búsqueda intercambiables (`--search-engine`):**
  - `official`: YouTube Data API v3 (`search.list`) sin dependencias externas y con puntuación priorizando pistas de audio (`- Topic` / `Official Audio`) sobre videoclips.
  - `ytmusic`: integración opcional bajo demanda con `ytmusicapi` (declarada en `requirements-optional.txt`) priorizando `filter="songs"` antes que `filter="videos"` para evitar consumo de cuota en búsquedas.
- **Normalización canónica única (`track_normalizer.py`):** unificación de ediciones (*Remastered*, *Live*, *Directo*, *Official Audio*, *Soundtrack*, *Acoustic*) para impedir duplicados de una misma canción en una lista.
- **Suite de tests unitarios:** cobertura con `unittest` para autenticación, gestión de listas, normalización, caché, buscadores e importación CSV.
- **Documentación:** `README.md`, `docs/CREDENTIALS.md`, `docs/USAGE.md` y `docs/CHANGELOG.md`.