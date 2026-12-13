# Guía de uso y ejemplos de ejecución

Todos los comandos se ejecutan desde la raíz del proyecto mediante `python -m src.cli`, indicando siempre el archivo de credenciales con `-c` / `--credentials`.

Si vas a usar el motor `--search-engine ytmusic`, activa primero el entorno virtual:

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
```

---

## 4. Sincronizar la caché local (`sync-cache`)

Recorre todas las listas de tu cuenta (1 unidad de cuota por cada 50 canciones) y guarda en `track_cache.json` el `video_id` y las playlists a las que pertenece cada tema.

```bash
# Sincronizar usando la ruta por defecto (track_cache.json)
python -m src.cli -c credentials.json sync-cache

# Usar una ruta personalizada para la caché
python -m src.cli -c credentials.json sync-cache --cache data/track_cache.json
```

---

## 5. Importar canciones desde CSV (`import-csv`)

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

## 6. Errores frecuentes y solución

* **`HTTP 400` al iniciar sesión:** El `refresh_token` ha caducado (pasa a los 7 días si tu app de Google Cloud está en modo *En pruebas*) o fue revocado. Sigue los pasos de [Renovar un `refresh_token` caducado](CREDENTIALS.md#6-renovar-un-refresh_token-caducado-http-400) para sustituirlo en `credentials.json` y, si quieres, pasar la app a *En producción*.
* **`Cuota diaria de YouTube Data API excedida` (`HTTP 403 / quotaExceeded`):** Has alcanzado las 10.000 unidades del día. Espera al reinicio diario (09:00 CET / 08:00 CEST en España) y relanza `import-csv` pasando el archivo `.falladas.csv`.
* **Error al usar `--search-engine ytmusic` (`ImportError`):** No está activado el entorno virtual o falta el paquete. Ejecuta `source .venv/bin/activate && pip install ytmusicapi`.
* **Múltiples listas con el mismo nombre:** Si existen dos playlists con el mismo título exacto, `delete-playlist --name` e `import-csv --name` se detendrán mostrando los IDs para evitar operar sobre la lista equivocada. Usa `list-playlists` y `delete-playlist --id` para resolver la duplicidad.