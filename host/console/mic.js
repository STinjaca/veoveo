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
  let audio = null;          // {ctx, nodo} cuando el micrófono está activo
  let grabacion = null;      // {turn_id, bloques, aceptado, listo} mientras el botón está abajo

  function pintar() {
    const v = M.vista(estado);
    document.body.dataset.estado = v.clase;
    $('titulo').textContent = v.titulo;
    $('detalle').textContent = audio ? v.detalle : 'Primero activa el micrófono.';
    $('hablar').disabled = !audio || !(v.puede || grabacion);
  }

  function escuchar() {
    const es = new EventSource('/api/eventos');
    es.onmessage = (e) => {
      estado = JSON.parse(e.data);
      pintar();
    };
    es.onerror = () => {            // EventSource reintenta solo
      estado = Object.assign({}, estado, { conectado: false });
      pintar();
    };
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
      ctx.createMediaStreamSource(stream).connect(nodo);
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
      audio = { ctx, nodo };
      $('activar').hidden = true;
      $('hablar').hidden = false;
    } catch (err) {
      $('activar').disabled = false;
      $('detalle').textContent = `No se pudo activar el micrófono: ${err.name || err}`;
      return;
    }
    pintar();
  }

  // [lp:mic-presionar]
  function presionar(ev) {
    ev.preventDefault();
    if (!audio || grabacion || !estado || !estado.turno || !M.vista(estado).puede) {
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
      $('detalle').textContent = ok.motivo || 'No se pudo grabar.';
      pintar();
      return;
    }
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
      $('titulo').textContent = 'Abre esta página por HTTPS';
      $('detalle').textContent = 'El navegador solo da el micrófono a páginas seguras.';
      $('activar').disabled = true;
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
