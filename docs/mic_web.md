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

### iPhone y iPad: el certificado paso a paso

En iOS el micrófono solo funciona en **Safari** (o en otro navegador, que por dentro también es Safari) y con la página abierta por `https://`. Si el certificado no es de confianza, Safari muestra "Esta conexión no es privada" y la app no carga, o carga sin micrófono.

- **Certificado autofirmado (sin mkcert).** En "Esta conexión no es privada", toca **Mostrar detalles** y luego **visitar este sitio web**, y confirma. Safari lo recuerda para esa dirección; si cambia la IP del Mac, hay que rehacer el certificado (`make mic-cert MIC_CERT_ARGS="--forzar"`) y aceptarlo otra vez.
- **Con mkcert (sin advertencias).** iOS tiene dos pasos y los dos hacen falta:
  1. Instala el perfil: abre `rootCA.pem` (AirDrop o correo) y ve a Ajustes › General › VPN y gestión de dispositivos › el perfil › Instalar.
  2. Actívale la confianza: Ajustes › General › Información › Ajustes de confianza de certificados › activa la CA de mkcert. Sin este paso, Safari sigue mostrando la advertencia.
- **Permiso del micrófono.** La primera vez Safari pregunta; si se negó, la página dice "Sin permiso de micrófono". Se arregla en Ajustes › Safari › Micrófono (Preguntar o Permitir), o con el botón **aA** de la barra de Safari › Configuración del sitio web › Micrófono, y recargando.
- **La dirección exacta.** Abre la dirección que imprime `make mic` (la IP del Mac). El certificado cubre esa IP, `localhost` y el nombre del Mac; con otra dirección iOS lo rechaza.
- iOS no acepta certificados de más de 825 días; el de `make mic-cert` dura exactamente eso.

## En la sesión

1. El juego con rosbridge: `make juego-consola` (sin robot) o el bringup con Orion.
2. El `mic_client`: `make mic`. Al arrancar imprime la dirección de la app:

   ```
   app del micrófono: https://192.168.x.y:8443/mic.html
   ```

3. En el celular, abre esa dirección y toca **Activar micrófono**. El navegador pide el permiso una sola vez.
4. Arriba hay un estado grande con color; debajo, el puesto y el botón. El estudiante mantiene presionado el botón mientras habla y lo suelta al terminar; después pasa el celular al siguiente puesto.

| Estado (color) | Qué significa | El botón dice |
|---|---|---|
| Conectando (gris) | La página busca el `mic_client` | Conectando… |
| Listo (verde) | Es el turno del puesto que aparece debajo ("Puesto 7: tu turno") | Mantén presionado para hablar |
| Listo (gris) | Nadie tiene turno todavía | Espera tu turno |
| Te escucho (rojo) | Está grabando | Suelta para enviar |
| Procesando (morado) | El robot está pensando ese intento | Procesando tu intento… |
| Hablando el robot (amarillo) | El robot dice el coro, una pista, el puesto que sigue o la respuesta | Espera: habla el robot |
| Error (rojo oscuro) | Una frase dice la causa: sin permiso de micrófono, sin conexión al juego o certificado rechazado | No disponible |

Debajo del botón, la barra de nivel muestra si el micrófono capta ("Micrófono: capta sonido"): si no se mueve al hablar, el micrófono no está entrando. Más abajo aparece la última frase transcrita ("Puesto 4 dijo: «la taza»"); la de un puesto sin registro no se muestra.

Consejos:
- Desactiva el bloqueo automático de la pantalla del celular durante la sesión.
- Si dice "Sin conexión al juego", revisa que el `mic_client` siga corriendo y que el celular esté en el router propio. Si dice que el Mac no está conectado al robot (rosbridge), avísale al operador.
- Si el operador salta la ronda mientras alguien tiene el botón presionado, ese intento se descarta solo.

## Respaldo con un micrófono físico

Si el celular falla, el `mic_client` sigue funcionando con un micrófono conectado al Mac:

- `make mic MIC_ARGS="--modo ceros"`: un micrófono de mano que, silenciado, entrega ceros digitales.
- `make mic MIC_ARGS="--modo manual"`: cualquier micrófono; el operador marca el inicio y el fin de cada intento en su consola.
