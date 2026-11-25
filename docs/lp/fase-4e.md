# Fase 4e: juez híbrido, tono, postura y muletilla

## Qué resuelve

Esta fase implementa los cambios que salieron de la revisión de la propuesta a CREA:

- **Juez híbrido:** la comparación local decide sin red cuando el intento nombra un solo objeto; el LLM queda para lo que la comparación local no resuelve.
- **Puestos sin registro:** su texto nunca sale a la nube.
- **Pista 1 vetable desde el coro:** el operador la ve apenas existe.
- **Filtro de tono:** palabras prohibidas y filtros de seguridad del proveedor sobre lo que dice el LLM.
- **Postura y temperatura:** el robot se sienta al terminar la sesión, y cada ronda registra la temperatura de las piernas.
- **Muletilla:** si el juez tarda, el robot dice una frase corta mientras piensa.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF7 | Orden del juicio: comandos, comparación local con un solo candidato y sin negaciones, y LLM |
| RNF1 | Menos llamadas a la nube en la ruta crítica, y la muletilla a los 2 s si el juez tarda |
| RNF3 | Un intento con un solo candidato se decide igual sin red; los puestos sin registro nunca dependen de la red |
| RNF4 | El texto de un puesto sin registro no sale del equipo |

El contrato está en el diseño: § Cambios aprobados pendientes de integrar (puntos 1 a 5 y 8), § `game_manager` › Juez de intentos, § Expresividad del robot y § Registro de datos.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| "Un solo candidato" son los objetos distintos que la comparación local encuentra: los mencionados exactamente o, si no hay, los que pasan el umbral de similitud (`Determinista.candidatos`) | Un sinónimo y el nombre del mismo objeto son un solo candidato; "la taza o la pelota" son dos y va al LLM |
| Si el LLM falla, el veredicto es de la comparación local y queda `via: local`, degradado y para revisión | `via` dice quién decidió, no adónde se mandó el intento |
| Un intento con "no", "ni" o "tampoco" va al LLM aunque tenga un solo candidato | La comparación local no entiende negaciones: "no es la taza" nombra un solo objeto pero no lo afirma. Se buscan como palabras completas del texto normalizado ("nota" o "nido" no cuentan) |
| Si el LLM falla con una negación, el respaldo decide con el tramo afirmado ("no es X, es Y" → Y; también "sino Y" y "no, Y"), siempre `via: local` y para revisión; sin tramo afirmado, o con más de un candidato en él, es fallo sin objeto | Contar un acierto falso es peor que un fallo que el operador corrige, pero "no es la taza, es el balón" sí dice qué objeto afirma. En un puesto sin registro se aplica la misma regla, sin llamar al LLM |
| El tramo afirmado nunca decide si el LLM responde | La regla es literal y frágil ("no me acuerdo, ¿la esponja?" no tiene separador); el LLM entiende la frase completa. El prompt `juez-v5` le pide contar solo el objeto afirmado, no marcar ambiguo un objeto negado y, si después de descartar duda entre dos o más, responder ambiguo sin elegir ninguno: un acierto falso es peor que un ambiguo |
| Un puesto sin registro que la comparación local no decide cuenta como fallo, `via: local` y `revision: true`, sin degradar | No es una falla de red: es la regla de privacidad |
| El veto de la pista 1 en el coro no necesitó código nuevo | La pista 1 ya existe desde Elección, el snapshot la publica y el veto reemplaza la pista por la de la ficha. Los tests fijan ese comportamiento |
| La lista de palabras prohibidas se revisa antes que el filtro de nombres y atributos | Si una frase tiene las dos cosas, el motivo que importa registrar es `tono` |
| Las palabras prohibidas se comparan sin tildes y en palabra completa | "tontería" no es "tonto" |
| Un bloqueo de seguridad del proveedor no degrada la ronda | No es una falla de red. El veredicto sale de la comparación local, para revisión, y la reacción sale del banco con `motivo_filtro: tono`. Una pista 2 bloqueada pasa a la regla como filtrada |
| Los filtros de seguridad de Gemini usan el umbral más estricto (`BLOCK_LOW_AND_ABOVE`) en acoso, odio, sexual y peligroso | El público son estudiantes de colegio |
| La temperatura se lee al entrar a Retiro, también en una ronda saltada | Una lectura por ronda, en el momento en que el robot está quieto |
| El umbral de alerta por defecto es 68 °C | Es el nivel WARN del `DiagnosticsConverter` de naoqi_driver2 |
| La fuente de temperatura es `mock` por defecto | El convertidor `diag` de naoqi_driver2 está apagado en `naoqi_bringup2_SinfonIA`. El lector de `/diagnostics` está escrito y probado, pero falta encenderlo y verificarlo en Orion |
| Sentarse apaga antes la respiración | La respiración solo corre de pie |
| La muletilla cuenta desde el mute hasta el juicio, no hasta la primera voz | La frase de "pensando" ya suena al hacer mute: contada hasta la primera voz, la muletilla no se diría nunca |
| Después del juicio no hay muletilla | Quedaría en cola detrás de la respuesta y la retrasaría |
| El plan de la muletilla solo tiene `say` | Los LEDs de "pensando" siguen girando |
| Las muletillas usan la semilla del banco con su propio generador | Elegir una no cambia las frases que siguen en el banco, y la sesión sigue siendo reproducible |

## Recorrido por el código

### Comparación local y juez híbrido

La comparación local devuelve sus candidatos. Con uno solo decide ella; un puesto sin registro nunca pasa de aquí:

<<<veoveo/veoveo/core/judge.py#local>>>

Si no decide, el LLM corre con su plazo, y su falla cae a la comparación local (`docs/lp/fase-4b.md`):

<<<veoveo/veoveo/core/judge.py#llm-paralelo>>>

<<<veoveo/veoveo/core/judge.py#respaldo>>>

El tramo afirmado se busca en el texto sin normalizar, porque la normalización quita las comas y el "es" que lo separan:

<<<veoveo/veoveo/core/judge.py#tramo-afirmado>>>

### Filtro de tono

<<<veoveo/veoveo/core/reacciones.py#filtro-reacciones>>>

<<<veoveo/veoveo/core/reacciones.py#reacciones-para>>>

### Postura y temperatura

La máquina de estados pide la postura al iniciar y al terminar, y registra la temperatura de cada ronda:

<<<veoveo/veoveo/core/fsm.py#postura-temperatura>>>

El lector de `/diagnostics` no depende de ROS: recibe pares (nombre, valores) de cada estado del `DiagnosticArray`:

<<<veoveo/veoveo/core/temperatura.py#diagnostics>>>

El nodo elige la fuente según `robot.temperatura_fuente`:

<<<veoveo/veoveo/nodes/game_manager.py#fuente-temperatura>>>

### Muletilla

El medidor de latencia ya anota el mute de cada turno; también sabe cuándo vence la espera:

<<<veoveo/veoveo/core/latencia.py#muletilla>>>

<<<veoveo/veoveo/core/fsm.py#muletilla-fsm>>>

## Cómo se prueba

| Archivo | Qué cubre |
|---|---|
| `test_judge.py` | Juez local con un solo candidato (exacto y similitud, sin llamar al LLM), varios candidatos o ninguno van al LLM, negaciones (van al LLM; el respaldo con el tramo afirmado se prueba con los casos de `scripts/datos/juez_negaciones.yaml`, campo `local`; con el LLM caído, bloqueado o sin registro son fallo para revisión; palabra completa), puestos sin registro con y sin red, y respaldo |
| `test_fsm.py` | `via` en el veredicto, puesto sin registro sin `juez_llm` ni ronda degradada, veto de la pista 1 durante el coro y respaldo completo sin red |
| `test_tono.py` | Lista de `filtros.yaml`, palabras prohibidas con y sin tildes, palabra completa, prioridad del tono, bloqueo del proveedor en el juez, la pista 2 y la máquina de estados, y reconocimiento del bloqueo de Gemini |
| `test_temperatura.py` | Lectura de `/diagnostics`, máxima de las piernas, mock, umbral, alerta, postura al iniciar y al terminar, y una lectura por ronda |
| `test_muletilla.py` | 2 s sin juicio, una vez por turno, nada si el juez ya respondió, frases reproducibles y plan solo con `say` |
| `logica.test.js` | Vetar habilitado para la pista 1 durante el coro |

La prueba de cierre de la fase 4 verifica sobre las dos sesiones completas:
- un `juez_llm` solo por los intentos que fueron al LLM, y veredictos decididos por la comparación local;
- una lectura de temperatura por ronda;
- la muletilla solo en la ronda del juez lento.

**Lo que no cubre:** el tópico de temperatura real en Orion, las posturas en Orion con el `behavior_renderer` (`docs/lp/fase-3.md` § Estado) y los filtros de seguridad de Gemini con un bloqueo real.

## Estado

**Funciona:** todo lo anterior sin robot ni red, con `provider: mock`.

**Riesgos abiertos:**
- **Negaciones:** la lista es corta ("no", "ni", "tampoco"). Frases como "nunca dije la taza" o "jamás" siguen decidiéndose local; ampliarla se decide al ver las transcripciones del piloto.
- **Temperatura:** hay que encender `converters.diag.enabled` en el bringup, verificar en Orion que `/diagnostics` trae `naoqi_driver_joints:<Joint>` con `Temperature`, y pasar a `robot.temperatura_fuente: diagnostics`.
- **Lista de palabras prohibidas:** es inicial; hay que revisarla antes del piloto.
