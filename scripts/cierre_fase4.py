#!/usr/bin/env python3
"""Prueba de cierre del juego sin robot: una sesión completa G → L, sin intervención.

Corre dentro del contenedor aislado (`make cierre-fase4`), con el paquete ya
compilado. Lanza `juego_sin_robot.launch.py` (event_logger, game_manager,
vision_node mock y fake_renderer inmediato) con la config instalada (session.yaml
real: práctica en guion, bloques [G, L] de 4 rondas, 30 s sin unmute), juega la
sesión, guarda /veoveo/events en JSONL y verifica los eventos esperados.

Cada intento manda unmute, mute y la transcripción, como hará el mic_client. Las
fallas de red se simulan con parámetros de los nodos mock (servicio set_parameters):
`mock_llm_falla` y `mock_clue_falla` en el game_manager y `mock_falla` en el vision_node.

Guion (ronda: condición → caso):
    0: P → acierto en la pista 1 (práctica, en guion)
    1: G → intento ambiguo (el mismo puesto repite) y acierto en la pista 1
    2: G → con el LLM caído: acierto en la pista 3 (6 fallos antes); decide el
          juez determinista
    3: G → 9 fallos
    4: G → 30 s sin unmute (timeout) y, con el LLM lento, acierto: el estado se
          sigue publicando mientras el juez espera (el juicio no bloquea el nodo)
    5: L → pista 1 de la visión filtrada (nombra un objeto); 3 fallos, pista 2 del
          LLM con los intentos fallidos y acierto en la pista 2
    6: L → ClueLLM caído: la pista 2 sale de la ficha; rendición
    7: L → visión caída: elección por calibración, pistas de ficha; saltar ronda
    8: L → pausa y reanudación, veto de la pista 1, fallo con corrección de
          transcripción que no lo cambia, fallo y corrección de veredicto a acierto

Sale con código 0 si todas las verificaciones pasan.
"""

import argparse
import datetime
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import rclpy
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from veoveo.core.catalog import load_catalog

QOS_STATE = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)
FALLO = 'no sé qué es'          # el juez no lo reconoce y el LLM mock devuelve null
AMBIGUO = 'el banano o la manzana'   # nombra dos objetos: el LLM mock lo marca ambiguo
COMUNES = ('ts', 'sesion', 'ronda', 'condicion', 'estado', 'tipo')


class Harness(Node):

    def __init__(self, out: Path, catalog):
        super().__init__('cierre_fase4')
        self.catalog = catalog
        self.events = []
        self.state = {}
        self.state_t = []           # instantes en que llegó cada /veoveo/state
        self.turns = []
        out.parent.mkdir(parents=True, exist_ok=True)
        self.out = open(out, 'w', encoding='utf-8')
        self.create_subscription(String, '/veoveo/events', self._on_event, 100)
        self.create_subscription(String, '/veoveo/state', self._on_state, QOS_STATE)
        self.create_subscription(String, '/veoveo/turn', self._on_turn, 10)
        self.pub_asr = self.create_publisher(String, '/veoveo/asr', 10)
        self.pub_mic = self.create_publisher(String, '/veoveo/mic_event', 10)
        self.pub_ctrl = self.create_publisher(String, '/veoveo/control', 10)
        self._turnos_usados = 0
        self.al_retirar = None      # gancho opcional: se llama con la ronda tras cada retiro

    # --- suscripciones
    def _on_event(self, msg):
        self.out.write(msg.data + '\n')
        self.out.flush()
        self.events.append(json.loads(msg.data))

    def _on_state(self, msg):
        self.state = json.loads(msg.data)
        self.state_t.append(time.monotonic())

    def _on_turn(self, msg):
        d = json.loads(msg.data)
        if not d.get('cerrar'):
            self.turns.append(d)

    # --- espera
    def spin_until(self, pred, timeout: float, que: str):
        fin = time.monotonic() + timeout
        while time.monotonic() < fin:
            rclpy.spin_once(self, timeout_sec=0.05)
            if pred():
                return
        raise AssertionError(f'timeout ({timeout} s) esperando {que}; estado={self.state}')

    def spin_for(self, s: float):
        fin = time.monotonic() + s
        while time.monotonic() < fin:
            rclpy.spin_once(self, timeout_sec=0.05)

    def turno(self, timeout: float = 15.0) -> dict:
        n = self._turnos_usados
        self.spin_until(lambda: len(self.turns) > n, timeout, f'el turno #{n + 1}')
        self._turnos_usados = len(self.turns)
        return self.turns[-1]

    def estado(self, estado: str, timeout: float = 15.0):
        self.spin_until(lambda: self.state.get('estado') == estado, timeout, f'estado {estado}')

    def evento(self, pred, timeout: float, que: str) -> dict:
        found = []

        def ok():
            found[:] = [e for e in self.events if pred(e)]
            return bool(found)
        self.spin_until(ok, timeout, que)
        return found[-1]

    # --- acciones
    def _pub(self, pub, data):
        pub.publish(String(data=json.dumps(data, ensure_ascii=False)))

    def intentar(self, turno: dict, texto: str):
        t = time.time()
        self._pub(self.pub_mic, {'turn_id': turno['turn_id'], 'evento': 'unmute'})
        self.spin_for(0.05)
        pensando = self._pensando()
        self._pub(self.pub_mic, {'turn_id': turno['turn_id'], 'evento': 'mute'})
        # Como el mic_client real, que transcribe después del mute: la transcripción
        # sale cuando el robot ya empezó a "pensar".
        self.spin_until(lambda: self._pensando() > pensando, 5, 'la frase de pensando')
        self._pub(self.pub_asr, {'turn_id': turno['turn_id'], 'seat': turno['seat'], 'text': texto,
                                 't_unmute': t, 't_mute': t + 1.0, 'stt_ms': 120})

    def _pensando(self) -> int:
        return sum(1 for e in self.events if e['tipo'] == 'reaccion' and e['momento'] == 'pensando')

    def param(self, nodo: str, nombre: str, valor: str):
        """Cambia un parámetro de prueba de un nodo mock (inyección de fallas), con el
        servicio <nodo>/set_parameters."""
        from rcl_interfaces.msg import Parameter, ParameterType, ParameterValue
        from rcl_interfaces.srv import SetParameters
        cli = self.create_client(SetParameters, f'{nodo}/set_parameters')
        try:
            self.spin_until(cli.service_is_ready, 10, f'{nodo}/set_parameters')
            req = SetParameters.Request(parameters=[Parameter(name=nombre, value=ParameterValue(
                type=ParameterType.PARAMETER_STRING, string_value=valor))])
            fut = cli.call_async(req)
            self.spin_until(fut.done, 10, f'respuesta de {nodo}/set_parameters')
            res = fut.result().results[0]
            if not res.successful:
                raise AssertionError(f'{nodo} {nombre}={valor}: {res.reason}')
        finally:
            self.destroy_client(cli)

    def control(self, cmd: str, **args):
        self._pub(self.pub_ctrl, {'cmd': cmd, 'args': {'quien': 'cierre_fase4', **args}})

    def respuesta(self) -> str:
        return f'creo que es {self.catalog.get(self.state["objeto"]).nombre}'

    def fallar_y_seguir(self, n: int):
        for _ in range(n):
            self.intentar(self.turno(), FALLO)

    def retirar(self, antes=None):
        """Confirma el retiro. `antes` corre justo antes, para preparar la ronda siguiente."""
        self.estado('retiro')
        ronda = self.state.get('ronda')
        if antes:
            antes()
        self.control('retirado')
        if self.al_retirar:
            self.al_retirar(ronda)


# [lp:guion]
def jugar(h: Harness):
    gm, vn = '/game_manager', '/vision_node'
    # 0 · práctica (guion): acierto en la pista 1
    t = h.turno(timeout=30)
    h.intentar(t, h.respuesta()); h.retirar()
    # 1 · G: intento ambiguo (mismo puesto repite) y acierto en la pista 1
    t = h.turno()
    h.intentar(t, AMBIGUO)
    t2 = h.turno()
    assert t2['seat'] == t['seat'], 'tras un ambiguo debe repetir el mismo puesto'
    h.intentar(t2, h.respuesta())
    h.retirar(antes=lambda: h.param(gm, 'mock_llm_falla', 'error'))
    # 2 · G: LLM caído; acierto en la pista 3
    h.fallar_y_seguir(6)
    t = h.turno()
    h.intentar(t, h.respuesta())
    h.retirar(antes=lambda: h.param(gm, 'mock_llm_falla', 'no'))
    # 3 · G: 9 fallos
    h.fallar_y_seguir(9)
    h.retirar()
    # 4 · G: 30 s sin unmute y, con el LLM lento, acierto sin bloquear el nodo
    h.turno()
    print('   ronda 4: esperando el timeout de 30 s sin unmute...', flush=True)
    t = h.turno(timeout=40)
    h.param(gm, 'mock_llm_falla', 'lento')
    n0, t0 = len(h.state_t), time.monotonic()
    h.intentar(t, h.respuesta())
    h.evento(lambda e: (e['tipo'] == 'veredicto' and e['ronda'] == 4
                        and e['resultado'] == 'acierto'), 15, 'el veredicto lento de la ronda 4')
    h.lento = {'s': time.monotonic() - t0,
               'estados': sum(1 for x in h.state_t[n0:] if x - t0 < 1.9)}
    h.param(gm, 'mock_llm_falla', 'no')
    h.retirar(antes=lambda: h.param(vn, 'mock_falla', 'pista_con_nombre'))
    # 5 · L: pista 1 filtrada; 3 fallos, pista 2 del LLM y acierto en la pista 2
    h.fallar_y_seguir(3)
    t = h.turno()
    h.intentar(t, h.respuesta())
    h.retirar(antes=lambda: (h.param(vn, 'mock_falla', 'no'),
                             h.param(gm, 'mock_clue_falla', 'error')))
    # 6 · L: ClueLLM caído; 3 fallos, pista 2 de la ficha y rendición
    h.fallar_y_seguir(3)
    t = h.turno()
    h.intentar(t, '¡Nos rendimos!')
    h.retirar(antes=lambda: (h.param(gm, 'mock_clue_falla', 'no'),
                             h.param(vn, 'mock_falla', 'error')))
    # 7 · L: visión caída; elección por calibración y saltar ronda
    h.turno()
    h.control('skip')
    h.retirar(antes=lambda: h.param(vn, 'mock_falla', 'no'))
    # 8 · L: pausa, veto, corrección de transcripción y corrección de veredicto
    t = h.turno()
    h.control('pause')
    h.spin_for(1.0)
    h.control('resume')
    h.control('veto_clue', k=1)
    h.intentar(t, FALLO)
    h.evento(lambda e: e['tipo'] == 'veredicto' and e['ronda'] == 8, 10,
             'el veredicto de la ronda 8')
    h.control('fix_transcript', texto='no sé, ¿un trapo?')    # sigue siendo fallo
    t = h.turno()
    h.intentar(t, 'la tapa')
    h.evento(lambda e: e['tipo'] == 'intento' and e.get('turn_id') == t['turn_id'], 10,
             'el segundo intento de la ronda 8')
    h.evento(lambda e: e['tipo'] == 'veredicto' and e['ronda'] == 8
             and sum(1 for x in h.events if x['tipo'] == 'veredicto' and x['ronda'] == 8) >= 3,
             10, 'el segundo veredicto de la ronda 8')
    h.control('fix_verdict', resultado='acierto')
    h.retirar()
    h.evento(lambda e: e['tipo'] == 'fin_sesion', 15, 'fin_sesion')
# [/lp]


def verificar(events: list, session: dict, sin_registro: list) -> list:
    """Devuelve la lista de fallos (vacía si todo está bien)."""
    fallos = []

    def check(cond, msg):
        if not cond:
            fallos.append(msg)

    por_ronda = defaultdict(list)
    for e in events:
        por_ronda[e.get('ronda')].append(e)
        faltan = [c for c in COMUNES if c not in e]
        check(not faltan, f'evento sin campos comunes {faltan}: {e}')
        try:
            ts = datetime.datetime.fromisoformat(e['ts'])
            check(e['ts'].endswith('-05:00') and ts.utcoffset() == datetime.timedelta(hours=-5),
                  f'ts sin hora de Bogotá (-05:00): {e["ts"]}')
        except (KeyError, ValueError):
            fallos.append(f'ts no ISO: {e.get("ts")}')

    def de(r, tipo, **campos):
        return [e for e in por_ronda[r] if e['tipo'] == tipo
                and all(e.get(k) == v for k, v in campos.items())]

    # Práctica y bloques según session.yaml.
    bloques = list(session.get('bloques', ['G', 'L']))
    n = int(session.get('rondas_por_bloque', 4))
    esperadas = [('P', 0)] + [(c, b) for b, c in enumerate(bloques, 1) for _ in range(n)]
    for r, (cond, bloque) in enumerate(esperadas):
        evs = por_ronda[r]
        check(evs and all(e['condicion'] == cond and e['bloque'] == bloque for e in evs),
              f'ronda {r}: condición/bloque != {cond}/{bloque}')
        check(len(de(r, 'barrido_zona')) == 3, f'ronda {r}: barrido_zona != 3')
        check(len(de(r, 'eleccion')) == 1, f'ronda {r}: eleccion != 1')
        check(len(de(r, 'control', cmd='retirado')) == 1, f'ronda {r}: control retirado != 1')
    guion = [r for r, (c, _) in enumerate(esperadas) if c in ('P', 'G')]
    llm = [r for r, (c, _) in enumerate(esperadas) if c == 'L']

    pre = [e for e in events if e['tipo'] == 'preflight']
    check(len(pre) == 1 and pre[0]['resultado'] == 'omitido' and pre[0]['provider'] == 'mock',
          f'preflight != 1 omitido: {pre}')

    # Cada intento juzgado (incluida la re-evaluación de una transcripción) pasa por el juez LLM.
    for r in range(len(esperadas)):
        juzgados = [e for e in de(r, 'veredicto') if e['metodo'] not in ('comando', 'timeout', 'operador')]
        check(len(de(r, 'juez_llm')) == len(juzgados), f'ronda {r}: juez_llm != intentos juzgados')

    # Revelar: (motivo, acierto, pistas, intentos)
    esperado = {0: ('acierto', True, 1, 1), 1: ('acierto', True, 1, 1),   # el ambiguo no cuenta
                2: ('acierto', True, 3, 7), 3: ('9_fallos', False, 3, 9),
                4: ('acierto', True, 1, 2), 5: ('acierto', True, 2, 4),
                6: ('rendicion', False, 2, 4), 8: ('acierto', True, 1, 2)}
    for r, exp in esperado.items():
        rev = de(r, 'revelar')
        got = (rev[0]['motivo'], rev[0]['acierto'], rev[0]['pistas'], rev[0]['intentos']) if len(rev) == 1 else rev
        check(got == exp, f'ronda {r}: revelar {got} != {exp}')
    check(len(de(7, 'ronda_saltada')) == 1 and not de(7, 'revelar'), 'ronda 7: no quedó como saltada')

    # Guion: pistas de la ficha y frases fijas; LLM: pista 1 y 2 generadas, reacciones del LLM.
    for r in guion:
        check([(e['k'], e['fuente']) for e in de(r, 'pista_generada')] ==
              [(1, 'ficha'), (2, 'ficha'), (3, 'ficha')], f'ronda {r}: pistas de guion no son de la ficha')
        check(all(e['fuente'] == 'guion' for e in de(r, 'reaccion')), f'ronda {r}: reacción que no es del guion')
    for r in llm:
        check(not any(e['fuente'] == 'guion' for e in de(r, 'reaccion')), f'ronda {r}: frase de guion en L')
    check(any(e['fuente'] == 'llm' and e['momento'] in ('fallo', 'acierto') for e in de(5, 'reaccion')),
          'ronda 5: sin reacción del LLM')

    # Ronda 1: ambiguo → el mismo puesto repite sin gastar intento.
    check(len(de(1, 'veredicto', resultado='ambiguo', metodo='llm')) == 1, 'ronda 1: sin ambiguo')
    seats1 = [e['seat'] for e in de(1, 'turno')]
    check(len(seats1) == 2 and seats1[0] == seats1[1], f'ronda 1: el puesto no repitió {seats1}')

    # Ronda 2: LLM caído → determinista, degradado, revisión y alerta (G sigue con su guion).
    jl2 = de(2, 'juez_llm')
    check(jl2 and all(e['degradado'] and e['error'] for e in jl2), 'ronda 2: juez_llm no degradado')
    check(all(e['degradado'] and e['revision'] for e in de(2, 'veredicto')), 'ronda 2: veredictos sin degradar')
    check(len([e for e in de(2, 'alerta') if 'juez LLM' in e['mensaje']]) == 1, 'ronda 2: alerta LLM != 1')
    check(not any(e['degradado'] for e in de(3, 'juez_llm')), 'ronda 3: el LLM no se recuperó')

    # Ronda 4: timeout y juicio lento sin bloquear el nodo.
    check(len(de(4, 'veredicto', resultado='fallo', metodo='timeout')) == 1, 'ronda 4: sin veredicto timeout')
    lento = [e for e in de(4, 'juez_llm') if e['degradado']]
    check(len(lento) == 1 and 'sin respuesta' in (lento[0]['error'] or ''), f'ronda 4: juicio lento {lento}')

    # Ronda 5: pista 1 filtrada (ficha) y pista 2 del LLM con los intentos fallidos.
    p5 = {e['k']: e for e in de(5, 'pista_generada')}
    check(p5.get(1, {}).get('fuente') == 'ficha' and p5.get(1, {}).get('filtrada'), f'ronda 5: pista 1 {p5.get(1)}')
    fallidos5 = [e['texto'] for e in de(5, 'intento') if e['texto'] is not None][:3]
    check(p5.get(2, {}).get('fuente') == 'llm' and p5[2]['intentos_previos'] == fallidos5
          and p5[2]['ms'] is not None, f'ronda 5: pista 2 {p5.get(2)} (fallidos {fallidos5})')
    check([e['k'] for e in de(5, 'pista_dicha')] == [1, 2], 'ronda 5: pistas dichas != 1, 2')

    # Ronda 6: ClueLLM caído → pista 2 de la ficha, degradada, con alerta.
    p6 = {e['k']: e for e in de(6, 'pista_generada')}
    check(p6.get(2, {}).get('fuente') == 'ficha' and p6[2]['degradado'] and p6[2]['error'],
          f'ronda 6: pista 2 {p6.get(2)}')
    check(any('pista 2' in e['mensaje'] for e in de(6, 'alerta')), 'ronda 6: sin alerta de pista 2')

    # Ronda 7: visión caída → calibración y pistas de ficha.
    check(len(de(7, 'barrido_zona')) == 3 and all(e['degradado'] for e in de(7, 'barrido_zona')),
          'ronda 7: barrido no degradado')
    el7 = de(7, 'eleccion')
    check(el7 and el7[0]['metodo'] == 'calibracion' and el7[0]['degradado'], f'ronda 7: elección {el7}')
    check([e['fuente'] for e in de(7, 'pista_generada')] == ['ficha'] * 3, 'ronda 7: pistas no de ficha')
    check(any('visión' in e['mensaje'] for e in de(7, 'alerta')), 'ronda 7: sin alerta de visión')
    check(not any(e['degradado'] for e in de(8, 'barrido_zona')), 'ronda 8: la visión no se recuperó')

    # Ronda 8: pausa, veto, corrección de transcripción y de veredicto.
    check(len(de(8, 'control', cmd='pause')) == 1 and len(de(8, 'control', cmd='resume')) == 1,
          'ronda 8: faltan pause/resume')
    check(len(de(8, 'pista_vetada', k=1)) == 1, 'ronda 8: falta pista_vetada')
    corr = de(8, 'transcripcion_corregida')
    check(len(corr) == 1 and corr[0]['despues'] == 'no sé, ¿un trapo?', 'ronda 8: falta transcripcion_corregida')
    check(len(de(8, 'veredicto', resultado='acierto', metodo='operador')) == 1, 'ronda 8: falta corrección del operador')

    # Rondas marcadas: solo las que tuvieron fallas inyectadas.
    marcadas = sorted(e['ronda'] for e in events if e['tipo'] in ('revelar', 'ronda_saltada')
                      and e.get('degradada'))
    check(marcadas == [2, 4, 6, 7], f'rondas degradadas {marcadas} != [2, 4, 6, 7]')

    # Latencia: una por cada intento que llegó con mute.
    con_mute = [e for e in events if e['tipo'] == 'intento' and not e.get('sin_unmute')]
    lat = [e for e in events if e['tipo'] == 'latencia']
    check(len(lat) == len(con_mute), f'latencia {len(lat)} != intentos con mute {len(con_mute)}')
    check({e['turn_id'] for e in lat} == {e['turn_id'] for e in con_mute}, 'latencia de turnos equivocados')
    check(all(0 <= e['ms_mute_a_voz'] <= e['ms_mute_a_respuesta'] for e in lat), 'latencias incoherentes')

    objetos = [de(r, 'eleccion')[0]['objeto'] for r in range(1, len(esperadas)) if de(r, 'eleccion')]
    check(len(set(objetos)) == len(objetos), f'objetos repetidos entre rondas: {objetos}')
    alertas = [e for e in events if e['tipo'] == 'alerta']
    check(not [a for a in alertas if 'reserva' in a['mensaje']], 'se usó la reserva')
    cal = [a for a in alertas if 'calibrado' in a['mensaje']]
    check(len(cal) == 1 and cal[0]['ronda'] == 0, f'alerta de calibración != 1 al iniciar: {cal}')
    check(len([e for e in events if e['tipo'] == 'fin_sesion']) == 1, 'fin_sesion != 1')
    pensando = sum(1 for e in events if e['tipo'] == 'reaccion' and e['momento'] == 'pensando')
    check(pensando == len(con_mute), f'frases de "pensando" {pensando} != intentos con mute {len(con_mute)}')

    for e in events:
        if e['tipo'] == 'intento' and e.get('seat') in sin_registro:
            check(e.get('texto') is None and e.get('sin_registro'), f'puesto {e["seat"]} guardó texto')
    check(any(e['tipo'] == 'intento' and e.get('seat') in sin_registro for e in events),
          'ningún intento de un puesto sin registro (no se probó)')
    return fallos


def correr_sesion(out: Path, seed: int, logs_dir: str, al_retirar=None):
    """Lanza el juego sin robot, juega el guion y devuelve (eventos, fallos, segundos, session).

    `logs_dir` es el directorio del event_logger: debe ser uno nuevo por corrida,
    para no mezclar pruebas con los logs de sesiones reales."""
    cfg = Path(get_package_share_directory('veoveo')) / 'config'
    catalog = load_catalog(cfg / 'catalog.yaml')
    import yaml
    with open(cfg / 'session.yaml', encoding='utf-8') as f:
        session = yaml.safe_load(f)

    if not rclpy.ok():
        rclpy.init()
    h = Harness(out, catalog)
    h.al_retirar = al_retirar
    launch_log = open(out.with_suffix('.launch.log'), 'w')
    proc = subprocess.Popen(
        ['ros2', 'launch', 'veoveo', 'juego_sin_robot.launch.py', 'speed:=0.0',
         f'seed:={seed}', 'autostart:=true', 'autostart_delay_s:=3.0', f'logs_dir:={logs_dir}'],
        stdout=launch_log, stderr=subprocess.STDOUT, start_new_session=True)
    t0 = time.monotonic()
    fallos = []
    try:
        jugar(h)
        lento = getattr(h, 'lento', None)
        # El juez lento tarda ~llm_timeout_s (2 s); mientras tanto el estado debe seguir
        # publicándose (cada 1 s): si el juicio bloqueara el nodo, no llegaría ninguno.
        if not lento or lento['s'] < 1.8 or lento['estados'] < 1:
            fallos.append(f'ronda 4: el juicio lento bloqueó el nodo o no tardó: {lento}')
        else:
            print(f"   juicio lento: {lento['s']:.1f} s, {lento['estados']} estados publicados mientras tanto")
    except AssertionError as e:
        fallos.append(f'el guion se detuvo: {e}')
    finally:
        h.spin_for(0.5)
        os.killpg(proc.pid, signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
        h.out.close()
        h.destroy_node()

    with open(out, encoding='utf-8') as f:     # se verifica lo que quedó en el JSONL
        events = [json.loads(line) for line in f if line.strip()]
    fallos += verificar(events, session, session.get('sin_registro', []))
    return events, fallos, time.monotonic() - t0, session


def resumen(events: list, out) -> str:
    por_ronda = defaultdict(lambda: '-')
    for e in events:
        if e['tipo'] in ('revelar', 'ronda_saltada'):
            por_ronda[e['ronda']] = (f"{e.get('motivo', 'saltada')} pistas={e['pistas']} "
                                     f"intentos={e['intentos']}")
    return '\n'.join([f'Eventos: {len(events)} en {out}'] +
                     [f'  ronda {r}: {por_ronda[r]}' for r in range(9)])


def main() -> int:
    ap = argparse.ArgumentParser(description='Prueba de cierre de la fase 4')
    ap.add_argument('--out', default='logs/cierre-fase4.jsonl')
    ap.add_argument('--seed', type=int, default=4)
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    logs_dir = tempfile.mkdtemp(prefix='veoveo-cierre4-')

    events, fallos, dur, _ = correr_sesion(out, args.seed, logs_dir)
    print(f'\n{resumen(events, out)}\n({dur:.1f} s)')
    if fallos:
        print('\nFALLÓ:')
        for f_ in fallos:
            print(f'  - {f_}')
        return 1
    print('\nOK: prueba de cierre de la fase 4 superada.')
    rclpy.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
