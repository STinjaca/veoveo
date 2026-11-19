# App del micrófono: el celular de la clase

En la sesión, los estudiantes hablan por un celular o una tableta que rota entre los puestos. En la pantalla hay un botón grande: se mantiene presionado mientras el estudiante dice su respuesta y se suelta al terminar. El celular no transcribe nada. Manda el audio al `mic_client` del Mac, que lo pasa por Whisper y publica el intento, como con el micrófono físico.

El navegador solo da el micrófono a páginas seguras, así que la app va por HTTPS con un certificado local. Todo pasa dentro de la red del router propio: el audio va del celular al Mac y no sale a internet.

## Antes de la sesión

1. **Red.** El Mac y el celular van conectados al router propio del laboratorio. Anota la IP del Mac en esa red (Ajustes del sistema › Red).
2. **Certificado.** Con el Mac ya en esa red:

   ```
   make mic-deps     # una vez: entorno del mic_client
   make mic-cert     # certificado para localhost, el nombre del Mac y su IP en la red
   ```

   Si la IP del Mac cambia (otro router, otra red), rehazlo con `make mic-cert MIC_CERT_ARGS="--forzar"`. Para otra IP fija: `MIC_CERT_ARGS="--ip 192.168.x.y --forzar"`.

3. **Que el celular confíe en el certificado.** Hay dos caminos:
   - **Con mkcert (recomendado).** `brew install mkcert`, luego `mkcert -install` y otra vez `make mic-cert MIC_CERT_ARGS="--forzar"`. Pasa al celular el archivo `rootCA.pem` de `mkcert -CAROOT` y créele confianza:
     - iPhone o iPad: ábrelo (AirDrop o correo), instálalo en Ajustes › General › VPN y gestión de dispositivos, y actívalo en Ajustes › General › Información › Ajustes de confianza de certificados.
     - Android: Ajustes › Seguridad › Más ajustes de seguridad › Encriptación y credenciales › Instalar un certificado › Certificado de CA.

     Así el navegador no muestra advertencias.
   - **Sin mkcert.** El certificado queda autofirmado. La primera vez, el navegador del celular muestra una advertencia: toca "Avanzado" y "Continuar". Hay que repetirlo si se borran los datos del navegador.

   Ni el certificado ni su clave van al repo: quedan en `host/mic_client/.certs/`, que está en `.gitignore`.

## En la sesión

1. El juego con rosbridge: `make juego-consola` (sin robot) o el bringup con Orion.
2. El `mic_client`: `make mic`. Al arrancar imprime la dirección de la app:

   ```
   app del micrófono: https://192.168.x.y:8443/mic.html
   ```

3. En el celular, abre esa dirección y toca **Activar micrófono**. El navegador pide el permiso una sola vez.
4. La pantalla dice qué puesto sigue ("Puesto 7: ¡tu turno!"). El estudiante mantiene presionado el botón mientras habla y lo suelta al terminar. Después dice "El robot está pensando…" y el celular pasa al siguiente puesto.

Consejos:
- Desactiva el bloqueo automático de la pantalla del celular durante la sesión.
- Si la pantalla dice "Sin conexión con el juego", revisa que el `mic_client` siga corriendo y que el celular esté en el router propio.
- Si el operador salta la ronda mientras alguien tiene el botón presionado, ese intento se descarta solo.

## Respaldo con un micrófono físico

Si el celular falla, el `mic_client` sigue funcionando con un micrófono conectado al Mac:

- `make mic MIC_ARGS="--modo ceros"`: un micrófono de mano que, silenciado, entrega ceros digitales.
- `make mic MIC_ARGS="--modo manual"`: cualquier micrófono; el operador marca el inicio y el fin de cada intento en su consola.
