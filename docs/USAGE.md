# Guía de uso y ejemplos de ejecución

Todos los comandos se ejecutan desde la raíz del proyecto mediante `python -m src.cli`, indicando siempre el archivo de credenciales con `-c` / `--credentials`.

Si vas a usar el motor `--search-engine ytmusic`, el flag `--verify-audio` o el subcomando `upgrade-to-audio` (que usa `ytmusic` por defecto), activa primero el entorno virtual:

```bash
source .venv/bin/activate
```

[← Volver al README principal](../README.md) | [Configurar credenciales →](CREDENTIALS.md)

---

## 1. Verificar sesión y consultar ayuda

```bash
# Comprobar que las credenciales y el refresh_token son válidos
python -m src.cli -c credentials.json

# Ver ayuda general o de un subcomando concreto
python -m src.cli --help
python -m src.cli import-csv --help
python -m src.cli playlist-stats --help
python -m src.cli remove-duplicates --help
python -m src.cli upgrade-to-audio --help
```

---

## 2. Listar playlists (`list-playlists`)

Muestra una tabla con `ID`, `Nombre`, `Canciones`, `Privacidad` y `Creada`.

```bash
# Orden por defecto (nombre ascendente A-Z)
python -m src.cli -c credentials.json list-playlists

# Ordenar por número de canciones (de mayor a menor)
python -m src.cli -c credentials.json list-playlists --sort-by tracks --desc

# Ordenar por fecha de creación (más recientes primero)
python -m src.cli -c credentials.json list-playlists --sort-by created --desc

# Ordenar por privacidad (private, public, unlisted)
python -m src.cli -c credentials.json list-playlists --sort-by privacy
```

---

## 3. Crear y borrar playlists (`create-playlist` / `delete-playlist`)

Usa comillas dobles cuando el nombre incluya espacios.

```bash
# Crear lista privada (privacidad por defecto)
python -m src.cli -c credentials.json create-playlist \
  --name "Lista nueva de canciones de punk"

# Crear lista con descripción y privacidad personalizada (private | unlisted | public)
python -m src.cli -c credentials.json create-playlist \
  --name "Entrenamiento" \
  --description "Temas rápidos para correr" \
  --privacy unlisted

# Borrar lista por nombre (aborta si existe más de una lista con el mismo título)
python -m src.cli -c credentials.json delete-playlist \
  --name "Lista nueva de canciones de punk"

# Borrar lista por su ID exacto (obtenido con list-playlists)
python -m src.cli -c credentials.json delete-playlist \
  --id PLxxxxxxxxxxxxxxxxxxxxxxxx

# Borrar lista indicando una ruta personalizada de caché local
python -m src.cli -c credentials.json delete-playlist \
  --name "Lista nueva de canciones de punk" \
  --cache data/track_cache.json
```

### Sincronización automática con `track_cache.json`

- Al borrar una playlist (tanto por `--name` como por `--id`), primero se ejecuta el borrado en YouTube y, solo si responde correctamente, se retira el nombre de esa lista de todas las entradas de la caché local.
- La limpieza es **no destructiva**: nunca elimina entradas de `by_key` ni códigos `ISRC` (aunque `playlists` quede vacío `[]`), para seguir aprovechando el `video_id` y `audio_verified` en futuras importaciones.
- Si el archivo de caché indicado en `--cache` no existe en disco, no se crea ninguno nuevo y se informa por consola.

---

## 4. Sincronizar la caché local (`sync-cache`)

Recorre todas las listas de tu cuenta (1 unidad de cuota por cada 50 canciones) y guarda en `track_cache.json` el `video_id`, los metadatos básicos y las playlists a las que pertenece cada tema.

```bash
# Sincronizar usando la ruta por defecto (track_cache.json)
python -m src.cli -c credentials.json sync-cache

# Sincronizar y verificar con ytmusicapi las pistas dudosas (0 cuota extra)
python -m src.cli -c credentials.json sync-cache --verify-audio

# Usar una ruta personalizada para la caché
python -m src.cli -c credentials.json sync-cache --cache data/track_cache.json
```

### Notas sobre `--verify-audio` y caché Unicode

- **Sin consumo adicional de cuota:** `--verify-audio` consulta `ytmusicapi` únicamente para las canciones que no provienen de canales `- Topic` ni están ya marcadas como `audio_verified: true` en la caché, confirmando si son pista de audio oficial (`MUSIC_VIDEO_TYPE_ATV`) o videoclip.
- **Guardado seguro ante interrupciones:** si detienes la ejecución con `Ctrl+C`, todo el progreso verificado hasta ese momento se guarda igualmente en `track_cache.json`.
- **Actualización de títulos no latinos:** tras la mejora de soporte Unicode en el normalizador, ejecutar `sync-cache` regenera las claves canónicas de canciones en alfabetos no latinos (japonés, coreano, cirílico, etc.) para evitar colisiones.

---

## 5. Estadísticas de una lista (`playlist-stats`)

Analiza una lista concreta reutilizando la caché local y los canales `- Topic` (sin realizar llamadas extra a `ytmusicapi`) para mostrar:

- Total de canciones y canciones únicas.
- Reparto entre audio oficial y videoclips/otros, junto con el porcentaje de clasificación verificada.
- Ranking **Top N** de artistas (agrupados sin distinguir mayúsculas/minúsculas).
- Detección de canciones duplicadas.

```bash
# Analizar por nombre de lista (Top 10 artistas por defecto)
python -m src.cli -c credentials.json playlist-stats \
  --name "Nu Metal 2000s"

# Analizar por ID exacto mostrando el Top 15 de artistas
python -m src.cli -c credentials.json playlist-stats \
  --id PLxxxxxxxxxxxxxxxxxxxxxxxx \
  --top 15

# Usar una caché personalizada
python -m src.cli -c credentials.json playlist-stats \
  --name "Nu Metal 2000s" \
  --cache data/track_cache.json
```

### Ejemplo de salida e interpretación de duplicados

```text
=== Estadísticas de 'Nu Metal 2000s' ===
Total de canciones : 120 (118 únicas)
Audio oficial      : 115 (95.8%)
Videoclips / otros : 5 (4.2%)
Clasif. verificada : 120/120 (100.0%)
Duplicados         : 2 temas (2 repeticiones extra)

Top 5 artistas:
1. Korn (12)
2. Slipknot (10)
   ...

Canciones duplicadas:
- Korn - Blind (x2, videoIds: VID_1)
- Slipknot - Duality (x2, videoIds: VID_A, VID_B)
```

- **Un único `videoId` con `(x2)` o más:** el mismo vídeo está literalmente repetido varias veces dentro de la lista.
- **Varios `videoIds` distintos:** corresponde a la misma canción normalizada en diferentes versiones (por ejemplo, versión *single* y versión de *álbum*, o edición explícita/limpia).

---

## 6. Eliminar duplicados (`remove-duplicates`)

Detecta canciones repetidas dentro de una lista y construye un plan de conservación y borrado. Por seguridad, **se ejecuta en modo simulación (`--dry-run`) por defecto**: muestra qué conservaría, qué eliminaría y la cuota estimada sin modificar la lista ni gastar cuota de escritura.

```bash
# Simular la limpieza por nombre de lista (clave canónica, sin borrar nada)
python -m src.cli -c credentials.json remove-duplicates \
  --name "Nu Metal 2000s"

# Simular por ID exacto limitando solo a repeticiones del mismo videoId
python -m src.cli -c credentials.json remove-duplicates \
  --id PLxxxxxxxxxxxxxxxxxxxxxxxx \
  --exact-only

# Ejecutar el borrado real por clave canónica
python -m src.cli -c credentials.json remove-duplicates \
  --name "Nu Metal 2000s" \
  --apply

# Ejecutar el borrado real únicamente para videoId idénticos
python -m src.cli -c credentials.json remove-duplicates \
  --name "Nu Metal 2000s" \
  --exact-only \
  --apply

# Usar una ruta personalizada para la caché local
python -m src.cli -c credentials.json remove-duplicates \
  --name "Nu Metal 2000s" \
  --cache data/track_cache.json
```

### Opciones disponibles

| Opción | Descripción |
| :--- | :--- |
| `--name "NOMBRE"` | Nombre exacto de la lista (falla si hay varias con el mismo nombre para evitar ambigüedad). |
| `--id PLAYLIST_ID` | ID exacto de la lista (mutuamente excluyente con `--name`). |
| `--exact-only` | Agrupa únicamente por `videoId` idéntico; ignora versiones alternativas o remasters con distinta ID. |
| `--apply` | Ejecuta el borrado real en YouTube (`playlistItems.delete`). Sin este flag solo simula. |
| `--cache RUTA` | Ruta al archivo JSON de caché local (por defecto: `track_cache.json`). |

### Criterio de conservación, caché y cuota

En cada grupo duplicado se conserva **1 único elemento** siguiendo este orden de prioridad (en caso de empate, se mantiene la primera aparición en la lista):

1. Pista de canal `- Topic`.
2. Pista de audio oficial verificada en caché (`audio_verified: true`).
3. Pista clasificada como audio por heurística.
4. Videoclip u otros.

- **Sincronización con la caché (`--apply`):** si `track_cache.json` existe en disco, actualiza las entradas existentes hacia el `video_id` conservado únicamente cuando apuntaban a un duplicado eliminado o la pista conservada mejora la calidad de audio (**nunca degrada** un audio verificado a videoclip ni crea registros nuevos). Los cambios se guardan en un único `save()` protegido frente a `QuotaExceededError` y `Ctrl+C`.
- **Simulación (sin `--apply`):** solo lecturas (`1 unidad` por página de 50 elementos).
- **Ejecución (`--apply`):** **50 unidades** por cada elemento borrado (`playlistItems.delete`). Si salta `QuotaExceededError`, el borrado se detiene al instante e informa cuántos elementos quedaron pendientes.

---

## 7. Actualizar videoclips a audio oficial (`upgrade-to-audio`)

Detecta los videoclips presentes en una lista y los sustituye por su pista oficial de audio (`songs` en `ytmusicapi` o canal `- Topic` en API oficial), **conservando la posición original** en la playlist. Por seguridad, **se ejecuta en modo simulación (`--dry-run`) por defecto**.

```bash
# Simular la actualización (usa --search-engine ytmusic por defecto: 0 cuota de búsqueda)
python -m src.cli -c credentials.json upgrade-to-audio \
  --name "Nu Metal 2000s"

# Simular por ID exacto
python -m src.cli -c credentials.json upgrade-to-audio \
  --id PLxxxxxxxxxxxxxxxxxxxxxxxx

# Probar primero aplicando solo las 5 primeras sustituciones seguras
python -m src.cli -c credentials.json upgrade-to-audio \
  --name "Nu Metal 2000s" \
  --limit 5 \
  --apply

# Ejecutar todas las sustituciones seguras de la lista
python -m src.cli -c credentials.json upgrade-to-audio \
  --name "Nu Metal 2000s" \
  --apply

# Usar la API oficial para buscar (sin ytmusicapi; añade 100 uds por búsqueda externa)
python -m src.cli -c credentials.json upgrade-to-audio \
  --name "Nu Metal 2000s" \
  --search-engine official \
  --limit 10 \
  --apply

# Indicar una ruta personalizada de caché local
python -m src.cli -c credentials.json upgrade-to-audio \
  --name "Nu Metal 2000s" \
  --cache data/track_cache.json
```

### Opciones disponibles

| Opción | Descripción |
| :--- | :--- |
| `--name "NOMBRE"` | Nombre exacto de la lista (falla si hay varias con el mismo nombre para evitar ambigüedad). |
| `--id PLAYLIST_ID` | ID exacto de la lista (mutuamente excluyente con `--name`). |
| `--search-engine` | Motor de búsqueda de audio oficial: `ytmusic` *(por defecto, 0 cuota)* u `official`. |
| `--limit N` | Máximo de **sustituciones aplicables** (con reemplazo seguro) a incluir en la ejecución. |
| `--apply` | Ejecuta las sustituciones reales en YouTube. Sin este flag solo simula. |
| `--cache RUTA` | Ruta al archivo JSON de caché local (por defecto: `track_cache.json`). |

### Reglas de seguridad, orden y cuota

- **Validación estricta de coincidencia:** un reemplazo solo se acepta si es pista de audio oficial confirmada (sin *fallback* a videoclips), tiene distinto `videoId` y coincide exactamente en clave canónica (`artista|titulo`), protegiendo frente a *covers* o canciones de distinto artista con el mismo título.
- **Omisiones automáticas:**
  - Videoclips de versiones especiales (`live`, `directo`, `en vivo`, `acoustic`, `acústico`, `unplugged`, `cover`, `remix`, `karaoke`, `instrumental`, `session`).
  - Canciones cuya pista de audio oficial ya existe en la propia lista (en ese caso indica usar `remove-duplicates`).
- **Atajo por caché:** si `track_cache.json` ya tiene un `video_id` de audio oficial verificado (`audio_verified: true`) para esa canción procedente de otra lista, se reutiliza sin hacer búsqueda externa.
- **Orden seguro (*insertar → borrar*) y posición intacta:** primero inserta la pista de audio oficial en el índice `position` original y solo después elimina el videoclip antiguo. Así nunca se pierde una canción si falla la red o se agota la cuota. Si ocurriera una *sustitución parcial* (inserción correcta pero error al borrar), ajusta automáticamente el desplazamiento de posición para el resto del lote e indica limpiar el videoclip sobrante con `remove-duplicates`.
- **Sincronización de caché (`--apply`):** si `track_cache.json` ya existe en disco, actualiza o registra el nuevo `video_id` como `audio_verified: true` preservando `playlists` e `ISRC`, guardando en `finally:` ante `QuotaExceededError` o `Ctrl+C`. Nunca crea el archivo si no existía.
- **Cuota y presupuesto diario:**
  - **Simulación con `ytmusic`:** ~1 unidad por página de 50 canciones (búsquedas gratis).
  - **Ejecución (`--apply`) con `ytmusic`:** **100 unidades por canción** (50 insertar + 50 borrar; ~95–100 sustituciones/día). El informe indica siempre si el lote cabe en el límite diario de 10.000 unidades o sugiere usar `--limit 95`.

---

## 8. Importar canciones desde CSV (`import-csv`)

Compatible con CSVs exportados desde [Exportify](https://exportify.net/) (UTF-8 con BOM, columnas mínimas `Track Name` y `Artist Name(s)`).

```bash
# Modo híbrido recomendado (búsqueda con ytmusicapi = 0 cuota; inserción oficial = 50 uds/tema)
python -m src.cli -c credentials.json import-csv \
  --name "Nu Metal 2000s" \
  --csv "/ruta/origen/NU_METAL.csv" \
  --search-engine ytmusic

# Modo 100 % API oficial (sin dependencias externas; 150 uds/tema nuevo, 50 uds si está en caché)
python -m src.cli -c credentials.json import-csv \
  --name "Lista nueva de canciones de punk" \
  --csv "/ruta/origen/punk.csv" \
  --search-engine official

# Indicar privacidad si la lista no existe y debe crearse
python -m src.cli -c credentials.json import-csv \
  --name "Rock Clásico" \
  --csv "/ruta/origen/rock.csv" \
  --search-engine ytmusic \
  --privacy unlisted
```

### Ficheros generados tras cada importación

En la misma carpeta que el CSV de entrada se generan (sobrescribiéndose en cada ejecución) tres informes con la cabecera original intacta:

| Fichero | Contenido |
| :--- | :--- |
| `<Nombre lista>.insertadas.csv` | Canciones añadidas con éxito en esta ejecución. |
| `<Nombre lista>.omitidas.csv` | Canciones que ya estaban presentes en la lista destino (o repetidas en el CSV). |
| `<Nombre lista>.falladas.csv` | Canciones no encontradas, con error de API o pendientes tras agotar cuota, con una columna extra `Motivo`. |

*(Si el nombre de la lista contiene caracteres no válidos para el sistema de archivos como `/` o `:`, se sustituyen por `_` únicamente en los nombres de los CSV de salida).*

### Reanudar al día siguiente tras agotar la cuota

Cuando salta el límite diario, el script detiene las inserciones y guarda las canciones restantes en `.falladas.csv`. Al día siguiente puedes pasar ese mismo archivo como entrada; el CLI elimina automáticamente la columna `Motivo` previa:

```bash
python -m src.cli -c credentials.json import-csv \
  --name "Nu Metal 2000s" \
  --csv "/ruta/origen/Nu Metal 2000s.falladas.csv" \
  --search-engine ytmusic
```

---

## 9. Errores frecuentes y solución

- **`HTTP 400` al iniciar sesión:** El `refresh_token` ha caducado (pasa a los 7 días si tu app de Google Cloud está en modo *En pruebas*) o fue revocado. Sigue los pasos de [Renovar un `refresh_token` caducado](CREDENTIALS.md#6-renovar-un-refresh_token-caducado-http-400) para sustituirlo en `credentials.json` y, si quieres, pasar la app a *En producción*.
- **`HTTP 401` (`unauthorized_client`) al iniciar sesión:** El `refresh_token` no pertenece al `client_id` / `client_secret` configurado en `credentials.json` (habitual si en OAuth 2.0 Playground no se marcó la casilla *Use your own OAuth credentials* antes de autorizar). Regenera el `refresh_token` con tus credenciales propias marcadas.
- **`Cuota diaria de YouTube Data API excedida` (`HTTP 403 / quotaExceeded`):** Has alcanzado las 10.000 unidades del día. Espera al reinicio diario (09:00 CET / 08:00 CEST en España) y relanza `import-csv` pasando el archivo `.falladas.csv`, vuelve a ejecutar `remove-duplicates --apply` o continúa `upgrade-to-audio --apply` (usando `--limit 95` si quedan muchos videoclips).
- **Sustituciones parciales en `upgrade-to-audio --apply`:** Ocurre si se insertó el audio oficial pero falló el borrado del videoclip antiguo (por error HTTP puntual o corte de cuota justo entre ambas llamadas). La canción está a salvo; ejecuta `remove-duplicates --name "<Lista>" --apply` para eliminar el videoclip sobrante.
- **Error al usar `--search-engine ytmusic`, `--verify-audio` o `upgrade-to-audio` (`ImportError`):** No está activado el entorno virtual o falta el paquete. Ejecuta `source .venv/bin/activate && pip install ytmusicapi`.
- **Múltiples listas con el mismo nombre:** Si existen dos playlists con el mismo título exacto, `delete-playlist --name`, `import-csv --name`, `playlist-stats --name`, `remove-duplicates --name` y `upgrade-to-audio --name` se detendrán mostrando los IDs para evitar operar sobre la lista equivocada. Usa `list-playlists` para ver los IDs y pasa `--id` (o elimina la lista duplicada con `delete-playlist --id`).