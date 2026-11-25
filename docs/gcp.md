# Gemini: AI Studio para desarrollo y Vertex AI para sesiones

El proveedor `genai` (`modelos.provider: genai` en `veoveo/config/session.yaml`) usa el SDK oficial `google-genai`, con la versión fija en `veoveo/requirements-genai.txt`. El backend se elige solo con variables de entorno, sin cambiar código ni configuración del juego:

| Backend | Para qué | Variables |
|---|---|---|
| AI Studio | Desarrollo, con imágenes de prueba propias | `GOOGLE_API_KEY` |
| Vertex AI | Sesiones con estudiantes | `GOOGLE_GENAI_USE_ENTERPRISE=true`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` y credenciales ADC (`GOOGLE_APPLICATION_CREDENTIALS`) |

Son los nombres que lee `genai.Client()` en google-genai 2.34.0. El SDK también acepta `GEMINI_API_KEY` en lugar de `GOOGLE_API_KEY`; si están las dos, gana `GOOGLE_API_KEY`. `GOOGLE_GENAI_USE_VERTEXAI` es el nombre anterior de `GOOGLE_GENAI_USE_ENTERPRISE`, y si están las dos con valores distintos, gana `GOOGLE_GENAI_USE_ENTERPRISE`.

Nombres como `VERTEX_PROJECT` o `VERTEX_LOCATION` (de un `.env` viejo o de otro proyecto) **no** los lee nadie. Si faltan las variables `GOOGLE_*` y hay alguna `VERTEX_*`, el proveedor `genai` falla nombrándolas, sin mostrar sus valores, y dice cuáles poner.

Las variables van en `.env`, en la raíz del repo. `.env` está en `.gitignore`, y `docker/compose.yaml` lo pasa al contenedor. Copia `.env.example` y llena **un solo** backend. La key nunca se escribe en el repo, en los logs ni en los eventos: los mensajes de error pasan por `sanear` (`veoveo/core/genai_provider.py`), que la reemplaza por `***`.

> No subas a AI Studio imágenes del salón ni de estudiantes. Las sesiones van por Vertex AI, con el proyecto del laboratorio.

## 1. AI Studio (desarrollo)

1. Entra a <https://aistudio.google.com> con una cuenta de Google y acepta los términos.
2. En **Get API key**, crea una key. Si te pide un proyecto de Google Cloud, deja que cree uno nuevo para AI Studio; no uses el del laboratorio.
3. Copia la key en `.env`:

   ```
   GOOGLE_API_KEY=<la key>
   ```

4. Instala el SDK en el contenedor y prueba:

   ```
   make genai-deps      # una vez; queda en el volumen veoveo_pydeps
   make probar-gemini   # una llamada por interfaz, con latencia y errores 429/503/504
   make test-gemini     # pruebas reales (marca gemini); make test no las corre
   ```

**Cuotas del nivel gratis.** Son por proyecto y por modelo, y cambian con el tiempo; las vigentes están en <https://ai.dev/rate-limit>. El 18 de noviembre de 2026, `gemini-3.8-flash` permitía 20 llamadas por día. Eso no alcanza para la visión de una sesión, que hace unas cuatro llamadas por ronda. Un 429 `RESOURCE_EXHAUSTED` es la cuota, no la red. `make probar-gemini` lo cuenta aparte, y su `--pausa` deja segundos entre llamadas para no pasar la cuota por minuto.

**Medición del 24 de noviembre de 2026 (nivel gratis, `--repeticiones 8 --pausa 4 --timeout 15`).** El juez (`gemini-3.5-flash-lite`) respondió 8 de 8, con una mediana de 1181 ms y un p95 de 1599 ms; la pista 2, 8 de 8, con 857 ms y 1064 ms. **La visión y la pista 1 (`gemini-3.8-flash`) no se pudieron medir**: 0 de 8 en las dos, por la cuota diaria del nivel gratis (429) y por saturación del servicio (503), más algunos 504 y plazos vencidos. Hay que repetir `make probar-gemini` con la facturación activa en AI Studio y, mejor, en Vertex AI, que es donde corren las sesiones. Hasta entonces no hay latencia medida de la visión ni de la pista 1.

## 2. Vertex AI (sesiones, más adelante)

Necesitas acceso al proyecto de Google Cloud del laboratorio. Su ID y su región van solo en `.env`, nunca en el repo.

1. En la consola de Google Cloud, con el proyecto del laboratorio:
   - Habilita la API **Vertex AI API** (`aiplatform.googleapis.com`).
   - Verifica que el proyecto tenga facturación.
   - Pide el rol **Vertex AI User** (`roles/aiplatform.user`) para tu cuenta, o para la cuenta de servicio de la máquina de la sesión.
2. Revisa en **Vertex AI › Model Garden** qué versiones de Gemini Flash y Flash-Lite hay en la región, y pon los nombres exactos en `modelos.*` de `session.yaml`.
3. Credenciales ADC (*Application Default Credentials*). En la máquina de la sesión, con la CLI `gcloud`:

   ```
   gcloud auth application-default login
   mkdir -p .secrets
   cp ~/.config/gcloud/application_default_credentials.json .secrets/adc.json
   ```

   `.secrets/` está en `.gitignore`. Si el laboratorio prefiere una cuenta de servicio, su JSON va en el mismo lugar con el nombre `adc.json`.
4. En `.env` (deja `GOOGLE_API_KEY` vacío):

   ```
   GOOGLE_GENAI_USE_ENTERPRISE=true
   GOOGLE_CLOUD_PROJECT=<ID del proyecto del laboratorio>
   GOOGLE_CLOUD_LOCATION=<región, por ejemplo global>
   GOOGLE_APPLICATION_CREDENTIALS=/workspace/veoveo_ws/src/veoveo/.secrets/adc.json
   ```

   La ruta es la que ve el contenedor: el repo está montado en `/workspace/veoveo_ws/src/veoveo`.
5. `make probar-gemini` debe decir `Backend vertex`. Con eso, mide otra vez la latencia: la de AI Studio no sirve para decidir `juez.llm_timeout_s`.

## 3. Portátil Ubuntu del laboratorio (ROS 2 sin Docker)

En el portátil, los nodos corren con el Python del sistema (`/usr/bin/python3`, el de ROS 2 Jazzy en Ubuntu 24.04). El SDK se instala aparte del sistema, en una carpeta propia, como en el volumen del contenedor:

```
cd ~/ros2_ws/src/veoveo        # o donde esté el repo
python3 -m pip install --break-system-packages --target ~/.local/veoveo-py \
    -r veoveo/requirements-genai.txt
echo 'export PYTHONPATH="$PYTHONPATH:$HOME/.local/veoveo-py"' >> ~/.bashrc
source ~/.bashrc
python3 -c "import google.genai as g; print(g.__version__)"    # 2.34.0
```

- `--target` no toca los paquetes de `apt`, y `--break-system-packages` solo calla el aviso de PEP 668 (con `--target` no se modifica el Python del sistema).
- `PYTHONPATH` queda **al final** del que arma `source /opt/ros/jazzy/setup.bash`, para que ROS use sus propios paquetes.
- Para actualizar la versión, cambia `requirements-genai.txt` y repite el `pip install` con `--upgrade`.

Las variables de `.env` se exportan en la terminal que lanza los nodos, porque sin Docker nadie lee `.env` por ti:

```
set -a; source .env; set +a
ros2 launch veoveo ...
```

Con Vertex en el portátil, `GOOGLE_APPLICATION_CREDENTIALS` apunta a la ruta real del archivo, por ejemplo `$HOME/ros2_ws/src/veoveo/.secrets/adc.json`. También sirve `gcloud auth application-default login` directo en el portátil, sin copiar el archivo, dejando la variable vacía.
