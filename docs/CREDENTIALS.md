# Guía de credenciales OAuth 2.0 (`credentials.json`)

Este CLI utiliza autenticación **OAuth 2.0** con `refresh_token` contra YouTube Data API v3. Para generar tu archivo `credentials.json` solo necesitas completar una configuración inicial en Google Cloud Console y obtener el token en OAuth 2.0 Playground.

[← Volver al README principal](../README.md)

---

## 1. Crear proyecto y habilitar la API en Google Cloud

1. Accede a [Google Cloud Console](https://console.cloud.google.com/) e inicia sesión con tu cuenta de Google.
2. Crea un proyecto nuevo (por ejemplo, `ytmusic-cli`) y selecciónalo.
3. Ve a **APIs y servicios → Biblioteca**, busca **YouTube Data API v3** y pulsa **Habilitar**.

---

## 2. Configurar la pantalla de consentimiento OAuth

1. En el menú lateral, abre **Google Auth Platform → Descripción general** (o **APIs y servicios → Pantalla de consentimiento de OAuth**).
2. Selecciona tipo de usuario **Externo** y rellena los campos obligatorios (nombre de la app y correo de contacto).
3. En la sección **Público** (Audience), añade tu propia cuenta de Google dentro de **Usuarios de prueba** (*Test users*).

### Estado "En pruebas" vs. "En producción"

* **En pruebas (por defecto):** cualquier `refresh_token` que generes caducará automáticamente a los **7 días**. Si pasa ese plazo, el CLI devolverá `HTTP 400` y solo tendrás que repetir el paso 4 para obtener uno nuevo.
* **En producción (opcional para uso personal):** si pulsas **Publicar aplicación** en **Público**, el `refresh_token` **no caduca** cada semana (se mantiene válido mientras se use al menos una vez cada 6 meses y no revoques el acceso). No necesitas pasar la verificación comercial de Google: simplemente aparecerá una pantalla de aviso ("Google no ha verificado esta app") en la que podrás pulsar *Configuración avanzada → Ir a la app*.

---

## 3. Crear el ID de cliente OAuth 2.0

1. Ve a **Google Auth Platform → Clientes** (o **APIs y servicios → Credenciales**) y pulsa **Crear cliente / ID de cliente de OAuth**.
2. Tipo de aplicación: **Aplicación web**.
3. En **URI de redirección autorizados**, añade exactamente esta URL:
   ```text
   [https://developers.google.com/oauthplayground](https://developers.google.com/oauthplayground)
   ```
4. Guarda y copia los valores de **ID de cliente** (`client_id`) y **Secreto de cliente** (`client_secret`).

---

## 4. Obtener el `refresh_token` en OAuth 2.0 Playground

1. Abre [Google OAuth 2.0 Playground](https://developers.google.com/oauthplayground/).
2. Pulsa el icono de **configuración (rueda dentada)** en la esquina superior derecha:
   * Marca la casilla **Use your own OAuth credentials**.
   * Introduce tu `OAuth Client ID` y tu `OAuth Client secret`.
   * Cierra el panel.
   *(Nota: al usar tus propias credenciales, no se aplica la revocación automática de 24 horas del Playground).*
3. **Step 1 — Select & authorize APIs:**
   * En el campo inferior de scopes pega:
     ```text
     [https://www.googleapis.com/auth/youtube](https://www.googleapis.com/auth/youtube)
     ```
   * Pulsa **Authorize APIs** e inicia sesión con la cuenta de YouTube Music que vas a gestionar.
4. **Step 2 — Exchange authorization code for tokens:**
   * Pulsa el botón azul **Exchange authorization code for tokens**.
   * Copia el valor completo que aparece en el campo **Refresh token** (empieza por `1//`).

---

## 5. Crear el fichero `credentials.json`

Crea el archivo `credentials.json` en la raíz del proyecto (o en una ruta segura fuera del repositorio) con la siguiente estructura:

```json
{
  "client_id": "TU_CLIENT_ID.apps.googleusercontent.com",
  "client_secret": "TU_CLIENT_SECRET",
  "refresh_token": "1//TU_REFRESH_TOKEN"
}
```

### Comprobar que las credenciales funcionan

```bash
python -m src.cli -c credentials.json
```

Si todo es correcto, verás la validación de sesión y el mensaje `Sesión activa y verificada. Listo para operar.` seguido del cierre limpio de sesión.

---

## Seguridad

* **No subas nunca `credentials.json` a Git** ni compartas tu `client_secret` o `refresh_token`.
* Puedes revocar el acceso en cualquier momento desde [Seguridad de tu cuenta de Google](https://myaccount.google.com/permissions).

---

## 6. Renovar un `refresh_token` caducado (`HTTP 400`)

Si al ejecutar el CLI aparece:

```text
[ERROR] ABORTED: No se pudo obtener el token de acceso OAuth2 (HTTP 400)
```

el `refresh_token` ha caducado (ocurre cada **7 días** si la app está en modo *En pruebas*) o ha sido revocado. No necesitas crear un nuevo cliente OAuth; solo renovar el token:

1. Abre `credentials.json` para consultar tu `client_id` y `client_secret`.
2. Entra en [OAuth 2.0 Playground](https://developers.google.com/oauthplayground/), abre la **rueda dentada** (arriba a la derecha), marca **Use your own OAuth credentials** y pega tu `client_id` y `client_secret`.
3. En **Step 1**, pega `https://www.googleapis.com/auth/youtube`, pulsa **Authorize APIs** e inicia sesión con tu cuenta.
4. En **Step 2**, pulsa **Exchange authorization code for tokens** y copia el nuevo **Refresh token** (`1//...`).
5. Sustituye solo el campo `"refresh_token"` en `credentials.json` y verifica la sesión con:
   ```bash
   python -m src.cli -c credentials.json
   ```

### Evitar la caducidad semanal

Si quieres que el token no caduque cada 7 días, ve a **Google Cloud Console → Google Auth Platform → Público** y pulsa **Publicar aplicación**. Después genera un nuevo `refresh_token` con los pasos anteriores para que herede el estado *En producción* (no caduca mientras se use al menos una vez cada 6 meses).