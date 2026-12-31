# ytmusic_cli

Herramienta de línea de comandos (CLI) en Python para gestionar listas de reproducción de YouTube Music e importar canciones masivamente desde archivos CSV exportados con [Exportify](https://exportify.net/).

Está diseñada con arquitectura desacoplada (Puertos y Adaptadores), prioridad por la biblioteca estándar de Python (`urllib`), optimización estricta de la cuota diaria de YouTube Data API v3 y soporte opcional para búsqueda y verificación de audio sin cuota mediante `ytmusicapi`.

## Documentación detallada

- **[Guía de credenciales OAuth 2.0](docs/CREDENTIALS.md):** Cómo crear el proyecto en Google Cloud, obtener el `refresh_token` con OAuth 2.0 Playground y configurar `credentials.json`.
- **[Guía de uso y ejemplos](docs/USAGE.md):** Referencia completa de subcomandos, flujos de importación, reintentos tras agotar la cuota y resolución de errores frecuentes.
- **[Historial de cambios (Changelog)](docs/CHANGELOG.md):** Registro de versiones y funcionalidades incorporadas.

---

## Características principales

- **Gestión completa de listas:** listar en formato tabla (con ordenación), crear y borrar listas por nombre o por ID exacto.
- **Importación inteligente desde CSV (Exportify):**
  - Crea la lista automáticamente si no existe o añade temas a una existente.
  - Precarga en memoria los temas actuales de la lista destino para evitar duplicados antes de gastar cuota.
  - Genera tres informes CSV en la misma carpeta de origen: `<Lista>.insertadas.csv`, `<Lista>.omitidas.csv` y `<Lista>.falladas.csv` (con columna adicional `Motivo`).
  - Detecta `quotaExceeded` / `dailyLimitExceeded`, detiene el proceso y vuelca las canciones pendientes a `.falladas.csv` para reanudar al día siguiente.
- **Caché local persistente (`track_cache.json`):** guarda la relación entre cada canción normalizada (`artista|titulo`), su `ISRC`, su `video_id`, si es pista de audio verificada (`audio_verified`) y las listas a las que pertenece. Incluye `sync-cache` para indexar toda la cuenta y `--verify-audio` para comprobar pistas dudosas con `ytmusicapi` sin gastar cuota de la API oficial.
- **Estadísticas de listas (`playlist-stats`):** analiza cualquier lista por nombre o ID mostrando total de canciones y únicas, proporción de audio oficial frente a videoclips, porcentaje de clasificación verificada, ranking **Top N** de artistas y detección de duplicados (exactos y versiones alternativas).
- **Limpieza segura de duplicados (`remove-duplicates`):** detecta y elimina canciones repetidas por clave canónica o solo por `videoId` exacto (`--exact-only`), conservando siempre la mejor pista disponible (`- Topic` > audio verificado > audio heurístico > videoclip). Se ejecuta en **modo simulación por defecto** (`--dry-run`), requiere `--apply` para borrar en YouTube y se detiene de forma segura si se agota la cuota diaria.
- **Prioridad de audio sobre videoclip:** tanto el buscador oficial como `ytmusicapi` priorizan pistas oficiales de audio (`- Topic` / `songs` / `MUSIC_VIDEO_TYPE_ATV`) frente a videoclips o directos.
- **Normalización canónica única con soporte Unicode:** colapsa ediciones alternativas (*Remastered*, *Live*, *Directo*, *Official Audio*, *Soundtrack*, *Acoustic*) y elimina diacríticos latinos, preservando caracteres de alfabetos no latinos (japonés, coreano, cirílico, etc.) para evitar falsos duplicados.

---

## Arquitectura del proyecto

El proyecto separa el dominio y los contratos (`Protocol`) de las implementaciones concretas contra YouTube y el sistema de ficheros:

```text
ytmusic_cli/
├── src/
│   ├── domain.py               # Entidades, enums, excepciones y reglas de negocio
│   ├── ports.py                # Protocolos (AuthGateway, PlaylistGateway, TrackSearchGateway, AudioVerificationGateway)
│   ├── config_loader.py        # Carga y validación de credentials.json
│   ├── google_auth.py          # Flujo OAuth 2.0 (refresh -> access_token)
│   ├── session_runner.py       # Ciclo de vida de sesión y trazas por consola
│   ├── youtube_playlists.py    # Adaptador YouTube Data API v3 (playlists y playlistItems)
│   ├── playlist_presenter.py   # Ordenación y renderizado de tablas ASCII
│   ├── playlist_stats.py       # Análisis de estadísticas (audio/vídeo, top artistas y duplicados)
│   ├── playlist_deduplicator.py # Planificación y ejecución segura de limpieza de duplicados
│   ├── track_normalizer.py     # Normalización canónica Unicode, heurísticas de audio y sanitización
│   ├── track_cache.py          # Repositorio JSON local (track_cache.json)
│   ├── track_search.py         # Motores de búsqueda (official/ytmusicapi) y verificador ATV
│   ├── playlist_importer.py    # Casos de uso: sync-cache e import-csv
│   └── cli.py                  # Punto de entrada y definición de subcomandos
├── tests/                      # Suite de tests unitarios (unittest, sin conexión externa)
├── docs/
│   ├── CHANGELOG.md            # Historial de versiones
│   ├── CREDENTIALS.md          # Guía de configuración OAuth 2.0
│   └── USAGE.md                # Guía de comandos y ejemplos
├── credentials.example.json    # Plantilla de configuración OAuth 2.0
├── requirements-optional.txt   # Dependencia opcional (ytmusicapi)
└── README.md
```

---

## Consumo de cuota y motores de búsqueda

YouTube Data API v3 asigna **10.000 unidades/día** (reinicio a medianoche hora del Pacífico: 09:00 CET / 08:00 CEST en España):

| Operación | Endpoint | Coste |
| :--- | :--- | :---: |
| Listar playlists / leer 50 temas | `playlists.list` / `playlistItems.list` | 1 unidad |
| Crear / borrar playlist / insertar o eliminar tema | `playlists.*` / `playlistItems.insert` / `playlistItems.delete` | 50 unidades |
| Buscar canción (API oficial) | `search.list` | 100 unidades |
| Verificar audio oficial (`--verify-audio`) | `ytmusicapi` (`get_song`) | 0 unidades |

El motor de búsqueda se elige por ejecución con `--search-engine`:

| Motor | Coste por tema nuevo | Tope diario aprox. | Dependencias |
| :--- | :---: | :---: | :--- |
| `official` *(defecto)* | 150 unidades | ~66 canciones/día | Ninguna |
| `ytmusic` *(híbrido)* | 50 unidades | ~198 canciones/día | `ytmusicapi` |
| *Cualquier motor (tema en caché)* | 50 unidades | ~198 canciones/día | Ninguna |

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

### 3. Instalación con entorno virtual (recomendado para usar `--search-engine ytmusic` y `--verify-audio`)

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
2. Activa el entorno virtual si vas a usar `ytmusic` o `--verify-audio`:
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
6. Importa un CSV de Exportify:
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

- **`by_key`:** Mapea cada clave canónica normalizada (`artista|titulo`) a su `video_id`, metadatos básicos, si corresponde a una pista de audio oficial (`is_audio`), si dicha clasificación está confirmada (`audio_verified`, vía canal `- Topic` o `ytmusicapi`), el origen (`account_sync`, `official`, `ytmusic`) y las listas donde aparece.
- **`by_isrc`:** Índice secundario que enlaza el código `ISRC` de Spotify/Exportify con su clave canónica en `by_key` para acelerar coincidencias exactas.