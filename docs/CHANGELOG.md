# Changelog

Todos los cambios relevantes de este proyecto se documentan en este archivo siguiendo el formato [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/).

[← Volver al README principal](../README.md)

## [1.0.0] - 2026-12-07

### Añadido
* **Autenticación OAuth 2.0:** flujo nativo con `urllib` para renovar `access_token` desde `refresh_token`, gestión del ciclo de vida de sesión (`SessionLifecycle`), trazas en consola y plantilla `credentials.example.json`.
* **Gestión de playlists:**
  * `list-playlists`: visualización en tabla ASCII con columnas `ID`, `Nombre`, `Canciones`, `Privacidad` y `Creada`, con ordenación (`--sort-by`, `--desc`).
  * `create-playlist`: creación con nombre (soportando espacios), descripción y privacidad (`private`, `unlisted`, `public`).
  * `delete-playlist`: borrado por `--id` o por `--name` con protección ante títulos duplicados.
* **Importación masiva desde CSV (`import-csv`):**
  * Compatibilidad con CSVs UTF-8 con BOM generados por Exportify.
  * Creación automática de la lista si no existe o añadido sobre lista existente con precarga en memoria.
  * Detección de duplicados en dos fases (clave canónica local + `video_id`).
  * Generación automática de informes `<Lista>.insertadas.csv`, `<Lista>.omitidas.csv` y `<Lista>.falladas.csv` (con columna `Motivo`), sanitizando caracteres no válidos en nombres de archivo.
  * Detección específica de `quotaExceeded` / `dailyLimitExceeded`, guardado seguro en `finally` ante cortes o `Ctrl+C`, y soporte para reintentar pasando `.falladas.csv` como entrada.
  * Reintento automático ante errores `HTTP 409 Conflict` y pausa configurable entre inserciones.
* **Caché local persistente (`track_cache.json`) y `sync-cache`:**
  * Indexación por clave canónica (`artista|titulo`) e `ISRC`.
  * Registro de pertenencia de cada canción a sus playlists (`playlists`).
  * Comando `sync-cache` para sembrar la caché con todas las listas de la cuenta.
* **Motores de búsqueda intercambiables (`--search-engine`):**
  * `official`: YouTube Data API v3 (`search.list`) sin dependencias externas y con puntuación priorizando pistas de audio (`- Topic` / `Official Audio`) sobre videoclips.
  * `ytmusic`: integración opcional bajo demanda con `ytmusicapi` (declarada en `requirements-optional.txt`) priorizando `filter="songs"` antes que `filter="videos"` para evitar consumo de cuota en búsquedas.
* **Normalización canónica única (`track_normalizer.py`):** unificación de ediciones (*Remastered*, *Live*, *Directo*, *Official Audio*, *Soundtrack*, *Acoustic*) para impedir duplicados de una misma canción en una lista.
* **Suite de tests unitarios:** cobertura con `unittest` para autenticación, gestión de listas, normalización, caché, buscadores e importación CSV.
* **Documentación:** `README.md`, `docs/CREDENTIALS.md`, `docs/USAGE.md` y `docs/CHANGELOG.md`.