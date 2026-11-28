# Cambios a llevar al diseño (noviembre de 2026)

Cambios del código después de la primera prueba con Orion (25 de noviembre) y de la revisión del MVP (28 de noviembre). El doc "Diseño del sistema: Veo veo con NAO V6" es la fuente de verdad: este archivo lista lo que hay que llevar a él. Cada punto dice qué cambió, dónde está en el código y en qué sección del diseño va.

Desde el commit `58ce0c3` hasta `7ff93de`: ver `git log 58ce0c3..7ff93de`.

## 1. Contratos (interfaces, eventos, estado)

### 1.1 `/veoveo/plan_done` lleva el resultado de la voz

- Antes: `{plan_id, ok, ms}`.
- Ahora: `{plan_id, ok, ms, says, say_fallidos, say_error}`.
  - `says`: cuántos `say` tenía el plan.
  - `say_fallidos`: cuántos fallaron (por ejemplo, el nodo de voz de SinfonIA sin conexión a NAOqi: "Socket is not connected").
  - `say_error`: el primer mensaje de error, recortado a 200 caracteres, o `null`.
- `ok` conserva su significado.
- Código: `veoveo/veoveo/core/renderer.py` (`Renderer.ejecutar`).
- Diseño: tabla de interfaces y § behavior_renderer.

### 1.2 Tópico nuevo `/veoveo/robot`

- renderer → game_manager, QoS transient local.
- Contenido: `{ok, faltan[], detalle}`. Se publica solo cuando cambia la salud de las interfaces de `/nao`: servicios `say`, `go_to_posture` y `point_at`, y suscriptores de `set_leds` y `joint_trajectory`.
- Código: `veoveo/veoveo/core/salud_robot.py` (`evaluar_interfaces`, `MonitorSalud`), `veoveo/veoveo/nodes/behavior_renderer.py` (`_revisar_salud`).
- Diseño: tabla de interfaces.

### 1.3 `/veoveo/state` tiene dos campos nuevos

- `voz: {ok, racha, error}`: planes seguidos con algún `say` fallido.
- `robot`: el último `/veoveo/robot`, o `null`.
- Código: `veoveo/veoveo/core/fsm.py` (`snapshot`), `veoveo/veoveo/nodes/game_manager.py` (`_publicar_estado`).
- Diseño: § consola y § estado.

### 1.4 Eventos

- `alerta`, casos nuevos:
  - el robot no está hablando;
  - el robot volvió a hablar;
  - sesión en pausa por planes sin voz;
  - faltan interfaces de `/nao`;
  - las interfaces volvieron.
- `control`: ahora también lo emite el sistema, con `quien: sistema` y un campo nuevo `motivo` (`sin_voz`). Es la pausa automática del § 2.3.
- Diseño: § Registro de datos.

### 1.5 Consola del operador

- Dos avisos nuevos, fijos y en rojo:
  - "Robot sin voz: falló say en N plan(es) seguidos (error). Relanza make bringup."
  - "Robot: falta /nao/set_leds. Relanza make bringup."
- Código: `host/console/logica.js`.
- Diseño: § consola.

### 1.6 `mic_client`: un `turn_id` que se reabre es un turno nuevo

- Al reiniciar el game_manager, los `turn_id` vuelven a empezar (`r1-t1`…). Antes, el `mic_client` descartaba en silencio las transcripciones de los ids ya cerrados. Ahora cada apertura lleva su número de serie y solo se descarta el trabajo de una apertura cerrada. Cada descarte queda en el log.
- Código: `host/mic_client/mic_client/turnos.py`, `cliente.py`.
- Pendiente de diseño: los `turn_id` no son únicos entre sesiones. Convendría que incluyeran la sesión, y eso cambia el contrato de `/veoveo/turn`.

## 2. Comportamiento del juego y del robot

### 2.1 Voz: texto preparado para el TTS de NAO

- Antes de cada `say` (venga del banco, del guion o del LLM):
  - se agregan "¿" y "¡" donde falten (la "¿" después de la última coma, la "¡" al inicio de la oración);
  - se quita el punto que sigue a "?" o "!";
  - se antepone `\rspd=NN\`.
- Medido en Orion: "qué es?" sin apertura salía en 0,9 s y cortado; "\rspd=85\¿Qué es?" se entendió completo.
- Código: `veoveo/veoveo/core/tts.py`.
- Decisión: las etiquetas del TTS no las pone el LLM. Las aplica esta regla, igual para todas las frases, y así no pasan por los filtros anti-fuga y de tono. A futuro, el LLM podría marcar una intención expresiva (`tono: suspenso`) que el renderer traduce con valores fijos (ver el issue #1).
- Diseño: § behavior_renderer y § expresividad.

### 2.2 Frases

- Coro: "Veo veo," en lugar de "Veo, veo.". El TTS recorta la última sílaba cuando hay punto final, y también con "¡…!" o "…" (`veoveo/veoveo/core/plans.py`).
- Sin "Mmm": el TTS lo deletrea como "eme eme eme". La muletilla pasa a ser "Déjame pensar un momento." y la reacción de pensando, "A ver..." (`veoveo/config/frases.yaml`).

### 2.3 Pausa automática sin voz

- Si `robot.pausa_tras_planes_sin_voz` = N > 0 y N planes seguidos tienen algún `say` fallido, la sesión se pausa sola: el reloj de la ronda se detiene y el operador ve el aviso. Reanuda el operador, después de relanzar el bringup.
- La primera falla siempre alerta, aunque N = 0.
- Valor en el repo: 2 (el coro y la pista 1 sin voz bastan).
- Pendiente de decidir: 2 o 0 (solo avisar).

### 2.4 Ojos: color por momento del juego

- Los planes usan momentos con nombre: normal, coro, pista, turno, escucha, pensando, fallo, acierto y revelar. El color de cada uno va en `renderer.yaml` › `ojos.colores`.
- La paleta sigue la experiencia del grupo SinfonIA con Nova (Ramírez Rojas, 2024, *Robot Nova, de objeto tecnológico a producto cultural: relación humano-robot en el contexto del grupo SinfonIA*, tesis de maestría en Estudios Culturales, Universidad de los Andes, pp. 68-70; rosado, p. 46):

  | Momento | Color | Por qué |
  |---|---|---|
  | escucha, pensando | azul | escucha atenta, "el color que menos causa miedo" |
  | normal, coro, pista, turno | blanco | habla "de tú a tú" |
  | fallo | blanco | sin color negativo; la frase y el gesto ya lo dicen |
  | acierto | verde | acompaña el gesto de celebración (verde al moverse) |
  | revelar | rosado | suavidad y calidez |

- No se usan amarillo ni rojo. En SinfonIA el amarillo "da miedo la forma en la que los mira", y el rojo se asocia a emociones negativas. En Orion, el amarillo y el ámbar se vieron tétricos.
- El giro de "pensando" baja de 80 a 200 ms por segmento: a 80 ms no se distinguía.
- Código: `veoveo/veoveo/core/plans.py`, `veoveo/veoveo/core/renderer.py` (`ConfigOjos.color`), `veoveo/config/renderer.yaml`.

### 2.5 `point_at` con la mano abierta

- El renderer abre la mano del brazo que señala (`/nao/set_open_close_hand`) y la cierra antes de bajarlo; se apaga con `point_at.abrir_mano`.
- NAO no tiene dedos independientes: la mano se abre completa.
- `point_at.sostener_s` pasa de 1,0 a 2,5 s.

### 2.6 Visión con plazo propio

- `vision.timeout_s` en `session.yaml` (6 s): la detección y la pista 1 ya no usan `juez.llm_timeout_s`. En Orion, Flash-Lite tardó 1,5–3,4 s, y con el plazo del juez vencía siempre. Sin esa clave, usa el plazo del juez.
- El `vision_node` arma el subcatálogo de cada zona conservando la regla de colores del catálogo.
- Código: `veoveo/veoveo/core/providers.py`, `veoveo/veoveo/core/genai_provider.py`, `veoveo/veoveo/nodes/vision_node.py`.

### 2.7 Catálogos de prueba

- `reglas: {colores_compartidos: false}` en un `catalog.yaml` apaga la regla 4 (cada color en 2 o 3 objetos de juego). Sirve para probar con pocos objetos sueltos; por defecto sigue activa.
- Código: `veoveo/veoveo/core/catalog.py`.

## 3. Configuración nueva

| Archivo | Clave | Valor en el repo | Qué hace |
|---|---|---|---|
| `session.yaml` | `vision.timeout_s` | 6 | plazo de la detección y la pista 1 |
| `session.yaml` | `robot.pausa_tras_planes_sin_voz` | 2 | pausa tras N planes sin voz; 0 = solo alerta |
| `renderer.yaml` | `habla.velocidad` | 85 | `\rspd` del TTS (50–400, 100 = sin etiqueta) |
| `renderer.yaml` | `habla.aperturas` | true | agrega "¿" y "¡" donde falten |
| `renderer.yaml` | `ojos.colores` | ver § 2.4 | color por momento |
| `renderer.yaml` | `ojos.periodo_s` | 0.2 | velocidad del giro de los ojos |
| `renderer.yaml` | `point_at.abrir_mano` | true | mano abierta al señalar |
| `renderer.yaml` | `point_at.sostener_s` | 2.5 | cuánto sostiene el gesto |
| `renderer.yaml` | `salud.{periodo_s, confirmar, servicios, suscriptores}` | 5, 2, … | chequeo de salud de `/nao` |
| `catalog.yaml` | `reglas.colores_compartidos` | (ausente = true) | regla 4 del catálogo |

## 4. Hechos verificados en Orion (para el checklist del diseño)

1. `say` de `naoqi_speech` es **bloqueante**: 31 palabras vuelven a los 11,8 s (≈2,6 palabras/s). `fin_de_habla: bloqueante` es correcto.
2. `look_at`: error ≤0,02 rad y una duración cercana a la pedida (0,8–1,0 s para t = 0,8). El movimiento empieza ~0,9 s después de publicar la orden. Necesita la cabeza con rigidez (Stand) y la vida autónoma apagada.
3. `pointAt` **no espera** al gesto: vuelve en ~0,8 s.
4. Cámara frontal:
   - en QVGA (por defecto en SinfonIA): 320×240 a 5,4 Hz;
   - en VGA (`converters.front_camera.resolution: 2`, con un archivo de parámetros local): 640×480 a 3,65 Hz y frames de menos de 0,7 s.
   - A 50–70 cm, Flash-Lite detecta igual en las dos resoluciones.
5. NAOqi puede reiniciarse solo. Si eso pasa, `naoqi_miscellaneous` muere ("Cannot find service 'ALAutonomousLife'") y el bringup no apaga la vida autónoma: la cabeza se va hacia arriba. Remedio: relanzar `make bringup` (ahora lo avisa la consola, § 1.2).
6. LEDs: `FaceLeds` y `FaceLed0`…`FaceLed7` existen.
7. Gemini en AI Studio (nivel gratis):
   - Flash (`gemini-3.8-flash`) dio 503 y 504 en todos los intentos, sin ningún 429; sigue sin medirse.
   - Flash-Lite respondió: detección en 1,5–2,6 s, juez en 0,8 s y pista 2 en 2,9 s.
   - Vertex sigue sin verificar.

## 5. Decisiones abiertas

- **Interacción conversacional** (issue #1): el juez clasifica la intención (intento, pide_pista, pregunta, charla, rendirse) como primer paso hacia un ciclo de inferencia. Cambia el protocolo "fijo y determinista" y el estudio: hay que decidirlo en el diseño antes de programarlo.
- `robot.pausa_tras_planes_sin_voz`: 2 o 0 (§ 2.3).
- `turn_id` único entre sesiones (§ 1.6).
- Proveedor de LLM: Gemini (Flash saturado en el nivel gratis) frente a medirlo en Vertex o agregar un proveedor alternativo detrás de las mismas interfaces.
