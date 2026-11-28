# LLM local para pruebas (`provider: openai`)

El juego no depende de un proveedor de LLM. Los dominios (`VisionProvider`, `JudgeLLM`, `ClueLLM`) hablan con un **puerto de transporte**: `generar(modelo, partes, esquema, temperatura, razonamiento, timeout_ms) → texto JSON`. Encima, `ClienteGemini` pone el plazo total, los reintentos de 503 y 504 y los errores saneados. Debajo hay dos adaptadores:

- `TransporteGenai` (`core/genai_provider.py`): el SDK de Google, para AI Studio y Vertex AI (`provider: genai`).
- `TransporteOpenAI` (`core/openai_compat.py`): `POST {base_url}/chat/completions` con `response_format: json_schema`, el contrato de Ollama, Docker Model Runner, LM Studio y vLLM (`provider: openai`).

Cambiar de backend es cambiar el endpoint. **Esto es solo para desarrollo y pruebas locales** (ensayar el flujo sin créditos ni red): el estudio usa el proveedor del diseño. Contexto y mediciones en el issue #3.

## Configuración

En una copia local de `session.yaml` (por ejemplo en `logs/`, que git ignora):

```yaml
modelos:
  provider: openai
  base_url: http://host.docker.internal:11434/v1   # o VEOVEO_LLM_BASE_URL en .env (manda sobre esta)
  vision: gemma3:4b
  pista1: gemma3:4b
  pista2: gemma3:4b
  juez: gemma3:4b
```

`modelos.razonamiento` se ignora con este proveedor. `VEOVEO_LLM_API_KEY` es opcional, para backends que piden clave.

## Backends en el Mac (Apple Silicon)

| Backend | `base_url` visto desde los contenedores | GPU |
|---|---|---|
| Ollama nativo (`brew install ollama`, `ollama serve`) | `http://host.docker.internal:11434/v1` | sí (Metal) |
| Docker Model Runner (`docker desktop enable model-runner`, `docker model pull ai/gemma3:4B-Q4_K_M`) | `http://model-runner.docker.internal/engines/v1` | sí (Metal, corre en el host) |
| Ollama en un contenedor | `http://<contenedor>:11434/v1` en la red `veoveo_default` | **no**: un contenedor en Docker Desktop no ve la GPU del Mac (100 % CPU) |

Con 16 GB de RAM, mantén **un solo backend con el modelo cargado** a la vez (`ollama stop <modelo>`, `docker model unload --all`): con dos, la latencia se triplica. La máquina virtual de Docker Desktop reserva su propia memoria (Settings › Resources).

En el portátil Ubuntu del laboratorio, Ollama en un contenedor sí usa una GPU NVIDIA si está configurado el runtime de NVIDIA.

## Medir un backend

```
make probar-gemini ARGS="--provider openai --base-url http://host.docker.internal:11434/v1 \
  --modelo vision=gemma3:4b --modelo pista1=gemma3:4b --modelo pista2=gemma3:4b --modelo juez=gemma3:4b \
  --repeticiones 3 --timeout 60"
make probar-gemini ARGS="--provider openai --base-url … --modelo juez=gemma3:4b \
  --juez-casos scripts/datos/juez_negaciones.yaml --timeout 30"
```

La primera llamada carga el modelo en memoria y puede vencer: mide con varias repeticiones.

## Límites conocidos

- La calidad del juez con modelos locales de 4 a 7B es claramente menor que con Gemini en los casos difíciles (negaciones y dudas). Ver las mediciones en el issue #3.
- La visión local con `gemma3:4b` devuelve las cajas en otra escala (0–100 en lugar de 0–1000) y es lenta. El proveedor es uno solo para las cuatro interfaces: si la visión local falla o vence, el juego cae al respaldo por calibración (`degradado: true`), lo que alcanza para ensayar el flujo.
