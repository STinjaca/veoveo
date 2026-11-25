/*
 * App del micrófono (mic.html): un celular o tableta que rota entre los estudiantes.
 *
 * - "Activar micrófono" pide el permiso una vez (getUserMedia exige HTTPS).
 * - Mantener presionado el botón: graba y avisa al mic_client (/api/presionar →
 *   unmute). Soltar: manda el audio (/api/soltar → mute, Whisper y /veoveo/asr).
 * - El estado llega por Server-Sent Events (/api/eventos) desde el mic_client.
 *
 * El audio solo vive en memoria: se manda al mic_client del Mac y se descarta.
 */
(function () {
  'use strict';

  const M = window.VeoveoMic;
  const $ = (id) => document.getElementById(id);
  const LITTLE_ENDIAN = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;

  let estado = null;
  let audio = null;          // {ctx, nodo, analizador} cuando el micrófono está activo
  let grabacion = null;      // {turn_id, bloques, aceptado, listo} mientras el botón está abajo
  // Contexto de la página: micrófono activo, causa del error y estado de la conexión.
  const ctxPagina = { audio: false, error: null, conexion: 'conectando' };
  let aviso = '';            // por qué no se aceptó el último intento (una frase)

  // [lp:mic-pintar]
  function pintar() {
    const v = M.vista(estado, ctxPagina);
    document.body.dataset.estado = v.clase;
    $('titulo').textContent = v.estado;
    $('detalle').textContent = aviso || v.detalle;
    $('puesto').textContent = v.puesto;
    $('ultima').textContent = v.ultima;
    const b = $('hablar');
    // Mientras graba, el botón sigue activo aunque el estado tarde en llegar.
    b.disabled = !(v.boton.activo || grabacion);
    $('hablar-texto').textContent = grabacion ? 'Suelta para enviar' : v.boton.texto;
    b.setAttribute('aria-label', $('hablar-texto').textContent);
  }
  // [/lp]

  function escuchar() {
    const es = new EventSource('/api/eventos');
    es.onopen = () => {
      ctxPagina.conexion = 'ok';
      pintar();
    };
    es.onmessage = (e) => {
      ctxPagina.conexion = 'ok';
      const nuevo = JSON.parse(e.data);
      if (!estado || !nuevo.turno || !estado.turno || nuevo.turno.turn_id !== estado.turno.turn_id) {
        aviso = '';                 // turno nuevo: se olvida el aviso del anterior
      }
      estado = nuevo;
      pintar();
    };
    es.onerror = () => {            // EventSource reintenta solo
      ctxPagina.conexion = 'caida';
      pintar();
    };
  }

  // Barra de nivel: el analizador lee el micrófono todo el tiempo, grabe o no, para
  // saber que capta. Se dibuja a ~15 cuadros por segundo para no gastar batería.
  function medirNivel() {
    const datos = new Float32Array(audio.analizador.fftSize);
    let ultimo = 0;
    const paso = (t) => {
      if (t - ultimo > 66) {
        ultimo = t;
        audio.analizador.getFloatTimeDomainData(datos);
        const n = M.nivel(datos);
        $('nivel-barra').style.width = `${Math.round(n * 100)}%`;
        $('nivel').dataset.capta = String(n > 0.15);
        $('nivel-texto').textContent = n > 0.15 ? 'Micrófono: capta sonido' : 'Micrófono: sin sonido';
      }
      requestAnimationFrame(paso);
    };
    requestAnimationFrame(paso);
  }

  function causa(err) {
    const n = err && err.name;
    if (n === 'NotAllowedError' || n === 'SecurityError' || n === 'PermissionDeniedError') {
      return 'permiso';
    }
    if (n === 'NotFoundError' || n === 'OverconstrainedError' || n === 'DevicesNotFoundError') {
      return 'sin_microfono';
    }
    return null;
  }

  async function activar() {
    $('activar').disabled = true;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const ctx = new AudioContext();
      await ctx.audioWorklet.addModule('mic-grabador.js');
      const nodo = new AudioWorkletNode(ctx, 'grabador');
      const mudo = ctx.createGain();
      mudo.gain.value = 0;                  // el worklet necesita salida para correr
      const fuente = ctx.createMediaStreamSource(stream);
      const analizador = ctx.createAnalyser();
      analizador.fftSize = 1024;
      fuente.connect(analizador);
      fuente.connect(nodo);
      nodo.connect(mudo);
      mudo.connect(ctx.destination);
      nodo.port.onmessage = (e) => {
        if (e.data === 'fin') {
          if (grabacion && grabacion.listo) {
            grabacion.listo();
          }
        } else if (grabacion) {
          grabacion.bloques.push(e.data);
        }
      };
      audio = { ctx, nodo, analizador };
      ctxPagina.audio = true;
      ctxPagina.error = null;
      $('activar').hidden = true;
      $('hablar').hidden = false;
      $('nivel').hidden = false;
      medirNivel();
    } catch (err) {
      $('activar').disabled = false;
      ctxPagina.error = causa(err);
      aviso = ctxPagina.error ? '' : `No se pudo activar el micrófono (${err.name || err}). Toca de nuevo.`;
      pintar();
      return;
    }
    pintar();
  }

  // [lp:mic-presionar]
  function presionar(ev) {
    ev.preventDefault();
    if (!audio || grabacion || !estado || !estado.turno || !M.vista(estado, ctxPagina).boton.activo) {
      return;
    }
    if (ev.pointerId !== undefined) {
      $('hablar').setPointerCapture(ev.pointerId);   // soltar fuera del botón también cuenta
    }
    if (audio.ctx.state === 'suspended') {
      audio.ctx.resume();
    }
    const g = { turn_id: estado.turno.turn_id, bloques: [] };
    grabacion = g;
    audio.nodo.port.postMessage('inicio');   // graba desde ya; si el servidor dice que no, se descarta
    $('hablar').classList.add('presionado');
    pintar();
    if (navigator.vibrate) {
      navigator.vibrate(30);
    }
    g.aceptado = fetch('/api/presionar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ turn_id: g.turn_id }),
    }).then((r) => r.json()).catch(() => ({ ok: false, motivo: 'sin conexión con el Mac' }));
  }

  async function soltar(ev) {
    if (!grabacion) {
      return;
    }
    if (ev) {
      ev.preventDefault();
    }
    const g = grabacion;
    $('hablar').classList.remove('presionado');
    const listo = new Promise((r) => { g.listo = r; });
    audio.nodo.port.postMessage('fin');
    await listo;                              // el grabador ya mandó el último bloque
    grabacion = null;
    const ok = await g.aceptado;
    if (!ok.ok) {
      aviso = ok.motivo || 'No se pudo grabar el intento.';
      pintar();
      return;
    }
    aviso = '';
    let pcm = M.aInt16(M.remuestrear(M.unir(g.bloques), audio.ctx.sampleRate, M.TASA));
    if (!LITTLE_ENDIAN) {
      const b = new DataView(pcm.buffer);
      pcm = Int16Array.from(pcm, (_, i) => b.getInt16(i * 2, false));
    }
    await fetch(`/api/soltar?turn_id=${encodeURIComponent(g.turn_id)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: pcm.buffer,
    }).catch(() => {});
    pintar();
  }
  // [/lp]

  function iniciar() {
    if (!window.isSecureContext || !navigator.mediaDevices) {
      ctxPagina.error = 'inseguro';
      $('activar').disabled = true;
      pintar();
      return;
    }
    const b = $('hablar');
    b.addEventListener('pointerdown', presionar);
    b.addEventListener('pointerup', soltar);
    b.addEventListener('pointercancel', soltar);
    b.addEventListener('contextmenu', (e) => e.preventDefault());
    document.addEventListener('keydown', (e) => { if (e.code === 'Space' && !e.repeat) { presionar(e); } });
    document.addEventListener('keyup', (e) => { if (e.code === 'Space') { soltar(e); } });
    $('activar').addEventListener('click', activar);
    escuchar();
    pintar();
  }

  iniciar();
}());
