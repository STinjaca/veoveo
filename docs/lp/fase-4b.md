# Fase 4b: juez LLM-first, resiliencia y expresividad

## Requisitos para el `mic_client` (fase 5)

El `mic_client` todavía no existe. Desde esta fase, el `game_manager` depende de que cumpla estos requisitos:

1. Al empezar a grabar, publicar `{turn_id, evento: "unmute"}` en `/veoveo/mic_event`. Sin ese aviso, cada turno vence a los 30 s y cuenta como intento fallido.
2. Al terminar de grabar, publicar `{turn_id, evento: "mute"}` en `/veoveo/mic_event` **antes de transcribir**. Con ese aviso el robot pasa a "pensando" (ojos girando y una frase corta) mientras llegan la transcripción y el juez. Además, el `game_manager` mide la `latencia` (RNF1) desde la llegada de este mensaje, con el reloj del contenedor.
3. Publicar `/veoveo/asr` con el mismo `turn_id` del turno abierto; un `turn_id` distinto se ignora.
4. Al recibir `{turn_id, cerrar: true}` en `/veoveo/turn`, descartar lo que esté grabando de ese turno y no publicar ni su `mute` ni su `asr`.
