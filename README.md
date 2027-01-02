# ytmusic_cli

Herramienta de línea de comandos (CLI) en Python para gestionar listas de reproducción de YouTube Music e importar canciones masivamente desde archivos CSV exportados con [Exportify](https://exportify.net/).

Está diseñada con arquitectura desacoplada (Puertos y Adaptadores), prioridad por la biblioteca estándar de Python (`urllib`), optimización estricta de la cuota diaria de YouTube Data API v3 y soporte opcional para búsqueda y verificación de audio sin cuota mediante `ytmusicapi`.

## Documentación detallada

- **[Guía de credenciales OAuth 2.0](docs/CREDENTIALS.md):** Cómo crear el proyecto en Google Cloud, obtener el `refresh_token` con OAuth 2.0 Playground y configurar `credentials.json`.
- **[Guía de uso y ejemplos](docs/USAGE.md):** Referencia completa de subcomandos, flujos de importación, limpieza de duplicados, actualización a audio oficial y resolución de errores frecuentes.
- **[Historial de cambios (Changelog)](docs/CHANGELOG.md):** Registro de versiones y funcionalidades incorporadas.

---

## Características principales

- **Gestión completa de listas:** listar en formato tabla (con ordenación), crear y borrar listas por nombre o por ID exacto. Al borrar una lista (`delete-playlist`), se desasocia automáticamente de `track_cache.json` si el fichero existe, sin perder los `video_id` ni los códigos `ISRC` cacheados.
- **Importación inteligente desde CSV (Exportify):**
  - Crea la lista automáticamente si no existe o añade temas a una existente.
  - Precarga en memoria los temas actuales de la lista destino para evitar duplicados antes de gastar cuota.
  - Genera tres informes CSV en la misma carpeta de origen: `<Lista>.insertadas.csv`, `<Lista>.omitidas.csv` y `<Lista>.falladas.csv` (con columna adicional `Motivo`).
  - Detecta `quotaExceeded` / `dailyLimitExceeded`, detiene el proceso y vuelca las canciones pendientes a `.falladas.csv` para reanudar al día siguiente.
- **Caché local persistente y sincronizada (`track_cache.json`):** guarda la relación entre cada canción normalizada (`artista|titulo`), su `ISRC`, su `video_id`, si es pista de audio verificada (`audio_verified`) y las listas a las que pertenece. Incluye `sync-cache` (`--verify-audio`) y se mantiene coherente de forma no destructiva tras `delete-playlist`, `remove-duplicates --apply` y `upgrade-to-audio --apply`.
- **Estadísticas de listas (`playlist-stats`):** analiza cualquier lista por nombre o ID mostrando total de canciones y únicas, proporción de audio oficial frente a videoclips, porcentaje de clasificación verificada, ranking **Top N** de artistas y detección de duplicados (exactos y versiones alternativas).
- **Limpieza segura de duplicados (`remove-duplicates`):** detecta y elimina canciones repetidas por clave canónica o solo por `videoId` exacto (`--exact-only`), conservando siempre la mejor pista disponible (`- Topic` > audio verificado > audio heurístico > videoclip). Se ejecuta en **modo simulación por defecto** (`--dry-run`), sincroniza `track_cache.json` sin degradar nunca una pista mejor y guarda por lotes de forma segura ante cortes de cuota o `Ctrl+C`.
- **Actualización de videoclips a audio oficial (`upgrade-to-audio`):** sustituye videoclips por pistas oficiales de audio (`songs` / `- Topic`) conservando la **posición original** en la lista y usando `--search-engine ytmusic` por defecto (0 uds en búsqueda).
  - Opera en **modo simulación por defecto** (`--dry-run`), mostrando el presupuesto diario de cuota y admitiendo `--limit N` (sobre sustituciones aplicables).
  - Aplica validación estricta de clave canónica (`artista|titulo`) y omite versiones especiales (*Live*, *Directo*, *Acoustic*, *Cover*, *Remix*, etc.) o temas que ya tengan audio en la lista.
  - Ejecuta en orden estricto **insertar → borrar** (con ajuste de `position_offset` ante fallos parciales) para no perder nunca una canción.
- **Prioridad de audio sobre videoclip:** tanto el buscador oficial como `ytmusicapi` priorizan pistas oficiales de audio (`- Topic` / `songs` / `MUSIC_VIDEO_TYPE_ATV`) frente a videoclips o directos.
- **Normalización canónica única con soporte Unicode:** colapsa ediciones alternativas (*Remastered*, *Live*, *Directo*, *Official Audio*, *Soundtrack*, *Acoustic*) y elimina diacríticos latinos, preservando caracteres de alfabetos no latinos (japonés, coreano, cirílico, etc.) para evitar falsos duplicados.

---

## Arquitectura del proyecto

El proyecto separa el dominio y los contratos (`Protocol`) de las implementaciones concretas contra YouTube y el sistema de ficheros:

```text
ytmusic_cli/
├── src/
│   ├── domain.py                # Entidades, enums, excepciones y reglas de negocio
│   ├── ports.py                 # Protocolos (AuthGateway, PlaylistGateway, TrackSearchGateway, AudioVerificationGateway)
│   ├── config_loader.py         # Carga y validación de credentials.json
│   ├── google_auth.py           # Flujo OAuth 2.0 (refresh -> access_token)
│   ├── session_runner.py        # Ciclo de vida de sesión y trazas por consola
│   ├── youtube_playlists.py     # Adaptador YouTube Data API v3 (playlists y playlistItems con soporte de position)
│   ├── playlist_mutations.py    # Coordinación de borrados en YouTube y sincronización no destructiva de caché
│   ├── playlist_presenter.py    # Ordenación y renderizado de tablas ASCII
│   ├── playlist_stats.py        # Análisis de estadísticas (audio/vídeo, top artistas y duplicados)
│   ├── playlist_deduplicator.py # Planificación y ejecución segura de limpieza de duplicados
│   ├── playlist_upgrader.py     # Planificación estricta y sustitución segura de videoclips por audio oficial
│   ├── track_normalizer.py      # Normalización canónica Unicode, detección de versiones especiales y heurísticas
│   ├── track_cache.py           # Repositorio JSON local (track_cache.json)
│   ├── track_search.py          # Motores de búsqueda (official/ytmusicapi, modo audio_only) y verificador ATV
│   ├── playlist_importer.py     # Casos de uso: sync-cache e import-csv
│   └── cli.py                   # Punto de entrada y definición de subcomandos
├── tests/                       # Suite offline de 63 tests unitarios (unittest, sin conexión externa)
├── docs/
│   ├── CHANGELOG.md             # Historial de versiones
│   ├── CREDENTIALS.md           # Guía de configuración OAuth 2.0
│   └── USAGE.md                 # Guía de comandos y ejemplos
├── credentials.example.json     # Plantilla de configuración OAuth 2.0
├── requirements-optional.txt    # Dependencia opcional (ytmusicapi)
└── README.md
```

---

## Consumo de cuota y motores de búsqueda

YouTube Data API v3 asigna **10.000 unidades/día** (reinicio a medianoche hora del Pacífico: 09:00 CET / 08:00 CEST en España):

| Operación | Endpoint | Coste |
| :--- | :--- | :---: |
| Listar playlists / leer 50 temas | `playlists.list` / `playlistItems.list` | 1 unidad |
| Crear / borrar playlist / insertar o eliminar tema | `playlists.*` / `playlistItems.insert` / `playlistItems.delete` | 50 unidades |
| Sustituir videoclip por audio (`upgrade-to-audio --apply`) | `playlistItems.insert` + `playlistItems.delete` | 100 unidades |
| Buscar canción (API oficial) | `search.list` | 100 unidades |
| Buscar / verificar audio (`ytmusic` / `--verify-audio`) | `ytmusicapi` (`search` / `get_song`) | 0 unidades |

El motor de búsqueda se elige con `--search-engine` (por defecto `official` en `import-csv` y `ytmusic` en `upgrade-to-audio`):

| Operación y motor | Coste por tema | Tope diario aprox. | Dependencias |
| :--- | :---: | :---: | :--- |
| `import-csv` con `official` *(defecto)* | 150 unidades | ~66 canciones/día | Ninguna |
| `import-csv` con `ytmusic` *(o tema en caché)* | 50 unidades | ~198 canciones/día | `ytmusicapi` *(si no está en caché)* |
| `upgrade-to-audio --apply` con `ytmusic` *(defecto)* | 100 unidades | ~95–100 temas/día | `ytmusicapi` |
| `upgrade-to-audio --apply` con `official` | 200 unidades | ~49 temas/día | Ninguna |

---

## Requisitos e instalación

- **Python 3.10 o superior** (probado en Python 3.12).
- Cuenta de Google con un proyecto configurado en Google Cloud Console ([ver guía de credenciales](docs/CREDENTIALS.md)).

### 1. Clonar o acceder al repositorio

```bash
cd /ruta/a/ytmusic_cli
```

### 2. Instalación sin dependencias (solo modo `official`)

No es necesario instalar ningún paquete externo; el CLI usa únicamente la biblioteca estándar de Python.

### 3. Instalación con entorno virtual (recomendado para usar `ytmusic`, `--verify-audio` y `upgrade-to-audio`)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements-optional.txt
```

### 4. Configurar credenciales

Copia la plantilla y rellena tus datos siguiendo la [Guía de credenciales](docs/CREDENTIALS.md):

```bash
cp credentials.example.json credentials.json
```

*(El archivo `.gitignore` ya excluye `credentials.json`, `.venv/`, `track_cache.json` y los archivos `.csv` para evitar subir secretos o datos locales).*

### 5. Verificar la instalación con los tests y el linter

```bash
python -m unittest discover -s tests -v
ruff check src tests
```

---

## Inicio rápido

1. Configura `credentials.json` siguiendo la [Guía de credenciales](docs/CREDENTIALS.md).
2. Activa el entorno virtual si vas a usar `ytmusic`, `--verify-audio` o `upgrade-to-audio`:
   ```bash
   source .venv/bin/activate
   ```
3. Pobla la caché local con tus listas actuales (opcionalmente verificando pistas dudosas):
   ```bash
   python -m src.cli -c credentials.json sync-cache --verify-audio
   ```
4. Consulta estadísticas de una lista (audio/vídeo, Top artistas y duplicados):
   ```bash
   python -m src.cli -c credentials.json playlist-stats --name "Mi lista" --top 10
   ```
5. Simula la limpieza de duplicados en una lista (añade `--apply` para borrar de verdad):
   ```bash
   python -m src.cli -c credentials.json remove-duplicates --name "Mi lista"
   ```
6. Simula la actualización de videoclips a audio oficial (añade `--apply` y opcionalmente `--limit N` para ejecutar):
   ```bash
   python -m src.cli -c credentials.json upgrade-to-audio --name "Mi lista"
   ```
7. Importa un CSV de Exportify:
   ```bash
   python -m src.cli -c credentials.json import-csv \
     --name "Mi lista" \
     --csv "/ruta/origen/lista.csv" \
     --search-engine ytmusic
   ```

Consulta la **[Guía de uso y ejemplos](docs/USAGE.md)** para ver todos los subcomandos y opciones disponibles.

---

## Estructura de la caché local (`track_cache.json`)

El repositorio local almacena dos índices para evitar búsquedas repetidas y llevar el control de pertenencia a listas:

```json
{
  "by_key": {
    "mudvayne|dig": {
      "video_id": "YIqbdnaPcT8",
      "title": "Dig",
      "artist": "Mudvayne",
      "is_audio": true,
      "audio_verified": true,
      "source": "ytmusic",
      "playlists": [
        "Favoritas 2000s",
        "Nu Metal 2000s"
      ]
    }
  },
  "by_isrc": {
    "USSM10010700": "mudvayne|dig"
  }
}
```

- **`by_key`:** Mapea cada clave canónica normalizada (`artista|titulo`) a su `video_id`, metadatos básicos, si corresponde a una pista de audio oficial (`is_audio`), si dicha clasificación está confirmada (`audio_verified`, vía canal `- Topic` o `ytmusicapi`), el origen (`account_sync`, `official`, `ytmusic`) y las listas donde aparece. Cuando una lista se borra, se retira su nombre de `playlists` sin eliminar el registro ni su `ISRC`, de modo que `video_id` y `audio_verified` sigan disponibles para futuras importaciones.
- **`by_isrc`:** Índice secundario que enlaza el código `ISRC` de Spotify/Exportify con su clave canónica en `by_key` para acelerar coincidencias exactas.