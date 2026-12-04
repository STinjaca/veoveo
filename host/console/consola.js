/*
 * Consola del Veo veo: conecta la página con ROS 2 por rosbridge (roslibjs).
 *
 * - Escucha /veoveo/state (transient local: al conectar llega el último estado) y
 *   /veoveo/events (alertas y veredictos para revisión).
 * - Publica /veoveo/control con {cmd, args}; args.quien es la vista.
 * - Pregunta a rosapi si el event_logger está suscrito a /veoveo/events; sin él,
 *   no se puede iniciar la sesión (docs/diseno.md § event_logger).
 *
 * La lógica (qué se habilita, qué ve cada vista) está en logica.js.
 */
(function () {
  'use strict';

  const L = window.VeoveoLogica;
  const opts = L.opciones(window.location.search, window.location.hostname);
  const REINTENTO_MS = 2000;
  const LOGGER_MS = 2000;
  const CONFIRMACION_MS = 4000;

  const ctx = { conectado: false, loggerVivo: false };
  let estado = null;
  let memoria = null;
  let ultimoTurnoJuicio = null;
  let ros = null;
  let control = null;
  let micManual = null;       // /veoveo/mic_manual, solo en la vista del operador
  let subs = [];
  let armado = null;          // {clave, hasta}: botón que espera el segundo toque

  // ------------------------------------------------------------ vista

  const vistas = { tallerista: 'vista-tallerista', operador: 'vista-operador' };
  if (!opts.vista) {
    document.getElementById('selector').hidden = false;
    return;
  }
  document.getElementById('selector').remove();
  // La otra vista se quita del DOM: el tallerista nunca recibe el objeto en su página.
  Object.keys(vistas).forEach((v) => {
    const el = document.getElementById(vistas[v]);
    if (v === opts.vista) {
      el.hidden = false;
    } else {
      el.remove();
    }
  });
  document.getElementById('titulo-vista').textContent = `· ${opts.vista}`;
  document.title = `Veo veo · ${opts.vista}`;
  const raiz = document.getElementById(vistas[opts.vista]);

  function poner(campo, valor) {
    raiz.querySelectorAll(`[data-campo="${campo}"]`).forEach((el) => { el.textContent = valor; });
  }

  function indicador(id, ok, texto) {
    const el = document.getElementById(id);
    el.dataset.ok = String(ok);
    el.textContent = texto;
  }

  function li(texto, meta) {
    const item = document.createElement('li');
    item.textContent = texto;
    if (meta) {
      const m = document.createElement('span');
      m.className = 'meta';
      m.textContent = ` ${meta}`;
      item.appendChild(m);
    }
    return item;
  }

  function boton(texto, cmd, datos) {
    const b = document.createElement('button');
    b.textContent = texto;
    b.dataset.cmd = cmd;
    Object.keys(datos || {}).forEach((k) => { b.dataset[k] = datos[k]; });
    return b;
  }

  // [lp:render]
  function render() {
    indicador('conexion', ctx.conectado,
      ctx.conectado ? 'rosbridge: conectado' : `rosbridge: desconectado (${opts.ws})`);
    const v = opts.vista === 'operador' ? L.vistaOperador(estado, memoria, ctx)
      : L.vistaTallerista(estado);
    let textoLogger = ctx.loggerVivo ? 'logger: vivo' : 'logger: no responde';
    if (v.registro) {
      textoLogger = 'logger: NO escribe';
    }
    indicador('logger', ctx.loggerVivo && !v.registro, textoLogger);
    ['estado', 'ronda', 'modo', 'pista', 'puesto', 'intentos', 'tiempo', 'accion', 'turno', 'quedan',
      'turnoId'].forEach((c) => {
      if (v[c] !== undefined) {
        poner(c, v[c]);
      }
    });
    raiz.dataset.estado = estado ? estado.estado : 'sin_estado';
    raiz.querySelector('.aviso').hidden = !v.pausado;
    const avisoReg = raiz.querySelector('[data-aviso="registro"]');
    avisoReg.textContent = v.registro || '';
    avisoReg.hidden = !v.registro;
    if (opts.vista === 'operador') {
      renderOperador(v);
    }
    const h = L.habilitados(estado, ctx);
    raiz.querySelectorAll('button[data-cmd]').forEach((b) => {
      let ok = h[b.dataset.cmd];
      if (b.dataset.cmd === 'no_record') {
        ok = ok && b.dataset.sinRegistro !== 'true';
      }
      b.disabled = !ok;
      if (!b.dataset.texto) {
        b.dataset.texto = b.textContent;
      }
      const confirmar = ok && armadoVigente(b);
      b.classList.toggle('confirmar', confirmar);
      if (confirmar) {
        b.textContent = '¿Seguro? Toca otra vez';
        b.dataset.confirmando = 'true';
      } else if (b.dataset.confirmando) {   // solo se reescribe al salir de la confirmación
        b.textContent = b.dataset.texto;
        delete b.dataset.confirmando;
      }
    });
    const hm = L.habilitadosMic(estado, ctx);
    raiz.querySelectorAll('button[data-mic]').forEach((b) => { b.disabled = !hm[b.dataset.mic]; });
  }
  // [/lp]

  function renderOperador(v) {
    poner('objeto', v.objeto);

    const sistema = document.getElementById('o-sistema');
    const avisos = v.alertasSistema.length ? v.alertasSistema
      : [{ clave: 'ok', nivel: 'ok', texto: 'Todo en orden: logger, provider, calibración y temperatura.' }];
    sistema.replaceChildren(...avisos.map((a) => {
      const item = document.createElement('li');
      item.className = `chip ${a.nivel}`;
      item.dataset.clave = a.clave;
      item.textContent = a.texto;
      return item;
    }));

    const lat = document.getElementById('o-latencia');
    lat.textContent = v.latencia.texto + (v.latencia.alta ? ' (más de 3 s)' : '');
    lat.dataset.alta = String(v.latencia.alta);

    const actual = document.getElementById('o-pista-actual');
    actual.textContent = v.pistaActual
      ? `Ahora: pista ${v.pistaActual.k} (${v.pistaActual.fuenteTexto}): ${v.pistaActual.texto}`
      : 'Sin pista dicha todavía en esta ronda.';

    const pistas = document.getElementById('o-pistas');
    pistas.replaceChildren(...v.pistas.map((p) => {
      const item = li(`Pista ${p.k}: ${p.texto}`,
        `(${p.fuenteTexto}${p.dicha ? ', dicha' : ', por decir'})`);
      if (p.vetable) {
        item.appendChild(boton('Vetar', 'veto_clue', { k: String(p.k) }));
      }
      return item;
    }));

    const j = v.juicio;
    const juicio = document.getElementById('o-juicio');
    const input = document.getElementById('o-transcripcion');
    const metodo = document.getElementById('o-juicio-metodo');
    if (!j) {
      juicio.textContent = 'Sin intentos en esta ronda.';
      juicio.dataset.revision = 'false';
      metodo.textContent = '';
    } else {
      const texto = j.texto === null ? '(puesto sin registro)' : `“${j.texto}”`;
      juicio.textContent = `${j.quien}: ${texto} → ${j.resultado}`
        + (j.revision ? ' · QUEDA EN REVISIÓN' : '');
      juicio.dataset.revision = String(Boolean(j.revision));
      metodo.textContent = `Cómo se decidió: ${j.metodoTexto}`;
    }
    const turno = j ? j.turn_id : null;
    if (turno !== ultimoTurnoJuicio) {          // nuevo intento: se precarga su texto
      ultimoTurnoJuicio = turno;
      input.value = j && j.texto ? j.texto : '';
    }

    const revision = document.getElementById('o-revision');
    const pendientes = (memoria && memoria.revision) || [];
    revision.replaceChildren(...pendientes.map((r) => li(
      `Ronda ${r.ronda}, turno ${r.turn_id}: ${r.resultado} (${r.metodo})`,
      r.revisado ? '· revisado' : (r.turn_id === turno ? '· pendiente' : '· pendiente, ya no se puede corregir'))));

    const puestos = document.getElementById('o-puestos');
    puestos.replaceChildren(...v.puestos.map((p) => {
      const b = boton(String(p.seat), 'no_record', {
        seat: String(p.seat), sinRegistro: String(p.sinRegistro), actual: String(p.actual),
      });
      if (p.fallidos) {
        const n = document.createElement('span');
        n.className = 'fallidos';
        n.textContent = ` ${p.fallidos}✗`;
        b.appendChild(n);
      }
      b.title = `${p.sinRegistro ? 'Sin registro' : 'Marcar sin registro'} · ${p.fallidos} intentos fallidos`;
      b.setAttribute('aria-label', `Puesto ${p.seat}${p.sinRegistro ? ', sin registro' : ''}, `
        + `${p.fallidos} intentos fallidos`);
      return b;
    }));

    const alertas = document.getElementById('o-alertas');
    const lista = (memoria && memoria.alertas) || [];
    alertas.replaceChildren(...lista.map((a) => li(a.mensaje,
      a.ronda === null || a.ronda === undefined ? '' : `(ronda ${a.ronda})`)));
  }

  // ------------------------------------------------------------ comandos

  function enviar(cmd, args) {
    if (!control) {
      return;
    }
    const msg = L.comando(cmd, args, opts.vista);
    control.publish(new ROSLIB.Message({ data: JSON.stringify(msg) }));
  }

  // [lp:click]
  // Saltar, terminar y marcar sin registro no se deshacen: piden un segundo toque
  // antes de CONFIRMACION_MS. El estado vive fuera del DOM porque la lista de puestos
  // se vuelve a dibujar con cada estado.
  function clave(b) {
    return `${b.dataset.cmd}:${b.dataset.seat || ''}`;
  }

  function armadoVigente(b) {
    return armado !== null && armado.clave === clave(b) && Date.now() < armado.hasta;
  }

  document.addEventListener('click', (ev) => {
    const m = ev.target.closest('button[data-mic]');
    if (m && !m.disabled && micManual) {
      micManual.publish(new ROSLIB.Message({ data: JSON.stringify(L.micManual(m.dataset.mic, estado)) }));
      return;
    }
    const b = ev.target.closest('button[data-cmd]');
    if (!b || b.disabled) {
      return;
    }
    const cmd = b.dataset.cmd;
    if (L.CON_CONFIRMACION.includes(cmd) && !armadoVigente(b)) {
      armado = { clave: clave(b), hasta: Date.now() + CONFIRMACION_MS };
      render();
      setTimeout(render, CONFIRMACION_MS + 50);
      return;
    }
    armado = null;
    const args = {};
    if (cmd === 'start' && window.VeoveoParticipantesUI) {
      // Modo de turnos y lista del modo nombres (participantes-ui.js); null = no es válida
      // y la tarjeta de participantes ya dice por qué.
      const extra = window.VeoveoParticipantesUI.argsStart();
      if (!extra) {
        return;
      }
      Object.assign(args, extra);
    }
    if (cmd === 'veto_clue') {
      args.k = Number(b.dataset.k);
    } else if (cmd === 'no_record') {
      args.seat = Number(b.dataset.seat);
    } else if (cmd === 'fix_verdict') {
      args.resultado = b.dataset.resultado;
    } else if (cmd === 'fix_transcript') {
      args.texto = document.getElementById('o-transcripcion').value.trim();
      if (!args.texto) {
        return;
      }
    }
    enviar(cmd, args);
    render();
  });
  // [/lp]

  // ------------------------------------------------------------ ROS

  function json(msg) {
    try {
      return JSON.parse(msg.data);
    } catch (e) {
      return null;
    }
  }

  function suscribir() {
    subs.forEach((t) => t.unsubscribe());
    const tema = (name) => new ROSLIB.Topic({ ros, name, messageType: 'std_msgs/msg/String' });
    const st = tema('/veoveo/state');
    st.subscribe((m) => {
      const d = json(m);
      if (d) {
        estado = d;
        render();
      }
    });
    const ev = tema('/veoveo/events');
    ev.subscribe((m) => {
      memoria = L.registrarEvento(memoria, json(m));
      render();
    });
    control = tema('/veoveo/control');
    control.advertise();
    if (opts.vista === 'operador') {
      micManual = tema('/veoveo/mic_manual');
      micManual.advertise();
    }
    subs = [st, ev];
  }

  function revisarLogger() {
    if (!ctx.conectado) {
      return;
    }
    const srv = new ROSLIB.Service({ ros, name: '/rosapi/subscribers',
      serviceType: 'rosapi_msgs/srv/Subscribers' });
    srv.callService(new ROSLIB.ServiceRequest({ topic: '/veoveo/events' }), (res) => {
      ctx.loggerVivo = L.loggerVivo(res && res.subscribers);
      render();
    }, () => {
      ctx.loggerVivo = false;
      render();
    });
  }

  function conectar() {
    ros = new ROSLIB.Ros({ url: opts.ws });
    ros.on('connection', () => {
      ctx.conectado = true;
      suscribir();
      revisarLogger();
      render();
    });
    ros.on('close', () => {
      ctx.conectado = false;
      ctx.loggerVivo = false;
      control = null;
      micManual = null;
      render();
      setTimeout(conectar, REINTENTO_MS);
    });
    ros.on('error', () => { /* 'close' llega después y reintenta */ });
  }

  setInterval(revisarLogger, LOGGER_MS);
  render();
  conectar();
}());
